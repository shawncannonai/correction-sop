import contextlib
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from correction_sop import CAUSES, Refused, Store, run_proof
from correction_sop.__main__ import main

PY = sys.executable
OK = f'"{PY}" -c "raise SystemExit(0)"'
FAIL = f'"{PY}" -c "raise SystemExit(3)"'

POSIX = os.name == "posix"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.store = Store(self.dir / "state" / "corrections.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def opened(self, **kw):
        args = dict(claim="the key is set", truth="the line exists but the value is empty", cause="weak_check")
        args.update(kw)
        return self.store.open(**args)


class OpenRules(Base):
    def test_open_writes_row(self):
        row = self.opened(where=".env")
        self.assertEqual(row["status"], "open")
        self.assertTrue(row["id"].startswith("corr-"))
        self.assertEqual(self.store.get(row["id"])["where"], ".env")

    def test_unknown_cause_refused(self):
        with self.assertRaises(Refused) as cm:
            self.opened(cause="bad_luck")
        self.assertIn("weak_check", str(cm.exception))
        self.assertEqual(self.store.load(), [])

    def test_name_it_requires_claim_and_truth(self):
        with self.assertRaises(Refused):
            self.opened(truth="  ")

    def test_duplicate_id_refused(self):
        self.opened(cid="corr-x")
        with self.assertRaises(Refused):
            self.opened(cid="corr-x")

    def test_taxonomy_is_fixed(self):
        self.assertEqual(set(CAUSES), {"weak_check", "stale_source", "unverified_assumption", "wrong_authority",
                                       "scope_drift", "unflagged_guess"})


class CloseRefusals(Base):
    def test_refuses_without_class_fix(self):
        cid = self.opened()["id"]
        for fix in ("", "   "):
            with self.assertRaises(Refused) as cm:
                self.store.close(cid, fix, OK)
            self.assertEqual(cm.exception.code, 2)
        self.assertEqual(self.store.get(cid)["status"], "open")

    def test_refuses_without_proof(self):
        cid = self.opened()["id"]
        with self.assertRaises(Refused) as cm:
            self.store.close(cid, "check the value, not the line", "")
        self.assertEqual(cm.exception.code, 2)

    def test_refuses_proof_that_fails_now(self):
        cid = self.opened()["id"]
        with self.assertRaises(Refused) as cm:
            self.store.close(cid, "check the value", FAIL)
        self.assertEqual(cm.exception.code, 3)
        self.assertIn("exited 3", str(cm.exception))
        self.assertEqual(self.store.get(cid)["status"], "open")

    def test_closes_with_class_fix_and_passing_proof(self):
        cid = self.opened()["id"]
        row = self.store.close(cid, "guard asks for the value", OK, instance_fix="filled the value")
        self.assertEqual(row["status"], "closed")
        self.assertEqual(row["proof"], OK)
        self.assertEqual(self.store.get(cid)["instance_fix"], "filled the value")

    def test_double_close_refused(self):
        cid = self.opened()["id"]
        self.store.close(cid, "fix", OK)
        with self.assertRaises(Refused):
            self.store.close(cid, "fix", OK)

    def test_unknown_id(self):
        with self.assertRaises(Refused) as cm:
            self.store.close("corr-nope", "fix", OK)
        self.assertEqual(cm.exception.code, 1)


class Verify(Base):
    def test_detects_regression(self):
        flag = self.dir / "fixed.flag"
        flag.write_text("1")
        proof = f'"{PY}" -c "import os,sys; sys.exit(0 if os.path.exists(r\'{flag}\') else 1)"'
        a = self.opened()["id"]
        b = self.opened(claim="other", cause="stale_source")["id"]
        self.store.close(a, "the guard", proof)
        self.store.close(b, "another guard", OK)
        self.assertTrue(self.store.verify().ok)
        flag.unlink()                                       # the error comes back
        res = self.store.verify()
        self.assertFalse(res.ok)
        self.assertEqual([r["id"] for r, _, _ in res.failing], [a])
        self.assertEqual([r["id"] for r in res.passing], [b])

    def test_open_rows_are_not_verified(self):
        self.opened()
        self.assertEqual(self.store.verify().total, 0)

    def test_budget_leaves_rest_unrun(self):
        for i in range(3):
            cid = self.opened(claim=f"c{i}")["id"]
            self.store.close(cid, "fix", OK)
        res = self.store.verify(budget=1e-9)
        self.assertEqual(len(res.passing) + len(res.unrun), 3)
        self.assertGreaterEqual(len(res.unrun), 2)
        self.assertTrue(res.ok)

    def test_reproof(self):
        cid = self.opened()["id"]
        self.store.close(cid, "fix", OK)
        with self.assertRaises(Refused):
            self.store.reproof(cid, FAIL)
        self.assertEqual(self.store.get(cid)["proof"], OK)
        new = f'"{PY}" -c "print(1)"'
        row = self.store.reproof(cid, new)
        self.assertEqual((row["proof"], row["proof_prev"]), (new, OK))

    def test_reproof_refuses_open_row(self):
        cid = self.opened()["id"]
        with self.assertRaises(Refused):
            self.store.reproof(cid, OK)

    def test_stats(self):
        self.opened()
        self.opened(claim="b")
        c = self.opened(claim="c", cause="stale_source")["id"]
        self.store.close(c, "fix", OK)
        s = self.store.stats()
        self.assertEqual(list(s["by_cause"].items()), [("weak_check", 2), ("stale_source", 1)])
        self.assertEqual((s["total"], s["open"], s["closed"]), (3, 2, 1))


class Timeout(Base):
    def test_timeout_returns_124_fast(self):
        t0 = time.monotonic()
        code, out = run_proof(f'"{PY}" -c "import time; time.sleep(30)"', timeout=0.5)
        self.assertEqual(code, 124)
        self.assertIn("timed out", out)
        self.assertLess(time.monotonic() - t0, 5)

    @unittest.skipUnless(POSIX, "process groups are POSIX")
    def test_timeout_kills_grandchildren(self):
        pidfile = self.dir / "pid"
        cmd = f"sleep 30 & echo $! > '{pidfile}'; wait"
        t0 = time.monotonic()
        code, _ = run_proof(cmd, timeout=0.5)
        self.assertEqual(code, 124)
        self.assertLess(time.monotonic() - t0, 5)
        pid = int(pidfile.read_text().strip())
        deadline = time.monotonic() + 1
        alive = True
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
                with open(f"/proc/{pid}/stat") as fh:      # a zombie awaiting reaping is dead
                    if fh.read().split()[2] == "Z":
                        alive = False
                        break
            except (ProcessLookupError, FileNotFoundError):
                alive = False
                break
            time.sleep(0.05)
        self.assertFalse(alive, "grandchild survived the timeout")

    def test_verify_per_proof_timeout_is_a_regression(self):
        cid = self.opened()["id"]
        rows = self.store.load()
        rows[0].update(status="closed", class_fix="x", proof=f'"{PY}" -c "import time; time.sleep(30)"')
        self.store.save(rows)
        res = self.store.verify(timeout=0.5)
        self.assertEqual([(r["id"], code) for r, code, _ in res.failing], [(cid, 124)])


class Cli(Base):
    def run_cli(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["--store", str(self.store.path), *args])
        return code, buf.getvalue()

    def test_full_cycle(self):
        code, out = self.run_cli("open", "--claim", "deployed", "--truth", "build failed", "--cause",
                                 "unverified_assumption", "--id", "corr-t1")
        self.assertEqual(code, 0)
        self.assertIn("Steps 5 and 6 are still owed", out)
        code, out = self.run_cli("close", "corr-t1", "--class-fix", "", "--proof", OK)
        self.assertEqual(code, 2)
        self.assertIn("REFUSED", out)
        code, out = self.run_cli("close", "corr-t1", "--class-fix", "deploy script checks status", "--proof", FAIL)
        self.assertEqual(code, 3)
        code, out = self.run_cli("list", "--open")
        self.assertIn("OPEN   corr-t1", out)
        code, _ = self.run_cli("close", "corr-t1", "--class-fix", "deploy script checks status", "--proof", OK)
        self.assertEqual(code, 0)
        code, out = self.run_cli("verify")
        self.assertEqual(code, 0)
        self.assertIn("proofs=1 passing=1 failing=0", out)
        code, out = self.run_cli("stats")
        self.assertIn("1  unverified_assumption", out)

    def test_verify_exit_1_on_regression(self):
        self.opened(cid="corr-r")
        rows = self.store.load()
        rows[0].update(status="closed", class_fix="x", proof=FAIL)
        self.store.save(rows)
        code, out = self.run_cli("verify")
        self.assertEqual(code, 1)
        self.assertIn("REGRESSION corr-r exited 3", out)

    def test_env_store(self):
        p = self.dir / "elsewhere.jsonl"
        old = os.environ.get("CORRECTION_STORE")
        os.environ["CORRECTION_STORE"] = str(p)
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                main(["open", "--claim", "a", "--truth", "b", "--cause", "scope_drift"])
            self.assertTrue(p.exists())
        finally:
            if old is None:
                os.environ.pop("CORRECTION_STORE")
            else:
                os.environ["CORRECTION_STORE"] = old


if __name__ == "__main__":
    unittest.main()
