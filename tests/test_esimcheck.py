"""eSim installation checks, against layouts built exactly as eSim's installers write them."""

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from esim_tool_manager import cli, esimcheck
from esim_tool_manager.actionlog import ActionLog
from esim_tool_manager.config import Config
from esim_tool_manager.manager import ToolManager

from helpers import FakeRunner, platform

# Verbatim from FOSSEE/eSim master, Ubuntu/install-eSim.sh createConfigFile().
ESIM_26_CONFIG = """[eSim]
eSim_HOME = {home}
LICENSE = %(eSim_HOME)s/LICENSE
KicadLib = %(eSim_HOME)s/library/kicadLibrary
IMAGES = %(eSim_HOME)s/images
VERSION = %(eSim_HOME)s/VERSION
MODELICA_MAP_JSON = %(eSim_HOME)s/library/ngspicetoModelica/Mapping.json
"""
# eSim 2.5 (installers branch, install-eSim-25.04.sh) points KicadLib at the tarball.
ESIM_25_CONFIG = ESIM_26_CONFIG.replace("library/kicadLibrary\n", "library/kicadLibrary.tar.xz\n")
# Verbatim from nghdl/install-nghdl.sh createConfigFile().
NGHDL_CONFIG = """[NGHDL]
NGHDL_HOME = {nghdl}
DIGITAL_MODEL = %(NGHDL_HOME)s/src/xspice/icm
RELEASE = %(NGHDL_HOME)s/release
[SRC]
SRC_HOME = {src}
LICENSE = %(SRC_HOME)s/LICENSE

[COSIM]
IVERILOG = {nghdl}/iverilog/bin/iverilog
VVP = {nghdl}/iverilog/bin/vvp
IVERILOG_LIB = {nghdl}/iverilog/lib
"""


def touch(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make_install(user: Path, version="2.6", nghdl=True, workspace=True) -> Path:
    """Lay out an eSim install + per-user config the way the real installers do."""
    esim = user / "eSim"
    touch(esim / "VERSION", version + "\n")
    touch(esim / "LICENSE")
    (esim / "images").mkdir(parents=True)
    (esim / "src").mkdir()
    touch(esim / "library" / "ngspicetoModelica" / "Mapping.json", "{}")
    if version.startswith("2.5"):
        touch(esim / "library" / "kicadLibrary.tar.xz")
        config = ESIM_25_CONFIG
    else:
        (esim / "library" / "kicadLibrary").mkdir(parents=True)
        config = ESIM_26_CONFIG
    touch(user / ".esim" / "config.ini", config.format(home=esim.as_posix()))
    if workspace:
        ws = user / "eSim-Workspace"
        ws.mkdir()
        touch(user / ".esim" / "workspace.txt", f"2 {ws.as_posix()}")
    if nghdl:
        ng = user / "nghdl-simulator"
        for sub in ("src/xspice/icm", "release", "iverilog/lib"):
            (ng / sub).mkdir(parents=True)
        touch(ng / "iverilog" / "bin" / "iverilog")
        touch(ng / "iverilog" / "bin" / "vvp")
        touch(user / ".nghdl" / "config.ini",
              NGHDL_CONFIG.format(nghdl=ng.as_posix(), src=(esim / "nghdl").as_posix()))
        (esim / "nghdl").mkdir()
    return esim


def statuses(install):
    return {(c.area, c.name): c.status for c in install.checks}


class InspectTests(unittest.TestCase):
    def setUp(self):
        self.user = Path(tempfile.mkdtemp(prefix="esim-user-"))
        self.addCleanup(shutil.rmtree, self.user, True)

    def test_not_installed(self):
        install = esimcheck.inspect(self.user)
        self.assertFalse(install.installed)
        self.assertTrue(install.ok)  # a warning, not a failure: tools come first
        self.assertEqual(statuses(install), {("eSim", "config.ini"): "warn"})

    def test_healthy_26_install(self):
        esim = make_install(self.user, "2.6")
        install = esimcheck.inspect(self.user)
        self.assertTrue(install.installed)
        self.assertEqual(install.version, "2.6")
        self.assertEqual(Path(install.home), esim)
        self.assertEqual(install.problems(), [])
        found = statuses(install)
        for key in ("eSim_HOME", "VERSION", "KicadLib", "LICENSE", "IMAGES", "MODELICA_MAP_JSON"):
            self.assertEqual(found[("eSim", key)], "ok", key)
        for key in ("NGHDL_HOME", "DIGITAL_MODEL", "RELEASE", "SRC_HOME", "IVERILOG", "VVP"):
            self.assertEqual(found[("NGHDL", key)], "ok", key)
        self.assertEqual(found[("workspace", "folder")], "ok")

    def test_25_layout_with_kicad_tarball(self):
        make_install(self.user, "2.5")
        install = esimcheck.inspect(self.user)
        self.assertEqual(install.version, "2.5")
        self.assertEqual(statuses(install)[("eSim", "KicadLib")], "ok")

    def test_moved_esim_folder_fails(self):
        esim = make_install(self.user)
        shutil.rmtree(esim)
        install = esimcheck.inspect(self.user)
        self.assertFalse(install.ok)
        self.assertEqual(statuses(install)[("eSim", "eSim_HOME")], "fail")

    def test_missing_kicad_library_fails_missing_images_warns(self):
        esim = make_install(self.user)
        shutil.rmtree(esim / "library" / "kicadLibrary")
        shutil.rmtree(esim / "images")
        found = statuses(esimcheck.inspect(self.user))
        self.assertEqual(found[("eSim", "KicadLib")], "fail")
        self.assertEqual(found[("eSim", "IMAGES")], "warn")

    def test_workspace_problems(self):
        make_install(self.user)
        touch(self.user / ".esim" / "workspace.txt", "garbage")
        self.assertEqual(statuses(esimcheck.inspect(self.user))[("workspace", "workspace.txt")], "warn")
        touch(self.user / ".esim" / "workspace.txt", f"2 {(self.user / 'gone').as_posix()}")
        self.assertEqual(statuses(esimcheck.inspect(self.user))[("workspace", "folder")], "warn")
        (self.user / ".esim" / "workspace.txt").unlink()
        self.assertEqual(statuses(esimcheck.inspect(self.user))[("workspace", "workspace.txt")], "info")

    def test_broken_cosim_fails(self):
        make_install(self.user)
        (self.user / "nghdl-simulator" / "iverilog" / "bin" / "vvp").unlink()
        install = esimcheck.inspect(self.user)
        self.assertEqual(statuses(install)[("NGHDL", "VVP")], "fail")
        self.assertIn("d_cosim", next(c.detail for c in install.checks if c.name == "VVP"))

    def test_esim_virtualenv_is_found(self):
        make_install(self.user)
        self.assertIsNone(esimcheck.inspect(self.user).python)
        python = self.user / ".esim" / "env" / "bin" / "python3"
        touch(python)
        install = esimcheck.inspect(self.user)
        self.assertEqual(install.python, str(python))
        self.assertEqual(statuses(install)[("eSim", "virtualenv")], "ok")

    def test_empty_virtualenv_fails(self):
        make_install(self.user)
        (self.user / ".esim" / "env").mkdir()
        self.assertEqual(statuses(esimcheck.inspect(self.user))[("eSim", "virtualenv")], "fail")

    def test_without_nghdl_is_only_info(self):
        make_install(self.user, nghdl=False)
        install = esimcheck.inspect(self.user)
        self.assertEqual(statuses(install)[("NGHDL", "config.ini")], "info")
        self.assertTrue(install.ok)

    def test_corrupt_config(self):
        touch(self.user / ".esim" / "config.ini", "this is not ini")
        install = esimcheck.inspect(self.user)
        self.assertFalse(install.ok)

    def test_profile_for_version(self):
        names = ["esim-2.5", "esim-2.6"]
        self.assertEqual(esimcheck.profile_for_version("2.6", names), "esim-2.6")
        self.assertEqual(esimcheck.profile_for_version("2.5.1", names), "esim-2.5")
        self.assertIsNone(esimcheck.profile_for_version("3.0", names))
        self.assertIsNone(esimcheck.profile_for_version("?", names))
        self.assertIsNone(esimcheck.profile_for_version(None, names))


class AutoProfileTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="esim-auto-"))
        self.user = self.root / "user"
        self.user.mkdir()

    def tearDown(self):
        self.tm.log.close()
        shutil.rmtree(self.root, True)

    def manager(self, profile="auto"):
        config = Config(self.root / "tm")
        config.data["profile"] = profile
        self.tm = ToolManager(config=config, runner=FakeRunner(), platform=platform(),
                              which=lambda _n: None, log=ActionLog(config.home), user_home=self.user)
        return self.tm

    def test_auto_picks_installed_version(self):
        make_install(self.user, "2.6")
        tm = self.manager()
        self.assertEqual(tm.registry.profile.name, "esim-2.6")
        self.assertIn("installed eSim 2.6", tm.profile_source)

    def test_auto_without_esim_uses_default(self):
        tm = self.manager()
        self.assertEqual(tm.registry.profile.name, "esim-2.5")
        self.assertIn("not installed", tm.profile_source)

    def test_explicit_profile_mismatch_is_flagged(self):
        make_install(self.user, "2.6")
        tm = self.manager("esim-2.5")
        self.assertEqual(tm.profile_source, "")
        check = next(c for c in tm.esim_report().checks if c.area == "profile")
        self.assertEqual(check.status, "warn")
        self.assertEqual(check.fix, "esim-tm config set profile auto")

    def test_python_packages_checked_in_esim_virtualenv(self):
        """Found on a real eSim 2.6 install: its pip packages live in ~/.esim/env."""
        make_install(self.user, "2.6")
        venv = self.user / ".esim" / "env" / "bin" / "python3"
        touch(venv)
        tm = self.manager()
        self.assertEqual(tm.package_python(), str(venv))
        self.assertEqual(tm.package_manager("pip").python, str(venv))
        tm.config.data["python"] = "/opt/other/python"  # an explicit setting still wins
        self.assertEqual(tm.package_python(), "/opt/other/python")

    def test_pipx_venv_uses_the_system_python(self):
        """pipx runs the tool in an empty private venv; eSim's packages are in the system Python."""
        from esim_tool_manager import manager as mgr

        pipx_prefix = str(self.user / ".local" / "share" / "pipx" / "venvs" / "esim-tool-manager")
        plain_venv = str(self.user / "myproject" / ".venv")
        system_python = str(self.user / "usr" / "bin" / "python3")
        touch(Path(system_python))
        with mock.patch.object(sys, "prefix", pipx_prefix), \
                mock.patch.object(sys, "base_prefix", "/usr"), \
                mock.patch.object(sys, "_base_executable", system_python, create=True):
            self.assertTrue(mgr.in_pipx_venv())
            self.assertEqual(self.manager().package_python(), system_python)
            make_install(self.user, "2.6")
            touch(self.user / ".esim" / "env" / "bin" / "python3")
            self.assertTrue(self.manager().package_python().endswith("python3"))  # eSim's venv wins
            self.assertIn(".esim", self.manager().package_python())
        with mock.patch.object(sys, "prefix", plain_venv), mock.patch.object(sys, "base_prefix", "/usr"):
            self.assertFalse(mgr.in_pipx_venv())  # a user's own venv is left alone
        with mock.patch.object(sys, "prefix", "/usr"), mock.patch.object(sys, "base_prefix", "/usr"):
            self.assertFalse(mgr.in_pipx_venv())

    def test_cli_esim_json(self):
        make_install(self.user, "2.6")
        tm = self.manager()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["esim", "--json"], manager=tm)
        data = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual((data["installed"], data["version"]), (True, "2.6"))
        shutil.rmtree(self.user / "eSim")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["esim"], manager=tm), 1)


if __name__ == "__main__":
    unittest.main()
