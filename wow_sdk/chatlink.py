"""Assemble completed wire 2 party messages on the capture worker."""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field

type MessageKey = tuple[int, int, int, str | None]


@dataclass(frozen=True, slots=True)
class PartyMessage:
    """One completed incoming WoW party chat message returned by `bot.party_messages()`.

    Each message is assembled from multi-frame pixel chunks in the background
    and delivered once in arrival order.

    Example:
        ```python
        for msg in bot.party_messages():
            if msg.own is True:
                continue  # Ignore your own echo
            if msg.matches_leader is True:
                print("Leader said:", msg.text)
        ```

    Note:
        `matches_leader` and `own` are factual observations only — your code
        decides who is allowed to give commands and what to do with `msg.text`.
    """

    session: int
    """Addon session ID when this message arrived (changes on `/reload`)."""
    generation: int
    """Party roster generation (`0`..`255`) when this message arrived."""
    message_id: int
    """Addon-assigned message number (`0`..`4095`) used internally to prevent duplicate delivery."""
    sender_hash: str | None
    """Short 6-character hex hash of the sender's GUID (display/matching hint), or `None` if unknown."""
    own: bool | None
    """Whether *your own* character sent this message.

    `True` if it is your own echo (matched in Lua by full GUID), `False` if
    another player sent it, or `None` if unknown. Check `msg.own is True` to
    avoid reacting to your own party replies.
    """
    matches_leader: bool | None
    """Whether the sender matches your paired party leader (compared in Lua by full GUID).

    `True` if they match, `False` if another party member sent it, or `None` if
    unknown. Still check your own authorization policy before acting.
    """
    truncated: bool
    """`True` if the original WoW chat line exceeded 180 UTF-8 bytes and was cut off."""
    text: str
    """Decoded UTF-8 text of the party message (up to 180 UTF-8 bytes)."""
    receipt_ns: int
    """Stopwatch timestamp in nanoseconds (`bot.clock.mono_ns()`) when the final chunk arrived."""


@dataclass
class _Partial:
    key: MessageKey
    meta: tuple[int, bool | None, bool | None, bool]
    started_ns: int
    chunks: dict[int, bytes] = field(default_factory=dict)


class PartyMessages:
    """Reassembles chunked wire 2 party chat frames into `PartyMessage` records.

    Maintains a single-consumer inbox (`drain()`) and a non-destructive observer ring
    (`recent()`), both bounded to 128 messages.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: deque[PartyMessage] = deque(maxlen=128)
        self._recent: deque[tuple[int, PartyMessage]] = deque(maxlen=128)
        self._sequence = 0
        self._delivered: deque[MessageKey] = deque(maxlen=256)
        self._partial: _Partial | None = None
        self._discarded: MessageKey | None = None
        self._last_frame: tuple[int, tuple[int, ...]] | None = None
        self._generation: int | None = None
        self.dropped = 0
        self.gaps = 0
        self.incomplete = 0

    def drain(self) -> tuple[PartyMessage, ...]:
        """Take and clear all unread messages from the consumer inbox in arrival order.

        Returns:
            Tuple of `PartyMessage` objects (empty `()` if none queued).
        """
        with self._lock:
            out = tuple(self._pending)
            self._pending.clear()
            return out

    def recent(self, after: int = 0) -> tuple[tuple[int, PartyMessage], ...]:
        """Peek at recent messages newer than sequence `after` without draining the inbox.

        Args:
            after: Return only `(sequence, message)` pairs with `sequence > after`.

        Returns:
            Tuple of `(sequence_number, PartyMessage)` pairs (retains up to 128).
        """
        with self._lock:
            return tuple(item for item in self._recent if item[0] > after)

    def invalidate(self, *, reset: bool = False) -> None:
        """Discard any in-progress partial message; when `reset=True`, also clear queues and dedup history."""
        self._discard_partial()
        self._discarded = None
        self._last_frame = None
        if reset:
            self._delivered.clear()
            self._generation = None
            with self._lock:
                self._pending.clear()
                self._recent.clear()

    def _discard_partial(self) -> None:
        if self._partial is not None:
            self.incomplete += 1
            self._partial = None

    def expire(self, now_ns: int) -> None:
        """Discard any partial multi-chunk message older than 3 seconds."""
        if self._partial is not None and now_ns - self._partial.started_ns > 3_000_000_000:
            self._discard_partial()

    def feed(self, words: tuple[int, ...], session: int, generation: int, now_ns: int) -> None:
        """Ingest one wire 2 chat cell group (13 words) and enqueue completed messages."""
        if generation != self._generation:
            self.invalidate()
            self._generation = generation
        self.expire(now_ns)
        head, body, sender, *data = words
        frame = head & 63
        if self._last_frame is not None:
            previous_frame, previous_words = self._last_frame
            delta = (frame - previous_frame) % 64
            if delta == 0:
                if words != previous_words and self._partial is not None:
                    self._discarded = self._partial.key
                    self._discard_partial()
                return
            self.gaps += delta - 1
        self._last_frame = frame, words
        kind = head >> 6 & 3
        length, flags, chunk = body >> 12 & 255, body >> 20, head >> 8 & 7
        if kind != 1 or not 1 <= length <= 180 or chunk >= (length + 29) // 30:
            self._discard_partial()
            return
        sender_hash = f"{sender:06x}" if flags & 8 else None
        matches = bool(flags & 1) if head & 2048 else None
        own = bool(flags & 2) if head & 4096 else None
        if ((sender_hash is None and (matches is not None or own is not None or sender != 0))
                or (flags & 1 and matches is None) or (flags & 2 and own is None)):
            self._discard_partial()
            return
        key = session, generation, body & 4095, sender_hash
        if self._partial is not None and self._partial.key != key:
            self._discard_partial()
        if self._discarded != key:
            self._discarded = None
        if key in self._delivered or key == self._discarded:
            return
        meta = length, matches, own, bool(flags & 4)
        payload = b"".join(word.to_bytes(3, "little") for word in data)
        valid_bytes = min(length - chunk * 30, 30)
        if self._partial is None:
            self._partial = _Partial(key, meta, now_ns)
        partial = self._partial
        if (partial.meta != meta or any(payload[valid_bytes:])
                or (chunk in partial.chunks and partial.chunks[chunk] != payload)):
            self._discard_partial()
            self._discarded = key
            return
        partial.chunks[chunk] = payload
        if len(partial.chunks) != (length + 29) // 30:
            return
        self._partial = None
        self._delivered.append(key)
        try:
            text = b"".join(partial.chunks[i] for i in range(len(partial.chunks)))[:length].decode("utf-8")
        except UnicodeDecodeError:
            self.incomplete += 1
            return
        message = PartyMessage(*key, own, matches, meta[3], text, now_ns)
        with self._lock:
            self.dropped += len(self._pending) == self._pending.maxlen
            self._pending.append(message)
            self._sequence += 1
            self._recent.append((self._sequence, message))
