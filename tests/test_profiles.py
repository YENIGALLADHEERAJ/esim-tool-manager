"""Profiles (eSim 2.5 vs 2.6) and version-range-aware install/update."""

import json
import tempfile
import unittest
from pathlib import Path

from esim_tool_manager.registry import Registry, RegistryError, Tool, available_profiles
from esim_tool_manager.runner import Result
from esim_tool_manager.version import has_upper_bound, to_pip_spec

from helpers import make_manager

KICAD_26 = {
    "name": "kicad", "executables": ["kicad-cli"], "version_regex": r"(\d+\.\d+(?:\.\d+)?)",
    "version_spec": ">=8.0,<10", "recommended_version": "9.0.3",
    "packages": {"winget": "KiCad.KiCad", "apt": "kicad"},
}
WINGET = {"winget": "C:/winget.exe"}
WINGET_SHOW_10 = {("winget", "show"): Result(0, "Found KiCad\nVersion: 10.0.8\n")}


class SpecHelperTests(unittest.TestCase):
    def test_pip_spec(self):
        self.assertEqual(to_pip_spec(">=0.20.6,<0.21"), ">=0.20.6,<0.21")
        self.assertEqual(to_pip_spec("8.0.4"), "==8.0.4")
        self.assertEqual(to_pip_spec(""), "")

    def test_upper_bound(self):
        self.assertTrue(has_upper_bound(">=8,<10"))
        self.assertTrue(has_upper_bound("==8.*"))
        self.assertFalse(has_upper_bound(">=6.0"))
        self.assertFalse(has_upper_bound(""))


class ProfileLoadingTests(unittest.TestCase):
    def test_builtin_profiles_exist(self):
        names = {p.name for p in available_profiles()}
        self.assertTrue({"esim-2.5", "esim-2.6"} <= names)

    def test_profiles_change_requirements(self):
        r25 = Registry.load(profile="esim-2.5")
        r26 = Registry.load(profile="esim-2.6")
        self.assertTrue(r25.get("PyQt5").required)
        self.assertFalse(r25.get("PyQt6").required)
        self.assertTrue(r26.get("PyQt6").required)
        self.assertFalse(r26.get("PyQt5").required)
        self.assertEqual(r26.get("kicad").version_spec, ">=8.0,<10")
        self.assertEqual(r26.get("kicad").recommended_version, "9.0.3")
        # Fields the profile does not mention come from the base registry.
        self.assertEqual(r26.get("kicad").packages["winget"], "KiCad.KiCad")

    def test_ghdl_never_uses_mcode_package(self):
        ghdl = Registry.load().get("ghdl")
        self.assertEqual(ghdl.packages, {"apt": "ghdl-llvm"})

    def test_unknown_profile(self):
        with self.assertRaises(RegistryError):
            Registry.load(profile="esim-9.9")

    def test_unsupported_os(self):
        profile = Registry.load(profile="esim-2.6").profile
        self.assertIn("Verilator 4", profile.unsupported_reason("ubuntu", "22.04"))
        self.assertIsNone(profile.unsupported_reason("ubuntu", "24.04"))

    def test_user_profile_and_user_tools_override(self):
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / "profiles").mkdir()
            (Path(home) / "profiles" / "lab.json").write_text(json.dumps(
                {"name": "lab", "tools": [{"name": "kicad", "version_spec": "==8.*"}]}))
            user = Path(home) / "tools.json"
            user.write_text(json.dumps({"tools": [{"name": "ngspice", "version_spec": ">=44"}]}))
            reg = Registry.load(user, profile="lab", user_home=Path(home))
            self.assertIn("lab", {p.name for p in available_profiles(Path(home))})
        self.assertEqual(reg.get("kicad").version_spec, "==8.*")
        self.assertEqual(reg.get("ngspice").version_spec, ">=44")

    def test_recommended_version_must_fit_spec(self):
        with self.assertRaises(RegistryError):
            Tool.from_dict({"name": "k", "version_spec": "<9", "recommended_version": "9.0.3"})


class RangeAwareInstallTests(unittest.TestCase):
    def test_uses_recommended_when_latest_out_of_range(self):
        tm = make_manager([KICAD_26], system="windows", binaries=WINGET, responses=WINGET_SHOW_10)
        [item] = tm.plan_install(["kicad"])
        self.assertEqual(item.version, "9.0.3")
        self.assertEqual(item.command[-2:], ["--version", "9.0.3"])
        self.assertIn("10.0.8 is outside", item.reason)

    def test_latest_used_when_in_range(self):
        tm = make_manager([KICAD_26], system="windows", binaries=WINGET,
                          responses={("winget", "show"): Result(0, "Version: 9.0.4\n")})
        [item] = tm.plan_install(["kicad"])
        self.assertIsNone(item.version)
        self.assertNotIn("--version", item.command)

    def test_warns_without_recommended_version(self):
        tool = dict(KICAD_26, recommended_version="")
        tm = make_manager([tool], system="windows", binaries=WINGET, responses=WINGET_SHOW_10)
        [item] = tm.plan_install(["kicad"])
        self.assertIn("WARNING", item.reason)
        self.assertIn("config pin kicad", item.reason)

    def test_pip_gets_version_range(self):
        volare = {"name": "volare", "kind": "python", "version_spec": ">=0.20.6,<0.21",
                  "packages": {"pip": "volare"}}
        tm = make_manager([volare], responses={("py", "-m", "pip", "--version"): Result(0, "pip 24")},
                          config_data={"python": "py"})
        [item] = tm.plan_install(["volare"])
        self.assertEqual(item.command[-1], "volare>=0.20.6,<0.21")

    def test_pinned_source_overrides_pypi(self):
        """hdlparse on PyPI no longer builds; eSim installs its fork from a pinned GitHub commit."""
        reg = Registry.load(profile="esim-2.6")
        hdlparse = reg.get("hdlparse")
        self.assertRegex(hdlparse.sources["pip"], r"github\.com/hdl/pyhdlparser/tarball/[0-9a-f]{40}$")
        tm = make_manager([{"name": "hdlparse", "kind": "python", "version_spec": ">=1.0.4",
                            "packages": {"pip": "hdlparse"}, "sources": hdlparse.sources}],
                           responses={("py", "-m", "pip", "--version"): Result(0, "pip 25"),
                                      ("py", "-c"): Result(0, "{}")},
                           config_data={"python": "py"})
        [item] = tm.plan_install(["hdlparse"])
        self.assertEqual(item.command[-1], hdlparse.sources["pip"])
        [item] = tm.plan_install(["hdlparse"], version="1.0.4")  # an explicit version means PyPI
        self.assertEqual(item.command[-1], "hdlparse==1.0.4")

    def test_update_never_leaves_supported_range(self):
        tm = make_manager([KICAD_26], system="windows", binaries={"kicad-cli": "k", **WINGET},
                          responses={("k",): Result(0, "9.0.3"), **WINGET_SHOW_10})
        [info] = tm.check_updates(["kicad"])
        self.assertFalse(info.update_available)
        self.assertIn("outside", info.note)

    def test_platform_specific_tools_filtered(self):
        xterm = {"name": "xterm", "executables": ["xterm"], "platforms": ["linux"]}
        ngspice = {"name": "ngspice", "executables": ["ngspice"]}
        on_windows = make_manager([xterm, ngspice], system="windows")
        on_linux = make_manager([xterm, ngspice], system="linux")
        self.assertEqual([t.name for t in on_windows.tools()], ["ngspice"])
        self.assertEqual([t.name for t in on_linux.tools()], ["xterm", "ngspice"])


if __name__ == "__main__":
    unittest.main()
