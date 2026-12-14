"""Compatibility entry for core.envelope_v40_operator."""
import sys

from core import envelope_v40_operator as _implementation

sys.modules[__name__] = _implementation
