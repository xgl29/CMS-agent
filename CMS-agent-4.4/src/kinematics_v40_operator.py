"""Compatibility entry for core.kinematics_v40_operator."""
import sys

from core import kinematics_v40_operator as _implementation

sys.modules[__name__] = _implementation
