"""为版本包写入定量对比和 122 类迁移路由矩阵。"""
import csv
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "v40_validation"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    file = ROOT / "reports" / "v40_regression_summary.json"
    d = json.loads(file.read_text(encoding="utf-8"))
    shutil.copy2(file, OUT / "V40回归结构化结果.json")
    r = d["hotfan_measured"]
    old, new = r["v36"], r["v40"]
    station = new["stationarity"]
    axis = station["representative_axis"]
    left, right = new["analysis_windows_s"][axis]
    b = new["blind_bearing"]
    k = new["kinematics"]
    peak = next(row for row in new["midband_peaks"] if row["axis"] == "A" and row["coupled"] and abs(row["frequency_hz"] - 658.4) < 1)
    sides = " / ".join(f"{p['frequency_hz']:.2f}" for p in peak["sidebands"])
    top = "、".join(h["name_zh"] for h in r["v40_rankings"][:2])
    old_band = "–".join(str(round(x)) for x in old["bearing_band_hz"])
    old_speed = " / ".join(f"{old['wave_speed_rms_mm_s'][a]:.3f}" for a in "AHV")
    old_acc = " / ".join(f"{old['wave_acc_rms_m_s2'][a]:.2f}" for a in "AHV")
    lines = [
        "# 热风机电机负载端实测对比", "",
        "V3.6 与 V4.0 使用同一组三轴 CSV，各 32,768 点，采样率 26,640.65 Hz。没有原始 48 小时数值趋势。"
        "谷值与峰值取任务材料的幅值参考，H–V 相位以案例描述中的同窗同步为输入前提。", "",
        "| 复核项 | V3.6 | V4.0 |",
        "| --- | --- | --- |",
        f"| 全窗速度 RMS A/H/V（mm/s） | {old_speed} | 保留原测值，稳态特征另算 |",
        f"| 全窗加速度 RMS A/H/V（m/s²） | {old_acc} | 保留原测值 |",
        f"| 工况分段 | 整窗频谱 | 脊线漂移 {station['speed_ramp_pct']:.2f}%，稳态窗 {left:.3f}–{right:.3f} s |",
        f"| 高频双轨筛查 | {old_band} Hz，带内峭度 {old['bearing_band_kurtosis']:.2f}，旧门控未触发 | "
        f"三轴 3500–4800 Hz 均通过 B 轨；融合基频 {b['candidate_impact_freq_hz']:.2f} Hz，约 {new['bearing_geometry_check']['envelope_order']:.3f}X |",
        f"| 定向约束证据 | A/径向 {old['tri_axial_ratio']:.3f}，R6 未触发 | A 轴 2X/1X {k['axial_2x_1x_ratio']:.3f}，"
        f"H–V {k['phase_hv_deg']:.2f}°，R6 命中 |",
        f"| 中频边带 | 全窗峰值 {peak['full_window_peak_m_s2']:.2f} m/s² | {peak['frequency_hz']:.2f} Hz、"
        f"{peak['peak_m_s2']:.2f} m/s²，边带 {sides} Hz，约 {peak['envelope_multiplier']} 倍包络基频 |",
        f"| 候选排序 | 风机气动脉动／叶频候选首位 | 前两位为 {top}；气动候选反证扣 35 分 |",
        "| 竞争与维保 | 通用规则维保 | 保留 4 极变频 2fL 竞争解释，优先核对台账和批准的停机滑行记录，补采高幅值工况 |",
        "", "## 分轴高频证据", "",
        "| 轴 | 带内峭度 | 包络基频 Hz | 谐波数 | 周期 ms | 自相关最高值 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for axis, row in b["axis_results"].items():
        period = next(p["lag_ms"] for p in row["autocorrelation_peaks"] if p["order"] == 1)
        lines.append(f"| {axis} | {row['band_kurtosis']:.2f} | {row['candidate_impact_freq_hz']:.2f} | "
                     f"{len(row['harmonic_hits'])} | {period:.2f} | {row['autocorr_max']:.3f} |")
    lines += ["", f"所选共振带质心分离 {b['centroid_spread_hz']:.0f} Hz。中频峰与包络谐波关联以及多轴同现均来自同一抓拍窗。",
              "", "前两位为工程复核候选。轴承几何、极数、实测电频与峰值工况波形可帮助更新竞争判断。", ""]
    (OUT / "热风机实测_V36与V40对比.md").write_text("\n".join(lines), encoding="utf-8")
    profiles = json.loads((ROOT / "data/fault_hypothesis_kb/equipment_122_profiles.json").read_text(encoding="utf-8"))
    with (OUT / "122类设备_V40适配矩阵.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["模板编号", "CMS 设备名", "设备族群", "V4 部件范围", "证据核对", "必补先验", "适用边界", "可用机理编码"])
        for p in profiles["profiles"]:
            writer.writerow([p["template_id"], p["raw_type"], p["family"], " | ".join(p["v40_component_scopes"]),
                " | ".join(p["v40_evidence_focus"]), " | ".join(p["v40_prior_fields"]), p["v40_scope_note"],
                " | ".join(p["applicable_hypothesis_ids"])])


if __name__ == "__main__":
    main()
