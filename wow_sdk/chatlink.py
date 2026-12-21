"""Assemble completed wire 2 party messages on the capture worker."""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field

type MessageKey = tuple[int, int, int, str | None]


@dataclass(frozen=True, slots=True)
class PartyMessage:
    """One completed incoming party chat message assembled from wire 2 cells.

    Party membership and leader matching are observations only — your code decides
    who is authorized to issue commands and how to handle own echoes.
    """

    session: int
    """Addon session ID in which the message arrived."""
    generation: int
    """Party roster generation (`0`..`255`) when the message arrived."""
    message_id: int
    """Addon message ID (`0`..`4095`) used for deduplication."""
    sender_hash: str | None
    """6-char hex 24-bit hash of the sender GUID (display hint only), or `None` if unknown."""
    own: bool | None
    """`True` if sent by your own character (matched in Lua by full GUID), `False` if another player,
    or `None` if unknown."""
    matches_leader: bool | None
    """`True` if sender matches the paired party leader (compared in Lua by full GUID), `False` if not,
    or `None` if unknown."""
    truncated: bool
    """`True` if the wire 2 channel clipped the message at 180 UTF-8 bytes."""
    text: str
    """Decoded UTF-8 party chat message text (up to 180 bytes)."""
    receipt_ns: int
    """Monotonic timestamp in nanoseconds when the final chunk arrived."""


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
        """Remove and return all queued unread messages once, in arrival order."""
        with self._lock:
            out = tuple(self._pending)
            self._pending.clear()
            return out

    def recent(self, after: int = 0) -> tuple[tuple[int, PartyMessage], ...]:
        """Return `(sequence, PartyMessage)` pairs newer than `after` without draining the inbox."""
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
