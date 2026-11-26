# correction-sop

**A mistake is not closed until its whole class is fixed and a command proves it, forever.**

A tiny ledger for AI agents (and the humans running them) that refuses to close a correction without a class fix and
a proof command that passes right now, then re-runs every proof ever registered on a schedule.

## Why

Agents are good at recognising a mistake and apologising for it. Recognising an error and fixing *that instance*
feels like resolution, and is not: the category is still free to happen again, and it does, often in the same
session.

The pattern this was built from, learned the hard way:

- An agent ran `grep -c API_TOKEN .env`, got `1`, and reported "the token is set". The line existed; the value was
  empty. A whole subsystem looked deployable and could not send a single message.
- Minutes later the same agent repeated a status note from memory that had gone stale hours earlier.

Both instances were corrected. Neither category was. So the six steps below are enforced in code, and the two that
always get skipped (fix the class, prove it) are the ones `close` will not let you skip.

## The six steps

1. **Stop.** Do not restate the claim while the correction is open.
2. **Name it.** What was claimed, what is true.
3. **Cause.** From a fixed taxonomy, so causes can be counted:

   | cause | meaning |
   |---|---|
   | `weak_check` | the check ran but did not prove the claim: presence mistaken for value, exit code for correctness, a count for a match |
   | `stale_source` | quoted a record that was true when written: memory, a changelog, a cached status |
   | `unverified_assumption` | asserted with no check at all |
   | `wrong_authority` | checked something real, but not the thing that decides: the mirror instead of the source |
   | `scope_drift` | answered a different question, or widened the work past what was agreed |
   | `unflagged_guess` | an estimate presented without its label |

4. **Fix the instance.** Correct the artifact, memory or document.
5. **Fix the class.** What makes this whole category impossible or loud? **Required to close.**
6. **Prove it.** A shell command that passes now and fails if the error returns. **Run at close; must pass.**

## Install

Python 3.10+, stdlib only.

```
pip install .            # or put correction_sop/ on your path
```

## Quick example

(`examples/demo.sh` runs exactly this.)

```
$ python3 -m correction_sop open --claim "the API token is configured" \
    --truth "the line exists, the value is empty" --cause weak_check --where app.env --id corr-demo1
opened corr-demo1  cause=weak_check
  STOP: do not repeat the claim while this is open.
  Steps 5 and 6 are still owed. It is NOT closed until you say what stops the whole CLASS
  and give a command that fails if it returns:
    python3 -m correction_sop close corr-demo1 --class-fix "..." --proof "<cmd>"

$ python3 -m correction_sop close corr-demo1 --class-fix "deploy checks call env_is_configured(), never grep -c" \
    --proof "python3 -c 'from correction_sop import env_is_configured as c; raise SystemExit(0 if c(\"app.env\",\"API_TOKEN\") else 1)'"
REFUSED: proof exited 1, so it does not currently pass. A proof is a command that PASSES now and FAILS if the error returns.

# fix the instance (fill in app.env), then the same close succeeds:
closed corr-demo1; the proof passes and `verify` re-runs it from now on.

$ python3 -m correction_sop verify
proofs=1 passing=1 failing=0 seconds=0.1

# weeks later someone blanks the value again:
$ python3 -m correction_sop verify
proofs=1 passing=0 failing=1 seconds=0.1

REGRESSION corr-demo1 exited 1
  was: the API token is configured
  cause: weak_check
  proof: python3 -c 'from correction_sop import env_is_configured as c; raise SystemExit(0 if c("app.env","API_TOKEN") else 1)'
$ echo $?
1

$ python3 -m correction_sop stats
corrections by cause, most frequent first:
    1  weak_check
       The check ran but did not prove the claim. Presence mistaken for value, exit code mistaken for correctness, a count mistaken for a match.

total=1 open=0 closed=1
```

## Commands

| command | does |
|---|---|
| `open --claim --truth --cause [--where] [--noticed-by agent\|user\|monitor\|gate] [--id]` | steps 1-3 |
| `close ID --class-fix TEXT --proof CMD [--instance-fix TEXT] [--timeout S]` | steps 4-6; refuses (exit 2) without a class fix or proof, refuses (exit 3) if the proof fails now |
| `list [--open]` | every correction; open ones still owe a class fix |
| `verify [--timeout S] [--budget S]` | re-run every proof; exit 1 on any regression |
| `reproof ID --proof CMD` | the proof's target moved: swap it; the new one must pass now |
| `stats` | causes by frequency: which category to attack next |
| `causes` | print the taxonomy |

Put `verify` on a timer (cron, systemd, CI). It needs no model: the judgment of *what* went wrong is worth a model
once; catching its return is worth nothing per run.

## Guards (importable class fixes)

```python
from correction_sop import env_value, env_is_configured, require_fresh

env_value("app.env", "API_TOKEN")          # the VALUE, or None when absent OR empty
env_is_configured("app.env", "API_TOKEN")  # True only for a real, non-placeholder value
require_fresh("the queue is empty", "./check_queue.sh")   # raises StaleClaim unless the command passes now
```

`env_is_configured` rejects empty values, `changeme`, `TODO`, `<set me>`, `${...}`, `your_...`, `xxx-...`, and values
made only of `x`/`*`. It matches the **whole value or a leading marker, never a substring**: a real identifier such
as `svc-ab12xxxx34cd` contains "xxxx" and is not a placeholder. (The first version used substring matching and its
own regression test caught it calling a live value fake. Loose matching in a guard is how a guard starts lying.)

`require_fresh` exists because a blocker recalled from memory is a claim with a timestamp, never a fact: re-prove it
against live state at the moment you repeat it.

## API

```python
from correction_sop import Store, Refused

s = Store("state/corrections.jsonl")
row = s.open("deployed", "build failed", "unverified_assumption")
try:
    s.close(row["id"], class_fix="", proof="true")
except Refused as e:
    print(e.code, e)                       # 2 REFUSED: a class fix is mandatory...
s.close(row["id"], "deploy script checks the build status", "./check_build.sh")
res = s.verify(timeout=60, budget=600)    # res.ok, res.failing [(row, code, output)], res.unrun
```

## Config

- Store: `--store`, or `$CORRECTION_STORE`, default `./state/corrections.jsonl` (JSON lines, one row per correction).
- Proof working directory: `$CORRECTION_CWD`, default the current directory.
- Per-proof timeout `--timeout` (default 120 s); overall `--budget` for `verify` stops *starting* proofs after N
  seconds and reports the rest as `unrun_over_budget`, so a monitor finishes inside its window.

## How it works

Each proof runs with `shell=True` in its own process group. On timeout the whole group is killed, not just the shell:
otherwise a grandchild keeps the output pipe open and the verify run waits forever (a monitor that silently stopped
is worse than none). A timed-out proof exits 124 and counts as a regression.

## Limits

- Proofs are arbitrary shell commands from your own store: treat the store like code, do not accept rows from
  untrusted sources.
- The process-group kill is POSIX; on Windows only the direct child is killed.
- It cannot judge whether a class fix is *good*, only that one was stated and a passing proof exists. A proof of
  `true` will pass; review proofs like tests.

## Licence

MIT
