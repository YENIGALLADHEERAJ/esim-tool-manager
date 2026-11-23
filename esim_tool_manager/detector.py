"""Find installed tools and work out their versions."""

from __future__ import annotations

import glob
import os
import re
import shutil
from dataclasses import asdict, dataclass
from typing import Callable, List, Optional, Tuple

from .config import Config
from .package_managers import PackageManager
from .registry import Tool
from .runner import Runner
from .version import satisfies


@dataclass
class ToolStatus:
    name: str
    kind: str
    category: str
    required: bool
    installed: bool
    version: Optional[str]
    path: Optional[str]
    spec: str
    compatible: Optional[bool]
    source: str = ""  # where it was found: PATH, config, search path, package manager, pip
    note: str = ""

    @property
    def state(self) -> str:
        if not self.installed:
            return "missing"
        if self.compatible is None:
            return "unknown-version"
        return "ok" if self.compatible else "incompatible"

    def to_dict(self) -> dict:
        data = asdict(self)
        data["state"] = self.state
        return data


def effective_spec(tool: Tool, config: Config) -> str:
    pin = config.pins.get(tool.name)
    return f"=={pin}" if pin else tool.version_spec


class Detector:
    def __init__(
        self,
        runner: Runner,
        config: Config,
        system: str,
        which: Callable[[str], Optional[str]] = shutil.which,
        isfile: Callable[[str], bool] = os.path.isfile,
        glob_fn: Callable[[str], List[str]] = glob.glob,
    ):
        self.runner = runner
        self.config = config
        self.system = system
        self.which = which
        self.isfile = isfile
        self.glob = glob_fn

    # -- locating binaries -----------------------------------------------
    def _in_dir(self, directory: str, tool: Tool) -> Optional[str]:
        suffixes = ["", ".exe"] if self.system == "windows" else [""]
        for exe in tool.executables:
            for suffix in suffixes:
                candidate = os.path.join(directory, exe + suffix)
                if self.isfile(candidate):
                    return os.path.normpath(candidate)
        return None

    def locate(self, tool: Tool) -> Tuple[Optional[str], str]:
        override = self.config.tool_paths.get(tool.name)
        if override:
            override = os.path.expandvars(os.path.expanduser(override))
            if self.isfile(override):
                return os.path.normpath(override), "config"
            found = self._in_dir(override, tool)
            if found:
                return found, "config"
        for exe in tool.executables:
            found = self.which(exe)
            if found:
                return found, "PATH"
        for pattern in tool.search_paths.get(self.system, []):
            # Newest-looking directory first, e.g. KiCad/9.0 before KiCad/8.0.
            pattern = os.path.expanduser(os.path.expandvars(pattern))
            for directory in sorted(self.glob(pattern), reverse=True):
                found = self._in_dir(directory, tool)
                if found:
                    return found, "search path"
        return None, ""

    def probe(self, tool: Tool, path: str) -> Tuple[Optional[str], Optional[str]]:
        """Run the tool's version command. Returns (version, rejection reason)."""
        result = self.runner.run([path] + tool.version_args, timeout=self.config.version_timeout)
        match = re.search(tool.version_regex, result.output, re.IGNORECASE | re.MULTILINE)
        rejected = next(
            (p.get("reason") or f"output matches {p['regex']!r}" for p in tool.reject_patterns
             if re.search(p["regex"], result.output, re.IGNORECASE | re.MULTILINE)),
            None,
        )
        return (match.group(1) if match else None), rejected

    def binary_version(self, tool: Tool, path: str) -> Optional[str]:
        return self.probe(tool, path)[0]

    # -- full status -------------------------------------------------------
    def status(self, tool: Tool, manager: Optional[PackageManager]) -> ToolStatus:
        spec = effective_spec(tool, self.config)
        status = ToolStatus(
            name=tool.name, kind=tool.kind, category=tool.category, required=tool.required,
            installed=False, version=None, path=None, spec=spec, compatible=None,
        )
        package = tool.package_for(manager.name) if manager else None
        rejected: Optional[str] = None

        if tool.kind == "python":
            if manager and package:
                status.version = manager.installed_version(package)
                status.installed = status.version is not None
                status.source = "pip"
        else:
            status.path, status.source = self.locate(tool)
            status.installed = status.path is not None
            if status.path:
                status.version, rejected = self.probe(tool, status.path)
            # Fall back to the package database: covers tools whose binary
            # does not report a version, or that are installed but not on PATH.
            if status.version is None and manager and package:
                pkg_version = manager.installed_version(package)
                if pkg_version:
                    status.version = pkg_version
                    if not status.installed:
                        status.installed = True
                        status.source = f"{manager.name} (not on PATH)"
                        status.note = "installed but not on PATH; run 'env' to fix"

        if status.installed and rejected:
            status.compatible = False
            status.note = rejected
        elif status.installed and status.version:
            status.compatible = satisfies(status.version, spec)
            if not status.compatible:
                status.note = f"version {status.version} does not satisfy {spec}"
        elif status.installed:
            status.note = status.note or "could not determine version"
        return status
