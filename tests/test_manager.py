import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

from esim_tool_manager import cli, envsetup
from esim_tool_manager.config import Config
from esim_tool_manager.package_managers import Apt, Choco, Winget
from esim_tool_manager.runner import Result, Runner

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
        installs = [c for c in tm.runner.mutations if "install" in c]
        self.assertEqual(len(installs), 1)  # verilator was never attempted

    def test_package_index_refreshed_once_before_installs(self):
        tm = make_manager(TOOLS, binaries=APT, responses={("apt-get", "install"): Result(0)})
        tm.execute(tm.plan_install(["verilator"]))  # make + verilator: two installs
        cores = [FakeRunner.core(c)[:2] for c in tm.runner.mutations]
        self.assertEqual(cores[0], ["apt-get", "update"])
        self.assertEqual(cores.count(["apt-get", "update"]), 1)
        self.assertEqual(cores.count(["apt-get", "install"]), 2)
        # Every apt command runs non-interactively.
        self.assertTrue(all("DEBIAN_FRONTEND=noninteractive" in c for c in tm.runner.mutations))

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


class HardeningTests(unittest.TestCase):
    def test_apt_resolves_full_debian_version(self):
        madison = ("   kicad | 8.0.9+dfsg-1 | http://archive.ubuntu.com plucky/universe\n"
                   "   kicad | 8.0.8+dfsg-1 | http://ppa.launchpad.net noble/main\n")
        tm = make_manager(TOOLS, binaries=APT, responses={("apt-cache", "madison"): Result(0, madison)},
                          config_data={"pins": {"kicad": "8.0.8"}})
        [item] = tm.plan_install(["kicad"])
        self.assertEqual(FakeRunner.core(item.command)[-1], "kicad=8.0.8+dfsg-1")

    def test_brew_cannot_install_exact_versions(self):
        tm = make_manager([dict(KICAD, packages={"brew": "kicad"})], system="darwin",
                          binaries={"brew": "/opt/homebrew/bin/brew"},
                          config_data={"pins": {"kicad": "8.0.8"}})
        [item] = tm.plan_install(["kicad"])
        self.assertEqual(item.command, ["brew", "install", "kicad"])
        self.assertIn("cannot install version 8.0.8", item.reason)

    def test_reject_pattern_marks_mcode_ghdl_incompatible(self):
        ghdl = {"name": "ghdl", "executables": ["ghdl"], "version_regex": r"GHDL\s+(\d+(?:\.\d+)*)",
                "reject_patterns": [{"regex": "mcode", "reason": "mcode backend cannot link NGHDL"}],
                "packages": {"apt": "ghdl-llvm"}}
        mcode = make_manager([ghdl], binaries={"ghdl": "/usr/bin/ghdl", **APT},
                             responses={("/usr/bin/ghdl",): Result(0, "GHDL 4.1.0\n mcode JIT code generator")})
        llvm = make_manager([ghdl], binaries={"ghdl": "/usr/bin/ghdl"},
                            responses={("/usr/bin/ghdl",): Result(0, "GHDL 4.1.0\n llvm 18.1 code generator")})
        bad = mcode.status(mcode.registry.get("ghdl"))
        self.assertEqual((bad.state, bad.note), ("incompatible", "mcode backend cannot link NGHDL"))
        self.assertEqual(llvm.status(llvm.registry.get("ghdl")).state, "ok")
        [item] = mcode.plan_install(["ghdl"])
        self.assertEqual(FakeRunner.core(item.command), ["apt-get", "install", "-y", "ghdl-llvm"])

    def test_pip_queries_all_packages_in_one_process(self):
        listing = json.dumps({"numpy": "2.1.0", "PyQt6_sip": "13.8", "watchdog": "4.0.2"})
        tools = [{"name": n, "kind": "python", "packages": {"pip": n}}
                 for n in ("numpy", "pyqt6-sip", "watchdog", "volare")]
        tm = make_manager(tools, config_data={"python": "py"},
                          responses={("py", "-m", "pip", "--version"): Result(0, "pip 24"),
                                     ("py", "-c"): Result(0, listing)})
        found = {s.name: s.version for s in tm.statuses()}
        self.assertEqual(found, {"numpy": "2.1.0", "pyqt6-sip": "13.8", "watchdog": "4.0.2", "volare": None})
        listings = [c for c in tm.runner.history if c[:2] == ["py", "-c"]]
        self.assertEqual(len(listings), 1)

    def _python_tools(self, pep668, pip_ok=True):
        from esim_tool_manager.package_managers import Pip
        tools = [{"name": "numpy", "kind": "python", "required": True,
                  "packages": {"pip": "numpy", "apt": "python3-numpy"}},
                 {"name": "volare", "kind": "python", "packages": {"pip": "volare"}}]
        responses = {("py", "-c", Pip._PEP668_CODE): Result(0, "1\n" if pep668 else "0\n"),
                     ("py", "-c"): Result(0, "{}")}
        if pip_ok:
            responses[("py", "-m", "pip", "--version")] = Result(0, "pip 25")
        return make_manager(tools, binaries=APT, responses=responses, config_data={"python": "py"})

    def test_pep668_python_installs_through_apt(self):
        """Ubuntu 23.04+: pip refuses the system Python, so use eSim's way (apt python3-*)."""
        tm = self._python_tools(pep668=True)
        [numpy] = tm.plan_install(["numpy"])
        self.assertEqual(numpy.manager, "apt")
        self.assertEqual(FakeRunner.core(numpy.command), ["apt-get", "install", "-y", "python3-numpy"])

    def test_pep668_without_os_package_suggests_virtualenv(self):
        tm = self._python_tools(pep668=True)
        [volare] = tm.plan_install(["volare"])
        self.assertEqual(volare.action, "blocked")
        self.assertIn("externally managed (PEP 668)", volare.reason)
        self.assertIn("config set python", volare.reason)
        self.assertIn("config set python", tm.dependency_report(["volare"])["problems"][0]["fix"])

    def test_missing_pip_also_falls_back_to_apt(self):
        tm = self._python_tools(pep668=False, pip_ok=False)
        [numpy] = tm.plan_install(["numpy"])
        self.assertEqual(numpy.manager, "apt")
        [volare] = tm.plan_install(["volare"])
        self.assertIn("pip is not installed", volare.reason)

    def test_normal_python_still_uses_pip(self):
        tm = self._python_tools(pep668=False)
        [numpy] = tm.plan_install(["numpy"])
        self.assertEqual((numpy.manager, numpy.command[-1]), ("pip", "numpy"))

    def test_python_packages_detected_without_pip(self):
        """Detection reads importlib.metadata directly, so apt-installed numpy counts."""
        tm = self._python_tools(pep668=True, pip_ok=False)
        tm.runner.responses[("py", "-c")] = Result(0, json.dumps({"numpy": "2.2.4"}))
        self.assertEqual(tm.status(tm.registry.get("numpy")).version, "2.2.4")

    def test_parallel_detection_keeps_order(self):
        tools = [{"name": f"t{i}", "executables": [f"t{i}"]} for i in range(12)]
        tm = make_manager(tools)
        self.assertEqual([s.name for s in tm.statuses()], [f"t{i}" for i in range(12)])


class RunnerTests(unittest.TestCase):
    def test_streams_output_and_keeps_failure_tail(self):
        lines = []
        runner = Runner(echo=lambda _m: None, on_output=lines.append)
        script = "import sys; print('step 1'); print('progress 10%\\rprogress 100%'); sys.exit(3)"
        result = runner.run([sys.executable, "-c", script], mutating=True)
        self.assertEqual(result.returncode, 3)
        self.assertEqual(lines, ["step 1", "progress 100%"])
        self.assertIn("progress 100%", result.stderr)

    def test_missing_program(self):
        result = Runner(echo=lambda _m: None).run(["definitely-not-a-real-program-xyz"])
        self.assertEqual(result.returncode, 127)


class PackageManagerParsingTests(unittest.TestCase):
    def test_apt_privilege_escalation_choice(self):
        tools = {"sudo": "/usr/bin/sudo", "pkexec": "/usr/bin/pkexec"}
        apt = Apt(FakeRunner(), which=tools.get)
        cases = [  # (stdin is a tty, DISPLAY set, expected escalation)
            (True, True, "sudo"),     # terminal on a desktop
            (False, False, "sudo"),   # CI runner / SSH without a tty
            (False, True, "pkexec"),  # GUI launched from the desktop
        ]
        for tty, display, expected in cases:
            env = {"DISPLAY": ":0"} if display else {}
            with mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda t=tty: t)), \
                    mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch("os.geteuid", create=True, return_value=1000):
                self.assertEqual(apt.install_cmd("ngspice")[0], expected, (tty, display))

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
