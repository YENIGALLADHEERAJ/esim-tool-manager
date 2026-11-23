"""Detect the operating system, distribution and privilege level."""

from __future__ import annotations

import os
import platform
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict


@dataclass
class PlatformInfo:
    system: str  # "linux", "windows" or "darwin"
    release: str
    distro_id: str
    distro_version: str
    arch: str
    is_admin: bool
    python: str

    def describe(self) -> str:
        if self.system == "linux" and self.distro_id:
            name = f"{self.distro_id} {self.distro_version}".strip()
        else:
            name = f"{self.system} {self.release}"
        return f"{name} ({self.arch})"


def _os_release(path: Path = Path("/etc/os-release")) -> Dict[str, str]:
    values: Dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"')
    except OSError:
        pass
    return values


def _is_admin(system: str) -> bool:
    if system == "windows":
        if sys.platform != "win32":  # also tells type checkers ctypes.windll exists below
            return False
        import ctypes

        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except OSError:
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


def detect() -> PlatformInfo:
    system = platform.system().lower()
    release = _os_release() if system == "linux" else {}
    return PlatformInfo(
        system=system,
        # platform.release() says "10" on Windows 11; the build number is unambiguous.
        release=platform.version() if system == "windows" else platform.release(),
        distro_id=release.get("ID", ""),
        distro_version=release.get("VERSION_ID", ""),
        arch=platform.machine(),
        is_admin=_is_admin(system),
        python=sys.version.split()[0],
    )
