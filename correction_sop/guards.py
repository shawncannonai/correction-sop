"""Class-fix guards: small functions that make a known category of wrong claim hard to repeat.

Each one is the step-5 answer to a real failure. Import them where the claim is made, so the next caller cannot make
the same mistake by accident.
"""
from __future__ import annotations

import re
from pathlib import Path

from .core import DEFAULT_TIMEOUT, run_proof

PLACEHOLDER_WHOLE = {"changeme", "change_me", "todo", "tbd", "none", "null", "placeholder", "<set>", "unset",
                     "dummy", "example", "replaceme", "fixme", "..."}
PLACEHOLDER_PREFIX = ("your_", "your-", "<", "${", "xxx-", "xxx_", "replace_", "replace-", "insert_", "insert-")


def env_value(env_path: str | Path, key: str) -> str | None:
    """An env file key's VALUE, or None when the key is absent OR empty.

    Class fix for weak_check: `grep -c KEY .env` returns 1 for `KEY=` with nothing after it, and "the line exists"
    gets reported as "it is configured". Presence is not value. Ask for the value."""
    p = Path(env_path)
    if not p.exists():
        return None
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        m = re.match(rf"^\s*(?:export\s+)?{re.escape(key)}\s*=\s*(.*)$", line)
        if m:
            v = m.group(1).strip()
            if v[:1] not in "\"'":
                v = re.sub(r"\s+#.*$", "", v)              # trailing comment on an unquoted value
            v = v.strip().strip('"').strip("'").strip()
            return v or None
    return None


def is_placeholder(value: str | None) -> bool:
    """True for an empty or stand-in value.

    Matches the WHOLE value or a LEADING marker, never a bare substring: a real identifier can contain "xxxx" in the
    middle of otherwise valid characters, and a guard that calls a live value a placeholder is a guard that lies."""
    if not value:
        return True
    low = value.strip().lower()
    if low in PLACEHOLDER_WHOLE or low.startswith(PLACEHOLDER_PREFIX):
        return True
    return set(low) <= {"x", "*", "-", "_", "."}       # only x's / stars / punctuation: a stand-in


def env_is_configured(env_path: str | Path, key: str) -> bool:
    """True only when the key exists AND carries a real, non-placeholder value."""
    return not is_placeholder(env_value(env_path, key))


class StaleClaim(AssertionError):
    pass


def require_fresh(claim: str, verify_cmd: str, timeout: float = DEFAULT_TIMEOUT) -> None:
    """Raise StaleClaim unless `verify_cmd` passes right now.

    Class fix for stale_source: a blocker or status recalled from memory is a claim with a timestamp, never a fact.
    Anything repeated to a user or written into a document is re-proved against live state at the moment of
    repeating it."""
    code, out = run_proof(verify_cmd, timeout)
    if code != 0:
        raise StaleClaim(f"stale claim refused: {claim!r}\n  re-verify command failed (exit {code}): {verify_cmd}\n"
                         f"  {out.strip()[:300]}")
