"""Compatibility entry for core.v40_reasoning."""
import sys

from core import v40_reasoning as _implementation

sys.modules[__name__] = _implementation
