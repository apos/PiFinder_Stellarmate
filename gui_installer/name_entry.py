"""Types a name into PiFinder's Name Search with PiFinder's own keys (#883).

PiFinder is not changed: the Control Center presses the number keys the way a user would, and reads what arrived from
/api/current-selection. Two input methods exist on PiFinder (Settings > Search > Input): T9, one press per letter, and
multi-tap, where "b" is three presses of 7 ("7abc") and two letters of one key need a pause between them.
"""
import time

# PiFinder/python/PiFinder/ui/textentry.py, class KeyPad, base layout: the position in the string is presses - 1.
KEYS = {"7": "7abc", "8": "8def", "9": "9ghi", "4": "4jkl", "5": "5mno", "6": "6pqrs", "1": "1tuv", "2": "2wxyz", "3": "3'-+/", "0": "0"}
SPACE_KEY, DELETE_KEY, SWITCH_KEY = "PLUS", "MINUS", "SQUARE"
MAX_LENGTH = 12  # textentry.py, add_char(): a longer search text is silently cut
# PiFinder cycles the letter when the same key comes again within 1 s (KEYPRESS_TIMEOUT); deleting does not end that window.
TAP_PAUSE = 1.15


class NameEntryError(Exception):
    """The text could not be entered; the message is shown to the user."""


def _position(char):
    for key, chars in KEYS.items():
        if char in chars:
            return key, chars.index(char)
    return None


def clean(text):
    """Lower case, single spaces, only what the keys can produce."""
    text = " ".join((text or "").lower().split())
    if not text:
        raise NameEntryError("Type a name first.")
    if len(text) > MAX_LENGTH:
        raise NameEntryError(f"At most {MAX_LENGTH} characters.")
    bad = sorted({c for c in text if c != " " and _position(c) is None})
    if bad:
        raise NameEntryError("PiFinder has no key for: " + " ".join(bad))
    return text


def is_name_search(state):
    """state: the JSON of /api/current-selection."""
    return (isinstance(state, dict) and state.get("ui_type") == "UITextEntry" and state.get("text_entry_mode") is False
            and not state.get("marking_menu_active"))


class Typist:
    """Every press is confirmed on PiFinder's screen state before the next one is sent; a character that arrived wrong is
    deleted and typed again. Blind rows of presses lost characters on a real PiFinder."""

    def __init__(self, send_key, read_state, sleep=time.sleep, clock=time.monotonic):
        self._send, self._read, self._sleep, self._clock = send_key, read_state, sleep, clock

    def state(self):
        state = self._read()
        if not is_name_search(state):
            raise NameEntryError("PiFinder no longer shows Name Search.")
        return state

    def value(self):
        return self.state().get("value") or ""

    def press(self, key, timeout=3.0):
        """One press; returns the typed text once the screen state has changed."""
        before = self._seen(self.state())
        if not self._send(key):
            raise NameEntryError("PiFinder did not take the key press.")
        end = self._clock() + timeout
        while True:
            state = self.state()
            if self._seen(state) != before:
                return state.get("value") or ""
            if self._clock() >= end:
                raise NameEntryError("PiFinder did not react to a key press.")
            self._sleep(0.03)

    @staticmethod
    def _seen(state):
        return (state.get("value"), state.get("last_key"), state.get("char_index"))

    def delete_to(self, length):
        while len(self.value()) > length:
            self.press(DELETE_KEY)

    def switch_keys(self):
        """The square key swaps letters and symbols; nothing in the state shows it."""
        if not self._send(SWITCH_KEY):
            raise NameEntryError("PiFinder did not take the key press.")
        self._sleep(0.4)

    def detect(self):
        """Press 7 twice on an empty field: T9 shows "77", multi-tap shows "a" ("&": the symbol keys are on)."""
        for attempt in (1, 2):
            self._sleep(TAP_PAUSE)
            self.press("7")
            value = self.press("7")
            self.delete_to(0)
            if value == "77":
                return "t9"
            if value == "a":
                return "multi_tap"
            if attempt == 1 and value == "&":
                self.switch_keys()
        raise NameEntryError("PiFinder's input method could not be recognised.")

    def type(self, text):
        text = clean(text)
        self.delete_to(0)  # also fails at once when Name Search is not open
        method = self.detect()
        expected = ""
        last_key = "7"
        for char in text:
            if char == " ":
                key, position = SPACE_KEY, 0
                want = expected + " "
            else:
                key, position = _position(char)
                want = expected + (key if method == "t9" else char)
            for _ in range(3):
                if method == "multi_tap" and key == last_key and key != SPACE_KEY:
                    self._sleep(TAP_PAUSE)  # else the press changes the letter before
                presses = 1 if method == "t9" else position + 1
                for _ in range(presses):
                    got = self.press(key)
                if key != SPACE_KEY:  # PiFinder keeps the last number key across space and delete
                    last_key = key
                if got == want:
                    break
                self.delete_to(len(expected))
            else:
                raise NameEntryError(f'PiFinder did not take "{char}".')
            expected = want
        got = self.value()
        if got != expected:
            raise NameEntryError(f'PiFinder shows "{got}" instead of "{expected}".')
        return {"method": method, "value": got}
