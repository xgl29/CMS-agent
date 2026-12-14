"""Concrete CMS-agent Extension Plugin for Wind Turbine 2TS / 2TRB Main Bearings."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from .bearing_kinematics import compute_all_bearings_kinematics
from .diagnosis_engine import run_wind_2ts_diagnosis
from .plugin_interface import (
    DiagnosisContext,
    DiagnosisResult,
    ExecutionMode,
    ExtensionPlugin,
)
from extensions.protocol import merge_profile
from .signal_operators import audit_low_speed_window
from .visualizer import render_2ts_diagnostic_charts


class Wind2TSMainBearingPlugin(ExtensionPlugin):
    """Plug-and-play extension pack supporting Timken 2TS & transferable 2TRB profiles."""

    def __init__(self, package_root: Optional[str] = None) -> None:
        self._root = Path(package_root) if package_root else Path(__file__).resolve().parent.parent
        self._manifest = self._load_json(self._root / "plugin_manifest.json")
        self._hypotheses_kb = self._load_json(self._root / "kb" / "hypotheses_wind_2ts.json")
        self._maintenance_kb = self._load_json(self._root / "kb" / "maintenance_wind_2ts.json")
        self._default_profile = self._load_json(self._root / self._manifest["default_preset"])

    @staticmethod
    def _load_json(path: Path) -> Dict[str, Any]:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)

    @property
    def plugin_id(self) -> str:
        return str(self._manifest["plugin_id"])

    @property
    def manifest(self) -> Dict[str, Any]:
        return dict(self._manifest)

    def list_presets(self) -> List[Dict[str, Any]]:
        presets: List[Dict[str, Any]] = []
        cfg_dir = self._root / "configs"
        for p in sorted(cfg_dir.glob("*.json")):
            data = self._load_json(p)
            presets.append({
                "profile_id": data.get("profile_id", p.stem),
                "display_name": data.get("display_name", p.stem),
                "path": p.relative_to(self._root).as_posix(),
                "config": data,
            })
        return presets

    def trial_preset(self):
        data=self._load_json(self._root/"trial_799lf.json")
        return {"config":data,"profile_id":data["profile_id"],"display_name":data["display_name"],"path":"trial_799lf.json"}

    def _resolve_profile(self, ctx: DiagnosisContext) -> Dict[str, Any]:
        if (ctx.profile_override or {}).get("plugin_version")=="1.1.0":
            return merge_profile(self.trial_preset()["config"],ctx.profile_override)
        return merge_profile(self._default_profile, ctx.profile_override)

    def preview_profile(self, profile):
        if profile.get("plugin_version")=="1.1.0":
            from .trial import geometry
            return dict(kinematics=geometry(profile),schema_version="4.4",resolved_profile=profile)
        profile = merge_profile(self._default_profile, profile)
        try:
            bearings = profile["bearings"]
            bearing_ids = [row["bearing_id"] for row in bearings]
            topo = profile["channel_topology"]
            channel_ids = [row["channel_id"] for row in topo]
            directions = {"axial", "radial_vertical", "radial_horizontal", "radial_load_zone"}
            if (not bearing_ids or len(set(bearing_ids)) != len(bearing_ids)
                    or not all(isinstance(item, str) and item.strip() for item in bearing_ids)):
                raise ValueError("轴承标识须唯一且非空。")
            if (len(channel_ids) < 2 or len(set(channel_ids)) != len(channel_ids)
                    or not all(isinstance(item, str) and item.strip() for item in channel_ids)):
                raise ValueError("通道拓扑至少包含两个唯一通道标识。")
            if any(row["bearing_id"] not in bearing_ids or row["direction"] not in directions
                   or row["clock_pos"] not in range(1, 13) or not isinstance(row["is_load_zone"], bool)
                   for row in topo):
                raise ValueError("检查通道对应的轴承、钟点、方向和承载区标记。")
            if any(not any(row["bearing_id"] == bid and row["is_load_zone"] for row in topo)
                   for bid in bearing_ids):
                raise ValueError("每个轴承须映射至少一个承载区通道。")
            clearance = profile["assembly_preload"]["negative_clearance_mm"]
            if len(clearance) != 2 or not (np.isfinite(clearance).all() and clearance[0] <= clearance[1]):
                raise ValueError("游隙区间须为两个按从小到大排序的有限数值。")
            gbox = profile["drivetrain_crosstalk"].get("stage1_ring_teeth")
            if gbox is not None and (isinstance(gbox, bool) or int(gbox) != gbox or gbox < 1):
                raise ValueError("一级齿圈齿数须为正整数。")
            for band in ("hf_search_band_hz", "rpm_bin_edges", "power_bin_edges_mw"):
                axis = np.asarray(profile["algorithm_params"][band], dtype=float)
                if axis.ndim != 1 or len(axis) < 2 or (band == "hf_search_band_hz" and len(axis) != 2) or not (
                        np.isfinite(axis).all() and axis[0] >= 0 and np.all(np.diff(axis) > 0)):
                    raise ValueError(f"{band} 须为递增的有效频带或分箱边界。")
            return {"kinematics": compute_all_bearings_kinematics(profile)}
        except (KeyError, TypeError, OverflowError) as exc:
            raise ValueError("设备预设的几何、通道拓扑或算法参数格式无效。") from exc

    def _prepare_inputs(self, ctx, profile):
        signals = ctx.signals
        topology = {row["channel_id"] for row in profile["channel_topology"]}
        missing, unknown = sorted(topology - signals.keys()), sorted(signals.keys() - topology)
        details = {"configured_channels": sorted(topology), "missing_channels": missing, "unknown_channels": unknown,
                   "channel_count": len(signals), "fs_hz": ctx.fs_hz}
        rpm = ctx.rpm_series
        phase = None

        def rejected(reason):
            return {**details, "passed": False, "reason": reason}, signals, rpm, phase

        if unknown or len(signals) < self._manifest["input_contract"]["min_channels"]:
            return rejected("上传通道无法通过预设拓扑核验。请补齐通道并校对标识。")
        params = profile["algorithm_params"]
        if not np.isfinite(ctx.fs_hz) or ctx.fs_hz * .475 <= float(params["hf_search_band_hz"][0]):
            return rejected("采样率不足以覆盖预设的高频带通下限。")
        lengths = {len(array) for array in signals.values()}
        if len(lengths) != 1 or min(lengths) < 32:
            return rejected("同步波形须等长且每通道至少 32 点。")
        if ctx.tacho_pulse_indices is not None:
            pulses = np.asarray(ctx.tacho_pulse_indices)
            if (pulses.ndim != 1 or len(pulses) < 2 or not np.isfinite(pulses).all()
                    or np.any(pulses != np.floor(pulses)) or not np.all(np.diff(pulses) > 0)
                    or pulses[0] < 0 or pulses[-1] >= max(lengths)):
                return rejected("键相索引须递增且落在波形内，每转一个脉冲。")
            start, end = int(pulses[0]), int(pulses[-1])
            signals = {channel: wave[start:end + 1] for channel, wave in signals.items()}
            phase = np.interp(np.arange(start, end + 1), pulses, np.arange(len(pulses)))
            rpm = 60 * ctx.fs_hz / np.diff(pulses)
            details["shaft_reference"] = "实测键相脉冲"
        else:
            details["shaft_reference"] = "转速序列" if rpm is not None else "录入平均转速"
        minimum = float(params.get("min_revolutions_required", 5.0))
        cot_points = int(params.get("cot_points_per_rev", 2048))
        if not np.isfinite(minimum) or minimum < 1 or not 128 <= cot_points <= 8192:
            raise ValueError("最低转数及角域每转点数超出可用范围。")
        outcome = audit_low_speed_window(
            signals=signals, fs_hz=ctx.fs_hz, rpm_series=rpm,
            mean_rpm=ctx.mean_rpm or ctx.scada.get("rpm"), min_revolutions=minimum,
            measured_revolutions=float(phase[-1]) if phase is not None else None,
        )
        if outcome.get("revolutions", 0) * cot_points > 4_000_000:
            return rejected("角域重采样点数过多，请按稳定工况截取诊断长窗。")
        if missing:
            outcome.setdefault("warnings", []).append("同步通道不完整。本次仅能给出已测通道频谱。")
        return {**details, **outcome}, signals, rpm, phase

    def validate_inputs(self, ctx: DiagnosisContext) -> Dict[str, Any]:
        profile = self._resolve_profile(ctx)
        if profile.get("plugin_version")=="1.1.0":
            from .acquisition import prepare
            return prepare(ctx,profile)[0]
        self.preview_profile(profile)
        return self._prepare_inputs(ctx, profile)[0]

    def diagnose(self, ctx: DiagnosisContext) -> DiagnosisResult:
        profile = self._resolve_profile(ctx)
        if profile.get("plugin_version")=="1.1.0":
            from .trial import analyze
            return analyze(ctx,profile)
        native_out: Optional[Dict[str, Any]] = None

        if ctx.mode == ExecutionMode.NATIVE_FALLBACK:
            if ctx.native_runner is None:
                raise ValueError("NATIVE_FALLBACK mode requires ctx.native_runner callback")
            native_out = ctx.native_runner({
                "equipment_id": ctx.equipment_id,
                "fs_hz": ctx.fs_hz,
                "signals": ctx.signals,
                "scada": ctx.scada,
            })
            return DiagnosisResult(
                plugin_id=self.plugin_id,
                plugin_version=self._manifest["version"],
                mode_used=ctx.mode.value,
                risk_level=str(native_out.get("risk_level", "未知")),
                summary=str(native_out.get("summary", "已切换至 CMS-agent 原生通用引擎完成对照诊断。")),
                r0_audit=self.validate_inputs(ctx),
                kinematics={},
                spatial_localization={},
                wavefront_stats={},
                regime_assessment={},
                hypotheses=native_out.get("hypotheses", []),
                maintenance_plan=native_out.get("maintenance_plan", {}),
                visual_evidence={},
                native_comparison=native_out,
            )

        self.preview_profile(profile)
        audit, signals, rpm, phase = self._prepare_inputs(ctx, profile)
        out = run_wind_2ts_diagnosis(
            signals=signals,
            fs_hz=ctx.fs_hz,
            profile=profile,
            hypotheses_kb=self._hypotheses_kb,
            maintenance_kb=self._maintenance_kb,
            rpm_series=rpm,
            mean_rpm=ctx.mean_rpm,
            scada=ctx.scada,
            historical_samples=ctx.historical_samples,
            phase_series=phase,
            validated_audit=audit,
        )

        if ctx.mode == ExecutionMode.HYBRID_WITH_NATIVE and ctx.native_runner is not None:
            native_out = ctx.native_runner({
                "equipment_id": ctx.equipment_id,
                "fs_hz": ctx.fs_hz,
                "signals": ctx.signals,
                "scada": ctx.scada,
            })

        return DiagnosisResult(
            plugin_id=self.plugin_id,
            plugin_version=self._manifest["version"],
            mode_used=ctx.mode.value,
            risk_level=out["risk_level"],
            summary=out["summary"],
            r0_audit=out["r0_audit"],
            kinematics=out["kinematics"],
            spatial_localization=out["spatial_localization"],
            wavefront_stats=out["wavefront_stats"],
            regime_assessment=out["regime_assessment"],
            hypotheses=out["hypotheses"],
            maintenance_plan=out["maintenance_plan"],
            visual_evidence=out["visual_evidence"],
            native_comparison=native_out,
        )

    def render_charts(self, result: DiagnosisResult, output_dir: str) -> Dict[str, str]:
        if result.plugin_version=="1.1.0":
            from .trial import draw
            return draw(result,output_dir)
        return render_2ts_diagnostic_charts(result.to_dict(), output_dir)
