"""Compatibility entry for core.physical_evidence_v421."""
import sys

from core import physical_evidence_v421 as _implementation

sys.modules[__name__] = _implementation
