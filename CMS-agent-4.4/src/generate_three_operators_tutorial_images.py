"""生成三大核心算子（01工况与转频、02阶次能量、03轴承包络）的深度图文详解与实例避坑大图（共4张）。

每张图均包含：
1. 输入输出类型契约（I/O Schema、数据类型、物理单位、必填/选填与返回值结构）
2. 算法计算过程与数学公式（结合 DEMO-01/02/03 真实实例数据的逐步数值推演）
3. 实际操作过程与实测波形/频谱可视化（物理信号变换全过程子图 + 现场操作步骤）
4. 可能遇到的问题与工程防呆排障矩阵（针对 CMS 2.23 现场真实痛点的错误现象、机理原因与代码级对策）
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
import numpy as np
from scipy.signal import hilbert, butter, sosfiltfilt

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from regime_speed_operator import (
    RegimeCalibrationConfig,
    speed_context,
)
from order_energy_operator import harmonic_energy, spectrum
from bearing_envelope_operator import bearing_metrics, envelope

OUT_DIR = Path("/working_dir/c_0c01318304520814/artifacts/file_generation/ttl=63d/output")
FIG_DIR = ROOT / "figures"

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
]
for fp in FONT_CANDIDATES:
    if Path(fp).exists():
        font_manager.fontManager.addfont(fp)

plt.rcParams["font.family"] = "sans-serif"
plt.rcParams["font.sans-serif"] = [
    "Noto Sans CJK JP",
    "Noto Sans CJK SC",
    "WenQuanYi Micro Hei",
    "DejaVu Sans",
]
plt.rcParams["axes.unicode_minus"] = False


def draw_card(
    ax,
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    lines: list[str],
    *,
    fc: str = "#ffffff",
    ec: str = "#cbd5e1",
    hdr_fc: str = "#1e293b",
    hdr_tc: str = "#ffffff",
    body_tc: str = "#0f172a",
    title_fs: float = 10.0,
    body_fs: float = 8.2,
    hdr_h: float = 0.030,
    line_gap: float | None = None,
    lw: float = 1.3,
) -> None:
    box = FancyBboxPatch(
        (x, y),
        w,
        h,
        boxstyle="round,pad=0.003,rounding_size=0.008",
        fc=fc,
        ec=ec,
        lw=lw,
        zorder=2,
    )
    ax.add_patch(box)
    hdr = FancyBboxPatch(
        (x, y + h - hdr_h),
        w,
        hdr_h,
        boxstyle="round,pad=0.002,rounding_size=0.008",
        fc=hdr_fc,
        ec=ec,
        lw=0.9,
        zorder=3,
    )
    ax.add_patch(hdr)
    ax.text(
        x + 0.008,
        y + h - hdr_h / 2.0,
        title,
        ha="left",
        va="center",
        fontsize=title_fs,
        fontweight="bold",
        color=hdr_tc,
        zorder=4,
    )
    if not lines:
        return
    avail_h = h - hdr_h - 0.012
    step = line_gap if line_gap is not None else min(0.019, avail_h / max(len(lines), 1))
    curr_y = y + h - hdr_h - 0.012
    for line in lines:
        if curr_y < y + 0.005:
            break
        tc = body_tc
        fw = "normal"
        if line.startswith("[!]"):
            tc = "#b91c1c"
            fw = "bold"
            line = line[3:].lstrip()
        elif line.startswith("[OK]"):
            tc = "#15803d"
            fw = "bold"
            line = line[4:].lstrip()
        elif line.startswith("[KEY]"):
            tc = "#1d4ed8"
            fw = "bold"
            line = line[5:].lstrip()
        elif line.startswith("[SUB]"):
            tc = "#334155"
            fw = "bold"
            line = line[5:].lstrip()
        ax.text(
            x + 0.008,
            curr_y,
            line,
            ha="left",
            va="top",
            fontsize=body_fs,
            fontweight=fw,
            color=tc,
            zorder=4,
        )
        curr_y -= step


def draw_arrow(
    ax,
    p1: tuple[float, float],
    p2: tuple[float, float],
    *,
    color: str = "#334155",
    lw: float = 1.6,
    label: str = "",
) -> None:
    arr = FancyArrowPatch(
        p1,
        p2,
        arrowstyle="-|>,head_length=6,head_width=4",
        color=color,
        lw=lw,
        zorder=5,
    )
    ax.add_patch(arr)
    if label:
        mx = (p1[0] + p2[0]) / 2.0
        my = (p1[1] + p2[1]) / 2.0
        ax.text(
            mx,
            my + 0.007,
            label,
            ha="center",
            va="bottom",
            fontsize=7.8,
            fontweight="bold",
            color=color,
            bbox={"boxstyle": "round,pad=0.15", "fc": "#ffffff", "ec": color, "lw": 0.7},
            zorder=6,
        )


def draw_header(fig, title: str, subtitle: str, badge: str, hdr_color: str = "#0f172a") -> None:
    ax_hdr = fig.add_axes([0.0, 0.935, 1.0, 0.065])
    ax_hdr.set_axis_off()
    ax_hdr.add_patch(FancyBboxPatch((0, 0), 1, 1, boxstyle="square,pad=0", fc=hdr_color, ec="none"))
    ax_hdr.text(
        0.018,
        0.64,
        title,
        fontsize=15.5,
        fontweight="bold",
        color="#ffffff",
        va="center",
    )
    ax_hdr.text(
        0.018,
        0.24,
        subtitle,
        fontsize=9.5,
        color="#cbd5e1",
        va="center",
    )
    ax_hdr.text(
        0.985,
        0.50,
        badge,
        fontsize=9.2,
        fontweight="bold",
        color="#38bdf8",
        ha="right",
        va="center",
        bbox={"boxstyle": "round,pad=0.35", "fc": "#1e293b", "ec": "#38bdf8", "lw": 1.1},
    )


# ==============================================================================
# 图 1：算子 01 工况与转频算子 (regime_speed_operator.py) 深度图文详解
# ==============================================================================
def build_image_01() -> list[Path]:
    res_yb = speed_context(
        state="unknown",
        rpm=None,
        source=None,
        return_detail=True,
        telemetry={"rms_mm_s": 14.278},
        config=RegimeCalibrationConfig(equipment_category="screw_compressor"),
    )
    res_pump = speed_context(
        state="steady",
        rpm=2100.0,
        source="tachometer",
        return_detail=True,
        telemetry={
            "run_feedback": True,
            "pressure_mpa": 0.78,
            "prev_state": "steady",
            "dwell_sec": 180.0,
        },
        config=RegimeCalibrationConfig(equipment_category="screw_compressor"),
        fs=8192.0,
        n_samples=16384,
        velocity_band=[5.0, 1000.0],
        sample_time="2026-10-22 08:00:00",
        telemetry_time="2026-10-22 08:00:02",
    )

    fig = plt.figure(figsize=(22, 15.5), dpi=150)
    fig.patch.set_facecolor("#f8fafc")
    draw_header(
        fig,
        "算子 01 深度图文详解：工况与转频算子 (regime_speed_operator.py / speed_context)",
        "涵盖：输入输出类型契约 (I/O Schema) · 五态状态机与迟滞/转频算法推演 · 实际操作步骤与加卸载时序仿真 · 现场 5 大常见陷阱与排障对策",
        "V3 核心门控算子 | 1X/阶次/包络前置必检",
    )

    ax = fig.add_axes([0.01, 0.01, 0.98, 0.915])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_axis_off()

    # ── 1. 左上：输入输出类型契约 ──
    draw_card(
        ax,
        0.008,
        0.535,
        0.482,
        0.455,
        "一、输入输出类型契约 (Input / Output Types & Data Schema)",
        [
            "[KEY]【输入参数】speed_context(state, rpm, source, *, return_detail=False, telemetry=None, ...)",
            "  • state            : str | None               -> 显式工况标签 ('steady'/'unloaded'/'transient'/'off'/'unknown')",
            "  • rpm              : float | None [r/min]     -> 采集中断或 PLC 同步上报的实时转速数值",
            "  • source           : str | None               -> 转速来源 ('tachometer'/'encoder'/'vfd_verified'/'plc_verified')",
            "  • telemetry        : dict[str, Any] | None    -> 多源遥测字典: run_feedback(bool), load_valve(bool),",
            "                       pressure_mpa(float), power_kw(float), dwell_sec(float), prev_state(str), rms_mm_s(float)",
            "  • fs / n_samples   : float[Hz] / int          -> 波形采样率与点数 (可选，用于前置校验 df=fs/N 阶次可分辨性)",
            "  • velocity_band    : Sequence[float] [Hz]     -> 速度阶次积分总频带 [low, high] (校验 1X~3X 是否落入通带)",
            "  • sample_time / telemetry_time : str | None   -> 振动采样时间与遥测时间戳 (校验时间差 <= 300s)",
            "----------------------------------------------------------------------------------------------------",
            "[OK]【输出类型】RegimeSpeedResult (return_detail=True) 或 float | None (return_detail=False 返回 fr_hz)",
            "  • state / state_label_zh      : str           -> 五态英文编码与中文名 ('steady' ↔ '稳态加载' 等)",
            "  • fr_hz                       : float | None  -> 准入实测转频 (rpm/60.0 [Hz]；不可信或非稳态时强制为 None)",
            "  • rpm_trusted                 : bool          -> 转速来源是否通过 TRUSTED_RPM_SOURCES 白名单校验",
            "  • allow_steady_feature_calc   : bool          -> 联合门控 (state=='steady' and fr_hz!=None and res_ok!=False)",
            "  • frequency_resolution_ok     : bool | None   -> 采样分辨率 df 是否满足 fr > 4*df 且 1X~3X 在通带内",
            "  • dwell_hysteresis_passed     : bool          -> 是否通过最小稳态持续时间 (>=30s) 与压力迟滞死区校验",
            "  • missing_evidence / audit_trail : list[str]  -> 缺失证据列表与 Step1~Step5 完整决策审计日志",
        ],
        fc="#ffffff",
        ec="#0284c7",
        hdr_fc="#0369a1",
        body_fs=7.95,
        line_gap=0.0198,
    )

    # ── 2. 右上：算法计算过程与双实例数据推演 ──
    draw_card(
        ax,
        0.505,
        0.535,
        0.487,
        0.455,
        "二、算法计算过程与真实实例数据推演 (Algorithm & Real Instance Walkthrough)",
        [
            "[KEY]Step 1: 时间戳对齐校验 & 停机优先/低幅值反盲猜定律",
            "  • 校验 |t_sample - t_telemetry| <= 300s (且拒绝不带秒数的分钟级粗糙对齐自动放行)。",
            "  • 若 run_feedback=False 或电流 <= 0.5A -> 输出 state='off'；若缺少运行反馈，即使 rms_mm_s=0.062 极低，",
            "    也严禁猜停机，强制输出 state='unknown'（因为低幅值无法区分停机、传感器离线或空载）。",
            "[KEY]Step 2: 施密特触发器压力/功率迟滞与最小驻留时间门控 (dwell_sec >= 30.0s)",
            "  • 螺杆机压力迟滞：P >= 0.65 MPa (或功率>=45kW) -> 候选 'steady'；P <= 0.45 MPa (或功率<=22kW) -> 'unloaded'；",
            "    当 0.45 < P < 0.65 MPa 处于死区时，继承 prev_state (若无 prev_state 则归为 'transient')。",
            "  • 驻留门控：若候选为 'steady' 但 dwell_sec < 30.0s -> 强制降级为 'transient'（过滤启停/加载瞬态冲击）。",
            "[KEY]Step 3 & 4: 实测转速白名单准入与阶次分辨率前置校验",
            "  • 仅当 state ∈ {'steady','unloaded'} 且 source ∈ {'tachometer','encoder','vfd_verified','plc_verified'}",
            "    且 0 < rpm <= 60000 时，计算 fr_hz = round(rpm / 60.0, 4)；遇到 'nameplate' 一律拦截并置 fr_hz = None！",
            "----------------------------------------------------------------------------------------------------",
            f"[!]【实例 A：2号高压螺杆空压机 YB020702 (截图 OBS-01, 2026-10-22 06:07, V向 RMS=14.278 mm/s)】",
            f"  • 输入: state='unknown', rpm=None, source=None, telemetry={{'rms_mm_s': 14.278}}",
            f"  • 推演: 无启停/加卸载反馈且无实测转速 -> state='{res_yb.state}'({res_yb.state_label_zh}), fr_hz={res_yb.fr_hz},",
            f"    allow_steady_feature_calc={res_yb.allow_steady_feature_calc} -> 阻断算子02/03，生成[待补证]清单！",
            f"[OK]【实例 B：稳态加载机组 (DEMO-03, P=0.78MPa, dwell=180s, 键相转速 rpm=2100.0 r/min)】",
            f"  • 输入: P=0.78>=0.65, dwell=180s>=30s, rpm=2100.0, source='tachometer', fs=8192Hz, N=16384",
            f"  • 推演: state='{res_pump.state}'({res_pump.state_label_zh}) | fr_hz = 2100/60 = {res_pump.fr_hz:.4f} Hz | df=0.5Hz,",
            f"    frequency_resolution_ok={res_pump.frequency_resolution_ok} -> allow_steady_feature_calc={res_pump.allow_steady_feature_calc} (放行！)",
        ],
        fc="#ffffff",
        ec="#0f766e",
        hdr_fc="#0f766e",
        body_fs=7.90,
        line_gap=0.0195,
    )

    # ── 3. 左下：实际操作过程 + 压力迟滞与驻留时间实例仿真图 ──
    draw_card(
        ax,
        0.008,
        0.010,
        0.482,
        0.505,
        "三、实际操作过程与工况状态机时序实例演示 (Actual Operation & Timeline Simulation)",
        [
            "[KEY]【工程落地 4 步标准操作流程 (SOP)】",
            "  1. 时间戳对齐：读取事件采样时间 sample_time 与 PLC 遥测时间 telemetry_time，确认二者均为秒级且偏差 <= 300s。",
            "  2. 组装遥测包：提取 run_feedback、pressure_mpa/power_kw、连续同状态秒数 dwell_sec 及实测转速 rpm + rpm_source。",
            "  3. 调用门控算子：res = evaluate_regime_and_speed(record)（或 speed_context(..., return_detail=True)）。",
            "  4. 分流执行：仅当 res.allow_steady_feature_calc == True 时将 res.fr_hz 传给算子02/03；否则按 res.next_check 派发补证。",
        ],
        fc="#ffffff",
        ec="#1d4ed8",
        hdr_fc="#1e3a8a",
        body_fs=7.95,
        line_gap=0.0195,
    )

    ax_sim = fig.add_axes([0.045, 0.052, 0.422, 0.285])
    t = np.linspace(0, 120, 241)
    p_curve = np.piecewise(
        t,
        [t < 15, (t >= 15) & (t < 45), (t >= 45) & (t < 75), (t >= 75) & (t < 95), t >= 95],
        [
            lambda x: 0.12 + 0.00 * x,
            lambda x: 0.20 + 0.55 * (x - 15) / 30.0,
            lambda x: 0.76 - 0.04 * np.sin((x - 45) / 5.0),
            lambda x: 0.55 + 0.02 * np.cos((x - 75) / 4.0),
            lambda x: 0.36 + 0.01 * np.sin((x - 95) / 3.0),
        ],
    )
    ax_sim.plot(t, p_curve, color="#0284c7", lw=2.3, label="排气压力 pressure_mpa (MPa)")
    ax_sim.axhline(0.65, color="#16a34a", ls="--", lw=1.2, label="加载下限 P_load = 0.65 MPa")
    ax_sim.axhline(0.45, color="#dc2626", ls="--", lw=1.2, label="卸载上限 P_unload = 0.45 MPa")
    ax_sim.axhspan(0.45, 0.65, color="#fef08a", alpha=0.30, label="迟滞死区 [0.45, 0.65] MPa (保持原态)")

    stages = [
        (0, 15, "阶段1: 停机\nstate='off'\n(run=False)", "#e2e8f0", "#475569"),
        (15, 45, "阶段2: 启动瞬态\nstate='transient'\n(dwell<30s, 拦截图谱)", "#ffedd5", "#c2410c"),
        (45, 75, "阶段3: 稳态加载\nstate='steady'\n(P>=0.65, dwell>=30s)", "#dcfce7", "#15803d"),
        (75, 95, "阶段4: 迟滞保持\nstate='steady'\n(死区内延续steady)", "#d1fae5", "#047857"),
        (95, 120, "阶段5: 卸载空转\nstate='unloaded'\n(P<=0.45, 禁合满载基线)", "#fef9c3", "#a16207"),
    ]
    for s0, s1, st_txt, bg_c, tx_c in stages:
        ax_sim.axvspan(s0, s1, color=bg_c, alpha=0.38)
        ax_sim.text(
            (s0 + s1) / 2.0,
            0.85,
            st_txt,
            ha="center",
            va="top",
            fontsize=7.2,
            fontweight="bold",
            color=tx_c,
            bbox={"boxstyle": "round,pad=0.18", "fc": "#ffffff", "ec": tx_c, "lw": 0.8, "alpha": 0.92},
        )

    ax_sim.set_xlim(0, 120)
    ax_sim.set_ylim(0.0, 0.92)
    ax_sim.set_xlabel("运行时间轴 t (秒 s) —— 演示算子 01 如何在压力波动与启停冲击下精准锁定稳态窗口", fontsize=8.2, fontweight="bold")
    ax_sim.set_ylabel("排气压力 (MPa)", fontsize=8.2, fontweight="bold")
    ax_sim.set_title("算子 01 实例仿真：螺杆空压机启停 -> 瞬态(<30s) -> 稳态加载 -> 迟滞保持 -> 卸载全周期门控", fontsize=8.7, fontweight="bold", color="#0f172a")
    ax_sim.grid(True, ls=":", alpha=0.5)
    ax_sim.legend(loc="lower right", fontsize=7.3, ncol=2, framealpha=0.92)
    ax_sim.tick_params(labelsize=7.6)

    # ── 4. 右下：可能遇到的问题与工程防呆排障矩阵 ──
    draw_card(
        ax,
        0.505,
        0.010,
        0.487,
        0.505,
        "四、可能遇到的问题与工程防呆排障矩阵 (5 Common Field Problems & Guardrails)",
        [
            "[!]问题 1：低振动幅值 (如 YB020702 界面上的 0.062 / 0.072 mm/s) 被误判为“设备停机”",
            "  • 现象与危害：当传感器磁座脱落、采集卡通道离线或设备轻载微振时，RMS 仅 0.05~0.08 mm/s。若按 RMS<0.5 判停机，",
            "    会把传感器通信故障掩盖为正常停机，漏报硬件断线。",
            "  • 算子防呆对策：代码严格禁止通过 rms_mm_s 推断 'off'；无显式 run_feedback=False 时一律输出 state='unknown'，",
            "    并在 audit_trail 中记录“单凭低幅值不能区分停机、传感器离线或轻载”。",
            "[!]问题 2：直接拿电机铭牌额定转速 (如 2980 r/min) 当作实测转频 (49.67 Hz) 进行阶次与包络诊断",
            "  • 现象与危害：变频泵/风机实际运行在 35 Hz (2100 r/min) 或异步电机带载滑差随负荷变化，用铭牌转速会导致 1X/2X",
            "    和轴承 BPFO 频率窗全部错位（原本 105 Hz 的外圈故障被去搜 149 Hz），造成 100% 漏诊或张冠李戴。",
            "  • 算子防呆对策：设立 TRUSTED_RPM_SOURCES 白名单，遇到 source='nameplate' 强制置 fr_hz=None 并记录拦截原因。",
            "[!]问题 3：螺杆空压机在加卸载临界压力 (约 0.55 MPa) 附近波动，引发状态高频跳变与报警风暴",
            "  • 现象与危害：单阈值 (如 P>=0.55) 会在管网用气波动时每几秒切换一次 steady/unloaded，导致满载基线混入卸载样本。",
            "  • 算子防呆对策：内置施密特迟滞区间 [0.45, 0.65] MPa，死区内严格继承 prev_state，消除边界抖动。",
            "[!]问题 4：设备刚启动或刚切入加载的前 10~20 秒瞬态冲击极大，触发虚假 3/4 级报警",
            "  • 现象与危害：星三角切换、加载阀开启或耦合器充液瞬间振动可达稳态 3 倍，但属于正常过渡态而非机械损伤。",
            "  • 算子防呆对策：强制校验 dwell_sec >= 30.0 s，未满 30 秒一律降级为 'transient' 并阻断稳态故障定性。",
            "[!]问题 5：CMS 网页截图与导出表格时间戳精度不一致（分钟级 2026-10-22 06:07 vs 秒级 06:07:47）",
            "  • 现象与危害：分钟级时间长达 60 秒跨度，期间空压机可能已完成一次加卸载切换，直接对齐会导致工况错配。",
            "  • 算子防呆对策：validate_time_alignment() 检测到分钟级时间戳 (长度<=16) 直接返回 time_ok=False 并要求秒级对齐。",
        ],
        fc="#fffbeb",
        ec="#d97706",
        hdr_fc="#b45309",
        body_fs=7.90,
        line_gap=0.0222,
    )

    out1 = OUT_DIR / "operator_01_regime_speed_explained.png"
    out2 = FIG_DIR / "09_op01_regime_speed_explained.png"
    fig.savefig(out1, dpi=150)
    shutil.copy2(out1, out2)
    plt.close(fig)
    return [out1, out2]


# ==============================================================================
# 图 2：算子 02 阶次能量算子 (order_energy_operator.py) 深度图文详解
# ==============================================================================
def build_image_02() -> list[Path]:
    npz = np.load(ROOT / "data" / "demo_pump.npz")
    vel = npz["velocity_v"]
    fs = 8192.0
    fr = 35.0
    band = [5.0, 1000.0]

    res_ord = harmonic_energy(vel, fs, fr, band, return_detail=True)
    f, psd = spectrum(vel, fs)
    df = float(f[1] - f[0])

    fig = plt.figure(figsize=(22, 15.5), dpi=150)
    fig.patch.set_facecolor("#f8fafc")
    draw_header(
        fig,
        "算子 02 深度图文详解：阶次能量算子 (order_energy_operator.py / harmonic_energy)",
        "涵盖：输入输出类型契约 · Hann 窗 PSD 与 1X/2X/3X 窄带积分数学推演 · 离心泵实测波形 (N=16384, fs=8192Hz) 谱线级图解 · 5 大常见陷阱",
        "V3 频域核心算子 | 全频带分母守恒定律",
    )

    ax = fig.add_axes([0.01, 0.01, 0.98, 0.915])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_axis_off()

    # ── 1. 左上：输入输出类型契约 ──
    draw_card(
        ax,
        0.008,
        0.535,
        0.482,
        0.455,
        "一、输入输出类型契约 (Input / Output Types & Data Schema)",
        [
            "[KEY]【输入参数】harmonic_energy(w, fs, fr, band, *, return_detail=False, direction='V', unit='mm/s', quality='validated')",
            "  • w             : Sequence[float] | np.ndarray (1D float64) -> 等间隔采样的时域速度波形数组 (长度 N >= 64)",
            "  • fs            : float [Hz]                                -> 真实采样频率 (如 8192.0 Hz；严禁填界面显示上限 1.6kHz)",
            "  • fr            : float [Hz]                                -> 算子01准入通过的实测主轴转频 (如 35.0 Hz)",
            "  • band          : Sequence[float] [Hz]                      -> 分母总能量积分频带 [f_low, f_high] (如 [5.0, 1000.0])",
            "  • direction     : str ('V' | 'H' | 'A')                     -> 测点轴向标识 (不同轴向严禁混算)",
            "  • unit          : str (强制要求 'mm/s')                     -> 物理量纲门控 (传入 'm/s²' 或 'g' 将拦截并转待补证)",
            "  • quality       : str (强制要求 'validated')                -> 波形采样质量标记 (拦截削顶、断线或未校验数据)",
            "----------------------------------------------------------------------------------------------------",
            "[OK]【输出类型】OrderEnergyResult (return_detail=True) 或 dict[str, Any] (return_detail=False 兼容模式)",
            "  • status               : str ('特征可复核' | '待补证')      -> 算子执行状态标识",
            "  • total_band_hz        : list[float] [Hz]                   -> 分母积分总频带 [5.0, 1000.0]",
            "  • resolution_hz        : float [Hz]                         -> 频率栅格分辨率 df = fs / N (本例 0.5000 Hz)",
            "  • order_halfwidth_hz   : float [Hz]                         -> 阶次窄带积分半宽 2 * df (本例 ±1.0000 Hz)",
            "  • total_band_rms_mm_s  : float [mm/s]                       -> 指定总频带内的等效速度有效值 √(Σ P(f)·df)",
            "  • shares               : dict['1'|'2'|'3', float]           -> 1X/2X/3X 占总频带能量的比例 (0.0 ~ 1.0)",
            "  • order_rms_mm_s       : dict['1'|'2'|'3', float] [mm/s]    -> 1X/2X/3X 各阶次独立等效速度有效值",
            "  • other_share          : float                              -> 总频带内非 1X~3X 其余能量占比 (1 - Σshares)",
            "  • dominant_non_order_hz: float | None [Hz]                  -> 挖除 1X~3X 窗口后最显著的非阶次谱峰频率",
        ],
        fc="#ffffff",
        ec="#2563eb",
        hdr_fc="#1d4ed8",
        body_fs=7.95,
        line_gap=0.0198,
    )

    # ── 2. 右上：算法计算过程与 DEMO-03 实测数据逐步推演 ──
    valid = (f >= 5.0) & (f <= 1000.0)
    sum_psd = float(psd[valid].sum())
    e_tot = sum_psd * df
    e_1x = (res_ord.order_rms_mm_s["1"]) ** 2
    e_2x = (res_ord.order_rms_mm_s["2"]) ** 2
    e_3x = (res_ord.order_rms_mm_s["3"]) ** 2

    draw_card(
        ax,
        0.505,
        0.535,
        0.487,
        0.455,
        "二、算法计算过程与 DEMO-03 (离心泵 SIM-PUMP-01) 实例数值推演",
        [
            "[KEY]Step 1: 离散网格分辨率与四项物理边界前置断言 (防止阶次混叠与越界)",
            f"  • 输入 N = {len(vel)} 点, fs = {fs:.1f} Hz -> 频率栅格步长 df = fs / N = {fs:.1f} / {len(vel)} = {df:.4f} Hz",
            f"  • 断言①: 0 < 5.0 < 1000.0 <= fs/2 (4096.0 Hz) [奈奎斯特通过]；断言②: fr=35.0 > 4*df (2.0 Hz) [窗口不重叠，通过]",
            f"  • 断言③: 1X下界 fr-2*df = 34.0 >= 5.0 Hz [通过]；断言④: 3X上界 3*fr+2*df = 106.0 <= 1000.0 Hz [1X~3X全在带内]",
            "[KEY]Step 2: 时域去均值与 Hann 窗周期图功率谱密度 (PSD) 计算",
            "  • 去均值: a = w - mean(w)（消除零频直流偏移对低频段的旁瓣泄漏）；",
            "  • 调用 scipy.signal.periodogram(a, fs=8192, window='hann', scaling='density') 得单边 PSD P(f_k) [(mm/s)²/Hz]。",
            "[KEY]Step 3: 全频带总能量分母守恒积分 (严禁将非阶次分量从分母中剔除)",
            f"  • 在 valid = (5.0 <= f <= 1000.0) (共 1991 条离散谱线) 上求和：",
            f"    Σ P(f_k) = {sum_psd:.4f} -> 总功率 E_total = Σ P(f_k)·df = {e_tot:.4f} (mm/s)² -> 总有效值 RMS = √E_total = {res_ord.total_band_rms_mm_s:.4f} mm/s",
            "[KEY]Step 4: 1X/2X/3X 窄带 (|f - k·fr| <= 2·df = ±1.0 Hz，各含 5 条谱线) 积分与占比",
            f"  • 1X (35.0±1.0 Hz, [34.0,34.5,35.0,35.5,36.0] Hz): E_1X = {e_1x:.4f} (mm/s)² -> RMS_1X = {res_ord.order_rms_mm_s['1']:.4f} mm/s",
            f"    -> shares['1'] = E_1X / E_total = {res_ord.shares['1']:.6f} (即 23.21%)",
            f"  • 2X (70.0±1.0 Hz, [69.0..71.0] Hz): E_2X = {e_2x:.4f} (mm/s)² -> RMS_2X = {res_ord.order_rms_mm_s['2']:.4f} mm/s -> shares['2'] = {res_ord.shares['2']:.6f} (5.83%)",
            f"  • 3X (105.0±1.0 Hz, [104.0..106.0] Hz): E_3X = {e_3x:.6f} (mm/s)² -> shares['3'] = {res_ord.shares['3']:.6f} (0.00%)",
            "[KEY]Step 5: 非阶次其余能量占比与非阶次主峰定位 (揭示主要矛盾不在简单不平衡)",
            f"  • other_share = 1 - (0.232148 + 0.058264 + 0.000000) = {res_ord.other_share:.6f} (高达 70.96% 的能量在非阶次频段！)",
            f"  • 挖除 1X~3X 窗口后在 valid 内取 argmax(P) -> dominant_non_order_hz = {res_ord.dominant_non_order_hz:.1f} Hz",
        ],
        fc="#ffffff",
        ec="#1d4ed8",
        hdr_fc="#1e40af",
        body_fs=7.90,
        line_gap=0.0195,
    )

    # ── 3. 左下：实际操作过程 + 实测 PSD 全频带与 1X 窄带积分放大图 ──
    draw_card(
        ax,
        0.008,
        0.010,
        0.482,
        0.505,
        "三、实际操作过程与 DEMO-03 实测速度频谱/阶次积分窗可视化 (Operation & Spectrum Plots)",
        [
            "[KEY]【实际操作 4 步法】 ① 先由算子01确认 allow_steady_feature_calc=True 且获取实测 fr_hz (35.0 Hz)；",
            "  ② 校验波形 SHA-256 与质量标记 quality=='validated'，确认通道单位 unit=='mm/s' 且采样率 fs=8192 Hz；",
            "  ③ 调用 res = harmonic_energy(velocity_v, fs=8192.0, fr=35.0, band=[5.0, 1000.0], return_detail=True)；",
            "  ④ 判读：本例 1X+2X 仅占 29.0%，而 other_share 达 71.0% (主峰 310 Hz)，说明除常规转频振动外必须继续查高频冲击/包络！",
        ],
        fc="#ffffff",
        ec="#0284c7",
        hdr_fc="#0369a1",
        body_fs=7.95,
        line_gap=0.0195,
    )

    ax_psd = fig.add_axes([0.042, 0.052, 0.242, 0.295])
    m_plot = (f >= 5.0) & (f <= 380.0)
    ax_psd.plot(f[m_plot], psd[m_plot], color="#1e40af", lw=1.3, label="速度 PSD ((mm/s)²/Hz)")
    ax_psd.axvspan(34.0, 36.0, color="#22c55e", alpha=0.35, label="1X (35±1Hz): 23.2%")
    ax_psd.axvspan(69.0, 71.0, color="#f59e0b", alpha=0.35, label="2X (70±1Hz): 5.8%")
    ax_psd.axvspan(104.0, 106.0, color="#a855f7", alpha=0.35, label="3X (105±1Hz): 0.0%")
    idx_310 = int(np.argmin(np.abs(f - 310.0)))
    ax_psd.annotate(
        "非阶次主峰 310.0 Hz\n(other_share = 71.0%!)",
        xy=(310.0, psd[idx_310]),
        xytext=(150.0, psd[idx_310] * 0.88),
        arrowprops={"arrowstyle": "->", "color": "#dc2626", "lw": 1.5},
        fontsize=7.6,
        fontweight="bold",
        color="#dc2626",
        bbox={"boxstyle": "round,pad=0.2", "fc": "#fef2f2", "ec": "#dc2626", "lw": 0.9},
    )
    ax_psd.set_title("DEMO-03 速度功率谱 (5~380 Hz 视图)", fontsize=8.6, fontweight="bold")
    ax_psd.set_xlabel("频率 f (Hz)", fontsize=8.0, fontweight="bold")
    ax_psd.set_ylabel("PSD ((mm/s)²/Hz)", fontsize=8.0, fontweight="bold")
    ax_psd.grid(True, ls=":", alpha=0.5)
    ax_psd.legend(loc="upper left", fontsize=6.9, framealpha=0.9)
    ax_psd.tick_params(labelsize=7.5)

    ax_zoom = fig.add_axes([0.315, 0.052, 0.165, 0.295])
    m_z = (f >= 32.5) & (f <= 37.5)
    fz = f[m_z]
    pz = psd[m_z]
    colors_z = ["#16a34a" if abs(fk - 35.0) <= 1.0 + 1e-9 else "#94a3b8" for fk in fz]
    ax_zoom.bar(fz, pz, width=0.36, color=colors_z, edgecolor="#0f172a", lw=0.7)
    ax_zoom.axvspan(33.9, 36.1, color="#dcfce7", alpha=0.45, zorder=0, label="积分窗 |f-fr|<=2·df")
    for fk, pk in zip(fz, pz):
        if abs(fk - 35.0) <= 1.0 + 1e-9 and pk > 0.05:
            ax_zoom.text(fk, pk + 0.3, f"{pk:.2f}", ha="center", va="bottom", fontsize=6.8, fontweight="bold", color="#15803d")
    ax_zoom.set_title("1X 窄带积分窗放大 (df=0.5Hz, 5条谱线)", fontsize=8.4, fontweight="bold", color="#15803d")
    ax_zoom.set_xlabel("离散频率栅格 f_k (Hz)", fontsize=7.9, fontweight="bold")
    ax_zoom.set_ylabel("PSD 密度", fontsize=7.9, fontweight="bold")
    ax_zoom.set_ylim(0, max(pz) * 1.22)
    ax_zoom.grid(True, ls=":", alpha=0.5)
    ax_zoom.tick_params(labelsize=7.4)

    # ── 4. 右下：可能遇到的问题与工程防呆排障矩阵 ──
    draw_card(
        ax,
        0.505,
        0.010,
        0.487,
        0.505,
        "四、可能遇到的问题与工程防呆排障矩阵 (5 Common Field Problems & Guardrails)",
        [
            "[!]问题 1：把 CMS 界面显示的“分析频率: 1.6KHz”当作采样频率 fs 传入算子",
            "  • 现象与危害：CMS 截图上标注的“长度:8K 分析频率:1.6KHz”指频谱显示截止上限 F_max，真实采样率通常是",
            "    2.56 × 1.6kHz = 4096 Hz。若误传 fs=1600 Hz，奈奎斯特频率变为 800 Hz，一方面 band=[5,1000] 直接越界报错，",
            "    另一方面所有离散点的时间步长 dt 被拉长 2.56 倍，算出的全部频率缩水 2.56 倍！",
            "  • 算子防呆对策：接口强制校验 high <= fs / 2 (奈奎斯特上限)，并在契约中禁止将界面 F_max 代填为采样率 fs。",
            "[!]问题 2：分母只用 (E_1X + E_2X + E_3X) 归一化，导致在强冲击/共振背景下严重误判“转子不平衡”",
            "  • 现象与危害：在 DEMO-03 中，E_1X=8.01, E_2X=2.01, E_3X=0。若分母只取三者之和 (10.02)，会得出",
            "    “1X 占比 = 80.0%”的误导结论，从而把一个 71% 能量都在 310 Hz 高频分量上的复杂问题误诊为单纯转子不平衡！",
            "  • 算子防呆对策：严格以全频带 [5, 1000] Hz 总功率 energy 为唯一分母，并强制输出 other_share (70.96%) 与非阶次主峰。",
            "[!]问题 3：只取最靠近 k·fr 的单根谱线峰值，忽略 Hann 窗主瓣展宽与转速微幅波动",
            "  • 现象与危害：Hann 窗主瓣跨越 ±1.5 个频率步长 (df)，如左图所示 35.0 Hz 中心谱线 PSD=10.68，两侧 34.5/35.5 Hz 各为",
            "    2.67 (mm/s)²/Hz（5条谱线积分功率 (2.67+10.68+2.67)×0.5 = 8.01）；若只取中心单根谱线 (10.68×0.5=5.34)，将丢失 33.3% 能量！",
            "  • 算子防呆对策：采用 |f - k·fr| <= 2·df (共 5 条离散谱线) 窄带积分求和，100% 捕获 Hann 窗主瓣能量。",
            "[!]问题 4：将高频加速度波形 (m/s² 或 g) 直接丢进阶次算子当作速度波形 (mm/s) 计算",
            "  • 现象与危害：加速度对高频呈 (2πf)² 二次方放大（310 Hz 分量相对 35 Hz 被额外放大 78.4 倍），导致阶次比例彻底失真。",
            "  • 算子防呆对策：harmonic_energy(..., return_detail=True) 强制校验 unit == 'mm/s' 且 quality == 'validated'。",
            "[!]问题 5：采样时间窗太短 (df 过大) 或转速极低，导致 1X 与 2X 积分窗重叠",
            "  • 算子防呆对策：前置断言强制要求 fr > 4 * df（确保 1X 上界 fr+2·df < 2X 下界 2·fr-2·df），不满足立即抛出异常或转待补证。",
        ],
        fc="#fffbeb",
        ec="#d97706",
        hdr_fc="#b45309",
        body_fs=7.90,
        line_gap=0.0222,
    )

    out1 = OUT_DIR / "operator_02_order_energy_explained.png"
    out2 = FIG_DIR / "10_op02_order_energy_explained.png"
    fig.savefig(out1, dpi=150)
    shutil.copy2(out1, out2)
    plt.close(fig)
    return [out1, out2]


# ==============================================================================
# 图 3：算子 03 轴承包络算子 (bearing_envelope_operator.py) 深度图文详解
# ==============================================================================
def build_image_03() -> list[Path]:
    npz = np.load(ROOT / "data" / "demo_pump.npz")
    acc = npz["acc_v"]
    fs = 8192.0
    fr = 35.0
    band = [1650.0, 2550.0]
    orders = {"BPFO": 3.0, "BPFI": 4.9, "BSF": 2.1, "FTF": 0.4}

    res_brg = bearing_metrics(acc, fs, fr, band, orders, return_detail=True)
    f, p_env, rms_broad, rms_band = envelope(acc, fs, band)
    df = float(f[1] - f[0])

    a_zero = acc - np.mean(acc)
    sos = butter(4, [band[0], band[1]], btype="bandpass", fs=fs, output="sos")
    filtered = sosfiltfilt(sos, a_zero)
    env_t = np.abs(hilbert(filtered))

    fig = plt.figure(figsize=(22, 15.5), dpi=150)
    fig.patch.set_facecolor("#f8fafc")
    draw_header(
        fig,
        "算子 03 深度图文详解：轴承包络算子 (bearing_envelope_operator.py / bearing_metrics)",
        "涵盖：输入输出类型契约 · 零相位带通 + Hilbert 解调 + 环形背景中位数 SNR(dB) 推演 · 实测冲击包络与双窗口放大图 · 5 大避坑指南",
        "V3 高频解调算子 | 环形中位数抗噪 + 严禁单算子确诊",
    )

    ax = fig.add_axes([0.01, 0.01, 0.98, 0.915])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_axis_off()

    # ── 1. 左上：输入输出类型契约 ──
    draw_card(
        ax,
        0.008,
        0.535,
        0.482,
        0.455,
        "一、输入输出类型契约 (Input / Output Types & Data Schema)",
        [
            "[KEY]【输入参数】bearing_metrics(w, fs, fr, band, orders, *, return_detail=False, direction='V', unit='m/s²', ...)",
            "  • w             : Sequence[float] | np.ndarray (1D float64) -> 等间隔高频加速度时域波形数组 (长度 N >= 64)",
            "  • fs            : float [Hz]                                -> 真实采样频率 (如 8192.0 Hz，需满足 hi < fs/2)",
            "  • fr            : float [Hz]                                -> 算子01准入通过的实测转频 (如 35.0 Hz)",
            "  • band          : Sequence[float] [Hz]                      -> 共振解调带通频带 [f_lo, f_hi] (如 [1650.0, 2550.0] Hz)",
            "  • orders        : dict[str, float]                          -> 经现场核实的轴承故障特征阶次字典",
            "                    例如 {'BPFO': 3.0, 'BPFI': 4.9, 'BSF': 2.1, 'FTF': 0.4} (台账未核实轴承型号时严禁瞎猜调用)",
            "  • unit / quality: str ('m/s²' / 'validated')                -> 强制加速度量纲与质量门控 (若为 'g' 需先标定换算)",
            "----------------------------------------------------------------------------------------------------",
            "[OK]【输出类型】BearingEnvelopeResult (return_detail=True) 或 dict[str, Any] (return_detail=False 兼容模式)",
            "  • status             : str ('特征可复核' | '待补证')         -> 算子执行状态标识",
            "  • band_hz            : list[float] [Hz]                      -> 实际执行的带通解调频带 [1650.0, 2550.0]",
            "  • broadband_rms_m_s2 : float [m/s²]                          -> 滤波前原始宽带加速度有效值 (保留全局振动烈度)",
            "  • band_rms_m_s2      : float [m/s²]                          -> 带通滤波后解调带内加速度有效值",
            "  • band_energy_ratio  : float                                 -> 带内能量占宽带总能量比 (band_rms / broadband_rms)²",
            "  • targets            : dict[str, dict[str, Any]]             -> 各轴承靶频定量评估字典，每项包含：",
            "      - target_hz              : float [Hz]       (故障特征靶频 target = k * fr)",
            "      - peak_window_hz         : list[float] [Hz] (局部峰值搜索窗 [target - width, target + width])",
            "      - bg_annulus_hz          : list[float] [Hz] (环形隔离背景外边界 [target - 6*width, target + 6*width])",
            "      - local_peak_to_median_db: float [dB]       (局部峰值功率相对环形背景中位数的分贝比 10·log10(peak/bg))",
            "      - observation_note       : str              (非确诊中性证据描述：高值提示复核，低值提示不排除早期/均匀磨损)",
        ],
        fc="#ffffff",
        ec="#7c3aed",
        hdr_fc="#6d28d9",
        body_fs=7.90,
        line_gap=0.0195,
    )

    # ── 2. 右上：算法计算过程与 DEMO-03 实例推演 ──
    bpfo_m = res_brg.targets["BPFO"]
    bpfi_m = res_brg.targets["BPFI"]
    bsf_m = res_brg.targets["BSF"]
    ftf_m = res_brg.targets["FTF"]

    t_bpfo = float(bpfo_m["target_hz"])
    w_bpfo = max(2.0 * df, 0.01 * t_bpfo)
    pk_val = float(np.max(p_env[np.abs(f - t_bpfo) <= w_bpfo]))
    bg_mask = (np.abs(f - t_bpfo) >= 2.0 * w_bpfo) & (np.abs(f - t_bpfo) <= 6.0 * w_bpfo)
    bg_val = float(np.median(p_env[bg_mask]))

    draw_card(
        ax,
        0.505,
        0.535,
        0.487,
        0.455,
        "二、算法计算过程与 DEMO-03 (离心泵轴承外圈冲击调制) 实例数值推演",
        [
            "[KEY]Step 1: 宽带有效值留存与 4 阶零相移 Butterworth 带通滤波 (剥离低频工频大振幅干扰)",
            f"  • 去均值后先算宽带加速度有效值：broadband_rms_m_s2 = √(mean(a²)) = {res_brg.broadband_rms_m_s2:.4f} m/s²",
            f"  • 校验 0 < 1650 < 2550 < fs/2 (4096 Hz)，构造 4 阶 Butterworth SOS 带通滤波器并执行双向零相移滤波 sosfiltfilt：",
            f"    带内有效值 band_rms_m_s2 = {res_brg.band_rms_m_s2:.4f} m/s²，带内能量比 = (0.7637/0.7755)² = {res_brg.band_energy_ratio:.1%}！",
            "[KEY]Step 2: Hilbert 解析信号构造与幅值包络周期图 (envelope)",
            "  • 构造解析信号 z(t) = filtered(t) + j·Hilbert(filtered(t))，提取包络 env(t) = |z(t)|；",
            "  • 对 env(t) 去均值后施加 Hann 窗计算包络功率谱密度 p_env(f_k)，频率步长 df = 8192 / 16384 = 0.5000 Hz。",
            "[KEY]Step 3: 自适应搜索半宽与三项物理可解调边界校验 (以 BPFO 为例)",
            f"  • 靶频：target = k × fr = 3.0 × 35.0 = {t_bpfo:.2f} Hz；自适应半宽 width = max(2·df, 0.01·target) = max(1.0, 1.05) = {w_bpfo:.2f} Hz",
            f"  • 断言①: target (105.0) > 6·width (6.30 Hz) [避开0Hz直流]；断言②: target+6·width (111.3) < fs/2 (4096 Hz) [通过]；",
            f"  • 断言③: target+width (106.05 Hz) < 解调带宽 (f_hi - f_lo = 2550 - 1650 = 900.0 Hz) [载波带宽足以容纳调制边带！]",
            "[KEY]Step 4: 局部峰值 vs 环形隔离背景窗 (2w ~ 6w) 中位数信噪比计算",
            f"  • 峰值窗 |f - 105.0| <= 1.05 Hz ([103.95, 106.05] Hz)：最大包络谱功率 peak = {pk_val:.4e}",
            f"  • 环形背景窗 2.10 <= |f - 105.0| <= 6.30 Hz ([98.70, 102.90] ∪ [107.10, 111.30] Hz)：中位数功率 bg = {bg_val:.4e}",
            f"  • 分贝比：local_peak_to_median_db = round(10·log10({pk_val:.4e} / {bg_val:.4e}), 2) = +{bpfo_m['local_peak_to_median_db']:.2f} dB",
            f"  • 其余靶频：BPFI ({bpfi_m['target_hz']}Hz) = +{bpfi_m['local_peak_to_median_db']:.2f} dB | BSF ({bsf_m['target_hz']}Hz) = +{bsf_m['local_peak_to_median_db']:.2f} dB | FTF ({ftf_m['target_hz']}Hz) = +{ftf_m['local_peak_to_median_db']:.2f} dB",
        ],
        fc="#ffffff",
        ec="#6d28d9",
        hdr_fc="#5b21b6",
        body_fs=7.90,
        line_gap=0.0195,
    )

    # ── 3. 左下：实际操作过程 + 时域包络检波与环形背景窗口可视化 ──
    draw_card(
        ax,
        0.008,
        0.010,
        0.482,
        0.505,
        "三、实际操作过程与 DEMO-03 包络解调/环形背景窗图解 (Operation & Envelope Plots)",
        [
            "[KEY]【实际操作 4 步法】 ① 核对设备台账中的真实轴承型号并换算几何阶次字典 orders（型号未知时严禁调用）；",
            "  ② 依据高频冲击分布选定共振解调带 band=[1650.0, 2550.0] Hz（确保带宽 f_hi-f_lo 大于最高轴承靶频）；",
            "  ③ 调用 res = bearing_metrics(acc_v, fs=8192.0, fr=35.0, band=[1650, 2550], orders=orders, return_detail=True)；",
            "  ④ 判读：BPFO 达 +43.09 dB 远超其余靶频，结合算子02结果输出[待审核]结论，交现场工程师听音、测温与拆检复核。",
        ],
        fc="#ffffff",
        ec="#7c3aed",
        hdr_fc="#6d28d9",
        body_fs=7.95,
        line_gap=0.0195,
    )

    ax_env_t = fig.add_axes([0.042, 0.222, 0.218, 0.132])
    n_show = int(0.040 * fs)
    t_ms = np.arange(n_show) / fs * 1000.0
    ax_env_t.plot(t_ms, filtered[:n_show], color="#94a3b8", lw=0.8, label="带通滤波信号 (1650~2550Hz)")
    ax_env_t.plot(t_ms, env_t[:n_show], color="#dc2626", lw=1.6, label="Hilbert 包络 env(t)")
    ax_env_t.set_title("Step 1&2: 带通滤波波形与周期冲击包络 (间隔 Δt=9.52ms ↔ 105Hz)", fontsize=7.8, fontweight="bold")
    ax_env_t.set_xlabel("时间 t (ms)", fontsize=7.4, fontweight="bold")
    ax_env_t.set_ylabel("幅值 (m/s²)", fontsize=7.4, fontweight="bold")
    ax_env_t.grid(True, ls=":", alpha=0.5)
    ax_env_t.legend(loc="upper right", fontsize=6.4, framealpha=0.9)
    ax_env_t.tick_params(labelsize=7.1)

    ax_env_f = fig.add_axes([0.042, 0.052, 0.218, 0.122])
    m_ef = (f >= 2.0) & (f <= 240.0)
    ax_env_f.plot(f[m_ef], p_env[m_ef], color="#6d28d9", lw=1.2)
    ax_env_f.axvline(105.0, color="#16a34a", ls="--", lw=1.1, label="BPFO=105Hz (43.09dB)")
    ax_env_f.axvline(171.5, color="#f59e0b", ls=":", lw=1.1, label="BPFI=171.5Hz (6.13dB)")
    ax_env_f.axvline(73.5, color="#0284c7", ls=":", lw=1.1, label="BSF=73.5Hz (1.98dB)")
    ax_env_f.set_title("Step 3: 包络功率谱全景 (BPFO 基频 105Hz 与 2倍频 210Hz 突出)", fontsize=7.8, fontweight="bold")
    ax_env_f.set_xlabel("调制频率 f (Hz)", fontsize=7.4, fontweight="bold")
    ax_env_f.set_ylabel("包络 PSD", fontsize=7.4, fontweight="bold")
    ax_env_f.grid(True, ls=":", alpha=0.5)
    ax_env_f.legend(loc="upper right", fontsize=6.4, framealpha=0.9)
    ax_env_f.tick_params(labelsize=7.1)

    ax_win = fig.add_axes([0.295, 0.052, 0.185, 0.298])
    m_w = (f >= 96.5) & (f <= 113.5)
    fw = f[m_w]
    pw_db = 10.0 * np.log10(np.maximum(p_env[m_w], 1e-12))
    bg_db = 10.0 * np.log10(bg_val)
    pk_db = 10.0 * np.log10(pk_val)

    ax_win.plot(fw, pw_db, color="#4c1d95", marker="o", ms=3.5, lw=1.3, label="包络谱 10·log10(P)")
    ax_win.axvspan(105.0 - w_bpfo, 105.0 + w_bpfo, color="#bbf7d0", alpha=0.65, label="峰值搜索窗 (|Δf|<=w)")
    ax_win.axvspan(105.0 - 6 * w_bpfo, 105.0 - 2 * w_bpfo, color="#bae6fd", alpha=0.55, label="环形背景窗 (2w<=|Δf|<=6w)")
    ax_win.axvspan(105.0 + 2 * w_bpfo, 105.0 + 6 * w_bpfo, color="#bae6fd", alpha=0.55)
    ax_win.axhline(bg_db, color="#0284c7", ls="--", lw=1.2, label=f"背景中位数 ({bg_db:.1f} dB)")
    ax_win.axhline(pk_db, color="#15803d", ls="--", lw=1.2, label=f"局部峰值 ({pk_db:.1f} dB)")
    ax_win.annotate(
        "相对增益 Δ = +43.09 dB",
        xy=(105.0, pk_db),
        xytext=(105.0, (pk_db + bg_db) / 2.0),
        ha="center",
        fontsize=7.8,
        fontweight="bold",
        color="#15803d",
        bbox={"boxstyle": "round,pad=0.2", "fc": "#ffffff", "ec": "#15803d", "lw": 1.0},
    )
    ax_win.set_title("Step 4: BPFO(105Hz) 峰值窗与环形背景窗图解", fontsize=8.2, fontweight="bold", color="#4c1d95")
    ax_win.set_xlabel("频率 f (Hz) [中间留 1w~2w 隔离带防裙边污染]", fontsize=7.3, fontweight="bold")
    ax_win.set_ylabel("功率级 (dB)", fontsize=7.4, fontweight="bold")
    ax_win.grid(True, ls=":", alpha=0.5)
    ax_win.legend(loc="lower left", fontsize=6.3, framealpha=0.92)
    ax_win.tick_params(labelsize=7.1)

    # ── 4. 右下：可能遇到的问题与工程防呆排障矩阵 ──
    draw_card(
        ax,
        0.505,
        0.010,
        0.487,
        0.505,
        "四、可能遇到的问题与工程防呆排障矩阵 (5 Common Field Problems & Guardrails)",
        [
            "[!]问题 1：台账缺失真实轴承型号（如 YB020702 界面轴承型号为 '-'），靠经验系数强行算包络",
            "  • 现象与危害：不同滚子数、接触角下的 BPFO/BPFI 相差巨大。在型号未知时强行套用经验公式（如 3.5×fr），",
            "    会把螺杆啮合阶次、叶片通过频率或电磁谐波误认为轴承故障特征频率。",
            "  • 算子防呆对策：算子要求显式传入经核实的 orders 字典（为空直接拦截转待补证），绝不内置“默认瞎猜轴承系数”。",
            "[!]问题 2：带通滤波频带 [f_lo, f_hi] 选得过窄，把轴承故障调制边带本身给滤掉了",
            "  • 现象与危害：包络解调的物理本质是提取载波共振峰两侧间距为 target 的调制边带。如果解调带宽 (f_hi - f_lo)",
            "    小于 target（例如带通只设了 [2000, 2100] Hz 共 100 Hz 宽，却去解调 171.5 Hz 的 BPFI），边带已被滤波器切除！",
            "  • 算子防呆对策：代码内置几何断言 target + width < (hi - lo)，若解调带宽不足以容纳调制靶频则立即报错或转待补证。",
            "[!]问题 3：使用邻域“算术平均值 (Mean)”作为背景基准，且未留过渡隔离带 (Guard Gap)",
            "  • 现象与危害：① 若不留 1w~2w 隔离带，靶频谱峰自身的 Hann 窗旁瓣裙边会落入背景窗，自己抬高自己的背景；",
            "    ② 若邻域窗内恰好存在另一根转频谐波或边带，用算术均值会被该异常高值严重拉高，导致真实故障信噪比被低估。",
            "  • 算子防呆对策：严格挖除 (1w, 2w) 过渡带，并在 2w<=|Δf|<=6w 环形窗内取抗野值极强的统计中位数 (Median)！",
            "[!]问题 4：看到包络谱高信噪比 (如 BPFO=43.09 dB) 就直接自动下发“确诊轴承外圈剥落 100%”拆机工单",
            "  • 现象与危害：联轴器松动敲击、泵内气蚀爆裂、阀门周期拍击同样会在共振带激起冲击调制，单凭包络谱无法 100% 排他。",
            "  • 算子防呆对策：算子内部无任何“确诊分支”，高 dB 仅输出“检出显著包络调制峰，待结合现场轴承型号与复测核实”。",
            "[!]问题 5：看到包络谱低信噪比 (< 10 dB) 就直接给出“轴承完好，排除轴承故障”的结论",
            "  • 现象与危害：轴承晚期大面积均匀磨损或润滑劣化时，尖锐脉冲反而衰减、宽带底噪整体抬升，包络谱单峰 dB 可能很低。",
            "  • 算子防呆对策：低 dB 时强制记录“本次未观察到清晰特征，不能单凭单次低信噪比排除部件损伤”，并同时输出宽带/带内 RMS。",
        ],
        fc="#fffbeb",
        ec="#d97706",
        hdr_fc="#b45309",
        body_fs=7.90,
        line_gap=0.0222,
    )

    out1 = OUT_DIR / "operator_03_bearing_envelope_explained.png"
    out2 = FIG_DIR / "11_op03_bearing_envelope_explained.png"
    fig.savefig(out1, dpi=150)
    shutil.copy2(out1, out2)
    plt.close(fig)
    return [out1, out2]


# ==============================================================================
# 图 4：三大核心算子联合实战全景图（双实例端到端数据流 + 综合对比与排障速查表）
# ==============================================================================
def build_image_04() -> list[Path]:
    fig = plt.figure(figsize=(22, 15.5), dpi=150)
    fig.patch.set_facecolor("#f8fafc")
    draw_header(
        fig,
        "三大核心算子联合实战全景图：从 CMS 原始数据到推理分流与闭环复核",
        "对比展示：实例 A (2号高压螺杆空压机 YB020702 真实报警+截图降级路径) vs 实例 B (离心泵 SIM-PUMP-01 实测数值波形全链路路径) · 三算子参数与避坑总表",
        "V3 端到端数据流全景 | 算子 01 → 算子 02 → 算子 03 → 推理降级/工单闭环",
    )

    ax = fig.add_axes([0.01, 0.01, 0.98, 0.915])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_axis_off()

    # ── 顶部：端到端流水线三大算子协同架构 ──
    draw_card(
        ax,
        0.008,
        0.745,
        0.230,
        0.245,
        "阶段 0：CMS 2.23 原始数据接入与分级",
        [
            "[KEY]【两类真实输入源】",
            "1. 现成导出报警表 + 网页截图：",
            "   • 待处理报警-3级/4级.xls (37条快照)",
            "   • 精密诊断截图 OBS-01~05 (SHA-256校验)",
            "   • 局限：仅含设备级汇总与图片像素，",
            "     无点位轴向、无采样率 fs、无实测转速！",
            "2. 校准后等间隔数值波形包 (.npz/API)：",
            "   • velocity_v (N=16384, unit='mm/s')",
            "   • acc_v      (N=16384, unit='m/s²')",
            "   • fs=8192.0 Hz, quality='validated'",
        ],
        fc="#f1f5f9",
        ec="#475569",
        hdr_fc="#334155",
        body_fs=7.9,
        line_gap=0.020,
    )

    draw_card(
        ax,
        0.262,
        0.745,
        0.230,
        0.245,
        "阶段 1：算子 01 工况与转频门控",
        [
            "[KEY]speed_context / evaluate_regime_and_speed",
            "• 输入：state, rpm, source, telemetry",
            "  (run_feedback, pressure_mpa, dwell_sec)",
            "• 核心逻辑：",
            "  ① 秒级时间对齐 & 低幅值反盲猜 (0.062≠off)",
            "  ② 压力迟滞 [0.45, 0.65] MPa 防抖动",
            "  ③ 稳态驻留 >= 30.0s 过滤启停瞬态",
            "  ④ 转速白名单校验 -> fr_hz = rpm / 60",
            "[OK]输出：state, fr_hz, allow_steady_calc",
        ],
        fc="#f0f9ff",
        ec="#0284c7",
        hdr_fc="#0369a1",
        body_fs=7.9,
        line_gap=0.020,
    )

    draw_card(
        ax,
        0.516,
        0.745,
        0.230,
        0.245,
        "阶段 2：算子 02 阶次能量占比分析",
        [
            "[KEY]harmonic_energy(vel, fs, fr, band)",
            "• 前提：allow_steady_calc=True 且有速度波形",
            "• 输入：vel(mm/s), fs=8192Hz, fr=35.0Hz,",
            "  band=[5.0, 1000.0]Hz",
            "• 核心逻辑：",
            "  ① 分辨率 df=0.5Hz 与 4项物理边界校验",
            "  ② 去均值 + Hann 窗 PSD 估计",
            "  ③ 全频带总功率 E_total 守恒分母积分",
            "  ④ 1X/2X/3X (±2·df) 占比与非阶次主峰",
            "[OK]输出：1X=23.2%, 2X=5.8%, other=71.0%",
        ],
        fc="#eff6ff",
        ec="#2563eb",
        hdr_fc="#1d4ed8",
        body_fs=7.9,
        line_gap=0.020,
    )

    draw_card(
        ax,
        0.768,
        0.745,
        0.224,
        0.245,
        "阶段 3：算子 03 轴承包络解调分析",
        [
            "[KEY]bearing_metrics(acc, fs, fr, band, orders)",
            "• 前提：allow_steady_calc=True + 轴承阶次已核",
            "• 输入：acc(m/s²), fs=8192Hz, fr=35.0Hz,",
            "  band=[1650,2550]Hz, orders={BPFO:3.0..}",
            "• 核心逻辑：",
            "  ① 保留宽带 RMS (0.7755) + 4阶零相移带通",
            "  ② Hilbert 包络检波 + Hann 窗包络谱",
            "  ③ 自适应半宽 w = max(2·df, 0.01·target)",
            "  ④ 局部峰值 vs 环形(2w~6w)背景中位数 dB",
            "[OK]输出：BPFO=+43.09 dB (触发待审核复核)",
        ],
        fc="#f5f3ff",
        ec="#7c3aed",
        hdr_fc="#6d28d9",
        body_fs=7.9,
        line_gap=0.020,
    )

    draw_arrow(ax, (0.238, 0.865), (0.262, 0.865), color="#334155", label="遥测+事件")
    draw_arrow(ax, (0.492, 0.865), (0.516, 0.865), color="#0284c7", label="fr=35Hz")
    draw_arrow(ax, (0.746, 0.865), (0.768, 0.865), color="#2563eb", label="other=71%")

    # ── 中部左：实例 A (YB020702 2号高压螺杆空压机) ──
    draw_card(
        ax,
        0.008,
        0.375,
        0.482,
        0.350,
        "实战演练 A：2号高压螺杆空压机 (YB020702) —— 真实截图与报警表输入下的“防伪诊断”降级路径",
        [
            "[KEY]1. 实际输入数据 (源自待处理报警-3/4级.xls 与界面截图 OBS-01~OBS-05)：",
            "   • 设备编码: YB020702 (螺杆式空压机) | 报警等级: 3级(预警) & 4级(报警) | 截图读数: V向速度 RMS = 14.278 mm/s (2026-10-22 06:07)",
            "   • 高频加速度频谱光标: 4057.137 Hz 处幅值 22.456 m/s² | 台账关键字段: 额定转速='-', 额定功率='-', 轴承型号='-'",
            "   • 原始厂商 AI 报告结论: 直接在界面上写出“旋转松动故障 57.0%”、“滚动轴承故障 43.0%”",
            "[!]2. 三大算子逐步执行过程与拦截动作：",
            "   • 调用【算子 01】：speed_context(state='unknown', rpm=None, source=None, telemetry={'rms_mm_s': 14.278}, return_detail=True)",
            "     -> 算子 01 输出：state='unknown', fr_hz=None, rpm_trusted=False, allow_steady_feature_calc=False",
            "   • 拦截【算子 02 & 算子 03】：由于 allow_steady_feature_calc=False 且无原始数值数组（仅有一张标有'分析频率1.6KHz'的截图且缺轴承型号），",
            "     系统严禁在截图上按像素量取 1X/2X 或瞎猜 BPFO，自动跳过算子 02 与算子 03，杜绝伪造故障百分比！",
            "[OK]3. 最终输出与现场工程师实际操作指令 (生成【待补证】任务 DEMO-01/02)：",
            "   • 结论状态：待补证 —— 明确记录“观测到电机负载端 V 向速度有效值 14.278 mm/s 及高频 4057 Hz 处 22.456 m/s² 突出，",
            "     但因缺失实测转速、加卸载工况标签与轴承型号，当前不区分松动、不对中或轴承损伤”。",
            "   • 现场补证清单：① 补齐该机在 10-22 06:07 的加卸载/电流状态；② 核实电机实测转速与负载端轴承型号；③ 现场复测地脚螺栓与温升。",
        ],
        fc="#fff1f2",
        ec="#e11d48",
        hdr_fc="#be123c",
        body_fs=7.95,
        line_gap=0.0225,
    )

    # ── 中部右：实例 B (SIM-PUMP-01 离心泵) ──
    draw_card(
        ax,
        0.505,
        0.375,
        0.487,
        0.350,
        "实战演练 B：离心泵 (SIM-PUMP-01 / 对标现场 1线注塑冷却水泵 YB020301) —— 完整数值波形全算子诊断路径",
        [
            "[KEY]1. 实际输入数据 (源自 data/demo_pump.npz 与核实后设备台账)：",
            "   • 工况与转速: state='steady', dwell_sec=180s, rpm=2100.0, rpm_source='tachometer' (铭牌2980 r/min 不使用)",
            "   • 数值波形包: velocity_v (16384点, mm/s), acc_v (16384点, m/s²), fs=8192.0 Hz, bearing_orders={'BPFO':3.0, 'BPFI':4.9, 'BSF':2.1, 'FTF':0.4}",
            "[OK]2. 三大算子逐步计算输出：",
            "   • 【算子 01 输出】：state='steady' (驻留180s>=30s), fr_hz = 2100/60 = 35.0000 Hz, allow_steady_feature_calc=True -> 放行！",
            "   • 【算子 02 输出】：resolution_hz=0.5 Hz, total_band_rms = 5.8737 mm/s；shares['1'](35Hz) = 23.21% (2.8301mm/s),",
            "     shares['2'](70Hz) = 5.83% (1.4178mm/s), shares['3'](105Hz) = 0.00%；other_share = 70.96%，非阶次主峰 = 310.0 Hz！",
            "   • 【算子 03 输出】：宽带加速度 RMS = 0.7755 m/s², [1650,2550]Hz 带内 RMS = 0.7637 m/s² (能量占比97.0%)；包络谱在 BPFO = 105.0 Hz",
            "     (±1.05Hz) 处局部峰值相对环形背景中位数达 +43.09 dB，而 BPFI(6.13dB)、BSF(1.98dB)、FTF(4.86dB) 均处于背景水平。",
            "[OK]3. 最终输出与 EAM 闭环反馈操作 (生成【特征可复核 / 待工程师审核】任务 DEMO-03)：",
            "   • 结论状态：特征可复核 —— “稳态工况下 1X/2X 存在一定能量 (合计29.0%)，同时包络谱在 BPFO=105.0Hz 附近出现 +43.09dB",
            "     显著调制峰，提示需重点核查轴承外圈滚道状态及同工况重复性，由工程师区分振源与结构共振放大”。",
            "   • 闭环反馈：现场工程师复测拆检后，通过 workorders.submit_feedback(task_id, expected_revision=1) 回写结果并推进乐观锁版本。",
        ],
        fc="#f0fdf4",
        ec="#16a34a",
        hdr_fc="#15803d",
        body_fs=7.95,
        line_gap=0.0225,
    )

    # ── 底部：三大算子核心契约、公式、输入输出与常见故障速查总表 (采用精确列坐标对齐绘制) ──
    draw_card(
        ax,
        0.008,
        0.010,
        0.984,
        0.345,
        "五、三大核心算子 (01 工况转频 / 02 阶次能量 / 03 轴承包络) 输入输出、核心公式与现场排障对比速查总表",
        [],
        fc="#ffffff",
        ec="#334155",
        hdr_fc="#0f172a",
    )

    col_x = [0.016, 0.145, 0.428, 0.710]
    col_w = [0.125, 0.278, 0.278, 0.274]
    headers = [
        "对比维度",
        "算子 01：工况与转频算子 (regime_speed_operator.py)",
        "算子 02：阶次能量算子 (order_energy_operator.py)",
        "算子 03：轴承包络算子 (bearing_envelope_operator.py)",
    ]
    rows = [
        (
            "1. 核心物理职责",
            "识别 5 态工况、过滤启停瞬态与加卸载抖动、锁定实测转频 fr",
            "计算 1X/2X/3X 转频谐波占全频带总能量的比例与非阶次主峰",
            "剥离低频工频大振幅干扰，提取高频共振带内的轴承冲击调制信噪比",
        ),
        (
            "2. 入口与输入类型",
            "speed_context(state, rpm, source, telemetry, fs, n_samples)",
            "harmonic_energy(w: 1D速度数组[mm/s], fs, fr, band=[lo,hi])",
            "bearing_metrics(w: 1D加速度数组[m/s²], fs, fr, band, orders)",
        ),
        (
            "3. 前置准入硬约束",
            "无反馈时严禁按低 RMS 猜停机；仅信任 4 类实测转速白名单",
            "0<lo<hi<=fs/2；fr > 4·df；fr-2·df >= lo；3·fr+2·df <= hi",
            "0<lo<hi<fs/2；orders 非空；target>6w；target+w < (hi-lo)",
        ),
        (
            "4. 核心数学公式",
            "迟滞: P<=0.45卸载, P>=0.65加载, 死区保原态; fr = rpm / 60",
            "Hann窗PSD -> E_k = Σ_{|f-k·fr|<=2df} P(f)df; Share = E_k/E_tot",
            "4阶sosfiltfilt带通 -> e(t)=|Hilbert(x)| -> 10·log10(Peak_w / Med_2w~6w)",
        ),
        (
            "5. 标准输出结构",
            "RegimeSpeedResult (state, fr_hz, allow_steady_feature_calc)",
            "OrderEnergyResult (shares, other_share, dominant_non_order_hz)",
            "BearingEnvelopeResult (broadband_rms, band_rms, targets[k].db)",
        ),
        (
            "6. DEMO-03 实测值",
            "state='steady' (驻留180s), fr_hz=35.0 Hz, allow_steady=True",
            "1X=23.21%, 2X=5.83%, 3X=0.00%, other=70.96% (主峰 310.0 Hz)",
            "宽带RMS=0.7755, 带内RMS=0.7637, BPFO(105Hz)=+43.09 dB, BPFI=6.13 dB",
        ),
        (
            "7. 最易犯现场错误",
            "① 用 0.062mm/s 判停机；② 用铭牌 2980rpm 代替变频实测 2100rpm",
            "① 把界面“分析频率1.6kHz”当采样率 fs；② 分母剔除非阶次能量",
            "① 未核实轴承型号瞎猜阶次；② 解调带宽 hi-lo 小于靶频滤掉边带",
        ),
        (
            "8. 代码级防呆机制",
            "无反馈强制输出 'unknown'；source='nameplate' 强制置 fr=None",
            "量纲非 mm/s 或越界直接拦截；全频带 energy 作唯一守恒分母",
            "环形窗挖除 1w~2w 裙边取中位数；禁止单算子确诊，低值不排除磨损",
        ),
    ]

    y_top = 0.312
    row_h = 0.0325
    # 绘制表头行
    ax.add_patch(FancyBboxPatch((0.012, y_top - 0.024), 0.976, 0.028, boxstyle="square,pad=0", fc="#e2e8f0", ec="#cbd5e1", lw=0.8, zorder=3))
    for cx, h_txt in zip(col_x, headers):
        ax.text(cx, y_top - 0.010, h_txt, ha="left", va="center", fontsize=8.1, fontweight="bold", color="#0f172a", zorder=4)

    for idx, r_vals in enumerate(rows):
        ry = y_top - 0.028 - (idx + 1) * row_h
        bg = "#f8fafc" if idx % 2 == 0 else "#ffffff"
        if idx == 6:
            bg = "#fef2f2"
        elif idx == 7:
            bg = "#f0fdf4"
        ax.add_patch(FancyBboxPatch((0.012, ry), 0.976, row_h, boxstyle="square,pad=0", fc=bg, ec="#e2e8f0", lw=0.6, zorder=3))
        for c_i, (cx, val_txt) in enumerate(zip(col_x, r_vals)):
            tc = "#0f172a"
            fw = "bold" if c_i == 0 else "normal"
            if idx == 6:
                tc = "#b91c1c"
                fw = "bold"
            elif idx == 7:
                tc = "#15803d"
                fw = "bold"
            ax.text(cx, ry + row_h / 2.0, val_txt, ha="left", va="center", fontsize=7.75, fontweight=fw, color=tc, zorder=4)

    out1 = OUT_DIR / "three_operators_joint_workflow_and_pitfalls.png"
    out2 = FIG_DIR / "12_three_operators_joint_workflow.png"
    fig.savefig(out1, dpi=150)
    shutil.copy2(out1, out2)
    plt.close(fig)
    return [out1, out2]


def update_readme_html() -> None:
    html_path = ROOT / "开始阅读.html"
    if not html_path.exists():
        return
    html = html_path.read_text(encoding="utf-8")
    marker = "<h2>六、自检结果</h2>"
    card_block = """  <div class="card">
    <h3>图 09~12：三大核心算子（工况与转频 / 阶次能量 / 轴承包络）输入输出、计算推演、实例操作与避坑详解大图</h3>
    <img src="figures/09_op01_regime_speed_explained.png" alt="算子01深度图文详解">
    <br><br>
    <img src="figures/10_op02_order_energy_explained.png" alt="算子02深度图文详解">
    <br><br>
    <img src="figures/11_op03_bearing_envelope_explained.png" alt="算子03深度图文详解">
    <br><br>
    <img src="figures/12_three_operators_joint_workflow.png" alt="三大核心算子联合实战全景与避坑总表">
  </div>
"""
    if "09_op01_regime_speed_explained.png" not in html and marker in html:
        html = html.replace(marker, card_block + "\n  " + marker)
        html_path.write_text(html, encoding="utf-8")


def main() -> None:
    p1 = build_image_01()
    p2 = build_image_02()
    p3 = build_image_03()
    p4 = build_image_04()
    update_readme_html()

    subprocess.run([sys.executable, str(ROOT / "src" / "check.py")], check=True)

    zip_base = OUT_DIR / "CMS_Agent_V3"
    shutil.make_archive(str(zip_base), "zip", root_dir=ROOT.parent, base_dir="CMS_Agent_V3")

    print("SUCCESS: Regenerated 4 deep-dive tutorial images and repackaged CMS_Agent_V3.zip")
    for p in (p1[0], p2[0], p3[0], p4[0], OUT_DIR / "CMS_Agent_V3.zip"):
        print(" ->", p, f"({p.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
