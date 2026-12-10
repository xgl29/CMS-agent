#!/usr/bin/env python3
"""
构建 CMS 122 类设备本地故障假设库 (data/fault_hypothesis_kb/)

直接读取 data/topology.json 中的全部 122 种 CMS 设备模板，生成两份可人工扩展、可本地零依赖调用的 JSON 资产：
1. data/fault_hypothesis_kb/hypotheses_catalog.json     : 22 条机理故障假设标准词典（无任何伪造 % 概率）
2. data/fault_hypothesis_kb/equipment_122_profiles.json : 全部 122 种 CMS 设备的画像、别名、适用假设与补证字段映射
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

V3_ROOT = Path(__file__).resolve().parent.parent
TOPO_PATH = V3_ROOT / "data" / "topology.json"
KB_DIR = V3_ROOT / "data" / "fault_hypothesis_kb"


def build_hypotheses_catalog() -> List[Dict[str, Any]]:
    return [
        {
            "hypothesis_id": "HYP_UNBALANCE_1X",
            "name_zh": "转子质量不平衡（1X 径向主导）",
            "category": "机械低频",
            "applicable_families": [
                "直联旋转流体机械族", "齿轮变速传动族", "皮带与耦合器滑差族",
                "多电机双驱协同机组", "往复与冲击脉动族", "单电机残缺模板族",
            ],
            "trigger_rules": ["R1_LF_DOMINANT_VELOCITY"],
            "evidence_checklist": [
                "10-1000 Hz 速度谱以 1X 单峰主导（单峰能量占比 >= 60%）",
                "径向（H/V）幅值显著大于轴向（A/max(V,H) < 0.5）",
                "幅值随转速平方单调变化且 2X/3X 谐波较弱",
            ],
            "required_supplements": [
                "电机铭牌额定转速/极数或实测转速（确认主峰是否等于 1X）",
                "同测点 H（水平）与 A（轴向）同步波形",
                "相邻轴承端（如叶轮端 vs 电机端）同步波形对比传递衰减",
            ],
            "field_inspection_actions": [
                "检查叶轮/转子积灰、结垢、腐蚀或配重块脱落",
                "复核联轴器/皮带轮偏心及动平衡记录，必要时安排现场动平衡",
            ],
            "anti_false_positive_notes": "未核实实测转速前不得将未知单一低频峰直接确诊为 1X 不平衡；须排除基础共振放大与皮带从动轴转频。",
        },
        {
            "hypothesis_id": "HYP_STRUCTURAL_RESONANCE",
            "name_zh": "机座/基础/管路结构共振放大",
            "category": "结构动力学",
            "applicable_families": [
                "直联旋转流体机械族", "齿轮变速传动族", "皮带与耦合器滑差族",
                "多电机双驱协同机组", "往复与冲击脉动族", "单电机残缺模板族",
            ],
            "trigger_rules": ["R1_LF_DOMINANT_VELOCITY"],
            "evidence_checklist": [
                "单一频率呈现极高速度烈度（如 >15 mm/s）且高次谐波极弱",
                "V/H 方向比严重不对称（常见单向刚度不足导致 V/H >= 2.5 或 H/V >= 2.5）",
                "启停机或变频调速时在窄转速区间内出现剧烈峰值突跳",
            ],
            "required_supplements": [
                "同测点 V/H/A 三轴同步波形（核验方向刚度比）",
                "启停机或变转速过程 10 分钟趋势/瀑布图",
                "地脚与机座结构敲击模态测试或基础巡检记录",
            ],
            "field_inspection_actions": [
                "检查底座焊接开裂、减振器老化、地脚灌浆空鼓或管路硬连接应力",
                "若为变频设备，可在安全工艺范围内微调运行频率 ±2~3 Hz 观察幅值是否骤降",
            ],
            "anti_false_positive_notes": "共振与不平衡在单点稳态谱上均表现为单峰突出，必须结合三轴方向比或变转速/敲击试验区分。",
        },
        {
            "hypothesis_id": "HYP_LOOSENESS_SOFTFOOT",
            "name_zh": "机械松动 / 电机底脚软脚 / 轴承座配合松动",
            "category": "机械低频",
            "applicable_families": [
                "直联旋转流体机械族", "齿轮变速传动族", "皮带与耦合器滑差族",
                "多电机双驱协同机组", "往复与冲击脉动族", "单电机残缺模板族",
            ],
            "trigger_rules": ["R1_LF_DOMINANT_VELOCITY", "R4_UHF_SYNC_RUB_OR_LUBE"],
            "evidence_checklist": [
                "垂直向显著高于水平向（V/H >= 2.0）或出现 1X~5X 多阶谐波/0.5X 分谐波",
                "超高频段（5-10 kHz）出现与转频同步的周期性敲击高峭度",
                "电机端幅值远高于负载端且紧固螺栓松动",
            ],
            "required_supplements": [
                "同测点 H（水平）同步波形（计算 V/H 比值）",
                "电机非负载端与负载端跨测点幅值对比",
            ],
            "field_inspection_actions": [
                "现场逐一复紧电机底脚螺栓、检查垫片虚接（软脚）及轴承座压盖间隙",
                "检查机架焊缝及基础地脚螺栓松动情况",
            ],
            "anti_false_positive_notes": "单 V 向数据无法独立确认松动，必须以 H 向对比或现场螺栓扭矩复核作为闭环证据。",
        },
        {
            "hypothesis_id": "HYP_MISALIGNMENT",
            "name_zh": "轴系不对中（联轴器平行/角度偏心）",
            "category": "机械低频",
            "applicable_families": [
                "直联旋转流体机械族", "齿轮变速传动族", "多电机双驱协同机组", "往复与冲击脉动族",
            ],
            "trigger_rules": ["R6_SENTINEL_WAVEFORM_FUSION"],
            "evidence_checklist": [
                "轴向振动突出（A/max(V,H) >= 0.65）",
                "频谱中 2X 占比显著（常伴随 1X、3X），且联轴器两侧测点均偏高",
            ],
            "required_supplements": [
                "电机负载端与负载侧 A（轴向）同步波形",
                "联轴器形式及最近一次激光对中记录",
            ],
            "field_inspection_actions": [
                "停机检查联轴器弹性体/膜片磨损、联轴器温度及热态对中偏差",
            ],
            "anti_false_positive_notes": "缺乏轴向测点与实测 2X 占比时不得仅凭径向 1X 主峰归因于不对中。",
        },
        {
            "hypothesis_id": "HYP_BELT_SLIP_ECCENTRIC",
            "name_zh": "皮带轮偏心 / 皮带张紧异常 / 滑差双轴转频并存",
            "category": "传动系统",
            "applicable_families": ["皮带与耦合器滑差族", "直联旋转流体机械族", "齿轮变速传动族"],
            "trigger_rules": ["R2_DUAL_LF_NON_INTEGER_PEAKS", "R1_LF_DOMINANT_VELOCITY"],
            "evidence_checklist": [
                "低频谱同时出现两组非整数倍独立主峰（分别对应电机轴转频与从动轴转频）",
                "皮带通过频率（通常 <1X）及其谐波出现或皮带滑差率异常增大",
            ],
            "required_supplements": [
                "传动方式确认（直驱 vs 皮带轮）及主/从动皮带轮节圆直径",
                "皮带型号、根数与实际从动轴转速",
            ],
            "field_inspection_actions": [
                "检查皮带松紧度、皮带磨损/跳动及主从皮带轮端面共面度（对轮找正）",
            ],
            "anti_false_positive_notes": "部分现场风机在 CMS 中选用“离心式风机”模板但实际为皮带传动，须先核对传动拓扑。",
        },
        {
            "hypothesis_id": "HYP_VFD_PWM_EM_HARMONIC",
            "name_zh": "变频器 PWM 载波开关激励 / 电机电磁槽谐波",
            "category": "电气与电磁",
            "applicable_families": [
                "直联旋转流体机械族", "齿轮变速传动族", "皮带与耦合器滑差族",
                "多电机双驱协同机组", "往复与冲击脉动族", "单电机残缺模板族",
            ],
            "trigger_rules": ["R3_HF_PWM_OR_EM_COMB"],
            "evidence_checklist": [
                "1-5 kHz 频段聚集 >=40% 加速度能量（常见 2-6 kHz 变频载波区）",
                "高频梳状峰与 2.5-5 kHz 包络谱呈现严格 50/100/200/300 Hz 整数倍边带",
                "低频段存在精准 100 Hz（2倍工频）电磁分量",
            ],
            "required_supplements": [
                "确认是否配备变频器及变频器当前运行频率、PWM 载波频率设置",
                "电机三相电流不平衡度与接地碳刷/绝缘轴承配置情况",
            ],
            "field_inspection_actions": [
                "检查变频器输出滤波器、电缆屏蔽接地与电机轴电流/电蚀防护状态",
                "排查电机定子绕组绝缘与三相电流平衡度",
            ],
            "anti_false_positive_notes": "高频 PWM 电磁边带极易被传统高频加速度阈值误报为“滚动轴承严重故障”，必须通过 50 Hz 边带间隔识别加以隔离。",
        },
        {
            "hypothesis_id": "HYP_MOTOR_AIRGAP_ECCENTRICITY",
            "name_zh": "电机定转子气隙偏心 / 转子断条电磁异常",
            "category": "电气与电磁",
            "applicable_families": [
                "直联旋转流体机械族", "齿轮变速传动族", "皮带与耦合器滑差族",
                "多电机双驱协同机组", "单电机残缺模板族",
            ],
            "trigger_rules": ["R3_HF_PWM_OR_EM_COMB"],
            "evidence_checklist": [
                "100 Hz（2FL）幅值突出且周围出现极通过频率（2*s*f_grid）边带",
                "断电滑行瞬间高频/100 Hz 分量立即消失（区别于机械故障）",
            ],
            "required_supplements": [
                "断电瞬间（Coast-down）波形或电机电流频谱（MCSA）",
                "电机额定功率、极数与实测转差率",
            ],
            "field_inspection_actions": [
                "测量三相空载/负载电流波动，检查电机端盖止口配合与气隙均匀度",
            ],
            "anti_false_positive_notes": "需通过断电瞬间幅值是否骤降来最终区分电磁激励与机械 2X。",
        },
        {
            "hypothesis_id": "HYP_BEARING_EARLY_LUBE_RUB",
            "name_zh": "轴承早期润滑不良 / 周期性轻微动静碰摩",
            "category": "轴承与摩擦",
            "applicable_families": [
                "直联旋转流体机械族", "齿轮变速传动族", "皮带与耦合器滑差族",
                "多电机双驱协同机组", "往复与冲击脉动族", "单电机残缺模板族",
            ],
            "trigger_rules": ["R4_UHF_SYNC_RUB_OR_LUBE", "R6_SENTINEL_WAVEFORM_FUSION"],
            "evidence_checklist": [
                "全频峭度尚低（约 3~4），但 5-10 kHz 超高频局部峭度显著升高（>=5.0）",
                "超高频包络解调主峰与转频主峰同步（提示周期性摩擦或油膜局部破裂）",
                "若 10 分钟趋势出现温升（Q1 象限），劣化风险显著升级",
            ],
            "required_supplements": [
                "近 14~30 天 10 分钟设备温度与高频加速度宏观趋势",
                "轴承润滑脂加注周期、油脂牌号及最近补脂时间",
            ],
            "field_inspection_actions": [
                "使用超声波听诊/红外测温复核轴承端盖温升与异响",
                "按规程检查润滑脂干涸/污染/过量情况，并排查密封环或风罩轻微碰摩",
            ],
            "anti_false_positive_notes": "严禁在无轴承型号与非同步故障频簇时直接定性为轴承内外圈剥落。",
        },
        {
            "hypothesis_id": "HYP_BEARING_SPALLING_ASYNC",
            "name_zh": "滚动轴承早期/中期局部剥落（非同步冲击待补证）",
            "category": "轴承与摩擦",
            "applicable_families": [
                "直联旋转流体机械族", "齿轮变速传动族", "皮带与耦合器滑差族",
                "多电机双驱协同机组", "往复与冲击脉动族", "单电机残缺模板族",
            ],
            "trigger_rules": ["R5_UHF_ASYNC_BEARING_IMPACT", "R6_SENTINEL_WAVEFORM_FUSION"],
            "evidence_checklist": [
                "5-10 kHz 或最优共振带局部峭度 >= 5.0",
                "包络谱存在清晰的非整数倍转频周期冲击峰及其 2~3 阶谐波族",
                "高频加速度 RMS 与轴承温度呈同工况上升趋势",
            ],
            "required_supplements": [
                "该测点精确滚动轴承型号（用于计算 BPFO/BPFI/BSF/FTF 进入 L2 精诊）",
                "近 30 天 10 分钟高频加速度与温度趋势",
            ],
            "field_inspection_actions": [
                "缩短点检周期并做听诊/油样铁谱检查，备件提前预警",
            ],
            "anti_false_positive_notes": "在未补齐轴承型号与实测转速前，仅输出“非同步周期冲击（待补证）”，严禁硬猜外圈/内圈/滚动体部位。",
        },
        {
            "hypothesis_id": "HYP_AERO_STALL_BPF",
            "name_zh": "风机气动脉动 / 旋转失速 / 叶片通过频率（BPF）激励",
            "category": "流体与气动",
            "applicable_families": ["直联旋转流体机械族", "皮带与耦合器滑差族", "齿轮变速传动族", "多电机双驱协同机组"],
            "trigger_rules": ["R2_DUAL_LF_NON_INTEGER_PEAKS", "R1_LF_DOMINANT_VELOCITY"],
            "evidence_checklist": [
                "存在亚同步（0.5X~0.8X）失速脉动或叶片通过频率（Z×1X）主峰",
                "振动幅值随风门开度、风量/风压负荷显著变化",
            ],
            "required_supplements": [
                "风机叶轮叶片数 Z 及导叶数",
                "报警时刻风门开度、进出口压差与运行电流",
            ],
            "field_inspection_actions": [
                "核对风机是否运行在喘振/失速区或小流量节流工况，检查风道积灰与导叶卡涩",
            ],
            "anti_false_positive_notes": "缺少叶片数 Z 与风门工况数据时，BPF 仅作为候选假设保留。",
        },
        {
            "hypothesis_id": "HYP_CAVITATION_HYDRAULIC",
            "name_zh": "泵类气蚀 / 液力脉动 / 叶轮流道堵塞",
            "category": "流体与气动",
            "applicable_families": ["直联旋转流体机械族", "齿轮变速传动族", "皮带与耦合器滑差族"],
            "trigger_rules": ["R2_DUAL_LF_NON_INTEGER_PEAKS", "R5_UHF_ASYNC_BEARING_IMPACT"],
            "evidence_checklist": [
                "高频宽带噪声底噪抬升（无固定周期窄峰，呈爆裂气蚀噪声特征）",
                "低频出现叶片通过频率（VPF）或低频随机湍流脉动",
            ],
            "required_supplements": [
                "泵进出口压力、液位/NPSH 及流量阀门开度",
                "叶轮叶片数与介质温度",
            ],
            "field_inspection_actions": [
                "检查入口滤网堵塞、吸入管漏气及阀门节流状态，监听泵壳有无沙砾爆裂声",
            ],
            "anti_false_positive_notes": "气蚀的高频宽带特征易与轴承摩擦混淆，需结合包络谱是否缺乏周期尖峰及入口压力核验。",
        },
        {
            "hypothesis_id": "HYP_SCREW_ROTOR_MESH",
            "name_zh": "螺杆机阴阳转子啮合激励 / 排气脉动与加卸载冲击",
            "category": "螺杆压缩",
            "applicable_families": ["直联旋转流体机械族", "多电机双驱协同机组"],
            "trigger_rules": ["R3_HF_PWM_OR_EM_COMB", "R2_DUAL_LF_NON_INTEGER_PEAKS"],
            "evidence_checklist": [
                "高频段出现转子齿数×转频（如 4×/5×/6×）及其谐波与倒谱调制边带",
                "10 分钟趋势呈现双台阶加/卸载周期波动（需按 P25/P75 分层评估）",
            ],
            "required_supplements": [
                "螺杆阴阳转子齿数（如 4:6 或 5:6）与排气压力/加卸载状态",
                "同工况（纯加载态）历史趋势对比",
            ],
            "field_inspection_actions": [
                "核对进气阀加卸载切换压力、油气分离压差及喷油温度",
            ],
            "anti_false_positive_notes": "严禁将螺杆机冷机启机或卸载→加载切换瞬间的高频尖峰误判为故障恶化。",
        },
        {
            "hypothesis_id": "HYP_GEAR_MESH_MODULATION",
            "name_zh": "齿轮啮合磨损 / 断齿边带调制 / 齿隙偏大",
            "category": "齿轮传动",
            "applicable_families": ["齿轮变速传动族", "多电机双驱协同机组"],
            "trigger_rules": ["R3_HF_PWM_OR_EM_COMB", "R2_DUAL_LF_NON_INTEGER_PEAKS"],
            "evidence_checklist": [
                "中高频出现齿轮啮合频率 GMF 及其高次谐波，两侧伴随输入/输出轴转频对称边带",
                "算子 04（实倒谱）检出清晰的等间距边带族",
            ],
            "required_supplements": [
                "齿轮箱各级齿数与速比（升级 L2 精诊用）",
                "齿轮箱润滑油油温、油位与磁堵铁屑检查记录",
            ],
            "field_inspection_actions": [
                "检查齿轮箱油质及磁堵金属碎屑，必要时内窥镜检查齿面点蚀/剥落",
            ],
            "anti_false_positive_notes": "无齿数时先通过算子 04 倒谱识别边带间距，不得猜测具体哪一级齿轮损坏。",
        },
        {
            "hypothesis_id": "HYP_KILN_MILL_LOW_SPEED_IMPACT",
            "name_zh": "低速重载窑/磨机大小齿轮啮合冲击与托轮/衬板异常",
            "category": "低速重载",
            "applicable_families": ["齿轮变速传动族", "多电机双驱协同机组"],
            "trigger_rules": ["R5_UHF_ASYNC_BEARING_IMPACT", "R4_UHF_SYNC_RUB_OR_LUBE"],
            "evidence_checklist": [
                "极低转速段需要延长采样时长，常规 1.28 s 波形易出现频率分辨率不足",
                "高频冲击能量与周期性载荷脉动耦合",
            ],
            "required_supplements": [
                "筒体/磨盘实际转速、主减速机速比与喂料负荷",
                "更长采样时长（如 >=10 s）的低频振动波形",
            ],
            "field_inspection_actions": [
                "检查大小齿圈喷油润滑、托轮接触面偏载及衬板螺栓紧固状态",
            ],
            "anti_false_positive_notes": "1.28 s 高频波形对低速重载设备（<30 RPM）无法分辨主轴 1X，必须提示补采长时低频波形。",
        },
        {
            "hypothesis_id": "HYP_RECIP_VALVE_IMPACT",
            "name_zh": "往复机气阀/液阀启闭冲击与连杆/十字头间隙异常",
            "category": "往复冲击",
            "applicable_families": ["往复与冲击脉动族"],
            "trigger_rules": ["R4_UHF_SYNC_RUB_OR_LUBE", "R5_UHF_ASYNC_BEARING_IMPACT"],
            "evidence_checklist": [
                "时域呈强周期性冲击脉冲（高峭度），与曲柄转角相锁",
                "1X/2X 及多阶往复惯性力谐波突出",
            ],
            "required_supplements": [
                "上止点（TDC）键相信号或缸盖/十字头同步波形（用于算子 07 曲柄角分箱）",
                "各缸进出口排气温度与压力",
            ],
            "field_inspection_actions": [
                "检查气阀阀片断裂/泄漏、填料密封温升及十字头滑道间隙",
            ],
            "anti_false_positive_notes": "往复机正常运行即具有高峭度脉冲背景，严禁直接套用离心旋转机械的峭度=3 基准判故障。",
        },
        {
            "hypothesis_id": "HYP_MULTI_DRIVE_LOAD_IMBALANCE",
            "name_zh": "多电机/双驱协同机组功率分配不均与机械耦合拍振",
            "category": "多驱协同",
            "applicable_families": ["多电机双驱协同机组"],
            "trigger_rules": ["R2_DUAL_LF_NON_INTEGER_PEAKS", "R1_LF_DOMINANT_VELOCITY"],
            "evidence_checklist": [
                "两台驱动电机存在微小转差，低频谱出现双近频拍振（Beat）或非对称载荷振动",
                "算子 10 功率不对称度超限且单侧驱动端温振偏高",
            ],
            "required_supplements": [
                "双侧/多侧驱动电机同工况有功功率/电流记录",
                "两侧驱动端同步三轴波形与温度趋势",
            ],
            "field_inspection_actions": [
                "核查主从变频器转矩限幅/速度环参数同步性及两侧联轴器/减速机传动间隙",
            ],
            "anti_false_positive_notes": "双驱机组单侧高振可能是另一侧欠载导致过载转移，必须联合比对双侧功率与振动。",
        },
        {
            "hypothesis_id": "HYP_EXTERNAL_TRANSMISSION",
            "name_zh": "邻机或共用基础外部振源传入",
            "category": "外部干扰",
            "applicable_families": [
                "直联旋转流体机械族", "齿轮变速传动族", "皮带与耦合器滑差族",
                "多电机双驱协同机组", "往复与冲击脉动族", "单电机残缺模板族",
            ],
            "trigger_rules": ["R2_DUAL_LF_NON_INTEGER_PEAKS"],
            "evidence_checklist": [
                "主导频率既非本机转频也非其谐波/工频，且在停机态（off）仍持续存在该频率峰",
            ],
            "required_supplements": [
                "本机停机态背景振动频谱与相邻运行机组转速列表",
            ],
            "field_inspection_actions": [
                "停机对比背景频谱，排查共用管廊、共用基础的邻近风机/水泵/空压机传递路径",
            ],
            "anti_false_positive_notes": "若停机态波形仍有相同频率峰，须直接排除本机转子故障。",
        },
        {
            "hypothesis_id": "HYP_COOLING_OR_ELECTRICAL_THERMAL",
            "name_zh": "散热冷却受阻 / 润滑油路温升 / 电气过载（纯热异常 Q4）",
            "category": "热工与电气",
            "applicable_families": [
                "直联旋转流体机械族", "齿轮变速传动族", "皮带与耦合器滑差族",
                "多电机双驱协同机组", "往复与冲击脉动族", "单电机残缺模板族",
            ],
            "trigger_rules": ["R6_SENTINEL_WAVEFORM_FUSION"],
            "evidence_checklist": [
                "10 分钟趋势处于 Q4 象限（设备温度显著升高，但速度与高频加速度均平稳）",
            ],
            "required_supplements": [
                "环境温度、冷却风/水路流量及电机负载电流曲线",
            ],
            "field_inspection_actions": [
                "优先排查散热风扇堵灰、冷却器结垢、油位偏低或电气过流，无需优先拆检机械转子",
            ],
            "anti_false_positive_notes": "纯温升无振动的 Q4 象限默认不触发高频波形精诊。",
        },
        {
            "hypothesis_id": "HYP_SINGLE_MOTOR_TEMPLATE_GAP",
            "name_zh": "单电机残缺模板风险（缺失负载侧测点拓扑）",
            "category": "模板与数据治理",
            "applicable_families": ["单电机残缺模板族"],
            "trigger_rules": ["R1_LF_DOMINANT_VELOCITY", "R2_DUAL_LF_NON_INTEGER_PEAKS"],
            "evidence_checklist": [
                "CMS 仅配置了 2 个电机侧测点，缺乏被驱动主机（泵/搅拌/磨机/压缩机）本体测点",
            ],
            "required_supplements": [
                "补录被驱动主机类型、传动链结构与实际测点安装位置照片",
            ],
            "field_inspection_actions": [
                "现场手持测振仪补测负载主机端振动，防止仅凭电机端盲推主机故障",
            ],
            "anti_false_positive_notes": "单电机残缺模板严禁直接外推被驱动主机内部故障类型。",
        },
        {
            "hypothesis_id": "HYP_TEMPLATE_BORROWING_MISMATCH",
            "name_zh": "现场模板借用不匹配风险（禁止直接套用模板物理机理）",
            "category": "模板与数据治理",
            "applicable_families": ["直联旋转流体机械族", "皮带与耦合器滑差族"],
            "trigger_rules": ["R2_DUAL_LF_NON_INTEGER_PEAKS"],
            "evidence_checklist": [
                "该 CMS 模板在现场存在跨品类借用历史（如用立式风机/磁力泵模板挂载吹瓶机部件）",
            ],
            "required_supplements": [
                "核对设备实例真实机械结构并确认 topology.json 中 enabled 字段已审核开启",
            ],
            "field_inspection_actions": [
                "先核实设备实物铭牌与测点绑定关系，再执行针对性机理分析",
            ],
            "anti_false_positive_notes": "模板借用实例在未核对单机拓扑前，默认仅保留通用低频/高频筛查，禁止套用原模板流体/叶轮机理。",
        },
        {
            "hypothesis_id": "HYP_DATA_TIMEBASE_UNIT_CORRUPTION",
            "name_zh": "采集导出时基漂移或量纲缺失（数据质量前置拦截）",
            "category": "模板与数据治理",
            "applicable_families": [
                "直联旋转流体机械族", "齿轮变速传动族", "皮带与耦合器滑差族",
                "多电机双驱协同机组", "往复与冲击脉动族", "单电机残缺模板族",
            ],
            "trigger_rules": ["R0_FORMAT_TIMEBASE_AUDIT"],
            "evidence_checklist": [
                "CSV 表头列数与数据列数不匹配，或标称采样率与时间轴真实采样率偏差 > 1%",
                "导出文件缺失物理工程单位（m/s² / g / mm/s）",
            ],
            "required_supplements": [
                "向 CMS 厂商确认硬件真实采样时钟并修复导出脚本 Schema",
            ],
            "field_inspection_actions": [
                "采用 Layer 1 物理锚点自校准采样率继续试算，并在报告显著位置标注时基校准告警",
            ],
            "anti_false_positive_notes": "若忽略 4% 级时基偏差，所有轴承特征频与工频谐波识别都将系统性错位。",
        },
        {
            "hypothesis_id": "HYP_MAGNETIC_COUPLING_SLIP",
            "name_zh": "磁力耦合器/液力耦合器退磁滑差或隔离套擦碰",
            "category": "传动系统",
            "applicable_families": ["直联旋转流体机械族", "皮带与耦合器滑差族"],
            "trigger_rules": ["R2_DUAL_LF_NON_INTEGER_PEAKS", "R4_UHF_SYNC_RUB_OR_LUBE"],
            "evidence_checklist": [
                "磁力泵/耦合器驱动端与从动端出现非同步滑差频率或局部高温摩擦冲击",
            ],
            "required_supplements": [
                "隔离套温度、介质流量及泵体干运转保护记录",
            ],
            "field_inspection_actions": [
                "严防空转干磨，检查滑动轴承磨损与磁缸退磁温升",
            ],
            "anti_false_positive_notes": "仅适用于磁力泵或带液力/磁力耦合器设备。",
        },
    ]


def _classify_tags_and_aliases(raw_type: str, norm_type: str, family: str) -> Dict[str, Any]:
    """根据设备名称与所属族群，精准赋予细分领域标签、别名及适用故障假设集合。"""
    name = norm_type or raw_type
    tags: List[str] = []
    aliases: List[str] = []
    hyps: List[str] = [
        "HYP_UNBALANCE_1X",
        "HYP_STRUCTURAL_RESONANCE",
        "HYP_LOOSENESS_SOFTFOOT",
        "HYP_VFD_PWM_EM_HARMONIC",
        "HYP_BEARING_EARLY_LUBE_RUB",
        "HYP_BEARING_SPALLING_ASYNC",
        "HYP_EXTERNAL_TRANSMISSION",
        "HYP_COOLING_OR_ELECTRICAL_THERMAL",
        "HYP_DATA_TIMEBASE_UNIT_CORRUPTION",
    ]
    missing_priors: List[str] = [
        "电机铭牌额定转速与极数（2/4/6极）",
        "是否变频器驱动（及运行频率/PWM载波频率）",
        "同测点 H/V/A 三轴同步波形与 10 分钟温振趋势",
    ]
    risk_flags: List[str] = []

    # 通用别名与设备细分机理映射
    if any(k in name for k in ("风机", "鼓风机")):
        tags.append("fan_blower")
        hyps.extend(["HYP_AERO_STALL_BPF", "HYP_MISALIGNMENT", "HYP_BELT_SLIP_ECCENTRIC"])
        missing_priors.append("叶轮叶片数 Z 及传动方式（直驱/皮带速比）")
        if "离心" in name:
            aliases.extend(["离心通风机", "离心风机", "离心式鼓风机", "通风机"])
        elif "鼓风机" in name:
            aliases.extend(["离心鼓风机", "鼓风机"])
        elif "悬臂风机" in name:
            aliases.extend(["悬臂离心风机"])
        elif "轴流风机" in name:
            aliases.extend(["轴流通风机"])
        elif "罗茨风机" in name:
            aliases.extend(["罗茨鼓风机"])

    if any(k in name for k in ("泵", "推流器")) and "真空" not in name:
        tags.append("pump_fluid")
        hyps.extend(["HYP_CAVITATION_HYDRAULIC", "HYP_MISALIGNMENT"])
        missing_priors.append("叶轮叶片数与泵进出口压力/流量工况")
        if "离心泵" in name:
            aliases.extend(["水泵", "冷却水泵", "循环水泵"])
        if "磁力泵" in name:
            tags.append("magnetic_drive")
            hyps.append("HYP_MAGNETIC_COUPLING_SLIP")

    if "螺杆" in name or "冷冻机" in name:
        tags.append("screw_compressor")
        hyps.extend(["HYP_SCREW_ROTOR_MESH", "HYP_MISALIGNMENT"])
        missing_priors.append("阴阳转子齿数及加/卸载排气压力状态")
        if "螺杆式空压机" in name:
            aliases.extend(["螺杆空压机", "高压空压机", "低压空压机"])

    if "真空" in name:
        tags.append("vacuum_unit")
        hyps.extend(["HYP_AERO_STALL_BPF", "HYP_MISALIGNMENT", "HYP_BELT_SLIP_ECCENTRIC"])

    if any(k in name for k in ("压缩机", "氢压机", "氯压机", "高原机")) and "往复" not in name and "隔膜" not in name:
        tags.append("rotary_compressor")
        hyps.extend(["HYP_AERO_STALL_BPF", "HYP_MISALIGNMENT", "HYP_BELT_SLIP_ECCENTRIC"])

    if family == "齿轮变速传动族" or any(k in name for k in ("减速机", "变速箱", "齿轮", "输送机", "提升机", "斗提", "拉链", "管带", "管链", "螺旋")):
        tags.append("gearbox_drive")
        hyps.extend(["HYP_GEAR_MESH_MODULATION", "HYP_MISALIGNMENT"])
        missing_priors.append("减速机/齿轮箱各级齿数与传动速比")

    if any(k in name for k in ("回转窑", "球磨", "管磨", "煤磨", "立磨", "辊压机", "干燥机", "混捏机")):
        tags.append("low_speed_heavy_load")
        hyps.append("HYP_KILN_MILL_LOW_SPEED_IMPACT")
        missing_priors.append("低速主轴实测转速及长时低频波形（>=10 s）")

    if family == "皮带与耦合器滑差族" or "皮带" in name or "破碎机" in name:
        tags.append("belt_slip_drive")
        hyps.append("HYP_BELT_SLIP_ECCENTRIC")
        missing_priors.append("主/从动皮带轮节圆直径及理论传动比")

    if family == "往复与冲击脉动族" or any(k in name for k in ("往复", "柱塞", "隔膜", "抽油机", "计量泵")):
        tags.append("reciprocating_impact")
        hyps.append("HYP_RECIP_VALVE_IMPACT")
        missing_priors.append("缸数/冲程频率及上止点（TDC）键相信号")

    if family == "多电机双驱协同机组":
        tags.append("multi_drive_sync")
        hyps.extend(["HYP_MULTI_DRIVE_LOAD_IMBALANCE", "HYP_MISALIGNMENT"])
        missing_priors.append("双侧/多侧驱动电机同工况有功功率与电流")

    if family == "单电机残缺模板族":
        tags.append("single_motor_incomplete")
        hyps.append("HYP_SINGLE_MOTOR_TEMPLATE_GAP")
        risk_flags.append("single_motor_incomplete_template")
        missing_priors.append("被驱动负载主机类型与手持测振补测数据")

    # 现场已知模板借用高风险项（源自 V3 现场台账纠偏）
    if name in ("立式风机", "磁力泵"):
        hyps.append("HYP_TEMPLATE_BORROWING_MISMATCH")
        risk_flags.append("field_template_borrowing_risk")

    if not tags:
        tags.append("general_rotating")

    # 保持顺序去重
    dedup_hyps = list(dict.fromkeys(hyps))
    dedup_aliases = list(dict.fromkeys([a for a in aliases if a != raw_type and a != norm_type]))
    dedup_priors = list(dict.fromkeys(missing_priors))
    return {
        "sub_domain_tags": tags,
        "aliases": dedup_aliases,
        "applicable_hypothesis_ids": dedup_hyps,
        "key_missing_prior_fields": dedup_priors,
        "template_risk_flags": risk_flags,
    }


def main() -> None:
    KB_DIR.mkdir(parents=True, exist_ok=True)
    with open(TOPO_PATH, "r", encoding="utf-8") as f:
        topo = json.load(f)

    catalog = build_hypotheses_catalog()
    valid_hyp_ids = {h["hypothesis_id"] for h in catalog}

    profiles: List[Dict[str, Any]] = []
    for tpl in topo["templates"]:
        meta = _classify_tags_and_aliases(
            tpl["raw_type"], tpl["normalized_type"], tpl["family"]
        )
        # 校验所有引用的 hypothesis_id 均在 catalog 中存在
        for hid in meta["applicable_hypothesis_ids"]:
            assert hid in valid_hyp_ids, f"未知假设 ID: {hid}"

        profiles.append({
            "template_id": tpl["template_id"],
            "raw_type": tpl["raw_type"],
            "normalized_type": tpl["normalized_type"],
            "family": tpl["family"],
            "template_points": tpl["template_points"],
            "enabled_default": tpl.get("enabled", False),
            **meta,
        })

    catalog_path = KB_DIR / "hypotheses_catalog.json"
    profiles_path = KB_DIR / "equipment_122_profiles.json"

    with open(catalog_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "schema_version": "1.0.0",
                "policy": "deterministic_evidence_ranked_no_fake_probabilities",
                "total_hypotheses": len(catalog),
                "hypotheses": catalog,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )

    with open(profiles_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "schema_version": "1.0.0",
                "source_topology": "data/topology.json",
                "total_equipment_templates": len(profiles),
                "profiles": profiles,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )

    print(f"Built {catalog_path} ({len(catalog)} hypotheses)")
    print(f"Built {profiles_path} ({len(profiles)} equipment profiles)")


if __name__ == "__main__":
    main()
