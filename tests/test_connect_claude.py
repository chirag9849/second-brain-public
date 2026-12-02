"""scripts/connect_claude.py on odd Claude config files. Temp files only: the real
Claude settings are never read or written."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("connect_claude", ROOT / "scripts" / "connect_claude.py")
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)


class ChangeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def file(self, data: bytes) -> Path:
        p = self.dir / "claude_desktop_config.json"
        p.write_bytes(data)
        return p

    def test_a_byte_order_mark_is_read(self):
        p = self.file(b'\xef\xbb\xbf{"mcpServers": {}}')
        self.assertIn("added", cc.change(p, False))
        self.assertEqual(json.loads(p.read_text("utf-8"))["mcpServers"][cc.NAME], cc.ENTRY)

    def test_null_servers_become_an_object(self):
        p = self.file(b'{"mcpServers": null, "keep": 1}')
        self.assertIn("added", cc.change(p, False))
        data = json.loads(p.read_text("utf-8"))
        self.assertEqual(data["keep"], 1)
        self.assertIn(cc.NAME, data["mcpServers"])

    def test_broken_json_is_left_alone(self):
        before = b'{"mcpServers": {},}'
        p = self.file(before)
        self.assertIn("not changed", cc.change(p, False))
        self.assertEqual(p.read_bytes(), before)
        self.assertEqual([x.name for x in self.dir.iterdir()], [p.name])    # no backup, no tmp

    def test_other_shapes_are_left_alone(self):
        for raw in (b"[1, 2]", b'{"mcpServers": [1]}'):
            with self.subTest(raw=raw):
                p = self.file(raw)
                self.assertIn("not changed", cc.change(p, False))
                self.assertEqual(p.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
