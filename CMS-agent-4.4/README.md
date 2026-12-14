# CMS-agent V4.4 试验版

[配置与启动](V4.4_使用与变更.md)

验收记录与版本对照随本地交付包提供。

下文沿用 V4.3 基线说明。默认通用引擎为 4.3，风电为 1.0.0。

# CMS-agent V4.3 模块化诊断工作台


V4.3 将通用设备内核、报告引擎、外挂扩展协议和本地工作台分层。通用诊断覆盖 6 大设备族与 122 类模板，管理摘要按同一组数值证据生成四组工程图。外挂设备页签提供风电 2TS 主轴承预设和通用 2TRB 迁移模板，可按需对照原生引擎。

启动与文件格式见 [工作台使用说明](工作台使用说明.md)。

- [工作台使用说明](工作台使用说明.md)
- [V4.2 基线记录](V4.2_变动报告.md)
- [可倾式湿磨机扩展导入](extensions/wetmill/README.md)

## 开发基线

在 Windows 上使用 64 位 Python 3.12 安装开发依赖并运行项目现有测试。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q tests src
.\.venv\Scripts\python.exe launch_workbench.py
```

仓库提供源码、知识库初始数据、导入模板和合成样本。调试时可用 `CMS_WORKBENCH_HOME` 指向独立运行目录，再放入所需的 `data/`、`templates/` 和本地资料，防止工作台保存内容写入待提交的初始数据。实测原始数据、工程台账、历史报告和验收记录随完整的 [V4.1.1 发布包](https://github.com/xgl29/CMS-agent/releases/tag/v4.1.1) 保留。

---

以下为完整发布包的历史工程记录。其中资料路径以解压后的完整发布包为准。

# CMS 故障诊断 Agent · V3 工程验证包

先双击根目录的 **开始阅读.html**。浏览器离线打开即可看实施方案、现场案例与示例图。可编辑 Word 版为 design/故障诊断Agent实施说明.docx；Excel 工程台账位于 design，适合项目评审时逐行填写。现场人员可直接打开 **reports/现场报警复核卡.html**，从 2 号高压机的 OBS 观测跳回来源图。当前 CMS 波形仅可导出图片，数值计算分支使用合成数据。

## 包内资料

| 路径 | 用途 |
|---|---|
| 开始阅读.html | 系统功能对照、试点架构、证据分级、2号高压案例、开发排期与验收 |
| design/工程台账与设备映射.xlsx | 算子登记、122 类模板、809 行测点、37 条设备级快照对应的实例能力、旧铭牌纠偏、实施与字段交接 |
| design/evidence | 历史截图 shot16/18/19，以及本轮用户提供的速度、低频加速度两张原图 |
| data/exports | 原始 3、4 级报警汇总导出；两个 .xls 文件内部均为 OOXML |
| data/cms_alarm_snapshots.csv | 将两份导出转成统一格式，保留原列、文件、行号和快照键 |
| data/topology.json | 122 类候选模板及 809 行点位，虚拟边默认待现场核验 |
| data/events.json、demo_pump.npz、demo_trend.csv | 可重复生成的泵组实验，设备 SIM-PUMP-01；与现场资产隔离 |
| reports | 已生成的 37 条真实摘要复核卡、7 个合成窗口的计算记录 |
| figures | 可单独插入 PPT 的演示图，图注注明真实导出或模拟来源 |
| src | 汇总导入、条件回放、信号算子、绘图与本地审核程序 |

## 运行

建议 Python 3.11 或 3.12。解压后在包含此 README 的目录执行。所有命令均为本地文件操作。预置 HTML 和图片可直接查看。

```sh
python -m pip install -r requirements.txt
python src/replay.py
python src/figures.py
python src/check.py
python src/workorders.py import
python src/workorders.py list
```

在 Windows 系统上可以用 py 替换 python。重新生成合成波形，执行 `python src/make_fixture.py`，随后重新运行回放、绘图。中文绘图需要系统有微软雅黑、思源黑体、苹方等任一种受支持字体。查看默认输出时，打开 reports/replay.json、reports/cms_review_cards.json。

导入同结构的新 CMS 文件，在命令中换成自己的文件路径。
```sh
python src/import_alarms.py "data/exports/待处理报警-3级.xls" "data/exports/待处理报警-4级.xls" --out data/new_snapshots.csv
python src/replay.py --alarms data/new_snapshots.csv --out reports/new
python src/workorders.py --db reports/new/drafts.sqlite import --cards reports/new/cms_review_cards.json
```

本地审核流程示例：先用 list 取得实际 ID 和当前 revision，再把下例数字替换成对应值。检查事实与证据位置由审核人填写。每次提交增加一个版本；已过期版本会报错。重新导入相同快照不会新建第二张草稿。不同导出时刻内容变化可能产生新快照，生产对接需用原厂事件标识或经确认的事件归并规则。
```sh
python src/workorders.py feedback 1 0 待补证 --reviewer "演示审核人" --finding "待补同工况实测转速" --evidence "演示记录/复核表"
```

## 对接新的波形

复制 data/events.json 中一条稳态记录，填写经校核的设备、测点、含时区的采样时刻、运行反馈与转速来源。在同目录放数值波形 NPZ，velocity_v 为 mm/s，acc_v 为 m/s²，均为一维等间隔采样。按实际 Fs 和有效通带设置 velocity_band、demod_band；以型号和几何依据填写 bearing_orders。两通道采样率或采集时刻不同，应拆为独立记录。波形的设备、测点和时刻须与事件一致，sha256 取自原文件；完成质量检查后才标为 validated。使用 `python src/replay.py --input 自己的目录/events.json --out reports/new`。商业接口字段以供应商授权文档为准，示例 schema 仅用于本地交换。

## 与 V2 的对应关系

说明书和离线蓝图合并至首页；两个旧台账合并并区分模板与实例；10 个算子改作有限范围的特征计算或独立参考函数；编排器改为可复算的确定性回放；原先带默认假设的 PostgreSQL 种子库由本地审核 SQLite 示例和待核对的实例表接替。根因打分、固定检修参数及自动发布工单从交付路径移除。正式 CMS API、EAM 写入、LLM/RAG 和在线实时任务列入联调范围。回归通过代表所列离线用例通过，设备诊断准确率需要现场独立事件另行测量。


## 图片证据如何扩充

将用户有权使用的 CMS 图片放到 design/evidence，在 data/screen_observations.csv 中每个可读游标或列表值登记一行。对照源图填写观测 ID、CMS 设备编码、物理测点、显示时刻、精度、方向、指标、数值、单位和位置。将截图读数、原厂候选、工程师判断分开。执行 python src/evidence_cards.py 刷新示例档案和 HTML。按设备归档图证不会自动认定它与某条汇总报警属于同一事件。换一批现场数据重用时，使用 python src/evidence_cards.py --alarms data/new_snapshots.csv --observations data/new_observations.csv --out reports/new，随后将新目录中的 cms_review_cards.json 导入本地审核程序。归档使用本地时刻原文，跨系统前核实双方时区。


## 双层漏斗重构架构（适配 10 分钟离散快照与弱先验冷启动）

详见 `design/双层漏斗架构与弱先验诊断规格.md` 及新增详解大图 `figures/13~16`：
- **第一层（Layer 1）**：`src/snapshot_sentinel_operator.py` — 10 分钟离散唤醒快照（非连续采集）温振三轴哨兵，执行同批次对齐、多点防抖无 PLC 状态机（自动屏蔽冷机爬坡误报）、加载/卸载双台阶统计分层、三轴方向比与温振四象限耦合。
- **第二层（Layer 2 · L1 弱先验）**：`src/weak_prior_screening_operator.py`（仅工频额定转速滑差窗引导 + 无轴承型号多带优选盲包络）、`src/cepstrum_sideband_operator.py`（算子 04 无齿数倒谱调制族）、`src/cross_point_trend_operators.py`（算子 05 跨测点幅值比 + 算子 06 同工况 Theil-Sen 劣化趋势）。
- **第二层（Layer 2 · L2 精确复核）**：保留既有 `regime_speed_operator.py`、`order_energy_operator.py`、`bearing_envelope_operator.py` 全部严格契约。
- **重新生成 13~16 号大图**：`python3 src/generate_two_layer_diagrams.py`；**全量自检**：`python3 src/check.py`。


## 本次升级新增（Layer 1 增强门控 + 122 类设备本地故障假设库）

| 路径 | 用途 |
|---|---|
| `src/format_timebase_audit_operator.py` | Layer 1 格式与时基自检算子（列数校验、双时基 100Hz/50Hz 物理锚点自校准、报警速度积分量纲闭环） |
| `src/multiband_joint_rules_operator.py` | Layer 1 多频段联合诊断规则引擎（LF 10-1000Hz / HF 1-5kHz / UHF 5-10kHz 三段切分与 R1~R6 规则） |
| `data/fault_hypothesis_kb/` | 适配 CMS 全部 122 种设备模板的本地 JSON 故障假设库（22 条机理词典 + 122 设备画像与别名映射） |
| `src/fault_hypothesis_engine.py` | 本地零依赖故障假设检索与推理 SDK（`FaultHypothesisKB` 与一键流水线 `run_layer1_to_kb_pipeline`） |
| `design/Layer1增强与122类设备本地故障假设库规格.md` | 本次升级的完整数据结构、算子契约与本地调用说明 |
| `figures/17_upgraded_layer1_kb_architecture.png` | 升级版整体架构与 122 类设备本地故障假设库全景框架示意图 |
| `figures/18_format_audit_joint_rules_explained.png` | 离心通风机真机实测全链路闭环详解大图 |


---

## v3.2 升级说明（P0 / P1 实战强化）

基于离心通风机真机三轴波形与 `33.994 Hz` 已知转频复测暴露出的工程问题，v3.2 完成以下 4 项核心升级：

1. **[P0] Layer 1 多轴同源/重复防呆算子 (`audit_triaxial_bundle`)**
   - 文件：`src/format_timebase_audit_operator.py`
   - 对联合上传的 A/H/V 三轴文件自动执行 MD5 哈希比对、逐点最大差与 Pearson 相关系数 `|r|` 校验。
   - 若任意两轴 MD5 相同或 `|r| >= 0.999`，立即触发 `DUPLICATE_CHANNEL_BLOCK`，强制置空 `V/H` 与 `A/max(V,H)` 并阻断 R6 三轴方向比融合，防止假三轴（`A/max=1.0`）误报“轴向不对中”。
2. **[P0] Layer 2 盲轴承筛查 50 Hz 电磁谐波屏蔽与 R3 黑名单联动 (`blind_bearing_screening`)**
   - 文件：`src/weak_prior_screening_operator.py`
   - 自动屏蔽 `k × 50 Hz ± 1.5 Hz` 工频电磁/PWM 包络峰，并接收 Layer 1 R3 输出的 `em_contaminated_bands_hz`（如 `1000–5000 Hz`），优先在干净高频共振带（`>4.5 kHz`）执行盲筛。
   - 支持传入 `known_fr_hz`，当高频包络主峰与转频同步时，明确区分为“同步碰摩/润滑调制”而非非同步滚道剥落。
3. **[P1] 已知转频/多轴先验注入 (`known_shaft_freqs` & `driven_shaft_rpm`)**
   - 文件：`src/multiband_joint_rules_operator.py`、`src/fault_hypothesis_engine.py`、`src/weak_prior_screening_operator.py`
   - `evaluate_multiband_joint_rules` 接入 `known_shaft_freqs`（如 `{"fan": 33.994}`），R1 自动标记 `confirmed_1x_match=True`，R2 自动升级为“已确认双轴传动比并存”；KB122 命中 `confirmed_1x_match` 时自动提升 `HYP_UNBALANCE_1X` 权重至 Rank #1。
   - `infer_rated_guided_speed` 新增 `driven_shaft_rpm` 模式，以 ±3% 窄窗直接锁定从动轴 1X，不再把皮带增速风机轴误按电机极对数反推同步速。
   - 新增一键三轴联合诊断入口 `run_triaxial_layer1_to_kb_pipeline`。
4. **[P1] KB122 补证清单结构化去重与自动消项**
   - 文件：`src/fault_hypothesis_engine.py`
   - 引入规范化 `item_key` 补证字典，彻底合并不同措辞的重复项（如 4 条重复的三轴波形提示合并为 1 条），并依据上下文（已锁定 1X、已提供有效三轴、已接入 10 分钟温振象限）自动消项并记录 `auto_cleared_supplements`。

---

## V3.3 升级说明（基于 2#低压螺杆式空压机 `YB020802` 真机实测闭环）

1. **[P0 升级 #1] 变频器 (VFD) 非 50Hz 载波对称边带动态识别 + 盲轴承峭度硬门控**：
   - `multiband_joint_rules_operator.py` 新增 `_detect_vfd_carrier_sidebands`，自动识别 `3.94~4.07 kHz` 载波簇的 $\Delta f = 2f_e = 67.15\text{ Hz}$ 对称边带并输出 `em_modulation_freqs_hz`；
   - `weak_prior_screening_operator.py` (`blind_bearing_screening`) 自动屏蔽动态变频边带并增加时域/带内峭度硬门控（`min_impact_kurtosis=2.05`，带内 `3.8`），彻底消除将低峭度（`Kurtosis=1.91`）平稳载波调制误报为轴承局部剥落的缺陷。
2. **[P0 升级 #2] 高阶机械啮合谐波梳提取算子与联合规则 `R7_HARMONIC_COMB_MESH`**：
   - 新增 `_detect_harmonic_combs`（含低阶基波命中与阶次最大公约数 `GCD=1` 连续阶约束），精准提取 `270.58 Hz`（17 阶螺杆阴阳转子啮合族）与 `422.17 Hz`（12 阶增速齿轮啮合族）及双梳有理数锁相比 `39:25`。
3. **[P1 升级 #3] 10分钟温振哨兵五态机加固（锁定开机冷爬坡段 + 新增停机余热反扑态 `off_heat_soak`）**：
   - `snapshot_sentinel_operator.py` 锁定 `cold_start_ramp` 于开机初始升温段，防止热平衡期加卸载局部温波（`4~6°C`）倒退回冷爬坡；新增 `off_heat_soak` 隔离停机后风扇停转引起的余热反扑（`71.0°C`），防止污染环境温度基线 `T_env=27.1°C`。
4. **[P1 升级 #4] 32K 波形与 10 分钟快照自动时空对齐 + 冷机热爬坡温-振强负相关检验**：
   - 新增 `match_waveform_to_snapshot` 自动锁定 32K 波形抓拍于 `2026-10-21 06:27:24`（`#38` 冷机爬坡峰值点，`T=33.0°C`），并计算爬坡期温-振相关系数 `r = -0.937`。
5. **[P1 升级 #5] V/H/A 三轴全频谱并集融合 + 冷/热态轴向方向比协同（`R6_DIRECTION_ANISOTROPY`）**：
   - `run_triaxial_layer1_to_kb_pipeline` 对三轴全量执行频谱与谐波梳提取并做并集融合，同时融合热平衡加载态轴向比 `A/max(V,H)=1.454 >= 0.65` 触发 `HYP_MISALIGNMENT`。
6. **[P2 升级 #6] 三轴倾角（`inc_v/h/a`）姿态诊断与 CMS 温振 Excel 原生加载器 `load_cms_trend_excel`**：
   - 自动识别 `07:37`（`T=47.4°C`）`倾角-A` 由 `1.571°→1.561°`（`-0.010°`）的热膨胀微位移，并与传感器松动脱落（`>=0.50°`）区分。
7. **[P2 升级 #7] 补证清单语义归并规则扩展（零 `CUSTOM::` 冗余）**：
   - 新增 `NEED_ROTOR_TEETH_AND_LOAD_STATE`、`NEED_SAME_REGIME_TREND`、`NEED_GEAR_TEETH_AND_RATIO`、`NEED_GEAR_LUBE_AND_CHIP_CHECK` 等归并规则。
8. **[全新模块 A] 独立维保建议知识库（`data/maintenance_kb/` + `src/maintenance_kb_engine.py`）**：
   - 独立维护 22 条故障假设专属维保规程（`MAINT_*`）与 6 大设备族群预防性维保指南，按可能性等级输出响应时效、在线复核动作、计划停机维保措施、备件工具、验收标准与防过度维修红线。
9. **[全新模块 B] 诊断结果图表整理与简易结论输出模块（`src/diagnosis_report_visualizer.py`）**：
   - 提供 `run_end_to_end_diagnosis_and_report`、`render_diagnosis_summary_figure` 与 `build_concise_conclusion_report`，一键输出全数值标注的四宫格工程诊断大图（`figures/20_yb020802_diagnosis_visual_summary.png`）与结构化简易结论及维保建议报告。


---

## V3.3.2 通用化与工程增强说明（基于 XHG4 离心泵真机闭环）

1. **彻底消除诊断大图与维保库硬编码（`src/diagnosis_report_visualizer.py`、`src/build_maintenance_kb.py`、`src/fault_hypothesis_engine.py`）**：
   - 所有设备信息、温振状态色带、坐标刻度、分频段 RMS、低频速度谱/高频加速度谱主导峰、结论卡与维保建议卡均由实际输入数据动态驱动；修复非 144 行温振数据引发的 `IndexError`；适配 `采集时间`、`设备编号：`、`Inclination-V/H/A` 等导出表头。
2. **[P0 #1] 多泵房停机/运行双特征状态机（`src/snapshot_sentinel_operator.py`）**：
   - 引入高频加速度双峰分布与低频速度联合判据，有效滤除邻机地面串振，准确标定停机环境温基线 `T_env` 与净温升，消除 `Q4_THERMAL_ONLY` 误报。
3. **[P0 #2] 盲轴承比例容差工频屏蔽 + 带内峭度硬门控（`src/weak_prior_screening_operator.py`）**：
   - 工频屏蔽升级为 `±1.8%` 比例容差（覆盖传感器采样时钟漂移），并强制要求全频或优选带内峭度 `≥ 3.80`，杜绝高斯平稳信号被误报为轴承局部剥落。
4. **[P2] 本地知识库自动自检重建（`src/kb_bootstrap.py`）**：
   - 缺失 `data/topology.json` 或两大 JSON 知识库时自动从 `design/工程台账与设备映射.xlsx` 重建。
5. **可编辑 Word 诊断报告导出（`src/export_editable_word_report.py`）**：
   - 一键生成含 4 张独立高清子图、原生可编辑指标表、分级维保处置表与现场复核签字表的 `.docx` 报告。
6. **故障库与维保库 Excel 双向导入/导出（`src/kb_excel_io.py` + `templates/`）**：
   - `templates/故障假设知识库_导入模板.xlsx` 与 `templates/维保建议知识库_导入模板.xlsx` 可直接在 Excel 中编辑维护；
   - 导入命令：`python3 src/kb_excel_io.py import --fault-xlsx templates/故障假设知识库_导入模板.xlsx --maint-xlsx templates/维保建议知识库_导入模板.xlsx`；
   - 一键诊断入口 `run_diagnosis.py` 亦支持 `--fault-kb-xlsx` 与 `--maint-kb-xlsx` 参数实时导入。
