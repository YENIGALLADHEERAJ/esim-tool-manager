"""Command-line interface: ``esim-tm <command>`` or ``python -m esim_tool_manager <command>``."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Optional, Sequence

from . import __version__, envsetup, report
from .config import AUTO_PROFILE, Config
from .manager import PlanItem, ToolManager
from .registry import RegistryError, available_profiles
from .runner import Runner

# -- small output helpers ----------------------------------------------------

_COLORS = {"ok": "32", "done": "32", "missing": "31", "failed": "31", "incompatible": "33",
           "manual": "33", "blocked": "33", "unknown-version": "33", "update": "36",
           "dry-run": "36", "skipped": "90"}


def _use_color() -> bool:
    if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
        return False
    if os.name == "nt":
        os.system("")  # enables ANSI escape handling in the Windows console
    return True


COLOR = False


def paint(text: str, key: str) -> str:
    code = _COLORS.get(key)
    return f"\033[{code}m{text}\033[0m" if COLOR and code else text


def table(rows: List[List[str]], headers: List[str], color_col: Optional[int] = None) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        widths = [max(w, len(str(c))) for w, c in zip(widths, row)]
    out = ["  ".join(h.ljust(w) for h, w in zip(headers, widths)).rstrip(),
           "  ".join("-" * w for w in widths)]
    for row in rows:
        cells = []
        for i, (cell, w) in enumerate(zip(row, widths)):
            text = str(cell).ljust(w)
            cells.append(paint(text, str(cell)) if i == color_col else text)
        out.append("  ".join(cells).rstrip())
    return "\n".join(out)


def emit_json(data) -> None:
    print(json.dumps(data, indent=2, default=str))


# -- commands ----------------------------------------------------------------

def cmd_list(tm: ToolManager, args) -> int:
    statuses = tm.statuses(args.tools)
    if args.json:
        emit_json([s.to_dict() for s in statuses])
    else:
        rows = [[s.name, s.category, "yes" if s.required else "no", s.version or "-",
                 s.spec or "any", s.state, s.path or s.source or "-"] for s in statuses]
        if tm.registry.profile:
            source = f"  ({tm.profile_source})" if tm.profile_source else ""
            print(f"Profile: {tm.registry.profile.name}{source}\n")
        print(table(rows, ["TOOL", "CATEGORY", "REQUIRED", "VERSION", "NEEDS", "STATUS", "LOCATION"], 5))
        notes = [s for s in statuses if s.note]
        for s in notes:
            print(f"  note: {s.name}: {s.note}")
    return 0 if all(s.state == "ok" or not s.required for s in statuses) else 1


def cmd_doctor(tm: ToolManager, args) -> int:
    p = tm.platform
    report = tm.dependency_report(args.tools)
    esim = tm.esim_report()
    if args.json:
        emit_json({
            "profile": tm.registry.profile.name if tm.registry.profile else None,
            "profile_source": tm.profile_source,
            "esim": _esim_dict(esim),
            "unsupported_os": tm.unsupported_reason(),
            "platform": p.__dict__,
            "package_managers": tm.available_managers(),
            "preferred": tm.config.managers_for(p.system),
            "ok": report["ok"],
            "problems": report["problems"],
            "tree": report["tree"],
        })
        return 0 if report["ok"] and esim.ok and not tm.unsupported_reason() else 1
    profile = tm.registry.profile
    print(f"eSim profile    : {profile.name + ' - ' + profile.description if profile else 'none'}")
    if tm.profile_source:
        print(f"                  ({tm.profile_source})")
    installed = f"{esim.version or 'unknown version'} at {esim.home}" if esim.installed else "not installed"
    print(f"eSim            : {installed}")
    print(f"System          : {p.describe()}{'  [admin]' if p.is_admin else ''}")
    unsupported = tm.unsupported_reason()
    if unsupported:
        print("  " + paint(f"WARNING: {tm.profile_name} does not support this OS release: {unsupported}",
                           "failed"))
    print(f"Python          : {p.python}")
    if tm.package_python():
        print(f"eSim packages in: {tm.package_python()}")
    print(f"Package managers: {', '.join(tm.available_managers()) or 'none found'}"
          f"  (preferred: {', '.join(tm.config.managers_for(p.system)) or '-'})")
    print("\nDependency tree:")
    for root in [n for n in report["checked"]
                 if not any(n in deps for deps in report["tree"].values())]:
        _print_tree(root, report, prefix="  ")
    if report["problems"]:
        print("\nProblems:")
        for prob in report["problems"]:
            tag = "REQUIRED" if prob["required"] else "optional"
            via = f" (needed by {', '.join(prob['needed_by'])})" if prob["needed_by"] else ""
            print(f"  - {paint(prob['state'].upper(), prob['state'])} {prob['tool']} [{tag}]{via}")
            if prob["note"]:
                print(f"      {prob['note']}")
            print(f"      fix: {prob['fix']}")
    esim_problems = esim.problems()
    if esim_problems:
        print("\neSim installation:")
        _print_checks(esim_problems)
        print("      (details: esim-tm esim)")
    print("\nResult: " + (paint("all required tools are ready", "ok") if report["ok"]
                          else paint("some required tools need attention", "failed")))
    return 0 if report["ok"] and esim.ok and not unsupported else 1


_CHECK_COLORS = {"ok": "ok", "info": "skipped", "warn": "incompatible", "fail": "failed"}


def _print_checks(checks) -> None:
    for c in checks:
        print(f"  - {paint(c.status.upper(), _CHECK_COLORS[c.status])} [{c.area}] {c.name}: {c.detail}")
        if c.fix:
            print(f"      fix: {c.fix}")


def _esim_dict(install) -> dict:
    return {"installed": install.installed, "version": install.version, "home": install.home,
            "ok": install.ok, "checks": [c.__dict__ for c in install.checks]}


def cmd_esim(tm: ToolManager, args) -> int:
    install = tm.esim_report()
    if args.json:
        emit_json(_esim_dict(install))
        return 0 if install.ok else 1
    if install.installed:
        print(f"eSim {install.version or '(unknown version)'} installed at {install.home}")
    else:
        print("eSim is not installed for this user.")
    if tm.registry.profile:
        source = f" ({tm.profile_source})" if tm.profile_source else ""
        print(f"Active profile: {tm.registry.profile.name}{source}")
    print()
    _print_checks(install.checks)
    fails = sum(c.status == "fail" for c in install.checks)
    warns = sum(c.status == "warn" for c in install.checks)
    print("\nResult: " + (paint("eSim installation looks healthy", "ok") if not fails and not warns
                          else paint(f"{fails} problem(s), {warns} warning(s)", "failed" if fails else "incompatible")))
    return 0 if install.ok else 1


def _print_tree(name: str, report: dict, prefix: str) -> None:
    st = report["statuses"][name]
    version = f" {st.version}" if st.version else ""
    print(f"{prefix}{name}{version}  [{paint(st.state, st.state)}]")
    for dep in report["tree"][name]:
        _print_tree(dep, report, prefix + "    ")


def _show_plan(plan: List[PlanItem]) -> None:
    rows = [[i.tool + ("" if i.requested else " (dep)"), i.action, i.manager or "-", i.reason]
            for i in plan]
    print(table(rows, ["TOOL", "ACTION", "VIA", "DETAILS"], 1))
    for item in plan:
        if item.runnable:
            print(f"  {item.tool}: {item.describe_command()}")


def _confirm(args, plan: List[PlanItem]) -> bool:
    if not any(i.runnable for i in plan):
        return False
    if args.yes or args.dry_run:
        return True
    if not sys.stdin.isatty():
        print("Not running interactively; pass --yes to proceed.")
        return False
    return input("Proceed? [y/N] ").strip().lower() in ("y", "yes")


def _run_plan(tm: ToolManager, args, plan: List[PlanItem]) -> int:
    if args.json and not _confirm(args, plan):
        emit_json({"plan": [i.__dict__ for i in plan], "results": []})
        return 0
    if not args.json:
        _show_plan(plan)
        if not any(i.runnable for i in plan):
            print("\nNothing to do.")
            for item in plan:
                if item.action in ("manual", "blocked"):
                    tm.log.record(item.action, item.tool, "manual", item.reason)
            return 1 if any(i.action in ("manual", "blocked") and i.requested for i in plan) else 0
        print()
        if not _confirm(args, plan):
            print("Cancelled.")
            return 1
    results = tm.execute(plan)
    if args.json:
        emit_json({"plan": [i.__dict__ for i in plan], "results": [r.__dict__ for r in results]})
    else:
        print()
        print(table([[r.tool, r.status, r.detail] for r in results], ["TOOL", "RESULT", "DETAILS"], 1))
    return 1 if any(r.status == "failed" for r in results) else 0


def cmd_install(tm: ToolManager, args) -> int:
    names = args.tools
    if args.missing:
        names = [s.name for s in tm.statuses()
                 if s.state in ("missing", "incompatible") and (s.required or args.optional)]
        if not names:
            print("Nothing missing.")
            return 0
    if not names:
        print("Name at least one tool, or use --missing.", file=sys.stderr)
        return 2
    if args.version and len(names) != 1:
        print("--version can only be used with a single tool.", file=sys.stderr)
        return 2
    return _run_plan(tm, args, tm.plan_install(names, args.version, force=args.force))


def cmd_update(tm: ToolManager, args) -> int:
    return _run_plan(tm, args, tm.plan_update(args.tools or None))


def cmd_outdated(tm: ToolManager, args) -> int:
    infos = tm.check_updates(args.tools)
    if args.json:
        emit_json([i.__dict__ for i in infos])
    else:
        rows = [[i.tool, i.installed or "-", i.latest or "-", i.manager or "-",
                 "update" if i.update_available else (i.note or "up to date")] for i in infos]
        print(table(rows, ["TOOL", "INSTALLED", "LATEST", "VIA", "STATUS"], 4))
    tm.log.record("check-updates", None, "done",
                  f"{sum(i.update_available for i in infos)} update(s) available")
    return 0


def cmd_config(tm: ToolManager, args) -> int:
    cfg = tm.config
    if args.config_cmd in (None, "show"):
        print(f"# {cfg.path}")
        emit_json(cfg.data)
        return 0
    if args.config_cmd == "set":
        if args.key == "profile":
            known = [AUTO_PROFILE] + [p.name for p in available_profiles(cfg.home)]
            if args.value not in known:
                raise ValueError(f"unknown profile {args.value!r}; available: {', '.join(known)}")
        value = cfg.set(args.key, args.value)
        detail = f"{args.key} = {json.dumps(value)}"
    elif args.config_cmd == "pin":
        tool = tm.registry.get(args.tool)
        cfg.pins[tool.name] = args.version
        detail = f"pinned {tool.name} to {args.version}"
    elif args.config_cmd == "unpin":
        tool = tm.registry.get(args.tool)
        if cfg.pins.pop(tool.name, None) is None:
            print(f"{tool.name} is not pinned.")
            return 0
        detail = f"unpinned {tool.name}"
    elif args.config_cmd == "path":
        tool = tm.registry.get(args.tool)
        if args.location:
            cfg.tool_paths[tool.name] = args.location
            detail = f"{tool.name} location set to {args.location}"
        else:
            cfg.tool_paths.pop(tool.name, None)
            detail = f"{tool.name} location cleared"
    else:  # pragma: no cover - argparse prevents this
        return 2
    cfg.save()
    tm.log.record("config", None, "done", detail)
    print(detail)
    return 0


def cmd_env(tm: ToolManager, args) -> int:
    env = envsetup.collect(tm.statuses())
    files = envsetup.write_scripts(tm.config.home, env)
    print("Tool directories:")
    if not env["dirs"]:
        print("  (no installed tools detected yet - run 'esim-tm install --missing' first)")
    for directory in env["dirs"]:
        flag = "" if directory in envsetup.missing_from_path([directory]) else "  (already on PATH)"
        print(f"  {directory}{flag}")
    if env["vars"]:
        print("\nVariables:")
    for key, value in env["vars"].items():
        print(f"  {key}={value}")
    print(f"\nWrote {files['sh']}\n      {files['ps1']}")
    if args.persist:
        changes = envsetup.persist(tm.platform.system, tm.config.home, env, dry_run=args.dry_run)
        for change in changes or ["nothing to change, environment already persistent"]:
            print(("[dry-run] " if args.dry_run else "") + change)
        if not args.dry_run:
            tm.log.record("env", None, "done", "; ".join(changes) or "no changes")
    else:
        if tm.platform.system == "windows":
            print(f"\nLoad now:  . '{files['ps1']}'    Make permanent:  esim-tm env --persist")
        else:
            print(f"\nLoad now:  . '{files['sh']}'    Make permanent:  esim-tm env --persist")
    return 0


def cmd_log(tm: ToolManager, args) -> int:
    entries = tm.log.tail(args.n)
    if args.json:
        emit_json(entries)
        return 0
    if not entries:
        print("No actions recorded yet.")
        return 0
    rows = [[e["time"].replace("T", " ")[:19], e["action"], e.get("tool") or "-",
             e["status"], e.get("detail", "")[:70]] for e in entries]
    print(table(rows, ["TIME (UTC)", "ACTION", "TOOL", "RESULT", "DETAILS"], 3))
    print(f"\nFull log: {tm.log.dir / 'tool-manager.log'}")
    return 0


def cmd_report(tm: ToolManager, args) -> int:
    text = report.build(tm)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"Report written to {args.output}")
    else:
        sys.stdout.write(text)
    return 0


def cmd_gui(tm: ToolManager, args) -> int:
    try:
        from . import gui
    except ImportError as exc:  # e.g. python3-tk not installed on Linux
        print(f"error: the GUI needs Tkinter ({exc}). On Ubuntu: sudo apt install python3-tk",
              file=sys.stderr)
        return 1
    return gui.main(tm.config)


def cmd_profiles(tm: ToolManager, args) -> int:
    active = tm.registry.profile.name if tm.registry.profile else None
    profiles = available_profiles(tm.config.home)
    if args.json:
        emit_json([{"name": p.name, "description": p.description, "source": p.source,
                    "active": p.name == active} for p in profiles])
        return 0
    rows = [[("* " if p.name == active else "  ") + p.name, p.description] for p in profiles]
    rows.append([("> " if tm.config.profile == AUTO_PROFILE else "  ") + AUTO_PROFILE,
                 "pick the profile matching the installed eSim (default)"])
    print(table(rows, ["PROFILE", "DESCRIPTION"]))
    if tm.profile_source:
        print(f"\nActive: {active} ({tm.profile_source})")
    print("\nSwitch with:  esim-tm config set profile <name>   (or --profile <name> for one command)")
    return 0


def cmd_tools(tm: ToolManager, args) -> int:
    rows = []
    for tool in tm.registry.tools.values():
        mgrs = ", ".join(f"{k}:{v}" for k, v in tool.packages.items() if v) or "manual"
        deps = ", ".join(tool.depends_on) or "-"
        rows.append([tool.name, tool.category, tool.description[:48], deps, mgrs])
    print(table(rows, ["TOOL", "CATEGORY", "DESCRIPTION", "DEPENDS ON", "PACKAGES"]))
    print(f"\nAdd or override tools in {tm.config.user_registry}")
    return 0


# -- argument parsing ----------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="machine-readable output")
    common.add_argument("--dry-run", action="store_true",
                        help="show what would change without changing anything")
    common.add_argument("--profile", help="eSim release profile for this command only, e.g. esim-2.6")

    parser = argparse.ArgumentParser(
        prog="esim-tm",
        description="Automated Tool Manager for eSim: install, check, update and configure "
                    "Ngspice, KiCad, GHDL, Verilator and eSim's Python packages.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser("list", parents=[common], help="show installed tools, versions and status")
    p.add_argument("tools", nargs="*")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("doctor", parents=[common], help="check dependencies and suggest fixes")
    p.add_argument("tools", nargs="*", help="tools to check (default: all required)")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("esim", parents=[common],
                       help="check the eSim installation itself (config, paths, workspace, NGHDL)")
    p.set_defaults(func=cmd_esim)

    p = sub.add_parser("install", parents=[common], help="install tools and their dependencies")
    p.add_argument("tools", nargs="*")
    p.add_argument("--missing", action="store_true", help="install every missing required tool")
    p.add_argument("--optional", action="store_true", help="with --missing, include optional tools")
    p.add_argument("--version", help="install this exact version (single tool only)")
    p.add_argument("--force", action="store_true", help="reinstall even if already present")
    p.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    p.set_defaults(func=cmd_install)

    p = sub.add_parser("outdated", parents=[common], help="check which tools have updates")
    p.add_argument("tools", nargs="*")
    p.set_defaults(func=cmd_outdated)

    p = sub.add_parser("update", parents=[common], help="upgrade tools that have updates")
    p.add_argument("tools", nargs="*", help="tools to update (default: all installed)")
    p.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("config", parents=[common], help="view or change settings")
    csub = p.add_subparsers(dest="config_cmd")
    csub.add_parser("show", help="print current settings")
    s = csub.add_parser("set", help="set a value, e.g. preferred_managers.windows '[\"choco\"]'")
    s.add_argument("key")
    s.add_argument("value")
    s = csub.add_parser("pin", help="keep a tool at an exact version")
    s.add_argument("tool")
    s.add_argument("version")
    s = csub.add_parser("unpin", help="remove a version pin")
    s.add_argument("tool")
    s = csub.add_parser("path", help="tell the manager where a tool lives (omit to clear)")
    s.add_argument("tool")
    s.add_argument("location", nargs="?")
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("env", parents=[common], help="generate PATH / environment setup for eSim")
    p.add_argument("--persist", action="store_true", help="make the PATH change permanent")
    p.set_defaults(func=cmd_env)

    p = sub.add_parser("log", parents=[common], help="show recent actions")
    p.add_argument("-n", type=int, default=20, help="number of entries (default 20)")
    p.set_defaults(func=cmd_log)

    p = sub.add_parser("report", parents=[common],
                       help="write a Markdown environment report (for bug reports)")
    p.add_argument("-o", "--output", help="file to write (default: print)")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("gui", parents=[common], help="open the graphical interface")
    p.set_defaults(func=cmd_gui)

    p = sub.add_parser("profiles", parents=[common], help="list eSim release profiles")
    p.set_defaults(func=cmd_profiles)

    p = sub.add_parser("tools", parents=[common], help="show the tool registry")
    p.set_defaults(func=cmd_tools)
    return parser


def main(argv: Optional[Sequence[str]] = None, manager: Optional[ToolManager] = None) -> int:
    global COLOR
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    COLOR = _use_color() and not args.json
    try:
        if manager is None:
            config = Config()
            if args.profile:
                config.data["profile"] = args.profile  # this run only; not saved
            manager = ToolManager(config=config, runner=Runner(dry_run=args.dry_run))
        tm = manager
        if manager is not None:
            tm.runner.dry_run = args.dry_run
        return args.func(tm, args)
    except (RegistryError, KeyError, ValueError) as exc:
        message = exc.args[0] if isinstance(exc, KeyError) and exc.args else exc
        print(f"error: {message}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
