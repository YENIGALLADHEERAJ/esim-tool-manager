"""Graphical front end (Tkinter, standard library only).

The GUI is a thin layer over :class:`ToolManager`, exactly like the CLI: every
button calls the same plan / execute / check methods. Long operations run on
a worker thread and report back through a queue, so the window never freezes
during an install; command output streams into the log pane live.

Start with ``esim-tm gui`` or ``python -m esim_tool_manager gui``.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Dict, List, Optional

from . import __version__, envsetup, report
from .config import AUTO_PROFILE, Config
from .detector import ToolStatus
from .manager import ToolManager
from .registry import available_profiles
from .runner import Runner

STATE_COLORS = {
    "ok": "#1a7f37",
    "missing": "#cf222e",
    "incompatible": "#bc4c00",
    "unknown-version": "#6e7781",
}
COLUMNS = (
    ("tool", "Tool", 150),
    ("category", "Category", 95),
    ("required", "Required", 90),
    ("version", "Installed", 100),
    ("latest", "Latest", 90),
    ("needs", "Needs", 110),
    ("state", "Status", 105),
    ("where", "Location / note", 360),
)


class App:
    def __init__(self, root: tk.Tk, config: Optional[Config] = None):
        self.root = root
        self.config = config or Config()
        self.events: "queue.Queue[tuple]" = queue.Queue()
        self.busy = False
        self.statuses: Dict[str, ToolStatus] = {}
        self.latest: Dict[str, str] = {}
        self.buttons: List[ttk.Button] = []
        self._worker: Optional[threading.Thread] = None

        root.title(f"eSim Tool Manager {__version__}")
        root.geometry("1200x780")
        root.minsize(960, 600)
        self._build()
        self._rebuild_manager()
        self.write("Select tools and press Install, or use Install missing. Double-click a row for "
                   "details. Tick Dry run to preview commands without changing anything.")
        self._timer = self.root.after(100, self._drain)
        self.refresh()

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        top = ttk.Frame(self.root, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="eSim release:").pack(side="left")
        self.profile_var = tk.StringVar(value=self.config.profile or "")
        names = [AUTO_PROFILE] + [p.name for p in available_profiles(self.config.home)]
        self.profile_box = ttk.Combobox(top, textvariable=self.profile_var, values=names,
                                        state="readonly", width=12)
        self.profile_box.pack(side="left", padx=(4, 12))
        self.profile_box.bind("<<ComboboxSelected>>", self._on_profile)
        self.dry_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Dry run (show commands only)", variable=self.dry_var,
                        command=self._on_dry_run).pack(side="left")

        bar = ttk.Frame(self.root, padding=(10, 0, 10, 6))
        bar.pack(fill="x")
        for label, action in (
            ("Refresh", self.refresh),
            ("Install selected", self.install_selected),
            ("Install missing", self.install_missing),
            ("Check updates", self.check_updates),
            ("Update all", self.update_all),
            ("Doctor", self.doctor),
            ("Set up PATH", self.setup_env),
            ("Save report…", self.save_report),
            ("Open logs", self.open_logs),
        ):
            button = ttk.Button(bar, text=label, command=action)
            button.pack(side="left", padx=(0, 6))
            self.buttons.append(button)

        # Bottom bar first, so it stays visible however small the window gets.
        bottom = ttk.Frame(self.root, padding=(10, 2, 10, 6))
        bottom.pack(fill="x", side="bottom")
        self.status = ttk.Label(bottom, text="Ready", anchor="w")
        self.status.pack(side="left")
        self.summary = ttk.Label(bottom, text="", foreground="#57606a")
        self.summary.pack(side="right")

        panes = ttk.PanedWindow(self.root, orient="vertical")
        panes.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        table = ttk.Frame(panes)
        self.tree = ttk.Treeview(table, columns=[c[0] for c in COLUMNS], show="headings",
                                 selectmode="extended", height=20)  # room for every tool, no scrolling
        for key, title, width in COLUMNS:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, anchor="w", stretch=(key == "where"))
        for state, color in STATE_COLORS.items():
            self.tree.tag_configure(state, foreground=color)
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", self._show_details)
        panes.add(table, weight=3)

        logframe = ttk.Frame(panes)
        self.log = tk.Text(logframe, height=7, wrap="word", state="disabled",
                           font=("Consolas", 9) if sys.platform.startswith("win") else ("Monospace", 9))
        logscroll = ttk.Scrollbar(logframe, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=logscroll.set)
        self.log.pack(side="left", fill="both", expand=True)
        logscroll.pack(side="right", fill="y")
        panes.add(logframe, weight=1)

    # --------------------------------------------------------------- plumbing
    def _rebuild_manager(self) -> None:
        old = getattr(self, "tm", None)
        if old is not None:
            old.log.close()
        # The callback holds only the queue, never the window: worker threads
        # must not keep Tk objects alive (see close()).
        events = self.events

        def emit(text: str) -> None:
            events.put(("log", text))  # safe from any thread

        runner = Runner(dry_run=self.dry_var.get(), echo=emit, on_output=emit)
        self.tm = ToolManager(config=self.config, runner=runner)

    def close(self) -> None:
        """Shut down cleanly: Tk objects may only be destroyed on the main thread.

        A worker still running holds references to this window; if it dropped
        the last one, Tk would be torn down from that thread and Python aborts
        ("Tcl_AsyncDelete: async handler deleted by the wrong thread"). So wait
        for it first.
        """
        self.root.after_cancel(self._timer)  # stop polling before the window goes away
        if self._worker is not None and self._worker.is_alive():
            self.status.configure(text="Finishing the current action…")
            self._worker.join()
        self._worker = None
        self.tm.log.close()
        self.root.destroy()

    def write(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _drain(self) -> None:
        try:
            while True:
                kind, *payload = self.events.get_nowait()
                if kind == "log":
                    self.write(payload[0])
                elif kind == "done":
                    callback, result = payload
                    self._set_busy(False)
                    if callback:
                        callback(result)
                elif kind == "error":
                    self._set_busy(False)
                    self.write(f"ERROR: {payload[0]}")
                    messagebox.showerror("eSim Tool Manager", str(payload[0]))
        except queue.Empty:
            pass
        self._timer = self.root.after(100, self._drain)

    def _set_busy(self, busy: bool, label: str = "Ready") -> None:
        self.busy = busy
        for button in self.buttons:
            button.state(["disabled"] if busy else ["!disabled"])
        self.profile_box.state(["disabled"] if busy else ["!disabled", "readonly"])
        self.status.configure(text=label if busy else "Ready")
        self.root.configure(cursor="watch" if busy else "")

    def run_task(self, label: str, work: Callable, then: Optional[Callable] = None) -> None:
        if self.busy:
            return
        self._set_busy(True, label + "…")

        events = self.events

        def worker() -> None:
            try:
                events.put(("done", then, work()))
            except Exception as exc:  # surfaced in the UI, never swallowed
                events.put(("error", exc))

        self._worker = threading.Thread(target=worker, daemon=True)
        self._worker.start()

    # ---------------------------------------------------------------- actions
    def refresh(self) -> None:
        self.run_task("Detecting tools", self.tm.statuses, self._show_statuses)

    def _show_statuses(self, statuses) -> None:
        self.statuses = {s.name: s for s in statuses}
        selected = set(self.selected())
        self.tree.delete(*self.tree.get_children())
        for st in statuses:
            where = st.path or st.source or ""
            if st.note:
                where = f"{where}  ({st.note})".strip()
            self.tree.insert("", "end", iid=st.name, tags=(st.state,), values=(
                st.name, st.category, "yes" if st.required else "no", st.version or "-",
                self.latest.get(st.name, ""), st.spec or "any", st.state, where))
            if st.name in selected:
                self.tree.selection_add(st.name)
        missing = sum(s.required and s.state != "ok" for s in statuses)
        p = self.tm.platform
        esim = self.tm.esim_install()
        esim_text = f"eSim {esim.version}" if esim.installed else "eSim not installed"
        profile = self.tm.registry.profile.name if self.tm.registry.profile else "-"
        self.summary.configure(text=f"{esim_text}  |  profile {profile}  |  {p.describe()}  |  "
                                    + ("all required tools ready" if not missing
                                       else f"{missing} required tool(s) need attention"))
        unsupported = self.tm.unsupported_reason()
        if unsupported:
            self.write(f"WARNING: {self.tm.profile_name} does not support this OS: {unsupported}")

    def selected(self) -> List[str]:
        return list(self.tree.selection())

    def install_selected(self) -> None:
        names = self.selected()
        if not names:
            messagebox.showinfo("Install", "Select one or more tools in the table first.")
            return
        self.run_task("Planning", lambda: self.tm.plan_install(names), self._confirm_and_run)

    def install_missing(self) -> None:
        names = [s.name for s in self.statuses.values()
                 if s.required and s.state in ("missing", "incompatible")]
        if not names:
            messagebox.showinfo("Install", "All required tools are already installed.")
            return
        self.run_task("Planning", lambda: self.tm.plan_install(names), self._confirm_and_run)

    def update_all(self) -> None:
        self.run_task("Checking for updates", self.tm.plan_update, self._confirm_and_run)

    def _confirm_and_run(self, plan) -> None:
        lines = [f"• {i.tool}: {i.action}"
                 + (f" via {i.manager}" if i.manager else "") + f" ({i.reason})" for i in plan]
        if not any(i.runnable for i in plan):
            messagebox.showinfo("Nothing to do", "\n".join(lines) or "Nothing to do.")
            return
        mode = "\n\nDry run: commands will only be shown." if self.tm.runner.dry_run else ""
        if not messagebox.askyesno("Confirm", "\n".join(lines) + mode + "\n\nProceed?"):
            return
        self.write("-" * 60)
        self.run_task("Installing", lambda: self.tm.execute(plan), self._after_execute)

    def _after_execute(self, results) -> None:
        for r in results:
            self.write(f"[{r.status}] {r.tool}: {r.detail}")
        failed = [r.tool for r in results if r.status == "failed"]
        if failed:
            messagebox.showwarning("Finished with errors",
                                   f"Failed: {', '.join(failed)}\nSee the log pane for details.")
        self.refresh()

    def check_updates(self) -> None:
        self.run_task("Checking for updates", self.tm.check_updates, self._show_updates)

    def _show_updates(self, infos) -> None:
        self.latest = {i.tool: (i.latest or "") + (" ↑" if i.update_available else "") for i in infos}
        for i in infos:
            if self.tree.exists(i.tool):
                self.tree.set(i.tool, "latest", self.latest[i.tool])
        count = sum(i.update_available for i in infos)
        self.write(f"{count} update(s) available."
                   + "".join(f"\n  {i.tool}: {i.installed} -> {i.latest}" for i in infos if i.update_available))

    def doctor(self) -> None:
        self.run_task("Checking dependencies",
                      lambda: (self.tm.dependency_report(), self.tm.esim_report()), self._show_doctor)

    def _show_doctor(self, result) -> None:
        rep, esim = result
        self.write("-" * 60)
        self.write(f"eSim: {esim.version or 'unknown version'} at {esim.home}" if esim.installed
                   else "eSim: not installed for this user yet")
        for c in esim.problems():
            self.write(f"{c.status.upper()}: [{c.area}] {c.name}: {c.detail}")
            if c.fix:
                self.write(f"    fix: {c.fix}")
        if not rep["problems"]:
            self.write("Doctor: all required tools are ready.")
        for prob in rep["problems"]:
            via = f" (needed by {', '.join(prob['needed_by'])})" if prob["needed_by"] else ""
            tag = "REQUIRED" if prob["required"] else "optional"
            self.write(f"{prob['state'].upper()}: {prob['tool']} [{tag}]{via}")
            if prob["note"]:
                self.write(f"    {prob['note']}")
            self.write(f"    fix: {prob['fix']}")

    def setup_env(self) -> None:
        def work():
            env = envsetup.collect(self.tm.statuses())
            return env, envsetup.write_scripts(self.tm.config.home, env)

        self.run_task("Writing environment scripts", work, self._after_env)

    def _after_env(self, result) -> None:
        env, files = result
        self.write(f"Wrote {files['sh']} and {files['ps1']}")
        for directory in env["dirs"]:
            self.write(f"  PATH += {directory}")
        missing = envsetup.missing_from_path(env["dirs"])
        if missing and messagebox.askyesno(
                "Make permanent?",
                "These tool folders are not on your PATH:\n\n" + "\n".join(missing)
                + "\n\nAdd them permanently (user PATH / shell profile)?"):
            changes = envsetup.persist(self.tm.platform.system, self.tm.config.home, env,
                                       dry_run=self.tm.runner.dry_run)
            for change in changes:
                self.write(change)
            self.tm.log.record("env", None, "done", "; ".join(changes) or "no changes")

    def save_report(self) -> None:
        path = filedialog.asksaveasfilename(title="Save environment report", defaultextension=".md",
                                            initialfile="esim-environment-report.md",
                                            filetypes=[("Markdown", "*.md"), ("All files", "*.*")])
        if not path:
            return

        def work():
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(report.build(self.tm))
            return path

        self.run_task("Building report", work, lambda p: self.write(f"Report saved to {p}"))

    def open_logs(self) -> None:
        folder = str(self.tm.log.dir)
        if sys.platform.startswith("win"):
            os.startfile(folder)  # noqa: S606 - opening the user's own log folder
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", folder])

    def _show_details(self, _event=None) -> None:
        names = self.selected()
        if not names:
            return
        tool = self.tm.registry.get(names[0])
        st = self.statuses.get(tool.name)
        packages = ", ".join(f"{k}: {v}" for k, v in tool.packages.items() if v) or "none (manual)"
        text = (
            f"{tool.description}\n\n"
            f"Status: {st.state if st else '?'}\n"
            f"Installed version: {(st.version if st else None) or '-'}\n"
            f"Required version: {(st.spec if st else tool.version_spec) or 'any'}\n"
            f"Location: {(st.path or st.source) if st else '-'}\n"
            f"Depends on: {', '.join(tool.depends_on) or 'nothing'}\n"
            f"Packages: {packages}\n"
            + (f"Manual download: {tool.manual_url}\n" if tool.manual_url else "")
            + (f"\nNote: {st.note}" if st and st.note else "")
        )
        messagebox.showinfo(tool.name, text)

    def _on_profile(self, _event=None) -> None:
        self.config.data["profile"] = self.profile_var.get()
        self.config.save()
        self.latest = {}
        self._rebuild_manager()
        self.write(f"Profile switched to {self.profile_var.get()}")
        self.refresh()

    def _on_dry_run(self) -> None:
        self.tm.runner.dry_run = self.dry_var.get()
        self.write("Dry run ON: install/update commands will only be shown."
                   if self.dry_var.get() else "Dry run OFF.")


def main(config: Optional[Config] = None) -> int:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"error: cannot open a window ({exc}). Use the command-line interface instead.",
              file=sys.stderr)
        return 1
    if sys.platform.startswith("linux") and "clam" in ttk.Style().theme_names():
        ttk.Style().theme_use("clam")
    app = App(root, config)
    root.protocol("WM_DELETE_WINDOW", app.close)
    root.mainloop()
    return 0
