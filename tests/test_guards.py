import sys
import tempfile
import unittest
from pathlib import Path

from correction_sop import StaleClaim, env_is_configured, env_value, is_placeholder, require_fresh

PY = sys.executable


class EnvGuards(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.envfile = Path(self.tmp.name) / "app.env"
        self.envfile.write_text(
            "EMPTY=\n"
            "QUOTED_EMPTY=\"\"\n"
            "SERVICE_ID=svc-ab12xxxx34cd\n"
            "export REGION=eu-west\n"
            "COMMENTED=hello # trailing note\n"
            "STANDIN=xxxxxxxx\n"
            "STARS=********\n"
            "TEMPLATE=your_value_here\n"
            "ANGLE=<set me>\n"
            "TEMPLATED=${FROM_ELSEWHERE}\n"
            "CHANGEME=changeme\n"
            "TODO=TODO\n"
            "REAL=prod-db-01\n"
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_presence_is_not_value(self):
        self.assertIsNone(env_value(self.envfile, "EMPTY"))
        self.assertIsNone(env_value(self.envfile, "QUOTED_EMPTY"))
        self.assertFalse(env_is_configured(self.envfile, "EMPTY"))
        self.assertIn("EMPTY=", self.envfile.read_text())       # the line exists; grep would have said "set"

    def test_absent_key_and_missing_file(self):
        self.assertIsNone(env_value(self.envfile, "NOPE"))
        self.assertIsNone(env_value(Path(self.tmp.name) / "missing.env", "REAL"))
        self.assertFalse(env_is_configured(Path(self.tmp.name) / "missing.env", "REAL"))

    def test_value_parsing(self):
        self.assertEqual(env_value(self.envfile, "REGION"), "eu-west")
        self.assertEqual(env_value(self.envfile, "COMMENTED"), "hello")
        self.assertEqual(env_value(self.envfile, "REAL"), "prod-db-01")

    def test_placeholders_rejected(self):
        for key in ("STANDIN", "STARS", "TEMPLATE", "ANGLE", "TEMPLATED", "CHANGEME", "TODO"):
            with self.subTest(key=key):
                self.assertFalse(env_is_configured(self.envfile, key))

    def test_xxxx_inside_real_value_is_not_a_placeholder(self):
        # A real identifier can contain "xxxx" between valid characters. Substring matching would call it a
        # placeholder; the guard matches the whole value or a leading marker only.
        self.assertEqual(env_value(self.envfile, "SERVICE_ID"), "svc-ab12xxxx34cd")
        self.assertTrue(env_is_configured(self.envfile, "SERVICE_ID"))
        self.assertFalse(is_placeholder("svc-ab12xxxx34cd"))

    def test_real_values(self):
        self.assertTrue(env_is_configured(self.envfile, "REAL"))
        self.assertTrue(env_is_configured(self.envfile, "REGION"))

    def test_is_placeholder_edges(self):
        for v in (None, "", "   ", "xxx-fill-later", "replace_me", "...", "null", "Placeholder"):
            with self.subTest(v=v):
                self.assertTrue(is_placeholder(v))
        for v in ("x1", "exampleco-prod", "your-team-is-great".replace("your-", "our-")):
            with self.subTest(v=v):
                self.assertFalse(is_placeholder(v))


class RequireFresh(unittest.TestCase):
    def test_passes_when_live_check_passes(self):
        require_fresh("the build is green", f'"{PY}" -c "raise SystemExit(0)"')

    def test_refuses_stale_claim(self):
        with self.assertRaises(StaleClaim) as cm:
            require_fresh("the queue is empty", f'"{PY}" -c "print(\'7 waiting\'); raise SystemExit(1)"')
        msg = str(cm.exception)
        self.assertIn("the queue is empty", msg)
        self.assertIn("7 waiting", msg)
        self.assertIsInstance(cm.exception, AssertionError)

    def test_timeout_counts_as_stale(self):
        with self.assertRaises(StaleClaim):
            require_fresh("fast", f'"{PY}" -c "import time; time.sleep(30)"', timeout=0.5)


if __name__ == "__main__":
    unittest.main()
