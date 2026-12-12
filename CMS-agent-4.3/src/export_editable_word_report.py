"""Compatibility entry for reporting.export_editable_word_report."""
import sys

from reporting import export_editable_word_report as _implementation

sys.modules[__name__] = _implementation
