"""Multi-Evidence Fusion & Competing Adjudication Engine for 2TS Wind Main Bearings.

Evaluates 5 specialized hypotheses:
  1. Roller Surface Micro-spalling (2xBSF + FTF sidebands + load-zone dominance)
  2. Inner Ring Creep / Skidding (broadband HF friction + flat AC + negative slip drift + axial/temp cues)
  3. 2TS Axial Preload Loss / Negative Clearance Degradation (axial 1X/3P elevation)
  4. Gearbox Stage-1 Planetary Crosstalk (rear-dominant + gearbox mesh order match)
  5. Stress-Release / Random Gust Wavefront Artifact (coincident multi-ch bursts suppressed)
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from .bearing_kinematics import compute_all_bearings_kinematics
from .regime_binning import evaluate_regime_deviation
from .signal_operators import (
    audit_low_speed_window,
    build_shaft_phase,
    compute_angular_envelope_and_csc,
    detect_and_mask_wavefronts,
    extract_low_freq_order_amplitudes,
    select_adaptive_hf_band,
)


def _match_order_peak(
    orders: np.ndarray,
    amp: np.ndarray,
    csc: np.ndarray,
    target_order: float,
    tol_pct: float = 2.5,
    allow_negative_slip_pct: float = 5.0,
) -> Dict[str, Any]:
    """Search around target kinematic order, capturing exact match or negative slip drift."""
    lo = target_order * (1.0 - max(tol_pct, allow_negative_slip_pct) / 100.0)
    hi = target_order * (1.0 + tol_pct / 100.0)
    mask = (orders >= lo) & (orders <= hi)
    if not np.any(mask):
        return {"found": False, "peak_order": None, "amp": 0.0, "csc": 0.0, "drift_pct": 0.0}

    sub_o = orders[mask]
    sub_a = amp[mask]
    sub_c = csc[mask]
    idx = int(np.argmax(sub_a))
    peak_o = float(sub_o[idx])
    drift_pct = (peak_o - target_order) / target_order * 100.0
    med = float(np.median(amp)) + 1e-12
    snr_ratio = float(sub_a[idx]) / med

    return {
        "found": snr_ratio >= 2.8 and float(sub_c[idx]) >= 0.45,
        "peak_order": round(peak_o, 3),
        "amp": round(float(sub_a[idx]), 4),
        "csc": round(float(sub_c[idx]), 3),
        "snr_ratio": round(snr_ratio, 2),
        "drift_pct": round(drift_pct, 2),
    }


def _check_sidebands(
    orders: np.ndarray,
    amp: np.ndarray,
    center_order: float,
    mod_order: float,
    tol: float = 0.20,
) -> bool:
    med = float(np.median(amp)) + 1e-12
    hits = 0
    for sign in (-1.0, 1.0):
        target = center_order + sign * mod_order
        mask = np.abs(orders - target) <= tol
        if np.any(mask) and float(np.max(amp[mask])) >= 2.0 * med:
            hits += 1
    return hits >= 1


def run_wind_2ts_diagnosis(
    signals: Dict[str, np.ndarray],
    fs_hz: float,
    profile: Dict[str, Any],
    hypotheses_kb: Dict[str, Any],
    maintenance_kb: Dict[str, Any],
    rpm_series: Optional[np.ndarray] = None,
    mean_rpm: Optional[float] = None,
    scada: Optional[Dict[str, float]] = None,
    historical_samples: Optional[List[Dict[str, Any]]] = None,
    phase_series: Optional[np.ndarray] = None,
    validated_audit: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Execute full 8-channel 2TS main bearing diagnostic pipeline."""
    params = profile.get("algorithm_params", {})
    topo = profile.get("channel_topology", [])
    topo_map = {item["channel_id"]: item for item in topo}
    scada = scada or {}
    historical_samples = historical_samples or []

    # 1. R0 low-speed revolution & signal quality audit
    r0 = validated_audit or audit_low_speed_window(
        signals=signals,
        fs_hz=fs_hz,
        rpm_series=rpm_series,
        mean_rpm=mean_rpm or scada.get("rpm"),
        min_revolutions=float(params.get("min_revolutions_required", 5.0)),
    )

    # 2. Kinematics for all bearing rows (front d1500, rear d1350, or any migrated bearing)
    kinematics = compute_all_bearings_kinematics(profile)
    if not r0["passed"]:
        return {"risk_level": "数据准入未通过", "summary": r0.get("reason", "请按准入校验结果补采。"),
                "r0_audit": r0, "kinematics": kinematics, "spatial_localization": {},
                "wavefront_stats": {}, "regime_assessment": {}, "hypotheses": [],
                "maintenance_plan": {}, "visual_evidence": {}}

    # 3. 8-channel synchronous wavefront / stress-release masking
    hf_search = tuple(params.get("hf_search_band_hz", [1000.0, 8000.0]))
    spatial_coverage = set(signals) == set(topo_map)
    if spatial_coverage:
        cleaned_signals, wf_stats = detect_and_mask_wavefronts(
            signals=signals,
            fs_hz=fs_hz,
            channel_topology=topo,
            hf_band=(float(hf_search[0]), float(hf_search[1])),
            sync_window_ms=float(params.get("wavefront_sync_window_ms", 2.0)),
            min_channel_ratio=float(params.get("wavefront_min_channel_ratio", 0.75)),
            spike_sigma=float(params.get("wavefront_spike_sigma", 5.0)),
            load_zone_dominance_ratio=float(params.get("load_zone_dominance_ratio", 1.45)),
        )
    else:
        cleaned_signals = signals
        wf_stats = {"wavefront_event_count": 0, "masked_sample_pct": 0.0,
                    "coverage_note": "同步拓扑不完整，波阵面掩码和跨轴承定位未执行。"}

    n_samples = min(len(v) for v in cleaned_signals.values())
    eff_rpm = float(r0.get("mean_rpm") or mean_rpm or scada.get("rpm") or 10.0)
    rev_cum = phase_series if phase_series is not None else build_shaft_phase(n_samples, fs_hz, rpm_series, eff_rpm)

    # 4. Select adaptive HF band on primary load-zone channel(s) & compute per-channel features
    load_chs = [c for c in cleaned_signals if topo_map.get(c, {}).get("is_load_zone", False)]
    ref_ch = load_chs[0] if load_chs else next(iter(cleaned_signals))
    if len(load_chs) > 1:
        # Pick the load-zone channel with higher HF energy as adaptive band selector
        ref_ch = max(load_chs, key=lambda c: float(np.std(cleaned_signals[c])))

    best_band, _ = select_adaptive_hf_band(
        cleaned_signals[ref_ch],
        fs_hz=fs_hz,
        search_band=(float(hf_search[0]), float(hf_search[1])),
    )

    pts_per_rev = int(params.get("cot_points_per_rev", 2048))
    ch_features: Dict[str, Dict[str, Any]] = {}
    ch_lf_orders: Dict[str, Dict[str, float]] = {}

    for ch, arr in cleaned_signals.items():
        ch_features[ch] = compute_angular_envelope_and_csc(
            arr,
            fs_hz=fs_hz,
            rev_cumulative=rev_cum,
            hf_band=best_band,
            points_per_rev=pts_per_rev,
        )
        ch_lf_orders[ch] = extract_low_freq_order_amplitudes(arr, rev_cum, target_orders=(1.0, 3.0))

    # 5. Spatial localization across Front/Rear x Load-Zone/Non-Load-Zone/Axial
    bearing_ids = [b["bearing_id"] for b in profile.get("bearings", [])
                   if any(t["bearing_id"] == b["bearing_id"] and t["channel_id"] in cleaned_signals for t in topo)]
    spatial_summary: Dict[str, Any] = {"per_channel_hf_rms": {}, "per_bearing": {}}
    for ch, feat in ch_features.items():
        spatial_summary["per_channel_hf_rms"][ch] = feat["hf_rms"]

    for bid in bearing_ids:
        b_chs = [c for c in cleaned_signals if topo_map.get(c, {}).get("bearing_id") == bid]
        lz_chs = [c for c in b_chs if topo_map.get(c, {}).get("is_load_zone", False)]
        nlz_chs = [c for c in b_chs if topo_map.get(c, {}).get("direction") in ("radial_vertical", "radial_horizontal")]
        ax_chs = [c for c in b_chs if topo_map.get(c, {}).get("direction") == "axial"]

        lz_rms = float(np.mean([ch_features[c]["hf_rms"] for c in lz_chs])) if lz_chs else 0.0
        lz_floor = float(np.mean([ch_features[c]["hf_floor"] for c in lz_chs])) if lz_chs else 0.0
        nlz_rms = float(np.mean([ch_features[c]["hf_rms"] for c in nlz_chs])) if nlz_chs else 1e-9
        ax_1x = float(np.mean([ch_lf_orders[c]["1X"] for c in ax_chs])) if ax_chs else 0.0
        ax_3p = float(np.mean([ch_lf_orders[c]["3X"] for c in ax_chs])) if ax_chs else 0.0
        rad_1x = float(np.mean([ch_lf_orders[c]["1X"] for c in (lz_chs + nlz_chs)])) if (lz_chs + nlz_chs) else 1e-9

        spatial_summary["per_bearing"][bid] = {
            "load_zone_hf_rms": round(lz_rms, 4),
            "load_zone_hf_floor": round(lz_floor, 4),
            "non_load_zone_hf_rms": round(nlz_rms, 4),
            "load_zone_gradient": round(lz_rms / (nlz_rms + 1e-9), 2),
            "axial_1x_amp": round(ax_1x, 4),
            "axial_3p_amp": round(ax_3p, 4),
            "axial_to_radial_1x": round(ax_1x / (rad_1x + 1e-9), 2),
            "primary_load_channel": lz_chs[0] if lz_chs else (b_chs[0] if b_chs else None),
        }

    # Determine dominant bearing row by load-zone HF RMS
    dom_bid = max(
        bearing_ids,
        key=lambda bid: spatial_summary["per_bearing"][bid]["load_zone_hf_rms"],
    )
    other_bids = [b for b in bearing_ids if b != dom_bid]
    dom_rms = spatial_summary["per_bearing"][dom_bid]["load_zone_hf_rms"]
    other_rms = max([spatial_summary["per_bearing"][b]["load_zone_hf_rms"] for b in other_bids], default=1e-9)
    front_rear_ratio = round(dom_rms / (other_rms + 1e-9), 2)
    spatial_summary["dominant_bearing_id"] = dom_bid if spatial_coverage else None
    spatial_summary["dominant_to_other_ratio"] = front_rear_ratio if spatial_coverage else None

    # 6. 2D (RPM x Power) Regime Binning evaluation
    cur_metrics = {
        f"{bid}_hf_rms": spatial_summary["per_bearing"][bid]["load_zone_hf_rms"]
        for bid in bearing_ids
    }
    cur_metrics.update({
        f"{bid}_hf_floor": spatial_summary["per_bearing"][bid]["load_zone_hf_floor"]
        for bid in bearing_ids
    })
    regime = evaluate_regime_deviation(
        current_rpm=eff_rpm,
        current_power_mw=scada.get("active_power_mw"),
        current_metrics=cur_metrics,
        historical_samples=historical_samples,
        rpm_edges=params.get("rpm_bin_edges", [5.0, 7.0, 9.0, 11.0, 13.0, 15.0, 18.0]),
        power_edges=params.get("power_bin_edges_mw", [0.0, 1.5, 3.0, 4.5, 6.0, 8.5]),
    )

    # 7. Order matching & competing hypothesis adjudication
    dom_ch = spatial_summary["per_bearing"][dom_bid]["primary_load_channel"] or ref_ch
    dom_feat = ch_features[dom_ch]
    dom_kin = kinematics.get(dom_bid, {})
    tol_pct = float(params.get("order_match_tolerance_pct", 2.5))
    slip_thresh = float(params.get("slip_drift_threshold_pct", -1.2))
    lz_dom_thresh = float(params.get("load_zone_dominance_ratio", 1.45))

    order_matches: Dict[str, Any] = {}
    if dom_kin.get("orders"):
        for k_name in ("2xBSF", "BPFO", "BPFI", "FTF"):
            target = float(dom_kin["orders"][k_name])
            m = _match_order_peak(
                dom_feat["orders"],
                dom_feat["envelope_order_amp"],
                dom_feat["csc_coherence"],
                target_order=target,
                tol_pct=tol_pct,
            )
            if k_name == "2xBSF" and m["found"]:
                m["has_ftf_sidebands"] = _check_sidebands(
                    dom_feat["orders"],
                    dom_feat["envelope_order_amp"],
                    center_order=float(m["peak_order"]),
                    mod_order=float(dom_kin["orders"]["FTF"]),
                )
            order_matches[k_name] = m

    # Check gearbox stage-1 planetary crosstalk
    gbx_cfg = profile.get("drivetrain_crosstalk", {})
    gbx_orders = list(gbx_cfg.get("known_interference_orders", []))
    if gbx_cfg.get("stage1_ring_teeth") and float(gbx_cfg["stage1_ring_teeth"]) not in gbx_orders:
        gbx_orders.append(float(gbx_cfg["stage1_ring_teeth"]))
    gbx_adj_bid = gbx_cfg.get("adjacent_bearing_id", "rear")

    gbx_hit: Optional[Dict[str, Any]] = None
    for g_ord in gbx_orders:
        gm = _match_order_peak(
            dom_feat["orders"],
            dom_feat["envelope_order_amp"],
            dom_feat["csc_coherence"],
            target_order=float(g_ord),
            tol_pct=tol_pct,
            allow_negative_slip_pct=tol_pct,
        )
        if gm["found"]:
            gbx_hit = {"gearbox_order": g_ord, **gm}
            break

    # Score hypotheses
    kb_map = {h["id"]: h for h in hypotheses_kb.get("hypotheses", [])}
    candidates: List[Dict[str, Any]] = []

    dom_lz_grad = spatial_summary["per_bearing"][dom_bid]["load_zone_gradient"]
    dom_z_rms = regime["z_scores"].get(f"{dom_bid}_hf_rms")
    dom_z_floor = regime["z_scores"].get(f"{dom_bid}_hf_floor")
    dom_ax_ratio = spatial_summary["per_bearing"][dom_bid]["axial_to_radial_1x"]
    dom_ax_3p = spatial_summary["per_bearing"][dom_bid]["axial_3p_amp"]

    # (A) Roller Micro-spalling
    m_2bsf = order_matches.get("2xBSF", {})
    m_bpfo = order_matches.get("BPFO", {})
    m_bpfi = order_matches.get("BPFI", {})
    spall_score = 0.0
    spall_ev: List[str] = []
    if dom_lz_grad >= lz_dom_thresh:
        spall_score += 28.0
        spall_ev.append(f"{dom_kin.get('label', dom_bid)} 7点承载区高频能量显著高于非承载区（梯度 {dom_lz_grad:.2f}x）")
    if front_rear_ratio >= 1.35:
        spall_score += 12.0
        spall_ev.append(f"前后列承载区衰减比 {front_rear_ratio:.2f}x，损伤定位于 {dom_kin.get('label', dom_bid)}")
    if m_2bsf.get("found"):
        spall_score += 40.0
        sb_txt = "并检出 ±FTF 承载区调制边带" if m_2bsf.get("has_ftf_sidebands") else ""
        spall_ev.append(
            f"角域包络/CSC 锁定 2×BSF 实测 {m_2bsf['peak_order']}X（理论 {dom_kin['orders']['2xBSF']}X，CSC={m_2bsf['csc']}）{sb_txt}"
        )
    elif m_bpfo.get("found") or m_bpfi.get("found"):
        hit_k = "BPFO" if m_bpfo.get("found") else "BPFI"
        hm = order_matches[hit_k]
        spall_score += 32.0
        spall_ev.append(f"角域包络/CSC 锁定 {hit_k} 实测 {hm['peak_order']}X（CSC={hm['csc']}）")
    if dom_z_floor is not None and dom_z_floor >= 2.5:
        spall_score += 18.0
        spall_ev.append(f"同工况分箱 HF 底噪 Z-score = {dom_z_floor}（微剥落早期底噪抬升）")
    if spall_score >= 30.0:
        candidates.append({
            "id": "HYP_WIND_2TS_ROLLER_MICROSPALL",
            "name": kb_map["HYP_WIND_2TS_ROLLER_MICROSPALL"]["name"],
            "target_bearing": dom_kin.get("label", dom_bid),
            "score": round(min(spall_score, 98.0), 1),
            "evidence": "；".join(spall_ev) + "。",
        })

    # (B) Inner Ring Creep / Skidding
    creep_score = 0.0
    creep_ev: List[str] = []
    # Negative slip drift on FTF / BPFI / 2xBSF
    slip_drifts = [
        (k, order_matches[k]["drift_pct"])
        for k in ("FTF", "BPFI", "2xBSF")
        if order_matches.get(k, {}).get("found") and order_matches[k]["drift_pct"] <= slip_thresh
    ]
    if slip_drifts:
        creep_score += 35.0
        d_txt = "、".join(f"{k} 负漂移 {d:.1f}%" for k, d in slip_drifts)
        creep_ev.append(f"特征阶次出现持续负滑差（{d_txt}）")

    # Broadband HF friction noise with flat autocorrelation
    broadband_elevated = (
        (dom_z_floor is not None and dom_z_floor >= 2.5)
        or (dom_feat["hf_floor"] >= 0.35 and dom_feat["local_kurtosis"] < 4.0)
    )
    if broadband_elevated and dom_feat["ac_periodicity_peak"] < 0.18:
        creep_score += 30.0
        creep_ev.append(
            f"高频包络底噪抬升（HF floor={dom_feat['hf_floor']}，局部峭度={dom_feat['local_kurtosis']}）且自相关平坦（{dom_feat['ac_periodicity_peak']}），呈宽带连续摩擦打滑特征"
        )
    if regime["is_light_load_regime"] and broadband_elevated:
        creep_score += 12.0
        creep_ev.append(f"当前处于低速/轻载工况分箱（{regime['rpm_bin']} rpm），属圆锥滚子打滑高发区")
    if dom_ax_ratio >= 1.25:
        creep_score += 15.0
        creep_ev.append(f"12点轴向 1X 相对径向比达 {dom_ax_ratio:.2f}，提示轴向预紧退化伴随内圈微滑移")
    temp_diff = None
    if "front_temp_c" in scada and "rear_temp_c" in scada:
        temp_diff = abs(float(scada["front_temp_c"]) - float(scada["rear_temp_c"]))
        if temp_diff >= 8.0:
            creep_score += 14.0
            creep_ev.append(f"前后轴承温差达 {temp_diff:.1f} °C，存在单列摩擦发热异常")
    if creep_score >= 30.0:
        candidates.append({
            "id": "HYP_WIND_2TS_INNER_RING_CREEP",
            "name": kb_map["HYP_WIND_2TS_INNER_RING_CREEP"]["name"],
            "target_bearing": dom_kin.get("label", dom_bid),
            "score": round(min(creep_score, 96.0), 1),
            "evidence": "；".join(creep_ev) + "。",
        })

    # (C) 2TS Axial Preload Loss / Negative Clearance Degradation
    preload_score = 0.0
    preload_ev: List[str] = []
    if dom_ax_ratio >= 1.35:
        preload_score += 36.0
        preload_ev.append(f"12点轴向端面 1X/径向比达 {dom_ax_ratio:.2f}")
    if dom_ax_3p >= 0.45:
        preload_score += 24.0
        preload_ev.append(f"轴向 3P(叶片通过阶次)幅值抬升至 {dom_ax_3p:.3f}")
    neg_clr = profile.get("assembly_preload", {}).get("negative_clearance_mm")
    if preload_score >= 35.0:
        if neg_clr:
            preload_ev.append(f"本机设计负游隙 {neg_clr[0]}~{neg_clr[1]} mm，需重点核查轴向预紧松弛")
        candidates.append({
            "id": "HYP_WIND_2TS_PRELOAD_LOSS",
            "name": kb_map["HYP_WIND_2TS_PRELOAD_LOSS"]["name"],
            "target_bearing": dom_kin.get("label", dom_bid),
            "score": round(min(preload_score, 92.0), 1),
            "evidence": "；".join(preload_ev) + "。",
        })

    # (D) Gearbox Stage-1 Planetary Crosstalk
    if gbx_hit is not None or (dom_bid == gbx_adj_bid and dom_lz_grad < lz_dom_thresh and front_rear_ratio >= 1.4):
        gbx_score = 0.0
        gbx_ev: List[str] = []
        if gbx_hit is not None:
            gbx_score += 55.0
            gbx_ev.append(f"主导阶次 {gbx_hit['peak_order']}X 命中齿轮箱一级啮合阶次 {gbx_hit['gearbox_order']}X")
        if dom_bid == gbx_adj_bid and dom_lz_grad < lz_dom_thresh:
            gbx_score += 30.0
            gbx_ev.append(f"能量集中于邻近齿轮箱的{dom_kin.get('label', dom_bid)}，且无 7点承载区局部衰减梯度（{dom_lz_grad:.2f}x）")
        if gbx_score >= 30.0:
            candidates.append({
                "id": "HYP_WIND_2TS_GBX_CROSSTALK",
                "name": kb_map["HYP_WIND_2TS_GBX_CROSSTALK"]["name"],
                "target_bearing": dom_kin.get("label", dom_bid),
                "score": round(min(gbx_score, 95.0), 1),
                "evidence": "；".join(gbx_ev) + "。",
            })

    # (E) Wavefront / Stress-Release Artifact
    if wf_stats["wavefront_event_count"] > 0:
        wf_score = 25.0 + min(40.0, wf_stats["wavefront_event_count"] * 10.0)
        if not candidates:
            wf_score = max(wf_score, 72.0)
        candidates.append({
            "id": "HYP_WIND_2TS_WAVEFRONT_ARTIFACT",
            "name": kb_map["HYP_WIND_2TS_WAVEFRONT_ARTIFACT"]["name"],
            "target_bearing": "主轴承座整体(8通道同步)",
            "score": round(min(wf_score, 90.0), 1),
            "evidence": (
                f"8通道阵列检出 {wf_stats['wavefront_event_count']} 次同步宽带应力释放/外部冲击波阵面"
                f"（掩码占比 {wf_stats['masked_sample_pct']}%），已自动滤除，避免误触发轴承剥落报警。"
            ),
        })

    # Sort and strictly re-index from #1
    candidates.sort(key=lambda c: c["score"], reverse=True)
    for idx, c in enumerate(candidates, start=1):
        c["rank"] = idx
        if idx == 1 and c["score"] >= 55.0:
            c["tier"] = "首要候选"
        elif c["score"] >= 40.0:
            c["tier"] = "竞争假说"
        else:
            c["tier"] = "观察线索"

    # 8. Risk Level & 4-tier O&M Plan
    top = candidates[0] if candidates else None
    if top is None or top["id"] in ("HYP_WIND_2TS_WAVEFRONT_ARTIFACT", "HYP_WIND_2TS_GBX_CROSSTALK"):
        risk_level = "低风险（正常/外部干扰已隔离）"
        summary = (
            f"8通道波阵面滤除与角域分析完成（覆盖 {r0['revolutions']} 转，转速 {r0['mean_rpm']} rpm）。"
            + (f"首要识别为「{top['name']}」，未见明确主轴承滚子/滚道损伤。" if top else "未检出显著主轴承微剥落或内圈打滑特征。")
        )
    elif top["score"] >= 70.0 and (dom_z_rms is None or dom_z_rms >= 2.5 or dom_lz_grad >= 1.6):
        risk_level = "中高风险（启动二级油脂铁谱/内窥镜补证与限功率评估）"
        summary = (
            f"定位于 {top['target_bearing']}，首要候选为「{top['name']}」（评分 {top['score']}），"
            f"建议立即安排油脂铁谱/PQ 分析与停机窗口内窥镜复核，同步评估限功率延寿。"
        )
    else:
        risk_level = "中度关注（加密分箱跟踪与线下复核）"
        summary = (
            f"定位于 {top['target_bearing']}，提示「{top['name']}」（评分 {top['score']}），"
            f"建议保持 8 通道长窗工况分箱跟踪，并结合下次维护窗口取脂化验。"
        )
    if not spatial_coverage:
        risk_level = "数据覆盖有限"
        summary = "已分析上传通道的角域谱。补齐同步拓扑后，复核波阵面抑制、空间定位与候选机理。"
        candidates = []

    # Trim numpy arrays from visual_evidence for clean serialization while keeping plot vectors
    visual_evidence = {
        "adaptive_hf_band_hz": list(best_band),
        "dominant_channel": dom_ch,
        "dominant_bearing_id": dom_bid,
        "per_channel_hf_rms": spatial_summary["per_channel_hf_rms"],
        "channel_topology": [row for row in topo if row["channel_id"] in cleaned_signals],
        "spatial_coverage": spatial_coverage,
        "dominant_orders": dom_feat["orders"].tolist(),
        "dominant_env_amp": dom_feat["envelope_order_amp"].tolist(),
        "dominant_csc": dom_feat["csc_coherence"].tolist(),
        "theoretical_orders": dom_kin.get("orders") or {},
        "gearbox_orders": gbx_orders,
        "wavefront_event_count": wf_stats["wavefront_event_count"],
        "masked_sample_pct": wf_stats["masked_sample_pct"],
        "regime_assessment": regime,
    }

    return {
        "risk_level": risk_level,
        "summary": summary,
        "r0_audit": r0,
        "kinematics": kinematics,
        "spatial_localization": spatial_summary,
        "wavefront_stats": wf_stats,
        "regime_assessment": regime,
        "hypotheses": candidates,
        "maintenance_plan": maintenance_kb.get("tiers", {}),
        "visual_evidence": visual_evidence,
    }
