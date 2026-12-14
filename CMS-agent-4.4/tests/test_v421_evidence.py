from types import SimpleNamespace

import numpy as np
import pytest

from diagnostics_v40 import analyze_signals
from physical_evidence_v421 import EvidenceThresholds, electrical_competition, envelope_facts, low_frequency_facts
from v40_reasoning import attach_reasoning


def periodic_analysis(frequency, *, shaft_hz=34.375, correlations=(.90, .88, .85), snr_db=28., local=2.7):
    band = {"candidate_impact_freq_hz": frequency, "band_hz": [3000, 5500], "band_kurtosis": 2.45,
            "harmonic_hits": [{"order": order, "frequency_hz": frequency * order, "snr_db": snr_db,
                               "amplitude_m_s2": 1. / order} for order in range(1, 4)],
            "autocorrelation_peaks": [{"order": order, "correlation": value, "lag_ms": 1000 * order / frequency}
                                      for order, value in enumerate(correlations, 1)],
            "candidate_bands_evaluated": [{"band_hz": [4500, 7000], "band_kurtosis": local}]}
    return {"low_frequency_orders": {"shaft_frequency_hz": shaft_hz, "shaft_source": "INFERRED_COMMON_1X",
                                     "one_x_energy_share": .93, "axis_orders": {}},
            "kinematics": {"phase_status": "需确认 H/V 同步采样与轴向定义"},
            "refined_metrics": {"V": {"df_hz": .8}}, "waveform_metrics": {"V": {"kurtosis": 2.8}},
            "blind_bearing": {"representative_axis": "V", "axis_results": {"V": band}}}


@pytest.mark.parametrize("metadata,frequency,source", [
    ({}, 100.02, "mains"), ({"mains_freq_hz": 60.}, 120.02, "mains"),
    ({"mains_freq_hz": 60., "vfd_output_hz": 39.25}, 78.50, "vfd"),
])
def test_electrical_competition_uses_configured_frequency_without_phase_claim(metadata, frequency, source):
    result = electrical_competition(periodic_analysis(frequency), metadata,
                                    {"component_role": "motor", "bearing_allowed": True}, EvidenceThresholds(), True)
    assert result["active"]
    assert result["source"] == source
    assert result["observed_hz"] == frequency
    assert result["harmonic_orders"] == [1, 2, 3]


@pytest.mark.parametrize("variant", ["wrong_frequency", "decaying_period", "synchronous", "low_snr", "impeller", "invalid"])
def test_electrical_competition_requires_all_physical_gates(variant):
    cases = {"wrong_frequency": (119., {}), "decaying_period": (100., {"correlations": (.85, .72, .62)}),
             "synchronous": (100., {"shaft_hz": 25.}), "low_snr": (100., {"snr_db": 12.}),
             "impeller": (100., {}), "invalid": (100., {})}
    frequency, kwargs = cases[variant]
    component = {"component_role": "fluid" if variant == "impeller" else "motor", "bearing_allowed": True}
    result = electrical_competition(periodic_analysis(frequency, **kwargs), {}, component, EvidenceThresholds(),
                                    variant != "invalid")
    assert not result["active"]


def test_kurtosis_redline_uses_both_windows_and_explicit_competition():
    thresholds = EvidenceThresholds()
    analysis = periodic_analysis(100., local=7.5)
    active = {"active": True, "selected_axis": "V"}
    envelope = envelope_facts(analysis, active, thresholds, pwm_competing=False)
    assert envelope["dynamic_redline"] == "HIGH_LOCAL_KURTOSIS_WITH_COMPETITION"
    assert envelope["band_kurtosis"] == 2.45
    assert envelope["full_window_kurtosis"] == 2.8
    assert envelope["highest_local_kurtosis"]["band_hz"] == [4500, 7000]
    assert envelope_facts(analysis, {"active": False}, thresholds, False)["dynamic_redline"] is None
    analysis["waveform_metrics"]["V"]["kurtosis"] = 2.49
    assert envelope_facts(analysis, {"active": False}, thresholds, False)["dynamic_redline"] == "BOTH_KURTOSIS_BELOW_2_5"


def test_directions_use_one_x_peaks_and_chart_keeps_reported_secondary():
    analysis = periodic_analysis(100.)
    ref = analysis["low_frequency_orders"]["shaft_frequency_hz"]
    candidate_hz = ref * 1.18
    for axis, amplitudes in {"V": (32., 4., .8), "H": (18., 6., .6), "A": (11., 2., 1.2)}.items():
        peaks = [{"frequency_hz": frequency, "peak_mm_s": amplitude, "snr_db": 25.}
                 for frequency, amplitude in zip((ref, ref * .716, candidate_hz), amplitudes)]
        analysis["low_frequency_orders"]["axis_orders"][axis] = {"orders": {"1": peaks[0]}, "peaks": peaks}
        analysis["waveform_metrics"][axis] = {"velocity_rms_10_1000_mm_s": 12.}
        analysis["refined_metrics"][axis] = {"df_hz": .8}
    selected = {"frequency_hz": candidate_hz, "observation_only": True}
    facts = low_frequency_facts(analysis, selected, EvidenceThresholds())
    assert facts["vertical_to_horizontal_1x"] == pytest.approx(32. / 18.)
    assert facts["axial_to_radial_1x"] == pytest.approx(11. / 32.)
    assert facts["phase_status"] == "需确认 H/V 同步采样与轴向定义"
    assert any(line["shaft_order"] == pytest.approx(.716) and line["axis"] == "H" for line in facts["secondary_lines"])
    assert any(line["frequency_hz"] == pytest.approx(candidate_hz) and line["is_candidate_evidence"]
               for line in facts["secondary_lines"])


def test_sixty_hertz_competition_is_detected_from_waveform():
    fs = 26000.
    shaft = 34.375
    time = np.arange(32768) / fs
    timebase = SimpleNamespace(recommended_fs_hz=fs, timebase_conflict=False)
    double_mains = 120.
    angle = 2 * np.pi * double_mains * time
    modulation = 1.6 + .6 * np.cos(angle) + .4 * np.cos(2 * angle) + .3 * np.cos(3 * angle)
    waves = {axis: radial * np.sin(2 * np.pi * shaft * time + phase)
              + 4. * modulation * np.sin(2 * np.pi * carrier * time + phase)
             for axis, radial, carrier, phase in [("V", 4., 3900., .1), ("H", 2., 4100., .7), ("A", 1., 4300., 1.3)]}
    audit = SimpleNamespace(axis_audits=dict.fromkeys(waves, timebase), duplicate_channels_detected=False,
                            axis_acc_rms_m_s2={axis: float(np.std(wave)) for axis, wave in waves.items()})
    meta = {"mains_freq_hz": 60., "measured_rpm": 60 * shaft, "component_role": "motor"}
    result = analyze_signals(waves, audit, meta, engine_version="4.2.1", include_series=False)
    attach_reasoning(result, {"family": "直联旋转流体机械族"}, meta, "电机侧", {}, [], None)
    facts = result["visual_evidence_bundle"]
    competition = facts["envelope"]["electrical_competition"]
    assert competition["active"]
    assert competition["reference_hz"] == 120.
    assert competition["observed_hz"] == pytest.approx(120., abs=.3)
    assert any(rule["rule_id"] == "R13_1X_VERTICAL_SUPPORT" for rule in result["rule_hits"])
    assert result["kinematics"]["phase_hv_deg"] is None
