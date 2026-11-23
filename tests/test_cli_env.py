"""End-to-end CLI commands and permanent PATH setup, against fakes (nothing on the machine changes)."""

import contextlib
import io
import json
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from esim_tool_manager import cli, envsetup
from esim_tool_manager.config import Config
from esim_tool_manager.runner import Result

from helpers import FakeRunner, make_manager

APT = {"apt-get": "/usr/bin/apt-get"}
NGSPICE = {"name": "ngspice", "executables": ["ngspice"], "required": True,
           "version_regex": r"ngspice[-\s]*(\d+(?:\.\d+)*)", "version_spec": ">=35",
           "packages": {"apt": "ngspice"}}
KICAD = {"name": "kicad", "executables": ["kicad-cli"], "required": True,
         "version_regex": r"(\d+\.\d+(?:\.\d+)?)", "version_spec": ">=6.0", "packages": {"apt": "kicad"}}
VERILATOR = {"name": "verilator", "executables": ["verilator"], "required": False,
             "packages": {"apt": "verilator"}, "depends_on": ["make"]}
MAKE = {"name": "make", "executables": ["make"], "required": False, "packages": {"apt": "make"}}
TOOLS = [NGSPICE, KICAD, VERILATOR, MAKE]


def run(tm, *argv):
    """Run the CLI; returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv), manager=tm)
    return code, out.getvalue(), err.getvalue()


def ready_machine():
    """ngspice 42 installed and on PATH; kicad missing; apt available."""
    return make_manager(TOOLS, binaries={"ngspice": "/usr/bin/ngspice", **APT}, responses={
        ("/usr/bin/ngspice",): Result(0, "** ngspice-42 : Circuit level simulation program"),
        ("apt-cache", "policy"): Result(0, "ngspice:\n  Installed: 42\n  Candidate: 44.2+ds-1\n"),
        ("apt-get", "install"): Result(0),
    })


class CommandTests(unittest.TestCase):
    def test_list_table(self):
        code, out, _ = run(ready_machine(), "list")
        self.assertEqual(code, 1)  # kicad is required and missing
        self.assertRegex(out, r"ngspice\s+core\s+yes\s+42\s+>=35\s+ok\s+/usr/bin/ngspice")
        self.assertRegex(out, r"kicad\s+core\s+yes\s+-\s+>=6.0\s+missing")

    def test_doctor_text_and_json(self):
        tm = ready_machine()
        code, out, _ = run(tm, "doctor")
        self.assertEqual(code, 1)
        self.assertIn("MISSING kicad [REQUIRED]", out)
        self.assertIn("fix: esim-tm install kicad", out)
        self.assertIn("eSim            : not installed", out)
        code, out, _ = run(tm, "doctor", "--json")
        data = json.loads(out)
        self.assertEqual([p["tool"] for p in data["problems"]], ["kicad"])
        self.assertFalse(data["esim"]["installed"])

    def test_doctor_passes_when_everything_is_there(self):
        tm = ready_machine()
        tm.binaries["kicad-cli"] = "/usr/bin/kicad-cli"
        tm.runner.responses[("/usr/bin/kicad-cli",)] = Result(0, "8.0.4")
        code, out, _ = run(tm, "doctor")
        self.assertEqual(code, 0)
        self.assertIn("all required tools are ready", out)

    def test_install_shows_plan_and_runs(self):
        tm = ready_machine()
        code, out, _ = run(tm, "install", "verilator", "--yes")
        self.assertIn("make (dep)", out)
        self.assertIn("apt-get install -y verilator", out)
        installs = [FakeRunner.core(c)[-1] for c in tm.runner.mutations if "install" in c]
        self.assertEqual(installs, ["make", "verilator"])
        self.assertEqual(code, 0)

    def test_install_missing_targets_required_only(self):
        tm = ready_machine()
        _, out, _ = run(tm, "install", "--missing", "--dry-run")
        self.assertIn("apt-get install -y kicad", out)
        self.assertNotIn("verilator", out)
        _, out, _ = run(tm, "install", "--missing", "--optional", "--dry-run")
        self.assertIn("apt-get install -y verilator", out)

    def test_install_refuses_without_yes_when_not_interactive(self):
        tm = ready_machine()
        with mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda: False)):
            code, out, _ = run(tm, "install", "kicad")
        self.assertEqual(code, 1)
        self.assertIn("pass --yes", out)
        self.assertEqual([c for c in tm.runner.mutations if "install" in c], [])

    def test_install_usage_errors(self):
        tm = ready_machine()
        self.assertEqual(run(tm, "install")[0], 2)
        self.assertEqual(run(tm, "install", "kicad", "ngspice", "--version", "8.0.4")[0], 2)

    def test_install_json(self):
        code, out, _ = run(ready_machine(), "install", "kicad", "--dry-run", "--json")
        data = json.loads(out)
        self.assertEqual(data["plan"][0]["tool"], "kicad")
        self.assertEqual(data["results"][0]["status"], "dry-run")

    def test_outdated_and_update(self):
        tm = ready_machine()
        code, out, _ = run(tm, "outdated")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"ngspice\s+42\s+44.2\+ds-1\s+apt\s+update")
        code, out, _ = run(tm, "update", "ngspice", "--yes")
        self.assertEqual(code, 0)
        self.assertIn("--only-upgrade", " ".join(tm.runner.mutations[-1]))

    def test_config_commands(self):
        tm = ready_machine()
        self.assertEqual(run(tm, "config", "pin", "kicad", "8.0.8")[0], 0)
        self.assertEqual(run(tm, "config", "path", "ngspice", "/opt/spice/bin")[0], 0)
        self.assertEqual(run(tm, "config", "set", "preferred_managers.linux", '["apt"]')[0], 0)
        self.assertEqual(run(tm, "config", "set", "profile", "esim-2.6")[0], 0)
        saved = Config(tm.config.home)
        self.assertEqual(saved.pins, {"kicad": "8.0.8"})
        self.assertEqual(saved.tool_paths, {"ngspice": "/opt/spice/bin"})
        self.assertEqual(saved.profile, "esim-2.6")
        _, out, _ = run(tm, "config", "show")
        self.assertIn('"kicad": "8.0.8"', out)
        self.assertIn("not pinned", run(tm, "config", "unpin", "ngspice")[1])
        run(tm, "config", "unpin", "kicad")
        run(tm, "config", "path", "ngspice")
        saved = Config(tm.config.home)
        self.assertEqual((saved.pins, saved.tool_paths), ({}, {}))
        code, _, err = run(tm, "config", "set", "profile", "esim-9")
        self.assertEqual(code, 2)
        self.assertIn("unknown profile", err)
        self.assertEqual(run(tm, "config", "set", "nonsense", "1")[0], 2)

    def test_log_tools_profiles_and_esim(self):
        tm = ready_machine()
        self.assertIn("No actions recorded", run(tm, "log")[1])
        run(tm, "install", "kicad", "--yes")
        _, out, _ = run(tm, "log")
        self.assertRegex(out, r"install\s+kicad\s+done")
        self.assertEqual(json.loads(run(tm, "log", "--json")[1])[-1]["tool"], "kicad")
        self.assertIn("verilator", run(tm, "tools")[1])
        self.assertIn("auto", run(tm, "profiles")[1])
        self.assertIn("esim-2.6", run(tm, "profiles", "--json")[1])
        code, out, _ = run(tm, "esim")
        self.assertEqual(code, 0)
        self.assertIn("eSim is not installed", out)

    def test_env_writes_scripts(self):
        tm = ready_machine()
        code, out, _ = run(tm, "env")
        self.assertEqual(code, 0)
        self.assertIn("ESIM_NGSPICE=/usr/bin/ngspice", out)
        script = (tm.config.home / "esim-env.sh").read_text(encoding="utf-8")
        self.assertIn('export ESIM_NGSPICE="/usr/bin/ngspice"', script)

    def test_no_command_prints_help(self):
        self.assertEqual(run(ready_machine())[0], 2)


class PersistTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="esim-persist-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        self.env = envsetup.EnvSpec(dirs=["/opt/spice/bin", "/usr/bin"], vars={})

    def test_posix_appends_once_and_respects_dry_run(self):
        bashrc = self.home / ".bashrc"
        bashrc.write_text("alias ll='ls -l'", encoding="utf-8")  # no trailing newline
        with mock.patch.object(Path, "home", return_value=self.home):
            self.assertEqual(len(envsetup.persist("linux", self.home, self.env, dry_run=True)), 1)
            self.assertNotIn(envsetup.MARKER, bashrc.read_text(encoding="utf-8"))
            changes = envsetup.persist("linux", self.home, self.env)
            again = envsetup.persist("linux", self.home, self.env)
        text = bashrc.read_text(encoding="utf-8")
        self.assertEqual(len(changes), 1)
        self.assertEqual(again, [])  # idempotent
        self.assertTrue(text.startswith("alias ll='ls -l'\n"))  # existing content untouched
        self.assertEqual(text.count(envsetup.MARKER), 1)
        self.assertFalse((self.home / ".zshrc").exists())  # zsh only touched if the user has it

    def test_windows_updates_user_path_only_with_missing_dirs(self):
        store = {"Path": ("C:\\Windows;/usr/bin", 2)}
        fake = types.SimpleNamespace(
            HKEY_CURRENT_USER=1, KEY_READ=1, KEY_WRITE=2, REG_EXPAND_SZ=2,
            OpenKey=lambda *a: contextlib.nullcontext("key"),
            QueryValueEx=lambda key, name: store[name],
            SetValueEx=lambda key, name, _r, kind, value: store.__setitem__(name, (value, kind)),
        )
        with mock.patch.dict(sys.modules, {"winreg": fake}), \
                mock.patch.object(envsetup, "_broadcast_env_change") as broadcast:
            self.assertEqual(envsetup.persist("windows", self.home, self.env, dry_run=True),
                             ["add /opt/spice/bin to user PATH"])
            self.assertEqual(store["Path"][0], "C:\\Windows;/usr/bin")  # dry run changed nothing
            envsetup.persist("windows", self.home, self.env)
            self.assertEqual(store["Path"][0], "C:\\Windows;/usr/bin;/opt/spice/bin")
            self.assertEqual(envsetup.persist("windows", self.home, self.env), [])
        broadcast.assert_called_once()


if __name__ == "__main__":
    unittest.main()
