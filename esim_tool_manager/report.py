"""Environment report: one Markdown document describing the user's eSim setup.

Meant to be attached to bug reports / forum questions, so a maintainer sees
the OS, profile, every tool's version and location, and recent actions at a
glance instead of asking for them one by one.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List

from . import __version__
from .manager import ToolManager


def _cell(value) -> str:
    return str(value if value not in (None, "") else "-").replace("|", "\\|")


def build(tm: ToolManager, history: int = 10) -> str:
    p = tm.platform
    profile = tm.registry.profile
    report = tm.dependency_report()
    statuses = tm.statuses()
    esim = tm.esim_report()
    lines: List[str] = [
        "# eSim environment report",
        "",
        f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} "
        f"by esim-tool-manager {__version__}.",
        "",
        "## System",
        "",
        "| | |",
        "|---|---|",
        f"| eSim installed | {_cell(f'{esim.version} at {esim.home}' if esim.installed else 'no')} |",
        f"| Tool profile | {_cell(profile.name if profile else None)}"
        f"{_cell(' (' + tm.profile_source + ')') if tm.profile_source else ''} |",
        f"| Operating system | {_cell(p.describe())} |",
        f"| Administrator | {'yes' if p.is_admin else 'no'} |",
        f"| Python (tool manager) | {_cell(p.python)} |",
        f"| Python (eSim packages) | {_cell(tm.package_python() or 'same as above')} |",
        f"| Package managers found | {_cell(', '.join(tm.available_managers()))} |",
        f"| Preferred order | {_cell(', '.join(tm.config.managers_for(p.system)))} |",
    ]
    unsupported = tm.unsupported_reason()
    if unsupported:
        lines += ["", f"> **Warning:** {tm.profile_name} does not support this OS release: {unsupported}"]

    lines += [
        "",
        "## Tools",
        "",
        "| Tool | Required | Version | Needs | Status | Location / note |",
        "|---|---|---|---|---|---|",
    ]
    for st in statuses:
        where = st.path or st.source
        if st.note:
            where = f"{where or ''} ({st.note})".strip()
        lines.append(
            f"| {_cell(st.name)} | {'yes' if st.required else 'no'} | {_cell(st.version)} "
            f"| {_cell(st.spec or 'any')} | **{st.state}** | {_cell(where)} |"
        )

    lines += ["", "## eSim installation", "",
              "| Area | Check | Status | Detail |", "|---|---|---|---|"]
    for c in esim.checks:
        detail = c.detail + (f" (fix: `{c.fix}`)" if c.fix else "")
        lines.append(f"| {_cell(c.area)} | {_cell(c.name)} | **{c.status}** | {_cell(detail)} |")

    lines += ["", "## Problems", ""]
    if report["problems"]:
        for prob in report["problems"]:
            tag = "required" if prob["required"] else "optional"
            lines.append(f"- **{prob['tool']}** ({tag}) is {prob['state']}"
                         + (f": {prob['note']}" if prob["note"] else "")
                         + f". Fix: `{prob['fix']}`")
    else:
        lines.append("None. All required tools are ready.")

    pins = tm.config.pins
    if pins:
        lines += ["", "## Pinned versions", ""]
        lines += [f"- {name}: {version}" for name, version in sorted(pins.items())]

    entries = tm.log.tail(history)
    lines += ["", "## Recent actions", ""]
    if entries:
        lines += ["| Time (UTC) | Action | Tool | Result | Details |", "|---|---|---|---|---|"]
        for e in entries:
            lines.append(f"| {_cell(e['time'].replace('T', ' ')[:19])} | {_cell(e['action'])} "
                         f"| {_cell(e.get('tool'))} | {_cell(e['status'])} | {_cell(e.get('detail', '')[:120])} |")
    else:
        lines.append("No actions recorded yet.")
    return "\n".join(lines) + "\n"
