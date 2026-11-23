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
from typing import Callable, Dict, List, Optional, Type

from .runner import Runner
from .version import to_pip_spec

Which = Callable[[str], Optional[str]]


class PackageManager:
    name = ""
    executable = ""
    needs_admin = False

    def __init__(self, runner: Runner, which: Which = shutil.which):
        self.runner = runner
        self.which = which

    def available(self) -> bool:
        return self.which(self.executable) is not None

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

    def _sudo(self) -> List[str]:
        is_root = hasattr(os, "geteuid") and os.geteuid() == 0
        return [] if is_root or not self.which("sudo") else ["sudo"]

    def install_cmd(self, package, version=None):
        target = f"{package}={version}" if version else package
        return self._sudo() + ["apt-get", "install", "-y", target]

    def upgrade_cmd(self, package):
        return self._sudo() + ["apt-get", "install", "--only-upgrade", "-y", package]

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

    def install_cmd(self, package, version=None):
        return ["brew", "install", f"{package}@{version}" if version else package]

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

    def __init__(self, runner: Runner, which: Which = shutil.which, python: Optional[str] = None):
        super().__init__(runner, which)
        self.python = python or sys.executable

    def available(self) -> bool:
        return self.runner.run([self.python, "-m", "pip", "--version"], timeout=60).ok

    def install_cmd(self, package, version=None, spec=None):
        if version:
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

    def installed_version(self, package):
        code = (
            "import importlib.metadata as m, sys\n"
            "try:\n    print(m.version(sys.argv[1]))\n"
            "except m.PackageNotFoundError:\n    pass\n"
        )
        out = self._query([self.python, "-c", code, package], timeout=60).strip()
        return out or None


MANAGERS: Dict[str, Type[PackageManager]] = {
    cls.name: cls for cls in (Apt, Brew, Choco, Winget, Pip)
}
