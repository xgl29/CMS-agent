#!/usr/bin/env python3
"""
构建独立维保建议知识库 (Maintenance Recommendation Knowledge Base Builder — v3.3)
生成文件：data/maintenance_kb/maintenance_recommendations_catalog.json

设计原则：
1. 与 `data/fault_hypothesis_kb/` 对偶独立建模，按 `hypothesis_id`（覆盖全部 22 条标准机理故障假设）
   及 `equipment_family`（覆盖 6 大 CMS 设备族群）提供结构化维保建议，方便诊断流水线、图表模块及离线大模型直接调用；
2. 严守 V3 工程红线：所有可能性分级均采用可审计证据链分级（`PRIMARY_CANDIDATE` 首要可能 / `SECONDARY_CANDIDATE` 次要可能 / `WATCH_ITEM` 跟踪观察），
   绝不输出任何伪造故障概率百分比（%）；
3. 每条维保建议包含：
   - `maintenance_id`: 维保规程唯一编码（如 `MAINT_VFD_PWM_EM_HARMONIC`）
   - `hypothesis_id` / `name_zh` / `category`
   - `urgency_by_tier`: 不同可能性等级下的建议响应时效
   - `possibility_basis_guide`: 可能性成立的物理判据摘要
   - `online_inspection_actions`: 不停机在线复核与点检动作（3~4条）
   - `scheduled_maintenance_actions`: 计划停机检修与维保处置措施（3~4条）
   - `spare_parts_and_tools`: 推荐准备的备件与专用检测工器具
   - `acceptance_criteria`: 维保完成后的复测验收量化标准
   - `safety_and_redlines`: 防过度维修与现场安全红线提示
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from maintenance_kb_engine import catalog_action_metadata, safe_online_actions

KB_OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "maintenance_kb"


MAINTENANCE_ENTRIES: List[Dict[str, Any]] = [
    {
        "maintenance_id": "MAINT_VFD_PWM_EM_HARMONIC",
        "hypothesis_id": "HYP_VFD_PWM_EM_HARMONIC",
        "name_zh": "变频器 PWM 载波开关激励 / 电机电磁槽谐波专项维保规程",
        "category": "电气与电磁",
        "urgency_by_tier": {
            "PRIMARY_CANDIDATE": "班内/24小时内开展不停机电气与冷热态对比复核（无需盲目拆检轴承）",
            "SECONDARY_CANDIDATE": "72小时内结合电气点检核查变频器载波参数与接地碳刷",
            "WATCH_ITEM": "月度预防性电气巡检跟踪高频加速度基线",
        },
        "possibility_basis_guide": "高频加速度能量高度集中于 1~5 kHz 窄带载波（如 ~4 kHz 占比 >70%），伴随 50Hz 或变频 2f_e 等间距对称边带，且时域峭度低（Kurtosis < 2.5，呈连续正弦调制）、热平衡后振值随温升收敛。",
        "online_inspection_actions": [
            "查阅变频器运行面板：抄录当前输出电频率 f_e、PWM 载波频率 f_c（kHz）及三相输出电流不平衡度（应 <3%）",
            "对比冷机启机阶段与热平衡稳态阶段的高频加速度趋势：确认高频尖峰是否随油温/机温上升单调回落",
            "使用高频电流互感器或接地钳表检测电机机壳接地扁铁、变频电缆屏蔽层 360° 端接及轴电压放电情况",
        ],
        "scheduled_maintenance_actions": [
            "在避开电机机壳与端盖结构固有频率的前提下，协同电气工程师微调变频器 PWM 载波频率（如由 4.0 kHz 调整至 3.2 kHz 或 4.8 kHz）或启用随机载波调制",
            "检查并清理电机轴接地碳刷/导电环磨损粉尘，测量碳刷接触电阻；若配置绝缘轴承，测量轴承座对地绝缘电阻（应 >= 100 MΩ）",
            "紧固变频器输出侧 dv/dt 滤波器或正弦波滤波器接线端子，消除高频共模电流引起的机壳电磁啸叫",
        ],
        "spare_parts_and_tools": [
            "轴接地碳刷组件 / 导电纤维刷备件",
            "电能质量分析仪、高频钳形电流表、轴电压测量探头",
            "兆欧表（500V/1000V）与红外热像仪",
        ],
        "acceptance_criteria": "调整载波或完善轴接地后，电机负载端 1~5 kHz 窄带载波峰值下降 >= 40%，热平衡稳态高频加速度 RMS 稳定在历史基线 1.25 倍以内，且轴承包络谱无电蚀搓衣板谐波簇。",
        "safety_and_redlines": "防误修红线：当全频峭度 Kurtosis < 2.5 且能量集中于对称载波边带时，严禁将其误判为“滚动轴承毁灭性剥落”而盲目申请停机拆换电机轴承。",
    },
    {
        "maintenance_id": "MAINT_SCREW_ROTOR_MESH",
        "hypothesis_id": "HYP_SCREW_ROTOR_MESH",
        "name_zh": "螺杆机阴阳转子啮合激励 / 排气脉动与加卸载冲击维保规程",
        "category": "螺杆压缩",
        "urgency_by_tier": {
            "PRIMARY_CANDIDATE": "48小时内结合加载/卸载切换工况复核主机排气压力、油温与啮合谐波幅值",
            "SECONDARY_CANDIDATE": "周保窗口核查进气卸荷阀动作、油气分离器压差及冷却油路",
            "WATCH_ITEM": "保持 10 分钟温振哨兵双台阶（P25卸载/P75加载）独立斜率跟踪",
        },
        "possibility_basis_guide": "中高频检出严格整数倍螺杆转子啮合基频（f_mesh = Z_1 * f_male，如 270.6 Hz 的 1X~20X 谐波梳），且 10 分钟温振趋势呈现显著的冷机热爬坡下降与热平衡加/卸载双台阶特征。",
        "online_inspection_actions": [
            "现场记录空压机纯加载态与纯卸载态的排气压力（MPa）、喷油温度（°C）及油气分离器压差（ΔP 应 < 0.08 MPa）",
            "用听音棒或声学成像仪在主机阴阳转子进/排气端对比加载与卸载切换瞬间的气流脉动与止回阀动作声音",
            "检查冷机启机后前 30 分钟内温控旁通阀开启状态，确认冷态高粘度润滑油是否正常快速建温",
        ],
        "scheduled_maintenance_actions": [
            "取样化验螺杆主机冷却润滑油粘度、酸值、含水量及金属磨粒（铁谱/光谱），必要时更换润滑油及油过滤器滤芯",
            "拆检清洗进气卸荷阀、最小压力维持阀与断油止回阀，消除加/卸载切换时的气锤反冲与转子轴向窜动冲击",
            "在大修周期内使用塞尺复核螺杆阴阳转子啮合齿间间隙及排气端轴向推力间隙（防止热膨胀后排气端面擦碰）",
        ],
        "spare_parts_and_tools": [
            "螺杆空压机专用合成冷却油、油过滤器滤芯、油气分离芯",
            "进气阀/最小压力阀维修包（密封圈、弹簧、止回阀片）",
            "油品取样瓶、精密塞尺与千分表",
        ],
        "acceptance_criteria": "油路与气阀维保后，冷机启机高频尖峰持续时间缩短至 <= 20 分钟，热平衡加载态啮合谐波族（1X~12X）合成 RMS 无周环比抬头，加卸载切换无异常金属撞击声。",
        "safety_and_redlines": "防误判红线：必须将冷机启机高油粘瞬态及卸载/加载正常台阶差与真正的主机转子干磨抱死区分开；只要温-振呈负相关收敛且热平衡温度稳定（<75°C），严禁盲目拆解螺杆主机。",
    },
    {
        "maintenance_id": "MAINT_GEAR_MESH_MODULATION",
        "hypothesis_id": "HYP_GEAR_MESH_MODULATION",
        "name_zh": "齿轮啮合磨损 / 内置增速齿轮谐波与边带调制维保规程",
        "category": "齿轮传动",
        "urgency_by_tier": {
            "PRIMARY_CANDIDATE": "48小时内核对齿轮副齿数比、检查齿轮油油位油质与磁堵磨屑",
            "SECONDARY_CANDIDATE": "下次计划停机窗口开观察孔检查齿面接触斑点与啮合侧隙",
            "WATCH_ITEM": "按月对比同负载工况下齿轮啮合频率 GMF 及边带能量比",
        },
        "possibility_basis_guide": "中高频检出与主轴或从动轴严格按有理数齿数比锁相的高阶啮合谐波梳（如 422.12 Hz 1X~13X，与螺杆啮合族呈 39:25 锁相），且倒谱检出转频调制间隔（如 16.68 Hz）。",
        "online_inspection_actions": [
            "核对设备传动台账与图纸：确认内置增速齿轮箱主动轮/从动轮齿数（Z1/Z2）及理论啮合频率 GMF",
            "在线检查齿轮箱油位视镜、供油压力（若有强制润滑油泵）及齿轮箱体表面温度分布",
            "对比 H（水平）/ A（轴向）/ V（垂直）三轴中高频啮合谐波幅值，判断是径向正齿轮还是斜齿轮轴向分力主导",
        ],
        "scheduled_maintenance_actions": [
            "停机拆下齿轮箱磁性放油螺堵与回油滤网，检查是否存在片状剥落铁屑或异常铜屑（保持架磨损）",
            "打开齿轮箱观察盖（或使用工业内窥镜）检查主/从动齿轮齿面是否有节线点蚀、胶合擦伤或偏载暗斑",
            "使用压铅法或百分表复核齿轮副啮合侧隙与齿顶间隙，以及高速小齿轮轴推力轴承游隙",
        ],
        "spare_parts_and_tools": [
            "工业内窥镜、磁性取样棒、压铅丝与百分表",
            "齿轮箱观察盖密封垫片、指定粘度极压齿轮油与油滤芯",
        ],
        "acceptance_criteria": "磁堵无大于 0.5 mm 片状剥落物，齿面接触斑点沿齿高 >= 50%、沿齿长 >= 70%，同负载下 GMF 及其 ±1X 边带幅值稳定无递增。",
        "safety_and_redlines": "斜齿轮副在正常带载下即存在一定 GMF 及其高次谐波；若边带不对称度低且无高峭度断齿冲击（Kurtosis < 3.5），以油品维护与趋势跟踪为主，勿盲目解体齿轮箱。",
    },
    {
        "maintenance_id": "MAINT_MISALIGNMENT",
        "hypothesis_id": "HYP_MISALIGNMENT",
        "name_zh": "轴系不对中（联轴器平行/角度偏心或热膨胀顶轴）维保规程",
        "category": "机械低频",
        "urgency_by_tier": {
            "PRIMARY_CANDIDATE": "计划停机窗口（7天内）使用激光对中仪复核冷/热态轴系对中与联轴器间隙",
            "SECONDARY_CANDIDATE": "双周保窗口检查联轴器弹性体磨损并复测热态轴向振动比",
            "WATCH_ITEM": "跟踪热平衡加载态轴向速度与轴向相对径向的幅值变化",
        },
        "possibility_basis_guide": "三轴速度中轴向占比显著偏高（A/max(V,H) >= 0.65，尤其在热平衡加载态轴向反超成为主导轴，如 2#低压热态加载 A/max(V,H)=1.45），或伴随温升发生机壳倾角微位移。",
        "online_inspection_actions": [
            "对比冷机启动与热平衡满载后的轴向速度及轴向比变化，核对是否存在热态对中偏差",
            "使用红外热像仪对联轴器护罩区域及电机负载端/主机输入端轴承座测温，检查联轴器是否存在异常摩擦发热",
            "频闪仪在线观察联轴器弹性梅花垫/膜片在带载旋转中有无明显扭振变形或胶粉脱落",
        ],
        "scheduled_maintenance_actions": [
            "停机拆开联轴器护罩，检查弹性体（梅花垫/柱销胶圈）是否老化开裂、膜片是否局部微裂纹，并核查两半联轴器轴向间距（DBSE）是否留足热膨胀余量",
            "使用双激光对中仪进行精密找正：根据驱动电机与被驱动主机/泵体实际运行温差预留热膨胀补偿量（冷态预偏置），将角度偏差与平行偏差控制在 <= 0.05 mm",
            "松开并重新按对角线力矩要求紧固电机底脚螺栓前，先用塞尺检查四个底脚是否存在 >0.05 mm 的软脚（Soft Foot）间隙并加减不锈钢垫片消除",
        ],
        "spare_parts_and_tools": [
            "双激光轴系对中仪、精密不锈钢调整垫片组（0.05~2.0 mm）、塞尺与扭矩扳手",
            "同型号联轴器弹性体 / 膜片组件备件",
        ],
        "acceptance_criteria": "激光对中平行与角度偏差均 <= 0.05 mm（0.05 mm/100 mm），软脚间隙 <= 0.05 mm；复机热平衡满载运行后轴向速度比 A/max(V,H) 回落至 < 0.55，轴向速度 RMS 下降 >= 35%。",
        "safety_and_redlines": "对于冷态轴向比低（<0.5）而热态加载轴向比高（>1.0）的设备，严禁只按冷态零偏差找正，必须计入电机与主机/泵体热膨胀高差或核查轴向推力传递（如泵叶轮水力推力/斜齿轮推力）。",
    },
    {
        "maintenance_id": "MAINT_UNBALANCE_1X",
        "hypothesis_id": "HYP_UNBALANCE_1X",
        "name_zh": "转子质量不平衡（1X 径向主导）维保规程",
        "category": "机械低频",
        "urgency_by_tier": {
            "PRIMARY_CANDIDATE": "72小时内安排停机叶轮清灰/结垢检查与现场动平衡校正",
            "SECONDARY_CANDIDATE": "周保窗口停机清理转子异物并复核配重块紧固状态",
            "WATCH_ITEM": "日常点检跟踪 1X 径向速度幅值随转速/负荷的变化",
        },
        "possibility_basis_guide": "10~1000 Hz 速度谱由已锁定的 1X 转频单峰绝对主导（能量占比 >= 60%），且径向（H/V）幅值显著大于轴向（A/max(V,H) < 0.5）。",
        "online_inspection_actions": [
            "使用激光转速计或光电键相核实实际工作转速，确认速度主峰频率与转子 1X 转频严格一致",
            "对比电机负载端与从动端的 1X 速度幅值，并结合相位查找不平衡源",
        ],
        "scheduled_maintenance_actions": [
            "停机打开机壳观察门，彻底清理叶轮叶片表面非对称积灰、结垢、物料粘附，检查叶片有无磨损穿孔或旧平衡块脱落",
            "清理后复机试车，若 1X 径向速度仍高于 ISO 20816-3 B 级上限（4.5 mm/s），在现场使用双通道动平衡仪执行单面/双面现场动平衡配重",
        ],
        "spare_parts_and_tools": [
            "便携式双通道现场动平衡仪（含光电转速传感器与反光贴纸）",
            "精密电子秤、不锈钢平衡配重块、清理铲刀与清洗剂",
        ],
        "acceptance_criteria": "动平衡符合 ISO 1940 G2.5（或 G6.3）等级要求，复机满转速下 H/V 向 1X 速度有效值回落至 <= 2.8 mm/s。",
        "safety_and_redlines": "在做现场动平衡加重前，必须先彻底清灰并紧固地脚螺栓（排除松动与基础共振放大），严禁在不洁叶轮或松动底脚上直接焊配重块。",
    },
    {
        "maintenance_id": "MAINT_LOOSENESS_SOFTFOOT",
        "hypothesis_id": "HYP_LOOSENESS_SOFTFOOT",
        "name_zh": "机械松动 / 电机底脚软脚 / 轴承座配合松动维保规程",
        "category": "机械低频",
        "urgency_by_tier": {
            "PRIMARY_CANDIDATE": "48小时内巡检并复紧地脚螺栓、台板焊缝与轴承座压盖",
            "SECONDARY_CANDIDATE": "周保窗口停机检查底脚垫片与软脚间隙",
            "WATCH_ITEM": "月度巡检抽查地脚螺栓防松标记线是否错位",
        },
        "possibility_basis_guide": "垂直向与水平向各向异性显著（V/H >= 2.0 或高次谐波 2X/3X/0.5X 丰富），提示底脚刚度不均或配合间隙偏大。",
        "online_inspection_actions": [
            "用移动测振笔依次测量电机四个底脚螺栓顶部 vs 公共底座台板处的垂直振动幅值差（若垫片上下振值相差 >30% 提示该脚松动）",
            "目视检查地脚螺栓防松划线、垫片群有无锈水吐出（微动磨损迹象）或灌浆层开裂",
        ],
        "scheduled_maintenance_actions": [
            "按规定扭矩用定扭扳手对称复紧电机及主机地脚螺栓、轴承座端盖螺栓，更换失效的弹簧垫圈或双螺母防松",
            "若检出电机软脚，测量各脚悬空量并使用整张不锈钢垫片（禁止超过 3 层碎垫片叠加）垫实",
        ],
        "spare_parts_and_tools": [
            "定扭矩扳手、塞尺、百分表（磁力表座）、整套不锈钢标准垫片",
        ],
        "acceptance_criteria": "底脚上下振动传递差 <= 15%，V/H 垂平比回归 0.6~1.6 合理区间，2X/3X 谐波能量占比显著下降。",
        "safety_and_redlines": "复紧电机底脚螺栓后必须复核联轴器对中状态，防止强行压紧软脚导致机壳变形与气隙偏心。",
    },
    {
        "maintenance_id": "MAINT_STRUCTURAL_RESONANCE",
        "hypothesis_id": "HYP_STRUCTURAL_RESONANCE",
        "name_zh": "机座/基础/管路结构共振放大维保规程",
        "category": "结构动力学",
        "urgency_by_tier": {
            "PRIMARY_CANDIDATE": "72小时内结合启停机变转速过程或微调变频转速（±2 Hz）验证共振放大",
            "SECONDARY_CANDIDATE": "计划停机窗口执行力锤敲击模态测试与支架刚度加固",
            "WATCH_ITEM": "关注工作转速附近振值对微小转速波动的敏感度",
        },
        "possibility_basis_guide": "特定单一方向（H 或 V）在工作转频或载波频率处幅值异常放大，而相邻方向幅值平缓，相位接近 90° 或对转速微调极其敏感。",
        "online_inspection_actions": [
            "若为变频机组，在工艺允许范围内将变频频率上调或下调 1.5~2.5 Hz，观察主导峰幅值是否骤降 >= 50%（共振跳频验证）",
            "检查进出口管路固定支架、膨胀节及公共钢结构底座是否存在悬臂振动放大",
        ],
        "scheduled_maintenance_actions": [
            "在变频器参数中设置共振跳跃频率（Skip Frequency Band），避开结构固有频率区",
            "对薄弱钢结构台板加焊筋板、补强二次灌浆或增设管路防振弹性支吊架以改变结构固有频率",
        ],
        "spare_parts_and_tools": [
            "力锤模态测试套件（或利用启停机 Coast-down 伯德图采集）、加强筋板与减振支吊架",
        ],
        "acceptance_criteria": "工作转速避开结构固有频率 ±15% 以上，主导共振峰幅值下降 >= 50%。",
        "safety_and_redlines": "未排除结构共振放大前，反复做现场动平衡往往收效甚微且配重敏感度极不稳定。",
    },
    {
        "maintenance_id": "MAINT_BEARING_EARLY_LUBE_RUB",
        "hypothesis_id": "HYP_BEARING_EARLY_LUBE_RUB",
        "name_zh": "轴承早期润滑不良 / 周期性轻微动静碰摩维保规程",
        "category": "轴承与摩擦",
        "urgency_by_tier": {
            "PRIMARY_CANDIDATE": "24小时内现场定量补脂并听诊轴承高频摩擦声，72小时内复测超高频峭度",
            "SECONDARY_CANDIDATE": "周保窗口检查迷宫密封/防尘盖间隙及油脂牌号兼容性",
            "WATCH_ITEM": "跟踪 5~10 kHz 超高频局部峭度与轴承座净温升 ΔT",
        },
        "possibility_basis_guide": "5~10 kHz 超高频局部峭度骤升（>= 5.0）且包络主峰与轴 1X 转频严格同步，反映转子每转一周发生一次局部油膜破裂或防尘盖/密封轻微擦碰。",
        "online_inspection_actions": [
            "核查该轴承最近一次补脂日期、牌号与注脂量；在运行中使用黄油枪缓慢定量补充规定牌号润滑脂（如 15~25 g），同时观察 5~10 kHz 峭度是否即时回落",
            "检查轴承端盖油封、甩油环或风扇罩是否存在每转一圈的周期性轻微刮擦",
        ],
        "scheduled_maintenance_actions": [
            "停机拆开端盖排脂孔清理陈旧硬化油脂，若存在不同基稠化剂油脂混用（如锂基与聚脲基混用）须彻底清洗换脂",
            "调整迷宫密封/挡油环同心度与轴向间隙，消除动静件局部擦碰",
        ],
        "spare_parts_and_tools": [
            "定量注脂枪、指定牌号电机轴承高温润滑脂（如 Mobil Polyrex EM 或同级）、超声波测听仪",
        ],
        "acceptance_criteria": "定量补脂稳定 2 小时后，5~10 kHz 超高频局部峭度回落至 < 4.0，轴承座温升无异常冲高。",
        "safety_and_redlines": "严禁一次性过量注脂（油脂填充量超过轴承腔 1/2~2/3 会导致搅拌发热使温度骤升 10~15°C）。",
    },
    {
        "maintenance_id": "MAINT_BEARING_SPALLING_ASYNC",
        "hypothesis_id": "HYP_BEARING_SPALLING_ASYNC",
        "name_zh": "滚动轴承早期/中期局部剥落（非同步冲击）维保规程",
        "category": "轴承与摩擦",
        "urgency_by_tier": {
            "PRIMARY_CANDIDATE": "24小时内补齐轴承型号转入 L2 算子 03 精诊，准备好同型号备件并在最近停机窗口更换",
            "SECONDARY_CANDIDATE": "72小时内加密高频波形采集至每日 1 次，跟踪冲击倍频与边带扩展",
            "WATCH_ITEM": "每周复核包络谱非同步主峰信噪比与时域峭度",
        },
        "possibility_basis_guide": "在避开电磁污染带并屏蔽 50Hz 及变频 2f_e 谐波后，干净高频共振带包络谱检出显著非转频整数倍冲击族（SNR >= 12 dB 且带内/全频峭度通过冲击门控）。",
        "online_inspection_actions": [
            "现场核对设备铭牌或维保档案，补录该测点精确轴承型号（如 6316 / NU318 等）及实测转速，自动激活 L2 算子 03 锁定 BPFO/BPFI/BSF/FTF",
            "每日监测轴承座表面温度与高频加速度 RMS，一旦出现“高频加速度反而下降但低频速度与温度同步飙升”（剥落磨平进入晚期）立即停机",
        ],
        "scheduled_maintenance_actions": [
            "领用原厂正品同型号轴承（注意游隙等级如 C3 及绝缘涂层要求），采用电磁感应加热器（110°C）热装更换故障轴承",
            "对拆下的旧轴承剖解拍照（记录外圈承载区/内圈滚道剥落坑间距与电蚀痕迹），录入 EAM 工单回执闭环",
        ],
        "spare_parts_and_tools": [
            "同型号滚动轴承备件（核对 C3 游隙/VL0241 绝缘后缀）、轴承感应加热器、液压拉马、内径千分尺",
        ],
        "acceptance_criteria": "更换轴承后高频加速度 RMS 降至 <= 3.5 m/s²，包络谱中非同步故障特征频族（BPFO/BPFI/BSF）完全消失，峭度回归 ~3.0。",
        "safety_and_redlines": "未核实轴承型号前严禁硬猜内圈/外圈/滚动体；且必须先确认已通过峭度硬门控与变频 2f_e 电磁屏蔽，防止误拆健康轴承。",
    },
]

# 为其余 13 条通用假设自动补齐标准化维保条目，确保 22 条假设 100% 映射无遗漏
_EXTRA_HYPOTHESIS_TEMPLATES: List[Dict[str, str]] = [
    ("HYP_BELT_SLIP_ECCENTRIC", "皮带轮偏心 / 皮带张紧异常 / 滑差双轴转频并存维保规程", "传动系统",
     "使用张力计复核皮带张紧力、激光皮带轮对中仪校准两轮端面共面度，检查皮带磨损及槽底接触情况。",
     "皮带张力计、激光皮带轮对中仪、同组配对 V 带/同步带备件", "主从动轴转频滑差率稳定在额定范围，皮带拍频与 2X 皮带频率幅值下降 >= 40%。"),
    ("HYP_MOTOR_AIRGAP_ECCENTRICITY", "电机定转子气隙偏心 / 转子断条电磁异常维保规程", "电气与电磁",
     "开展电机电流特征分析（MCSA）排查电源边带 ±2s*f_L，停机使用塞尺测量四象限气隙不均匀度（应 <= ±10%）并紧固机座。",
     "电能质量/MCSA 分析仪、长塞尺、绝缘电阻测试仪", "2f_e 电磁峰及极通过边带显著下降，四象限气隙偏差 <= 8%。"),
    ("HYP_AERO_STALL_BPF", "风机气动脉动 / 旋转失速 / 叶片通过频率（BPF）激励维保规程", "流体与气动",
     "核查进出口风门/导叶开度是否落入喘振或旋转失速区，清理风道滤网与叶轮流道异物，优化导叶与蜗舌间隙。",
     "微压差计、风速仪、导叶连杆调节工具", "避开失速工况区，BPF 及其谐波两侧宽带气动底噪下降 >= 35%。"),
    ("HYP_CAVITATION_HYDRAULIC", "泵类气蚀 / 液力脉动 / 叶轮流道堵塞维保规程", "流体与气动",
     "核查泵进口过滤器压差、吸入液位与有效汽蚀余量（NPSHa），排气并清理叶轮流道卡阻异物。",
     "进出口压力表、真空表、进口滤网备件", "2~10 kHz 宽带随机气蚀冲击底噪消失，出口压力表指针无剧烈抖动。"),
    ("HYP_KILN_MILL_LOW_SPEED_IMPACT", "低速重载窑/磨机大小齿轮啮合冲击与托轮/衬板异常维保规程", "低速重载",
     "复测大小齿圈顶隙与轴向窜动、检查喷雾润滑脂膜覆盖度及磨机内衬板螺栓松动情况。",
     "红外测温枪、塞尺、重型开式齿轮喷雾润滑脂", "啮合冲击峰值与峭度回落，齿面油膜均匀无干磨亮斑。"),
    ("HYP_RECIP_VALVE_IMPACT", "往复机气阀/液阀启闭冲击与连杆/十字头间隙异常维保规程", "往复冲击",
     "对比各缸气阀盖温度与曲轴转角相位包络（算子07），拆检高温或异常冲击缸的气阀阀片、弹簧及十字头滑道间隙。",
     "气阀总成/阀片弹簧维修包、塞尺、红外热像仪", "各阀室温度均衡（温差 <= 8°C），特定曲轴转角相位处的异常冲击尖峰消除。"),
    ("HYP_MULTI_DRIVE_LOAD_IMBALANCE", "多电机/双驱协同机组功率分配不均与机械耦合拍振维保规程", "多驱协同",
     "核对主/从变频器转矩主从下垂控制（Droop）参数与编码器反馈，平衡双驱电机电流不对称度（算子10 应 < 10%）。",
     "双通道钳形功率计、变频器调试软件", "双驱电机电流/转矩不平衡度 <= 5%，差频拍振消失。"),
    ("HYP_EXTERNAL_TRANSMISSION", "邻机或共用基础外部振源传入维保规程", "外部干扰",
     "在本机停机状态下采集背景频谱，核对同跨钢结构或共用管廊上相邻运行机组的转频，检查减振垫是否失效短路。",
     "双通道相干分析仪、橡胶/弹簧隔振垫备件", "隔离外部振源传递路径后，停机本底振动 RMS <= 0.3 mm/s。"),
    ("HYP_COOLING_OR_ELECTRICAL_THERMAL", "散热冷却受阻 / 润滑油路温升 / 电气过载（纯热异常 Q4）维保规程", "热工与电气",
     "（Q4 纯温升不拆轴承）优先清理电机散热筋片与风罩滤网、检查冷却风扇旋转方向、核查冷却水/油冷却器换热温差及三相负载电流。",
     "红外热像仪、钳形电流表、高压吹尘枪、冷却器清洗剂", "净温升 ΔT 回落至 <= 35°C（绝对温度 <= 70°C），冷却风道通畅。"),
    ("HYP_SINGLE_MOTOR_TEMPLATE_GAP", "单电机残缺模板风险（缺失负载侧测点拓扑）治理规程", "模板与数据治理",
     "在 CMS 与 EAM 台账中补齐该电机驱动的真实负载设备类型与传动拓扑，必要时在负载端加装或手持补测三轴振动。",
     "手持式巡检数采仪、台账映射核对表", "完成 topology.json 测点映射核对并将 enabled 置为 True。"),
    ("HYP_TEMPLATE_BORROWING_MISMATCH", "现场模板借用不匹配风险（禁止直接套用模板物理机理）治理规程", "模板与数据治理",
     "核实现场实际物理设备（如吹瓶机取瓶轮/大盘回转轴承借用风机/泵模板），按真实转速与结构重新绑定机理假设集。",
     "现场测点铭牌核对单、激光测速仪", "消除借用模板张冠李戴风险，建立专属设备画像。"),
    ("HYP_DATA_TIMEBASE_UNIT_CORRUPTION", "采集导出时基漂移或量纲缺失（数据质量前置拦截）治理规程", "模板与数据治理",
     "向 CMS 厂商反馈 CSV 导出表头列数错位、量纲缺失或标称采样率与硬件毫秒时钟冲突问题，在修复前启用 Agent 双时基物理锚点自校准。",
     "CMS 导出脚本 Schema 校验工单", "导出 CSV 表头与数据列数严格一致、显式声明 m/s² 单位且时基漂移 < 0.2%。"),
    ("HYP_MAGNETIC_COUPLING_SLIP", "磁力耦合器/液力耦合器退磁滑差或隔离套擦碰维保规程", "传动系统",
     "复测输入轴与输出轴转频滑差率（算子09），检查永磁转子气隙、退磁温升或液力耦合器充液量与易熔塞状态。",
     "双路光电测速仪、红外测温仪、专用液压油", "滑差率恢复至额定设计范围（如 2%~5%），无倍差频调制边带。"),
]

for hid, name_zh, cat, maint_act, tools, accept in _EXTRA_HYPOTHESIS_TEMPLATES:
    MAINTENANCE_ENTRIES.append({
        "maintenance_id": hid.replace("HYP_", "MAINT_"),
        "hypothesis_id": hid,
        "name_zh": name_zh,
        "category": cat,
        "urgency_by_tier": {
            "PRIMARY_CANDIDATE": "48小时内开展现场专项复核与在线点检",
            "SECONDARY_CANDIDATE": "周保/计划停机窗口排查处置",
            "WATCH_ITEM": "纳入日常点检与 10 分钟温振趋势跟踪",
        },
        "possibility_basis_guide": f"由 Layer 1 联合规则与 122 类设备画像匹配触发 {name_zh} 候选证据链。",
        "online_inspection_actions": [
            f"围绕 {cat} 特征开展不停机在线复核：{maint_act}",
            "结合相邻测点与同工况历史趋势比对幅值变化斜率",
        ],
        "scheduled_maintenance_actions": [
            maint_act,
            "记录现场复核结果与工单回执，追踪处理及复测结论",
        ],
        "spare_parts_and_tools": [t.strip() for t in tools.split("、")],
        "acceptance_criteria": accept,
        "safety_and_redlines": "严格遵循分级复核原则，未补齐实测转速/齿数/轴承型号前禁止盲目大拆大修。",
    })


FAMILY_MAINTENANCE_GUIDES: Dict[str, Dict[str, Any]] = {
    "直联旋转流体机械族": {
        "family": "直联旋转流体机械族",
        "covered_equipment_examples": ["螺杆式空压机", "离心式风机", "离心泵", "罗茨风机", "真空泵"],
        "key_focus_points": "重点区分工频/变频电磁载波（1~5 kHz）、流体/转子啮合脉动（BPF / 螺杆啮合谐波梳）与热平衡态联轴器对中（轴向比 A/max(V,H)）。",
        "routine_pm_interval": "每 10 分钟自动温振哨兵巡检；每周复核油位/压差；每半年激光对中复核。",
    },
    "齿轮变速传动族": {
        "family": "齿轮变速传动族",
        "covered_equipment_examples": ["齿轮箱", "减速机", "螺杆式机械过滤器", "造粒机齿轮箱"],
        "key_focus_points": "重点监控啮合频率 GMF 高次谐波梳（R7）及其两侧 ±k*f_r 调制边带（算子04 倒谱）与润滑油铁谱磨粒。",
        "routine_pm_interval": "每月检查磁堵铁屑与油质；每季度倒谱边带趋势对比。",
    },
    "皮带与耦合器滑差族": {
        "family": "皮带与耦合器滑差族",
        "covered_equipment_examples": ["皮带传动风机", "磁力泵", "液力耦合器传动机组"],
        "key_focus_points": "重点监控主/从动轴非整数倍双转频并存（R2）与滑差率（算子09），切勿将从动轴转速直接按电机极对数反推。",
        "routine_pm_interval": "每月皮带张力与端面共面激光校准；每季度滑差率标定。",
    },
    "往复与冲击脉动族": {
        "family": "往复与冲击脉动族",
        "covered_equipment_examples": ["往复式空压机", "柱塞泵", "均质机"],
        "key_focus_points": "本身具有高阶冲击谐波，重点通过曲轴转角 36 窗包络（算子07）与各阀室温度对称性识别气阀漏气或十字头松动。",
        "routine_pm_interval": "每周气阀盖红外测温对比；每季度气阀阀片与弹簧预防性抽检。",
    },
    "多电机双驱协同机组": {
        "family": "多电机双驱协同机组",
        "covered_equipment_examples": ["螺杆压缩机组（双级双驱）", "双驱辊压机", "双驱搅拌机"],
        "key_focus_points": "重点监控双驱电流/功率不对称度（算子10）与双电机转频微差引起的差频拍振。",
        "routine_pm_interval": "每月核对双驱主从转矩均衡参数与同步带/联轴器状态。",
    },
    "单电机残缺模板族": {
        "family": "单电机残缺模板族",
        "covered_equipment_examples": ["单电机监测点", "借用模板设备"],
        "key_focus_points": "优先补齐负载侧拓扑映射，避免单点振动特征脱离负载端机械机理孤立定性。",
        "routine_pm_interval": "结合台账治理逐步补全负载侧测点或手持巡检基线。",
    },
}

SAFE_ONLINE_TEMPLATES = {
    "HYP_VFD_PWM_EM_HARMONIC": [
        "查阅既有变频器运行记录，核对输出电频、载波设定和三相电流。",
        "对照同工况冷热态高频加速度趋势与温度记录。",
    ],
    "HYP_SCREW_ROTOR_MESH": [
        "对比既有加载与卸载记录中的排气压力、油温、压差及高频波形。",
        "在防护完整和安全距离内，使用非接触声学设备对比加载与卸载时的听音特征。",
    ],
    "HYP_MISALIGNMENT": [
        "对照冷机与热稳态三轴幅值记录；同步条件已确认时，复核联轴器两侧轴向 1X/2X 幅值和相位。",
        "在防护完整和安全距离内，使用红外热像仪对比联轴器护罩外表和两侧轴承座温度。",
    ],
    "HYP_UNBALANCE_1X": [
        "读取运行转速记录，或在护罩外有现成安全光路时使用非接触式激光转速复核。",
        "对比固定测点的同工况 1X 幅值；已核实同步时复核相位记录。",
    ],
    "HYP_LOOSENESS_SOFTFOOT": [
        "对比既有固定测点与基础监测记录中的振动幅值和方向差异。",
        "在防护完整和安全距离内，目视复核可见地脚防松线、灌浆层和基础表面的状态。",
    ],
    "HYP_STRUCTURAL_RESONANCE": [
        "复核既有升降速记录中的主导峰幅值和频率变化，对比结构两侧固定测点。",
        "在防护完整和安全距离内，目视观察管路支架、膨胀节与公共底座的振动变化。",
    ],
    "HYP_BEARING_EARLY_LUBE_RUB": [
        "核对轴承润滑台账，复核最近作业记录、轴承座红外温度与高频振动趋势。",
        "在防护完整和安全距离内，用非接触声学设备记录有无周期性摩擦声音。",
    ],
    "HYP_BEARING_SPALLING_ASYNC": [
        "核对资产与厂家台账中的轴承型号、转速记录和滚动体特征阶次。",
        "对比轴承座红外温度、高频加速度和低频速度趋势，记录异常组合变化。",
    ],
    "HYP_BELT_SLIP_ECCENTRIC": [
        "在护罩完整时，复核既有主从动转速记录、轮径台账及固定测点同工况波形。",
    ],
    "HYP_MOTOR_AIRGAP_ECCENTRICITY": [
        "由电气专业查阅既有电机电流记录，复核与供电电频相符的电流边带。",
    ],
    "HYP_AERO_STALL_BPF": [
        "对照既有风门开度、压差、流量及叶频记录，核查是否与机组工况同步变化。",
    ],
    "HYP_CAVITATION_HYDRAULIC": [
        "读取已有进口压力、过滤器压差、吸入液位记录及可用汽蚀余量台账，复核同工况趋势。",
    ],
    "HYP_KILN_MILL_LOW_SPEED_IMPACT": [
        "复核既有低速轴转速、润滑运行参数、固定监测点波形和红外温度记录。",
    ],
    "HYP_RECIP_VALVE_IMPACT": [
        "对比各缸温度记录和对应曲轴相位下的固定测点包络波形。",
    ],
    "HYP_MULTI_DRIVE_LOAD_IMBALANCE": [
        "对比两台驱动的既有转矩、电流、转速和编码器反馈记录。",
    ],
    "HYP_EXTERNAL_TRANSMISSION": [
        "对比本机既有背景频谱、邻机运行台账和共用结构的固定测点波形。",
    ],
    "HYP_COOLING_OR_ELECTRICAL_THERMAL": [
        "对照既有冷却温差、轴承座及机壳红外温度、三相电流与运行负载记录。",
    ],
    "HYP_SINGLE_MOTOR_TEMPLATE_GAP": [
        "核对 CMS 与 EAM 台账中的实际负载设备类型、传动拓扑及已有测点记录。",
    ],
    "HYP_TEMPLATE_BORROWING_MISMATCH": [
        "核对本机铭牌、设备台账、转速记录和真实结构，复核当前画像适用性。",
    ],
    "HYP_DATA_TIMEBASE_UNIT_CORRUPTION": [
        "核查原始 CSV 数据中的时基、量纲和列数，与厂家采集配置记录对照。",
    ],
    "HYP_MAGNETIC_COUPLING_SLIP": [
        "读取输入轴与输出轴既有转速记录，核对传动台账和滑差参考范围。",
    ],
    "HYP_BEARING_FLUTING_EDM": [
        "由电气专业查阅已有轴接地、轴电流记录与轴承选型台账。",
    ],
}

SAFE_SHUTDOWN_TEMPLATES = {
    "HYP_VFD_PWM_EM_HARMONIC": [
        "由电气专业检查已隔离的轴接地碳刷、导电环、接地连接和线缆屏蔽。",
        "由电气专业按检修规程复核已隔离的输出滤波器端子及接线状态。",
    ],
    "HYP_UNBALANCE_1X": [
        "隔离后检查叶轮表面的积灰、结垢、磨损和既有平衡块。",
        "经独立复核并批准平衡方案后，在能量隔离状态下按厂家规程处理配重。",
    ],
    "HYP_STRUCTURAL_RESONANCE": [
        "检查机座、地脚、支架与刚度薄弱部位；有独立验证与批准方案后再加固。",
    ],
    "HYP_MOTOR_AIRGAP_ECCENTRICITY": [
        "由电气专业在完成能量隔离后按厂家规程测量气隙与检查安装状态。",
    ],
    "HYP_AERO_STALL_BPF": [
        "检查风道、滤网、叶轮及导叶，依据已核实的工况证据按厂家规程清洁或调整。",
    ],
    "HYP_CAVITATION_HYDRAULIC": [
        "确认管路完成隔离、泄压后，检查进口过滤器及叶轮流道有无堵塞。",
    ],
    "HYP_RECIP_VALVE_IMPACT": [
        "气路或液路完成隔离与泄压后，依据独立复核检查异常缸阀片、弹簧及十字头。",
    ],
    "HYP_MULTI_DRIVE_LOAD_IMBALANCE": [],
    "HYP_EXTERNAL_TRANSMISSION": [
        "隔离后在结构工况一致时检查本机隔振部件与连接传递路径。",
    ],
    "HYP_COOLING_OR_ELECTRICAL_THERMAL": [
        "隔离后核查散热筋片、风罩滤网和冷却通道，根据实际堵塞情况清理。",
    ],
    "HYP_SINGLE_MOTOR_TEMPLATE_GAP": [],
    "HYP_TEMPLATE_BORROWING_MISMATCH": [],
    "HYP_DATA_TIMEBASE_UNIT_CORRUPTION": [],
    "HYP_MAGNETIC_COUPLING_SLIP": [
        "依据已核实的传动型式检查对应耦合器、隔离套或密封部件，按厂家规程记录磨损和间隙。",
    ],
}

SAFE_REDLINE_TEMPLATES = {
    "HYP_VFD_PWM_EM_HARMONIC": (
        "根据同轴全窗及选定频带峭度与独立电气证据区分调制来源，未经复核不得按窄带峰值拆换轴承。"
    ),
    "HYP_UNBALANCE_1X": (
        "独立复核并排除积灰、基础松动和结构放大前，避免以现场配重代替原因验证。"
    ),
    "HYP_LOOSENESS_SOFTFOOT": (
        "单点振动不能定位软脚。先比对基础及相邻固定测点；涉及接触、测隙或紧固的，按计划停机隔离后复核。"
    ),
}


def prepare_builtin_maintenance_entry(entry):
    """Keep the text-list import contract and attach safety metadata to every action."""
    row = dict(entry)
    hypothesis = row["hypothesis_id"]
    online = safe_online_actions(SAFE_ONLINE_TEMPLATES.get(hypothesis, row.get("online_inspection_actions", [])))
    shutdown = [
        action for action in SAFE_SHUTDOWN_TEMPLATES.get(hypothesis, row.get("scheduled_maintenance_actions", []))
        if not action.startswith("记录现场复核结果与工单回执")
    ]
    row["online_inspection_actions"] = online
    row["scheduled_maintenance_actions"] = shutdown
    row["maintenance_actions"] = catalog_action_metadata(online, shutdown)
    if hypothesis in SAFE_REDLINE_TEMPLATES:
        row["safety_and_redlines"] = SAFE_REDLINE_TEMPLATES[hypothesis]
    return row


def build_maintenance_kb() -> Path:
    KB_OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = KB_OUT_DIR / "maintenance_recommendations_catalog.json"
    payload = {
        "schema_version": "3.3.0",
        "maintenance_safety_schema": "4.2.1",
        "policy": "严格遵循 CMS_Agent_V3 零伪造概率 (%) 红线：按 PRIMARY_CANDIDATE / SECONDARY_CANDIDATE / WATCH_ITEM 证据分级输出在线复核、计划维保、备件工具与验收标准。",
        "total_maintenance_entries": len(MAINTENANCE_ENTRIES),
        "total_family_guides": len(FAMILY_MAINTENANCE_GUIDES),
        "entries": [prepare_builtin_maintenance_entry(entry) for entry in MAINTENANCE_ENTRIES],
        "family_guides": FAMILY_MAINTENANCE_GUIDES,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"Built maintenance KB: {out_path} ({len(MAINTENANCE_ENTRIES)} entries, {len(FAMILY_MAINTENANCE_GUIDES)} family guides)")
    return out_path


if __name__ == "__main__":
    build_maintenance_kb()
