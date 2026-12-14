"""V4.2 设备族筛查策略。参考档位仅用于监测分级。"""
from dataclasses import asdict, dataclass
from math import isfinite

from engine_versions import PHYSICAL_EVIDENCE_ENGINES
from v40_equipment import FAMILY_FOCUS, component_context


DIRECT, GEAR, BELT, MULTI, RECIP, INCOMPLETE = FAMILY_FOCUS
FAMILY_TAGS = {
    DIRECT: frozenset(), GEAR: frozenset({"gear"}), BELT: frozenset({"belt"}),
    MULTI: frozenset({"multi"}), RECIP: frozenset({"recip"}), INCOMPLETE: frozenset(),
}
TAG_ALIASES = {
    "gearbox_drive": "gear", "belt_slip_drive": "belt", "multi_drive_sync": "multi",
    "reciprocating_impact": "recip", "low_speed_heavy_load": "low_speed",
    "screw_compressor": "screw", "magnetic_drive": "magnetic", "chain_drive": "chain",
}
ROTATING_VELOCITY_RISK_MM_S = (11.2, 15.0)
PULSATING_VELOCITY_RISK_MM_S = (17.7, 23.7)
ROLLING_BEARING_HYPOTHESES = frozenset({
    "HYP_BEARING_EARLY_LUBE_RUB", "HYP_BEARING_SPALLING_ASYNC", "HYP_BEARING_OUTER_OR_EDM",
    "HYP_BEARING_OUTER_RACE", "HYP_BEARING_FLUTING_EDM",
})


@dataclass(frozen=True)
class FamilyPolicy:
    family: str
    scope_tags: tuple[str, ...]
    vel_bands_mm_s: tuple[float, float, float]
    kurtosis_normal_ceiling: float
    lf_secondary_peak_min_ratio: float
    blocked_hypotheses: tuple[str, ...]
    velocity_weight: float
    periodic_impact_gate: bool
    velocity_high_alert_mm_s: float = ROTATING_VELOCITY_RISK_MM_S[0]
    velocity_critical_floor_mm_s: float = ROTATING_VELOCITY_RISK_MM_S[1]

    def to_dict(self):
        return asdict(self)


def resolve_family_policy(profile, asset, component_ctx=None, *, engine_version="4.2"):
    profile, asset = profile or {}, asset or {}
    ctx = component_ctx or component_context(profile, asset, asset.get("point_name", ""))
    tags = set(ctx.get("scope_tags", ()))
    tags.update(TAG_ALIASES.get(tag, tag) for tag in profile.get("sub_domain_tags", ()))
    family = profile.get("family") or ctx.get("equipment_family")
    if family not in FAMILY_TAGS:
        family = next((name for tag, name in (("recip", RECIP), ("multi", MULTI), ("belt", BELT),
                     ("gear", GEAR), ("chain", GEAR)) if tag in tags), INCOMPLETE)
    tags.update(FAMILY_TAGS[family])
    role = ctx.get("component_role")
    reciprocating = "recip" in tags and role not in {"motor", "bearing", "coupling"}
    low_speed = "low_speed" in tags
    if asset.get("bearing_type") == "fluid_film":
        tags.add("fluid_film")
    blocked = set()
    if "fluid_film" in tags or asset.get("bearing_type") == "none":
        blocked.update(ROLLING_BEARING_HYPOTHESES)
    if engine_version=="4.4" and asset.get("drive_type")=="belt" and asset.get("drive_type_confirmed") is not False:
        tags.add("belt")
    if "belt" not in tags:
        blocked.add("HYP_BELT_SLIP_ECCENTRIC")
    if reciprocating:
        blocked.add("HYP_UNBALANCE_1X")
    high_alert, critical_floor = PULSATING_VELOCITY_RISK_MM_S if reciprocating else ROTATING_VELOCITY_RISK_MM_S
    if engine_version in PHYSICAL_EVIDENCE_ENGINES:
        high, critical = (profile.get("velocity_high_alert_mm_s", high_alert),
                          profile.get("velocity_critical_floor_mm_s", critical_floor))
        if (not all(isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)
                    for value in (high, critical)) or not 0 < high <= critical):
            raise ValueError("设备族速度筛查线须使用正的 mm/s 数值，且高风险线不得超过紧急核查线。")
        high_alert, critical_floor = float(high), float(critical)
    return FamilyPolicy(
        family=family,
        scope_tags=tuple(sorted(tags)),
        vel_bands_mm_s=(4.5, 7.1, 11.2) if reciprocating else (2.8, 4.5, 7.1),
        kurtosis_normal_ceiling=10.0 if reciprocating else 8.0 if low_speed else 4.5,
        lf_secondary_peak_min_ratio=.12 if tags & {"gear", "belt", "multi", "chain"} else .25,
        blocked_hypotheses=tuple(sorted(blocked)),
        velocity_weight=.60 if low_speed else 1.0,
        periodic_impact_gate=low_speed or reciprocating,
        velocity_high_alert_mm_s=high_alert,
        velocity_critical_floor_mm_s=critical_floor,
    )
