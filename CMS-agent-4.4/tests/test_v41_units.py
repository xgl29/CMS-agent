import numpy as np
import pytest

from format_timebase_audit_operator import audit_triaxial_bundle


@pytest.mark.parametrize(("unit", "scale"), [("Amplitude_g", 9.80665), ("g", 9.80665), ("mg", 0.00980665), ("mm/s²", 0.001)])
def test_equivalent_waveform_units(unit, scale):
    t = np.arange(2048) / 2048
    wave = 7 * np.sin(2 * np.pi * 24 * t)
    def analyze(label, values):
        rows = [f"time_s,{label}", *(f"{time},{value}" for time, value in zip(t, values))]
        return audit_triaxial_bundle({"V": rows}, nominal_fs=2048, acceleration_si=True)
    reference, expected = analyze("m/s²", wave)
    audit, actual = analyze(unit, wave / scale)
    np.testing.assert_allclose(actual["V"], expected["V"], atol=1e-12)
    assert audit.axis_audits["V"].vel_rms_if_ms2 == pytest.approx(reference.axis_audits["V"].vel_rms_if_ms2)
