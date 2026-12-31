#!/usr/bin/env python3
"""Typing into PiFinder's Name Search with its own keys (#883). Offline, against a model of PiFinder's text entry
(PiFinder/python/PiFinder/ui/textentry.py) with the traps found on a real PiFinder 2.6.4.

    python3 test_tools/name_entry_test.py
"""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import name_entry as n  # noqa: E402

BASE = dict(n.KEYS)
SYMBOLS = {"7": "7&()", "8": "8,.;", "9": "9:=?", "4": "4", "5": "5", "6": "6", "1": "1", "2": "2", "3": "3", "0": "0"}


class Clock:
    now = 100.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakePiFinder:
    """A press is applied a moment later (the state lags), the same key within 1 s cycles the letter, space and delete keep
    the last number key, the square key swaps letters and symbols, and the search text holds 12 characters."""

    def __init__(self, clock, method="multi_tap", symbols=False, lag=0.08, text="", drop=()):
        self.clock, self.method, self.symbols, self.lag = clock, method, symbols, lag
        self.text, self.last_key, self.index, self.pressed_at = text, None, 0, -10.0
        self.pending, self.drop, self.count, self.screen = [], set(drop), 0, "UITextEntry"

    def send(self, key):
        self.clock.sleep(0.01)
        self.count += 1
        if self.count not in self.drop:
            self.pending.append((self.clock() + self.lag, key))
        return True

    def state(self):
        while self.pending and self.pending[0][0] <= self.clock():
            self.apply(*self.pending.pop(0))
        return {"ui_type": self.screen, "text_entry_mode": False, "value": self.text, "last_key": self.last_key, "char_index": self.index}

    def add(self, char):
        if len(self.text) < 12:
            self.text += char

    def apply(self, at, key):
        if key == "MINUS":
            self.text = self.text[:-1]
        elif key == "PLUS":
            self.add(" ")
        elif key == "SQUARE":
            self.symbols = not self.symbols
        elif self.method == "t9":
            self.last_key = int(key)
            self.add(key)
        else:
            chars = (SYMBOLS if self.symbols else BASE)[key]
            if self.last_key == int(key) and at - self.pressed_at < 1.0 and len(chars) > 1:
                self.index = (self.index + 1) % len(chars)
                self.text = self.text[:-1]
            else:
                self.index = 0
            self.pressed_at, self.last_key = at, int(key)
            self.add(chars[self.index])


def typist(**kw):
    clock = Clock()
    pf = FakePiFinder(clock, **kw)
    return pf, n.Typist(pf.send, pf.state, sleep=clock.sleep, clock=clock)


class Typing(unittest.TestCase):
    def test_multi_tap_names(self):
        for name in ("andromeda", "ring nebula", "m31", "ab", "aaa", "ngc 7000", "double clus", "cat's eye", "sh2-155"):
            pf, t = typist()
            self.assertEqual(t.type(name), {"method": "multi_tap", "value": name})

    def test_random_texts_both_methods(self):
        rng = random.Random(883)
        alphabet = "abcdefghijklmnopqrstuvwxyz0123456789'-+/  "
        for i in range(400):
            text = " ".join("".join(rng.choice(alphabet) for _ in range(rng.randint(1, 12))).split())
            if not text:
                continue
            method = "t9" if i % 2 else "multi_tap"
            pf, t = typist(method=method, lag=rng.choice((0.02, 0.1, 0.4)), symbols=bool(i % 5 == 0 and method == "multi_tap"))
            got = t.type(text)
            want = text if method == "multi_tap" else "".join(c if c == " " else n._position(c)[0] for c in text)
            self.assertEqual((got["method"], pf.text), (method, want), text)

    def test_replaces_what_stands_there(self):
        pf, t = typist(text="vega")
        t.type("orion")
        self.assertEqual(pf.text, "orion")

    def test_symbol_keyboard_is_switched_back(self):
        pf, t = typist(symbols=True)
        t.type("vega")
        self.assertEqual((pf.text, pf.symbols), ("vega", False))

    def test_a_press_that_gets_lost_is_reported_not_hidden(self):
        pf, t = typist(drop={6})
        with self.assertRaises(n.NameEntryError):
            t.type("andromeda")

    def test_name_search_closed(self):
        pf, t = typist()
        pf.screen = "UIObjectList"
        with self.assertRaises(n.NameEntryError):
            t.type("vega")
        self.assertEqual(pf.count, 0, "no key is pressed on another screen")


class Input(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(n.clean("  Ring   NEBULA "), "ring nebula")
        for bad in ("", "   ", "a" * 13, "müller", "a!b"):
            with self.assertRaises(n.NameEntryError, msg=bad):
                n.clean(bad)

    def test_is_name_search(self):
        ok = {"ui_type": "UITextEntry", "text_entry_mode": False}
        self.assertTrue(n.is_name_search(ok))
        for other in (None, {}, {"ui_type": "UITextMenu"}, {"ui_type": "UITextEntry", "text_entry_mode": True}, dict(ok, marking_menu_active=True)):
            self.assertFalse(n.is_name_search(other))


if __name__ == "__main__":
    unittest.main()
