import contextlib
import io
import os
import tempfile
import time
import unittest
from pathlib import Path

from esim_tool_manager import cli, report
from esim_tool_manager.config import Config
from esim_tool_manager.runner import Result

from helpers import make_manager

NGSPICE = {"name": "ngspice", "executables": ["ngspice"], "required": True,
           "version_regex": r"ngspice[-\s]*(\d+)", "version_spec": ">=35",
           "packages": {"apt": "ngspice"}}
KICAD = {"name": "kicad", "executables": ["kicad-cli"], "required": True,
         "packages": {"apt": "kicad"}}


class ReportTests(unittest.TestCase):
    def test_report_contains_system_tools_and_problems(self):
        tm = make_manager([NGSPICE, KICAD], binaries={"ngspice": "/usr/bin/ngspice",
                                                      "apt-get": "/usr/bin/apt-get"},
                          responses={("/usr/bin/ngspice",): Result(0, "ngspice-42")},
                          config_data={"pins": {"kicad": "8.0.8"}})
        tm.log.record("install", "ngspice", "done", "now at 42")
        text = report.build(tm)
        self.assertIn("# eSim environment report", text)
        self.assertIn("| ngspice | yes | 42 | >=35 | **ok** | /usr/bin/ngspice |", text)
        self.assertIn("**kicad** (required) is missing", text)
        self.assertIn("esim-tm install kicad", text)
        self.assertIn("- kicad: 8.0.8", text)
        self.assertIn("| install | ngspice | done | now at 42 |", text)

    def test_report_command_writes_file(self):
        tm = make_manager([NGSPICE])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "r.md"
            with contextlib.redirect_stdout(io.StringIO()):
                code = cli.main(["report", "-o", str(out)], manager=tm)
            self.assertEqual(code, 0)
            self.assertIn("## Tools", out.read_text(encoding="utf-8"))


class GuiSmokeTest(unittest.TestCase):
    """Opens the real window, waits for detection to finish, checks the table."""

    def test_window_builds_and_lists_tools(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as exc:  # no display (headless CI) or no Tk installed
            self.skipTest(f"no GUI available: {exc}")
        root.withdraw()
        from esim_tool_manager.gui import App

        with tempfile.TemporaryDirectory() as home:
            old = os.environ.get("ESIM_TM_HOME")
            os.environ["ESIM_TM_HOME"] = home
            try:
                app = App(root, Config(Path(home)))
                deadline = time.time() + 60
                while (app.busy or not app.statuses) and time.time() < deadline:
                    root.update()
                    time.sleep(0.05)
                self.assertTrue(app.statuses, "detection did not finish")
                rows = app.tree.get_children()
                self.assertIn("ngspice", rows)
                self.assertIn("kicad", rows)
                self.assertEqual(app.status.cget("text"), "Ready")
            finally:
                if "app" in locals():
                    app.close()
                else:
                    root.destroy()
                if old is None:
                    os.environ.pop("ESIM_TM_HOME", None)
                else:
                    os.environ["ESIM_TM_HOME"] = old


if __name__ == "__main__":
    unittest.main()
