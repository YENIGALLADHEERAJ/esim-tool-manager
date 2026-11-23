"""Tool registry: what eSim needs, how to detect it and how to install it.

The registry is data, not code. Defaults ship in ``data/tools.json``; a user
can add tools or override fields by dropping a ``tools.json`` with the same
shape into the app home directory. Entries are merged by ``name``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from .version import satisfies, validate_spec

DEFAULT_REGISTRY = Path(__file__).parent / "data" / "tools.json"
PROFILE_DIR = Path(__file__).parent / "data" / "profiles"


class RegistryError(Exception):
    """Raised for unknown tools, bad registry files or dependency cycles."""


@dataclass
class Tool:
    name: str
    description: str = ""
    category: str = "core"
    kind: str = "system"  # "system" (binary on PATH) or "python" (pip package)
    required: bool = True
    executables: List[str] = field(default_factory=list)
    version_args: List[str] = field(default_factory=lambda: ["--version"])
    version_regex: str = r"(\d+(?:\.\d+)*)"
    version_spec: str = ""
    packages: Dict[str, str] = field(default_factory=dict)
    search_paths: Dict[str, List[str]] = field(default_factory=dict)
    manual_url: str = ""
    depends_on: List[str] = field(default_factory=list)
    # Operating systems the tool applies to ("linux", "windows", "darwin"); empty = all.
    platforms: List[str] = field(default_factory=list)
    # Version to install when the package manager's latest falls outside version_spec.
    recommended_version: str = ""
    # Install from this exact source instead of the registry package, e.g. a pinned
    # GitHub tarball for pip: {"pip": "https://github.com/org/repo/tarball/<commit>"}.
    sources: Dict[str, str] = field(default_factory=dict)
    # Builds that run but cannot work with eSim, recognised from the version
    # output: [{"regex": "mcode", "reason": "..."}] marks the tool incompatible.
    reject_patterns: List[Dict[str, str]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict) -> "Tool":
        known = {f for f in cls.__dataclass_fields__}
        unknown = set(data) - known
        if unknown:
            raise RegistryError(f"tool {data.get('name')!r}: unknown fields {sorted(unknown)}")
        if "name" not in data:
            raise RegistryError("every tool needs a 'name'")
        tool = cls(**data)
        try:
            validate_spec(tool.version_spec)
        except ValueError as exc:
            raise RegistryError(f"tool {tool.name!r}: {exc}") from exc
        if tool.kind not in ("system", "python"):
            raise RegistryError(f"tool {tool.name!r}: kind must be 'system' or 'python'")
        for pattern in tool.reject_patterns:
            if not isinstance(pattern, dict) or "regex" not in pattern:
                raise RegistryError(f"tool {tool.name!r}: reject_patterns entries need a 'regex'")
            try:
                re.compile(pattern["regex"])
            except re.error as exc:
                raise RegistryError(f"tool {tool.name!r}: bad reject regex: {exc}") from exc
        try:
            re.compile(tool.version_regex)
        except re.error as exc:
            raise RegistryError(f"tool {tool.name!r}: bad version_regex: {exc}") from exc
        if tool.recommended_version and not satisfies(tool.recommended_version, tool.version_spec):
            raise RegistryError(
                f"tool {tool.name!r}: recommended_version {tool.recommended_version} "
                f"does not satisfy {tool.version_spec}"
            )
        return tool

    def package_for(self, manager: str) -> Optional[str]:
        return self.packages.get(manager) or None

    def applies_to(self, system: str) -> bool:
        return not self.platforms or system in self.platforms


@dataclass
class Profile:
    """Release-specific requirements, e.g. what eSim 2.5 vs 2.6 needs."""

    name: str
    description: str = ""
    source: str = ""
    unsupported: List[dict] = field(default_factory=list)
    path: Optional[Path] = None

    def unsupported_reason(self, distro_id: str, distro_version: str) -> Optional[str]:
        for entry in self.unsupported:
            if entry.get("distro") == distro_id and entry.get("version") == distro_version:
                return entry.get("reason", "not supported")
        return None


def profile_dirs(user_home: Optional[Path] = None) -> List[Path]:
    dirs = [PROFILE_DIR]
    if user_home:
        dirs.insert(0, Path(user_home) / "profiles")  # user profiles win
    return dirs


def available_profiles(user_home: Optional[Path] = None) -> List[Profile]:
    seen: Dict[str, Profile] = {}
    for directory in reversed(profile_dirs(user_home)):
        for path in sorted(directory.glob("*.json")):
            data = _read_json(path)
            seen[path.stem] = _profile_meta(path.stem, data, path)
    return list(seen.values())


def _profile_meta(name: str, data: dict, path: Path) -> Profile:
    return Profile(name=data.get("name", name), description=data.get("description", ""),
                   source=data.get("source", ""), unsupported=data.get("unsupported", []), path=path)


class Registry:
    def __init__(self, tools: Iterable[Tool], profile: Optional[Profile] = None):
        self.tools: Dict[str, Tool] = {}
        self.profile = profile
        for tool in tools:
            self.tools[tool.name] = tool
        self._check_references()

    # -- loading -----------------------------------------------------------
    @classmethod
    def load(cls, user_file: Optional[Path] = None, profile: Optional[str] = None,
             user_home: Optional[Path] = None) -> "Registry":
        """Merge, in order: built-in tools -> profile overrides -> user tools.json."""
        raw = {t["name"]: t for t in _tools(DEFAULT_REGISTRY)}
        meta = None
        if profile:
            path = next((d / f"{profile}.json" for d in profile_dirs(user_home)
                         if (d / f"{profile}.json").exists()), None)
            if path is None:
                names = ", ".join(p.name for p in available_profiles(user_home))
                raise RegistryError(f"unknown profile {profile!r}; available: {names}")
            data = _read_json(path)
            meta = _profile_meta(profile, data, path)
            _merge(raw, _tools(path, data), path)
        if user_file and Path(user_file).exists():
            _merge(raw, _tools(Path(user_file)), Path(user_file))
        return cls((Tool.from_dict(entry) for entry in raw.values()), meta)

    # -- lookup ------------------------------------------------------------
    def get(self, name: str) -> Tool:
        tool = self.tools.get(name)
        if tool is None:
            # Be forgiving about case: "pyqt5" -> "PyQt5".
            matches = [t for n, t in self.tools.items() if n.lower() == name.lower()]
            if not matches:
                raise RegistryError(
                    f"unknown tool {name!r}; known tools: {', '.join(sorted(self.tools))}"
                )
            tool = matches[0]
        return tool

    def names(self) -> List[str]:
        return list(self.tools)

    # -- dependency graph --------------------------------------------------
    def resolve(self, names: Iterable[str]) -> List[str]:
        """Return ``names`` plus all transitive dependencies, dependencies first.

        Uses a depth-first topological sort and reports cycles with the full
        path, e.g. ``a -> b -> a``.
        """
        order: List[str] = []
        state: Dict[str, str] = {}

        def visit(name: str, path: List[str]) -> None:
            name = self.get(name).name
            if state.get(name) == "done":
                return
            if state.get(name) == "visiting":
                raise RegistryError("dependency cycle: " + " -> ".join(path + [name]))
            state[name] = "visiting"
            for dep in self.tools[name].depends_on:
                visit(dep, path + [name])
            state[name] = "done"
            order.append(name)

        for name in names:
            visit(name, [])
        return order

    def _check_references(self) -> None:
        for tool in self.tools.values():
            for dep in tool.depends_on:
                if dep not in self.tools:
                    raise RegistryError(f"tool {tool.name!r} depends on unknown tool {dep!r}")
        self.resolve(self.tools)  # raises on cycles


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RegistryError(f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RegistryError(f"{path}: expected a JSON object")
    return data


def _tools(path: Path, data: Optional[dict] = None) -> list:
    data = data if data is not None else _read_json(path)
    tools = data.get("tools")
    if not isinstance(tools, list):
        raise RegistryError(f"{path}: expected an object with a 'tools' list")
    return tools


def _merge(raw: Dict[str, dict], entries: list, source: Path) -> None:
    for entry in entries:
        name = entry.get("name")
        if not name:
            raise RegistryError(f"{source}: every tool needs a 'name'")
        raw[name] = {**raw.get(name, {}), **entry}
