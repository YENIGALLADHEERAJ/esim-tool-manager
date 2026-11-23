"""Health check of the eSim installation itself (not just its dependencies).

Reads the same per-user files eSim reads, the same way eSim reads them
(``configparser`` with ``%(eSim_HOME)s`` interpolation):

* ``~/.esim/config.ini``    written by install-eSim.sh: ``[eSim]`` section with
  eSim_HOME, VERSION, LICENSE, IMAGES, KicadLib, MODELICA_MAP_JSON.
* ``~/.esim/workspace.txt`` written by the eSim GUI: ``"<0|2> <path>"``.
* ``~/.nghdl/config.ini``   written by install-nghdl.sh: ``[NGHDL]``, ``[SRC]``
  and, when Icarus was built with libvvp, ``[COSIM]``.

Sources: FOSSEE/eSim ``src/configuration/paths.py`` and ``Appconfig.py``,
``Ubuntu/install-eSim.sh`` (createConfigFile) and ``nghdl/install-nghdl.sh``.
"""

from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

DOWNLOAD_URL = "https://esim.fossee.in/downloads"

# Keys install-eSim.sh writes under [eSim]; eSim_HOME itself is checked first.
# Missing VERSION / KicadLib breaks eSim; the others degrade single features.
ESIM_PATH_KEYS = {
    "VERSION": "fail",
    "KicadLib": "fail",
    "LICENSE": "warn",
    "IMAGES": "warn",
    "MODELICA_MAP_JSON": "warn",
}
NGHDL_PATH_KEYS = [("NGHDL", "NGHDL_HOME"), ("NGHDL", "DIGITAL_MODEL"), ("NGHDL", "RELEASE"),
                   ("SRC", "SRC_HOME")]
COSIM_KEYS = ["IVERILOG", "VVP"]


@dataclass
class Check:
    area: str      # "eSim", "workspace", "NGHDL", "profile"
    name: str
    status: str    # "ok", "info", "warn", "fail"
    detail: str
    fix: str = ""


@dataclass
class EsimInstall:
    installed: bool
    version: Optional[str] = None
    home: Optional[str] = None
    # The virtualenv eSim runs in (install-eSim.sh: ~/.esim/env, created with
    # --system-site-packages); eSim's pip packages live there, not in system Python.
    python: Optional[str] = None
    checks: List[Check] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(c.status == "fail" for c in self.checks)

    def problems(self) -> List[Check]:
        return [c for c in self.checks if c.status in ("warn", "fail")]


class _CaseKeepingParser(configparser.ConfigParser):
    """ConfigParser (BasicInterpolation, like eSim) that keeps "eSim_HOME" / "KicadLib" as written."""

    def optionxform(self, optionstr: str) -> str:
        return optionstr


def _parser(path: Path) -> configparser.ConfigParser:
    parser = _CaseKeepingParser()
    with open(path, encoding="utf-8") as fh:
        parser.read_file(fh)
    return parser


def _get(parser: configparser.ConfigParser, section: str, key: str) -> Optional[str]:
    try:
        return parser.get(section, key)
    except (configparser.NoSectionError, configparser.NoOptionError):
        return None


def inspect(user_home: Optional[Path] = None) -> EsimInstall:
    home = Path(user_home) if user_home else Path(os.path.expanduser("~"))
    result = EsimInstall(installed=False)
    _check_esim_config(home, result)
    if result.installed:
        _check_venv(home, result)
        _check_workspace(home, result)
    _check_nghdl(home, result)
    return result


def venv_python(user_home: Path) -> Optional[Path]:
    """Interpreter of eSim's virtualenv (~/.esim/env), if it exists."""
    env = Path(user_home) / ".esim" / "env"
    for candidate in (env / "bin" / "python3", env / "bin" / "python", env / "Scripts" / "python.exe"):
        if candidate.is_file():
            return candidate
    return None


def _check_venv(home: Path, result: EsimInstall) -> None:
    python = venv_python(home)
    if python:
        result.python = str(python)
        result.checks.append(Check("eSim", "virtualenv", "ok",
                                   f"{python} (eSim's Python packages are checked here)"))
    elif (home / ".esim" / "env").exists():
        result.checks.append(Check("eSim", "virtualenv", "fail",
                                   f"{home / '.esim' / 'env'} exists but has no Python interpreter",
                                   "re-run eSim's installer to recreate the virtualenv"))


def _check_esim_config(home: Path, result: EsimInstall) -> None:
    cfg = home / ".esim" / "config.ini"
    checks = result.checks
    if not cfg.exists():
        checks.append(Check("eSim", "config.ini", "warn",
                            f"eSim is not installed for this user ({cfg} not found)",
                            f"install eSim from {DOWNLOAD_URL} after the tools are ready"))
        return
    try:
        parser = _parser(cfg)
    except (OSError, configparser.Error) as exc:
        checks.append(Check("eSim", "config.ini", "fail", f"cannot parse {cfg}: {exc}",
                            "re-run eSim's installer to regenerate it"))
        return
    if not parser.has_section("eSim"):
        checks.append(Check("eSim", "config.ini", "fail", f"{cfg} has no [eSim] section",
                            "re-run eSim's installer to regenerate it"))
        return
    result.installed = True
    esim_home = _get(parser, "eSim", "eSim_HOME")
    result.home = esim_home
    if not esim_home or not Path(esim_home).is_dir():
        checks.append(Check("eSim", "eSim_HOME", "fail",
                            f"eSim_HOME points to {esim_home!r}, which does not exist "
                            "(eSim folder moved or deleted?)",
                            f"set eSim_HOME in {cfg} or re-run install-eSim.sh from the eSim folder"))
        return
    checks.append(Check("eSim", "eSim_HOME", "ok", esim_home))

    for key, severity in ESIM_PATH_KEYS.items():
        try:
            value = _get(parser, "eSim", key)
        except configparser.InterpolationError as exc:
            checks.append(Check("eSim", key, "fail", f"bad interpolation: {exc}",
                                f"fix {key} in {cfg}"))
            continue
        if value is None:
            checks.append(Check("eSim", key, severity, f"{key} missing from {cfg}",
                                "re-run eSim's installer"))
        elif Path(value).exists():
            checks.append(Check("eSim", key, "ok", value))
        else:
            checks.append(Check("eSim", key, severity, f"{value} does not exist",
                                "re-run eSim's installer (the eSim folder looks incomplete)"))

    version_file = _get(parser, "eSim", "VERSION")
    if version_file and Path(version_file).is_file():
        text = Path(version_file).read_text(encoding="utf-8", errors="replace").strip()
        result.version = text.splitlines()[0].strip() if text else None


def _check_workspace(home: Path, result: EsimInstall) -> None:
    ws_file = home / ".esim" / "workspace.txt"
    default = home / "eSim-Workspace"
    if not ws_file.exists():
        result.checks.append(Check("workspace", "workspace.txt", "info",
                                   f"no workspace chosen yet; eSim asks on first start (default {default})"))
        return
    line = ws_file.read_text(encoding="utf-8", errors="replace").strip().splitlines()
    parts = line[0].split(" ", 1) if line else []
    if len(parts) != 2 or not parts[1].strip():
        result.checks.append(Check("workspace", "workspace.txt", "warn",
                                   f"{ws_file} is malformed; eSim falls back to {default}",
                                   "pick the workspace again from eSim's start-up dialog"))
        return
    check, path = parts[0], parts[1].strip()
    if check not in ("0", "2"):
        result.checks.append(Check("workspace", "workspace.txt", "warn",
                                   f"unexpected flag {check!r} (eSim only writes 0 or 2); eSim resets it",
                                   "pick the workspace again from eSim's start-up dialog"))
    ws = Path(path)
    if not ws.is_dir():
        result.checks.append(Check("workspace", "folder", "warn",
                                   f"workspace {path} does not exist; eSim will ask for a new one",
                                   f"create it (mkdir \"{path}\") or choose another in eSim"))
    elif not os.access(ws, os.W_OK):
        result.checks.append(Check("workspace", "folder", "fail",
                                   f"workspace {path} is not writable; eSim cannot save projects",
                                   "fix the folder permissions or choose another workspace"))
    else:
        result.checks.append(Check("workspace", "folder", "ok", path))


def _check_nghdl(home: Path, result: EsimInstall) -> None:
    cfg = home / ".nghdl" / "config.ini"
    if not cfg.exists():
        if result.installed:
            result.checks.append(Check("NGHDL", "config.ini", "info",
                                       "NGHDL not configured (only needed for VHDL/Verilog co-simulation)"))
        return
    try:
        parser = _parser(cfg)
    except (OSError, configparser.Error) as exc:
        result.checks.append(Check("NGHDL", "config.ini", "fail", f"cannot parse {cfg}: {exc}",
                                   "re-run nghdl/install-nghdl.sh --install"))
        return
    for section, key in NGHDL_PATH_KEYS:
        try:
            value = _get(parser, section, key)
        except configparser.InterpolationError as exc:
            result.checks.append(Check("NGHDL", key, "fail", f"bad interpolation: {exc}", f"fix {key} in {cfg}"))
            continue
        if value is None:
            result.checks.append(Check("NGHDL", key, "warn", f"[{section}] {key} missing from {cfg}",
                                       "re-run nghdl/install-nghdl.sh --install"))
        elif Path(value).exists():
            result.checks.append(Check("NGHDL", key, "ok", value))
        else:
            result.checks.append(Check("NGHDL", key, "fail", f"{value} does not exist",
                                       "re-run nghdl/install-nghdl.sh --install"))
    if parser.has_section("COSIM"):
        for key in COSIM_KEYS:
            value = _get(parser, "COSIM", key)
            if value and Path(value).exists():
                result.checks.append(Check("NGHDL", key, "ok", value))
            elif value:
                result.checks.append(Check("NGHDL", key, "fail",
                                           f"{value} does not exist; d_cosim co-simulation will fail",
                                           "re-run nghdl/install-nghdl.sh --install"))
    elif result.installed:
        result.checks.append(Check("NGHDL", "COSIM", "info",
                                   "no [COSIM] section: Icarus libvvp build absent, d_cosim co-simulation off"))


def profile_for_version(version: Optional[str], available: List[str]) -> Optional[str]:
    """Map an installed eSim version ("2.6", "2.5.1") to a profile name, if one exists."""
    if not version:
        return None
    parts = version.strip().split(".")
    if len(parts) < 2 or not parts[0].isdigit():
        return None
    name = f"esim-{parts[0]}.{''.join(ch for ch in parts[1] if ch.isdigit())}"
    return name if name in available else None
