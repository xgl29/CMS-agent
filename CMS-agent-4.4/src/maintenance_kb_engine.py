"""Compatibility entry for core.maintenance_kb_engine."""
import sys

from core import maintenance_kb_engine as _implementation

sys.modules[__name__] = _implementation
