#!/usr/bin/env python3
"""
生成 CMS_Agent_V3 升级版架构框架示意图与真机实测详解大图（figures/17 ~ 18）：
- 17_upgraded_layer1_kb_architecture.png   : 升级版双层架构（Layer 1 格式自检 + 联合规则）与 122 类设备本地故障假设库全景框架图
- 18_format_audit_joint_rules_explained.png: 离心通风机真机实测全链路推演（双时基校准 + 三频段联合规则 + 本地假设库分级输出）
"""

from __future__ import annotations

import json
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
FIG_DIR.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(V3_ROOT / "src"))

from format_timebase_audit_operator import audit_waveform_csv
from multiband_joint_rules_operator import evaluate_multiband_joint_rules
from fault_hypothesis_engine import FaultHypothesisKB

# 中文字体配置
for font_cand in [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]:
    if Path(font_cand).exists():
        fm.fontManager.addfont(font_cand)
        prop = fm.FontProperties(fname=font_cand)
        plt.rcParams["font.sans-serif"] = [prop.get_name(), "DejaVu Sans"]
        break
plt.rcParams["axes.unicode_minus"] = False

# 配色体系（工程深蓝 + 浅灰卡片 + 语义色）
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
C_SLATE = "#475569"
C_BORDER = "#CBD5E1"
C_WHITE = "#FFFFFF"


def draw_box(ax, x, y, w, h, title, lines, fc=C_WHITE, ec=C_BORDER, title_color=C_NAVY, lw=1.6, title_fs=11, body_fs=9.2, header_fill=None):
    box = FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0.012,rounding_size=0.018",
        facecolor=fc, edgecolor=ec, linewidth=lw, zorder=2
    )
    ax.add_patch(box)
    if header_fill:
        hh = min(0.048, h * 0.28)
        hdr = FancyBboxPatch(
            (x, y + h - hh), w, hh,
            boxstyle="round,pad=0.012,rounding_size=0.018",
            facecolor=header_fill, edgecolor=ec, linewidth=lw, zorder=3
        )
        ax.add_patch(hdr)
        ax.text(x + w / 2, y + h - hh / 2, title, ha="center", va="center",
                fontsize=title_fs, fontweight="bold", color=C_WHITE, zorder=4)
        body_top = y + h - hh - 0.018
    else:
        ax.text(x + 0.014, y + h - 0.022, title, ha="left", va="top",
                fontsize=title_fs, fontweight="bold", color=title_color, zorder=4)
        body_top = y + h - 0.052

    if lines:
        step = (body_top - (y + 0.014)) / max(len(lines), 1)
        step = min(step, 0.058)
        for i, ln in enumerate(lines):
            ax.text(x + 0.016, body_top - i * step, ln, ha="left", va="top",
                    fontsize=body_fs, color="#1E293B", zorder=4)


def draw_arrow(ax, x1, y1, x2, y2, color=C_SLATE, rad=0.0, lw=1.8):
    arr = FancyArrowPatch(
        (x1, y1), (x2, y2),
        connectionstyle=f"arc3,rad={rad}",
        arrowstyle="-|>,head_length=7,head_width=4.5",
        color=color, linewidth=lw, zorder=5
    )
    ax.add_patch(arr)


def build_fig17_architecture() -> Path:
    kb = FaultHypothesisKB()
    fam_counts = kb.list_families()

    fig = plt.figure(figsize=(17, 10.5), dpi=180, facecolor=C_BG)
    ax = fig.add_axes([0.02, 0.02, 0.96, 0.96])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    # 顶栏标题
    ax.text(0.5, 0.968, "CMS_Agent_V3 升级版整体诊断框架：Layer 1 增强门控 + 122类设备本地故障假设库",
            ha="center", va="center", fontsize=17.5, fontweight="bold", color=C_NAVY)
    ax.text(0.5, 0.938, "针对真机实测暴露的“时基错位 / 缺单位 / 单指标盲区”全面加固 · 纯本地离线可调用 · 严禁伪造故障概率 (%)",
            ha="center", va="center", fontsize=10.5, color=C_SLATE)

    # ===== 第1列：现场多源输入 (x=0.02..0.19) =====
    draw_box(
        ax, 0.02, 0.67, 0.17, 0.22,
        "1. 现场 CMS 多源输入",
        [
            "• 10分钟离散温振三轴快照",
            "  (V/H/A速度·高频加速度·温度)",
            "• 报警导出表 (.xls / .csv)",
            "  含报警等级/测点/时间戳",
            "• 原始数值波形 (.csv / .npz)",
            "  8K速度波 / 32K高频加速度波",
        ],
        fc=C_WHITE, ec=C_NAVY, header_fill=C_NAVY, title_fs=10.5, body_fs=8.8
    )

    draw_box(
        ax, 0.02, 0.36, 0.17, 0.26,
        "现场真机痛点防线",
        [
            "① 表头4列 vs 数据5列错位",
            "② 标称25600Hz与真实时基",
            "   26640.65Hz偏差 +4.065%",
            "③ 表头缺失 m/s² / g 量纲",
            "④ 单看总速度遗漏2-5kHz",
            "   PWM边带与5-10kHz峭度",
            "⑤ 缺轴承/齿数/实测转速",
        ],
        fc=C_RED_BG, ec=C_RED, title_color=C_RED, title_fs=10.2, body_fs=8.6
    )

    draw_box(
        ax, 0.02, 0.06, 0.17, 0.25,
        "V3 不可逾越工程红线",
        [
            "• 严禁输出伪造故障概率 (%)",
            "• 严禁额定转速冒充实测转速",
            "• VFD 严禁套用工频滑差窗",
            "• 无轴承型号严禁猜内外圈",
            "• 模板借用/单电机强制预警",
            "• 所有结论附带可审计证据",
        ],
        fc=C_AMBER_BG, ec=C_AMBER, title_color="#92400E", title_fs=10.2, body_fs=8.6
    )

    # ===== 第2列：Layer 1 升级版三引擎前置漏斗 (x=0.23..0.54) =====
    # 大外框
    l1_bg = FancyBboxPatch(
        (0.225, 0.055), 0.325, 0.84,
        boxstyle="round,pad=0.01,rounding_size=0.02",
        facecolor="#EDF2FA", edgecolor=C_BLUE, linewidth=2.0, linestyle="--", zorder=1
    )
    ax.add_patch(l1_bg)
    ax.text(0.3875, 0.875, "Layer 1 升级版：全厂前置哨兵 + 格式自检 + 联合诊断规则",
            ha="center", va="center", fontsize=11.5, fontweight="bold", color=C_BLUE, zorder=3)

    # 1A: 离散快照温振三轴哨兵
    draw_box(
        ax, 0.24, 0.65, 0.295, 0.195,
        "L1-A 10分钟离散快照温振三轴哨兵 (已有)",
        [
            "• 通信断层(>25min)与三轴异步偏差门控",
            "• 无PLC五态状态机(含冷机启机热斜坡屏蔽)",
            "• 螺杆机双台阶 P25/P75 Theil-Sen 慢劣化",
            "• 三轴方向比(V/H, A/max) + 温振四象限(Q1~Q4)",
        ],
        fc=C_WHITE, ec=C_BLUE, header_fill="#3B82F6", title_fs=10.0, body_fs=8.7
    )

    # 1B: 格式与时基自检算子（新增）
    draw_box(
        ax, 0.24, 0.37, 0.295, 0.235,
        "L1-B 格式与时基自检算子 [本次新增 ★]",
        [
            "• 模块: format_timebase_audit_operator.py",
            "• 表头/数据列数一致性 + 脏行/直流/削波质检",
            "• 多时间轴扫描 + 2×工频(100Hz) & 高频50Hz",
            "  边带物理锚点自校准 (自动拦截 4.065% 频偏)",
            "• 缺单位时联动相邻速度报警值积分闭环反推 m/s²/g",
            "• 输出状态: PASS / WARN_CALIBRATED / BLOCK",
        ],
        fc=C_TEAL_BG, ec=C_TEAL, header_fill=C_TEAL, title_fs=10.0, body_fs=8.6
    )

    # 1C: 多频段联合诊断规则引擎（新增）
    draw_box(
        ax, 0.24, 0.08, 0.295, 0.245,
        "L1-C 多频段联合诊断规则引擎 [本次新增 ★]",
        [
            "• 模块: multiband_joint_rules_operator.py",
            "• LF(10-1000Hz): 积分速度RMS/单峰占比/双低频比值",
            "• HF(1-5kHz): 加速度占比 + 2.5-5kHz包络50Hz边带",
            "• UHF(5-10kHz): 局部峭度 + 同步/非同步包络主峰",
            "• 6条可审计联合规则(R1~R6)融合温振象限与方向比",
            "• 输出: 严重度等级 + 命中规则链 + 候选假设ID",
        ],
        fc=C_BLUE_BG, ec=C_BLUE, header_fill=C_BLUE, title_fs=10.0, body_fs=8.6
    )

    # ===== 第3列：122类设备本地故障假设库 + Layer 2精诊 (x=0.59..0.98) =====
    # 上半部分：122类设备本地故障假设库（新增）
    kb_bg = FancyBboxPatch(
        (0.585, 0.415), 0.395, 0.48,
        boxstyle="round,pad=0.01,rounding_size=0.02",
        facecolor=C_PURPLE_BG, edgecolor=C_PURPLE, linewidth=2.0, zorder=1
    )
    ax.add_patch(kb_bg)
    ax.text(0.7825, 0.875, "本地故障假设库中枢（适配 CMS 122 种设备）[本次新增 ★]",
            ha="center", va="center", fontsize=11.5, fontweight="bold", color=C_PURPLE, zorder=3)

    draw_box(
        ax, 0.60, 0.665, 0.365, 0.18,
        "data/fault_hypothesis_kb/ (纯本地 JSON 可热扩展)",
        [
            f"• equipment_122_profiles.json : 完整映射 122 类 CMS 模板",
            f"  含别名检索(如“离心通风机”→模板72)与模板借用/残缺预警",
            f"• hypotheses_catalog.json     : {kb.total_hypotheses} 条标准机理故障假设",
            "  每条内置触发规则、复核证据、补证台账、现场点检与防误判红线",
        ],
        fc=C_WHITE, ec=C_PURPLE, title_color=C_PURPLE, title_fs=9.8, body_fs=8.6
    )

    # 嵌入式 6 大族群柱状微图
    ax_bar = fig.add_axes([0.688, 0.452, 0.275, 0.18])
    ax_bar.set_facecolor(C_WHITE)
    fams = list(fam_counts.keys())
    cnts = [fam_counts[k] for k in fams]
    short_fams = [f.replace("族", "").replace("机组", "") for f in fams]
    y_pos = np.arange(len(fams))
    bars = ax_bar.barh(y_pos, cnts, color=["#6D28D9", "#2563EB", "#0D9488", "#D97706", "#DC2626", "#4F46E5"], height=0.62)
    ax_bar.set_yticks(y_pos)
    ax_bar.set_yticklabels(short_fams, fontsize=8.3, color=C_NAVY)
    ax_bar.invert_yaxis()
    ax_bar.set_xlim(0, 46)
    ax_bar.set_title("122 类 CMS 设备 6 大族群全覆盖分布", fontsize=9.2, fontweight="bold", color=C_PURPLE, pad=4)
    ax_bar.spines["top"].set_visible(False)
    ax_bar.spines["right"].set_visible(False)
    ax_bar.tick_params(axis="x", labelsize=8)
    for b, c in zip(bars, cnts):
        ax_bar.text(c + 0.8, b.get_y() + b.get_height() / 2, f"{c}类", va="center", fontsize=8.2, fontweight="bold", color=C_NAVY)

    # 下半部分：Layer 2 波形精诊 + 输出闭环
    draw_box(
        ax, 0.585, 0.225, 0.395, 0.155,
        "Layer 2 按需波形精诊层（L1 弱先验 → L2 精确机理复核）",
        [
            "• L1 弱先验：工频额定转速滑差窗 + 无型号多带优选盲包络 + 算子04~06",
            "• L2 精确复核：补齐实测转速/轴承型号/齿数后无缝升级算子 01~03",
            "• 本地 SDK 一键流水线：run_layer1_to_kb_pipeline(csv, 设备名, 报警速度)",
        ],
        fc=C_WHITE, ec=C_NAVY, header_fill=C_NAVY, title_fs=10.0, body_fs=8.7
    )

    draw_box(
        ax, 0.585, 0.055, 0.395, 0.14,
        "标准化分级输出与 EAM 现场闭环（零伪造概率 %）",
        [
            "• 分级假设：PRIMARY_CANDIDATE / SECONDARY_CANDIDATE / WATCH_ITEM",
            "• 自动生成去重《待补证台账清单》+《现场点检处置动作》+ SQLite工单留痕",
        ],
        fc="#ECFDF5", ec="#059669", title_color="#065F46", title_fs=10.0, body_fs=8.7
    )

    # 连线箭头
    draw_arrow(ax, 0.19, 0.78, 0.24, 0.75, color=C_BLUE)
    draw_arrow(ax, 0.19, 0.72, 0.24, 0.50, color=C_TEAL)
    draw_arrow(ax, 0.3875, 0.37, 0.3875, 0.328, color=C_TEAL)
    draw_arrow(ax, 0.3875, 0.65, 0.3875, 0.608, color=C_BLUE)
    # Layer 1 -> KB
    draw_arrow(ax, 0.535, 0.49, 0.585, 0.66, color=C_TEAL, rad=-0.08)
    draw_arrow(ax, 0.535, 0.24, 0.585, 0.46, color=C_PURPLE, rad=0.05)
    # Layer 1 -> Layer 2
    draw_arrow(ax, 0.535, 0.18, 0.585, 0.29, color=C_NAVY)
    # KB -> Output & Layer 2 -> Output
    draw_arrow(ax, 0.7825, 0.415, 0.7825, 0.382, color=C_PURPLE)
    draw_arrow(ax, 0.7825, 0.225, 0.7825, 0.197, color="#059669")

    out_path = FIG_DIR / "17_upgraded_layer1_kb_architecture.png"
    fig.savefig(out_path, dpi=180, facecolor=C_BG)
    plt.close(fig)
    return out_path


def build_fig18_real_case() -> Path:
    csv_path = Path("/working_dir/c_9eee25ba0430eda5/user_uploaded_files/ttl=63d/user_uploaded/CMS_Waveform_32768pts_25600Hz.csv")
    audit, amp_ac = audit_waveform_csv(csv_path, alarm_velocity_rms_mm_s=23.056)
    joint = evaluate_multiband_joint_rules(amp_ac, fs=audit.recommended_fs_hz)
    kb = FaultHypothesisKB()
    hyp = kb.infer_hypotheses("离心通风机", joint_result=joint, audit_result=audit)

    n = len(amp_ac)
    w = np.hanning(n)
    X = np.fft.rfft(amp_ac * w)
    mag_a = np.abs(X) * (2.0 / np.sum(w))
    f_nom = np.fft.rfftfreq(n, d=1.0 / 25600.0)
    f_real = np.fft.rfftfreq(n, d=1.0 / audit.recommended_fs_hz)
    v_nom = np.where((f_nom >= 10) & (f_nom <= 200), (1000 * mag_a / (2 * np.pi * np.maximum(f_nom, 1e-6))) / np.sqrt(2), 0.0)
    v_real = np.where((f_real >= 10) & (f_real <= 200), (1000 * mag_a / (2 * np.pi * np.maximum(f_real, 1e-6))) / np.sqrt(2), 0.0)

    fig = plt.figure(figsize=(17, 10.2), dpi=180, facecolor=C_BG)
    fig.suptitle(
        "真机实测闭环详解：离心通风机电机负载端（V向 23.056 mm/s 报警）全链路自动推理",
        fontsize=16.5, fontweight="bold", color=C_NAVY, y=0.972
    )
    fig.text(
        0.5, 0.930,
        f"数据来源: {audit.source_name} (32768点) · 自动拦截 4列头/5列数据错位与 +4.065% 时基漂移 · 实时调用生产算子计算生成",
        ha="center", fontsize=10.2, color=C_SLATE
    )

    # Panel A (左上): 低频速度谱双时基校准对比
    ax1 = fig.add_axes([0.055, 0.54, 0.42, 0.325])
    ax1.set_facecolor(C_WHITE)
    m1 = (f_real >= 10) & (f_real <= 140)
    m0 = (f_nom >= 10) & (f_nom <= 140)
    ax1.plot(f_real[m1], v_real[m1], color=C_BLUE, lw=1.8, label=f"自校准真实时基 ({audit.recommended_fs_hz} Hz)")
    ax1.plot(f_nom[m0], v_nom[m0], color=C_AMBER, lw=1.2, ls="--", alpha=0.85, label="标称时基 (25600 Hz，系统偏低 4.1%)")
    ax1.axvline(100.0, color=C_TEAL, ls=":", lw=1.3, label="2×工频锚点 (100.00 Hz)")
    ax1.annotate("主峰 34.15 Hz\n22.57 mm/s (93.9%能量)", xy=(34.15, 22.57), xytext=(52, 20.5),
                 arrowprops=dict(arrowstyle="->", color=C_RED, lw=1.3), fontsize=9, fontweight="bold", color=C_RED)
    ax1.annotate("次峰 24.39 Hz\n3.57 mm/s (1463 RPM)", xy=(24.39, 3.57), xytext=(48, 8.2),
                 arrowprops=dict(arrowstyle="->", color=C_NAVY, lw=1.1), fontsize=8.5, color=C_NAVY)
    ax1.set_title("A. Layer 1 格式与时基自检：低频速度谱校准与量纲闭环 (24.26 vs 23.06 mm/s)", fontsize=10.5, fontweight="bold", color=C_NAVY, pad=8)
    ax1.set_xlabel("频率 (Hz)", fontsize=9.5)
    ax1.set_ylabel("速度有效值 (mm/s)", fontsize=9.5)
    ax1.set_ylim(0, 27)
    ax1.grid(True, ls="--", alpha=0.35)
    ax1.legend(loc="upper right", fontsize=8.3, frameon=True)

    # Panel B (右上): 三频段加速度能量占比 & 局部峭度双指标图
    ax2 = fig.add_axes([0.555, 0.54, 0.40, 0.325])
    ax2.set_facecolor(C_WHITE)
    bnames = [f"{b.band_name}\n({int(b.f_low_hz)}-{int(b.f_high_hz)}Hz)" for b in joint.bands]
    shares = [b.acc_energy_share_pct for b in joint.bands]
    kurts = [b.band_kurtosis for b in joint.bands]
    x = np.arange(len(bnames))
    w_bar = 0.34
    b1 = ax2.bar(x - w_bar / 2, shares, width=w_bar, color=C_BLUE, label="加速度能量占比 (%)")
    ax2.set_ylabel("加速度能量占比 (%)", color=C_BLUE, fontsize=9.5)
    ax2.set_ylim(0, 88)
    ax2.set_xticks(x)
    ax2.set_xticklabels(bnames, fontsize=9)
    ax2.grid(True, axis="y", ls="--", alpha=0.35)
    for rect, val in zip(b1, shares):
        ax2.text(rect.get_x() + rect.get_width() / 2, val + 1.8, f"{val:.1f}%", ha="center", fontsize=8.8, fontweight="bold", color=C_BLUE)

    ax2_r = ax2.twinx()
    b2 = ax2_r.bar(x + w_bar / 2, kurts, width=w_bar, color=C_RED, alpha=0.82, label="频段局部峭度 (正常≈3.0)")
    ax2_r.axhline(5.0, color=C_RED, ls=":", lw=1.2, alpha=0.8)
    ax2_r.set_ylabel("局部带通峭度 (Pearson)", color=C_RED, fontsize=9.5)
    ax2_r.set_ylim(0, 12.5)
    for rect, val in zip(b2, kurts):
        ax2_r.text(rect.get_x() + rect.get_width() / 2, val + 0.3, f"{val:.2f}", ha="center", fontsize=8.8, fontweight="bold", color=C_RED)

    ax2.set_title("B. 多频段联合规则：HF 占70%电磁边带 + UHF 局部峭度骤升 9.46", fontsize=10.5, fontweight="bold", color=C_NAVY, pad=8)
    h1, l1 = ax2.get_legend_handles_labels()
    h2, l2 = ax2_r.get_legend_handles_labels()
    ax2.legend(h1 + h2, l1 + l2, loc="upper left", fontsize=8.3, frameon=True)

    # Panel C (左下): 联合规则命中审计卡
    ax3 = fig.add_axes([0.04, 0.05, 0.44, 0.42])
    ax3.set_xlim(0, 1)
    ax3.set_ylim(0, 1)
    ax3.axis("off")
    rule_lines = [
        f"• 审计状态: {audit.status} | 标称 {audit.nominal_fs_hz}Hz → 校准 {audit.recommended_fs_hz}Hz ({audit.fs_drift_pct:+.3f}%)",
        f"• 量纲闭环: 积分 {audit.vel_rms_if_ms2:.2f} mm/s vs 报警 23.056 mm/s → 反推单位 {audit.inferred_unit}",
        " ",
        "【命中的多频段联合规则链】",
    ]
    for rh in joint.rule_hits:
        rule_lines.append(f"• [{rh.severity}] {rh.rule_id}:")
        rule_lines.append(f"   {rh.evidence_summary}")
    draw_box(
        ax3, 0.01, 0.02, 0.98, 0.95,
        "C. Layer 1 自检与多频段联合规则审计结果",
        rule_lines, fc=C_WHITE, ec=C_TEAL, header_fill=C_TEAL, title_fs=10.8, body_fs=9.2
    )

    # Panel D (右下): 122类设备本地故障假设库分级推理结果
    ax4 = fig.add_axes([0.52, 0.05, 0.44, 0.42])
    ax4.set_xlim(0, 1)
    ax4.set_ylim(0, 1)
    ax4.axis("off")
    hyp_lines = [
        f"• 设备命中: 模板 #{hyp.matched_template_id} [{hyp.matched_equipment_name}] | 族群: {hyp.matched_family}",
        f"• 匹配模式: {hyp.match_mode} | 候选假设分级（严禁输出伪造 % 概率）：",
    ]
    for item in hyp.ranked_hypotheses[:6]:
        tag = "主候选" if item.tier == "PRIMARY_CANDIDATE" else ("次候选" if item.tier == "SECONDARY_CANDIDATE" else "关注项")
        hyp_lines.append(f"  #{item.rank} [{tag}] {item.name_zh}")
    hyp_lines.append(" ")
    hyp_lines.append(f"• 自动汇总去重《待补证清单》: {len(hyp.merged_supplement_checklist)} 项 | 《现场点检动作》: {len(hyp.merged_field_actions)} 项")
    hyp_lines.append("• 优先补证: 电机额定转速/极数、传动比、VFD载波频率、H/A与叶轮端同步波")
    draw_box(
        ax4, 0.01, 0.02, 0.98, 0.95,
        "D. 122 类设备本地故障假设库分级推理输出",
        hyp_lines, fc=C_WHITE, ec=C_PURPLE, header_fill=C_PURPLE, title_fs=10.8, body_fs=9.2
    )

    out_path = FIG_DIR / "18_format_audit_joint_rules_explained.png"
    fig.savefig(out_path, dpi=180, facecolor=C_BG)
    plt.close(fig)
    return out_path


def main() -> None:
    p17 = build_fig17_architecture()
    p18 = build_fig18_real_case()
    print("Generated:", p17.resolve())
    print("Generated:", p18.resolve())


if __name__ == "__main__":
    main()
