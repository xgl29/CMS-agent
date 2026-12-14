"""Discover trusted local equipment packages and dispatch the three engine modes."""

from dataclasses import replace
from importlib import import_module, invalidate_caches
import json
import logging
from pathlib import Path
import re
import sys
from threading import RLock

from engine_versions import CURRENT_ENGINE
from extensions.protocol import DiagnosisResult, ExecutionMode, ExtensionPlugin, PluginRegistry, merge_profile


LOGGER = logging.getLogger("cms-workbench.extensions")
IDENTIFIER = re.compile(r"[a-z][a-z0-9_]*")
ENTRY_POINT = re.compile(r"([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*):([a-zA-Z_]\w*)", re.ASCII)


def _version_number(value):
    if not re.fullmatch(r"\d+(?:\.\d+){1,2}", value):
        raise ValueError("版本号应为数字主版本.次版本[.修订号]。")
    return tuple(int(part) for part in (value + ".0").split(".")[:3])


class PluginManager:
    def __init__(self, directory=None):
        self.directory = Path(directory or Path(__file__).parent).resolve()
        package_paths = sys.modules[__package__].__path__
        if str(self.directory) not in package_paths:
            package_paths.append(str(self.directory))
        self.registry = PluginRegistry()
        self._fingerprint = None
        self._lock = RLock()
        self.refresh()

    def refresh(self):
        with self._lock:
            fingerprint = []
            for path in sorted(self.directory.glob("*/plugin_manifest.json")):
                try:
                    fingerprint.append((path, path.stat().st_mtime_ns))
                except FileNotFoundError:
                    continue
            fingerprint = tuple(fingerprint)
            if fingerprint == self._fingerprint:
                return
            invalidate_caches()
            registry = PluginRegistry()
            for path, _ in fingerprint:
                try:
                    registry.register(self._load(path))
                except Exception:
                    LOGGER.exception("无法加载扩展包 %s", path.parent.name)
            self.registry = registry
            self._fingerprint = fingerprint

    def _load(self, path):
        manifest = json.loads(path.read_text(encoding="utf-8-sig"))
        plugin_id = path.parent.name
        if not IDENTIFIER.fullmatch(plugin_id) or manifest["plugin_id"] != plugin_id:
            raise ValueError("扩展目录须与清单中的 plugin_id 一致。")
        requirement = manifest.get("compatible_cms_agent_version", "")
        if requirement and (not requirement.startswith(">=")
                            or _version_number(CURRENT_ENGINE) < _version_number(requirement[2:])):
            raise ValueError(f"此扩展要求 CMS-agent {requirement}")
        match = ENTRY_POINT.fullmatch(manifest["entry_point"])
        if not match:
            raise ValueError("扩展入口须使用相对模块:类名。")
        entry_module, entry_class = match.groups()
        entry = getattr(import_module(f"{__package__}.{plugin_id}.{entry_module}"), entry_class)
        if not isinstance(entry, type) or not issubclass(entry, ExtensionPlugin):
            raise ValueError("扩展入口须实现 ExtensionPlugin。")
        plugin = entry()
        if plugin.plugin_id != plugin_id:
            raise ValueError("扩展插件标识与清单不一致。")
        return plugin

    def get(self, plugin_id):
        self.refresh()
        try:
            return self.registry.get(plugin_id)
        except KeyError:
            raise FileNotFoundError("扩展包未安装或加载失败。") from None

    def catalog(self):
        self.refresh()
        registry = self.registry
        return [{"manifest": manifest, "presets": registry.get(manifest["plugin_id"]).list_presets()}
                for manifest in registry.list_manifests()]

    @staticmethod
    def profile(plugin, preset_id, overrides):
        presets = plugin.list_presets()
        if hasattr(plugin,"trial_preset"):
            presets.append(plugin.trial_preset())
        if not presets and not preset_id:
            return merge_profile({}, overrides)
        if preset_id:
            preset = next((p for p in presets if p["profile_id"] == preset_id), None)
            if preset is None:
                raise ValueError("指定的设备预设不存在。")
        else:
            default_path = plugin.manifest.get("default_preset", "")
            preset = next((p for p in presets if p.get("path", "").replace("\\", "/") == default_path), presets[0])
        return merge_profile(preset["config"], overrides)

    @staticmethod
    def diagnose(plugin, ctx, native_runner):
        trial=(ctx.profile_override or {}).get("plugin_version")=="1.1.0"
        version="1.1.0" if trial else plugin.manifest["version"]
        audit = plugin.validate_inputs(ctx)
        ctx = replace(ctx, native_runner=native_runner)
        native = None
        if trial and ctx.mode in (ExecutionMode.HYBRID_WITH_NATIVE,ExecutionMode.NATIVE_FALLBACK):
            from .wind_2ts_main_bearing.src.acquisition import prepare
            _,signals,_=prepare(ctx,ctx.profile_override)
        else:
            signals=ctx.signals
        if ctx.mode in (ExecutionMode.HYBRID_WITH_NATIVE, ExecutionMode.NATIVE_FALLBACK):
            native = ctx.native_runner({
                "equipment_id": ctx.equipment_id, "fs_hz": ctx.fs_hz,
                "signals": signals, "scada": ctx.scada, "rpm":audit.get("rpm"),
            })
        if ctx.mode == ExecutionMode.NATIVE_FALLBACK:
            return DiagnosisResult(plugin.plugin_id, version, ctx.mode.value,
                                   native["risk_level"], native["summary"], audit,
                                   hypotheses=native.get("hypotheses", []),
                                   maintenance_plan=native.get("maintenance_plan", {}),
                                   native_comparison=native)
        # Run the extension exactly once. Native comparison is independently qualified.
        if audit["passed"]:
            result = plugin.diagnose(replace(ctx, mode=ExecutionMode.EXTENSION_ONLY, native_runner=None))
        else:
            result = DiagnosisResult(plugin.plugin_id, version, ctx.mode.value,
                                     "数据准入未通过", audit.get("reason", "请按 R0 校验结果补采。"), audit)
        result.r0_audit = audit
        result.mode_used = ctx.mode.value
        result.native_comparison = native
        return result
