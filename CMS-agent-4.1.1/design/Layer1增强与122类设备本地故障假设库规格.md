# Layer 1 增强门控与 122 类设备本地故障假设库规格说明

> 本文档作为 `design/双层漏斗架构与弱先验诊断规格.md` 的工程增量升级规格，源自现场离心通风机（电机负载端 V 向 `23.056 mm/s` 报警 + `CMS_Waveform_32768pts_25600Hz.csv`）真机实测暴露的四大短板：表头/列数错位、双时基 4.065% 频偏、工程单位缺失、单指标漏检高频 PWM 边带与超高频局部高峭度。

## 1. Layer 1 新增模块一览

### 1.1 格式与时基自检算子（`src/format_timebase_audit_operator.py`）
- **核心入口**：`audit_waveform_csv(csv_source, nominal_fs=None, alarm_velocity_rms_mm_s=None, config=None, return_detail=False)`
- **四大前置校验**：
  1. **表头与列数一致性校验**：自动拦截如“4 列头 vs 5 列数据”的未命名冗余列，并执行脏行、NaN/Inf、直流偏置、平顶削波及 8 段 RMS 稳态变异系数（CV）检查。
  2. **多时间轴冲突检测与物理锚点自校准**：自动识别所有单调递增时间列并推算对应采样率；当标称采样率与时间轴推算采样率偏差超过 `±1.0%` 时，利用 **2×工频（100.0 Hz）对齐误差** 与 **2.5–5 kHz 高频包络谱 50 Hz 整数倍边带命中数** 对候选采样率打分，自动优选真实物理时基并标记 `timebase_conflict=True`。
  3. **量纲缺失与报警值积分闭环**：当表头缺失 `m/s²` / `g` / `mm/s` 时，按 `m/s²` 与 `g` 分别对 10–1000 Hz 频域积分求速度有效值，与相邻时刻 CMS 报警速度值比对（默认容差 `±25%`）闭环反推量纲，同时标红 `unit_missing_in_header=True`。
  4. **三态门控输出**：`PASS`（完全合规）、`WARN_CALIBRATED`（已自动校准放行并留痕）、`BLOCK_INVALID`（量纲或数据异常阻断，严禁进入下游误诊）。

### 1.2 多频段联合诊断规则引擎（`src/multiband_joint_rules_operator.py`）
- **核心入口**：`evaluate_multiband_joint_rules(acc_samples, fs, sentinel_quadrant=None, direction_ratio_vh=None, direction_ratio_a=None, config=None, return_detail=False)`
- **三频段物理切分**：
  - **LF 机械速度段（10–1000 Hz）**：频域积分速度总 RMS、主导单峰频率及单峰速度能量占比、次主导峰及谐波族、100 Hz 二倍工频。
  - **HF 电磁与共振段（1–5 kHz）**：加速度能量占比、主峰频率及 2.5–5 kHz Hilbert 包络谱对 50 Hz 整数倍边带的信噪比命中数。
  - **UHF 冲击与摩擦段（5–10 kHz）**：局部带通峭度（Pearson）及局部包络主峰与低频主峰的同步性判定。
- **6 条可审计联合规则（`R1` ~ `R6`）**：
  - `R1_LF_DOMINANT_VELOCITY`：速度超标且单峰贡献 ≥ 60% 速度能量（不平衡/共振/松动主候选）。
  - `R2_DUAL_LF_NON_INTEGER_PEAKS`：双低频非整数倍主导峰并存（皮带增速/双轴/气动或外部激励）。
  - `R3_HF_PWM_OR_EM_COMB`：1–5 kHz 占 ≥ 40% 加速度能量且包络命中 ≥ 3 个 50 Hz 整数倍高信噪比峰（PWM 载波/电磁槽谐波）。
  - `R4_UHF_SYNC_RUB_OR_LUBE`：5–10 kHz 局部峭度 ≥ 5.0 且包络主峰与低频主峰同步（早期碰摩/润滑不良/松动敲击）。
  - `R5_UHF_ASYNC_BEARING_IMPACT`：5–10 kHz 局部峭度 ≥ 5.0 且包络主峰非同步（早期滚动轴承剥落待补证）。
  - `R6_SENTINEL_WAVEFORM_FUSION`：联动 Layer 1 温振四象限（Q1~Q4）与三轴方向比（V/H、A/max）动态升级处置建议。

## 2. 122 类 CMS 设备本地故障假设库（`data/fault_hypothesis_kb/`）

- **资产结构**：
  - `data/fault_hypothesis_kb/hypotheses_catalog.json`：22 条标准机理故障假设词典（涵盖通用低频、电磁/PWM、轴承摩擦与剥落、风机气动、泵类气蚀、螺杆啮合、齿轮调制、低速窑磨、往复冲击、多驱协同及模板治理风险）。
  - `data/fault_hypothesis_kb/equipment_122_profiles.json`：100% 映射 `data/topology.json` 中的 **全部 122 种 CMS 设备模板**（6 大族群：直联旋转流体机械族 38、齿轮变速传动族 38、往复与冲击脉动族 17、多电机双驱协同机组 11、单电机残缺模板族 10、皮带与耦合器滑差族 8），支持模板 ID、标准名、别名及子串模糊检索，并对单电机残缺与借用模板自动打标预警。
- **本地零依赖调用方式**：

```python
import sys
sys.path.insert(0, "src")
from fault_hypothesis_engine import run_layer1_to_kb_pipeline

result = run_layer1_to_kb_pipeline(
    csv_path="path/to/CMS_Waveform_32768pts_25600Hz.csv",
    equipment_query="离心通风机",      # 自动通过别名命中模板 #72 离心式风机
    alarm_velocity_rms_mm_s=23.056,   # 可选：用于缺单位时积分闭环反推量纲
    sentinel_quadrant="Q3",           # 可选：来自 Layer 1 10分钟哨兵的温振象限
    return_detail=True,
)
```

- **后续扩展方式**：直接编辑 `data/fault_hypothesis_kb/hypotheses_catalog.json` 或 `equipment_122_profiles.json` 增补现场专属假设与别名，无需修改 Python 引擎代码即可本地生效；如需按 `topology.json` 重新生成基线，运行 `python3 src/build_fault_hypothesis_kb.py`。

## 3. 新增可视化图示资产

- `figures/17_upgraded_layer1_kb_architecture.png`：升级版双层架构（Layer 1 格式自检 + 联合诊断规则）与 122 类设备本地故障假设库全景框架图。
- `figures/18_format_audit_joint_rules_explained.png`：离心通风机真机实测全链路推演详解图（双时基物理锚点校准 + 三频段能量/峭度 + 122 设备库分级推理输出）。


---

## 附录：v3.2（P0/P1 实战强化）增量变更契约

1. **多轴防呆接口**：`audit_triaxial_bundle(axis_sources, ...)` 返回 `TriaxialBundleAuditResult`，包含 `status`（`PASS` / `WARN_CALIBRATED` / `DUPLICATE_CHANNEL_BLOCK` / `BLOCK_INVALID`）、`duplicate_pairs`、`direction_ratios_valid`、`direction_ratio_vh`、`direction_ratio_a` 及 `pair_checks`。
2. **跨层电磁屏蔽契约**：`MultibandJointResult.em_contaminated_bands_hz` 在 R3 命中时自动输出受污染频带（如 `[[1000.0, 5000.0]]`），由 `run_layer1_to_kb_pipeline` / `run_triaxial_layer1_to_kb_pipeline` 自动透传至 `blind_bearing_screening(..., em_excluded_bands_hz=..., known_fr_hz=...)`。
3. **已知轴频先验与从动轴模式**：`evaluate_multiband_joint_rules(..., known_shaft_freqs=...)` 与 `infer_rated_guided_speed(..., driven_shaft_rpm=...)` 严格隔离电机极对数滑差窗与从动轴已知转频锁定窗。
4. **结构化补证消项契约**：`HypothesisInferenceResult` 新增 `structured_supplement_checklist`（`[{"item_key", "description"}]`）与 `auto_cleared_supplements`（可审计自动消项记录）。
