"""The panel's buttons by voice, with a fake app: no Qt window, no Jarvis, no screen."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import config, voice  # noqa: E402


class FakeBar:
    def __init__(self):
        self.hidden = True

    def isHidden(self):
        return self.hidden


class FakePanel:
    def __init__(self):
        self.cards = []
        self.calls = []
        self.undo_bar = FakeBar()

    def live_cards(self):
        return list(self.cards)

    def clear_cards(self):
        self.calls.append("clear")
        self.undo_bar.hidden = False

    def bring_back(self):
        self.calls.append("bring_back")
        self.undo_bar.hidden = True


class FakeBus:
    def __init__(self):
        self.notes = []
        self.card = self

    def emit(self, card):
        self.notes.append(card["headline"])


class FakeApp:
    def __init__(self):
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.panel = FakePanel()
        self.bus = FakeBus()
        self.paused = False
        self.searched, self.pointed, self.opened = [], [], []

    def toggle_pause(self):
        self.paused = not self.paused

    def on_search(self, q):
        self.searched.append(q)

    def _point_at(self, card, *, by_hand):
        self.pointed.append((card["id"], by_hand))

    def on_open_note(self, card):
        self.opened.append(card)


class VoiceTest(unittest.TestCase):
    def setUp(self):
        self.app = FakeApp()

    def say(self, kind, text=""):
        return voice.handle(self.app, kind, text)

    def test_other_kinds_are_left_to_the_caller(self):
        for kind in ("heard", "ask", "do", "pointer_demo", "delete_everything", ""):
            self.assertFalse(self.say(kind))
        self.assertEqual(self.app.panel.calls, [])

    def test_pause_and_resume_only_change_what_needs_changing(self):
        self.say("resume")
        self.assertFalse(self.app.paused)               # already running: stays running
        self.say("pause")
        self.say("pause")
        self.assertTrue(self.app.paused)                # said twice: still paused
        self.say("resume")
        self.assertFalse(self.app.paused)

    def test_search_passes_the_words(self):
        self.say("search", "  terminal growth ")
        self.assertEqual(self.app.searched, ["terminal growth"])
        self.say("search", "   ")
        self.assertEqual(self.app.searched, ["terminal growth"])
        self.assertIn("didn't catch", self.app.bus.notes[0])

    def test_clear_and_bring_back(self):
        self.say("bring_back")
        self.assertIn("nothing to bring back", self.app.bus.notes[0])
        self.assertIn("12 seconds", self.app.bus.notes[0])
        self.say("clear")
        self.say("bring_back")
        self.assertEqual(self.app.panel.calls, ["clear", "bring_back"])

    def test_show_me_points_at_the_newest_card_with_a_place(self):
        self.app.panel.cards = [{"id": "a", "target": (1, 2, 3, 4)}, {"id": "b"},
                                {"id": "c", "target": (5, 6, 7, 8)}, {"id": "d"}]
        self.say("show_me")
        self.assertEqual(self.app.pointed, [("c", True)])

    def test_show_me_with_nothing_to_point_at_or_pointer_off(self):
        self.app.panel.cards = [{"id": "a"}]
        self.say("show_me")
        self.app.panel.cards = [{"id": "b", "target": (1, 2, 3, 4)}]
        self.app.cfg["spotlight"]["mode"] = "off"
        self.say("show_me")
        self.assertEqual(self.app.pointed, [])
        self.assertEqual(len(self.app.bus.notes), 2)

    def test_open_note_uses_the_newest_card_with_a_note_or_a_search_match(self):
        self.app.panel.cards = [{"id": "a", "note_path": "old.md"},
                                {"id": "s", "kind": "search",
                                 "hits": [{"path": "first.md"}, {"path": "second.md"}]},
                                {"id": "z"}]
        self.say("open_note")
        self.assertEqual(self.app.opened, [{"id": "s", "note_path": "first.md"}])

    def test_open_note_with_none(self):
        self.app.panel.cards = [{"id": "a"}, {"id": "s", "hits": []}]
        self.say("open_note")
        self.assertEqual(self.app.opened, [])
        self.assertIn("No card here has a note", self.app.bus.notes[0])


if __name__ == "__main__":
    unittest.main()
