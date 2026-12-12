"""Wind 2TS Separated Tapered Roller Main Bearing Extension Pack for CMS-agent."""

from .plugin_interface import (
    DiagnosisContext,
    DiagnosisResult,
    ExecutionMode,
    ExtensionPlugin,
    PluginRegistry,
)
from .plugin_entry import Wind2TSMainBearingPlugin

__all__ = [
    "DiagnosisContext",
    "DiagnosisResult",
    "ExecutionMode",
    "ExtensionPlugin",
    "PluginRegistry",
    "Wind2TSMainBearingPlugin",
]
