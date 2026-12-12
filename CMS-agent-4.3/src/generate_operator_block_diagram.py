#!/usr/bin/env python3
"""
Generates the detailed Code Functionality Demonstration Block Diagram for V3 Operator 01
(工况状态机与实测转频准入算子 `src/regime_speed_operator.py` & `speed_context`),
runs live test cases through the actual operator code to populate the diagram's output cards,
updates `CMS_Agent_V3/开始阅读.html` and `README.md`, and packages the updated `CMS_Agent_V3.zip`.
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm
from matplotlib.patches import FancyBboxPatch
import numpy as np

V3_ROOT = Path("/working_dir/c_0c01318304520814/artifacts/file_generation/ttl=63d/intermediate/v3_uploaded/CMS_Agent_V3")
OUT_DIR = Path("/working_dir/c_0c01318304520814/artifacts/file_generation/ttl=63d/output")
OUT_DIR.mkdir(parents=True, exist_ok=True)

# 1. Ensure `Sequence` is imported in `regime_speed_operator.py`
op_file = V3_ROOT / "src/regime_speed_operator.py"
op_text = op_file.read_text(encoding="utf-8")
if "Sequence" not in op_text.split("import numpy")[0]:
    op_text = op_text.replace(
        "from typing import Any, Dict, List, Optional, Tuple",
        "from typing import Any, Dict, List, Optional, Sequence, Tuple"
    )
    op_file.write_text(op_text, encoding="utf-8")

sys.path.insert(0, str(V3_ROOT / "src"))
from regime_speed_operator import (
    RegimeCalibrationConfig,
    speed_context,
    evaluate_regime_and_speed,
)

# 2. Configure CJK + ASCII Font Stack
for font_cand in [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
]:
    if os.path.exists(font_cand):
        try:
            fm.fontManager.addfont(font_cand)
        except Exception:
            pass

avail = {f.name for f in fm.fontManager.ttflist}
for fam in ["Noto Sans CJK JP", "Noto Sans CJK SC", "WenQuanYi Micro Hei", "DejaVu Sans"]:
    if fam in avail:
        plt.rcParams["font.family"] = fam
        break
plt.rcParams["axes.unicode_minus"] = False

# 3. Execute 6 Live Demonstration Cases Through `speed_context(..., return_detail=True)`
screw_cfg = RegimeCalibrationConfig(equipment_category="screw_compressor", min_steady_dwell_sec=30.0)
pump_cfg = RegimeCalibrationConfig(equipment_category="pump_group", min_steady_dwell_sec=30.0)

live_cases = [
    (
        "用例 1 · 稳态泵组+转速计准入 (DEMO-03)",
        "输入: state='steady', rpm=2100, src='tachometer'\n      fs=8192Hz, N=16384, band=[5, 1000]Hz",
        speed_context(
            "steady", 2100, "tachometer",
            return_detail=True, config=pump_cfg,
            fs=8192, n_samples=16384, velocity_band=[5, 1000]
        ),
        "#0D6E6E", "#E6F4F1"
    ),
    (
        "用例 2 · 铭牌额定转速代填拦截 (DEMO-04)",
        "输入: state='steady', rpm=2975, src='nameplate'\n      (违反“额定转速不代填”规则)",
        speed_context(
            "steady", 2975, "nameplate",
            return_detail=True, config=screw_cfg
        ),
        "#B45309", "#FEF3C7"
    ),
    (
        "用例 3 · 仅低幅值 0.072mm/s 禁判停机 (YB020702)",
        "输入: telemetry={'velocity_rms_mm_s': 0.072}\n      无启停/加载阀/压力/电流反馈",
        speed_context(
            None, None, None,
            return_detail=True,
            telemetry={"velocity_rms_mm_s": 0.072},
            config=screw_cfg
        ),
        "#B45309", "#FEF3C7"
    ),
    (
        "用例 4 · 刚加载 12s 未满持续时长门控 (瞬态拦截)",
        "输入: run_fb='RUN', load_valve='LOADED', P=0.72MPa\n      dwell_sec=12.0s (< 30s 最小稳态门控)",
        speed_context(
            None, 2970, "plc_verified",
            return_detail=True,
            telemetry={"run_feedback": "RUN", "load_valve": "LOADED", "pressure_mpa": 0.72, "dwell_sec": 12.0},
            config=screw_cfg
        ),
        "#1E40AF", "#DBEAFE"
    ),
    (
        "用例 5 · 螺杆机压力死区滞回保持 (0.55MPa 稳态)",
        "输入: P=0.55MPa (位于[0.45,0.65]死区), prev='steady'\n      dwell=120s, rpm=2970, src='plc_verified'",
        speed_context(
            None, 2970, "plc_verified",
            return_detail=True,
            telemetry={"run_feedback": "RUN", "pressure_mpa": 0.55, "prev_state": "steady", "dwell_sec": 120.0},
            config=screw_cfg, fs=8192, n_samples=16384, velocity_band=[5, 1000]
        ),
        "#0D6E6E", "#E6F4F1"
    ),
    (
        "用例 6 · 确认停机并挂载上次可信诊断快照 (DEMO-01)",
        "输入: run_fb='STOP', current=0.0A, rpm=0\n      last_trusted_diagnosis={'time':'10-22 19:10'}",
        speed_context(
            None, 0, "tachometer",
            return_detail=True,
            telemetry={"run_feedback": "STOP", "current_a": 0.0},
            config=screw_cfg,
            last_trusted_diagnosis={"time": "2026-10-22 19:10:25", "obs": "V向速度 12.043 mm/s"}
        ),
        "#334155", "#F1F5F9"
    ),
]

# 4. Draw the High-Resolution Code Functionality Demonstration Block Diagram
fig = plt.figure(figsize=(16.5, 11.5), dpi=200, facecolor="#FFFFFF")

# Master Canvas Axis (0..100 x 0..100) for Flowchart & Live Code Cards
ax = fig.add_axes([0.02, 0.02, 0.96, 0.96])
ax.set_xlim(0, 100)
ax.set_ylim(0, 100)
ax.axis("off")

def draw_box(x, y, w, h, facecolor, edgecolor, lw=1.5, radius=1.2):
    patch = FancyBboxPatch(
        (x, y), w, h,
        boxstyle=f"round,pad=0.2,rounding_size={radius}",
        facecolor=facecolor, edgecolor=edgecolor, linewidth=lw
    )
    ax.add_patch(patch)

def draw_arrow(x1, y1, x2, y2, color="#1E293B", lw=1.6, label=None, lx=None, ly=None):
    ax.annotate(
        "", xy=(x2, y2), xytext=(x1, y1),
        arrowprops=dict(arrowstyle="-|>,head_length=0.7,head_width=0.4", color=color, lw=lw)
    )
    if label:
        tx = lx if lx is not None else (x1 + x2) / 2.0
        ty = ly if ly is not None else (y1 + y2) / 2.0
        ax.text(tx, ty, label, fontsize=8.5, color=color, fontweight="bold", ha="center", va="center",
                bbox=dict(boxstyle="round,pad=0.18", facecolor="#FFFFFF", edgecolor=color, lw=0.8))

# --- TOP HEADER BANNER ---
draw_box(1, 91.5, 98, 7.5, "#123B50", "#0D2B3A", lw=1.5, radius=1.0)
ax.text(3.0, 96.2, "CMS 故障诊断 Agent (V3) · 算子 01「工况状态机与实测转频准入算子」代码功能与执行流演示框图",
        fontsize=15.5, fontweight="bold", color="#FFFFFF", va="center")
ax.text(3.0, 93.2, "源码模块: src/regime_speed_operator.py & src/operators.py  |  入口函数: speed_context() / evaluate_regime_and_speed()  |  设计准则: 运行反馈优先 · 滞回与30s稳态门控 · 额定转速绝不代填",
        fontsize=10.0, color="#B5DED9", va="center")

# --- SECTION A LABEL: 4-Stage Pipeline Architecture (Y: 53..90) ---
ax.text(1.5, 89.2, "一、 算子内部四级代码流水线与门控决策框图 (Code Pipeline & Decision Gates)",
        fontsize=12.0, fontweight="bold", color="#103D52", va="center")

# Stage 1 Box (X: 1.5..22.5, Y: 54..87)
draw_box(1.5, 54.0, 21.0, 33.0, "#F8FAFC", "#94A3B8", lw=1.4)
draw_box(1.5, 82.0, 21.0, 5.0, "#174B67", "#174B67", lw=1.0)
ax.text(12.0, 84.5, "Stage 1: 输入契约与时间窗校验", fontsize=10.5, fontweight="bold", color="#FFFFFF", ha="center", va="center")
ax.text(12.0, 79.5, "validate_time_alignment()", fontsize=9.2, fontweight="bold", color="#0B716B", ha="center", va="center")

s1_items = [
    ("1. 事件与波形元数据", "asset_id / point_id / sample_time\nfs (Hz) / n_samples / velocity_band"),
    ("2. 多源工况反馈 telemetry", "螺杆机: run_fb / load_valve / P_mpa / kW\n泵  组: run_fb / vfd_hz / flow / current_a"),
    ("3. 时间对齐与有效期门控", "校验 |t_sample - t_telemetry| <= 300s\n校验时区一致性 (防跨时区误合并)"),
]
curr_y = 75.8
for title_t, desc_t in s1_items:
    draw_box(2.7, curr_y - 6.2, 18.6, 6.2, "#FFFFFF", "#CBD5E1", lw=1.0, radius=0.8)
    ax.text(3.5, curr_y - 1.6, title_t, fontsize=8.8, fontweight="bold", color="#0F172A", va="center")
    ax.text(3.5, curr_y - 4.3, desc_t, fontsize=7.9, color="#475569", va="center")
    curr_y -= 7.3

# Arrow Stage 1 -> Stage 2
draw_arrow(22.7, 70.5, 25.3, 70.5, "#174B67", lw=1.8, label="时间有效", lx=24.0, ly=73.0)

# Stage 2 Box (X: 25.5..51.5, Y: 54..87)
draw_box(25.5, 54.0, 26.0, 33.0, "#F8FAFC", "#128783", lw=1.6)
draw_box(25.5, 82.0, 26.0, 5.0, "#128783", "#128783", lw=1.0)
ax.text(38.5, 84.5, "Stage 2: 多源工况死区滞回状态机", fontsize=10.5, fontweight="bold", color="#FFFFFF", ha="center", va="center")
ax.text(38.5, 79.5, "infer_regime_from_telemetry(telemetry, cfg)", fontsize=9.2, fontweight="bold", color="#0B716B", ha="center", va="center")

# Gate boxes inside Stage 2
draw_box(26.8, 72.2, 23.4, 5.4, "#FEF3C7", "#D97706", lw=1.1, radius=0.8)
ax.text(27.6, 75.8, "门控 G2-1 · 反低幅值误判铁律", fontsize=8.8, fontweight="bold", color="#92400E", va="center")
ax.text(27.6, 73.5, "无启停/阀门/压力/电流时，单凭低振动(0.07mm/s)禁判停机 -> unknown", fontsize=7.8, color="#78350F", va="center")

draw_box(26.8, 65.5, 23.4, 5.4, "#DBEAFE", "#2563EB", lw=1.1, radius=0.8)
ax.text(27.6, 69.1, "门控 G2-2 · 最小稳态持续时长与变频斜坡门控", fontsize=8.8, fontweight="bold", color="#1E40AF", va="center")
ax.text(27.6, 66.8, "dwell_sec < 30s 或 is_ramping=True -> 强制归为启停瞬态 (transient)", fontsize=7.8, color="#1E3A8A", va="center")

draw_box(26.8, 55.4, 23.4, 8.8, "#FFFFFF", "#0D6E6E", lw=1.1, radius=0.8)
ax.text(27.6, 62.4, "门控 G2-3 · 螺杆机 / 泵组死区与滞回五态分类", fontsize=8.8, fontweight="bold", color="#0D6E6E", va="center")
ax.text(27.6, 58.6, "• 停机 (off): run_fb=STOP 或 断电电流 <= 0.5A\n• 稳态加载 (steady): 加载阀开 / P>=0.65MPa / 流量>=15m³/h\n• 卸载 (unloaded): 卸载阀关 / P<=0.45MPa / 旁通低载\n• 滞回保持: P∈(0.45,0.65)MPa 时继承前序 steady/unloaded",
        fontsize=7.7, color="#1E293B", va="center")

# Arrow Stage 2 -> Stage 3
draw_arrow(51.7, 70.5, 54.3, 70.5, "#128783", lw=1.8, label="五态标签", lx=53.0, ly=73.0)

# Stage 3 Box (X: 54.5..76.5, Y: 54..87)
draw_box(54.5, 54.0, 22.0, 33.0, "#F8FAFC", "#174B67", lw=1.5)
draw_box(54.5, 82.0, 22.0, 5.0, "#174B67", "#174B67", lw=1.0)
ax.text(65.5, 84.5, "Stage 3: 实测转速白名单准入", fontsize=10.5, fontweight="bold", color="#FFFFFF", ha="center", va="center")
ax.text(65.5, 79.5, "speed_context(state, rpm, source)", fontsize=9.2, fontweight="bold", color="#0B716B", ha="center", va="center")

draw_box(55.7, 71.2, 19.6, 6.4, "#FFFFFF", "#CBD5E1", lw=1.0, radius=0.8)
ax.text(56.5, 75.6, "门控 G3-1 · 工况准入过滤", fontsize=8.8, fontweight="bold", color="#0F172A", va="center")
ax.text(56.5, 72.8, "仅 state ∈ {steady, unloaded} 允许求转频;\noff / transient / unknown -> 返回 fr = None", fontsize=7.8, color="#475569", va="center")

draw_box(55.7, 63.2, 19.6, 6.8, "#FEF3C7", "#D97706", lw=1.1, radius=0.8)
ax.text(56.5, 68.0, "门控 G3-2 · 严禁铭牌额定转速代填", fontsize=8.8, fontweight="bold", color="#92400E", va="center")
ax.text(56.5, 65.1, "白名单: tachometer / encoder /\n        vfd_verified / plc_verified\n黑名单: nameplate / assumed / None -> 拦截", fontsize=7.7, color="#78350F", va="center")

draw_box(55.7, 55.4, 19.6, 6.6, "#E6F4F1", "#0D6E6E", lw=1.1, radius=0.8)
ax.text(56.5, 60.0, "转频物理换算与量程核验", fontsize=8.8, fontweight="bold", color="#0D6E6E", va="center")
ax.text(56.5, 57.2, "0 < rpm <= 60000 -> f_r = rpm / 60.0 (Hz)\n停机时挂载 last_trusted_diagnosis 快照", fontsize=7.8, color="#0F172A", va="center")

# Arrow Stage 3 -> Stage 4
draw_arrow(76.7, 70.5, 79.3, 70.5, "#174B67", lw=1.8, label="f_r (Hz)", lx=78.0, ly=73.0)

# Stage 4 Box (X: 79.5..98.5, Y: 54..87)
draw_box(79.5, 54.0, 19.0, 33.0, "#F8FAFC", "#0F172A", lw=1.5)
draw_box(79.5, 82.0, 19.0, 5.0, "#0F172A", "#0F172A", lw=1.0)
ax.text(89.0, 84.5, "Stage 4: 分辨率与契约输出", fontsize=10.5, fontweight="bold", color="#FFFFFF", ha="center", va="center")
ax.text(89.0, 79.5, "RegimeSpeedResult", fontsize=9.2, fontweight="bold", color="#0B716B", ha="center", va="center")

draw_box(80.6, 69.5, 16.8, 8.0, "#FFFFFF", "#CBD5E1", lw=1.0, radius=0.8)
ax.text(81.3, 75.5, "门控 G4 · 阶次分辨率校验", fontsize=8.6, fontweight="bold", color="#0F172A", va="center")
ax.text(81.3, 71.8, "df = fs / N\n1) f_r > 4 * df\n2) [f_r-2df, 3f_r+2df] ⊆ band\n不满足则阻断 harmonic_energy", fontsize=7.7, color="#475569", va="center")

draw_box(80.6, 55.4, 16.8, 12.8, "#E6F4F1", "#128783", lw=1.2, radius=0.8)
ax.text(81.3, 66.2, "输出 JSON 契约字段", fontsize=8.8, fontweight="bold", color="#0D6E6E", va="center")
ax.text(81.3, 60.2, "• state / state_label_zh\n• fr_hz (float | None)\n• rpm_trusted (bool)\n• allow_steady_feature_calc\n• allow_order_analysis\n• last_trusted_diagnosis\n• missing_evidence[]\n• audit_trail[] / next_check",
        fontsize=7.6, color="#0F172A", va="center")

# --- SECTION B LABEL: 6 Live Execution Cards + Hysteresis Curve (Y: 1..51) ---
ax.text(1.5, 50.8, "二、 算子代码实时运行验证：6 大典型边界场景输入/输出实录 (Live Function Execution Trace)",
        fontsize=12.0, fontweight="bold", color="#103D52", va="center")
ax.text(64.5, 50.8, "三、 螺杆机压力滞回与 30s 稳态持续门控演示曲线",
        fontsize=12.0, fontweight="bold", color="#103D52", va="center")

# 6 Live Execution Cards in a 2x3 Grid on Left (X: 1.5..62.5, Y: 2.0..48.5)
card_w = 29.8
card_h = 14.2
col_xs = [1.5, 32.5]
row_ys = [34.0, 18.2, 2.4]

for idx, (c_title, c_in, res_obj, border_c, bg_c) in enumerate(live_cases):
    cx = col_xs[idx % 2]
    cy = row_ys[idx // 2]
    draw_box(cx, cy, card_w, card_h, "#FFFFFF", border_c, lw=1.4, radius=0.9)
    draw_box(cx, cy + card_h - 3.2, card_w, 3.2, bg_c, border_c, lw=1.0, radius=0.6)
    ax.text(cx + 0.8, cy + card_h - 1.6, c_title, fontsize=8.9, fontweight="bold", color=border_c, va="center")

    # Input line
    ax.text(cx + 0.8, cy + card_h - 5.4, c_in, fontsize=7.6, color="#334155", va="center")

    # Actual live output from `res_obj`
    fr_str = f"{res_obj.fr_hz:.2f} Hz" if res_obj.fr_hz is not None else "None (阻断阶次)"
    steady_str = "准入 (True)" if res_obj.allow_steady_feature_calc else "拦截 (False)"
    audit_last = res_obj.audit_trail[-1] if res_obj.audit_trail else ""
    if len(audit_last) > 25:
        audit_last = audit_last[:24] + "…"
    out_line1 = f"实测输出 -> state='{res_obj.state}' ({res_obj.state_label_zh}) | f_r={fr_str}"
    out_line2 = f"稳态计算: {steady_str} | 审计: {audit_last}"

    ax.text(cx + 0.8, cy + 4.1, out_line1, fontsize=8.0, fontweight="bold", color=border_c, va="center")
    ax.text(cx + 0.8, cy + 1.8, out_line2, fontsize=7.5, color="#0F172A", va="center")

# --- RIGHT BOTTOM SUBPLOT: Hysteresis & 30s Dwell Time Demonstration Plot ---
ax_sub = fig.add_axes([0.66, 0.06, 0.31, 0.41])
t_sec = np.linspace(0, 120, 241)
# Simulate screw compressor pressure: 0..15s off (0.1MPa), 15..30s ramping to 0.72MPa, 30..75s loaded (0.72->0.55MPa in deadband), 75..100s unloaded (0.40MPa), 100..120s off
p_curve = np.piecewise(
    t_sec,
    [t_sec < 15, (t_sec >= 15) & (t_sec < 30), (t_sec >= 30) & (t_sec < 55), (t_sec >= 55) & (t_sec < 80), t_sec >= 80],
    [
        lambda t: 0.12,
        lambda t: 0.12 + (t - 15) * (0.72 - 0.12) / 15.0,
        lambda t: 0.72,
        lambda t: 0.56,  # Inside hysteresis deadband [0.45, 0.65], holds steady!
        lambda t: 0.38,  # Below 0.45 MPa -> unloaded
    ]
)

ax_sub.axvspan(0, 15, color="#E2E8F0", alpha=0.55, label="停机 (off)")
ax_sub.axvspan(15, 60, color="#DBEAFE", alpha=0.55, label="启停瞬态 (transient: 升压+30s门控)")
ax_sub.axvspan(60, 80, color="#CCFBF1", alpha=0.65, label="稳态加载准入区 (steady: 满30s+滞回保持)")
ax_sub.axvspan(80, 120, color="#FEF3C7", alpha=0.55, label="卸载区 (unloaded: P<=0.45MPa)")

ax_sub.plot(t_sec, p_curve, color="#123B50", lw=2.3, label="系统压力 P (MPa)")
ax_sub.axhline(0.65, color="#0D6E6E", ls="--", lw=1.2, label="加载上限阈值 (0.65 MPa)")
ax_sub.axhline(0.45, color="#B45309", ls=":", lw=1.2, label="卸载下限阈值 (0.45 MPa)")

ax_sub.annotate("t=30s 达到0.72MPa\n需持续满30s至t=60s才准入steady", xy=(30, 0.72), xytext=(22, 0.83),
                arrowprops=dict(arrowstyle="->", color="#1E40AF", lw=1.0), fontsize=7.8, color="#1E40AF", fontweight="bold")
ax_sub.annotate("P=0.56MPa (死区内)\n按prev='steady'滞回保持", xy=(68, 0.56), xytext=(56, 0.24),
                arrowprops=dict(arrowstyle="->", color="#0D6E6E", lw=1.0), fontsize=7.8, color="#0D6E6E", fontweight="bold")

ax_sub.set_xlim(0, 120)
ax_sub.set_ylim(0, 0.98)
ax_sub.set_xlabel("运行时间轴 t (秒)", fontsize=9.0, color="#1E293B")
ax_sub.set_ylabel("系统排气压力 (MPa)", fontsize=9.0, color="#1E293B")
ax_sub.tick_params(labelsize=8.0)
ax_sub.spines["top"].set_visible(False)
ax_sub.spines["right"].set_visible(False)
ax_sub.grid(True, linestyle="--", alpha=0.3)
ax_sub.legend(loc="upper right", fontsize=7.2, framealpha=0.9)

diag_v3_fig_path = V3_ROOT / "figures/06_regime_speed_operator_diagram.png"
diag_out_path = OUT_DIR / "regime_speed_operator_block_diagram.png"
fig.savefig(str(diag_v3_fig_path), dpi=200, facecolor="white")
fig.savefig(str(diag_out_path), dpi=200, facecolor="white")
plt.close(fig)
print(f"Saved detailed block diagram to: {diag_out_path}")

# 5. Update `CMS_Agent_V3/开始阅读.html` to embed `figures/06_regime_speed_operator_diagram.png`
html_p = V3_ROOT / "开始阅读.html"
html_s = html_p.read_text(encoding="utf-8")
diagram_html_block = (
    '<figure><a href="figures/06_regime_speed_operator_diagram.png">'
    '<img src="figures/06_regime_speed_operator_diagram.png" alt="算子01 工况状态机与实测转频准入算子代码功能与6大分支实测演示框图">'
    '</a><figcaption>算子 01（src/regime_speed_operator.py）四级代码流水线、死区滞回状态机及 6 大边界用例实测输出框图。</figcaption></figure>'
)
if "06_regime_speed_operator_diagram.png" not in html_s:
    html_s = html_s.replace(
        '</section><section id="demo">',
        f'{diagram_html_block}</section><section id="demo">'
    )
    html_p.write_text(html_s, encoding="utf-8")

# 6. Run full V3 regression suite (`replay.py`, `figures.py`, `check.py`)
subprocess.run(["python3", str(V3_ROOT / "src/replay.py")], cwd=str(V3_ROOT), check=True)
subprocess.run(["python3", str(V3_ROOT / "src/figures.py")], cwd=str(V3_ROOT), check=True)
subprocess.run(["python3", str(V3_ROOT / "src/check.py")], cwd=str(V3_ROOT), check=True)

# 7. Copy `regime_speed_operator.py` to `OUT_DIR` as well so user can view it directly in Canvas
shutil.copy2(str(op_file), str(OUT_DIR / "regime_speed_operator.py"))

# 8. Package the updated `CMS_Agent_V3.zip` into `OUT_DIR`
v3_zip_out = OUT_DIR / "CMS_Agent_V3.zip"
with zipfile.ZipFile(str(v3_zip_out), "w", zipfile.ZIP_DEFLATED) as zf:
    for root, _, files in os.walk(str(V3_ROOT)):
        for f in sorted(files):
            if f.endswith(".pyc") or "__pycache__" in root:
                continue
            full_p = os.path.join(root, f)
            rel_p = os.path.relpath(full_p, str(V3_ROOT.parent))
            zf.write(full_p, arcname=rel_p)

print(f"Successfully packaged updated V3 archive: {v3_zip_out}")
