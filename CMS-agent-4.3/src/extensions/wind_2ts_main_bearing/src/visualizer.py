"""Specialized Diagnostic Visualizer for 8-Channel 2TS Wind Main Bearings."""

from __future__ import annotations

from collections import defaultdict
import os
from typing import Any, Dict
import matplotlib
matplotlib.use("Agg")
import matplotlib.font_manager as fm
import matplotlib.pyplot as plt
import numpy as np

from font_theme import configure_cms_report_theme


def _configure_fonts() -> None:
    configure_cms_report_theme()
    installed = {f.name for f in fm.fontManager.ttflist}
    candidates = [
        "Noto Sans CJK SC",
        "Noto Sans CJK JP",
        "PingFang SC",
        "Microsoft YaHei",
        "SimHei",
        "WenQuanYi Zen Hei",
        "Droid Sans Fallback",
        "DejaVu Sans",
    ]
    chosen = [name for name in candidates if name in installed]
    if "DejaVu Sans" not in chosen:
        chosen.append("DejaVu Sans")
    plt.rcParams["font.sans-serif"] = chosen
    plt.rcParams["axes.unicode_minus"] = False


def render_2ts_diagnostic_charts(
    result_dict: Dict[str, Any],
    output_dir: str,
) -> Dict[str, str]:
    """Render core visual charts from a serialized DiagnosisResult dictionary."""
    _configure_fonts()
    os.makedirs(output_dir, exist_ok=True)
    ve = result_dict["visual_evidence"]
    paths: Dict[str, str] = {}

    # Plot each actual measurement position from the migrated topology.
    per_ch = ve.get("per_channel_hf_rms", {})
    grouped = defaultdict(list)
    for row in ve.get("channel_topology", []):
        if row["channel_id"] in per_ch:
            grouped[row["bearing_id"]].append(row)
    if grouped:
        fig, axes = plt.subplots(1, len(grouped), figsize=(8.8, 3.65), dpi=150,
                                 subplot_kw={"projection": "polar"}, squeeze=False)
        vmax = max(per_ch.values()) or 1.0
        for ax, (bearing, rows) in zip(axes[0], grouped.items()):
            ax.set_theta_zero_location("N")
            ax.set_theta_direction(-1)
            ax.set_thetagrids([0, 90, 180, 270], labels=["12 点", "3 点", "6 点", "9 点"])
            ax.set(ylim=(0, 1.65), yticks=[])
            ax.set_title(result_dict["kinematics"].get(bearing, {}).get("label", bearing), y=1.15, pad=2, fontsize=11)
            for row in rows:
                ch = row["channel_id"]
                angle = row["clock_pos"] % 12 * np.pi / 6
                radius = .64 if row["direction"] == "axial" else 1.14
                marker = "D" if row["direction"] == "axial" else "o"
                color = "#c35442" if row["is_load_zone"] else "#28688f"
                ax.scatter(angle, radius, s=35 + 220 * per_ch[ch] / vmax, marker=marker, c=color, alpha=.86)
                ax.annotate(f"{ch}  {per_ch[ch]:.3f}", (angle, radius), textcoords="offset points",
                            xytext=(9, -6 if marker == "D" else 5), ha="left", fontsize=7.6)
            ax.grid(alpha=.22)
        fig.suptitle("同步通道空间分布 · 带内加速度 RMS (m/s²)", y=.977, fontsize=12, fontweight="bold")
        fig.text(.5, .033, "橙色为承载区　菱形为轴向　面积随 RMS 增大", ha="center", fontsize=8)
        fig.subplots_adjust(left=.09, right=.91, bottom=.13, top=.74, wspace=.28)
        p1 = os.path.join(output_dir, "fig1_8ch_spatial_localization.png")
        fig.savefig(p1)
        plt.close(fig)
        paths["spatial_localization"] = p1

    # Chart 2: Angular Squared Envelope Order Spectrum + CSC Coherence
    orders = np.asarray(ve.get("dominant_orders", []), dtype=float)
    env_amp = np.asarray(ve.get("dominant_env_amp", []), dtype=float)
    csc = np.asarray(ve.get("dominant_csc", []), dtype=float)
    if len(orders) > 0:
        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(9.0, 5.2), dpi=150, sharex=True)
        band = ve.get("adaptive_hf_band_hz", [0, 0])
        dom_ch = ve.get("dominant_channel", "")
        ax1.plot(orders, env_amp, color="#1F4E79", linewidth=0.9)
        ax1.set_title(
            f"图 2  {dom_ch} 角域包络阶次谱与循环相干（带通 {band[0]:.0f}–{band[1]:.0f} Hz）",
            fontsize=10.5,
            fontweight="bold",
        )
        ax1.set_ylabel("包络阶次幅值")
        ax1.grid(True, linestyle="--", alpha=0.3)

        ax2.plot(orders, csc, color="#C0392B", linewidth=0.9)
        ax2.set_ylabel("CSC 相干度")
        ax2.set_xlabel("主轴阶次 (X)")
        ax2.set_ylim(0, 1.05)
        ax2.grid(True, linestyle="--", alpha=0.3)

        theo: Dict[str, float] = ve.get("theoretical_orders", {})
        marker_styles = {"2xBSF": ("#D9534F", "--"), "BPFO": ("#2E7D32", ":"), "BPFI": ("#8E44AD", ":")}
        for name, (col, ls) in marker_styles.items():
            if name in theo and theo[name]:
                for ax in (ax1, ax2):
                    ax.axvline(
                        theo[name],
                        color=col,
                        linestyle=ls,
                        linewidth=1.0,
                        alpha=0.85,
                        label=f"{name}={theo[name]:.2f}X",
                    )
        for g_ord in ve.get("gearbox_orders", []):
            for ax in (ax1, ax2):
                ax.axvline(g_ord, color="#7F8C8D", linestyle="-.", linewidth=0.9, label=f"GBX={g_ord:.1f}X")

        handles, _ = ax1.get_legend_handles_labels()
        if handles:
            ax1.legend(loc="upper right", fontsize=8, frameon=True)

        fig.tight_layout()
        p2 = os.path.join(output_dir, "fig2_angular_envelope_csc.png")
        fig.savefig(p2)
        plt.close(fig)
        paths["angular_envelope_csc"] = p2

    return paths
