"""Engine selectors shared by the workbench, CLI and diagnostic operators."""

CURRENT_ENGINE = "4.3"
PHYSICAL_EVIDENCE_ENGINES = {"4.2.1", CURRENT_ENGINE}
POLICY_ENGINES = {"4.2", *PHYSICAL_EVIDENCE_ENGINES}
SIGNAL_ENGINES = {"4.0", "4.1", *POLICY_ENGINES}
