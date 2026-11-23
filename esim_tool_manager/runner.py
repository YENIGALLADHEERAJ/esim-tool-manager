"""Single place where external commands are executed.

Every subprocess call goes through :class:`Runner`, which gives us:

* a dry-run mode for anything that changes the system,
* uniform error handling (missing program, timeout, permission),
* live streaming of long installs to the terminal *or* the GUI, while keeping
  the last lines so a failure can be explained and logged,
* an easy seam for tests.
"""

from __future__ import annotations

import collections
import shlex
import subprocess
import sys
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence

TAIL_LINES = 15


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
    def __init__(
        self,
        dry_run: bool = False,
        echo: Callable[[str], None] = print,
        on_output: Optional[Callable[[str], None]] = None,
    ):
        """``echo`` receives status messages; ``on_output`` receives each line a
        mutating command prints (defaults to ``echo``)."""
        self.dry_run = dry_run
        self.echo = echo
        self.on_output = on_output
        self.history: List[List[str]] = []

    def run(self, cmd: Sequence[str], timeout: float = 60, mutating: bool = False) -> Result:
        """Run ``cmd``.

        ``mutating=True`` marks commands that change the system (install,
        upgrade). Those are skipped in dry-run mode and their output is
        streamed line by line; read-only queries are captured and returned.
        """
        cmd = list(cmd)
        self.history.append(cmd)
        if mutating and self.dry_run:
            self.echo(f"[dry-run] would run: {format_command(cmd)}")
            return Result(0)
        try:
            if mutating:
                self.echo(f"$ {format_command(cmd)}")
                return self._stream(cmd, timeout)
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

    def _stream(self, cmd: List[str], timeout: float) -> Result:
        """Run a long command, forwarding output live and keeping its tail.

        stdin is inherited so ``sudo`` can still ask for a password (it reads
        from the terminal, not from our pipe).
        """
        sink = self.on_output or self.echo
        tail: collections.deque = collections.deque(maxlen=TAIL_LINES)
        # Bytes, not text mode: text mode's universal newlines would turn every
        # "\r" progress-bar redraw into a separate line.
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            assert proc.stdout is not None
            with proc.stdout:
                for raw in proc.stdout:
                    text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    # Progress bars redraw with "\r"; only the final state matters.
                    line = text.rsplit("\r", 1)[-1].rstrip()
                    if line:
                        sink(line)
                        tail.append(line)
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            raise
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        detail = "\n".join(tail) if proc.returncode else ""
        return Result(proc.returncode, "", detail)
