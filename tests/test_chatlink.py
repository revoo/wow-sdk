from __future__ import annotations

from wow_sdk.chatlink import PartyMessages


def _words(frame: int, message_id: int, text: bytes, chunk: int, *, flags: int = 0):
    data = text[chunk * 30:chunk * 30 + 30].ljust(30, b"\0")
    return (
        0xCB0000 | (frame % 64) | 64 | (chunk << 8), message_id | (len(text) << 12) | (flags << 20), 0,
        *(int.from_bytes(data[i:i + 3], "little") for i in range(0, 30, 3)),
    )


def test_chat_repeat_wrap_invalid_utf8_and_overflow() -> None:
    chat = PartyMessages()
    for frame in range(130):
        message_id = (4095 + frame) % 4096
        words = _words(frame, message_id, b"repeat", 0)
        chat.feed(words, 1, 42, frame)
        chat.feed(words, 1, 42, frame)
    assert chat.dropped == 2
    records = chat.drain()
    assert len(records) == 128 and records[0].message_id == 1
    assert chat.recent()[0][1] == records[0]
    chat.feed(_words(130, 200, b"\xffbad", 0), 1, 42, 130)
    assert chat.drain() == ()
    chat.invalidate()
    chat.feed(_words(131, 50, b"repeat", 0), 1, 42, 131)
    assert chat.drain() == ()  # already delivered before losing anchors
    chat.invalidate(reset=True)
    chat.feed(_words(132, 50, b"repeat", 0), 2, 42, 132)
    assert len(chat.drain()) == 1


def test_chat_reassembles_two_passes_and_drops_conflicting_chunks() -> None:
    text = b"test enough bytes to cross the first chunk border"
    chat = PartyMessages()
    chat.feed(_words(1, 2, text, 1), 1, 1, 0)
    chat.feed(_words(2, 2, text, 0), 1, 1, 100)
    (message,) = chat.drain()
    assert message.text == text.decode()
    chat.feed(_words(3, 3, text, 0), 1, 1, 200)
    chat.feed(_words(4, 3, b"x" + text[1:], 0), 1, 1, 300)
    chat.feed(_words(5, 3, text, 1), 1, 1, 400)
    assert chat.drain() == ()
    chat.feed(_words(6, 4, text, 0), 1, 1, 500)
    chat.expire(3_000_000_501)
    chat.feed(_words(7, 4, text, 1), 1, 1, 3_000_000_502)
    assert chat.drain() == ()
    chat.feed(_words(8, 4, text, 0), 1, 2, 3_000_000_504)
    assert chat.drain() == ()  # roster change discarded the other chunk
