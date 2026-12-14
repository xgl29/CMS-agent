import {card, el, link, table} from "./api.js";

const regimes = {STATIONARY: "稳态", SPEED_RAMP_DETECTED: "检出频移", UNRESOLVED: "稳态未核验", INSUFFICIENT_DURATION: "截窗不足"};
const screens = {DEVELOPED_DISTRIBUTED_OR_FLUTING: "轨道 B", EARLY_IMPULSIVE: "轨道 A", NOT_TRIGGERED: "未触发", UNMEASURED: "未测"};
const speeds = {MANUAL_REFERENCE: "台账参考", SYNCHRONOUS_TACHO: "同步键相", MEASURED_RPM: "实测转速", INFERRED_COMMON_1X: "共用谱峰推定", UNRESOLVED: "未测"};
const freqStates = {
  EXCLUDED_BY_MOTOR_POLES: "实录电机极数排除 4 极分支", "2FL_MISMATCH": "录入电频的 2fL 与包络不吻合",
  COMPETING: "保留轴承与 4 极 2fL 的竞争解释", NOT_APPLICABLE: "当前条件未触发 4 极电机鉴别",
};
const fixed = (value, digits = 2) => typeof value === "number" ? value.toFixed(digits) : "未测";

function detail(title, content, open = false) {
  return el("details", {open}, el("summary", {}, title), el("div", {className: "stack v40-details"}, content));
}

export function evidenceCard(session) {
  const x = session.diagnostic_v40;
  if (!x) return null;
  const station = x.stationarity;
  const mechanical = x.kinematics;
  const bearing = x.blind_bearing;
  const low = x.low_frequency_orders;
  const routing = x.component_routing;
  const gate = screens[bearing.impact_stage] ?? "未测";
  const pair = x.competing_pairs?.[0];
  const geometry = x.bearing_geometry_check;
  const warnings = x.trend_context.filter(row => row.warning_code);
  const mid = x.midband_peaks.find(row => row.coupled) ?? x.midband_peaks[0];
  const metric = (label, value, note) => el("div", {className: "stat"}, el("span", {}, label),
    el("strong", {}, value), el("small", {}, note));
  const window = station.representative_axis && x.analysis_windows_s[station.representative_axis];
  const motion = Object.entries(x.waveform_metrics).map(([axis, row]) =>
    [axis, fixed(row.velocity_rms_10_1000_mm_s), fixed(row.acceleration_rms_m_s2), fixed(row.kurtosis),
      fixed(row.crest_factor), fixed(row.impulse_factor), fixed(row.clearance_factor)]);
  const energyRows = Object.entries(x.waveform_metrics).flatMap(([axis, row]) =>
    row.bands.map(band => [axis, `${fixed(band.low_hz, 0)}–${fixed(band.high_hz, 0)}`, fixed(band.rms_m_s2), fixed(band.share_pct, 1)]));
  const orders = Object.entries(low.axis_orders).map(([axis, row]) =>
    [axis, ...[1, 2, 3].map(n => fixed(row.orders[n]?.peak_mm_s)), row.peaks
      .filter(peak => peak.shaft_order > 1.15 && peak.shaft_order < 1.85)
      .map(peak => `${fixed(peak.frequency_hz)} Hz`).join("、") || "—"]);
  const screensByAxis = Object.entries(bearing.axis_results).map(([axis, row]) =>
    [axis, row.selected_band_hz?.map(f => fixed(f, 0)).join("–") || "未测",
      fixed(row.energy_share_pct, 1), fixed(row.selected_band_rms_m_s2), fixed(row.selected_band_kurtosis),
      fixed(row.candidate_impact_freq_hz), String(row.harmonic_hits?.length ?? 0),
      fixed(row.autocorrelation_peaks?.find(p => p.order === 1)?.lag_ms), fixed(row.autocorr_max), screens[row.impact_stage]]);
  const sidebandLine = mid ? `${mid.axis} 轴 ${fixed(mid.frequency_hz)} Hz，边带 ${mid.sidebands.map(s => fixed(s.frequency_hz)).join(" / ") || "未核验"} Hz` : "中频边带未检出";
  const couplingLine = mid?.envelope_multiplier ? `约 ${mid.envelope_multiplier} × ${fixed(mid.envelope_frequency_hz)} Hz · ${fixed(mid.shaft_order)}X` : "";
  return card("V" + x.engine_version + " 诊断证据",
    ...(x.trial_observations ? [detail("量测与补证",x.trial_observations.map(v=>el("p",{},v)),true)] : []),
    el("div", {className: "stats v40-stats"},
      metric("频率脊线", regimes[station.regime] ?? "未测", `漂移 ${fixed(station.speed_ramp_pct)}%`),
      metric("包络门控", gate, `${fixed(bearing.candidate_impact_freq_hz)} Hz · ${fixed(geometry.envelope_order, 3)}X`),
      metric("轴向 2X/1X", fixed(mechanical.axial_2x_1x_ratio, 3), `H–V 相位 ${fixed(mechanical.phase_hv_deg)}°`),
      metric("中频主峰", mid ? `${fixed(mid.frequency_hz)} Hz` : "未测", couplingLine || "见中频边带")),
    (x.detail_sections ?? []).map(([title, notes, headers, rows]) =>
      detail(title, [...notes.map(line => el("p", {}, line)),
        rows.length ? table(headers, rows) : el("p", {className:"help"}, "本次输入无满足条件的测值")], title === "综合物理机理解析")),
    x.peak_velocity_band && detail("主峰窄带速度积分", [
      el("p",{},`${x.peak_velocity_band.axis} 轴 ${fixed(x.peak_velocity_band.low_hz)}–${fixed(x.peak_velocity_band.high_hz)} Hz，速度 RMS ${fixed(x.peak_velocity_band.rms_mm_s,3)} mm/s，占同轴 10–1000 Hz 均方能量 ${fixed(x.peak_velocity_band.share_pct,1)}%。`)]),
    detail("径向轴心位移与壳体测量", [el("p",{}, x.shaft_displacement ?
      `同步正交探头 X/Y 峰峰值 ${fixed(x.shaft_displacement.x_p2p_um)} / ${fixed(x.shaft_displacement.y_p2p_um)} μm。` :
      "未输入同步正交位移探头。H/V 同步加速度仅用于重建轴承座速度轨迹。")]),
    warnings.map(row => el("p", {className: "note warn v40-warning"}, row.message)),
    detail("数据质量与工况覆盖", [
      el("p", {}, station.note),
      el("p", {}, window ? `稳态或分析窗 ${fixed(window[0], 3)}–${fixed(window[1], 3)} s · 参考 ${station.representative_axis} 轴` : "本次没有合格的稳态截窗"),
      el("p", {}, `测点 ${routing.component_name} · ${routing.component_source}。 ${routing.scope_note}`),
      routing.unresolved_shaft_note && el("p", {className: "note"}, routing.unresolved_shaft_note),
      el("p", {className: "help"}, `补录先验 · ${routing.required_priors.join("；")}`),
    ]),
    detail("时域指标与分频能量", [
      table(["轴", "速度 RMS mm/s", "加速度 RMS m/s²", "峭度", "波峰因数", "脉冲因数", "裕度因数"], motion),
      table(["轴", "频带 Hz", "加速度 RMS m/s²", "能量占比 %"], energyRows),
    ]),
    detail("阶次、相位与中频边带", [
      el("p", {}, `1X ${fixed(low.shaft_frequency_hz)} Hz · ${speeds[low.shaft_source]}`),
      el("p", {}, `H–V 定向指数 ${fixed(mechanical.linear_directivity, 3)}。 ${mechanical.phase_status}。`),
      table(["轴", "1X 峰值 mm/s", "2X 峰值 mm/s", "3X 峰值 mm/s", "非同步频率线索"], orders),
      el("p", {}, sidebandLine, couplingLine && ` 关联 ${couplingLine}。`),
      (low.nonsynchronous_peaks || []).map(row => el("p", {}, `三轴非同步峰 ${fixed(row.frequency_hz)} Hz · ${fixed(row.order)}X`)),
    ]),
    detail("包络谐波、自相关与跟踪", [
      el("p", {}, `跨轴包络一致 ${bearing.agreement_axes?.join(" / ") || "未验证"} · 共振质心差 ${fixed(bearing.centroid_spread_hz)} Hz`),
      table(["轴", "分析频带 Hz", "能量 %", "带内 RMS", "峭度", "基频 Hz", "谐波数", "周期 ms", "自相关", "门控"], screensByAxis),
      (bearing.speed_tracking || []).map(row => el("p", {}, `${row.axis || ""} 轴包络第 ${row.harmonic_order} 阶随脊线从 ${fixed(row.early_hz)} → ${fixed(row.steady_hz)} Hz`)),
    ]),
    detail("竞争机理与优先判别", [
      el("p", {className: "note"}, freqStates[geometry.electrical_branch] ?? "待核验"),
      el("p", {}, `BPFO ${fixed(geometry.bpfo_order, 3)}X · ${geometry.bpfo_source}`),
      pair && el("p", {}, pair.coupling_mechanism, " ", pair.centroid_evidence),
      (session.decisive_test_cards || []).map(test => el("div", {className: "stack"}, el("h3", {}, test.title),
        el("p", {}, test.prerequisites), el("ul", {className: "checklist"}, test.steps.map(s => el("li", {}, s))),
        el("p", {}, test.electrical_expected), el("p", {}, test.mechanical_expected), el("p", {}, test.closure))),
    ], Boolean(pair)),
    el("div", {className: "actions"}, session.evidence_json && link("下载结构化证据 JSON", session.evidence_json, "small")));
}
