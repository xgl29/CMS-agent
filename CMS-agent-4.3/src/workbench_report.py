"""Compatibility entry for reporting.workbench_report."""
import sys

from reporting import workbench_report as _implementation

sys.modules[__name__] = _implementation
