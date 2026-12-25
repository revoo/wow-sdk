"""Typed spells, the Hearthstone and emotes. Only names get in, never commands."""

from contextlib import nullcontext
from dataclasses import replace

import pytest

from wow_sdk import EMOTES, WowSDK

from .test_bot import _state
from .test_send_party import setup_bot


@pytest.fixture()
def typed(monkeypatch):
    """An armed bot whose chat box behaves, and every line that would reach the clipboard."""
    bot, keys = setup_bot()
    lines = []
    tap = keys.tap

    def record(key):
        tap(key)
        bot.state_slot.put(replace(_state(0), chat_edit_open=len(keys.pressed) % 4 != 0, counter=len(keys.pressed)))

    monkeypatch.setattr(keys, "tap", record)
    monkeypatch.setattr(bot, "_party_clipboard", lambda line: lines.append(line) or nullcontext(None))
    return bot, keys, lines


@pytest.mark.parametrize(("name", "unit", "line"), [
    ("Shadowmeld", None, "/cast Shadowmeld"),
    ("Mark of the Wild", "party1", "/cast [@party1] Mark of the Wild"),
    ("Nature's Grasp", "player", "/cast [@player] Nature's Grasp"),
    ("Faerie Fire (Feral)", "party1target", "/cast [@party1target] Faerie Fire (Feral)"),
    ("Healing Touch(Rank 2)", None, "/cast Healing Touch(Rank 2)"),
])
def test_casts_by_name(typed, name, unit, line):
    bot, keys, lines = typed
    assert bot.cast_by_name(name, unit)
    assert lines == [line] and keys.pressed == ["enter", "ctrl", "v", "enter"]
    last = bot.recent_input_results()[-1]
    assert last.sent and last.operation == "cast_by_name"


@pytest.mark.parametrize("name", [
    "", " ", "/quit", "Wrath\n/logout", "[@player] Wrath", "Wrath; Moonfire", "[nocombat] Hearthstone", "13",
    "13 14", "item:6948", "Wrath]", "!Wrath", "Wrath,Moonfire", "Wrath  Moonfire", " Wrath", "Wrath ",
    "x" * 61, "Wrath (Rank 1) (x)", "Wr\u00e4th", None, 7,
])
def test_nothing_but_a_name_gets_in(typed, name):
    bot, keys, lines = typed
    with pytest.raises(ValueError):
        bot.cast_by_name(name)
    assert not lines and not keys.events


@pytest.mark.parametrize("unit", ["target", "party1] /quit", "", "raid1"])
def test_only_known_units(typed, unit):
    bot, keys, lines = typed
    with pytest.raises(ValueError):
        bot.cast_by_name("Wrath", unit)
    assert not lines and not keys.events


def test_hearthstone_and_emotes(typed):
    bot, _, lines = typed
    assert bot.use_hearthstone() and bot.emote("dance")
    assert lines == ["/use Hearthstone", "/dance"]
    for name in ("logout", "quit", "gquit", "script", "follow", "trade", "DANCE", "dance now", "/dance", ""):
        with pytest.raises(ValueError):
            bot.emote(name)
    assert len(lines) == 2 and all(e.isalpha() and e.islower() for e in EMOTES)


def test_same_locks_as_party_chat(typed):
    bot, keys, lines = typed
    assert bot.set_held_keys({"w"})
    assert not bot.cast_by_name("Shadowmeld") and bot.status().last_refusal == "key_held"
    bot.set_held_keys(set())
    bot.disarm()
    before = len(keys.events)
    assert not bot.cast_by_name("Shadowmeld") and not bot.use_hearthstone() and not bot.emote("wave")
    assert not lines and len(keys.events) == before
    assert not WowSDK().cast_by_name("Shadowmeld")


def test_party_chat_still_refuses_commands(typed):
    bot, _, lines = typed
    with pytest.raises(ValueError):
        bot.send_party("/cast Shadowmeld")
    assert not lines
