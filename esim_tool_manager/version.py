"""Version parsing and version-spec matching.

The tool manager deals with versions reported by very different programs
("ngspice-42", "8.0.4", "1:6.0.11+dfsg-1", "Verilator 5.020 2024-01-01"), so it
uses a small, forgiving parser instead of a strict PEP 440 implementation.

Supported spec syntax (comma separated clauses, all must hold):
    ">=6.0"        "<9"          ">=6,<9"       "==8.0.4"
    "8.0.4"  (same as ==)        "==8.*"  (prefix match)   "!=7.0.1"
    ""  or  "*"  (any version)
"""

from __future__ import annotations

import operator
import re
from typing import List, Optional, Tuple

Version = Tuple[int, ...]

_NUMBER_RUN = re.compile(r"\d+(?:\.\d+)*")
_CLAUSE = re.compile(r"^(>=|<=|==|!=|>|<)?\s*([0-9][0-9.]*(?:\.\*)?)$")
_OPS = {
    ">=": operator.ge,
    "<=": operator.le,
    ">": operator.gt,
    "<": operator.lt,
    "==": operator.eq,
    "!=": operator.ne,
}


def parse_version(text: Optional[str]) -> Optional[Version]:
    """Extract the first dotted number from ``text`` as a tuple of ints.

    A Debian epoch prefix such as ``1:`` is dropped, so ``"1:8.0.4+dfsg-1"``
    parses as ``(8, 0, 4)``. Returns ``None`` when no number is present.
    """
    if text is None:
        return None
    text = re.sub(r"^\s*\d+:", "", str(text))
    match = _NUMBER_RUN.search(text)
    if not match:
        return None
    return tuple(int(part) for part in match.group(0).split("."))


def _pad(a: Version, b: Version) -> Tuple[Version, Version]:
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)), b + (0,) * (width - len(b))


def compare(a: str, b: str) -> int:
    """Return -1, 0 or 1 like the classic ``cmp`` for two version strings."""
    va, vb = parse_version(a), parse_version(b)
    if va is None or vb is None:
        raise ValueError(f"cannot compare versions {a!r} and {b!r}")
    va, vb = _pad(va, vb)
    return (va > vb) - (va < vb)


def _parse_clause(clause: str) -> Tuple[str, str]:
    """Split one clause into (operator, target); a bare version means ``==``."""
    match = _CLAUSE.match(clause)
    if not match:
        raise ValueError(f"invalid version clause {clause!r}")
    op, target = match.group(1) or "==", match.group(2)
    if target.endswith(".*") and op not in ("==", "!="):
        raise ValueError(f"wildcard only allowed with == or != in {clause!r}")
    return op, target


def _clauses(spec: Optional[str]) -> List[Tuple[str, str]]:
    """Parsed clauses of ``spec``; raises ``ValueError`` on any invalid one."""
    if not spec or spec.strip() in ("", "*"):
        return []
    return [_parse_clause(c.strip()) for c in spec.split(",") if c.strip()]


def _version(text: str) -> Version:
    parsed = parse_version(text)
    if parsed is None:  # unreachable for text that matched _CLAUSE
        raise ValueError(f"not a version: {text!r}")
    return parsed


def validate_spec(spec: Optional[str]) -> None:
    """Raise ``ValueError`` if ``spec`` is not a valid version spec."""
    _clauses(spec)


def to_pip_spec(spec: Optional[str]) -> str:
    """Render a spec in pip's requirement syntax (bare versions become ``==``)."""
    return ",".join(op + target for op, target in _clauses(spec))


def has_upper_bound(spec: Optional[str]) -> bool:
    """True when ``spec`` rules out newer versions (``<``, ``<=``, ``==``)."""
    return any(op in ("<", "<=", "==") for op, _ in _clauses(spec))


def satisfies(version: Optional[str], spec: Optional[str]) -> bool:
    """True when ``version`` meets every clause of ``spec``."""
    clauses = _clauses(spec)  # validate even when the version is unknown
    current = parse_version(version)
    if current is None:
        return False
    for op, target in clauses:
        if target.endswith(".*"):
            prefix = _version(target[:-2])
            padded = (current + (0,) * len(prefix))[: len(prefix)]
            if (padded == prefix) != (op == "=="):
                return False
            continue
        left, right = _pad(current, _version(target))
        if not _OPS[op](left, right):
            return False
    return True
