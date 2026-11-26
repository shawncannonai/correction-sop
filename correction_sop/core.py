"""The Correction SOP, implemented rather than described.

Recognising an error and fixing THAT instance feels like resolution and is not. The category is still free to happen
again. So a correction moves through six steps, and the store REFUSES to close one without the last two:

    1. STOP.          Do not restate the claim while the correction is open.
    2. NAME IT.       What was claimed, what is true, what the gap was.
    3. CAUSE.         From a fixed taxonomy, so causes can be counted.
    4. FIX INSTANCE.  Correct the artifact, memory or document.
    5. FIX THE CLASS. What makes this whole category impossible or loud?
    6. PROVE IT.      A shell command that passes now and fails if the error ever comes back.

`verify` re-runs every proof ever registered, so "we already got this wrong once" is checked on a schedule with no
model in the loop.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# A fixed taxonomy: a free-text cause cannot be counted, and a cause you cannot count you cannot prioritise.
CAUSES = {
    "weak_check": "The check ran but did not prove the claim. Presence mistaken for value, exit code mistaken "
                  "for correctness, a count mistaken for a match.",
    "stale_source": "Quoted a record that was true when written. Memory, a changelog, a cached status, a blocker "
                    "nobody re-read.",
    "unverified_assumption": "Asserted with no check at all, from plausibility or from training priors.",
    "wrong_authority": "Checked something real, but not the thing that decides. The mirror instead of the source.",
    "scope_drift": "Answered a question that was not the one asked, or widened the work past what was agreed.",
    "unflagged_guess": "An estimate presented without its label, so a reader could not tell it from a measurement.",
}
NOTICED_BY = ("agent", "user", "monitor", "gate")
DEFAULT_TIMEOUT = 120.0


class Refused(Exception):
    """A step the SOP does not allow. `code` is the CLI exit code."""

    def __init__(self, msg: str, code: int = 2, output: str = ""):
        super().__init__(msg)
        self.code = code
        self.output = output


def default_store() -> Path:
    return Path(os.environ.get("CORRECTION_STORE") or Path("state") / "corrections.jsonl")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------ running a proof
def run_proof(cmd: str, timeout: float = DEFAULT_TIMEOUT, cwd: str | os.PathLike | None = None) -> tuple[int, str]:
    """(exit code, last 800 chars of output). 124 = timed out, 125 = could not start.

    The proof runs in its own process group. On timeout the WHOLE group is killed: killing only the shell leaves
    grandchildren holding the pipe, and communicate() then waits for them forever (a verify run that never ends is
    a monitor that silently stopped)."""
    posix = os.name == "posix"
    try:
        p = subprocess.Popen(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace", cwd=cwd or os.environ.get("CORRECTION_CWD") or None,
                             start_new_session=posix,
                             creationflags=0 if posix else getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    except Exception as e:  # noqa: BLE001
        return 125, f"{type(e).__name__}: {e}"
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, (out or "")[-800:]
    except subprocess.TimeoutExpired:
        kill_tree(p)
        try:
            p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        return 124, f"timed out after {timeout:g}s"


def kill_tree(p: subprocess.Popen) -> None:
    if os.name == "posix":
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        p.kill()
    except OSError:
        pass


# ------------------------------------------------------------------ the store
@dataclass
class Store:
    path: Path = field(default_factory=default_store)

    def __post_init__(self):
        self.path = Path(self.path)

    def load(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    def save(self, rows: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self, cid: str) -> dict:
        row = next((r for r in self.load() if r["id"] == cid), None)
        if row is None:
            raise Refused(f"no such correction {cid!r}", 1)
        return row

    def _update(self, cid: str, **changes) -> dict:
        rows = self.load()
        row = next((r for r in rows if r["id"] == cid), None)
        if row is None:
            raise Refused(f"no such correction {cid!r}", 1)
        row.update(changes)
        self.save(rows)
        return row

    # -------------------------------------------------------------- steps 1-3
    def open(self, claim: str, truth: str, cause: str, where: str = "", noticed_by: str = "agent",
             cid: str | None = None) -> dict:
        if cause not in CAUSES:
            raise Refused(f"unknown cause {cause!r}. one of: {', '.join(CAUSES)}")
        if not claim.strip() or not truth.strip():
            raise Refused("name it: both --claim (what was said) and --truth (what is true) are required")
        if noticed_by not in NOTICED_BY:
            raise Refused(f"noticed_by must be one of {NOTICED_BY}")
        cid = cid or f"corr-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:4]}"
        rows = self.load()
        if any(r["id"] == cid for r in rows):
            raise Refused(f"{cid} already exists", 1)
        row = {"id": cid, "opened": now_iso(), "status": "open", "claim": claim, "truth": truth, "cause": cause,
               "where": where, "noticed_by": noticed_by, "instance_fix": None, "class_fix": None, "proof": None,
               "closed": None}
        rows.append(row)
        self.save(rows)
        return row

    # -------------------------------------------------------------- steps 4-6
    def close(self, cid: str, class_fix: str, proof: str, instance_fix: str = "",
              timeout: float = DEFAULT_TIMEOUT) -> dict:
        """Refuses without a class fix, and refuses unless the proof command passes RIGHT NOW."""
        row = self.get(cid)
        if row["status"] == "closed":
            raise Refused(f"{cid} is already closed; use reproof to replace its proof", 1)
        if not (class_fix or "").strip():
            raise Refused("REFUSED: a class fix is mandatory. Fixing the instance is step 4, not step 5. "
                          "What stops the whole category?", 2)
        if not (proof or "").strip():
            raise Refused("REFUSED: a proof command is mandatory: one that passes now and fails if the error returns.", 2)
        code, out = run_proof(proof, timeout)
        if code != 0:
            raise Refused(f"REFUSED: proof exited {code}, so it does not currently pass. A proof is a command that "
                          "PASSES now and FAILS if the error returns.", 3, out)
        return self._update(cid, status="closed", class_fix=class_fix, proof=proof,
                            instance_fix=instance_fix or row.get("instance_fix"), closed=now_iso())

    def reproof(self, cid: str, proof: str, timeout: float = DEFAULT_TIMEOUT) -> dict:
        """Replace a closed row's proof when its target moved. The new proof must pass now, like close."""
        row = self.get(cid)
        if row["status"] != "closed":
            raise Refused(f"{cid} is open; close it first", 1)
        code, out = run_proof(proof, timeout)
        if code != 0:
            raise Refused(f"REFUSED: new proof exited {code}", 3, out)
        return self._update(cid, proof=proof, proof_prev=row.get("proof"), reproofed=now_iso())

    # -------------------------------------------------------------- monitor
    def verify(self, timeout: float = DEFAULT_TIMEOUT, budget: float = 0) -> "VerifyResult":
        """Re-run every registered proof. budget > 0: stop STARTING proofs after that many seconds (the rest are
        reported as unrun, so a monitor finishes inside its window and the next run starts over)."""
        rows = [r for r in self.load() if r["status"] == "closed" and r.get("proof")]
        res = VerifyResult(total=len(rows))
        t0 = time.monotonic()
        for r in rows:
            if budget and time.monotonic() - t0 > budget:
                res.unrun.append(r)
                continue
            code, out = run_proof(r["proof"], timeout)
            if code != 0:
                res.failing.append((r, code, out))
            else:
                res.passing.append(r)
        res.seconds = time.monotonic() - t0
        return res

    def stats(self) -> dict:
        rows = self.load()
        counts: dict[str, int] = {}
        for r in rows:
            counts[r["cause"]] = counts.get(r["cause"], 0) + 1
        openn = sum(1 for r in rows if r["status"] == "open")
        return {"by_cause": dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))),
                "total": len(rows), "open": openn, "closed": len(rows) - openn}


@dataclass
class VerifyResult:
    total: int = 0
    passing: list = field(default_factory=list)
    failing: list = field(default_factory=list)       # (row, exit code, output)
    unrun: list = field(default_factory=list)
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.failing
