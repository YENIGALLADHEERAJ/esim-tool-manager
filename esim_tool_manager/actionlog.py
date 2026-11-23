"""Action log: a human-readable log file plus a machine-readable history.

* ``logs/tool-manager.log`` - rotating text log with debug details.
* ``logs/history.jsonl``    - one JSON object per action (install, update,
  config change, ...) that the ``log`` command prints back.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import List, Optional

LOGGER_NAME = "esim_tool_manager"


class ActionLog:
    def __init__(self, home: Path):
        self.dir = Path(home) / "logs"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.history = self.dir / "history.jsonl"
        self.logger = logging.getLogger(LOGGER_NAME)
        self.logger.setLevel(logging.DEBUG)
        log_file = str(self.dir / "tool-manager.log")
        if not any(getattr(h, "baseFilename", None) == log_file for h in self.logger.handlers):
            handler = RotatingFileHandler(log_file, maxBytes=512_000, backupCount=3, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            self.logger.addHandler(handler)

    def record(self, action: str, tool: Optional[str], status: str, detail: str = "") -> None:
        entry = {
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "action": action,
            "tool": tool,
            "status": status,
            "detail": detail,
        }
        with self.history.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        level = logging.ERROR if status == "failed" else logging.INFO
        self.logger.log(level, "%s %s: %s %s", action, tool or "-", status, detail)

    def debug(self, message: str, *args) -> None:
        self.logger.debug(message, *args)

    def tail(self, count: int = 20) -> List[dict]:
        if not self.history.exists():
            return []
        lines = self.history.read_text(encoding="utf-8").splitlines()[-count:]
        entries = []
        for line in lines:
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return entries
