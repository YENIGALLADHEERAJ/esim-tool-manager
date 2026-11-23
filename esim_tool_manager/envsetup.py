"""PATH and environment-variable management.

``write_scripts`` generates shell snippets that put every detected tool on
PATH and export ``ESIM_<TOOL>`` variables pointing at each binary, so eSim (or
a user) can find them regardless of where they were installed.

``persist`` makes that permanent: on Linux/macOS it adds one ``source`` line to
the shell rc files; on Windows it appends the directories to the *user* PATH
in the registry (never the system PATH).
"""

from __future__ import annotations

import importlib
import os
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, TypedDict

from .detector import ToolStatus

MARKER = "# added by esim-tool-manager"


class EnvSpec(TypedDict):
    dirs: List[str]          # tool directories to put on PATH, in order
    vars: Dict[str, str]     # ESIM_<TOOL> -> path of the binary


def env_var_name(tool: str) -> str:
    return "ESIM_" + re.sub(r"[^A-Za-z0-9]", "_", tool).upper().replace("__", "_").strip("_")


def collect(statuses: Iterable[ToolStatus]) -> EnvSpec:
    dirs: List[str] = []
    variables: Dict[str, str] = {}
    for st in statuses:
        if st.kind != "system" or not st.path:
            continue
        directory = os.path.dirname(st.path)
        if directory not in dirs:
            dirs.append(directory)
        variables[env_var_name(st.name)] = st.path
    return EnvSpec(dirs=dirs, vars=variables)


def missing_from_path(dirs: Iterable[str], current_path: Optional[str] = None,
                      sep: str = os.pathsep) -> List[str]:
    """Directories in ``dirs`` not already listed in ``current_path`` (default: $PATH).

    ``sep`` is the list separator; the Windows registry PATH always uses ";".
    """
    current = current_path if current_path is not None else os.environ.get("PATH", "")
    entries = {os.path.normcase(os.path.normpath(p)) for p in current.split(sep) if p}
    return [d for d in dirs if os.path.normcase(os.path.normpath(d)) not in entries]


def render_sh(env: EnvSpec) -> str:
    lines = ["#!/bin/sh", MARKER, ""]
    if env["dirs"]:
        joined = ":".join(env["dirs"])
        lines.append(f'export PATH="{joined}:$PATH"')
    for key, value in env["vars"].items():
        lines.append(f'export {key}="{value}"')
    return "\n".join(lines) + "\n"


def render_ps1(env: EnvSpec) -> str:
    lines = [MARKER, ""]
    if env["dirs"]:
        joined = ";".join(env["dirs"])
        lines.append(f'$env:Path = "{joined};" + $env:Path')
    for key, value in env["vars"].items():
        lines.append(f'$env:{key} = "{value}"')
    return "\n".join(lines) + "\n"


def write_scripts(home: Path, env: EnvSpec) -> Dict[str, Path]:
    home.mkdir(parents=True, exist_ok=True)
    paths = {"sh": home / "esim-env.sh", "ps1": home / "esim-env.ps1"}
    # open(newline=...) rather than Path.write_text(newline=...), which needs Python 3.10+.
    with open(paths["sh"], "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_sh(env))
    paths["ps1"].write_text(render_ps1(env), encoding="utf-8")
    return paths


def persist(system: str, home: Path, env: EnvSpec, dry_run: bool = False) -> List[str]:
    """Make the environment permanent. Returns a list of human-readable changes."""
    if system == "windows":
        return _persist_windows(env["dirs"], dry_run)
    return _persist_posix(home / "esim-env.sh", dry_run)


def _persist_posix(script: Path, dry_run: bool) -> List[str]:
    line = f'[ -f "{script}" ] && . "{script}"  {MARKER}'
    changes = []
    for rc in (Path.home() / ".bashrc", Path.home() / ".zshrc"):
        if rc.name == ".zshrc" and not rc.exists():
            continue
        content = rc.read_text(encoding="utf-8") if rc.exists() else ""
        if MARKER in content:
            continue
        changes.append(f"append source line to {rc}")
        if not dry_run:
            with rc.open("a", encoding="utf-8") as fh:
                fh.write(("\n" if content and not content.endswith("\n") else "") + line + "\n")
    return changes


def _persist_windows(dirs: List[str], dry_run: bool) -> List[str]:
    # Imported by name so the module also loads (and type-checks) on Linux and
    # macOS, and so tests can substitute a fake registry.
    winreg = importlib.import_module("winreg")

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            current, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current, kind = "", winreg.REG_EXPAND_SZ
        new_dirs = missing_from_path(dirs, current, sep=";")
        if not new_dirs:
            return []
        changes = [f"add {d} to user PATH" for d in new_dirs]
        if not dry_run:
            updated = ";".join([p for p in [current.rstrip(";")] if p] + new_dirs)
            winreg.SetValueEx(key, "Path", 0, kind, updated)
            _broadcast_env_change()
        return changes


def _broadcast_env_change() -> None:
    """Tell running programs (Explorer, new terminals) that the environment changed."""
    if sys.platform != "win32":  # also tells type checkers ctypes.windll exists below
        return
    import ctypes

    HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x1A, 0x2
    try:
        ctypes.windll.user32.SendMessageTimeoutW(
            HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment", SMTO_ABORTIFHUNG, 5000, None
        )
    except OSError:
        pass
