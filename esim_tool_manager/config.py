"""User settings, stored as JSON in the app home directory.

App home defaults to ``~/.esim-tool-manager`` and can be moved with the
``ESIM_TM_HOME`` environment variable (handy for tests and portable setups).
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

AUTO_PROFILE = "auto"
# Used by "auto" when no eSim is installed yet: the current eSim release.
DEFAULT_PROFILE = "esim-2.5"

DEFAULTS: Dict[str, Any] = {
    # Which eSim release's requirements to check against (see data/profiles/).
    # "auto" reads the installed eSim's VERSION file and picks the matching one.
    "profile": AUTO_PROFILE,
    # Order in which package managers are tried on each OS.
    "preferred_managers": {
        "windows": ["winget", "choco"],
        "linux": ["apt"],
        "darwin": ["brew"],
    },
    # Exact versions to install and keep, e.g. {"kicad": "8.0.9"}.
    "pins": {},
    # Manual locations for tools that are not on PATH: {"ngspice": "D:/Spice64/bin"}.
    "tool_paths": {},
    # Python interpreter whose packages eSim uses (null = the one running this tool).
    "python": None,
    # Seconds to wait for "<tool> --version" before giving up.
    "version_timeout": 20,
}


def app_home() -> Path:
    return Path(os.environ.get("ESIM_TM_HOME") or Path.home() / ".esim-tool-manager")


class Config:
    def __init__(self, home: Optional[Path] = None):
        self.home = Path(home) if home else app_home()
        self.path = self.home / "config.json"
        self.data: Dict[str, Any] = copy.deepcopy(DEFAULTS)
        if self.path.exists():
            try:
                stored = json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{self.path} is not valid JSON: {exc}") from exc
            _deep_merge(self.data, stored)

    # -- persistence -------------------------------------------------------
    def save(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)  # atomic on the same filesystem

    # -- dotted-key access, e.g. "preferred_managers.linux" ------------------
    def get(self, key: str) -> Any:
        node: Any = self.data
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                raise KeyError(key)
            node = node[part]
        return node

    def set(self, key: str, raw_value: str) -> Any:
        """Set ``key``; ``raw_value`` is parsed as JSON, falling back to a string."""
        try:
            value = json.loads(raw_value)
        except json.JSONDecodeError:
            value = raw_value
        parts = key.split(".")
        if parts[0] not in DEFAULTS:
            raise KeyError(f"unknown setting {parts[0]!r}; valid: {', '.join(DEFAULTS)}")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
        return value

    # -- convenience accessors -------------------------------------------
    @property
    def profile(self) -> Optional[str]:
        return self.data.get("profile") or None

    @property
    def pins(self) -> Dict[str, str]:
        return self.data["pins"]

    @property
    def tool_paths(self) -> Dict[str, str]:
        return self.data["tool_paths"]

    @property
    def python(self) -> Optional[str]:
        return self.data.get("python")

    @property
    def version_timeout(self) -> float:
        return float(self.data.get("version_timeout") or 20)

    def managers_for(self, system: str) -> List[str]:
        return list(self.data["preferred_managers"].get(system, []))

    @property
    def user_registry(self) -> Path:
        return self.home / "tools.json"


def _deep_merge(base: dict, extra: dict) -> None:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
