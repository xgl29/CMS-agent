"""Compatibility entry for core.fault_hypothesis_engine."""
import sys

from core import fault_hypothesis_engine as _implementation

sys.modules[__name__] = _implementation
