"""
绘制 CMS 设备在线监测故障诊断程序 V3.6 整体架构框架图 (generate_v36_architecture_diagram.py)
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from font_theme import AXIS_STYLES, configure_cms_report_theme


def draw_v36_architecture(out_path: Path) -> Path:
    f_rep = configure_cms_report_theme()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    fig = plt.figure(figsize=(19.2, 11.6), dpi=200, facecolor="#F8FAFC")
    ax = fig.add_axes([0.012, 0.012, 0.976, 0.976])
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    # 色彩体系
    NAVY = "#0F294A"
    BLUE = "#1D4ED8"
    BLUE_BG = "#EFF6FF"
    TEAL = "#0F766E"
    TEAL_BG = "#F0FDFA"
    AMBER = "#B45309"
    AMBER_BG = "#FFFBEB"
    PURPLE = "#6D28D9"
    PURPLE_BG = "#F5F3FF"
    GREEN = "#047857"
    GREEN_BG = "#ECFDF5"
    SLATE = "#475569"
    DARK = "#1E293B"
    RED = "#B91C1C"

    def box(x, y, w, h, title, items, ec, fc, title_bg=None, title_fs=9.6, item_fs=8.0, badge=None):
        p = FancyBboxPatch(
            (x, y), w, h,
            boxstyle="round,pad=0.35,rounding_size=0.9",
            facecolor=fc, edgecolor=ec, linewidth=1.6, zorder=2,
        )
        ax.add_patch(p)
        th = 3.2
        hdr = FancyBboxPatch(
            (x, y + h - th), w, th,
            boxstyle="round,pad=0.35,rounding_size=0.9",
            facecolor=title_bg or ec, edgecolor=ec, linewidth=1.1, zorder=3,
        )
        ax.add_patch(hdr)
        ax.text(x + 1.0, y + h - th / 2.0, title, ha="left", va="center",
                fontsize=title_fs, fontweight="bold", color="#FFFFFF", zorder=4)
        if badge:
            ax.text(x + w - 0.9, y + h - th / 2.0, badge, ha="right", va="center",
                    fontsize=7.3, fontweight="bold", color="#FEF3C7", zorder=5)
        ty = y + h - th - 1.35
        step = min((h - th - 2.0) / max(len(items), 1), 2.55)
        for it in items:
            is_sub = it.startswith("•")
            ax.text(x + 1.0, ty, it, ha="left", va="top", fontsize=item_fs,
                    fontweight="bold" if (not is_sub and it.startswith("【")) else "normal",
                    color=DARK, zorder=4)
            ty -= step

    def arrow(x1, y1, x2, y2, col=NAVY, lw=1.8):
        arr = FancyArrowPatch(
            (x1, y1), (x2, y2),
            arrowstyle="-|>,head_length=7,head_width=4.2",
            color=col, linewidth=lw, zorder=6,
        )
        ax.add_patch(arr)

    # ==================== 顶标题 ====================
    ax.text(50, 96.8, "CMS 设备在线监测与故障诊断程序 · V3.6 迭代整体框架图",
            ha="center", va="center", fontsize=17.5, fontweight="bold", color=NAVY)
    ax.text(
        50, 93.6,
        "全链路闭环：多源输入审计 → 趋势-频谱联合证据层 → 双层漏斗与 122 类设备机理知识库 → 证据分级维保闭环 → 单结果对象零截断多页渲染",
        ha="center", va="center", fontsize=9.8, color=SLATE,
    )

    # ==================== 第 1 排（上层）：输入层 -> 联合证据层 -> 特征与规则层 ====================
    # Layer 1: 输入与数据质量审计
    box(
        1.2, 62.5, 29.5, 28.0,
        "1. 多源数据输入与质量审计层",
        [
            "【多源输入】三轴 32K 波形 CSV（A/V/H）、10 分钟温振",
            "   趋势 Excel、设备台账（实测转速/叶片数/轴承/频带）",
            "【格式与时基自检】format_timebase_audit_operator.py",
            "• 自动校验列数、量纲与 50Hz/100Hz 物理锚点采样率",
            "• 多轴同源重复防呆（MD5 + |r|>=0.999 阻断假三轴）",
            "• 缺失台账显式记录，严禁代填额定转速或伪造概率",
            "【统一入口】run_diagnosis.py（兼容旧命令与历史数据）",
        ],
        ec=BLUE, fc=BLUE_BG, badge="Layer 0/1",
    )

    # Layer 2: 趋势-频谱联合证据层（V3.6 核心新增）
    box(
        33.5, 62.5, 32.8, 28.0,
        "2. 趋势-频谱联合证据层（V3.6 核心升级）",
        [
            "【五态工况机与物理窗口】snapshot_sentinel_operator.py",
            "• 拆分同工况基线窗、波形所在窗、峰值/报警窗与热滞后",
            "• 时间戳优先+容差对齐，跨启停冲突识别，相似度仅作辅助",
            "【可追踪证据与同源核验】joint_evidence_engine.py",
            "• EvidenceRecord 完整元数据 + source_group 同源去重",
            "• 核验 v=1000·a/(2πf) 标度一致（不计为两项独立证据）",
            "• 6 列事件联合表（4类覆盖状态）+ 风险/支持度/覆盖三分离",
        ],
        ec=TEAL, fc=TEAL_BG, badge="V3.6 新增",
    )

    # Layer 3: 双层漏斗信号特征提取
    box(
        69.0, 62.5, 29.8, 28.0,
        "3. 双层漏斗频谱特征与规则引擎",
        [
            "【Layer 1 多频段联合规则】multiband_joint_rules_operator",
            "• LF(10–1kHz) / HF(1–5kHz) / UHF(5–10kHz) 均方能量",
            "• R1–R7 规则显式标注方向（A/V/H）与窄带积分口径",
            "• 变频非 50Hz 载波边带 + 高阶机械啮合谐波梳提取",
            "【Layer 2 弱先验与精确复核】weak_prior_screening_operator",
            "• 比例容差工频屏蔽 + 带内峭度硬门控（>=3.80）",
            "• 轴承结论严格限定本窗/本轴/本带，禁输出“已排除冲击”",
        ],
        ec=AMBER, fc=AMBER_BG, badge="L1+L2 漏斗",
    )

    arrow(31.0, 76.5, 33.2, 76.5, col=BLUE)
    arrow(66.6, 76.5, 68.7, 76.5, col=TEAL)

    # ==================== 第 2 排（中层）：122类设备机理知识库 -> 证据分级维保 -> 单结果对象多渠道渲染 ====================
    # Layer 4: 122类设备与六维机理库
    box(
        1.2, 26.5, 31.8, 31.0,
        "4. 122 类设备画像与可复核机理推理引擎",
        [
            "【全量 122 类设备画像】equipment_122_profiles.json",
            "• 覆盖 6 大设备族群（泵/风机/空压机/齿轮/窑磨/往复）",
            "• 支持模板 ID、标准名、别名匹配与跨设备术语严格隔离",
            "【22 条六维机理知识库】hypotheses_catalog.json (V3.6)",
            "• 适用范围｜激励与传递路径｜支持证据｜反证与缺项｜",
            "  判别条件与结论｜复核动作与闭环记录",
            "【防重复加分与并列待区分】fault_hypothesis_engine.py",
            "• 预期五态核验（支持/相悖/未测/质量不足/不适用）",
            "• 共用 R1 无区分证据时标【并列待区分】；补证后精准更新",
        ],
        ec=NAVY, fc="#F1F5F9", badge="122 类适配",
    )

    # Layer 5: 证据分级维保与授权闭环
    box(
        35.8, 26.5, 30.2, 31.0,
        "5. 证据分级维保与现场授权闭环",
        [
            "【独立维保知识库】maintenance_kb_engine.py (V3.6)",
            "• 通过稳定 hypothesis_id + 机理支持等级动态绑定建议",
            "【测点与传递路径边界】",
            "• 区分实测测点（如电机自由端）与待验证传递路径",
            "【三阶段分层处置】",
            "• 阶段一 · 在线复核（转速/流量/压力关联、多测点对比）",
            "• 阶段二 · 计划停机检查（须现场授权与既有规程确认）",
            "• 阶段三 · 处理后复测（同工况验收标准与闭环回填）",
            "• 严禁凭单点【可疑】候选从通用模板直接触发拆检或调频",
        ],
        ec=PURPLE, fc=PURPLE_BG, badge="三阶段闭环",
    )

    # Layer 6: 单结果对象多渠道渲染与字体治理
    box(
        68.8, 26.5, 30.0, 31.0,
        "6. 单结果对象多渠道输出与字体治理",
        [
            "【唯一事实源】ConciseDiagnosisConclusion (V3.6)",
            "• 一次构建，统一驱动主图/续图 PNG、Word、MD、JSON",
            "【零截断与自动续页】diagnosis_report_visualizer.py",
            "• 彻底移除字符切片与省略号，CJK 视觉宽度精确换行",
            "• 第 1 页：图区1–4 趋势/频带/三联频谱/核心判断与维保",
            "• 第 2 页续图：6 列事件联合表 + 全量候选机理 + 过滤理由",
            "【微软雅黑优先字体治理】font_theme.py",
            "• 优先加载核验 Microsoft YaHei，缺字体自动降级并提示",
            "• 全面板稳定 A/V/H 配色 + 交付物零省略/全ID 自动化审计",
        ],
        ec=GREEN, fc=GREEN_BG, badge="零截断多页",
    )

    # 排间连线：Layer 3 向下路由至 Layer 4，Layer 4 -> Layer 5 -> Layer 6
    arrow(83.9, 62.2, 83.9, 59.5, col=AMBER, lw=1.6)
    ax.plot([17.1, 83.9], [59.5, 59.5], color=NAVY, lw=1.6, zorder=5)
    arrow(17.1, 59.5, 17.1, 57.8, col=NAVY, lw=1.6)
    arrow(33.3, 42.0, 35.5, 42.0, col=NAVY)
    arrow(66.3, 42.0, 68.5, 42.0, col=PURPLE)

    # ==================== 第 3 排（底层横栏）：质量保障、122 类适配自检与交付体系 ====================
    box(
        1.2, 6.2, 97.6, 16.8,
        "7. 工程验证、122 类设备全量适配自检与知识库维护闭环",
        [
            "【122 类设备全量适配自检】verify_122_equipment.py：覆盖全部 122 种设备模板 × 4 种典型故障场景（合计 488 次端到端推理与交付物审计），验证 122/122 (100%) 通过、跨设备术语与泵例数据零泄漏。",
            "【9 项任务书回归测试套件】test_v36_regression.py：完整覆盖 XD010105 合成复现、无波形峰值与跨启停冲突、数值冲突、缺台账退化、共用规则并列待区分 vs 区分证据更新、单窗峭度边界、多候选续页、字体降级样张与空压机跨设备回归（9/9 通过）。",
            "【知识库双向维护与自动重建】kb_bootstrap.py（缺失自动从台账重建 JSON 知识库） ｜ kb_excel_io.py + templates/*.xlsx（故障假设库与维保建议库 Excel 双向导入导出，支持现场工程师免代码维护）。",
            "【统一三轴配色规范】A轴(轴向) 琥珀橙 #D97706 ｜ V轴(垂直) 工程蓝 #2563EB ｜ H轴(水平) 青绿色 #0D9488 ｜ 面板统一编号“图区1–图区4”，彻底杜绝“轴向A”与“面板A”混淆。",
        ],
        ec="#334155", fc="#FFFFFF", title_bg="#334155", title_fs=9.6, item_fs=8.1, badge="122/122 · 9/9 通过",
    )

    arrow(83.8, 26.2, 83.8, 23.3, col=GREEN, lw=1.6)
    arrow(17.1, 23.3, 17.1, 26.2, col="#334155", lw=1.4)

    # 页脚
    ax.text(
        50, 2.5,
        f"CMS-Agent V3.6 整体架构图 ｜ {f_rep.deployment_notice}",
        ha="center", va="center", fontsize=8.0, color=SLATE,
    )

    fig.savefig(out_path, dpi=200)
    plt.close(fig)
    print(f"Generated architecture diagram: {out_path}")
    return out_path


if __name__ == "__main__":
    draw_v36_architecture(ROOT / "figures" / "CMS_V36_整体框架图.png")
