"""Compatibility entry for core.family_policy."""
import sys

from core import family_policy as _implementation

sys.modules[__name__] = _implementation
