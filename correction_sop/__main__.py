"""CLI: python3 -m correction_sop open|close|list|verify|stats|reproof|causes"""
from __future__ import annotations

import argparse
import sys

from .core import CAUSES, NOTICED_BY, Refused, Store, default_store


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="correction-sop",
                                 description="A mistake is not closed until its class is fixed and a command proves it.")
    ap.add_argument("--store", help="corrections file (default: $CORRECTION_STORE or ./state/corrections.jsonl)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    o = sub.add_parser("open", help="steps 1-3: stop, name it, cause")
    o.add_argument("--claim", required=True, help="what was said")
    o.add_argument("--truth", required=True, help="what is actually true")
    o.add_argument("--cause", required=True, help=f"one of: {', '.join(CAUSES)}")
    o.add_argument("--where", default="", help="file, system or document affected")
    o.add_argument("--noticed-by", default="agent", choices=NOTICED_BY)
    o.add_argument("--id")

    c = sub.add_parser("close", help="steps 4-6: instance fix, class fix, a proof that passes now")
    c.add_argument("id")
    c.add_argument("--class-fix", required=True, help="what stops the whole category")
    c.add_argument("--proof", required=True, help="shell command that passes now and fails if it returns")
    c.add_argument("--instance-fix", default="", help="what was corrected this time")
    c.add_argument("--timeout", type=float, default=120)

    l = sub.add_parser("list")
    l.add_argument("--open", action="store_true")

    r = sub.add_parser("reproof", help="replace a closed row's proof (its target moved); must pass now")
    r.add_argument("id")
    r.add_argument("--proof", required=True)
    r.add_argument("--timeout", type=float, default=120)

    v = sub.add_parser("verify", help="re-run every proof; exit 1 on any regression (for monitors)")
    v.add_argument("--timeout", type=float, default=120, help="per-proof cap in seconds")
    v.add_argument("--budget", type=float, default=0, help="stop starting proofs after N seconds")

    sub.add_parser("stats", help="which causes recur")
    sub.add_parser("causes", help="print the cause taxonomy")
    a = ap.parse_args(argv)
    store = Store(a.store or default_store())

    try:
        if a.cmd == "open":
            row = store.open(a.claim, a.truth, a.cause, a.where, a.noticed_by, a.id)
            print(f"opened {row['id']}  cause={row['cause']}")
            print("  STOP: do not repeat the claim while this is open.")
            print("  Steps 5 and 6 are still owed. It is NOT closed until you say what stops the whole CLASS")
            print("  and give a command that fails if it returns:")
            print(f'    python3 -m correction_sop close {row["id"]} --class-fix "..." --proof "<cmd>"')
        elif a.cmd == "close":
            store.close(a.id, a.class_fix, a.proof, a.instance_fix, a.timeout)
            print(f"closed {a.id}; the proof passes and `verify` re-runs it from now on.")
        elif a.cmd == "reproof":
            store.reproof(a.id, a.proof, a.timeout)
            print(f"{a.id}: proof replaced and passes now")
        elif a.cmd == "list":
            rows = [x for x in store.load() if not a.open or x["status"] == "open"]
            if not rows:
                print("none")
            for x in rows:
                print(f"{'OPEN  ' if x['status'] == 'open' else 'closed'} {x['id']}  [{x['cause']}]  {x['claim'][:64]}")
                if x["status"] == "open":
                    print("        owes a class fix and a proof command")
        elif a.cmd == "verify":
            res = store.verify(a.timeout, a.budget)
            if not res.total:
                print("no proofs registered yet")
                return 0
            print(f"proofs={res.total} passing={len(res.passing)} failing={len(res.failing)}"
                  + (f" unrun_over_budget={len(res.unrun)}" if res.unrun else "") + f" seconds={res.seconds:.1f}")
            for row, code, out in res.failing:
                print(f"\nREGRESSION {row['id']} exited {code}")
                print(f"  was: {row['claim'][:100]}")
                print(f"  cause: {row['cause']}")
                print(f"  proof: {row['proof']}")
                if out.strip():
                    print(f"  {out.strip()[:300]}")
            return 0 if res.ok else 1
        elif a.cmd == "stats":
            s = store.stats()
            if not s["total"]:
                print("none")
                return 0
            print("corrections by cause, most frequent first:")
            for cause, n in s["by_cause"].items():
                print(f"  {n:>3}  {cause}")
                print(f"       {CAUSES.get(cause, '')}")
            print(f"\ntotal={s['total']} open={s['open']} closed={s['closed']}")
            if s["open"]:
                print("An open correction is one whose CLASS is still unfixed.")
        elif a.cmd == "causes":
            for k, v in CAUSES.items():
                print(f"{k}\n    {v}")
    except Refused as e:
        print(e)
        if e.output.strip():
            print(e.output.strip())
        return e.code
    return 0


if __name__ == "__main__":
    sys.exit(main())
