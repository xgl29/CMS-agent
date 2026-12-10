"""Offline feature operators (V3.3). Rates in Hz; speed in r/min; no inferred fault probabilities."""
import numpy as np
from regime_speed_operator import (
    CANONICAL_STATES,
    STATE_LABELS_ZH,
    TRUSTED_RPM_SOURCES,
    RegimeCalibrationConfig,
    RegimeSpeedResult,
    validate_time_alignment,
    infer_regime_from_telemetry,
    speed_context,
    evaluate_regime_and_speed,
)
from order_energy_operator import (
    samples,
    spectrum,
    OrderEnergyResult,
    harmonic_energy,
)
from bearing_envelope_operator import (
    envelope,
    BearingEnvelopeResult,
    bearing_metrics,
)
from cepstrum_sideband_operator import (
    CepstrumSidebandResult,
    cepstral_spacing,
)
from cross_point_trend_operators import (
    CrossPointRatioResult,
    DegradationTrendResult,
    point_ratio,
    trend,
)
from snapshot_sentinel_operator import (
    SnapshotPoint,
    SentinelConfig,
    SnapshotSentinelResult,
    evaluate_discrete_snapshots,
    load_cms_trend_excel,
    match_waveform_to_snapshot,
)
from weak_prior_screening_operator import (
    RatedGuidedSpeedResult,
    BlindBearingScreeningResult,
    infer_rated_guided_speed,
    blind_bearing_screening,
)
from format_timebase_audit_operator import (
    FormatAuditConfig,
    TimebaseColumnCheck,
    FormatTimebaseAuditResult,
    TriaxialPairCheck,
    TriaxialBundleAuditResult,
    audit_waveform_csv,
    audit_triaxial_bundle,
)
from multiband_joint_rules_operator import (
    MultibandThresholds,
    BandMetrics,
    JointRuleHit,
    MultibandJointResult,
    evaluate_multiband_joint_rules,
)
from fault_hypothesis_engine import (
    RankedHypothesis,
    HypothesisInferenceResult,
    FaultHypothesisKB,
    run_layer1_to_kb_pipeline,
    run_triaxial_layer1_to_kb_pipeline,
)
from maintenance_kb_engine import (
    EnrichedMaintenanceItem,
    MaintenanceRecommendationPlan,
    MaintenanceKB,
)
from diagnosis_report_visualizer import (
    ConciseDiagnosisConclusion,
    build_concise_conclusion_report,
    render_diagnosis_summary_figure,
    run_end_to_end_diagnosis_and_report,
)


def crank_profile(w, fs, tdc_indices):
    a = samples(w, fs)
    ix = np.asarray(tdc_indices)
    if ix.ndim!=1 or ix.dtype.kind not in 'iu' or len(ix)<3 or ix[0]<0 or ix[-1]>=len(a) or min(np.diff(ix))<36:
        raise ValueError("需要至少两个完整的上止点同步周期")
    cycles = [np.interp(np.arange(36)/36, np.arange(j-i)/(j-i), a[i:j]) for i,j in zip(ix[:-1],ix[1:])]
    return np.sqrt(np.mean(np.square(cycles), axis=0)).tolist()


def fixed_axis_mesh(fr, teeth_pairs):
    if not np.isfinite(fr) or fr<=0 or not teeth_pairs:
        raise ValueError("缺少固定轴传动参数")
    stages = []
    for drive, driven in teeth_pairs:
        if not all(isinstance(z,int) and z>0 for z in (drive,driven)):
            raise ValueError("齿数必须为正整数")
        mesh = drive*fr
        fr = mesh/driven
        stages.append({"mesh_hz": mesh, "output_hz": fr})
    return stages


def slip(input_rpm, output_rpm, ideal_ratio):
    if not np.isfinite([input_rpm,output_rpm,ideal_ratio]).all() or min(input_rpm,output_rpm,ideal_ratio)<=0:
        raise ValueError("需要实测双端转速和理论输出/输入转速比")
    return 100*(1-output_rpm/(input_rpm*ideal_ratio))


def power_asymmetry(kw_left, kw_right):
    if not np.isfinite([kw_left,kw_right]).all() or min(kw_left,kw_right)<0 or kw_left+kw_right<=0:
        raise ValueError("同工况输入功率无效")
    return 200*abs(kw_left-kw_right)/(kw_left+kw_right)
