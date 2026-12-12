"""Comprehensive test suite for wind_2ts_main_bearing extension pack.

Compatible with both `python3 -m unittest` and `pytest`.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
import numpy as np

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT.parents[1]) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT.parents[1]))

from extensions.wind_2ts_main_bearing.src.bearing_kinematics import compute_trb_orders
from extensions.wind_2ts_main_bearing.src.plugin_entry import Wind2TSMainBearingPlugin
from extensions.protocol import DiagnosisContext, ExecutionMode, PluginRegistry


def _make_base_8ch_signals(
    fs_hz: float = 4000.0,
    duration_s: float = 35.0,
    rpm_start: float = 9.0,
    rpm_end: float = 12.0,
    seed: int = 42,
):
    """Generate 8-channel synchronous variable-speed background signals."""
    rng = np.random.default_rng(seed)
    n = int(fs_hz * duration_s)
    t = np.arange(n) / fs_hz
    rpm_series = np.linspace(rpm_start, rpm_end, n)
    rev_cum = np.cumsum(rpm_series / 60.0) / fs_hz
    rev_cum -= rev_cum[0]

    chs = ["F_12V", "F_12A", "F_9H", "F_7L", "R_12V", "R_12A", "R_9H", "R_7L"]
    sigs = {ch: rng.normal(0.0, 0.08, size=n) for ch in chs}
    return t, rpm_series, rev_cum, sigs


class TestWind2TSExtensionPack(unittest.TestCase):
    def setUp(self) -> None:
        self.plugin = Wind2TSMainBearingPlugin(str(PKG_ROOT))
        self.registry = PluginRegistry()
        self.registry.register(self.plugin)

    def test_01_kinematics_8mw_test_bearings(self) -> None:
        presets = {p["profile_id"]: p["config"] for p in self.plugin.list_presets()}
        cfg = presets["timken_2ts_8mw_d1500_d1350"]

        front = compute_trb_orders(cfg["bearings"][0])
        self.assertEqual(front["roller_count_Z"], 56)
        self.assertIsNotNone(front["orders"])
        # Physical sanity bounds for d1500 x D1965, Z=56, alpha=21.8 deg
        self.assertTrue(0.45 < front["orders"]["FTF"] < 0.50)
        self.assertTrue(25.0 < front["orders"]["BPFO"] < 28.5)
        self.assertTrue(27.5 < front["orders"]["BPFI"] < 31.0)
        self.assertTrue(18.0 < front["orders"]["2xBSF"] < 28.0)

        rear = compute_trb_orders(cfg["bearings"][1])
        self.assertEqual(rear["geometry_source"], "incomplete_missing_Z")
        self.assertIsNone(rear["orders"])

    def test_02_wavefront_stress_release_suppression(self) -> None:
        fs = 4000.0
        t, rpm_series, _, sigs = _make_base_8ch_signals(fs_hz=fs, duration_s=35.0, seed=101)
        # Inject 3 strong coincident stress-release wavefront bursts across ALL 8 channels
        for burst_t in (6.0, 17.5, 28.0):
            idx0 = int(burst_t * fs)
            burst_len = int(0.008 * fs)
            tau = np.arange(burst_len) / fs
            pulse = 4.5 * np.exp(-tau / 0.0015) * np.sin(2 * np.pi * 1800.0 * tau)
            for ch in sigs:
                sigs[ch][idx0:idx0 + burst_len] += pulse

        ctx = DiagnosisContext(
            equipment_id="WTG-8MW-01",
            fs_hz=fs,
            signals=sigs,
            rpm_series=rpm_series,
            scada={"rpm": 10.5, "active_power_mw": 4.2},
            mode=ExecutionMode.EXTENSION_ONLY,
        )
        res = self.plugin.diagnose(ctx)
        self.assertTrue(res.r0_audit["passed"])
        self.assertGreaterEqual(res.wavefront_stats["wavefront_event_count"], 3)
        # Must NOT false-alarm roller micro-spalling
        top_ids = [h["id"] for h in res.hypotheses[:1]]
        self.assertIn("HYP_WIND_2TS_WAVEFRONT_ARTIFACT", top_ids)
        self.assertIn("低风险", res.risk_level)

    def test_03_front_roller_microspalling_variable_speed_localization(self) -> None:
        fs = 4000.0
        t, rpm_series, rev_cum, sigs = _make_base_8ch_signals(
            fs_hz=fs, duration_s=40.0, rpm_start=8.5, rpm_end=13.5, seed=202
        )
        front_orders = compute_trb_orders(self.plugin.list_presets()[1]["config"]["bearings"][0])["orders"]
        ord_2bsf = front_orders["2xBSF"]
        ord_ftf = front_orders["FTF"]

        # Inject roller micro-spalling carrier (1600 Hz) modulated by 2xBSF and FTF on Front 7 o'clock load zone
        carrier = np.sin(2 * np.pi * 1600.0 * t)
        mod = (1.0 + 0.55 * np.cos(2 * np.pi * ord_ftf * rev_cum)) * (
            0.5 + 0.5 * np.cos(2 * np.pi * ord_2bsf * rev_cum)
        ) ** 4
        sigs["F_7L"] += 0.85 * mod * carrier
        sigs["F_9H"] += 0.25 * mod * carrier
        sigs["F_12V"] += 0.12 * mod * carrier
        sigs["R_7L"] += 0.15 * mod * carrier

        hist = [
            {"rpm": 11.0, "active_power_mw": 4.8, "front_hf_rms": 0.06, "front_hf_floor": 0.04, "rear_hf_rms": 0.06, "rear_hf_floor": 0.04}
            for _ in range(8)
        ]

        ctx = DiagnosisContext(
            equipment_id="WTG-8MW-01",
            fs_hz=fs,
            signals=sigs,
            rpm_series=rpm_series,
            scada={"rpm": 11.0, "active_power_mw": 4.8},
            historical_samples=hist,
            mode=ExecutionMode.EXTENSION_ONLY,
        )
        res = self.plugin.diagnose(ctx)
        self.assertEqual(res.spatial_localization["dominant_bearing_id"], "front")
        self.assertGreaterEqual(len(res.hypotheses), 1)
        self.assertEqual(res.hypotheses[0]["rank"], 1)
        self.assertEqual(res.hypotheses[0]["id"], "HYP_WIND_2TS_ROLLER_MICROSPALL")
        self.assertIn("前轴承", res.hypotheses[0]["target_bearing"])

    def test_04_inner_ring_skidding_and_preload_loss(self) -> None:
        fs = 4000.0
        t, rpm_series, rev_cum, sigs = _make_base_8ch_signals(
            fs_hz=fs, duration_s=50.0, rpm_start=6.0, rpm_end=7.0, seed=303
        )
        rng = np.random.default_rng(304)
        # Broadband HF continuous friction noise (no periodic impulse) + elevated axial 1X/3P
        broadband = rng.normal(0.0, 0.75, size=len(t))
        sigs["F_7L"] += broadband
        sigs["F_12A"] += 1.2 * np.sin(2 * np.pi * 1.0 * rev_cum) + 0.7 * np.sin(2 * np.pi * 3.0 * rev_cum)

        hist = [
            {"rpm": 6.5, "active_power_mw": 0.8, "front_hf_rms": 0.08, "front_hf_floor": 0.05, "rear_hf_rms": 0.08, "rear_hf_floor": 0.05}
            for _ in range(8)
        ]
        ctx = DiagnosisContext(
            equipment_id="WTG-8MW-01",
            fs_hz=fs,
            signals=sigs,
            rpm_series=rpm_series,
            scada={"rpm": 6.5, "active_power_mw": 0.8, "front_temp_c": 58.0, "rear_temp_c": 46.0},
            historical_samples=hist,
            mode=ExecutionMode.EXTENSION_ONLY,
        )
        res = self.plugin.diagnose(ctx)
        ids = [h["id"] for h in res.hypotheses]
        self.assertIn("HYP_WIND_2TS_INNER_RING_CREEP", ids)
        self.assertIn("HYP_WIND_2TS_PRELOAD_LOSS", ids)

    def test_05_transferability_generic_2trb_and_modes_and_charts(self) -> None:
        presets = {p["profile_id"]: p["config"] for p in self.plugin.list_presets()}
        generic_cfg = presets["generic_2trb_template"]

        fs = 4000.0
        t, rpm_series, rev_cum, sigs = _make_base_8ch_signals(fs_hz=fs, duration_s=35.0, seed=404)
        # Inject rear gearbox 108X crosstalk uniformly across rear channels (no 7L dominance)
        carrier = np.sin(2 * np.pi * 1700.0 * t)
        mod = (0.5 + 0.5 * np.cos(2 * np.pi * 108.0 * rev_cum)) ** 3
        for rch in ("R_12V", "R_9H", "R_7L", "R_12A"):
            sigs[rch] += 0.65 * mod * carrier

        def fake_native_runner(payload):
            return {"risk_level": "中度关注", "summary": "原生引擎对照完成", "hypotheses": [], "maintenance_plan": {}}

        ctx_hybrid = DiagnosisContext(
            equipment_id="WTG-5MW-GENERIC",
            fs_hz=fs,
            signals=sigs,
            rpm_series=rpm_series,
            scada={"rpm": 10.5, "active_power_mw": 2.5},
            profile_override=generic_cfg,
            mode=ExecutionMode.HYBRID_WITH_NATIVE,
            native_runner=fake_native_runner,
        )
        res = self.plugin.diagnose(ctx_hybrid)
        self.assertEqual(res.mode_used, "hybrid_with_native")
        self.assertIsNotNone(res.native_comparison)
        self.assertEqual(res.hypotheses[0]["id"], "HYP_WIND_2TS_GBX_CROSSTALK")

        # Verify chart rendering
        with tempfile.TemporaryDirectory() as tmpdir:
            charts = self.plugin.render_charts(res, tmpdir)
            self.assertIn("spatial_localization", charts)
            self.assertIn("angular_envelope_csc", charts)
            for p in charts.values():
                self.assertTrue(os.path.exists(p) and os.path.getsize(p) > 5000)

        # Verify native fallback mode
        ctx_native = DiagnosisContext(
            equipment_id="WTG-5MW-GENERIC",
            fs_hz=fs,
            signals=sigs,
            rpm_series=rpm_series,
            mode=ExecutionMode.NATIVE_FALLBACK,
            native_runner=fake_native_runner,
        )
        res_native = self.plugin.diagnose(ctx_native)
        self.assertEqual(res_native.mode_used, "native_fallback")
        self.assertEqual(res_native.risk_level, "中度关注")


if __name__ == "__main__":
    unittest.main()
