"""Single place where external commands are executed.

Every subprocess call goes through :class:`Runner`, which gives us three
things for free: a dry-run mode for anything that changes the system, uniform
error handling (missing program, timeout) and an easy seam for tests.
"""

from __future__ import annotations

import shlex
import subprocess
import sys
from dataclasses import dataclass
from typing import Callable, List, Sequence


@dataclass
class Result:
    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def output(self) -> str:
        return (self.stdout or "") + "\n" + (self.stderr or "")


def format_command(cmd: Sequence[str]) -> str:
    if sys.platform.startswith("win"):
        return subprocess.list2cmdline(list(cmd))
    return shlex.join(list(cmd))


class Runner:
    def __init__(self, dry_run: bool = False, echo: Callable[[str], None] = print):
        self.dry_run = dry_run
        self.echo = echo
        self.history: List[List[str]] = []

    def run(self, cmd: Sequence[str], timeout: float = 60, mutating: bool = False) -> Result:
        """Run ``cmd``.

        ``mutating=True`` marks commands that change the system (install,
        upgrade). Those are skipped in dry-run mode and stream their output to
        the terminal so the user can follow long installs; read-only queries
        are captured and returned.
        """
        cmd = list(cmd)
        self.history.append(cmd)
        if mutating and self.dry_run:
            self.echo(f"[dry-run] would run: {format_command(cmd)}")
            return Result(0)
        try:
            if mutating:
                self.echo(f"$ {format_command(cmd)}")
                proc = subprocess.run(cmd, timeout=timeout)
                return Result(proc.returncode)
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                stdin=subprocess.DEVNULL,
            )
            return Result(proc.returncode, proc.stdout or "", proc.stderr or "")
        except FileNotFoundError:
            return Result(127, "", f"command not found: {cmd[0]}")
        except subprocess.TimeoutExpired:
            return Result(124, "", f"timed out after {timeout}s: {format_command(cmd)}")
        except OSError as exc:
            return Result(126, "", f"cannot run {cmd[0]}: {exc}")
