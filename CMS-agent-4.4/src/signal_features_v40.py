"""Compatibility entry for core.signal_ops."""
import sys

from core import signal_ops as _implementation

sys.modules[__name__] = _implementation
