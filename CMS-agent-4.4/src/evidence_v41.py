"""Compatibility entry for core.evidence_v41."""
import sys

from core import evidence_v41 as _implementation

sys.modules[__name__] = _implementation
