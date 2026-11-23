"""CI check: read `esim-tm list --json` from stdin and fail unless every tool is ready.

A system tool must also have been found on disk (a path), so this proves the
manager both installed it *and* can locate and version it afterwards.
"""

import json
import sys


def main() -> int:
    rows = json.load(sys.stdin)
    failures = 0
    for row in rows:
        problems = []
        if row["state"] != "ok":
            problems.append(f"state={row['state']}")
        if row["kind"] == "system" and not row["path"]:
            problems.append("no path")
        mark = "FAIL" if problems else "ok  "
        failures += bool(problems)
        print(f"{mark} {row['name']:<12} {row['version'] or '-':<14} {row['path'] or row['source'] or '-'}"
              + (f"   <- {', '.join(problems)}; {row['note']}" if problems else ""))
    print(f"\n{len(rows) - failures}/{len(rows)} tools verified")
    return 1 if failures or not rows else 0


if __name__ == "__main__":
    sys.exit(main())
