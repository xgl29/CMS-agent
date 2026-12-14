"""Compatibility entry for core.diagnostics_v40."""
import sys

from core import diagnostics_v40 as _implementation

sys.modules[__name__] = _implementation
