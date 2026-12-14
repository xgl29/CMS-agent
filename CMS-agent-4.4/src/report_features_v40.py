"""Compatibility entry for reporting.report_features_v40."""
import sys

from reporting import report_features_v40 as _implementation

sys.modules[__name__] = _implementation
