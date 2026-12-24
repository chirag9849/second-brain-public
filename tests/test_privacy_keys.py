"""Keys of the services used on this PC stop a look. The keys are made up while it runs."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain.privacy import Privacy  # noqa: E402

HEX = "0123456789abcdef" * 4
MIX = "Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXyZ4aB7cD" * 2


class KeysTest(unittest.TestCase):
    def test_keys_are_caught(self):
        for name, key in {
            "openrouter": "sk-or-v1-" + HEX, "elevenlabs": "sk_" + HEX[:48],
            "nvidia": "nvapi-" + MIX[:64], "cerebras": "csk-" + HEX[:48],
            "cloudflare": "cfut_" + MIX[:48], "telegram": "1234567890:AA" + MIX[:33],
            "google oauth": "GOCSPX-" + MIX[:28],
        }.items():
            with self.subTest(name):
                self.assertFalse(Privacy().check_text(f"the key is {key} here").allowed)

    def test_plain_text_is_not(self):
        for text in ("at 12345678:AAPL rose", "sk_task_early and sk_back(text)", "nvapi-docs",
                     "revenue 1,234,567 : AA rated bonds", "csk-2026 squad list"):
            with self.subTest(text):
                self.assertTrue(Privacy().check_text(text).allowed)


if __name__ == "__main__":
    unittest.main()
