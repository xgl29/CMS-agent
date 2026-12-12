# 风电 2TS / 2TRB 分离式主轴承专用诊断扩展包 (`wind_2ts_main_bearing`)

面向 **CMS-agent V4.3+ 外挂设备框架** 开发的模块化独立诊断扩展包，专为 **5–17 rpm 超低速、变速变载、强波阵面/应力释放干扰** 的风电机组分离式圆锥滚子主轴承设计，可零代码修改迁移至任意同类型 2TS / 2TRB 轴承。

## 1. 目录结构
- `plugin_manifest.json`：声明式插件清单（供 CMS-agent Demo 外挂设备界面自动发现与模式切换）。
- `configs/`：
  - `timken_2ts_8mw_d1500_d1350.json`：当前 8MW 实测轴承预设（前 `d1500×D1965×T220, Z=56, α=21.8°`；后 `d1350×D1740×T190, α=21.8°`；负游隙 `-0.74~-0.30 mm`；8 通道同步拓扑）。
  - `generic_2trb_template.json`：可迁移通用模板（任意机型只需复制修改几何参数、测点映射与齿轮箱速比即可生效）。
- `kb/`：`hypotheses_wind_2ts.json`（5 类专属机理）与 `maintenance_wind_2ts.json`（四级大部件运维 SOP 与防误换红线）。
- `src/`：
  - `plugin_interface.py`：标准 `ExtensionPlugin` 与 `PluginRegistry` 协议（支持 `extension_only` / `hybrid_with_native` / `native_fallback` 三种运行模式）。
  - `bearing_kinematics.py`：通用圆锥滚子轴承运动学阶次计算器（精确图纸参数优先，缺滚子均径/节径时自动物理边界估算并标注来源）。
  - `signal_operators.py`：R0 低速转数门控、8 通道同步波阵面/应力释放掩码滤除、角域重采样（COT）、自适应高频带通、角域包络谱与循环相干（CSC）。
  - `regime_binning.py`：转速 × 功率二维工况分箱基线与 Z-score 退化评估。
  - `diagnosis_engine.py`：滚子微剥落 / 内圈打滑 / 预紧丧失 / 齿轮箱串扰 / 波阵面伪影五向竞争裁决引擎。
  - `visualizer.py`：8 通道空间定位图与角域包络/CSC 图谱渲染器。
  - `plugin_entry.py`：`Wind2TSMainBearingPlugin` 插件入口。
- `tests/test_wind_2ts_extension.py`：覆盖运动学、波阵面抑制、微剥落定位、内圈打滑、齿轮箱串扰隔离与跨机型迁移的完整测试集。

## 2. 如何迁移至其他同类型轴承
无需改动任何 Python 代码，只需二选一：
1. 在 `configs/` 下新增 JSON 配置文件（以 `generic_2trb_template.json` 为模板），填入目标轴承的 `bore_d_mm`、`outer_D_mm`、`width_T_mm`、`roller_count_Z`、`contact_angle_deg`、`negative_clearance_mm` 及测点拓扑；
2. 或在调用 `DiagnosisContext` 时通过 `profile_override` 传入目标机型的动态 JSON 参数。

## 3. 快速验证
```bash
python3 -m unittest discover -s tests -v
# 或在安装 pytest 的环境中运行：
pytest -q
```
