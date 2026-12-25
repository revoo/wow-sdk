"""Single-shot party input, without desktop access."""

from dataclasses import replace

import pytest

from wow_sdk import FakeActuator, ManualClock, WowSDK
from wow_sdk import clipboard as clip

from .test_bot import _state


def setup_bot():
    keys = FakeActuator()
    bot = WowSDK(actuator=keys, clock=ManualClock())
    bot.state_slot.put(_state(0))
    bot.arm()
    assert bot.armed
    return bot, keys


@pytest.mark.parametrize("message", ["", " ", " /quit", "hi\n/logout", "hi\t", "Ã©" * 91])
def test_invalid(message):
    bot, keys = setup_bot()
    with pytest.raises(ValueError):
        bot.send_party(message)
    assert not keys.events


def test_one_submit(monkeypatch):
    bot, keys = setup_bot()
    tap = keys.tap

    def record(key):
        tap(key)
        if key == "v":
            bot.state_slot.put(replace(_state(0), chat_edit_open=True, counter=2))
        if key == "enter":
            bot.state_slot.put(replace(_state(0), chat_edit_open=len(keys.tapped) == 1))
            assert not bot.tap("w")
            assert not bot.send_party("nested")

    monkeypatch.setattr(keys, "tap", record)
    assert bot.send_party("Hello, party!")
    assert keys.pressed == ["enter", "ctrl", "v", "enter"]
    assert not keys.held
    assert bot.recent_input_results()[-1].sent


def test_refusals():
    assert not WowSDK().send_party("Hello")
    for edit in (True, None):
        bot, keys = setup_bot()
        bot.state_slot.put(replace(_state(0), chat_edit_open=edit))
        assert not bot.send_party("Hello")
        assert not keys.events
    bot, keys = setup_bot()
    bot.disarm()
    assert not bot.send_party("Hello")
    assert not keys.events


@pytest.mark.parametrize("fault", ["focus", "kill", "closed", "paste"])
def test_interrupted(monkeypatch, fault):
    bot, keys = setup_bot()
    tap = keys.tap

    def record(key):
        tap(key)
        bot.state_slot.put(replace(_state(0), chat_edit_open=True))
        if key == "v":
            if fault == "focus":
                keys.is_focused = False
            elif fault == "kill":
                bot.disarm("kill")
            elif fault == "closed":
                bot.state_slot.put(_state(0))
            else:
                raise OSError

    monkeypatch.setattr(keys, "tap", record)
    assert not bot.send_party("hello")
    assert keys.pressed.count("enter") == 1
    assert not keys.held and not bot.armed


@pytest.mark.parametrize("abort", [True, False])
def test_overwrite_clipboard_once(monkeypatch, abort):
    from types import SimpleNamespace

    class User:
        @staticmethod
        def CreateWindowExW(*args): return 1
        def OpenClipboard(*args): return True
        def CloseClipboard(*args): pass
        def DestroyWindow(*args): pass

    User.CreateWindowExW.restype = None
    monkeypatch.setattr(clip.c, "windll", SimpleNamespace(user32=User()), raising=False)
    writes = []
    monkeypatch.setattr(clip, "_write", writes.append)
    monkeypatch.setattr(clip, "_sequence", lambda: 17)
    # The fake has no format enumeration or read API. Prior contents are irrelevant.
    if abort:
        with pytest.raises(RuntimeError), clip.party_clipboard("/p hello"):
            raise RuntimeError
    else:
        with clip.party_clipboard("/p hello") as token:
            assert token == 17
    assert writes == ["/p hello"]


def test_paste_requires_new_observation(monkeypatch):
    bot, keys = setup_bot()
    tap = keys.tap

    def record(key):
        tap(key)
        bot.state_slot.put(replace(_state(0), chat_edit_open=True))

    monkeypatch.setattr(keys, "tap", record)
    assert not bot.send_party("hello")
    assert keys.pressed == ["enter", "ctrl", "v"]
    assert bot.status().last_refusal == "chat_submit_timeout"


def test_clipboard_payload_and_change(monkeypatch):
    from contextlib import contextmanager

    bot, keys = setup_bot()
    tap = keys.tap
    writes = []

    @contextmanager
    def temporary(text):
        writes.append(text)
        yield 1

    # Route through the clipboard branch with a stub. Keep the fake input gates.
    monkeypatch.setattr(bot, "_party_clipboard", temporary)
    monkeypatch.setattr("wow_sdk.bot._sequence", lambda: 1 if not keys.pressed else 2)

    def record(key):
        tap(key)
        bot.state_slot.put(replace(_state(0), chat_edit_open=True))

    monkeypatch.setattr(keys, "tap", record)
    assert not bot.send_party("test")
    assert writes == ["/p test"]
    assert keys.pressed == ["enter"]
    assert bot.status().last_refusal == "clipboard_changed"


@pytest.mark.parametrize("sent", [0, 1, 2, 3, 4])
def test_windows_paste_partial_cleanup(sent):
    from wow_sdk.actuator import KeyActuator, _LiveActuator

    released = []

    class Stub(_LiveActuator):
        def __init__(self):
            KeyActuator.__init__(self)
            self.user32 = self
            self.sent = 0

        def focused(self):
            return True

        def hands_off(self):
            return True

        def MapVirtualKeyW(self, vk, mode):
            return vk

        def SendInput(self, count, inputs, size):
            assert [inputs[i].u.ki.wScan for i in range(count)] == [17, 86, 86, 17]
            assert [inputs[i].u.ki.dwFlags for i in range(count)] == [8, 8, 10, 10]
            return sent

        def _up(self, key):
            released.append(key)

    keys = Stub()
    if sent < 4:
        with pytest.raises(OSError):
            keys._paste()
    else:
        keys._paste()
    keys.release_all()
    assert set(released) == [set(), {"ctrl"}, {"ctrl", "v"}, {"ctrl"}, set()][sent]
