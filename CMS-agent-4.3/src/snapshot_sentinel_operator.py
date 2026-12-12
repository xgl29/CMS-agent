"""Compatibility entry for core.snapshot_sentinel_operator."""
import sys

from core import snapshot_sentinel_operator as _implementation

sys.modules[__name__] = _implementation
