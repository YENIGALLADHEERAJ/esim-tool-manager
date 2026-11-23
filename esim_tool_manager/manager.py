"""Orchestration layer: ties registry, detection, package managers and logging together.

All user-facing operations follow a *plan, then execute* pattern. Planning is
read-only and returns :class:`PlanItem` objects that the UI can show to the
user for confirmation; executing runs the commands and verifies the result.
"""

from __future__ import annotations

import os
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from . import esimcheck, platform_info
from .actionlog import ActionLog
from .config import AUTO_PROFILE, DEFAULT_PROFILE, Config
from .detector import Detector, ToolStatus
from .package_managers import MANAGERS, PackageManager, Pip
from .registry import Registry, RegistryError, Tool, available_profiles
from .runner import Runner, format_command
from .version import compare, has_upper_bound, parse_version, satisfies

MAX_WORKERS = 8


def in_pipx_venv() -> bool:
    """True when this process runs inside a pipx-managed virtualenv (``.../pipx/venvs/<app>``)."""
    if sys.prefix == sys.base_prefix:
        return False
    prefix = Path(sys.prefix)
    return prefix.parent.name == "venvs" and any(part.lower() == "pipx" for part in prefix.parts)


def base_python() -> Optional[str]:
    """The interpreter the current virtualenv was created from (the system Python)."""
    base = getattr(sys, "_base_executable", None)
    return base if base and os.path.exists(base) and base != sys.executable else shutil.which("python3")


@dataclass
class PlanItem:
    tool: str
    action: str  # "install", "upgrade", "skip", "manual", "blocked"
    reason: str
    manager: Optional[str] = None
    package: Optional[str] = None
    version: Optional[str] = None
    command: List[str] = field(default_factory=list)
    requested: bool = True  # False when pulled in as a dependency

    @property
    def runnable(self) -> bool:
        return self.action in ("install", "upgrade")

    def describe_command(self) -> str:
        return format_command(self.command) if self.command else ""


@dataclass
class ActionResult:
    tool: str
    status: str  # "done", "skipped", "failed", "manual", "dry-run"
    detail: str = ""


@dataclass
class UpdateInfo:
    tool: str
    installed: Optional[str]
    latest: Optional[str]
    manager: Optional[str]
    update_available: bool
    note: str = ""


class ToolManager:
    def __init__(
        self,
        config: Optional[Config] = None,
        runner: Optional[Runner] = None,
        platform: Optional[platform_info.PlatformInfo] = None,
        registry: Optional[Registry] = None,
        which: Callable[[str], Optional[str]] = shutil.which,
        detector: Optional[Detector] = None,
        log: Optional[ActionLog] = None,
        user_home: Optional[Path] = None,
    ):
        self.config = config or Config()
        self.runner = runner or Runner()
        self.platform = platform or platform_info.detect()
        self.user_home = Path(user_home) if user_home else Path(os.path.expanduser("~"))
        self._esim: Optional[esimcheck.EsimInstall] = None
        self.profile_source = ""
        if registry is None:
            profile = self.config.profile
            if profile == AUTO_PROFILE:
                profile, self.profile_source = self._auto_profile()
            registry = Registry.load(self.config.user_registry, profile=profile, user_home=self.config.home)
        self.registry = registry
        self.log = log or ActionLog(self.config.home)
        self.which = which
        self.detector = detector or Detector(self.runner, self.config, self.platform.system, which=which)
        self._managers: Dict[str, PackageManager] = {}
        self._available: Dict[str, bool] = {}

    # -- eSim installation ---------------------------------------------------
    def esim_install(self, refresh: bool = False) -> esimcheck.EsimInstall:
        """The user's eSim installation (cached; ``refresh`` re-reads the files)."""
        if self._esim is None or refresh:
            self._esim = esimcheck.inspect(self.user_home)
        return self._esim

    def package_python(self) -> Optional[str]:
        """Interpreter whose Python packages are checked and installed.

        Order: the ``python`` setting, then eSim's own virtualenv
        (``~/.esim/env``, where eSim 2.6's installer puts its pip packages and
        which eSim runs in), then, when this tool was installed with pipx, the
        system Python that pipx's venv was built from, then the interpreter
        running this tool (None).

        The pipx step matters: pipx runs the tool in a private, empty virtualenv,
        so ``sys.executable`` there is never where eSim's packages live, and
        installing into it would help nobody.
        """
        if self.config.python:
            return self.config.python
        venv = esimcheck.venv_python(self.user_home)
        if venv:
            return str(venv)
        return base_python() if in_pipx_venv() else None

    def _auto_profile(self) -> Tuple[str, str]:
        names = [p.name for p in available_profiles(self.config.home)]
        install = self.esim_install()
        detected = esimcheck.profile_for_version(install.version, names)
        if detected:
            return detected, f"auto: matches installed eSim {install.version}"
        if install.version:
            return DEFAULT_PROFILE, f"auto: no profile for installed eSim {install.version}, using {DEFAULT_PROFILE}"
        return DEFAULT_PROFILE, f"auto: eSim not installed yet, using {DEFAULT_PROFILE}"

    def esim_report(self) -> esimcheck.EsimInstall:
        """eSim health checks plus a check that the active profile fits the installed eSim."""
        install = esimcheck.inspect(self.user_home)
        self._esim = install
        active = self.registry.profile.name if self.registry.profile else None
        names = [p.name for p in available_profiles(self.config.home)]
        expected = esimcheck.profile_for_version(install.version, names)
        if install.version and expected and active and expected != active:
            install.checks.append(esimcheck.Check(
                "profile", "profile", "warn",
                f"installed eSim is {install.version} but the active profile is {active}",
                "esim-tm config set profile auto"))
        elif install.version and active:
            install.checks.append(esimcheck.Check(
                "profile", "profile", "ok", f"{active} matches installed eSim {install.version}"))
        return install

    # -- package manager selection -----------------------------------------
    def package_manager(self, name: str) -> PackageManager:
        if name not in self._managers:
            cls = MANAGERS[name]
            if cls is Pip:
                self._managers[name] = Pip(self.runner, self.which, python=self.package_python())
            else:
                self._managers[name] = cls(self.runner, self.which)
        return self._managers[name]

    def pip(self) -> Pip:
        """The pip adapter, bound to the interpreter eSim's packages live in."""
        manager = self.package_manager("pip")
        assert isinstance(manager, Pip)
        return manager

    @staticmethod
    def _package(tool: Tool, mgr: PackageManager) -> str:
        """Package name of ``tool`` for ``mgr`` (callers only pass managers that have one)."""
        package = tool.package_for(mgr.name)
        if package is None:
            raise RegistryError(f"{tool.name} has no {mgr.name} package")
        return package

    def is_available(self, name: str) -> bool:
        if name not in self._available:
            self._available[name] = self.package_manager(name).available()
        return self._available[name]

    def _candidate_managers(self, tool: Tool) -> List[str]:
        os_managers = self.config.managers_for(self.platform.system)
        return ["pip"] + os_managers if tool.kind == "python" else os_managers

    def pip_blocked(self) -> bool:
        """pip cannot install here: it is missing, or the interpreter is PEP 668 managed."""
        return not self.is_available("pip") or self.pip().externally_managed()

    def manager_for(self, tool: Tool) -> Optional[PackageManager]:
        """The package manager that installs and upgrades ``tool``.

        Python packages go through pip, unless pip cannot install into the
        target interpreter (PEP 668 "externally managed" system Python, or no
        pip at all). Then they come from the OS packages, exactly as eSim's own
        installer does on Ubuntu (python3-pyqt6, python3-numpy, ...).
        """
        if tool.kind == "python":
            if tool.package_for("pip") and not self.pip_blocked():
                return self.package_manager("pip")
            names = self.config.managers_for(self.platform.system)
        else:
            names = self._candidate_managers(tool)
        for name in names:
            if name in MANAGERS and tool.package_for(name) and self.is_available(name):
                return self.package_manager(name)
        return None

    def detect_manager_for(self, tool: Tool) -> Optional[PackageManager]:
        """Where to read the installed version from.

        Python packages are always read through the interpreter itself
        (importlib.metadata), which sees pip and apt installs alike and needs no pip.
        """
        if tool.kind == "python":
            return self.package_manager("pip") if tool.package_for("pip") else None
        return self.manager_for(tool)

    def _python_hint(self, tool: Tool) -> str:
        python = self.pip().python
        if self.is_available("pip"):
            reason = f"{python} is externally managed (PEP 668), so pip may not install into it"
        else:
            reason = f"pip is not installed for {python}"
        return (f"{reason}, and no OS package provides {tool.name}. Use a virtualenv: "
                f"python3 -m venv ~/esim-venv && esim-tm config set python ~/esim-venv/bin/python")

    def available_managers(self) -> List[str]:
        return [name for name in MANAGERS if self.is_available(name)]

    # -- status ------------------------------------------------------------
    def tools(self, names: Optional[Iterable[str]] = None) -> List[Tool]:
        """Named tools, or every tool that applies to this operating system."""
        if not names:
            return [t for t in self.registry.tools.values() if t.applies_to(self.platform.system)]
        return [self.registry.get(n) for n in names]

    @property
    def profile_name(self) -> str:
        return self.registry.profile.name if self.registry.profile else "none"

    def unsupported_reason(self) -> Optional[str]:
        """Why the active profile does not support this OS release, if it doesn't."""
        profile = self.registry.profile
        if not profile:
            return None
        return profile.unsupported_reason(self.platform.distro_id, self.platform.distro_version)

    def status(self, tool: Tool) -> ToolStatus:
        return self.detector.status(tool, self.detect_manager_for(tool))

    def statuses(self, names: Optional[Iterable[str]] = None) -> List[ToolStatus]:
        return self._status_all(self.tools(names))

    def _status_all(self, tools: List[Tool]) -> List[ToolStatus]:
        """Detect tools concurrently; results keep the input order.

        Detection is dominated by waiting on subprocesses ("kicad-cli
        --version", "winget list", ...), so threads cut ``list`` / ``doctor``
        time roughly by the number of tools.
        """
        if len(tools) <= 1:
            return [self.status(t) for t in tools]
        for name in {n for t in tools for n in self._candidate_managers(t)}:
            self.is_available(name)  # warm the cache once, not per thread
        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(tools))) as pool:
            return list(pool.map(self.status, tools))

    # -- dependency checker ------------------------------------------------
    def dependency_report(self, names: Optional[Iterable[str]] = None) -> dict:
        """Check ``names`` (default: required tools) and everything they depend on."""
        roots = list(names) if names else [t.name for t in self.tools() if t.required]
        order = self.registry.resolve(roots)
        statuses = dict(zip(order, self._status_all([self.registry.get(n) for n in order])))
        problems = []
        for name in order:
            st = statuses[name]
            if st.state in ("missing", "incompatible"):
                needed_by = [t for t in order if name in self.registry.get(t).depends_on]
                problems.append({
                    "tool": name,
                    "state": st.state,
                    "required": st.required or name in roots or bool(needed_by),
                    "needed_by": needed_by,
                    "note": st.note,
                    "fix": self._fix_hint(self.registry.get(name)),
                })
        return {
            "checked": order,
            "tree": {name: self.registry.get(name).depends_on for name in order},
            "statuses": statuses,
            "problems": problems,
            "ok": not any(p["required"] for p in problems),
        }

    def _fix_hint(self, tool: Tool) -> str:
        if self.manager_for(tool):
            return f"esim-tm install {tool.name}"
        if tool.kind == "python":
            return self._python_hint(tool)
        if tool.manual_url:
            return f"no supported package manager here; install manually: {tool.manual_url}"
        return "no supported package manager here; install manually"

    # -- planning ----------------------------------------------------------
    def plan_install(self, names: Iterable[str], version: Optional[str] = None,
                     force: bool = False) -> List[PlanItem]:
        requested = [self.registry.get(n).name for n in names]
        order = self.registry.resolve(requested)
        found = dict(zip(order, self._status_all([self.registry.get(n) for n in order])))
        plan = []
        for name in order:
            tool = self.registry.get(name)
            is_requested = name in requested
            st = found[name]
            target = (version if is_requested and version else None) or self.config.pins.get(name)
            at_target = not target or (st.version is not None and compare(st.version, target) == 0)
            if st.state == "ok" and not force and at_target:
                plan.append(PlanItem(name, "skip", f"already installed ({st.version})", requested=is_requested))
                continue
            if st.state == "unknown-version" and not force and not target:
                plan.append(PlanItem(name, "skip", "already installed (version unknown)", requested=is_requested))
                continue
            plan.append(self._plan_change(tool, st, "install", target, is_requested))
        return plan

    def plan_update(self, names: Optional[Iterable[str]] = None) -> List[PlanItem]:
        plan = []
        for info in self.check_updates(names):
            if info.update_available and info.manager:
                tool = self.registry.get(info.tool)
                mgr = self.package_manager(info.manager)
                pkg = self._package(tool, mgr)
                plan.append(PlanItem(tool.name, "upgrade", f"{info.installed} -> {info.latest}",
                                     mgr.name, pkg, info.latest, mgr.upgrade_cmd(pkg)))
            else:
                plan.append(PlanItem(info.tool, "skip", info.note or "up to date"))
        return plan

    def _plan_change(self, tool: Tool, st: ToolStatus, action: str,
                     version: Optional[str], requested: bool) -> PlanItem:
        mgr = self.manager_for(tool)
        if mgr is None and tool.kind == "python":
            return PlanItem(tool.name, "blocked", self._python_hint(tool), requested=requested)
        if mgr is None:
            hint = f"install manually: {tool.manual_url}" if tool.manual_url else "install manually"
            return PlanItem(tool.name, "manual", f"no supported package manager on this system; {hint}",
                            requested=requested)
        if mgr.needs_admin and self.platform.system == "windows" and not self.platform.is_admin:
            return PlanItem(tool.name, "blocked",
                            f"{mgr.name} needs an Administrator terminal; re-run elevated",
                            mgr.name, requested=requested)
        pkg = self._package(tool, mgr)
        reason = "missing" if st.state == "missing" else (st.note or st.state)
        spec = st.spec
        if isinstance(mgr, Pip):
            # pip understands ranges directly: "volare>=0.20.6,<0.21".
            source = tool.sources.get("pip") if not version else None
            cmd = mgr.install_cmd(pkg, version, spec=None if version else spec, source=source)
        else:
            if not version:
                version, note = self._choose_version(tool, mgr, pkg, spec)
                reason += note
            if version and not mgr.supports_exact_versions:
                reason += f"; {mgr.name} cannot install version {version}, installing its current version"
                version = None
            if version:
                version = mgr.resolve_version(pkg, version)
            cmd = mgr.install_cmd(pkg, version)
        if version:
            reason += f", target version {version}"
        return PlanItem(tool.name, action, reason, mgr.name, pkg, version, cmd, requested)

    def _choose_version(self, tool: Tool, mgr: PackageManager, pkg: str,
                        spec: str) -> Tuple[Optional[str], str]:
        """Pick a concrete version for an OS package manager, which cannot take ranges.

        The default (latest) is fine unless the spec caps the version, e.g.
        KiCad ">=8.0,<10" while winget's latest is 10.x. Then fall back to the
        profile's recommended version, or warn when there is none.
        """
        if not spec or not has_upper_bound(spec):
            return None, ""
        latest = mgr.latest_version(pkg)
        if latest is None or satisfies(latest, spec):
            return None, ""
        if tool.recommended_version:
            return tool.recommended_version, f"; latest {latest} is outside {spec}"
        return None, (f"; WARNING latest {latest} is outside {spec} - "
                      f"pin a version with 'config pin {tool.name} <version>'")

    # -- execution ---------------------------------------------------------
    def execute(self, plan: List[PlanItem], timeout: float = 3600) -> List[ActionResult]:
        results: List[ActionResult] = []
        failed: set = set()
        self._refresh_indexes(plan)
        for item in plan:
            tool = self.registry.get(item.tool)
            broken = [d for d in tool.depends_on if d in failed]
            if broken:
                result = ActionResult(item.tool, "skipped", f"dependency failed: {', '.join(broken)}")
                failed.add(item.tool)
            elif item.action == "skip":
                result = ActionResult(item.tool, "skipped", item.reason)
            elif item.action in ("manual", "blocked"):
                result = ActionResult(item.tool, "manual", item.reason)
                if self._is_hard_requirement(item, tool):
                    failed.add(item.tool)
            else:
                result = self._run_item(item, tool, timeout)
                if result.status == "failed":
                    failed.add(item.tool)
            self.log.record(item.action, item.tool, result.status, result.detail)
            results.append(result)
        return results

    @staticmethod
    def _is_hard_requirement(item: PlanItem, tool: Tool) -> bool:
        return item.requested or tool.required

    def _refresh_indexes(self, plan: List[PlanItem]) -> None:
        """Refresh each package manager's index once before its first install.

        A stale apt index is the most common cause of "Unable to locate
        package" / 404 errors on fresh machines and CI runners.
        """
        for name in dict.fromkeys(i.manager for i in plan if i.runnable and i.manager):
            cmd = self.package_manager(name).refresh_cmd()
            if not cmd:
                continue
            outcome = self.runner.run(cmd, timeout=900, mutating=True)
            status = "dry-run" if self.runner.dry_run else ("done" if outcome.ok else "failed")
            self.log.record("refresh", name, status, _last_lines(outcome.stderr))

    def _run_item(self, item: PlanItem, tool: Tool, timeout: float) -> ActionResult:
        outcome = self.runner.run(item.command, timeout=timeout, mutating=True)
        if self.runner.dry_run:
            return ActionResult(item.tool, "dry-run", item.describe_command())
        if not outcome.ok:
            detail = _last_lines(outcome.stderr) or f"exit code {outcome.returncode}"
            return ActionResult(item.tool, "failed", detail)
        self._available.clear()
        for mgr in self._managers.values():
            mgr.invalidate()
        after = self.status(tool)
        if after.state == "ok":
            return ActionResult(item.tool, "done", f"now at {after.version}")
        if after.installed:
            return ActionResult(item.tool, "done", after.note or f"installed ({after.state})")
        return ActionResult(item.tool, "done",
                            "command succeeded but tool not detected yet; open a new terminal or run 'env'")

    # -- updates -------------------------------------------------------------
    def check_updates(self, names: Optional[Iterable[str]] = None) -> List[UpdateInfo]:
        tools = self.tools(names)
        statuses = self._status_all(tools)
        with ThreadPoolExecutor(max_workers=max(1, min(MAX_WORKERS, len(tools)))) as pool:
            return list(pool.map(self._update_info, tools, statuses))

    def _update_info(self, tool: Tool, st: ToolStatus) -> UpdateInfo:
        mgr = self.manager_for(tool)
        if not st.installed:
            return UpdateInfo(tool.name, None, None, mgr.name if mgr else None, False, "not installed")
        if mgr is None:
            return UpdateInfo(tool.name, st.version, None, None, False,
                              "no supported package manager to query")
        latest = mgr.latest_version(self._package(tool, mgr))
        pinned = self.config.pins.get(tool.name)
        available = bool(
            latest and st.version and parse_version(latest) and compare(latest, st.version) > 0
        )
        note = ""
        if pinned and available:
            available, note = False, f"pinned to {pinned}"
        elif available and not satisfies(latest, tool.version_spec):
            # Never "update" a tool out of the range this eSim release supports.
            available, note = False, f"{latest} is newer but outside {tool.version_spec}"
        elif latest is None:
            note = "could not query latest version"
        return UpdateInfo(tool.name, st.version, latest, mgr.name, available, note)


def _last_lines(text: str, count: int = 3) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return " | ".join(lines[-count:])
