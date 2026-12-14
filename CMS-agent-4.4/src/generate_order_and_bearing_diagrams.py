#!/usr/bin/env python3
"""
Generates two publication-grade Code Functionality Demonstration Block Diagrams:
1. Operator 02: 阶次能量算子 (`src/order_energy_operator.py` & `harmonic_energy`)
   -> `figures/07_order_energy_operator_diagram.png` & `OUT_DIR / "order_energy_operator_block_diagram.png"`
2. Operator 03: 轴承包络算子 (`src/bearing_envelope_operator.py` & `bearing_metrics`)
   -> `figures/08_bearing_envelope_operator_diagram.png` & `OUT_DIR / "bearing_envelope_operator_block_diagram.png"`
Updates `CMS_Agent_V3/开始阅读.html`, runs the full V3 regression suite (`replay.py`, `figures.py`, `check.py`),
and packages the complete `CMS_Agent_V3.zip`.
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

# Sync user-edited `regime_speed_operator.py` from OUT_DIR into V3_ROOT/src/
if (OUT_DIR / "regime_speed_operator.py").exists():
    shutil.copy2(str(OUT_DIR / "regime_speed_operator.py"), str(V3_ROOT / "src/regime_speed_operator.py"))

sys.path.insert(0, str(V3_ROOT / "src"))
from order_energy_operator import harmonic_energy, spectrum
from bearing_envelope_operator import bearing_metrics, envelope

# Configure CJK + ASCII Font Stack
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

with np.load(V3_ROOT / "data/demo_pump.npz") as demo_data:
    vel_v = demo_data["velocity_v"]
    acc_v = demo_data["acc_v"]

def draw_box(ax, x, y, w, h, facecolor, edgecolor, lw=1.5, radius=1.2):
    patch = FancyBboxPatch(
        (x, y), w, h,
        boxstyle=f"round,pad=0.2,rounding_size={radius}",
        facecolor=facecolor, edgecolor=edgecolor, linewidth=lw
    )
    ax.add_patch(patch)

def draw_arrow(ax, x1, y1, x2, y2, color="#1E293B", lw=1.6, label=None, lx=None, ly=None):
    ax.annotate(
        "", xy=(x2, y2), xytext=(x1, y1),
        arrowprops=dict(arrowstyle="-|>,head_length=0.7,head_width=0.4", color=color, lw=lw)
    )
    if label:
        tx = lx if lx is not None else (x1 + x2) / 2.0
        ty = ly if ly is not None else (y1 + y2) / 2.0
        ax.text(tx, ty, label, fontsize=8.5, color=color, fontweight="bold", ha="center", va="center",
                bbox=dict(boxstyle="round,pad=0.18", facecolor="#FFFFFF", edgecolor=color, lw=0.8))

# =========================================================================
# DIAGRAM 1: Operator 02 — 阶次能量算子 (`order_energy_operator.py`)
# =========================================================================
order_cases = [
    (
        "用例 1 · 稳态泵组 V 向阶次积分准入 (DEMO-03)",
        "输入: fs=8192Hz, N=16384 (df=0.5Hz), f_r=35.0Hz\n      band=[5, 1000]Hz, unit='mm/s', quality='validated'",
        harmonic_energy(vel_v, 8192, 35.0, [5, 1000], return_detail=True, direction="V", unit="mm/s"),
        "#0D6E6E", "#E6F4F1"
    ),
    (
        "用例 2 · 总频带上限过窄无法覆盖 3X 拦截",
        "输入: f_r=35.0Hz (3X=105Hz, 积分上界 106Hz)\n      band=[5, 80]Hz (< 106Hz 违反全阶次覆盖规则)",
        harmonic_energy(vel_v, 8192, 35.0, [5, 80], return_detail=True),
        "#B45309", "#FEF3C7"
    ),
    (
        "用例 3 · 采样点数过短导致转频分辨率不足拦截",
        "输入: N=256, fs=8192Hz -> df=32.0Hz\n      f_r=35.0Hz <= 4*df (128Hz)，阶次积分窗严重混叠",
        harmonic_energy(vel_v[:256], 8192, 35.0, [5, 1000], return_detail=True),
        "#B45309", "#FEF3C7"
    ),
    (
        "用例 4 · 物理量纲错配拦截 (误传 m/s² 加速度)",
        "输入: unit='m/s²' (非速度量纲 'mm/s')\n      防止将低频/高频加速度通道混入速度阶次占比",
        harmonic_energy(vel_v, 8192, 35.0, [5, 1000], return_detail=True, unit="m/s²"),
        "#B45309", "#FEF3C7"
    ),
    (
        "用例 5 · 波形削顶/丢样质量标志未通过拦截",
        "输入: quality='clipped' (传感器饱和削顶)\n      削顶方波会伪造奇次谐波(3X)，必须前置阻断",
        harmonic_energy(vel_v, 8192, 35.0, [5, 1000], return_detail=True, quality="clipped"),
        "#1E40AF", "#DBEAFE"
    ),
    (
        "用例 6 · 缺少实测转频 (f_r=None) 级联阻断",
        "输入: fr=None (来自算子01停机或铭牌转速拦截)\n      严格执行“无实测转速时不输出机械阶次”",
        harmonic_energy(vel_v, 8192, None, [5, 1000], return_detail=True),
        "#334155", "#F1F5F9"
    ),
]

fig1 = plt.figure(figsize=(16.5, 11.5), dpi=200, facecolor="#FFFFFF")
ax1 = fig1.add_axes([0.02, 0.02, 0.96, 0.96])
ax1.set_xlim(0, 100)
ax1.set_ylim(0, 100)
ax1.axis("off")

# Top Header Banner
draw_box(ax1, 1, 91.5, 98, 7.5, "#123B50", "#0D2B3A", lw=1.5, radius=1.0)
ax1.text(3.0, 96.2, "CMS 故障诊断 Agent (V3) · 算子 02「阶次能量算子」代码功能与执行流演示框图",
         fontsize=15.5, fontweight="bold", color="#FFFFFF", va="center")
ax1.text(3.0, 93.2, "源码模块: src/order_energy_operator.py & src/operators.py  |  入口函数: harmonic_energy(w, fs, fr, band)  |  设计准则: Hann周期图 · 指定总频带作唯一分母 · ±2·df阶次积分窗 · 多轴向独立计算",
         fontsize=10.0, color="#B5DED9", va="center")

ax1.text(1.5, 89.2, "一、 算子内部四级代码流水线与门控决策框图 (Code Pipeline & Decision Gates)",
         fontsize=12.0, fontweight="bold", color="#103D52", va="center")

# Stage 1
draw_box(ax1, 1.5, 54.0, 21.0, 33.0, "#F8FAFC", "#94A3B8", lw=1.4)
draw_box(ax1, 1.5, 82.0, 21.0, 5.0, "#174B67", "#174B67", lw=1.0)
ax1.text(12.0, 84.5, "Stage 1: 波形质量与量纲门控", fontsize=10.5, fontweight="bold", color="#FFFFFF", ha="center", va="center")
ax1.text(12.0, 79.5, "samples(w, fs) & 契约核验", fontsize=9.2, fontweight="bold", color="#0B716B", ha="center", va="center")

s1_ord = [
    ("1. 速度量纲与采样质量核验", "强制核验 velocity_unit == 'mm/s'\n核验 quality == 'validated' (无削顶/丢样)"),
    ("2. 数组有限性与去直流分量", "校验 N >= 64, isfinite(w), ptp(w) > 0\n执行零均值化: a = w - mean(w)"),
    ("3. 实测转频前置级联校验", "接收算子01准入的实测转频 f_r (Hz)\n若 f_r 为 None 则立即阻断阶次计算"),
]
cy1 = 75.8
for t_str, d_str in s1_ord:
    draw_box(ax1, 2.7, cy1 - 6.2, 18.6, 6.2, "#FFFFFF", "#CBD5E1", lw=1.0, radius=0.8)
    ax1.text(3.5, cy1 - 1.6, t_str, fontsize=8.8, fontweight="bold", color="#0F172A", va="center")
    ax1.text(3.5, cy1 - 4.3, d_str, fontsize=7.8, color="#475569", va="center")
    cy1 -= 7.3

draw_arrow(ax1, 22.7, 70.5, 25.3, 70.5, "#174B67", lw=1.8, label="a(t), fs", lx=24.0, ly=73.0)

# Stage 2
draw_box(ax1, 25.5, 54.0, 26.0, 33.0, "#F8FAFC", "#128783", lw=1.6)
draw_box(ax1, 25.5, 82.0, 26.0, 5.0, "#128783", "#128783", lw=1.0)
ax1.text(38.5, 84.5, "Stage 2: 分辨率与总频带边界门控", fontsize=10.5, fontweight="bold", color="#FFFFFF", ha="center", va="center")
ax1.text(38.5, 79.5, "spectrum(w, fs) & 边界几何校验", fontsize=9.2, fontweight="bold", color="#0B716B", ha="center", va="center")

draw_box(ax1, 26.8, 71.5, 23.4, 6.0, "#FFFFFF", "#0D6E6E", lw=1.1, radius=0.8)
ax1.text(27.6, 75.4, "门控 G2-1 · 奈奎斯特与采样率独立校验", fontsize=8.8, fontweight="bold", color="#0D6E6E", va="center")
ax1.text(27.6, 72.9, "校验 0 < f_low < f_high <= fs / 2 (屏幕“分析频率”不可替代 fs)", fontsize=7.8, color="#1E293B", va="center")

draw_box(ax1, 26.8, 63.8, 23.4, 6.4, "#FEF3C7", "#D97706", lw=1.1, radius=0.8)
ax1.text(27.6, 68.1, "门控 G2-2 · 频率栅格分辨率防混叠门控", fontsize=8.8, fontweight="bold", color="#92400E", va="center")
ax1.text(27.6, 65.4, "df = fs / N; 强制要求 f_r > 4 * df\n确保相邻阶次 ±2*df 积分窗口绝不重叠或触碰直流", fontsize=7.8, color="#78350F", va="center")

draw_box(ax1, 26.8, 55.4, 23.4, 7.0, "#DBEAFE", "#2563EB", lw=1.1, radius=0.8)
ax1.text(27.6, 60.3, "门控 G2-3 · 1X~3X 完整包含于分母总频带", fontsize=8.8, fontweight="bold", color="#1E40AF", va="center")
ax1.text(27.6, 57.3, "要求 (f_r - 2*df >= f_low) 且 (3*f_r + 2*df <= f_high)\n若 3X 超出 band 上界则抛出异常或转入待补证", fontsize=7.8, color="#1E3A8A", va="center")

draw_arrow(ax1, 51.7, 70.5, 54.3, 70.5, "#128783", lw=1.8, label="f, PSD(f)", lx=53.0, ly=73.0)

# Stage 3
draw_box(ax1, 54.5, 54.0, 22.0, 33.0, "#F8FAFC", "#174B67", lw=1.5)
draw_box(ax1, 54.5, 82.0, 22.0, 5.0, "#174B67", "#174B67", lw=1.0)
ax1.text(65.5, 84.5, "Stage 3: Hann周期图与阶次积分", fontsize=10.5, fontweight="bold", color="#FFFFFF", ha="center", va="center")
ax1.text(65.5, 79.5, "harmonic_energy() 核心算法", fontsize=9.2, fontweight="bold", color="#0B716B", ha="center", va="center")

draw_box(ax1, 55.7, 71.2, 19.6, 6.4, "#FFFFFF", "#CBD5E1", lw=1.0, radius=0.8)
ax1.text(56.5, 75.6, "1. 指定总频带全功率分母", fontsize=8.8, fontweight="bold", color="#0F172A", va="center")
ax1.text(56.5, 72.8, "valid = (f >= f_low) & (f <= f_high)\nE_total = sum(PSD[valid]) (保留非阶次分量)", fontsize=7.7, color="#475569", va="center")

draw_box(ax1, 55.7, 63.2, 19.6, 6.8, "#E6F4F1", "#0D6E6E", lw=1.1, radius=0.8)
ax1.text(56.5, 68.0, "2. 1X / 2X / 3X 窄带积分 (±2·df)", fontsize=8.8, fontweight="bold", color="#0D6E6E", va="center")
ax1.text(56.5, 65.1, "对 k ∈ {1, 2, 3}: mask = |f - k·f_r| <= 2·df\nshares[k] = sum(PSD[mask]) / E_total", fontsize=7.7, color="#0F172A", va="center")

draw_box(ax1, 55.7, 55.4, 19.6, 6.6, "#FEF3C7", "#D97706", lw=1.1, radius=0.8)
ax1.text(56.5, 60.0, "3. 非阶次余量与非阶次主峰定位", fontsize=8.8, fontweight="bold", color="#92400E", va="center")
ax1.text(56.5, 57.2, "other_share = 1 - (S_1X + S_2X + S_3X)\n自动标记带内最强非阶次分量 (如 310 Hz)", fontsize=7.7, color="#78350F", va="center")

draw_arrow(ax1, 76.7, 70.5, 79.3, 70.5, "#174B67", lw=1.8, label="能量占比", lx=78.0, ly=73.0)

# Stage 4
draw_box(ax1, 79.5, 54.0, 19.0, 33.0, "#F8FAFC", "#0F172A", lw=1.5)
draw_box(ax1, 79.5, 82.0, 19.0, 5.0, "#0F172A", "#0F172A", lw=1.0)
ax1.text(89.0, 84.5, "Stage 4: 多轴隔离与契约输出", fontsize=10.5, fontweight="bold", color="#FFFFFF", ha="center", va="center")
ax1.text(89.0, 79.5, "OrderEnergyResult", fontsize=9.2, fontweight="bold", color="#0B716B", ha="center", va="center")

draw_box(ax1, 80.6, 69.5, 16.8, 8.0, "#FFFFFF", "#CBD5E1", lw=1.0, radius=0.8)
ax1.text(81.3, 75.5, "多方向独立计算契约", fontsize=8.6, fontweight="bold", color="#0F172A", va="center")
ax1.text(81.3, 71.8, "V / H / A 三个方向须独立建卡计算\n不同采样时刻、不同频带禁止合并\n只输出客观占比，不直接判故障概率", fontsize=7.6, color="#475569", va="center")

draw_box(ax1, 80.6, 55.4, 16.8, 12.8, "#E6F4F1", "#128783", lw=1.2, radius=0.8)
ax1.text(81.3, 66.2, "输出 JSON 契约字段", fontsize=8.8, fontweight="bold", color="#0D6E6E", va="center")
ax1.text(81.3, 60.2, "• total_band_hz: [5, 1000]\n• resolution_hz: 0.50\n• order_halfwidth_hz: 1.00\n• shares: {'1':0.232, '2':0.058, '3':0.0}\n• other_share: 0.710\n• order_rms_mm_s: 各阶次有效值\n• dominant_non_order_hz: 310.0\n• status / audit_trail[]",
         fontsize=7.5, color="#0F172A", va="center")

# Section B & C
ax1.text(1.5, 50.8, "二、 算子代码实时运行验证：6 大典型边界场景输入/输出实录 (Live Function Execution Trace)",
         fontsize=12.0, fontweight="bold", color="#103D52", va="center")
ax1.text(64.5, 50.8, "三、 DEMO-03 速度周期图总频带分母与 ±2·df 阶次积分窗演示",
         fontsize=12.0, fontweight="bold", color="#103D52", va="center")

card_w, card_h = 29.8, 14.2
col_xs = [1.5, 32.5]
row_ys = [34.0, 18.2, 2.4]

for idx, (c_title, c_in, res_obj, border_c, bg_c) in enumerate(order_cases):
    cx = col_xs[idx % 2]
    cy = row_ys[idx // 2]
    draw_box(ax1, cx, cy, card_w, card_h, "#FFFFFF", border_c, lw=1.4, radius=0.9)
    draw_box(ax1, cx, cy + card_h - 3.2, card_w, 3.2, bg_c, border_c, lw=1.0, radius=0.6)
    ax1.text(cx + 0.8, cy + card_h - 1.6, c_title, fontsize=8.8, fontweight="bold", color=border_c, va="center")
    ax1.text(cx + 0.8, cy + card_h - 5.4, c_in, fontsize=7.6, color="#334155", va="center")

    if res_obj.shares:
        s1 = res_obj.shares["1"]
        s2 = res_obj.shares["2"]
        s3 = res_obj.shares["3"]
        oth = res_obj.other_share
        out_l1 = f"实测输出 -> 1X={s1:.1%} | 2X={s2:.1%} | 3X={s3:.2%} | 其余={oth:.1%}"
        out_l2 = f"状态: {res_obj.status} | 带内RMS={res_obj.total_band_rms_mm_s:.2f}mm/s | 非阶次主峰={res_obj.dominant_non_order_hz}Hz"
    else:
        miss_txt = res_obj.missing_evidence[0] if res_obj.missing_evidence else "参数拦截"
        if len(miss_txt) > 30:
            miss_txt = miss_txt[:29] + "…"
        out_l1 = f"实测输出 -> status='{res_obj.status}' | shares={{}} (阻断阶次积分)"
        out_l2 = f"拦截原因: {miss_txt}"

    ax1.text(cx + 0.8, cy + 4.1, out_l1, fontsize=7.9, fontweight="bold", color=border_c, va="center")
    ax1.text(cx + 0.8, cy + 1.8, out_l2, fontsize=7.5, color="#0F172A", va="center")

# Right Bottom Subplot for Diagram 1: Velocity PSD & Order Windows
ax1_sub = fig1.add_axes([0.66, 0.06, 0.31, 0.41])
f_v, psd_v = spectrum(vel_v, 8192)
m_v = (f_v >= 5) & (f_v <= 360)
ax1_sub.plot(f_v[m_v], psd_v[m_v], color="#123B50", lw=1.4, label="Hann 周期图 PSD ((mm/s)²/Hz)")

# Highlight 1X (35Hz), 2X (70Hz), 3X (105Hz) integration windows
for k_ord, clr_o, lbl_o in [(1, "#0D6E6E", "1X (35±1Hz): 23.2%"), (2, "#2563EB", "2X (70±1Hz): 5.8%"), (3, "#64748B", "3X (105±1Hz): 0.0%")]:
    c_freq = k_ord * 35.0
    ax1_sub.axvspan(c_freq - 4, c_freq + 4, color=clr_o, alpha=0.25, label=lbl_o)

ax1_sub.annotate("1X = 35.0 Hz\n(积分窗 ±2·df = ±1.0Hz)\n占总频带 23.2%", xy=(35, psd_v[np.argmin(np.abs(f_v - 35))]),
                 xytext=(52, 11.5), arrowprops=dict(arrowstyle="->", color="#0D6E6E", lw=1.1),
                 fontsize=7.8, fontweight="bold", color="#0D6E6E")
ax1_sub.annotate("310 Hz 非阶次强分量\n保留在总频带分母内\n(其余占比 = 71.0%)", xy=(310, psd_v[np.argmin(np.abs(f_v - 310))]),
                 xytext=(165, 19.5), arrowprops=dict(arrowstyle="->", color="#B45309", lw=1.1),
                 fontsize=7.8, fontweight="bold", color="#B45309")

ax1_sub.set_xlim(0, 360)
ax1_sub.set_ylim(0, max(psd_v[m_v]) * 1.18)
ax1_sub.set_xlabel("频率 f (Hz)  [分母总频带: 5–1000 Hz, df = 0.5 Hz]", fontsize=8.8, color="#1E293B")
ax1_sub.set_ylabel("功率谱密度 ((mm/s)²/Hz)", fontsize=8.8, color="#1E293B")
ax1_sub.tick_params(labelsize=8.0)
ax1_sub.spines["top"].set_visible(False)
ax1_sub.spines["right"].set_visible(False)
ax1_sub.grid(True, linestyle="--", alpha=0.3)
ax1_sub.legend(loc="upper left", fontsize=7.2, framealpha=0.9)

fig1_v3_path = V3_ROOT / "figures/07_order_energy_operator_diagram.png"
fig1_out_path = OUT_DIR / "order_energy_operator_block_diagram.png"
fig1.savefig(str(fig1_v3_path), dpi=200, facecolor="white")
fig1.savefig(str(fig1_out_path), dpi=200, facecolor="white")
plt.close(fig1)
print(f"Saved Operator 02 diagram: {fig1_out_path}")

# =========================================================================
# DIAGRAM 2: Operator 03 — 轴承包络算子 (`bearing_envelope_operator.py`)
# =========================================================================
orders_demo = {"BPFO": 3.0, "BPFI": 4.9, "BSF": 2.1, "FTF": 0.4}
rng_demo = np.random.default_rng(2026)
quiet_acc = rng_demo.normal(0, 0.22, len(acc_v))

bearing_cases = [
    (
        "用例 1 · 稳态带通包络检出 105Hz 调制 (DEMO-03)",
        "输入: fs=8192Hz, f_r=35.0Hz, demod_band=[1650, 2550]Hz\n      orders={'BPFO':3.0, 'BPFI':4.9, 'BSF':2.1, 'FTF':0.4}",
        bearing_metrics(acc_v, 8192, 35.0, [1650, 2550], orders_demo, return_detail=True, unit="m/s²"),
        "#0D6E6E", "#E6F4F1"
    ),
    (
        "用例 2 · 解调带上限超出奈奎斯特频率拦截",
        "输入: fs=8192Hz (Nyquist=4096Hz)\n      demod_band=[1650, 4500]Hz (超出采样范围)",
        bearing_metrics(acc_v, 8192, 35.0, [1650, 4500], orders_demo, return_detail=True),
        "#B45309", "#FEF3C7"
    ),
    (
        "用例 3 · 解调带宽过窄小于轴承调制靶频拦截",
        "输入: demod_band=[2000, 2120]Hz (带宽 ΔB=120Hz)\n      靶频 BPFI=4.9×35=171.5Hz > ΔB (边带被滤波器截断)",
        bearing_metrics(acc_v, 8192, 35.0, [2000, 2120], orders_demo, return_detail=True),
        "#B45309", "#FEF3C7"
    ),
    (
        "用例 4 · 加速度量纲未标定换算 (acc_unit='g') 拦截",
        "输入: unit='g' (要求严格为 'm/s²')\n      replay自动降级为“部分特征可复核”，拒绝跨量纲混算",
        bearing_metrics(acc_v, 8192, 35.0, [1650, 2550], orders_demo, return_detail=True, unit="g"),
        "#B45309", "#FEF3C7"
    ),
    (
        "用例 5 · 低信噪比纯背景信号 (“未见特征≠排除损伤”)",
        "输入: 无周期冲击的白噪声加速度 (RMS=0.22 m/s²)\n      验证非确诊分支：单次低 dB 不得作为排除轴承损伤依据",
        bearing_metrics(quiet_acc, 8192, 35.0, [1650, 2550], orders_demo, return_detail=True),
        "#1E40AF", "#DBEAFE"
    ),
    (
        "用例 6 · 缺少核实的轴承型号阶次或实测转频阻断",
        "输入: orders={} 或 fr=None (如2号高压截图未提供轴承型号)\n      严禁凭截图低频加速度 3.177m/s² 臆测包络信噪比",
        bearing_metrics(acc_v, 8192, None, [1650, 2550], {}, return_detail=True),
        "#334155", "#F1F5F9"
    ),
]

fig2 = plt.figure(figsize=(16.5, 11.5), dpi=200, facecolor="#FFFFFF")
ax2 = fig2.add_axes([0.02, 0.02, 0.96, 0.96])
ax2.set_xlim(0, 100)
ax2.set_ylim(0, 100)
ax2.axis("off")

# Top Header Banner
draw_box(ax2, 1, 91.5, 98, 7.5, "#123B50", "#0D2B3A", lw=1.5, radius=1.0)
ax2.text(3.0, 96.2, "CMS 故障诊断 Agent (V3) · 算子 03「轴承包络算子」代码功能与执行流演示框图",
         fontsize=15.5, fontweight="bold", color="#FFFFFF", va="center")
ax2.text(3.0, 93.2, "源码模块: src/bearing_envelope_operator.py & src/operators.py  |  入口函数: envelope() / bearing_metrics()  |  设计准则: 4阶零相移带通 · Hilbert包络 · 环形中位数背景dB · 无确诊分支",
         fontsize=10.0, color="#B5DED9", va="center")

ax2.text(1.5, 89.2, "一、 算子内部四级代码流水线与门控决策框图 (Code Pipeline & Decision Gates)",
         fontsize=12.0, fontweight="bold", color="#103D52", va="center")

# Stage 1
draw_box(ax2, 1.5, 54.0, 21.0, 33.0, "#F8FAFC", "#94A3B8", lw=1.4)
draw_box(ax2, 1.5, 82.0, 21.0, 5.0, "#174B67", "#174B67", lw=1.0)
ax2.text(12.0, 84.5, "Stage 1: 量纲、频带与阶次门控", fontsize=10.5, fontweight="bold", color="#FFFFFF", ha="center", va="center")
ax2.text(12.0, 79.5, "前置证据准入校验", fontsize=9.2, fontweight="bold", color="#0B716B", ha="center", va="center")

s1_env = [
    ("1. 加速度量纲与采样质量", "强制核验 acc_unit == 'm/s²' (拒绝 'g')\n禁止从截图单点 RMS 逆推包络谱"),
    ("2. 解调带奈奎斯特边界核验", "核验 0 < f_lo < f_hi < fs / 2\n高频解调必须具备对应的高采样率 fs"),
    ("3. 实测转频与轴承几何阶次", "必须同时具备实测 f_r 与经核实的\nbearing_orders (BPFO/BPFI/BSF/FTF)"),
]
cy2 = 75.8
for t_str, d_str in s1_env:
    draw_box(ax2, 2.7, cy2 - 6.2, 18.6, 6.2, "#FFFFFF", "#CBD5E1", lw=1.0, radius=0.8)
    ax2.text(3.5, cy2 - 1.6, t_str, fontsize=8.8, fontweight="bold", color="#0F172A", va="center")
    ax2.text(3.5, cy2 - 4.3, d_str, fontsize=7.8, color="#475569", va="center")
    cy2 -= 7.3

draw_arrow(ax2, 22.7, 70.5, 25.3, 70.5, "#174B67", lw=1.8, label="acc(t)", lx=24.0, ly=73.0)

# Stage 2
draw_box(ax2, 25.5, 54.0, 26.0, 33.0, "#F8FAFC", "#128783", lw=1.6)
draw_box(ax2, 25.5, 82.0, 26.0, 5.0, "#128783", "#128783", lw=1.0)
ax2.text(38.5, 84.5, "Stage 2: 零相移带通与Hilbert包络", fontsize=10.5, fontweight="bold", color="#FFFFFF", ha="center", va="center")
ax2.text(38.5, 79.5, "envelope(w, fs, [f_lo, f_hi])", fontsize=9.2, fontweight="bold", color="#0B716B", ha="center", va="center")

draw_box(ax2, 26.8, 71.5, 23.4, 6.0, "#FFFFFF", "#0D6E6E", lw=1.1, radius=0.8)
ax2.text(27.6, 75.4, "1. 4阶 Butterworth 零相移 SOS 带通滤波", fontsize=8.8, fontweight="bold", color="#0D6E6E", va="center")
ax2.text(27.6, 72.9, "sos = butter(4, [f_lo, f_hi], fs=fs, output='sos')\nfiltered = sosfiltfilt(sos, a) (消除相位畸变)", fontsize=7.7, color="#1E293B", va="center")

draw_box(ax2, 26.8, 63.8, 23.4, 6.4, "#E6F4F1", "#0D6E6E", lw=1.1, radius=0.8)
ax2.text(27.6, 68.1, "2. 宽带与解调带内双 RMS 独立保留", fontsize=8.8, fontweight="bold", color="#0D6E6E", va="center")
ax2.text(27.6, 65.4, "broadband_rms = sqrt(mean(a²))\nband_rms = sqrt(mean(filtered²)) (评估共振带能量占比)", fontsize=7.7, color="#0F172A", va="center")

draw_box(ax2, 26.8, 55.4, 23.4, 7.0, "#DBEAFE", "#2563EB", lw=1.1, radius=0.8)
ax2.text(27.6, 60.3, "3. Hilbert 解析幅值包络与 Hann 周期图", fontsize=8.8, fontweight="bold", color="#1E40AF", va="center")
ax2.text(27.6, 57.3, "env = |hilbert(filtered)|; env_dc = env - mean(env)\n(f_env, psd_env) = periodogram(env_dc, window='hann')", fontsize=7.7, color="#1E3A8A", va="center")

draw_arrow(ax2, 51.7, 70.5, 54.3, 70.5, "#128783", lw=1.8, label="PSD_env", lx=53.0, ly=73.0)

# Stage 3
draw_box(ax2, 54.5, 54.0, 22.0, 33.0, "#F8FAFC", "#174B67", lw=1.5)
draw_box(ax2, 54.5, 82.0, 22.0, 5.0, "#174B67", "#174B67", lw=1.0)
ax2.text(65.5, 84.5, "Stage 3: 靶频峰值与环形背景 dB", fontsize=10.5, fontweight="bold", color="#FFFFFF", ha="center", va="center")
ax2.text(65.5, 79.5, "bearing_metrics() 核心算法", fontsize=9.2, fontweight="bold", color="#0B716B", ha="center", va="center")

draw_box(ax2, 55.7, 71.2, 19.6, 6.4, "#FEF3C7", "#D97706", lw=1.1, radius=0.8)
ax2.text(56.5, 75.6, "门控 G3 · 调制带宽与背景窗可行性", fontsize=8.6, fontweight="bold", color="#92400E", va="center")
ax2.text(56.5, 72.8, "target = k·f_r; w = max(2·df, 0.01·target)\n要求 target > 6w 且 target+w < (f_hi - f_lo)", fontsize=7.6, color="#78350F", va="center")

draw_box(ax2, 55.7, 63.2, 19.6, 6.8, "#FFFFFF", "#CBD5E1", lw=1.0, radius=0.8)
ax2.text(56.5, 68.0, "峰值搜索窗 vs 环形隔离背景窗", fontsize=8.8, fontweight="bold", color="#0F172A", va="center")
ax2.text(56.5, 65.1, "峰值窗: |f - target| <= w  -> P_peak = max()\n背景窗: 2w <= |f - target| <= 6w -> P_bg = median()", fontsize=7.6, color="#475569", va="center")

draw_box(ax2, 55.7, 55.4, 19.6, 6.6, "#E6F4F1", "#0D6E6E", lw=1.1, radius=0.8)
ax2.text(56.5, 60.0, "对数分贝比 (Local Peak-to-Median)", fontsize=8.6, fontweight="bold", color="#0D6E6E", va="center")
ax2.text(56.5, 57.2, "dB = round(10 * log10(P_peak / P_bg), 2)\n中位数环形窗可免疫邻近离散谐波污染", fontsize=7.6, color="#0F172A", va="center")

draw_arrow(ax2, 76.7, 70.5, 79.3, 70.5, "#174B67", lw=1.8, label="靶频 dB", lx=78.0, ly=73.0)

# Stage 4
draw_box(ax2, 79.5, 54.0, 19.0, 33.0, "#F8FAFC", "#0F172A", lw=1.5)
draw_box(ax2, 79.5, 82.0, 19.0, 5.0, "#0F172A", "#0F172A", lw=1.0)
ax2.text(89.0, 84.5, "Stage 4: 非确诊证据分级契约", fontsize=10.5, fontweight="bold", color="#FFFFFF", ha="center", va="center")
ax2.text(89.0, 79.5, "BearingEnvelopeResult", fontsize=9.2, fontweight="bold", color="#0B716B", ha="center", va="center")

draw_box(ax2, 80.6, 69.5, 16.8, 8.0, "#FEF3C7", "#D97706", lw=1.1, radius=0.8)
ax2.text(81.3, 75.5, "反过度推断铁律 (无确诊分支)", fontsize=8.6, fontweight="bold", color="#92400E", va="center")
ax2.text(81.3, 71.8, "• 高 dB: 记录“检出调制分量，待复核”\n• 低 dB: 记录“本次未见清晰特征，\n  不能排除部件损伤” (禁用故障概率%)", fontsize=7.5, color="#78350F", va="center")

draw_box(ax2, 80.6, 55.4, 16.8, 12.8, "#E6F4F1", "#128783", lw=1.2, radius=0.8)
ax2.text(81.3, 66.2, "输出 JSON 契约字段", fontsize=8.8, fontweight="bold", color="#0D6E6E", va="center")
ax2.text(81.3, 60.2, "• band_hz: [1650, 2550]\n• broadband_rms_m_s2: 0.7755\n• band_rms_m_s2: 0.7637\n• targets:\n  BPFO: {105.0Hz, 43.09 dB}\n  BPFI: {171.5Hz,  6.13 dB}\n  BSF:  { 73.5Hz,  1.98 dB}\n  FTF:  { 14.0Hz,  4.86 dB}",
         fontsize=7.5, color="#0F172A", va="center")

# Section B & C
ax2.text(1.5, 50.8, "二、 算子代码实时运行验证：6 大典型边界场景输入/输出实录 (Live Function Execution Trace)",
         fontsize=12.0, fontweight="bold", color="#103D52", va="center")
ax2.text(64.5, 50.8, "三、 靶频峰值窗 (±w) 与环形背景中位数窗 (2w~6w) 实测包络谱",
         fontsize=12.0, fontweight="bold", color="#103D52", va="center")

for idx, (c_title, c_in, res_obj, border_c, bg_c) in enumerate(bearing_cases):
    cx = col_xs[idx % 2]
    cy = row_ys[idx // 2]
    draw_box(ax2, cx, cy, card_w, card_h, "#FFFFFF", border_c, lw=1.4, radius=0.9)
    draw_box(ax2, cx, cy + card_h - 3.2, card_w, 3.2, bg_c, border_c, lw=1.0, radius=0.6)
    ax2.text(cx + 0.8, cy + card_h - 1.6, c_title, fontsize=8.8, fontweight="bold", color=border_c, va="center")
    ax2.text(cx + 0.8, cy + card_h - 5.4, c_in, fontsize=7.6, color="#334155", va="center")

    if res_obj.targets:
        bpfo_d = res_obj.targets["BPFO"]["local_peak_to_median_db"]
        bpfi_d = res_obj.targets["BPFI"]["local_peak_to_median_db"]
        bsf_d = res_obj.targets["BSF"]["local_peak_to_median_db"]
        out_l1 = f"实测输出 -> BPFO={bpfo_d:.2f}dB | BPFI={bpfi_d:.2f}dB | BSF={bsf_d:.2f}dB"
        sum_short = res_obj.evidence_summary
        if len(sum_short) > 35:
            sum_short = sum_short[:34] + "…"
        out_l2 = f"宽带/带内RMS: {res_obj.broadband_rms_m_s2:.2f}/{res_obj.band_rms_m_s2:.2f} m/s² | {sum_short}"
    else:
        miss_txt = res_obj.missing_evidence[0] if res_obj.missing_evidence else "参数拦截"
        if len(miss_txt) > 30:
            miss_txt = miss_txt[:29] + "…"
        out_l1 = f"实测输出 -> status='{res_obj.status}' | targets={{}} (阻断包络计算)"
        out_l2 = f"拦截原因: {miss_txt}"

    ax2.text(cx + 0.8, cy + 4.1, out_l1, fontsize=7.9, fontweight="bold", color=border_c, va="center")
    ax2.text(cx + 0.8, cy + 1.8, out_l2, fontsize=7.5, color="#0F172A", va="center")

# Right Bottom Subplot for Diagram 2: Envelope Spectrum around BPFO = 105 Hz showing Peak Window & Background Annulus
ax2_sub = fig2.add_axes([0.66, 0.06, 0.31, 0.41])
ef, ep, _, _ = envelope(acc_v, 8192, [1650, 2550])
m_e = (ef >= 10) & (ef <= 200)
ep_db = 10.0 * np.log10(np.maximum(ep[m_e], 1e-14))
ax2_sub.plot(ef[m_e], ep_db, color="#123B50", lw=1.2, label="包络功率谱密度 (dB)")

# Highlight BPFO = 105 Hz Peak Window [103.95, 106.05] and Background Annulus [98.7, 102.9] U [107.1, 111.3]
t_bpfo = 105.0
w_bpfo = max(2 * ef[1], 0.01 * t_bpfo) * 2.5  # Slightly widened for visual clarity on 10..200Hz axis
ax2_sub.axvspan(t_bpfo - w_bpfo, t_bpfo + w_bpfo, color="#0D6E6E", alpha=0.30, label="峰值搜索窗 (|f - 105| <= w)")
ax2_sub.axvspan(t_bpfo - 5 * w_bpfo, t_bpfo - 2 * w_bpfo, color="#D97706", alpha=0.22, label="环形背景中位数窗 (2w ~ 6w)")
ax2_sub.axvspan(t_bpfo + 2 * w_bpfo, t_bpfo + 5 * w_bpfo, color="#D97706", alpha=0.22)

for t_name, t_freq in [("FTF (14Hz)", 14.0), ("BSF (73.5Hz)", 73.5), ("BPFO (105Hz)", 105.0), ("BPFI (171.5Hz)", 171.5)]:
    ax2_sub.axvline(t_freq, color="#128783", ls="--", lw=1.0, alpha=0.75)

ax2_sub.annotate("BPFO = 105.0 Hz\n峰值/背景中位数 = +43.09 dB\n(仅提示显著调制，无确诊分支)", xy=(105.0, -14),
                 xytext=(24, -18), arrowprops=dict(arrowstyle="->", color="#0D6E6E", lw=1.2),
                 fontsize=7.8, fontweight="bold", color="#0D6E6E")
ax2_sub.annotate("环形背景中位数基线 (-57 dB)\n隔离中心谱峰防止自抬升", xy=(114, -57),
                 xytext=(116, -36), arrowprops=dict(arrowstyle="->", color="#B45309", lw=1.1),
                 fontsize=7.6, fontweight="bold", color="#B45309")

ax2_sub.set_xlim(10, 200)
ax2_sub.set_ylim(-105, 0)
ax2_sub.set_xlabel("包络解调频率 f_env (Hz)  [带通: 1650–2550 Hz, df = 0.5 Hz]", fontsize=8.8, color="#1E293B")
ax2_sub.set_ylabel("包络功率谱密度 (dB, ref 1 (m/s²)²/Hz)", fontsize=8.8, color="#1E293B")
ax2_sub.tick_params(labelsize=8.0)
ax2_sub.spines["top"].set_visible(False)
ax2_sub.spines["right"].set_visible(False)
ax2_sub.grid(True, linestyle="--", alpha=0.3)
ax2_sub.legend(loc="lower right", fontsize=7.2, framealpha=0.9)

fig2_v3_path = V3_ROOT / "figures/08_bearing_envelope_operator_diagram.png"
fig2_out_path = OUT_DIR / "bearing_envelope_operator_block_diagram.png"
fig2.savefig(str(fig2_v3_path), dpi=200, facecolor="white")
fig2.savefig(str(fig2_out_path), dpi=200, facecolor="white")
plt.close(fig2)
print(f"Saved Operator 03 diagram: {fig2_out_path}")

# Update `CMS_Agent_V3/开始阅读.html` to include all three operator block diagrams (06, 07, 08)
html_p = V3_ROOT / "开始阅读.html"
html_s = html_p.read_text(encoding="utf-8")
extra_figs_html = (
    '<figure><a href="figures/07_order_energy_operator_diagram.png">'
    '<img src="figures/07_order_energy_operator_diagram.png" alt="算子02 阶次能量算子代码功能与6大分支实测演示框图">'
    '</a><figcaption>算子 02（src/order_energy_operator.py）Hann 周期图总频带分母积分、分辨率门控及 6 大边界用例实测输出框图。</figcaption></figure>'
    '<figure><a href="figures/08_bearing_envelope_operator_diagram.png">'
    '<img src="figures/08_bearing_envelope_operator_diagram.png" alt="算子03 轴承包络算子代码功能与6大分支实测演示框图">'
    '</a><figcaption>算子 03（src/bearing_envelope_operator.py）4 阶零相移带通、Hilbert 包络、环形背景中位数 dB 及非确诊契约演示框图。</figcaption></figure>'
)
if "07_order_energy_operator_diagram.png" not in html_s:
    html_s = html_s.replace(
        '</section><section id="demo">',
        f'{extra_figs_html}</section><section id="demo">'
    )
    html_p.write_text(html_s, encoding="utf-8")

# Copy new operator Python files to OUT_DIR for Canvas viewing
shutil.copy2(str(V3_ROOT / "src/order_energy_operator.py"), str(OUT_DIR / "order_energy_operator.py"))
shutil.copy2(str(V3_ROOT / "src/bearing_envelope_operator.py"), str(OUT_DIR / "bearing_envelope_operator.py"))

# Run full V3 regression suite
subprocess.run(["python3", str(V3_ROOT / "src/replay.py")], cwd=str(V3_ROOT), check=True)
subprocess.run(["python3", str(V3_ROOT / "src/figures.py")], cwd=str(V3_ROOT), check=True)
subprocess.run(["python3", str(V3_ROOT / "src/check.py")], cwd=str(V3_ROOT), check=True)

# Package updated `CMS_Agent_V3.zip`
v3_zip_out = OUT_DIR / "CMS_Agent_V3.zip"
with zipfile.ZipFile(str(v3_zip_out), "w", zipfile.ZIP_DEFLATED) as zf:
    for root, _, files in os.walk(str(V3_ROOT)):
        for f in sorted(files):
            if f.endswith(".pyc") or "__pycache__" in root:
                continue
            full_p = os.path.join(root, f)
            rel_p = os.path.relpath(full_p, str(V3_ROOT.parent))
            zf.write(full_p, arcname=rel_p)

print(f"Successfully packaged updated V3 archive with Operators 01, 02, 03: {v3_zip_out}")
