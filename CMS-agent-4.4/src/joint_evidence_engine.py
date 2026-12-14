"""Compatibility entry for core.joint_evidence_engine."""
import sys

from core import joint_evidence_engine as _implementation

sys.modules[__name__] = _implementation
