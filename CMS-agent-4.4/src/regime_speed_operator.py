"""
Operator 01: 工况状态机与实测转频准入算子 (Regime & Rotational Frequency Operator - V3 Production Module)

Strictly implements the V3 data contract and decision rules defined in `design/接口与决策规则.md`
and `design/工程台账与设备映射.xlsx`:
1. 运行反馈优先于单纯振动阈值：
   - 螺杆机 (`screw_compressor`) 使用启停反馈 (`run_feedback`)、加载阀 (`load_valve`)、系统压力 (`pressure_mpa`) 或有功功率 (`power_kw`) 区分稳态加载 (`steady`) 和卸载 (`unloaded`)。
   - 泵组 (`pump_group`) 核对启停反馈、变频频率 (`vfd_freq_hz`)、流量 (`flow_m3_h`)、阀位 (`valve_opening_pct`) 或电流 (`current_a`)。
   - 单凭低幅值（如速度 RMS = 0.062 mm/s）不能鉴别停机、离线和低负载；缺少运行反馈时必须输出 `unknown`（工况未知）并生成补证要求。
2. 五态工况状态机（含持续时长 dwell、死区 deadband 与滞回 hysteresis）：
   - `steady`（稳态加载）、`unloaded`（卸载）、`transient`（启停瞬态）、`off`（停机）、`unknown`（工况未知）。
   - 状态切换未达到最小稳定持续时长 (`dwell_sec < min_steady_dwell_sec`) 或处于滞回死区过渡带时，归为 `transient`（启停瞬态）。
   - 停机时可挂载最后一次可信诊断快照 (`last_trusted_diagnosis`) 及其发生时间，采集时间与 EAM 工单状态独立。
3. 实测转频准入与阶次边界校验 (`speed_context` & `resolve_rotational_frequency`)：
   - 仅接受经核实的实测转速来源 (`tachometer`, `encoder`, `vfd_verified`, `plc_verified`)。
   - 铭牌额定转速 (`nameplate`)、假设值 (`assumed`)、缺失值或停机/瞬态/未知工况一律返回 `None`，严禁代填机械转频。
   - 当提供采样频率 `fs`、样本点数 `n_samples` 与目标分析频带 `velocity_band` 时，进一步校验频率分辨率 `df = fs / n_samples` 是否满足 `fr > 4 * df` 且 `1X~3X` 完整落入有效通带。
"""

from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np


CANONICAL_STATES = frozenset({"steady", "unloaded", "transient", "off", "unknown"})

STATE_LABELS_ZH = {
    "steady": "稳态加载",
    "unloaded": "卸载",
    "transient": "启停瞬态",
    "off": "停机",
    "unknown": "工况未知",
}

# 准入的实测转速来源白名单（严禁 nameplate / assumed / default 进入阶次计算）
TRUSTED_RPM_SOURCES = frozenset({
    "tachometer",      # 光电/磁电键相转速计实测
    "encoder",         # 轴编码器脉冲实测
    "vfd_verified",    # 经现场滑差标定核实的变频器实测反馈
    "plc_verified",    # 经现场校核的 PLC/DCS 实测转速通道
})

REJECTED_RPM_SOURCE_REASONS = {
    "nameplate": "铭牌额定转速不得代填实测转频（存在滑差与变频/负载波动）",
    "assumed": "未经核实的假设转速禁止用于机械阶次计算",
    "default": "默认转速模板禁止用于机械阶次计算",
    "image_cursor": "截图单点游标未标定转速来源，禁止反推机械阶次",
    None: "未提供转速来源标识 (rpm_source)",
    "": "转速来源标识为空",
}


@dataclass
class RegimeCalibrationConfig:
    """现场可标定的工况状态机死区、滞回与最小持续时长参数"""
    equipment_category: str = "generic"  # "screw_compressor" | "pump_group" | "generic"
    min_steady_dwell_sec: float = 30.0   # 切入稳态加载所需的最小持续时长 (s)
    max_telemetry_lag_sec: float = 300.0 # 工况记录与振动采样允许的最大时间偏差 (s)
    # 螺杆机压力与功率滞回阈值 (MPa / kW)
    pressure_load_min_mpa: float = 0.65  # 稳态加载压力下限
    pressure_unload_max_mpa: float = 0.45 # 卸载态压力上限 (0.45~0.65 为滞回保持/过渡区)
    power_loaded_min_kw: float = 45.0    # 稳态加载有功功率下限
    power_unloaded_max_kw: float = 22.0  # 卸载空转有功功率上限
    # 泵组流量、阀位与电流滞回阈值
    flow_loaded_min_m3_h: float = 15.0   # 泵组正常供水流量下限
    valve_loaded_min_pct: float = 20.0   # 出口阀稳态开度下限 (%)
    current_loaded_min_a: float = 12.0   # 电机带载电流下限 (A)
    current_off_max_a: float = 0.5       # 确认断电停机电流上限 (A)
    max_physical_rpm: float = 60000.0    # 工业旋转机械转速合理上限 (r/min)


@dataclass
class RegimeSpeedResult:
    """工况与转频算子结构化输出契约"""
    state: str                                  # "steady" | "unloaded" | "transient" | "off" | "unknown"
    state_label_zh: str                         # 中文状态名称
    regime_source: str                          # "telemetry_feedback" | "explicit_state" | "insufficient_evidence"
    fr_hz: Optional[float]                      # 准入的机械转频 f_r (Hz)；不可信或非稳态/卸载时为 None
    rpm_input: Optional[float]                  # 输入转速原始值 (r/min)
    rpm_source: Optional[str]                   # 转速来源标识
    rpm_trusted: bool                           # 转速来源是否通过实测白名单校验
    allow_steady_feature_calc: bool             # 是否允许进入稳态特征（1X/2X/3X、包络）计算分支
    allow_order_analysis: bool                  # 是否具备阶次与包络靶频计算条件
    frequency_resolution_ok: Optional[bool]     # 当提供波形参数时，频率分辨率与频带是否满足 1X~3X 积分
    dwell_hysteresis_passed: bool               # 是否通过持续时长与死区滞回校验
    last_trusted_diagnosis: Optional[Dict[str, Any]] = None  # 停机/卸载时保留的上次可信诊断快照
    missing_evidence: List[str] = field(default_factory=list)
    audit_trail: List[str] = field(default_factory=list)
    next_check: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def validate_time_alignment(
    sample_time_iso: Optional[str],
    telemetry_time_iso: Optional[str],
    max_lag_sec: float = 300.0,
) -> Tuple[bool, Optional[float], Optional[str]]:
    """
    校验振动采样时刻与工况/转速记录时刻的时间对齐度及有效期。
    """
    if not sample_time_iso or not telemetry_time_iso:
        return True, None, None
    try:
        t_sample = datetime.fromisoformat(str(sample_time_iso).replace("Z", "+00:00"))
        t_tele = datetime.fromisoformat(str(telemetry_time_iso).replace("Z", "+00:00"))
        if (t_sample.tzinfo is None) != (t_tele.tzinfo is None):
            return False, None, "采样时刻与工况记录时区标识不一致，禁止跨时区自动合并"
        lag_sec = abs((t_sample - t_tele).total_seconds())
        if lag_sec > max_lag_sec:
            return False, lag_sec, f"工况/转速记录与波形采样时间差 ({lag_sec:.0f}s) 超出有效期阈值 ({max_lag_sec:.0f}s)"
        return True, lag_sec, None
    except ValueError:
        return False, None, "采样时刻或工况时间戳格式无法解析"


def infer_regime_from_telemetry(
    telemetry: Dict[str, Any],
    config: Optional[RegimeCalibrationConfig] = None,
) -> Tuple[str, str, bool, List[str], List[str]]:
    """
    从现场运行反馈信号（启停、加载阀、压力、功率、电流、流量、阀位、持续时长及前序状态）
    通过死区、滞回和持续时长门控判定当前工况。
    严禁仅凭低振动有效值（如 velocity_rms < 0.1 mm/s）推断停机！
    """
    cfg = config or RegimeCalibrationConfig()
    missing: List[str] = []
    audit: List[str] = []

    run_fb = telemetry.get("run_feedback")        # True / False / "RUN" / "STOP" / None
    load_valve = telemetry.get("load_valve")      # True / False / "LOADED" / "UNLOADED" / None
    pressure = telemetry.get("pressure_mpa")      # float | None
    power_kw = telemetry.get("power_kw")          # float | None
    current_a = telemetry.get("current_a")        # float | None
    flow_m3_h = telemetry.get("flow_m3_h")        # float | None
    valve_pct = telemetry.get("valve_opening_pct")# float | None
    vfd_hz = telemetry.get("vfd_freq_hz")         # float | None
    dwell_sec = telemetry.get("dwell_sec")        # 当前状态已持续秒数
    prev_state = telemetry.get("prev_state")      # 前序工况状态（用于滞回保持）
    is_ramping = telemetry.get("is_ramping", False)
    vib_rms = telemetry.get("velocity_rms_mm_s")

    # 检查是否没有任何运行反馈、仅有振动幅值
    has_any_feedback = any(
        x is not None for x in (run_fb, load_valve, pressure, power_kw, current_a, flow_m3_h, valve_pct, vfd_hz)
    )
    if not has_any_feedback:
        if vib_rms is not None:
            audit.append(f"拦截：仅提供振动幅值 ({vib_rms} mm/s)，无启停/阀门/压力/电流反馈；单凭低幅值不能区分停机、离线与低负载")
        else:
            audit.append("拦截：未提供任何运行反馈字段")
        missing.append("缺少运行状态反馈（启停信号、加载阀/系统压力、流量/阀位或电机电流）")
        return "unknown", "insufficient_evidence", False, missing, audit

    # 1. 明确停机判定（必须有明确的停机反馈信号或断电零电流确认）
    if run_fb in (False, 0, "STOP", "OFF", "off", "停机"):
        audit.append("运行反馈 run_feedback 确认为停机 (off)")
        return "off", "telemetry_feedback", True, missing, audit
    if run_fb is None and current_a is not None and np.isfinite(current_a) and 0 <= current_a <= cfg.current_off_max_a:
        if (power_kw is None or power_kw <= 0.5) and (vfd_hz is None or vfd_hz <= 0.5):
            audit.append(f"电机电流 ({current_a:.2f} A <= {cfg.current_off_max_a} A) 确认为断电停机 (off)")
            return "off", "telemetry_feedback", True, missing, audit

    # 2. 变频加减速或显式瞬态标志判定
    if is_ramping:
        audit.append("检测到变频调速或加卸载斜坡过渡标志 (is_ramping=True) -> 启停瞬态 (transient)")
        return "transient", "telemetry_feedback", False, missing, audit

    # 3. 持续时长门控（刚开机或刚切换加载阀，未满最小稳态持续时间 min_steady_dwell_sec）
    dwell_ok = True
    if dwell_sec is not None and np.isfinite(dwell_sec):
        if dwell_sec < cfg.min_steady_dwell_sec:
            dwell_ok = False
            audit.append(
                f"状态持续时长 ({dwell_sec:.1f}s) 未达到稳态门控下限 ({cfg.min_steady_dwell_sec:.1f}s) -> 判定为启停瞬态 (transient)"
            )
            return "transient", "telemetry_feedback", False, missing, audit

    # 4. 按设备类别执行死区与滞回判定
    cat = cfg.equipment_category.lower()
    candidate_state = "unknown"

    if cat == "screw_compressor" or load_valve is not None or pressure is not None:
        # 螺杆机优先核对加载阀，其次核对压力与有功功率滞回带
        if load_valve in (True, 1, "LOADED", "OPEN", "加载"):
            candidate_state = "steady"
            audit.append("螺杆机加载阀为开启状态 (load_valve=LOADED) -> 稳态加载 (steady)")
        elif load_valve in (False, 0, "UNLOADED", "CLOSED", "卸载"):
            candidate_state = "unloaded"
            audit.append("螺杆机加载阀为关闭状态 (load_valve=UNLOADED) -> 卸载 (unloaded)")
        elif pressure is not None and np.isfinite(pressure):
            if pressure >= cfg.pressure_load_min_mpa:
                candidate_state = "steady"
                audit.append(f"系统压力 ({pressure:.2f} MPa >= {cfg.pressure_load_min_mpa} MPa) -> 稳态加载 (steady)")
            elif pressure <= cfg.pressure_unload_max_mpa:
                candidate_state = "unloaded"
                audit.append(f"系统压力 ({pressure:.2f} MPa <= {cfg.pressure_unload_max_mpa} MPa) -> 卸载 (unloaded)")
            else:
                # 处于滞回死区 [pressure_unload_max_mpa, pressure_load_min_mpa]
                if prev_state in ("steady", "unloaded"):
                    candidate_state = prev_state
                    audit.append(f"系统压力 ({pressure:.2f} MPa) 处于滞回保持区，维持前序状态 ({prev_state})")
                else:
                    candidate_state = "transient"
                    audit.append(f"系统压力 ({pressure:.2f} MPa) 处于加卸载过渡死区且无前序稳态 -> 启停瞬态 (transient)")
        elif power_kw is not None and np.isfinite(power_kw):
            if power_kw >= cfg.power_loaded_min_kw:
                candidate_state = "steady"
                audit.append(f"有功功率 ({power_kw:.1f} kW >= {cfg.power_loaded_min_kw} kW) -> 稳态加载 (steady)")
            elif power_kw <= cfg.power_unloaded_max_kw:
                candidate_state = "unloaded"
                audit.append(f"有功功率 ({power_kw:.1f} kW <= {cfg.power_unloaded_max_kw} kW) -> 卸载 (unloaded)")
            else:
                candidate_state = prev_state if prev_state in ("steady", "unloaded") else "transient"
                audit.append(f"有功功率 ({power_kw:.1f} kW) 处于滞回区 -> {candidate_state}")

    if candidate_state == "unknown" and (cat == "pump_group" or flow_m3_h is not None or valve_pct is not None or current_a is not None):
        # 泵组核对流量、出口阀位与带载电流
        if flow_m3_h is not None and np.isfinite(flow_m3_h):
            if flow_m3_h >= cfg.flow_loaded_min_m3_h:
                candidate_state = "steady"
                audit.append(f"泵组流量 ({flow_m3_h:.1f} m³/h >= {cfg.flow_loaded_min_m3_h} m³/h) -> 稳态加载 (steady)")
            elif flow_m3_h >= 0:
                candidate_state = "unloaded"
                audit.append(f"泵组低流量旁通/闷泵 ({flow_m3_h:.1f} m³/h) -> 卸载/轻载 (unloaded)")
        elif valve_pct is not None and np.isfinite(valve_pct):
            if valve_pct >= cfg.valve_loaded_min_pct:
                candidate_state = "steady"
                audit.append(f"泵组出口阀开度 ({valve_pct:.1f}%) -> 稳态加载 (steady)")
            else:
                candidate_state = "unloaded"
                audit.append(f"泵组出口阀关小 ({valve_pct:.1f}%) -> 卸载 (unloaded)")
        elif current_a is not None and np.isfinite(current_a):
            if current_a >= cfg.current_loaded_min_a:
                candidate_state = "steady"
                audit.append(f"电机带载电流 ({current_a:.1f} A >= {cfg.current_loaded_min_a} A) -> 稳态加载 (steady)")
            elif current_a > cfg.current_off_max_a:
                candidate_state = "unloaded"
                audit.append(f"电机空载电流 ({current_a:.1f} A) -> 卸载 (unloaded)")

    # 若仅有 run_feedback=True 但无负载细分指标（加载阀/压力/功率/流量），不可盲目假定为满载稳态
    if candidate_state == "unknown":
        if run_fb in (True, 1, "RUN", "ON", "运行"):
            audit.append("仅有启停信号 (run_feedback=RUN)，缺少加载阀/压力/电流/流量区分稳态加载与卸载")
            missing.append("已确认开机，但缺少区分稳态加载与卸载的负载反馈（加载阀、压力、电流或流量）")
        else:
            missing.append("现有运行反馈不足以判定稳态工况")
        return "unknown", "insufficient_evidence", False, missing, audit

    return candidate_state, "telemetry_feedback", dwell_ok, missing, audit


def speed_context(
    state: Optional[str],
    rpm: Optional[float],
    source: Optional[str],
    *,
    return_detail: bool = False,
    telemetry: Optional[Dict[str, Any]] = None,
    config: Optional[RegimeCalibrationConfig] = None,
    fs: Optional[float] = None,
    n_samples: Optional[int] = None,
    velocity_band: Optional[Sequence[float]] = None,
    sample_time: Optional[str] = None,
    telemetry_time: Optional[str] = None,
    last_trusted_diagnosis: Optional[Dict[str, Any]] = None,
) -> Any:
    """
    核心算子 01：工况与转频算子 (`speed_context`)。

    - 当 `return_detail=False`（默认，保持与 `src/check.py` 和 `src/replay.py` 100% 兼容）时：
      仅在 `state in {"steady", "unloaded"}` 且 `source` 属于实测来源 (`{"tachometer", "encoder", "vfd_verified", "plc_verified"}`)
      且 `rpm > 0` 时返回转频 `fr = rpm / 60.0` (Hz)；否则严格返回 `None`（额定转速 `nameplate` 绝不代填）。
    - 当 `return_detail=True` 时：
      返回完整的 `RegimeSpeedResult` 结构化审计对象。
    """
    cfg = config or RegimeCalibrationConfig()
    audit: List[str] = []
    missing: List[str] = []
    dwell_passed = True
    regime_source = "explicit_state"

    # Step 1: 时间对齐与有效期校验
    time_ok, lag_sec, time_err = validate_time_alignment(sample_time, telemetry_time, cfg.max_telemetry_lag_sec)
    if not time_ok and time_err:
        audit.append(f"时间对齐校验失败：{time_err}")
        missing.append(time_err)

    # Step 2: 确定工况状态 (优先使用多源遥测状态机，或校验显式传入的 state)
    resolved_state: str
    if not time_ok:
        resolved_state = "unknown"
        regime_source = "insufficient_evidence"
        dwell_passed = False
    elif telemetry is not None:
        resolved_state, regime_source, dwell_passed, tele_missing, tele_audit = infer_regime_from_telemetry(telemetry, cfg)
        missing.extend(tele_missing)
        audit.extend(tele_audit)
    elif state in CANONICAL_STATES and state != "unknown":
        resolved_state = str(state)
        audit.append(f"接收已核实的工况状态标签: {resolved_state} ({STATE_LABELS_ZH[resolved_state]})")
    else:
        resolved_state = "unknown"
        regime_source = "insufficient_evidence"
        dwell_passed = False
        missing.append("缺少有效工况状态标识（需提供稳态加载/卸载/启停/停机反馈）")
        audit.append(f"未知或缺失工况状态 ({state!r}) -> 归为 unknown")

    # Step 3: 实测转速来源白名单与数值有效性校验
    fr_hz: Optional[float] = None
    rpm_trusted = False
    rpm_val: Optional[float] = None

    if rpm is not None and isinstance(rpm, (int, float, np.number)) and np.isfinite(rpm):
        rpm_val = float(rpm)

    if resolved_state not in {"steady", "unloaded"}:
        audit.append(f"当前处于「{STATE_LABELS_ZH.get(resolved_state, '未知')}」状态，不生成机械转频 f_r")
    else:
        if source in TRUSTED_RPM_SOURCES:
            rpm_trusted = True
            if rpm_val is not None and 0 < rpm_val <= cfg.max_physical_rpm:
                fr_hz = rpm_val / 60.0
                audit.append(f"实测转速准入通过：来源={source}, RPM={rpm_val:.1f} r/min -> 转频 f_r={fr_hz:.3f} Hz")
            else:
                missing.append("实测转速数值缺失或超出合理物理范围")
                audit.append(f"实测转速数值无效: rpm={rpm!r}")
        else:
            reason = REJECTED_RPM_SOURCE_REASONS.get(source, f"不受信任的转速来源 ({source!r})，仅准入实测转速计/编码器/已标定反馈")
            missing.append(f"缺少可信实测转速（{reason}）")
            audit.append(f"转速来源拦截：{reason}")

    # Step 4: 阶次分辨率与分析频带可行性校验 (当提供 fs, n_samples, velocity_band 时)
    freq_res_ok: Optional[bool] = None
    if fr_hz is not None and fs is not None and n_samples is not None and velocity_band is not None:
        if fs > 0 and n_samples >= 64 and len(velocity_band) == 2:
            df = float(fs) / float(n_samples)
            lo, hi = float(velocity_band[0]), float(velocity_band[1])
            if fr_hz > 4.0 * df and (fr_hz - 2.0 * df >= lo) and (3.0 * fr_hz + 2.0 * df <= hi) and hi <= fs / 2.0:
                freq_res_ok = True
                audit.append(f"阶次分辨率校验通过：df={df:.3f} Hz, 1X~3X ([{fr_hz:.1f}, {3*fr_hz:.1f}] Hz) 完整位于通带 [{lo}, {hi}] Hz 内")
            else:
                freq_res_ok = False
                missing.append(f"频率分辨率 (df={df:.2f}Hz) 或指定频带 ([{lo},{hi}]Hz) 无法覆盖 1X~3X 阶次积分窗")
                audit.append(f"阶次分辨率/频带不足：fr={fr_hz:.2f}Hz, df={df:.2f}Hz, band=[{lo},{hi}]Hz")

    allow_steady_calc = (resolved_state == "steady") and (fr_hz is not None) and (freq_res_ok is not False)
    allow_order = (resolved_state in {"steady", "unloaded"}) and (fr_hz is not None) and (freq_res_ok is not False)

    # Step 5: 构造停机/缺证/复核的下一步行动指引
    if resolved_state == "off":
        if last_trusted_diagnosis:
            next_check = (
                f"设备当前已确认停机；保留上次可信诊断快照（发生于 {last_trusted_diagnosis.get('time', '历史窗口')}），"
                "采集时间与EAM工单状态独立，待开机稳态后复测。"
            )
        else:
            next_check = "核对运行反馈与上次有效诊断，保留待处理事件；本算子不在停机态计算阶次特征。"
    elif resolved_state in {"transient", "unloaded"}:
        next_check = f"当前处于{STATE_LABELS_ZH[resolved_state]}阶段，不与满载稳态基线直接合并比较；待进入稳态加载且持续满 {cfg.min_steady_dwell_sec:.0f}s 后采集中断或复测。"
    elif not allow_steady_calc:
        next_check = "补齐上述运行反馈或可信实测转速证据后，再执行稳态阶次与包络算子。"
    else:
        next_check = "工况与实测转频已准入，可继续执行 1X~3X 阶次能量与轴承包络解调算子。"

    if not return_detail:
        return fr_hz

    return RegimeSpeedResult(
        state=resolved_state,
        state_label_zh=STATE_LABELS_ZH.get(resolved_state, "工况未知"),
        regime_source=regime_source,
        fr_hz=round(fr_hz, 4) if fr_hz is not None else None,
        rpm_input=rpm_val,
        rpm_source=source,
        rpm_trusted=rpm_trusted,
        allow_steady_feature_calc=allow_steady_calc,
        allow_order_analysis=allow_order,
        frequency_resolution_ok=freq_res_ok,
        dwell_hysteresis_passed=dwell_passed,
        last_trusted_diagnosis=last_trusted_diagnosis if resolved_state in {"off", "unloaded", "transient"} else None,
        missing_evidence=missing,
        audit_trail=audit,
        next_check=next_check,
    )


def evaluate_regime_and_speed(
    record: Dict[str, Any],
    config: Optional[RegimeCalibrationConfig] = None,
) -> RegimeSpeedResult:
    """
    面向事件记录字典 (`events.json` 或生产遥测报文) 的一站式工况与转频评估入口。
    """
    wave = record.get("wave") or {}
    fs = wave.get("fs")
    n_samples = wave.get("n_samples", 16384 if fs == 8192 else None)
    return speed_context(
        state=record.get("state"),
        rpm=record.get("rpm"),
        source=record.get("rpm_source"),
        return_detail=True,
        telemetry=record.get("telemetry"),
        config=config,
        fs=fs,
        n_samples=n_samples,
        velocity_band=record.get("velocity_band"),
        sample_time=wave.get("time") or record.get("time"),
        telemetry_time=(record.get("telemetry") or {}).get("time") or record.get("time"),
        last_trusted_diagnosis=record.get("last_trusted_diagnosis"),
    )