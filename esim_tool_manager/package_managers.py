"""Adapters for the package managers the tool manager can drive.

Each adapter knows how to build install / upgrade commands and how to ask the
package manager for the latest available and currently installed version.
Adding a new package manager means adding one subclass and registering it in
``MANAGERS``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
from typing import Callable, Dict, List, Optional, Type

from .runner import Runner
from .version import compare, parse_version, to_pip_spec

Which = Callable[[str], Optional[str]]


class PackageManager:
    name = ""
    executable = ""
    needs_admin = False
    # False when the manager can only install its current version (Homebrew).
    supports_exact_versions = True

    def __init__(self, runner: Runner, which: Which = shutil.which):
        self.runner = runner
        self.which = which

    def available(self) -> bool:
        return self.which(self.executable) is not None

    def refresh_cmd(self) -> Optional[List[str]]:
        """Command that refreshes the package index before installing, if any."""
        return None

    def resolve_version(self, package: str, version: str) -> str:
        """Map a plain version ("8.0.8") to the manager's own spelling of it."""
        return version

    def invalidate(self) -> None:
        """Forget cached query results (called after installs)."""

    def install_cmd(self, package: str, version: Optional[str] = None) -> List[str]:
        """Command that installs ``package`` (at exactly ``version`` if given).

        Only pip also accepts ``spec=`` (a version range); OS package managers
        cannot express ranges, so the manager picks a concrete version instead.
        """
        raise NotImplementedError

    def upgrade_cmd(self, package: str) -> List[str]:
        raise NotImplementedError

    def latest_version(self, package: str) -> Optional[str]:
        return None

    def installed_version(self, package: str) -> Optional[str]:
        return None

    # helpers --------------------------------------------------------------
    def _query(self, cmd: List[str], timeout: float = 120) -> str:
        result = self.runner.run(cmd, timeout=timeout)
        return result.stdout if result.ok else ""


class Apt(PackageManager):
    name = "apt"
    executable = "apt-get"
    needs_admin = True

    def _prefix(self) -> List[str]:
        """Privilege escalation plus a non-interactive frontend.

        ``sudo`` asks for a password in the terminal. With no terminal (the
        GUI) ``pkexec`` shows a graphical password prompt instead. ``env`` sets
        DEBIAN_FRONTEND even though sudo resets the environment, so package
        configuration never stops to ask questions.
        """
        is_root = hasattr(os, "geteuid") and os.geteuid() == 0
        has_tty = sys.stdin is not None and sys.stdin.isatty()
        desktop = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        if is_root:
            escalate: List[str] = []
        elif not has_tty and desktop and self.which("pkexec"):
            escalate = ["pkexec"]  # GUI without a terminal: graphical password prompt
        else:
            # Terminals, CI runners (passwordless sudo), SSH sessions.
            escalate = ["sudo"] if self.which("sudo") else []
        return escalate + ["env", "DEBIAN_FRONTEND=noninteractive"]

    def refresh_cmd(self):
        return self._prefix() + ["apt-get", "update"]

    def resolve_version(self, package, version):
        """apt needs the full Debian version: 8.0.8 -> 8.0.8+dfsg-1."""
        out = self._query(["apt-cache", "madison", package])
        for line in out.splitlines():
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 2 and parts[1] and parse_version(parts[1]) is not None:
                if compare(parts[1], version) == 0:
                    return parts[1]
        return version

    def install_cmd(self, package, version=None):
        target = f"{package}={version}" if version else package
        return self._prefix() + ["apt-get", "install", "-y", target]

    def upgrade_cmd(self, package):
        return self._prefix() + ["apt-get", "install", "--only-upgrade", "-y", package]

    def latest_version(self, package):
        out = self._query(["apt-cache", "policy", package])
        match = re.search(r"Candidate:\s*(\S+)", out)
        if not match or match.group(1) == "(none)":
            return None
        return match.group(1)

    def installed_version(self, package):
        out = self._query(["dpkg-query", "-W", "-f=${Version}", package]).strip()
        return out or None


class Brew(PackageManager):
    name = "brew"
    executable = "brew"
    supports_exact_versions = False  # only versioned formulae like python@3.12 exist

    def install_cmd(self, package, version=None):
        return ["brew", "install", package]

    def upgrade_cmd(self, package):
        return ["brew", "upgrade", package]

    def _info(self, package) -> dict:
        try:
            data = json.loads(self._query(["brew", "info", "--json=v2", package]) or "{}")
        except json.JSONDecodeError:
            return {}
        entries = data.get("formulae") or data.get("casks") or []
        return entries[0] if entries else {}

    def latest_version(self, package):
        info = self._info(package)
        return (info.get("versions") or {}).get("stable") or info.get("version")

    def installed_version(self, package):
        out = self._query(["brew", "list", "--versions", package]).split()
        return out[-1] if len(out) >= 2 else None


class Choco(PackageManager):
    name = "choco"
    executable = "choco"
    needs_admin = True

    def install_cmd(self, package, version=None):
        cmd = ["choco", "install", package, "-y", "--no-progress"]
        return cmd + ["--version", version] if version else cmd

    def upgrade_cmd(self, package):
        return ["choco", "upgrade", package, "-y", "--no-progress"]

    @staticmethod
    def _pipe_version(out: str, package: str) -> Optional[str]:
        for line in out.splitlines():
            name, _, version = line.strip().partition("|")
            if name.lower() == package.lower() and version:
                return version
        return None

    def latest_version(self, package):
        out = self._query(["choco", "search", package, "--exact", "--limit-output"])
        return self._pipe_version(out, package)

    def installed_version(self, package):
        # Chocolatey 2.x: "choco list" only lists locally installed packages.
        out = self._query(["choco", "list", package, "--exact", "--limit-output"])
        return self._pipe_version(out, package)


class Winget(PackageManager):
    name = "winget"
    executable = "winget"

    _AGREE = ["--accept-source-agreements", "--disable-interactivity"]

    def install_cmd(self, package, version=None):
        cmd = ["winget", "install", "--id", package, "--exact", "--silent",
               "--accept-package-agreements"] + self._AGREE
        return cmd + ["--version", version] if version else cmd

    def upgrade_cmd(self, package):
        return ["winget", "upgrade", "--id", package, "--exact", "--silent",
                "--accept-package-agreements"] + self._AGREE

    def latest_version(self, package):
        out = self._query(["winget", "show", "--id", package, "--exact"] + self._AGREE)
        match = re.search(r"^\s*Version:\s*(\S+)", out, re.MULTILINE)
        return match.group(1) if match else None

    def installed_version(self, package):
        out = self._query(["winget", "list", "--id", package, "--exact"] + self._AGREE)
        for line in out.splitlines():
            tokens = line.split()
            lowered = [t.lower() for t in tokens]
            if package.lower() in lowered:
                idx = lowered.index(package.lower())
                if idx + 1 < len(tokens):
                    return tokens[idx + 1]
        return None


class Pip(PackageManager):
    """Python packages, installed into the interpreter eSim runs with."""

    name = "pip"

    # Lists every installed distribution in ONE interpreter start-up, instead
    # of one subprocess per package.
    _LIST_CODE = (
        "import json, importlib.metadata as m\n"
        "print(json.dumps({(d.metadata['Name'] or ''): d.version for d in m.distributions()}))\n"
    )

    # PEP 668: a distribution's own Python (Ubuntu 23.04+, Debian 12+, Fedora...)
    # carries an EXTERNALLY-MANAGED marker and pip refuses to install into it.
    # A virtualenv shares the base stdlib (and so the marker) but is exempt, which
    # is why pip itself also checks sys.prefix == sys.base_prefix.
    _PEP668_CODE = (
        "import os, sys, sysconfig\n"
        "marker = os.path.join(sysconfig.get_path('stdlib'), 'EXTERNALLY-MANAGED')\n"
        "print(int(sys.prefix == sys.base_prefix and os.path.exists(marker)))\n"
    )

    def __init__(self, runner: Runner, which: Which = shutil.which, python: Optional[str] = None):
        super().__init__(runner, which)
        self.python = python or sys.executable
        self._installed: Optional[Dict[str, str]] = None
        self._managed: Optional[bool] = None
        self._lock = threading.Lock()

    def externally_managed(self) -> bool:
        """True when pip must not install into this interpreter (PEP 668)."""
        with self._lock:
            if self._managed is None:
                self._managed = self._query([self.python, "-c", self._PEP668_CODE], timeout=60).strip() == "1"
            return self._managed

    @staticmethod
    def normalize(name: str) -> str:
        """PEP 503 name normalisation: "PyQt6_sip" == "pyqt6-sip"."""
        return re.sub(r"[-_.]+", "-", name).lower()

    def invalidate(self) -> None:
        with self._lock:
            self._installed = None

    def available(self) -> bool:
        return self.runner.run([self.python, "-m", "pip", "--version"], timeout=60).ok

    def install_cmd(self, package, version=None, spec=None, source=None):
        if source:
            target = source  # a pinned URL / VCS requirement overrides the PyPI name
        elif version:
            target = f"{package}=={version}"
        else:
            target = package + to_pip_spec(spec) if spec else package
        return [self.python, "-m", "pip", "install", "--upgrade", target]

    def upgrade_cmd(self, package):
        return [self.python, "-m", "pip", "install", "--upgrade", package]

    def latest_version(self, package):
        out = self._query([self.python, "-m", "pip", "index", "versions", package])
        match = re.search(r"\(([^)]+)\)", out)
        return match.group(1) if match else None

    def installed_versions(self) -> Dict[str, str]:
        with self._lock:
            if self._installed is None:
                out = self._query([self.python, "-c", self._LIST_CODE], timeout=60)
                try:
                    raw = json.loads(out or "{}")
                except json.JSONDecodeError:
                    raw = {}
                self._installed = {self.normalize(k): v for k, v in raw.items() if k}
            return self._installed

    def installed_version(self, package):
        return self.installed_versions().get(self.normalize(package))


MANAGERS: Dict[str, Type[PackageManager]] = {
    cls.name: cls for cls in (Apt, Brew, Choco, Winget, Pip)
}
