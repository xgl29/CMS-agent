"""Compatibility entry for reporting.diagnosis_report_visualizer."""
import sys

from reporting import diagnosis_report_visualizer as _implementation

sys.modules[__name__] = _implementation
