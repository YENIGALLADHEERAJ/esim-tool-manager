import contextlib
import io
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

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


class GuiActionTest(unittest.TestCase):
    """Drives the real window's buttons in dry-run mode, with dialogs answered automatically."""

    def setUp(self):
        try:
            import tkinter as tk
            self.root = tk.Tk()
        except Exception as exc:
            self.skipTest(f"no GUI available: {exc}")
        self.root.withdraw()
        self.home = Path(tempfile.mkdtemp(prefix="esim-gui-"))
        patcher = mock.patch.dict(os.environ, {"ESIM_TM_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        from esim_tool_manager import gui
        self.gui = gui
        self.dialogs = mock.patch.multiple(gui.messagebox, askyesno=mock.DEFAULT, showinfo=mock.DEFAULT,
                                           showwarning=mock.DEFAULT, showerror=mock.DEFAULT)
        self.boxes = self.dialogs.start()
        self.boxes["askyesno"].return_value = True
        self.app = gui.App(self.root, Config(self.home))
        self.app.dry_var.set(True)
        self.app._on_dry_run()
        self.pump()

    def tearDown(self):
        self.dialogs.stop()
        self.app.close()
        shutil.rmtree(self.home, True)

    def pump(self, timeout=90):
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.root.update()
            if not self.app.busy and self.app.events.empty():
                self.root.update()
                if not self.app.busy:
                    return
            time.sleep(0.05)
        self.fail("GUI action did not finish")

    def log_text(self):
        return self.app.log.get("1.0", "end")

    def test_install_selected_runs_plan_in_dry_run(self):
        self.app.tree.selection_set("PyQt5")
        self.app.install_selected()
        self.pump()
        self.pump()  # confirmation, then execution
        self.boxes["askyesno"].assert_called()
        self.assertIn("Dry run", self.boxes["askyesno"].call_args[0][1])
        self.assertIn("PyQt5", self.log_text())

    def test_install_without_selection_explains(self):
        self.app.tree.selection_set(())
        self.app.install_selected()
        self.boxes["showinfo"].assert_called_once()

    def test_doctor_env_and_details(self):
        self.app.doctor()
        self.pump()
        self.assertIn("eSim: not installed", self.log_text())
        self.boxes["askyesno"].return_value = False  # don't make PATH permanent
        self.app.setup_env()
        self.pump()
        self.assertTrue((self.home / "esim-env.sh").exists())
        self.app.tree.selection_set("ngspice")
        self.app._show_details()
        self.assertIn("ngspice", self.boxes["showinfo"].call_args[0][0])

    def test_profile_switch_and_report(self):
        self.app.profile_var.set("esim-2.6")
        self.app._on_profile()
        self.pump()
        self.assertEqual(self.app.tm.profile_name, "esim-2.6")
        self.assertIn("PyQt6", self.app.tree.get_children())
        out = self.home / "r.md"
        with mock.patch.object(self.gui.filedialog, "asksaveasfilename", return_value=str(out)):
            self.app.save_report()
            self.pump()
        self.assertIn("## eSim installation", out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
