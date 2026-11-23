"""Test doubles: a scripted command runner and a fake filesystem lookup."""

import tempfile
from pathlib import Path

from esim_tool_manager.actionlog import ActionLog
from esim_tool_manager.config import Config
from esim_tool_manager.detector import Detector
from esim_tool_manager.manager import ToolManager
from esim_tool_manager.platform_info import PlatformInfo
from esim_tool_manager.registry import Registry, Tool
from esim_tool_manager.runner import Result, Runner


class FakeRunner(Runner):
    """Answers commands from a table of {prefix tuple: Result}; records everything."""

    def __init__(self, responses=None, dry_run=False):
        super().__init__(dry_run=dry_run, echo=lambda _msg: None)
        self.responses = dict(responses or {})
        self.mutations = []

    def run(self, cmd, timeout=60, mutating=False):
        cmd = list(cmd)
        self.history.append(cmd)
        if mutating:
            self.mutations.append(cmd)
            if self.dry_run:
                return Result(0)
        best = None
        for prefix, result in self.responses.items():
            if tuple(cmd[: len(prefix)]) == prefix and (best is None or len(prefix) > len(best[0])):
                best = (prefix, result)
        if best:
            result = best[1]
            return result(cmd) if callable(result) else result
        return Result(127, "", f"command not found: {cmd[0]}")


def platform(system="linux", admin=False):
    return PlatformInfo(system, "test", "ubuntu", "25.04", "x86_64", admin, "3.11")


def make_manager(tools, responses=None, binaries=None, system="linux", admin=False,
                 dry_run=False, config_data=None):
    """Build a ToolManager wired to fakes. ``binaries`` maps exe name -> path."""
    home = Path(tempfile.mkdtemp(prefix="esim-tm-test-"))
    config = Config(home)
    if config_data:
        for key, value in config_data.items():
            config.data[key] = value
    binaries = dict(binaries or {})
    which = binaries.get
    runner = FakeRunner(responses, dry_run=dry_run)
    registry = Registry(Tool.from_dict(t) for t in tools)
    detector = Detector(runner, config, system, which=which,
                        isfile=lambda p: p in binaries.values(), glob_fn=lambda _p: [])
    tm = ToolManager(config=config, runner=runner, platform=platform(system, admin),
                     registry=registry, which=which, detector=detector, log=ActionLog(home))
    tm.binaries = binaries  # tests mutate this to simulate a finished install
    return tm
