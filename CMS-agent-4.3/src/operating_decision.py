"""Compatibility entry for core.operating_decision."""
import sys

from core import operating_decision as _implementation

sys.modules[__name__] = _implementation
