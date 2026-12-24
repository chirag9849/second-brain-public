"""suite.json tells the friend Suite how to install, start and stop Second Brain. The Suite
builds its pack from the PUBLIC copy, so suite.json and every file it names must go public.
The shape checked here follows the Suite's contract (required fields, id form, paths inside
this folder)."""
import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIELDS = {"icon", "id", "title", "about", "python", "requirements", "setup", "start", "stop", "running",
          "keys", "at_sign_in", "default_on", "needs", "platforms", "source", "version",
          "task_name", "stop_fallback"}
REQUIRED = {"id", "title", "about", "start", "running", "platforms"}


def load():
    return json.loads((ROOT / "suite.json").read_text(encoding="utf-8"))


class SuiteJsonShape(unittest.TestCase):
    def test_valid_contract_shape(self):
        data = load()
        self.assertIsInstance(data, dict)
        self.assertEqual(set(data) - FIELDS, set())
        self.assertEqual(REQUIRED - set(data), set())
        self.assertRegex(data["id"], r"^[a-z][a-z0-9-]{0,30}$")
        self.assertEqual(data["start"][-2:], ["-m", "secondbrain"])
        self.assertIn(data["running"]["kind"], ("mutex", "event", "process"))
        self.assertIn("windows", data["platforms"])
        for key in data.get("keys", []):
            self.assertRegex(key["env"], r"^[A-Z][A-Z0-9_]{2,63}$")

    def test_named_files_exist(self):
        data = load()
        named = [data.get("requirements")] + [a for step in data.get("setup", [])
                                              for a in step if a.endswith(".py")]
        for rel in filter(None, named):
            with self.subTest(file=rel):
                self.assertFalse(Path(rel).is_absolute() or ".." in Path(rel).parts)
                self.assertTrue((ROOT / rel).is_file())

    def test_key_name_matches_the_app(self):
        from secondbrain import config
        envs = {k["env"] for k in load().get("keys", [])}
        self.assertIn(config.DEFAULTS["api"]["key_env"], envs)


class SuiteJsonGoesPublic(unittest.TestCase):
    """Only in the private repo (the copy has no .publicignore)."""

    def test_publicignore_keeps_suite_json_and_its_files(self):
        if not (ROOT / ".publicignore").is_file():
            self.skipTest("public copy: nothing to check")
        try:
            out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-ci",
                                  "--exclude-from=.publicignore"],
                                 capture_output=True, text=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError) as e:
            self.skipTest(f"git not usable here: {e}")
        left_out = set(out.split())
        data = load()
        named = ["suite.json", data.get("requirements")] + [
            a for step in data.get("setup", []) for a in step if a.endswith(".py")]
        for rel in filter(None, named):
            with self.subTest(file=rel):
                self.assertNotIn(rel, left_out)


if __name__ == "__main__":
    unittest.main()
