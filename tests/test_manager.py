import contextlib
import io
import json
import os
import unittest

from esim_tool_manager import cli, envsetup
from esim_tool_manager.config import Config
from esim_tool_manager.package_managers import Apt, Choco, Winget
from esim_tool_manager.runner import Result

from helpers import FakeRunner, make_manager

NGSPICE = {
    "name": "ngspice", "executables": ["ngspice"], "version_regex": r"ngspice[-\s]*(\d+(?:\.\d+)*)",
    "version_spec": ">=35", "packages": {"apt": "ngspice", "choco": "ngspice"},
}
KICAD = {
    "name": "kicad", "executables": ["kicad-cli"], "version_regex": r"(\d+\.\d+(?:\.\d+)?)",
    "version_spec": ">=6.0", "packages": {"apt": "kicad", "winget": "KiCad.KiCad"},
}
VERILATOR = {
    "name": "verilator", "executables": ["verilator"], "version_regex": r"Verilator\s+(\d+(?:\.\d+)*)",
    "required": False, "packages": {"apt": "verilator"}, "depends_on": ["make"],
    "manual_url": "https://verilator.org",
}
MAKE = {"name": "make", "executables": ["make"], "required": False, "packages": {"apt": "make"}}
TOOLS = [NGSPICE, KICAD, VERILATOR, MAKE]
APT = {"apt-get": "/usr/bin/apt-get"}


class DetectionTests(unittest.TestCase):
    def test_found_on_path_with_version(self):
        tm = make_manager(TOOLS, binaries={"ngspice": "/usr/bin/ngspice", **APT},
                          responses={("/usr/bin/ngspice",): Result(0, "** ngspice-42 : Circuit level")})
        st = tm.status(tm.registry.get("ngspice"))
        self.assertEqual((st.state, st.version, st.source), ("ok", "42", "PATH"))

    def test_too_old_is_incompatible(self):
        tm = make_manager(TOOLS, binaries={"ngspice": "/usr/bin/ngspice"},
                          responses={("/usr/bin/ngspice",): Result(0, "ngspice-30")})
        st = tm.status(tm.registry.get("ngspice"))
        self.assertEqual(st.state, "incompatible")
        self.assertIn(">=35", st.note)

    def test_package_database_fallback_when_not_on_path(self):
        tm = make_manager(TOOLS, binaries=APT,
                          responses={("dpkg-query",): Result(0, "8.0.4+dfsg-1")})
        st = tm.status(tm.registry.get("kicad"))
        self.assertTrue(st.installed)
        self.assertEqual(st.version, "8.0.4+dfsg-1")
        self.assertIn("not on PATH", st.note)

    def test_config_path_override(self):
        exe = os.path.join("/opt/spice/bin", "ngspice")  # OS-native separators
        tm = make_manager(TOOLS, binaries={"x": exe},
                          responses={(os.path.normpath(exe),): Result(0, "ngspice-41")},
                          config_data={"tool_paths": {"ngspice": "/opt/spice/bin"}})
        st = tm.status(tm.registry.get("ngspice"))
        self.assertEqual((st.source, st.version), ("config", "41"))

    def test_pin_changes_required_version(self):
        tm = make_manager(TOOLS, binaries={"kicad-cli": "/usr/bin/kicad-cli"},
                          responses={("/usr/bin/kicad-cli",): Result(0, "9.0.1")},
                          config_data={"pins": {"kicad": "8.0.9"}})
        self.assertEqual(tm.status(tm.registry.get("kicad")).state, "incompatible")


class InstallPlanTests(unittest.TestCase):
    def test_installed_tools_are_skipped(self):
        tm = make_manager(TOOLS, binaries={"ngspice": "/usr/bin/ngspice", **APT},
                          responses={("/usr/bin/ngspice",): Result(0, "ngspice-42")})
        [item] = tm.plan_install(["ngspice"])
        self.assertEqual(item.action, "skip")

    def test_dependencies_planned_first(self):
        tm = make_manager(TOOLS, binaries=APT)
        plan = tm.plan_install(["verilator"])
        self.assertEqual([p.tool for p in plan], ["make", "verilator"])
        self.assertFalse(plan[0].requested)
        self.assertEqual(plan[1].command[-4:], ["apt-get", "install", "-y", "verilator"])

    def test_manual_when_no_package_manager(self):
        tm = make_manager(TOOLS, system="windows", binaries={"winget": "C:/winget.exe"})
        [_, item] = tm.plan_install(["verilator"])
        self.assertEqual(item.action, "manual")
        self.assertIn("verilator.org", item.reason)

    def test_choco_blocked_without_admin_on_windows(self):
        tm = make_manager(TOOLS, system="windows", binaries={"choco": "C:/choco.exe"})
        [item] = tm.plan_install(["ngspice"])
        self.assertEqual(item.action, "blocked")
        tm_admin = make_manager(TOOLS, system="windows", admin=True, binaries={"choco": "C:/choco.exe"})
        [item] = tm_admin.plan_install(["ngspice"])
        self.assertEqual(item.command[:3], ["choco", "install", "ngspice"])

    def test_preferred_manager_order(self):
        both = {"winget": "w", "choco": "c"}
        tm = make_manager([dict(KICAD, packages={"winget": "KiCad.KiCad", "choco": "kicad"})],
                          system="windows", admin=True, binaries=both,
                          config_data={"preferred_managers": {"windows": ["choco", "winget"]}})
        [item] = tm.plan_install(["kicad"])
        self.assertEqual(item.manager, "choco")

    def test_pinned_version_passed_to_package_manager(self):
        tm = make_manager(TOOLS, system="windows", binaries={"winget": "w"},
                          config_data={"pins": {"kicad": "8.0.9"}})
        [item] = tm.plan_install(["kicad"])
        self.assertEqual(item.command[-2:], ["--version", "8.0.9"])


class ExecuteTests(unittest.TestCase):
    def test_successful_install_is_verified(self):
        tm = make_manager(TOOLS, binaries=APT,
                          responses={("/usr/bin/ngspice",): Result(0, "ngspice-42")})

        def install(_cmd):
            tm.binaries["ngspice"] = "/usr/bin/ngspice"  # the "install" puts it on PATH
            return Result(0)

        tm.runner.responses[("apt-get", "install")] = install
        [result] = tm.execute(tm.plan_install(["ngspice"]))
        self.assertEqual((result.status, result.detail), ("done", "now at 42"))
        self.assertEqual(tm.log.tail(1)[0]["status"], "done")

    def test_failed_dependency_skips_dependents(self):
        tm = make_manager(TOOLS, binaries=APT,
                          responses={("apt-get", "install"): Result(100, "", "E: broken packages")})
        results = tm.execute(tm.plan_install(["verilator"]))
        self.assertEqual([r.status for r in results], ["failed", "skipped"])
        self.assertIn("E: broken packages", results[0].detail)
        self.assertEqual(len(tm.runner.mutations), 1)  # verilator was never attempted

    def test_dry_run_changes_nothing(self):
        tm = make_manager(TOOLS, binaries=APT, dry_run=True)
        results = tm.execute(tm.plan_install(["ngspice"]))
        self.assertEqual(results[0].status, "dry-run")
        self.assertNotIn("ngspice", tm.binaries)


class UpdateTests(unittest.TestCase):
    def _tm(self, pins=None):
        return make_manager(
            TOOLS, binaries={"kicad-cli": "/usr/bin/kicad-cli", **APT},
            responses={("/usr/bin/kicad-cli",): Result(0, "8.0.4"),
                       ("apt-cache", "policy"): Result(0, "kicad:\n  Installed: 8.0.4\n  Candidate: 1:9.0.2-1\n")},
            config_data={"pins": pins or {}})

    def test_newer_version_detected_and_planned(self):
        tm = self._tm()
        [info] = tm.check_updates(["kicad"])
        self.assertTrue(info.update_available)
        [item] = tm.plan_update(["kicad"])
        self.assertEqual(item.action, "upgrade")
        self.assertIn("--only-upgrade", item.command)

    def test_pinned_tool_is_not_upgraded(self):
        tm = self._tm(pins={"kicad": "8.0.4"})
        [info] = tm.check_updates(["kicad"])
        self.assertFalse(info.update_available)
        self.assertIn("pinned", info.note)


class PackageManagerParsingTests(unittest.TestCase):
    def test_apt_no_candidate(self):
        runner = FakeRunner({("apt-cache",): Result(0, "foo:\n  Candidate: (none)\n")})
        self.assertIsNone(Apt(runner, which=lambda _: None).latest_version("foo"))

    def test_winget_show_and_list(self):
        runner = FakeRunner({
            ("winget", "show"): Result(0, "Found KiCad [KiCad.KiCad]\nVersion: 9.0.3\nPublisher: KiCad\n"),
            ("winget", "list"): Result(0, "Name  Id          Version Available Source\n"
                                          "---------------------------------------\n"
                                          "KiCad KiCad.KiCad 8.0.9   9.0.3     winget\n"),
        })
        wg = Winget(runner, which=lambda _: None)
        self.assertEqual(wg.latest_version("KiCad.KiCad"), "9.0.3")
        self.assertEqual(wg.installed_version("KiCad.KiCad"), "8.0.9")

    def test_choco_limit_output(self):
        runner = FakeRunner({("choco", "search"): Result(0, "ngspice|47.0.0\nngspice-lib|1.0\n")})
        self.assertEqual(Choco(runner, which=lambda _: None).latest_version("ngspice"), "47.0.0")


class ConfigEnvCliTests(unittest.TestCase):
    def test_config_round_trip(self):
        tm = make_manager(TOOLS)
        tm.config.set("preferred_managers.windows", '["choco"]')
        tm.config.pins["kicad"] = "8.0.9"
        tm.config.save()
        again = Config(tm.config.home)
        self.assertEqual(again.managers_for("windows"), ["choco"])
        self.assertEqual(again.managers_for("linux"), ["apt"])  # defaults kept
        self.assertEqual(again.pins, {"kicad": "8.0.9"})
        with self.assertRaises(KeyError):
            again.set("nonsense", "1")

    def test_env_scripts(self):
        tm = make_manager(TOOLS, binaries={"ngspice": "/opt/ng/bin/ngspice"},
                          responses={("/opt/ng/bin/ngspice",): Result(0, "ngspice-42")})
        env = envsetup.collect(tm.statuses())
        self.assertEqual(env["vars"], {"ESIM_NGSPICE": "/opt/ng/bin/ngspice"})
        self.assertIn('export PATH="/opt/ng/bin:$PATH"', envsetup.render_sh(env))
        self.assertEqual(envsetup.env_var_name("g++"), "ESIM_G")
        self.assertEqual(envsetup.missing_from_path(["/a", "/b"], "/b"), ["/a"])

    def test_cli_list_json_and_exit_code(self):
        tm = make_manager(TOOLS, binaries={"ngspice": "/usr/bin/ngspice"},
                          responses={("/usr/bin/ngspice",): Result(0, "ngspice-42")})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["list", "--json"], manager=tm)
        data = {row["name"]: row for row in json.loads(out.getvalue())}
        self.assertEqual(data["ngspice"]["state"], "ok")
        self.assertEqual(data["kicad"]["state"], "missing")
        self.assertEqual(code, 1)  # kicad is required and missing

    def test_cli_install_dry_run(self):
        tm = make_manager(TOOLS, binaries=APT)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["install", "ngspice", "--dry-run"], manager=tm)
        self.assertEqual(code, 0)
        self.assertIn("apt-get install -y ngspice", out.getvalue())

    def test_cli_unknown_tool(self):
        tm = make_manager(TOOLS)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = cli.main(["install", "nope", "--yes"], manager=tm)
        self.assertEqual(code, 2)
        self.assertIn("unknown tool", err.getvalue())


if __name__ == "__main__":
    unittest.main()
