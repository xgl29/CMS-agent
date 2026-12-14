"""
可编辑 Word 诊断报告生成模块 (Editable Word Diagnosis Report Generator — v3.3.2)

核心功能：
1. 根据全链路诊断结果（`pipeline_result`）与简易结论对象（`ConciseDiagnosisConclusion`），
   自动导出 4 张独立高清工程子图（面板 A 温振趋势、面板 B 分频段能量与峭度、面板 C1 低频速度谱、面板 C2 高频加速度谱）；
2. 使用 `python-docx` 生成排版规范、完全可编辑的 Microsoft Word (`.docx`) 报告：
   - 所有标题、正文、结论摘要、三轴实测指标表、分级维保建议表、待补证核对表均为原生 Word 文本与表格；
   - 4 张核心图表作为独立高清图片嵌入对应章节（可选附带四宫格总览大图），支持在 Word/WPS 中自由调整尺寸、位置与批注；
   - 严格遵循工程报告排版规范：1 英寸页边距、正文 ≥ 11pt、表格 ≥ 10pt、重复表头 (`w:tblHeader`)、防跨页断行 (`w:cantSplit`)、页眉与页码域。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor

from format_timebase_audit_operator import audit_triaxial_bundle
from snapshot_sentinel_operator import SnapshotPoint, load_cms_trend_excel
from font_theme import configure_cms_report_theme, get_word_font_name
from diagnosis_report_visualizer import (
    C_AMBER, C_AMBER_BG, C_BG, C_BLUE, C_GREEN, C_GREEN_BG, C_NAVY,
    C_PURPLE, C_PURPLE_BG, C_RED, C_RED_BG, C_SLATE, C_TEAL, C_WHITE,
    STATE_STYLE_MAP, ConciseDiagnosisConclusion, _as_dict,
    _contiguous_state_spans, _find_top_peaks, build_concise_conclusion_report,
)

# Word 颜色与字体规范
W_NAVY = RGBColor(0x16, 0x2B, 0x4D)
W_BLUE = RGBColor(0x1D, 0x4E, 0xD8)
W_TEXT = RGBColor(0x1F, 0x29, 0x37)
W_MUTED = RGBColor(0x4B, 0x55, 0x63)
W_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
W_AMBER = RGBColor(0x92, 0x40, 0x0E)
W_GREEN = RGBColor(0x06, 0x5F, 0x46)

HEX_NAVY = "162B4D"
HEX_SUBHDR = "E8EFF7"
HEX_ALT = "F8FAFC"
HEX_BORDER = "CBD5E1"
HEX_CALLOUT_BG = "EFF6FF"
HEX_WARN_BG = "FFFBEB"
HEX_FONT = "Noto Sans CJK SC"


def export_standalone_panel_charts(
    pipeline_result: Dict[str, Any],
    axis_sources: Dict[str, Union[str, Path, Sequence[str]]],
    snapshot_source: Optional[Union[str, Path, Sequence[SnapshotPoint]]],
    out_dir: Union[str, Path],
    conclusion: ConciseDiagnosisConclusion,
    chart_options: Optional[Dict[str, Any]] = None,
) -> Dict[str, Path]:
    """将 4 个核心工程图表分别渲染为独立高清 PNG，便于嵌入可编辑 Word 文档自由调整。"""
    if pipeline_result.get("input_mode") or chart_options is not None:
        from workbench_report import render_panels
        return render_panels(pipeline_result, axis_sources, snapshot_source, out_dir, chart_options)
    out_d = Path(out_dir)
    out_d.mkdir(parents=True, exist_ok=True)
    paths: Dict[str, Path] = {}

    snt = _as_dict(pipeline_result.get("snapshot_sentinel"))
    aln = _as_dict(pipeline_result.get("waveform_snapshot_alignment"))
    jnt = _as_dict(pipeline_result.get("multiband_joint_rules"))
    l2b = _as_dict(pipeline_result.get("layer2_blind_bearing_screening"))

    _, axis_waves = audit_triaxial_bundle(axis_sources, return_detail=False)
    fs = float(jnt.get("fs_hz", 25600.0))
    f_nyq = fs / 2.0

    snaps: List[SnapshotPoint] = []
    if snapshot_source is not None:
        if isinstance(snapshot_source, (str, Path)):
            snaps, _ = load_cms_trend_excel(snapshot_source)
        elif isinstance(snapshot_source, Sequence):
            snaps = list(snapshot_source)

    # ---------- 图 1 (Panel A): 全量三轴高频加速度 + 三轴振动速度 + 温度双联同步趋势 ----------
    if snaps:
        fig, (ax_a1, ax_a2) = plt.subplots(2, 1, figsize=(7.6, 4.8), dpi=200, sharex=True, facecolor=C_WHITE)
        n_s = len(snaps)
        x_idx = np.arange(n_s)
        t_labels = [s.timestamp.split(" ")[-1][:5] for s in snaps]
        temps = np.array([s.temp_c if s.temp_c is not None else np.nan for s in snaps], dtype=float)
        acc_v = np.array([s.hf_acc_v if s.hf_acc_v is not None else np.nan for s in snaps], dtype=float)
        acc_a = np.array([s.hf_acc_a if s.hf_acc_a is not None else np.nan for s in snaps], dtype=float)
        acc_h = np.array([s.hf_acc_h if s.hf_acc_h is not None else np.nan for s in snaps], dtype=float)
        vel_v = np.array([s.vel_v if s.vel_v is not None else np.nan for s in snaps], dtype=float)
        vel_a = np.array([s.vel_a if s.vel_a is not None else np.nan for s in snaps], dtype=float)
        vel_h = np.array([s.vel_h if s.vel_h is not None else np.nan for s in snaps], dtype=float)

        pt_states = snt.get("point_states", [])
        if len(pt_states) == n_s:
            for st_i, en_i, st_name in _contiguous_state_spans(pt_states):
                col_s, alp_s, _ = STATE_STYLE_MAP.get(st_name, ("#F1F5F9", 0.40, st_name))
                ax_a1.axvspan(max(0, st_i - 0.5), min(n_s - 1, en_i + 0.5), color=col_s, alpha=alp_s)
                ax_a2.axvspan(max(0, st_i - 0.5), min(n_s - 1, en_i + 0.5), color=col_s, alpha=alp_s)

        l1, = ax_a1.plot(x_idx, acc_v, color=C_BLUE, lw=1.4, label="高频加速度-V")
        l2, = ax_a1.plot(x_idx, acc_a, color=C_AMBER, lw=1.4, label="高频加速度-A")
        l3, = ax_a1.plot(x_idx, acc_h, color=C_TEAL, lw=1.3, label="高频加速度-H")
        max_acc = float(np.nanmax(np.concatenate([acc_v, acc_a, acc_h]))) if np.any(np.isfinite(acc_v)) else 10.0
        ax_a1.set_ylim(0, max_acc * 1.30)
        ax_a1.set_xlim(0, max(n_s - 1, 1))
        ax_a1.set_ylabel("三轴高频加速度 (m/s²)", fontsize=8.5, color=C_NAVY, fontweight="bold")
        ax_a1.grid(True, linestyle="--", alpha=0.35)

        ax_a1_t = ax_a1.twinx()
        lt, = ax_a1_t.plot(x_idx, temps, color=C_RED, lw=1.5, ls="--", label="设备温度(°C)")
        t_min = float(np.nanmin(temps)) if np.any(np.isfinite(temps)) else 20.0
        t_max = float(np.nanmax(temps)) if np.any(np.isfinite(temps)) else 60.0
        t_pad = max((t_max - t_min) * 0.25, 3.0)
        ax_a1_t.set_ylim(t_min - t_pad * 0.5, t_max + t_pad * 1.1)
        ax_a1_t.set_ylabel("温度 (°C)", fontsize=8.5, color=C_RED, fontweight="bold")
        ax_a1.legend([l1, l2, l3, lt], ["高频加速度-V", "高频加速度-A", "高频加速度-H", "设备温度(°C)"],
                     loc="upper center", bbox_to_anchor=(0.5, 1.19), ncol=4, frameon=False, fontsize=7.8)

        ax_a2.plot(x_idx, vel_v, color=C_BLUE, lw=1.4, label="速度-V (mm/s)")
        ax_a2.plot(x_idx, vel_a, color=C_AMBER, lw=1.4, label="速度-A (mm/s)")
        ax_a2.plot(x_idx, vel_h, color=C_TEAL, lw=1.3, label="速度-H (mm/s)")
        ax_a2.axhline(2.8, color=C_RED, ls="--", lw=0.9, alpha=0.65, label="ISO关注线 2.8 mm/s")
        max_vel = float(np.nanmax(np.concatenate([vel_v, vel_a, vel_h]))) if np.any(np.isfinite(vel_v)) else 2.0
        ax_a2.set_ylim(0, max(max_vel * 1.30, 3.1))
        ax_a2.set_ylabel("三轴振动速度 (mm/s)", fontsize=8.5, color=C_NAVY, fontweight="bold")
        ax_a2.grid(True, linestyle="--", alpha=0.35)
        ax_a2.legend(loc="lower right", ncol=4, fontsize=7.5, framealpha=0.90)

        if aln.get("matched"):
            ai = int(aln["snapshot_index"])
            if 0 <= ai < n_s:
                ax_a1.axvline(ai, color=C_RED, ls=":", lw=1.2)
                ax_a2.axvline(ai, color=C_RED, ls=":", lw=1.2)

        tick_pos = sorted(set(np.linspace(0, n_s - 1, min(9, n_s), dtype=int).tolist()))
        ax_a2.set_xticks(tick_pos)
        ax_a2.set_xticklabels([t_labels[i] for i in tick_pos], fontsize=8.5)
        fig.tight_layout()
        p_a = out_d / "panel_A_trend.png"
        fig.savefig(p_a, dpi=200, bbox_inches="tight")
        plt.close(fig)
        paths["panel_A"] = p_a

    # ---------- 图 2 (Panel B): 三轴分频段加速度能量柱状图 ----------
    fig, ax_b = plt.subplots(figsize=(7.6, 3.4), dpi=200, facecolor=C_WHITE)
    cats = [
        f"全频总RMS\n(0.5-{f_nyq/1000:.1f}kHz)",
        "LF机械速度段\n(10-1000Hz)",
        "HF低频段\n(1.0-3.0kHz)",
        "HF高频段\n(3.0-5.0kHz)",
        f"UHF超高频段\n(5.0-{min(10.0, f_nyq/1000):.1f}kHz)",
    ]
    bands_def = [(0.5, f_nyq), (10.0, 1000.0), (1000.0, 3000.0), (3000.0, 5000.0), (5000.0, min(10000.0, f_nyq))]
    vals_by_ax: Dict[str, List[float]] = {}
    for ax_k in ("V", "A", "H"):
        w_sig = axis_waves.get(ax_k, axis_waves[list(axis_waves.keys())[0]])
        w_ac = w_sig - np.mean(w_sig)
        f_w = np.fft.rfftfreq(len(w_ac), d=1.0 / fs)
        X_rect = np.abs(np.fft.rfft(w_ac)) * 2.0 / len(w_ac)
        vals_by_ax[ax_k] = [
            float(np.sqrt(np.sum((X_rect[(f_w >= flo) & (f_w <= min(fhi, f_w[-1]))] ** 2) / 2.0)))
            for flo, fhi in bands_def
        ]
    x_b = np.arange(len(cats))
    bw = 0.25
    b_v = ax_b.bar(x_b - bw, vals_by_ax["V"], width=bw, color=C_BLUE, label="V轴 (垂直)")
    b_a = ax_b.bar(x_b, vals_by_ax["A"], width=bw, color=C_AMBER, label="A轴 (轴向)")
    b_h = ax_b.bar(x_b + bw, vals_by_ax["H"], width=bw, color=C_TEAL, label="H轴 (水平)")
    max_bar = max(max(v) for v in vals_by_ax.values()) if vals_by_ax else 10.0
    for bars, col in [(b_v, C_BLUE), (b_a, "#B45309"), (b_h, C_TEAL)]:
        for bar in bars:
            hv = bar.get_height()
            ax_b.text(bar.get_x() + bar.get_width() / 2.0, hv + max_bar * 0.02, f"{hv:.2f}",
                      ha="center", va="bottom", fontsize=8.2, fontweight="bold", color=col)
    ax_b.set_xticks(x_b)
    ax_b.set_xticklabels(cats, fontsize=8.8, color=C_NAVY)
    ax_b.set_ylabel("加速度有效值 RMS (m/s²)", fontsize=9.2, color=C_NAVY, fontweight="bold")
    ax_b.set_ylim(0, max_bar * 1.25)
    ax_b.grid(True, axis="y", linestyle="--", alpha=0.35)
    ax_b.legend(loc="upper center", bbox_to_anchor=(0.5, 1.14), ncol=3, frameon=False, fontsize=8.6)
    ax_b.spines["top"].set_visible(False)
    ax_b.spines["right"].set_visible(False)
    fig.tight_layout()
    p_b = out_d / "panel_B_bands.png"
    fig.savefig(p_b, dpi=200, bbox_inches="tight")
    plt.close(fig)
    paths["panel_B"] = p_b

    # 共用三轴 FFT
    wv = axis_waves["V"] - np.mean(axis_waves["V"])
    wa = axis_waves["A"] - np.mean(axis_waves["A"])
    wh = axis_waves["H"] - np.mean(axis_waves["H"])
    freqs = np.fft.rfftfreq(len(wv), d=1.0 / fs)
    win = np.hanning(len(wv))
    scale_pk = 2.0 / np.sum(win)
    Sv = np.abs(np.fft.rfft(wv * win)) * scale_pk
    Sa = np.abs(np.fft.rfft(wa * win)) * scale_pk
    Sh = np.abs(np.fft.rfft(wh * win)) * scale_pk
    m_pos = freqs >= 10.0
    Vv = np.zeros_like(Sv); Va = np.zeros_like(Sa); Vh = np.zeros_like(Sh)
    Vv[m_pos] = Sv[m_pos] / (2.0 * np.pi * freqs[m_pos]) * 1000.0
    Va[m_pos] = Sa[m_pos] / (2.0 * np.pi * freqs[m_pos]) * 1000.0
    Vh[m_pos] = Sh[m_pos] / (2.0 * np.pi * freqs[m_pos]) * 1000.0

    # ---------- 图 3 (Panel C1): 三轴低频速度谱 (10–400 Hz) ----------
    fig, ax_c1 = plt.subplots(figsize=(7.6, 3.2), dpi=200, facecolor=C_WHITE)
    m_lf = (freqs >= 10.0) & (freqs <= 400.0)
    ax_c1.plot(freqs[m_lf], Va[m_lf], color=C_AMBER, lw=1.5, label=f"A轴速度 (RMS {conclusion.triaxial_key_metrics['axis_vel_rms_mm_s'].get('A', 0):.2f} mm/s)")
    ax_c1.plot(freqs[m_lf], Vh[m_lf], color=C_TEAL, lw=1.2, alpha=0.88, label=f"H轴速度 (RMS {conclusion.triaxial_key_metrics['axis_vel_rms_mm_s'].get('H', 0):.2f} mm/s)")
    ax_c1.plot(freqs[m_lf], Vv[m_lf], color=C_BLUE, lw=1.2, alpha=0.88, label=f"V轴速度 (RMS {conclusion.triaxial_key_metrics['axis_vel_rms_mm_s'].get('V', 0):.2f} mm/s)")
    V_env = np.maximum(Va, np.maximum(Vh, Vv))
    ymax_c1 = max(float(np.max(V_env[m_lf])), 0.5) * 1.32
    ax_c1.set_xlim(10, 400)
    ax_c1.set_ylim(0, ymax_c1)
    top_lf = sorted(_find_top_peaks(freqs, V_env, 12.0, 380.0, n_top=6, min_sep_hz=12.0), key=lambda x: x[1])
    prev_tx = -999.0
    for idx_p, (amp_p, fq_p) in enumerate(top_lf):
        kb = int(np.argmin(np.abs(freqs - fq_p)))
        dom_ax = max({"A": Va[kb], "H": Vh[kb], "V": Vv[kb]}, key=lambda k: {"A": Va[kb], "H": Vh[kb], "V": Vv[kb]}[k])
        tx = fq_p if (fq_p - prev_tx >= 40.0) else prev_tx + 42.0
        tx = min(max(tx, 28.0), 374.0)
        prev_tx = tx
        yt = min(ymax_c1 * 0.87, amp_p + ymax_c1 * (0.11 if idx_p % 2 == 0 else 0.22))
        ax_c1.annotate(f"{fq_p:.1f} Hz ({dom_ax})\n{amp_p:.2f} mm/s", xy=(fq_p, amp_p), xytext=(tx, yt),
                       ha="center", va="bottom", fontsize=8.0, fontweight="bold", color=C_NAVY,
                       arrowprops=dict(arrowstyle="->", color=C_NAVY, lw=0.85))
    ax_c1.set_xlabel("频率 (Hz)", fontsize=9.0, color=C_NAVY)
    ax_c1.set_ylabel("速度单边峰值 (mm/s)", fontsize=9.0, color=C_NAVY, fontweight="bold")
    ax_c1.grid(True, linestyle="--", alpha=0.35)
    ax_c1.legend(loc="upper center", bbox_to_anchor=(0.5, 1.15), ncol=3, frameon=False, fontsize=8.2)
    ax_c1.spines["top"].set_visible(False)
    ax_c1.spines["right"].set_visible(False)
    fig.tight_layout()
    p_c1 = out_d / "panel_C1_lf_velocity.png"
    fig.savefig(p_c1, dpi=200, bbox_inches="tight")
    plt.close(fig)
    paths["panel_C1"] = p_c1

    # ---------- 图 3B (新增): 三轴低频加速度谱 (10–1000 Hz) ----------
    fig, ax_cm = plt.subplots(figsize=(7.6, 3.2), dpi=200, facecolor=C_WHITE)
    m_lfa = (freqs >= 10.0) & (freqs <= 1000.0)
    lf_info = _as_dict(pipeline_result.get("triaxial_lf_acceleration"))
    lf_pa = lf_info.get("per_axis", {})
    ax_cm.plot(freqs[m_lfa], Sa[m_lfa], color=C_AMBER, lw=1.45, label=f"A轴低频加速度 (RMS {lf_pa.get('A', {}).get('lf_acc_rms_m_s2', 0):.2f} m/s²)")
    ax_cm.plot(freqs[m_lfa], Sv[m_lfa], color=C_BLUE, lw=1.25, alpha=0.88, label=f"V轴低频加速度 (RMS {lf_pa.get('V', {}).get('lf_acc_rms_m_s2', 0):.2f} m/s²)")
    ax_cm.plot(freqs[m_lfa], Sh[m_lfa], color=C_TEAL, lw=1.15, alpha=0.85, label=f"H轴低频加速度 (RMS {lf_pa.get('H', {}).get('lf_acc_rms_m_s2', 0):.2f} m/s²)")
    S_lfa_env = np.maximum(Sa, np.maximum(Sv, Sh))
    ymax_cm = max(float(np.max(S_lfa_env[m_lfa])), 0.5) * 1.32
    ax_cm.set_xlim(10, 1000)
    ax_cm.set_ylim(0, ymax_cm)
    top_lfa = sorted(_find_top_peaks(freqs, S_lfa_env, 15.0, 980.0, n_top=6, min_sep_hz=40.0), key=lambda x: x[1])
    prev_txm = -999.0
    for idx_p, (amp_p, fq_p) in enumerate(top_lfa):
        kb = int(np.argmin(np.abs(freqs - fq_p)))
        dom_ax = max({"A": Sa[kb], "V": Sv[kb], "H": Sh[kb]}, key=lambda k: {"A": Sa[kb], "V": Sv[kb], "H": Sh[kb]}[k])
        txm = fq_p if (fq_p - prev_txm >= 100.0) else prev_txm + 105.0
        txm = min(max(txm, 60.0), 940.0)
        prev_txm = txm
        ytm = min(ymax_cm * 0.88, amp_p + ymax_cm * (0.11 if idx_p % 2 == 0 else 0.22))
        ax_cm.annotate(f"{fq_p:.1f} Hz ({dom_ax})\n{amp_p:.2f} m/s²", xy=(fq_p, amp_p), xytext=(txm, ytm),
                       ha="center", va="bottom", fontsize=7.9, fontweight="bold", color=C_NAVY,
                       arrowprops=dict(arrowstyle="->", color=C_NAVY, lw=0.85))
    ax_cm.set_xlabel("频率 (Hz)", fontsize=9.0, color=C_NAVY)
    ax_cm.set_ylabel("单边峰值 (m/s²)", fontsize=9.0, color=C_NAVY, fontweight="bold")
    ax_cm.grid(True, linestyle="--", alpha=0.35)
    ax_cm.legend(loc="upper center", bbox_to_anchor=(0.5, 1.15), ncol=3, frameon=False, fontsize=8.0)
    ax_cm.spines["top"].set_visible(False)
    ax_cm.spines["right"].set_visible(False)
    fig.tight_layout()
    p_clfa = out_d / "panel_C_lf_accel.png"
    fig.savefig(p_clfa, dpi=200, bbox_inches="tight")
    plt.close(fig)
    paths["panel_C_lf_accel"] = p_clfa

    # ---------- 图 4 (Panel C2): 三轴高频加速度谱 (1000–5500 Hz) ----------
    fig, ax_c2 = plt.subplots(figsize=(7.6, 3.2), dpi=200, facecolor=C_WHITE)
    m_hf = (freqs >= 1000.0) & (freqs <= 5500.0)
    ax_c2.plot(freqs[m_hf], Sa[m_hf], color=C_AMBER, lw=1.35, alpha=0.92, label="A轴高频加速度谱")
    ax_c2.plot(freqs[m_hf], Sv[m_hf], color=C_BLUE, lw=1.25, alpha=0.88, label="V轴高频加速度谱")
    ax_c2.plot(freqs[m_hf], Sh[m_hf], color=C_TEAL, lw=1.15, alpha=0.82, label="H轴高频加速度谱")
    S_env = np.maximum(Sv, np.maximum(Sa, Sh))
    ymax_c2 = max(float(np.max(S_env[m_hf])), 1.0) * 1.32
    ax_c2.set_xlim(1000, 5500)
    ax_c2.set_ylim(0, ymax_c2)
    top_hf = sorted(_find_top_peaks(freqs, S_env, 1050.0, 5400.0, n_top=6, min_sep_hz=180.0), key=lambda x: x[1])
    prev_tx2 = -999.0
    for idx_p, (amp_p, fq_p) in enumerate(top_hf):
        kb = int(np.argmin(np.abs(freqs - fq_p)))
        dom_ax = max({"V": Sv[kb], "A": Sa[kb], "H": Sh[kb]}, key=lambda k: {"V": Sv[kb], "A": Sa[kb], "H": Sh[kb]}[k])
        tx2 = fq_p if (fq_p - prev_tx2 >= 420.0) else prev_tx2 + 440.0
        tx2 = min(max(tx2, 1220.0), 5250.0)
        prev_tx2 = tx2
        yt = min(ymax_c2 * 0.88, amp_p + ymax_c2 * (0.12 if idx_p % 2 == 0 else 0.24))
        ax_c2.annotate(f"{fq_p:.0f} Hz ({dom_ax})\n{amp_p:.2f} m/s²", xy=(fq_p, amp_p), xytext=(tx2, yt),
                       ha="center", va="bottom", fontsize=8.0, fontweight="bold", color=C_NAVY,
                       arrowprops=dict(arrowstyle="->", color=C_NAVY, lw=0.85))
    ax_c2.set_xlabel("频率 (Hz)", fontsize=9.0, color=C_NAVY)
    ax_c2.set_ylabel("单边峰值 (m/s²)", fontsize=9.0, color=C_NAVY, fontweight="bold")
    ax_c2.grid(True, linestyle="--", alpha=0.35)
    ax_c2.legend(loc="upper center", bbox_to_anchor=(0.5, 1.15), ncol=3, frameon=False, fontsize=8.2)
    ax_c2.spines["top"].set_visible(False)
    ax_c2.spines["right"].set_visible(False)
    fig.tight_layout()
    p_c2 = out_d / "panel_C2_hf_accel.png"
    fig.savefig(p_c2, dpi=200, bbox_inches="tight")
    plt.close(fig)
    paths["panel_C2"] = p_c2

    return paths


def _set_run_font(run, size_pt: float, bold: bool = False, color: RGBColor = W_TEXT, font_name: str = HEX_FONT):
    run.font.name = font_name
    run.font.size = Pt(size_pt)
    run.font.bold = bold
    run.font.color.rgb = color
    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    rFonts.set(qn("w:eastAsia"), font_name)
    rFonts.set(qn("w:ascii"), font_name)
    rFonts.set(qn("w:hAnsi"), font_name)


def _shade_cell(cell, hex_color: str):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    tcPr.append(shd)


def _set_cell_margins(cell, top=80, bottom=80, left=110, right=110):
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for edge, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{edge}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def _set_table_borders(table, color: str = HEX_BORDER, sz: str = "4"):
    tblPr = table._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:bottom w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:insideH w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:left w:val="none"/><w:right w:val="none"/><w:insideV w:val="none"/>'
        f'</w:tblBorders>'
    )
    tblPr.append(borders)


def _set_row_cant_split(row):
    trPr = row._tr.get_or_add_trPr()
    trPr.append(OxmlElement("w:cantSplit"))


def _set_row_header(row):
    trPr = row._tr.get_or_add_trPr()
    trPr.append(OxmlElement("w:tblHeader"))


def _add_spacer(doc: Document, after_pt: float = 6.0):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(after_pt)


def _add_heading_1(doc: Document, text: str):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(14)
    p.paragraph_format.space_after = Pt(5)
    p.paragraph_format.keep_with_next = True
    pPr = p._p.get_or_add_pPr()
    pBdr = parse_xml(f'<w:pBdr {nsdecls("w")}><w:bottom w:val="single" w:sz="8" w:space="3" w:color="{HEX_NAVY}"/></w:pBdr>')
    pPr.append(pBdr)
    r = p.add_run(text)
    _set_run_font(r, 14.5, bold=True, color=W_NAVY)
    return p


def _add_body(doc: Document, text: str, bold_prefix: Optional[str] = None, space_after: float = 6.0):
    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = 1.15
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(space_after)
    if bold_prefix:
        r0 = p.add_run(bold_prefix)
        _set_run_font(r0, 11.0, bold=True, color=W_NAVY)
    r1 = p.add_run(text)
    _set_run_font(r1, 11.0, bold=False, color=W_TEXT)
    return p


def _add_styled_table(doc: Document, headers: List[str], rows: List[List[str]], col_widths_in: List[float],
                      *, compact=False, keep_together=False, bold_first_column=True):
    tbl = doc.add_table(rows=1 + len(rows), cols=len(headers))
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = False
    for column, width in zip(tbl.columns, col_widths_in):
        column.width = Inches(width)
    _set_table_borders(tbl)

    # Header row
    hdr_row = tbl.rows[0]
    _set_row_header(hdr_row)
    _set_row_cant_split(hdr_row)
    for c_idx, h_text in enumerate(headers):
        cell = hdr_row.cells[c_idx]
        cell.width = Inches(col_widths_in[c_idx])
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        _shade_cell(cell, HEX_NAVY)
        _set_cell_margins(cell, top=50 if compact else 90, bottom=50 if compact else 90, left=100, right=100)
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.keep_with_next = bool(rows)
        r = p.add_run(h_text)
        _set_run_font(r, 10.0, bold=True, color=W_WHITE)

    # Data rows
    for r_idx, r_vals in enumerate(rows):
        row = tbl.rows[r_idx + 1]
        _set_row_cant_split(row)
        bg_hex = HEX_ALT if (r_idx % 2 == 1) else "FFFFFF"
        for c_idx, val in enumerate(r_vals):
            cell = row.cells[c_idx]
            cell.width = Inches(col_widths_in[c_idx])
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            _shade_cell(cell, bg_hex)
            _set_cell_margins(cell, top=40 if compact else 75, bottom=40 if compact else 75, left=100, right=100)
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.03 if compact else 1.12
            r = p.add_run(str(val))
            label = c_idx == 0 and bold_first_column
            _set_run_font(r, 10.0, bold=label, color=W_NAVY if label else W_TEXT)

    if not compact:
        _add_spacer(doc, 6.0)
    if keep_together:
        for row in tbl.rows[:-1]:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    paragraph.paragraph_format.keep_with_next = True
    return tbl


def _tighten_executive_text(doc):
    """Keep 10–11 pt CJK body text and table values on a consistent line grid."""
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    paragraph.paragraph_format.line_spacing = Pt(14)
    for paragraph in doc.paragraphs:
        if paragraph.text and paragraph.runs and paragraph.runs[-1].font.size == Pt(11):
            paragraph.paragraph_format.line_spacing = Pt(16)
    for paragraph in doc.element.body.iter(qn("w:p")):
        properties = paragraph.get_or_add_pPr()
        snap = OxmlElement("w:snapToGrid")
        snap.set(qn("w:val"), "0")
        properties.insert_element_before(snap, "w:spacing", "w:ind", "w:jc")


def _apply_word_fonts(doc, clean_text=None):
    word_font = get_word_font_name()
    parts = [doc.element, *(element for section in doc.sections
                            for element in (section.header._element, section.footer._element))]
    for part in parts:
        for run in part.iter(qn("w:r")):
            if clean_text:
                for span in run.iter(qn("w:t")):
                    span.text = clean_text(span.text)
            fonts = run.get_or_add_rPr().get_or_add_rFonts()
            for attr in ("eastAsia", "ascii", "hAnsi"):
                fonts.set(qn(f"w:{attr}"), word_font)


def _add_maintenance_groups(doc, rows, shutdown_notice, *, bold_actions=True):
    from itertools import groupby

    display, headings = [], []
    for stage, group in groupby(rows, key=lambda row: row[0]):
        headings.append(len(display) + 1)
        display.append([stage])
        if stage == "计划停机维保措施" and shutdown_notice:
            display.append([shutdown_notice])
        display.extend([action] for _, action in group)
    table = _add_styled_table(doc, ["维保阶段及措施"], display, [6.25], compact=True, bold_first_column=bold_actions)
    for position in headings:
        cell = table.rows[position].cells[0]
        _shade_cell(cell, "E6EDF3")
        paragraph = cell.paragraphs[0]
        paragraph.paragraph_format.keep_with_next = True
        paragraph.runs[0].bold = True


def _add_callout_box(doc: Document, title: str, lines: List[str], bg_hex: str = HEX_CALLOUT_BG, border_hex: str = "2563EB"):
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = False
    row = tbl.rows[0]
    _set_row_cant_split(row)
    cell = row.cells[0]
    cell.width = Inches(6.5)
    _shade_cell(cell, bg_hex)
    _set_cell_margins(cell, top=100, bottom=100, left=140, right=120)
    tcPr = cell._tc.get_or_add_tcPr()
    borders = parse_xml(
        f'<w:tcBorders {nsdecls("w")}>'
        f'<w:left w:val="single" w:sz="24" w:space="0" w:color="{border_hex}"/>'
        f'<w:top w:val="single" w:sz="4" w:space="0" w:color="{HEX_BORDER}"/>'
        f'<w:right w:val="single" w:sz="4" w:space="0" w:color="{HEX_BORDER}"/>'
        f'<w:bottom w:val="single" w:sz="4" w:space="0" w:color="{HEX_BORDER}"/>'
        f'</w:tcBorders>'
    )
    tcPr.append(borders)

    p0 = cell.paragraphs[0]
    p0.paragraph_format.space_before = Pt(0)
    p0.paragraph_format.space_after = Pt(4)
    r0 = p0.add_run(title)
    _set_run_font(r0, 10.5, bold=True, color=W_NAVY)

    for idx, ln in enumerate(lines):
        p = cell.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(2 if idx < len(lines) - 1 else 0)
        p.paragraph_format.line_spacing = 1.15
        r = p.add_run(ln)
        _set_run_font(r, 10.5, bold=False, color=W_TEXT)

    _add_spacer(doc, 6.0)


def _add_figure(doc: Document, img_path: Path, caption: str, width_in: float = 6.3, *, keep_with_table=False):
    p_img = doc.add_paragraph()
    p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_img.paragraph_format.space_before = Pt(4)
    p_img.paragraph_format.space_after = Pt(3)
    p_img.paragraph_format.keep_with_next = bool(caption) or keep_with_table
    p_img.add_run().add_picture(str(img_path), width=Inches(width_in))

    if not caption:
        return
    p_cap = doc.add_paragraph()
    p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_cap.paragraph_format.space_before = Pt(0)
    p_cap.paragraph_format.space_after = Pt(8)
    r = p_cap.add_run(caption)
    _set_run_font(r, 9.5, bold=False, color=W_MUTED)


def _add_header_footer(doc: Document, header_text: str):
    for sec in doc.sections:
        sec.header.is_linked_to_previous = False
        sec.footer.is_linked_to_previous = False
        hp = sec.header.paragraphs[0]
        hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        hr = hp.add_run(header_text)
        _set_run_font(hr, 9.5, bold=False, color=W_MUTED)

        fp = sec.footer.paragraphs[0]
        fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r1 = fp.add_run("第 ")
        _set_run_font(r1, 9.5, color=W_MUTED)
        fld1 = parse_xml(f'<w:fldSimple {nsdecls("w")} w:instr="PAGE"/>')
        fp._p.append(fld1)
        r2 = fp.add_run(" 页 / 共 ")
        _set_run_font(r2, 9.5, color=W_MUTED)
        fld2 = parse_xml(f'<w:fldSimple {nsdecls("w")} w:instr="NUMPAGES"/>')
        fp._p.append(fld2)
        r3 = fp.add_run(" 页")
        _set_run_font(r3, 9.5, color=W_MUTED)


def export_editable_word_report(
    pipeline_result: Dict[str, Any],
    axis_sources: Dict[str, Union[str, Path, Sequence[str]]],
    output_docx_path: Union[str, Path],
    *,
    snapshot_source: Optional[Union[str, Path, Sequence[SnapshotPoint]]] = None,
    asset_id: Optional[str] = None,
    equipment_display_name: Optional[str] = None,
    point_name: Optional[str] = None,
    overview_figure_path: Optional[Union[str, Path]] = None,
    panels_dir: Optional[Union[str, Path]] = None,
    prebuilt_conclusion: Optional[ConciseDiagnosisConclusion] = None,
    chart_options: Optional[Dict[str, Any]] = None,
    panel_paths: Optional[Dict[str, Path]] = None,
    report_mode: Optional[str] = None,
) -> Path:
    """
    一键生成与诊断大图内容同步、全元素可编辑的 Microsoft Word (.docx) 诊断与维保报告。
    """
    out_docx = Path(output_docx_path)
    out_docx.parent.mkdir(parents=True, exist_ok=True)
    sub_dir = Path(panels_dir) if panels_dir else (out_docx.parent / f"{out_docx.stem}_panels")

    if pipeline_result.get("input_mode") or chart_options is not None or prebuilt_conclusion is not None:
        from engine_versions import VISUAL_ENGINES, PHYSICAL_EVIDENCE_ENGINES
        from workbench_report import panel_entries, readable_text, report_mode_for, report_sections
        mode = report_mode_for(pipeline_result, report_mode)
        executive = mode == "executive"
        revised = pipeline_result.get("engine_version") in PHYSICAL_EVIDENCE_ENGINES
        current = pipeline_result.get("engine_version") in VISUAL_ENGINES
        compact_layout = revised and executive
        conclusion = prebuilt_conclusion or build_concise_conclusion_report(
            pipeline_result, asset_id=asset_id, equipment_display_name=equipment_display_name, point_name=point_name,
        )
        if panel_paths is None:
            panel_paths = export_standalone_panel_charts(
                pipeline_result, axis_sources, snapshot_source, sub_dir, conclusion, chart_options or {},
            )
        doc = Document()
        for section in doc.sections:
            section.top_margin = Inches(.8)
            section.bottom_margin = Inches(.8)
            section.left_margin = Inches(1)
            section.right_margin = Inches(1)
        _add_header_footer(doc, f"CMS-agent V{pipeline_result.get('engine_version', '3.6')}  故障诊断工作台")
        doc.add_heading("设备故障诊断与维保报告", 0)
        doc.core_properties.title = f"{conclusion.equipment_name} · {conclusion.point_name} · 诊断报告"
        sections = report_sections(conclusion, pipeline_result, mode)
        entries = list(panel_entries(panel_paths, chart_options, mode, pipeline_result))
        for index, (title, lines, headers, rows) in enumerate(sections):
            if index == (2 if executive else 1) and entries:
                from PIL import Image
                for figure_no, (key, path, caption, note) in enumerate(entries, 1):
                    heading = _add_heading_1(doc, f"图 {figure_no}　{caption}")
                    full_width = current and key in {"panel_H_orders", "panel_G_modulation", "panel_E_envelope", "panel_A"}
                    start_page = not compact_layout or figure_no == 1
                    if current and executive:
                        start_page = figure_no == 1 or key == "panel_A"
                    heading.paragraph_format.page_break_before = start_page
                    evidence = pipeline_result.get("chart_review", {}).get(key, {})
                    capture = evidence.get("capture", []) if current and key == "panel_A" else []
                    if evidence.get("reading"):
                        reading = readable_text(evidence["reading"])
                        p = _add_body(doc, reading[:175] if executive and not revised else reading,
                                      space_after=3 if compact_layout else 6)
                        if compact_layout or full_width:
                            p.paragraph_format.keep_with_next = True
                    if full_width:
                        width = 6.5
                    else:
                        with Image.open(path) as image:
                            if compact_layout:
                                cap = {"panel_G_modulation": 1.75, "panel_E_envelope": 2.4}.get(key, 2.65)
                            else:
                                cap = 4.1 if executive else 4.65
                            width = min(6.25, cap * image.width / image.height)
                    # The annotated sidebands and the matching numeric caption already show these values.
                    show_table = not compact_layout or key != "panel_G_modulation"
                    _add_figure(doc, path, "" if compact_layout or full_width else f"图 {figure_no}　{conclusion.point_name} · {caption}",
                                width_in=width, keep_with_table=bool(capture) or
                                ((compact_layout or full_width) and show_table and bool(evidence.get("rows"))))
                    columns = evidence.get("headers", [])
                    if columns and show_table:
                        chart_rows = evidence["rows"]
                        if executive and not revised:
                            chart_rows = [[readable_text(cell)[:36] for cell in row] for row in chart_rows[:4]]
                        if chart_rows:
                            widths = ([.52, 1.33, 1.15, 3.25] if compact_layout and key == "panel_H_orders"
                                      else [6.25 / len(columns)] * len(columns))
                            table = _add_styled_table(doc, columns, chart_rows, widths, compact=executive or full_width,
                                                      keep_together=compact_layout or full_width)
                            if capture:
                                for cell in table.rows[-1].cells:
                                    for p in cell.paragraphs:
                                        p.paragraph_format.keep_with_next = True
                    if capture:
                        p = _add_body(doc, "\n".join(map(readable_text, capture)), bold_prefix="抓拍与趋势峰值　", space_after=3)
                        p.paragraph_format.keep_together = True
                    if note:
                        _add_body(doc, "审核批注　" + (note[:150] if executive and not revised else note))
                if not compact_layout:
                    detail_heading = _add_heading_1(doc, "详细诊断记录")
                    detail_heading.paragraph_format.page_break_before = True
            heading = _add_heading_1(doc, title)
            if executive:
                heading.paragraph_format.space_before = Pt(8)
                heading.paragraph_format.space_after = Pt(4)
            if executive and pipeline_result.get("engine_version")=="4.4" and title=="候选机理与证据" and entries:
                heading.paragraph_format.page_break_before=True
            if executive and title == "分级维保建议" and entries and not current:
                heading.paragraph_format.page_break_before = True
            if compact_layout and title == "分级维保建议" and rows:
                _add_maintenance_groups(doc, rows, next(iter(lines), ""), bold_actions=not current)
                continue
            for n, line in enumerate(lines):
                if index == 0 and n == 0:
                    _add_callout_box(doc, "现场处置建议", [line], bg_hex="F2F6F8", border_hex="265C70")
                else:
                    _add_body(doc, line)
            if headers:
                widths = [6.25 / len(headers)] * len(headers)
                if title == "分级维保建议" and executive:
                    widths = [1.32, 4.93]
                elif title == "分级维保建议":
                    widths = [1.50, .5, 4.25]
                elif title == "诊断结论与处置":
                    widths = [1.1, 5.15]
                elif title == "候选机理与证据":
                    widths = [.46, 1.74, .82, 3.23] if compact_layout else [2.05, 1.15, 3.05]
                elif title == "波形指标与规则证据" and len(headers) > 1:
                    widths = [2.4] + [3.85 / (len(headers) - 1)] * (len(headers) - 1)
                _add_styled_table(doc, headers, rows, widths, compact=executive,
                                  bold_first_column=not (current and title == "分级维保建议"),
                                  keep_together=current and title == "人工复核签注")
        if current and executive:
            _tighten_executive_text(doc)
        # 固定 Word 的东亚字体，继续允许本机 Office 的中文字体回退。
        _apply_word_fonts(doc, clean_text=readable_text)
        doc.save(out_docx)
        return out_docx

    conclusion = build_concise_conclusion_report(
        pipeline_result,
        asset_id=asset_id,
        equipment_display_name=equipment_display_name,
        point_name=point_name,
        chart_path=overview_figure_path,
    )
    panel_paths = export_standalone_panel_charts(
        pipeline_result, axis_sources, snapshot_source, sub_dir, conclusion
    )

    snt = _as_dict(pipeline_result.get("snapshot_sentinel"))
    aln = _as_dict(pipeline_result.get("waveform_snapshot_alignment"))
    jnt = _as_dict(pipeline_result.get("multiband_joint_rules"))
    l2b = _as_dict(pipeline_result.get("layer2_blind_bearing_screening"))
    hyp = _as_dict(pipeline_result.get("fault_hypothesis_inference"))

    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Inches(0.9)
        sec.bottom_margin = Inches(0.9)
        sec.left_margin = Inches(1.0)
        sec.right_margin = Inches(1.0)

    _add_header_footer(doc, f"{conclusion.asset_id}（{conclusion.equipment_name}）设备在线监测诊断报告")

    # 顶部标题区
    p_title = doc.add_paragraph()
    p_title.paragraph_format.space_before = Pt(0)
    p_title.paragraph_format.space_after = Pt(4)
    rt = p_title.add_run(f"{conclusion.asset_id} {conclusion.equipment_name} 在线监测诊断与维保报告")
    _set_run_font(rt, 18.0, bold=True, color=W_NAVY)

    p_sub = doc.add_paragraph()
    p_sub.paragraph_format.space_before = Pt(0)
    p_sub.paragraph_format.space_after = Pt(10)
    rs = p_sub.add_run(
        f"监测测点：{conclusion.point_name}  ｜  设备族：{conclusion.equipment_family}  ｜  "
        f"采样率：{conclusion.triaxial_key_metrics.get('fs_hz', 0):.1f} Hz"
    )
    _set_run_font(rs, 10.5, bold=False, color=W_MUTED)

    # 核心诊断结论摘要框（v3.5：引用统一诊断对象，跨窗分离、无伪百分比、审慎轴承与运行表述）
    ud = conclusion.unified_diagnosis
    callout_lines = [
        f"状态定级：{ud.get('severity_label', '—')}",
        f"排序原则：{ud.get('probability_policy_note', '')}",
    ]
    for c in ud.get("top_candidates", []):
        ev0 = c["measured_evidence"][0] if c.get("measured_evidence") else ""
        callout_lines.append(f"排查顺位 #{c['rank']}【{c['tier_short_zh']}】：{c['hypothesis_name_zh']} —— {ev0}")
    for st in ud.get("analysis_steps", []):
        callout_lines.append(st)
    inc_diag = snt.get("inclination_diagnosis", {})
    if inc_diag.get("has_inclination_data"):
        inc_alerts = [
            f"{ax}轴 Δ={info.get('span_deg', 0):.2f}°"
            for ax, info in inc_diag.get("axes", {}).items()
            if info.get("span_deg", 0) >= 0.5
        ]
        if inc_alerts:
            callout_lines.append(f"姿态告警：三轴倾角跳变（{' / '.join(inc_alerts)} ≥ 0.50°），疑似传感器磁座松动或现场重装移位。")
    _add_callout_box(doc, "核心诊断结论与工况摘要（可直接编辑修改）", callout_lines)

    # 一、设备与工况趋势分析
    _add_heading_1(doc, "一、10 分钟温振趋势与工况状态分析")
    if snt and snt.get("valid_snapshots", 0) > 0:
        ss = snt.get("steady_summary", {})
        st_counts = snt.get("state_counts", {})
        st_desc = "，".join(f"{STATE_STYLE_MAP.get(k, ('', 0, k))[2]} {v} 点" for k, v in st_counts.items())
        t_env = snt.get("ambient_temp_c")
        n_rise = ss.get("net_temp_rise_c")
        if t_env is not None and n_rise is not None:
            temp_clause = f"停机标定环境温度 T_env = {t_env}°C，热平衡稳态温度中位 {ss.get('temp_p50_c', '—')}°C（净温升 +{n_rise}°C"
        else:
            temp_clause = f"本次连续运行窗口未观测到停机环境温基线，热平衡稳态温度中位 {ss.get('temp_p50_c', '—')}°C（区间 {ss.get('temp_p50_c', '—')}~{ss.get('temp_p90_c', '—')}°C"
        _add_body(
            doc,
            f"本次共解析 {snt.get('total_snapshots')} 条 10 分钟离散快照（全部有效），状态切分结果：{st_desc}。"
            f"{temp_clause}，温振象限判定：{snt.get('quadrant_label_zh', '—')}）。"
        )
        if "panel_A" in panel_paths:
            _add_figure(doc, panel_paths["panel_A"], "图 1  10 分钟温振趋势状态切分与 32K 波形抓拍时刻时空锚定（独立可调图）")
    else:
        _add_body(doc, "本次分析未接入有效 10 分钟温振趋势数据。")

    # 二、三轴实测数值速览与分频段能量
    _add_heading_1(doc, "二、三轴（V / A / H）实测振动特征与盲轴承峭度门控")
    acc_map = conclusion.triaxial_key_metrics.get("axis_acc_rms_m_s2", {})
    vel_map = conclusion.triaxial_key_metrics.get("axis_vel_rms_mm_s", {})
    sel_kurt = conclusion.triaxial_key_metrics.get("selected_band_kurtosis")
    steady_ra = conclusion.triaxial_key_metrics.get("steady_direction_ratio_a")

    metric_rows = [
        [
            "全频加速度 RMS (m/s²)",
            f"{acc_map.get('V', 0):.2f}",
            f"{acc_map.get('A', 0):.2f}",
            f"{acc_map.get('H', 0):.2f}",
            "V/A 轴中高频 (1–5 kHz) 占主要加速度能量",
        ],
        [
            "10–1000 Hz 速度 RMS (mm/s)",
            f"{vel_map.get('V', 0):.3f}",
            f"{vel_map.get('A', 0):.3f}",
            f"{vel_map.get('H', 0):.3f}",
            "三轴速度均处于优良区，A 轴相对偏高",
        ],
        [
            "10–1000 Hz 低频加速度 RMS (m/s²)",
            f"{_as_dict(pipeline_result.get('triaxial_lf_acceleration')).get('per_axis', {}).get('V', {}).get('lf_acc_rms_m_s2', 0):.2f}",
            f"{_as_dict(pipeline_result.get('triaxial_lf_acceleration')).get('per_axis', {}).get('A', {}).get('lf_acc_rms_m_s2', 0):.2f}",
            f"{_as_dict(pipeline_result.get('triaxial_lf_acceleration')).get('per_axis', {}).get('H', {}).get('lf_acc_rms_m_s2', 0):.2f}",
            _as_dict(pipeline_result.get('triaxial_lf_acceleration')).get('summary_text', '—'),
        ],
        [
            "三轴方向比",
            f"V/H={conclusion.triaxial_key_metrics.get('waveform_direction_ratio_vh') or 0:.3f}",
            f"波形 A/径={conclusion.triaxial_key_metrics.get('waveform_direction_ratio_a') or 0:.3f}",
            f"稳态 A/径={steady_ra or 0:.3f}",
            "轴向占比 ≥ 0.65，提示关注对中或传感器姿态",
        ],
        [
            "峭度与盲轴承门控",
            f"全频 {jnt.get('overall_kurtosis', 0):.2f}",
            f"带内 {sel_kurt if sel_kurt is not None else 0:.2f}",
            f"CF={l2b.get('crest_factor', 0):.2f}",
            str(l2b.get("status", "—")),
        ],
    ]
    _add_styled_table(
        doc,
        headers=["指标项", "V 轴（垂直）", "A 轴（轴向）", "H 轴（水平）", "工程物理指向"],
        rows=metric_rows,
        col_widths_in=[1.55, 0.90, 1.00, 0.95, 2.10],
    )
    if "panel_B" in panel_paths:
        _add_figure(doc, panel_paths["panel_B"], "图 2  三轴 (V/A/H) 分频段加速度有效值 RMS 分布对比（独立可调图）")

    # 三、低频与高频频谱特征
    _add_heading_1(doc, "三、三轴低频速度谱、低频加速度谱与高频加速度谱分析")
    _add_body(
        doc,
        "低频机械速度谱（10–400 Hz）反映转频 1X、叶片通过频率（BPF）及邻机低频串振特征；"
        "高频加速度谱（1000–5500 Hz）反映电机电磁/齿槽调制边带与结构共振能量分布。两张频谱图均独立嵌入，可在 Word 中按需缩放或替换。"
    )
    if "panel_C1" in panel_paths:
        _add_figure(doc, panel_paths["panel_C1"], "图 3  三轴低频机械速度频谱（10–400 Hz）与实测主导峰标注")
    if "panel_C_lf_accel" in panel_paths:
        lf_sum = _as_dict(pipeline_result.get("triaxial_lf_acceleration")).get("summary_text", "")
        if lf_sum:
            _add_body(doc, lf_sum, bold_prefix="三轴低频加速度（10–1000 Hz）定量分析：")
        _add_figure(doc, panel_paths["panel_C_lf_accel"], "图 4  三轴低频加速度频谱（10–1000 Hz）与实测主导峰标注")
    if "panel_C2" in panel_paths:
        _add_figure(doc, panel_paths["panel_C2"], "图 5  三轴高频加速度频谱（1000–5500 Hz）与实测共振/边带峰标注")

    # 四、现场可执行维保建议（通俗直白版）与详细规程
    _add_heading_1(doc, "四、现场可执行维保建议（通俗直白版）")
    _add_callout_box(
        doc,
        "普通操作/巡检人员可直接照做的处置步骤",
        conclusion.plain_maintenance_lines,
        bg_hex="F5F3FF", border_hex="6D28D9",
    )
    _add_heading_1(doc, "五、附：专业级维保规程参考明细")
    if conclusion.ranked_possibilities:
        for p in conclusion.ranked_possibilities:
            maint_rows = [
                ["可能性等级与假设", f"#{p['rank']}【{p['tier_label_zh']}】{p['hypothesis_name_zh']} ({p['hypothesis_id']})"],
                ["触发规则与依据", f"命中 {', '.join(p['matched_rules'])}；" + "；".join(p["measured_evidence"])],
                ["关联维保规程与时效", f"{p['maintenance_id']} ｜ 建议响应时效：{p['recommended_urgency']}"],
                ["不停机在线复核", "\n".join(f"{i}. {a}" for i, a in enumerate(p["online_inspection_actions"], 1))],
                ["计划停机维保措施", "\n".join(f"{i}. {a}" for i, a in enumerate(p["scheduled_maintenance_actions"], 1))],
                ["推荐备件与工具", "、".join(p["spare_parts_and_tools"])],
                ["复测验收标准", p["acceptance_criteria"]],
                ["防过度维修红线", p["safety_and_redlines"]],
            ]
            _add_styled_table(
                doc,
                headers=["维保处置维度", "具体内容与执行标准（支持现场按需修订）"],
                rows=maint_rows,
                col_widths_in=[1.65, 4.85],
            )
    else:
        _add_body(doc, "当前实测数据未触发高优先级故障假设，建议维持常规在线监测与周期点检。")

    # 五、待补证台账与现场复核记录表
    _add_heading_1(doc, "六、待补证台账与现场复核记录表")
    if conclusion.auto_cleared_supplements:
        _add_body(doc, "；".join(conclusion.auto_cleared_supplements), bold_prefix="已自动消项（无需重复采集）：")

    sup_rows = [
        [sp.get("item_key", ""), sp.get("description", ""), ""]
        for sp in conclusion.supplement_checklist
    ]
    if sup_rows:
        _add_styled_table(
            doc,
            headers=["补证编码", "待现场核实/补齐内容", "现场复核记录与签字"],
            rows=sup_rows,
            col_widths_in=[1.85, 3.15, 1.50],
        )

    # 可选附图：四宫格总览大图（放在末尾作为一页速览备份）
    if overview_figure_path and Path(overview_figure_path).exists():
        _add_heading_1(doc, "附录：四宫格综合诊断总览图")
        _add_figure(doc, Path(overview_figure_path), "附图  四宫格综合诊断与维保联动总览大图", width_in=6.4)

    doc.save(out_docx)
    return out_docx
