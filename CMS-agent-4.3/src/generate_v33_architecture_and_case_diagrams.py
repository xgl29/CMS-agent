#!/usr/bin/env python3
"""
生成 CMS_Agent_V3 (v3.3) 迭代升级全景架构框架图与 YB020802 真机诊断图表整理大图：
- figures/19_v33_architecture_and_maintenance_kb_framework.png : V3.3 迭代架构框架图（显式标注 #1~#7 项算法升级 + 独立维保建议库 + 图表整理与简易结论输出模块）
- figures/20_yb020802_diagnosis_visual_summary.png             : 调用 diagnosis_report_visualizer 模块生成的 YB020802 2#低压螺杆式空压机全标值四宫格诊断与维保联动图
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
import numpy as np

V3_ROOT = Path(__file__).resolve().parent.parent
FIG_DIR = V3_ROOT / "figures"
REP_DIR = V3_ROOT / "reports"
FIG_DIR.mkdir(parents=True, exist_ok=True)
REP_DIR.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(V3_ROOT / "src"))

from diagnosis_report_visualizer import run_end_to_end_diagnosis_and_report

for _fc in [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]:
    if Path(_fc).exists():
        fm.fontManager.addfont(_fc)
        _prop = fm.FontProperties(fname=_fc)
        plt.rcParams["font.sans-serif"] = [_prop.get_name(), "DejaVu Sans"]
        break
plt.rcParams["axes.unicode_minus"] = False

C_BG = "#F7F9FC"
C_NAVY = "#162B4D"
C_BLUE = "#2563EB"
C_BLUE_BG = "#EFF6FF"
C_TEAL = "#0D9488"
C_TEAL_BG = "#F0FDFA"
C_AMBER = "#D97706"
C_AMBER_BG = "#FFFBEB"
C_RED = "#DC2626"
C_RED_BG = "#FEF2F2"
C_PURPLE = "#6D28D9"
C_PURPLE_BG = "#F5F3FF"
C_GREEN = "#059669"
C_GREEN_BG = "#ECFDF5"
C_SLATE = "#475569"
C_BORDER = "#CBD5E1"
C_WHITE = "#FFFFFF"


def draw_box(ax, x, y, w, h, title, lines, fc=C_WHITE, ec=C_BORDER, title_color=C_NAVY, lw=1.6, title_fs=10.2, body_fs=8.45, header_fill=None):
    box = FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0.010,rounding_size=0.016",
        facecolor=fc, edgecolor=ec, linewidth=lw, zorder=2,
    )
    ax.add_patch(box)
    if header_fill:
        hh = min(0.042, h * 0.28)
        hdr = FancyBboxPatch(
            (x, y + h - hh), w, hh,
            boxstyle="round,pad=0.010,rounding_size=0.016",
            facecolor=header_fill, edgecolor=ec, linewidth=lw, zorder=3,
        )
        ax.add_patch(hdr)
        ax.text(x + w / 2.0, y + h - hh / 2.0, title, ha="center", va="center",
                fontsize=title_fs, fontweight="bold", color=C_WHITE, zorder=4)
        body_top = y + h - hh - 0.014
    else:
        ax.text(x + 0.012, y + h - 0.018, title, ha="left", va="top",
                fontsize=title_fs, fontweight="bold", color=title_color, zorder=4)
        body_top = y + h - 0.044

    if lines:
        step = (body_top - (y + 0.010)) / max(len(lines), 1)
        step = min(step, 0.048)
        for i, ln in enumerate(lines):
            ax.text(x + 0.013, body_top - i * step, ln, ha="left", va="top",
                    fontsize=body_fs, color="#1E293B", zorder=4)


def draw_arrow(ax, x1, y1, x2, y2, color=C_SLATE, rad=0.0, lw=1.8):
    arr = FancyArrowPatch(
        (x1, y1), (x2, y2),
        connectionstyle=f"arc3,rad={rad}",
        arrowstyle="-|>,head_length=7,head_width=4.5",
        color=color, linewidth=lw, zorder=5,
    )
    ax.add_patch(arr)


def build_fig19_v33_architecture() -> Path:
    fig = plt.figure(figsize=(18.5, 11.2), dpi=180, facecolor=C_BG)
    ax = fig.add_axes([0.015, 0.015, 0.97, 0.97])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    ax.text(
        0.5, 0.970,
        "CMS_Agent_V3 (v3.3) 迭代升级全景架构框架：7项真机缺陷闭环 + 独立维保建议库 + 图表整理与简易结论模块",
        ha="center", va="center", fontsize=16.8, fontweight="bold", color=C_NAVY,
    )
    ax.text(
        0.5, 0.942,
        "源自 2#低压螺杆式空压机 (YB020802) 实测审计 · 双知识库对偶驱动 (故障假设库 KB122 + 维保建议库 MaintKB22) · 全数值标注图表与分级结论自动输出",
        ha="center", va="center", fontsize=10.2, color=C_SLATE,
    )

    # ===== 第 1 列 (x=0.015..0.195)：多源数据接入与 V3.3 7项升级对照 =====
    draw_box(
        ax, 0.015, 0.675, 0.180, 0.230,
        "1. 现场 CMS 多源数据接入",
        [
            "• 10分钟温振+倾角趋势 Excel",
            "  [升级#6 ★] load_cms_trend_excel",
            "  原生解析温度/三轴速度/高频/三轴倾角",
            "• 独立 A/H/V 三轴 32K 原始波形 CSV",
            "  (fs=26705.79 Hz, 显式单位 m/s²)",
            "• 报警导出表 (.xls) & 122/809 拓扑",
        ],
        fc=C_WHITE, ec=C_NAVY, header_fill=C_NAVY, title_fs=10.0, body_fs=8.3,
    )

    draw_box(
        ax, 0.015, 0.285, 0.180, 0.360,
        "V3.2 → V3.3 七项核心升级清单 [★]",
        [
            "① [P0] VFD非50Hz载波对称边带(2f_e)",
            "   动态提取 + 盲轴承峭度硬门控(>=2.05)",
            "② [P0] 新增 R7 高阶机械啮合谐波梳算子",
            "   (270.6/422.1Hz 双梳 + 39:25 锁相)",
            "③ [P1] 哨兵五态机：锁定开机冷爬坡段",
            "   + 新增停机热反扑态 off_heat_soak",
            "④ [P1] 32K波形与10分钟快照自动时空",
            "   对齐 + 冷爬坡温振负相关(r=-0.94)",
            "⑤ [P1] V/H/A 三轴全频谱并集融合",
            "   + 冷/热态轴向方向比(1.45)协同 R6",
            "⑥ [P2] 三轴倾角姿态监测与Excel原生加载",
            "⑦ [P2] 补证清单转子齿数/油检语义归并",
        ],
        fc=C_RED_BG, ec=C_RED, title_color=C_RED, title_fs=9.8, body_fs=8.1,
    )

    draw_box(
        ax, 0.015, 0.045, 0.180, 0.210,
        "V3 不可逾越工程红线",
        [
            "• 严禁输出伪造故障概率 (%)",
            "• 严禁将平稳载波(Kurt<2.05)报轴承剥落",
            "• 严禁额定转速冒充实测转速",
            "• 严禁将停机热反扑(71°C)混入室温 T_env",
            "• 所有维保建议必须绑定可审计实测证据",
        ],
        fc=C_AMBER_BG, ec=C_AMBER, title_color="#92400E", title_fs=9.8, body_fs=8.2,
    )

    # ===== 第 2 列 (x=0.220..0.545)：Layer 1 + Layer 2 算法引擎升级层 =====
    l1_bg = FancyBboxPatch(
        (0.218, 0.045), 0.330, 0.865,
        boxstyle="round,pad=0.008,rounding_size=0.018",
        facecolor="#EDF2FA", edgecolor=C_BLUE, linewidth=2.0, linestyle="--", zorder=1,
    )
    ax.add_patch(l1_bg)
    ax.text(0.383, 0.892, "Layer 1 & Layer 2 确定性算子层（V3.3 算法加固）",
            ha="center", va="center", fontsize=11.2, fontweight="bold", color=C_BLUE, zorder=3)

    draw_box(
        ax, 0.230, 0.655, 0.306, 0.215,
        "L1-A 10分钟温振+倾角五态哨兵 [升级#3/#4/#6 ★]",
        [
            "• 模块: snapshot_sentinel_operator.py",
            "• 五态精细切分: off_ambient(36) / cold_start_ramp(17)",
            "  running_steady(18, 加卸载不倒退) / off_heat_soak(7, 71°C隔离)",
            "• 冷爬坡温振强负相关检验: r = -0.937 (证实冷态共振收敛)",
            "• 倾角监测: 识别 07:37 (47.4°C) 倾角-A -0.010° 热膨胀微位移",
            "• 时空对齐: match_waveform_to_snapshot 锁定 06:27:24 (#38)",
        ],
        fc=C_WHITE, ec=C_BLUE, header_fill="#3B82F6", title_fs=9.6, body_fs=8.2,
    )

    draw_box(
        ax, 0.230, 0.365, 0.306, 0.265,
        "L1-B/C 三轴防呆 + 多频段联合规则 R1~R7 [升级#1/#2/#5 ★]",
        [
            "• 模块: format_timebase_audit + multiband_joint_rules",
            "• V/H/A 三轴全量执行频谱与谐波梳提取并做可审计并集融合",
            "• [升级#1] R3 动态识别 VFD 4kHz 载波 ± 2f_e(67.10Hz) 对称边带簇",
            "  自动向下游输出 em_modulation_freqs_hz 屏蔽变频电磁边带",
            "• [升级#2] R7 高阶机械啮合谐波梳(GCD=1 连续阶约束)：精准提取",
            "  270.58Hz(17阶螺杆族) 与 422.17Hz(12阶齿轮族, 锁相比 39:25)",
            "• [升级#5] R6 融合热平衡加载态轴向比 A/max(V,H)=1.45 >= 0.65",
        ],
        fc=C_TEAL_BG, ec=C_TEAL, header_fill=C_TEAL, title_fs=9.6, body_fs=8.1,
    )

    draw_box(
        ax, 0.230, 0.065, 0.306, 0.275,
        "Layer 2 弱先验 L1 & 精确机理算子 01~06 [升级#1 ★]",
        [
            "• 模块: weak_prior_screening_operator.py + 算子 01~06",
            "• [升级#1] blind_bearing_screening 双重防误报加固：",
            "  ① 自动屏蔽 k×50Hz 工频 + Layer1 传入的变频 k×f_em(67.15Hz)",
            "  ② 新增时域/带内峭度硬门控 (Kurtosis=1.91 < 2.05 且带内 2.42 < 3.8)",
            "     → 准确判定为“平稳周期调制”，彻底消除滚动轴承剥落误报！",
            "• 算子02(谐波能量): H轴 1X(16.69Hz) 占 96.7%，V/A轴啮合非阶次主导",
            "• 算子04(倒谱盲检): 三轴一致锁定 q=59.95ms (f_r=16.68Hz, +28dB)",
        ],
        fc=C_BLUE_BG, ec=C_BLUE, header_fill=C_NAVY, title_fs=9.6, body_fs=8.1,
    )

    # ===== 第 3 列 (x=0.575..0.985)：双知识库对偶中枢 + 图表整理与简易结论输出模块 =====
    kb_bg = FancyBboxPatch(
        (0.575, 0.445), 0.410, 0.465,
        boxstyle="round,pad=0.008,rounding_size=0.018",
        facecolor=C_PURPLE_BG, edgecolor=C_PURPLE, linewidth=2.0, zorder=1,
    )
    ax.add_patch(kb_bg)
    ax.text(0.780, 0.892, "本地双知识库对偶中枢（故障假设库 KB122 + 独立维保建议库 MaintKB22）",
            ha="center", va="center", fontsize=11.0, fontweight="bold", color=C_PURPLE, zorder=3)

    draw_box(
        ax, 0.590, 0.675, 0.380, 0.195,
        "2A. 122类设备本地故障假设库 (fault_hypothesis_engine.py) [升级#7 ★]",
        [
            "• data/fault_hypothesis_kb/ (122类设备画像 + 22条机理假设 v3.3)",
            "• 接入 R7 双啮合谐波梳与 R6 热态轴向比，输出零概率(%)可能性分级：",
            "  #1 [PRIMARY] 变频器 PWM 载波开关激励 (99.1% 能量集中于 ~4kHz)",
            "  #2 [PRIMARY] 螺杆阴阳转子啮合激励 (270.58 Hz 17阶谐波梳)",
            "  #3 [SECONDARY] 齿轮啮合谐波调制 (422.17 Hz 12阶, 39:25 锁相)",
            "  #4 [WATCH] 轴系热态不对中 / 轴向推力偏大 (热态加载 A/径向=1.45)",
            "• [升级#7] 补证语义归并扩展 + 时空对齐自动消项 (零 CUSTOM:: 冗余)",
        ],
        fc=C_WHITE, ec=C_PURPLE, header_fill=C_PURPLE, title_fs=9.5, body_fs=8.05,
    )

    draw_box(
        ax, 0.590, 0.460, 0.380, 0.195,
        "2B. 独立维保建议知识库 (maintenance_kb_engine.py) [V3.3 全新模块 ★]",
        [
            "• data/maintenance_kb/maintenance_recommendations_catalog.json",
            "• 独立维护 22 条故障假设专属维保规程 (MAINT_*) + 6 大设备族群PM指南",
            "• 按 PRIMARY / SECONDARY / WATCH 动态映射建议响应时效窗口",
            "• 结构化输出 5 大维保要素：① 不停机在线复核动作 ② 计划停机维保措施",
            "  ③ 推荐备件与专用检测工具 ④ 复测验收量化标准 ⑤ 防过度维修安全红线",
        ],
        fc=C_WHITE, ec="#7C3AED", header_fill="#7C3AED", title_fs=9.5, body_fs=8.1,
    )

    # 右下：图表整理与简易结论输出模块 (diagnosis_report_visualizer.py)
    vis_bg = FancyBboxPatch(
        (0.575, 0.045), 0.410, 0.375,
        boxstyle="round,pad=0.008,rounding_size=0.018",
        facecolor=C_GREEN_BG, edgecolor=C_GREEN, linewidth=2.0, zorder=1,
    )
    ax.add_patch(vis_bg)
    ax.text(0.780, 0.400, "3. 诊断图表整理与简易结论输出模块 [V3.3 全新模块 ★]",
            ha="center", va="center", fontsize=11.0, fontweight="bold", color="#065F46", zorder=3)

    draw_box(
        ax, 0.590, 0.065, 0.380, 0.315,
        "src/diagnosis_report_visualizer.py (一键端到端图表+结论生成)",
        [
            "• 核心入口: run_end_to_end_diagnosis_and_report(三轴CSV, 设备名, 趋势Excel)",
            "• 功能一【全标值四宫格工程诊断大图自动绘制】(render_diagnosis_summary_figure)：",
            "  ├ 面板A: 10分钟温振五态切分趋势 + 32K波形抓拍靶标(67.50m/s², 33°C, r=-0.937)",
            "  ├ 面板B: V/A/H 三轴分频段加速度 RMS 柱顶标值对比 + 峭度硬门控防误报徽章",
            "  ├ 面板C: 4kHz 变频载波 ±67.15Hz 边带谱 & 270.6/422.2Hz(39:25) 双啮合梳标值谱",
            "  └ 面板D: 底部双栏渲染《可能性分级结论卡》+《维保建议库联动处置卡》",
            "• 功能二【简易诊断结论与分级维保建议报告】(build_concise_conclusion_report)：",
            "  └ 自动导出结构化 JSON + Markdown 简报卡 (含在线点检/计划维保/工具/验收红线)",
        ],
        fc=C_WHITE, ec=C_GREEN, header_fill=C_GREEN, title_fs=9.6, body_fs=8.1,
    )

    # 连线箭头
    draw_arrow(ax, 0.195, 0.79, 0.230, 0.76, color=C_BLUE)
    draw_arrow(ax, 0.195, 0.73, 0.230, 0.50, color=C_TEAL)
    draw_arrow(ax, 0.383, 0.655, 0.383, 0.632, color=C_BLUE)
    draw_arrow(ax, 0.383, 0.365, 0.383, 0.342, color=C_TEAL)
    draw_arrow(ax, 0.536, 0.52, 0.590, 0.76, color=C_PURPLE, rad=-0.08)
    draw_arrow(ax, 0.536, 0.20, 0.590, 0.72, color=C_NAVY, rad=0.10)
    draw_arrow(ax, 0.780, 0.675, 0.780, 0.657, color=C_PURPLE)
    draw_arrow(ax, 0.780, 0.460, 0.780, 0.382, color=C_GREEN)

    out_p = FIG_DIR / "19_v33_architecture_and_maintenance_kb_framework.png"
    fig.savefig(out_p, dpi=180)
    plt.close(fig)
    print(f"Saved: {out_p}")
    return out_p


def build_fig20_yb020802_case() -> Path:
    upload_dir = Path("/working_dir/c_84a9b68cc3d07365/user_uploaded_files/ttl=63d/user_uploaded")
    csv_a = upload_dir / "CMS_Raw_32768pts_26706Hz-A.csv"
    csv_h = upload_dir / "CMS_Raw_32768pts_26706Hz-H.csv"
    csv_v = upload_dir / "CMS_Raw_32768pts_26706Hz-V.csv"
    xlsx_path = upload_dir / "YB020802_温振数据_20261021_2#低压螺杆式空压机.xlsx"

    fig_out = FIG_DIR / "20_yb020802_diagnosis_visual_summary.png"
    md_out = REP_DIR / "YB020802_2号低压螺杆机_诊断与维保建议卡.md"
    js_out = REP_DIR / "yb020802_v33_diagnosis_report.json"

    _, conc = run_end_to_end_diagnosis_and_report(
        axis_sources={"A": csv_a, "H": csv_h, "V": csv_v},
        equipment_query="螺杆式空压机",
        snapshot_source=xlsx_path,
        asset_id="YB020802",
        equipment_display_name="2#低压螺杆式空压机",
        point_name="电机负载端",
        output_figure_path=fig_out,
        output_markdown_path=md_out,
        output_json_path=js_out,
    )
    print(f"Saved figure: {fig_out}")
    print(f"Saved markdown report: {md_out}")
    print(f"Saved JSON report: {js_out}")
    return fig_out


if __name__ == "__main__":
    build_fig19_v33_architecture()
    build_fig20_yb020802_case()
