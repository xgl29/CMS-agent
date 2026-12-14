"""Contracts for equipment algorithms installed alongside the CMS-agent engine."""

from abc import ABC, abstractmethod
from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

import numpy as np


class ExecutionMode(str, Enum):
    EXTENSION_ONLY = "extension_only"
    HYBRID_WITH_NATIVE = "hybrid_with_native"
    NATIVE_FALLBACK = "native_fallback"


@dataclass
class DiagnosisContext:
    equipment_id: str
    fs_hz: float
    signals: dict[str, np.ndarray]
    rpm_series: np.ndarray | None = None
    mean_rpm: float | None = None
    tacho_pulse_indices: np.ndarray | None = None
    scada: dict[str, Any] = field(default_factory=dict)
    historical_samples: list[dict[str, Any]] = field(default_factory=list)
    profile_override: dict[str, Any] | None = None
    mode: ExecutionMode = ExecutionMode.EXTENSION_ONLY
    native_runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    shaft_reference: dict[str, Any] | None = None


@dataclass
class DiagnosisResult:
    plugin_id: str
    plugin_version: str
    mode_used: str
    risk_level: str
    summary: str
    r0_audit: dict[str, Any]
    kinematics: dict[str, Any] = field(default_factory=dict)
    spatial_localization: dict[str, Any] = field(default_factory=dict)
    wavefront_stats: dict[str, Any] = field(default_factory=dict)
    regime_assessment: dict[str, Any] = field(default_factory=dict)
    hypotheses: list[dict[str, Any]] = field(default_factory=list)
    maintenance_plan: dict[str, Any] = field(default_factory=dict)
    visual_evidence: dict[str, Any] = field(default_factory=dict)
    native_comparison: dict[str, Any] | None = None

    def to_dict(self):
        row=vars(self).copy()
        if self.plugin_version=="1.1.0":
            row.update(schema_version="4.4",per_bearing=self.spatial_localization.get("per_bearing",{}))
        return row


def merge_profile(base, overrides):
    """Merge mappings without mutating a preset. List values replace the preset list."""
    merged = deepcopy(base)
    for key, value in (overrides or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_profile(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


class ExtensionPlugin(ABC):
    @property
    @abstractmethod
    def plugin_id(self) -> str:
        """Identifier shared with the package directory and manifest."""

    @property
    @abstractmethod
    def manifest(self) -> dict[str, Any]:
        """Declarative defaults and frontend capabilities."""

    @abstractmethod
    def list_presets(self) -> list[dict[str, Any]]:
        """Return a list of profile IDs, labels and configuration objects."""

    @abstractmethod
    def validate_inputs(self, ctx: DiagnosisContext) -> dict[str, Any]:
        """Run R0 and return a dictionary with a boolean passed field."""

    @abstractmethod
    def diagnose(self, ctx: DiagnosisContext) -> DiagnosisResult:
        """Return the extension result. The host can also run the native engine."""

    @abstractmethod
    def render_charts(self, result: DiagnosisResult, output_dir: str) -> dict[str, str]:
        """Map chart keys to files written inside output_dir."""

    def preview_profile(self, profile):
        """Return optional theoretical-order rows for the parameter editor."""
        return {}


class PluginRegistry:
    def __init__(self):
        self._plugins: dict[str, ExtensionPlugin] = {}

    def register(self, plugin: ExtensionPlugin):
        if plugin.plugin_id in self._plugins:
            raise ValueError(f"扩展包标识重复 {plugin.plugin_id}")
        self._plugins[plugin.plugin_id] = plugin

    def get(self, plugin_id: str) -> ExtensionPlugin:
        return self._plugins[plugin_id]

    def list_manifests(self):
        return [plugin.manifest for plugin in self._plugins.values()]
