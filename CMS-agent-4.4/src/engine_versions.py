"""Engine selectors shared by the workbench, CLI and diagnostic operators."""

CURRENT_ENGINE = "4.3"
VISUAL_ENGINES = frozenset({"4.3", "4.4"})
PHYSICAL_EVIDENCE_ENGINES = {"4.2.1", *VISUAL_ENGINES}
POLICY_ENGINES = {"4.2", *PHYSICAL_EVIDENCE_ENGINES}
SIGNAL_ENGINES = {"4.0", "4.1", *POLICY_ENGINES}


def resolve_engine(requested):
    return CURRENT_ENGINE if requested is None else "4.1" if requested == "4.0" else requested


def migrate_version(record):
    """Do not assign today's default to unversioned archives."""
    engine = record.get("effective_engine") or record.get("engine_version") or record.get("pipeline", {}).get("engine_version")
    old = {"triaxial": "3.6", "flexible": "4.2"}.get(record.get("legacy_entry"))
    return {"effective_engine": resolve_engine(engine) if engine else old,
            "version_source": "record" if engine else "legacy_entry" if old else "unknown"}
