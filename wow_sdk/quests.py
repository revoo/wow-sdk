"""Q1 quest snapshots, assembled independently of the core wire 2 observations."""

from dataclasses import dataclass
from itertools import pairwise


@dataclass(frozen=True, slots=True)
class Objective:
    """Progress in the game's objective order. None means unreadable or above 4094."""

    have: int | None
    need: int | None


@dataclass(frozen=True, slots=True)
class QuestProgress:
    """One live log entry. Unknown flags and unavailable objective lists are None."""

    id: int
    complete: bool | None
    failed: bool | None
    objectives: tuple[Objective, ...] | None


@dataclass(frozen=True, slots=True)
class Quests:
    """Read-only observations. Each stream is None until all its pages arrive."""

    log: tuple[QuestProgress, ...] | None
    """Current quest log in game order. () means a confirmed empty log."""
    completed: tuple[int, ...] | None
    """Sorted completed quest IDs reported by WoW, independent of active quests."""
    dialog_open: bool | None
    """Whether QuestFrame is visible now. None when unavailable."""
    dialog_id: int | None
    """Visible quest ID if known. A closed dialog never carries the last ID."""


def _count(value: int) -> int | None:
    return None if value == 4095 else value


class QuestReader:
    """Collect indexed pages only within the same addon session and content version."""

    def __init__(self) -> None:
        self.log_key = self.history_key = (0, 0)
        self.rows: dict[int, QuestProgress] = {}
        self.pages: dict[int, tuple[int, ...]] = {}
        self.completed: tuple[int, ...] | None = None

    def feed(self, cells: tuple[int, ...], counter: int) -> Quests | None:
        if len(cells) != 28 or cells[0] != 0x513001 or cells[1] != counter:
            return None
        checksum = 0
        for value in cells[1:-1]:
            checksum = (checksum * 31 + value) & 0xFFFFFF
        if checksum != cells[-1]:
            return None
        flags = (None, False, True, None)
        version, (size, index) = cells[2], divmod(cells[3], 1024)
        if self.log_key != (version, size):
            self.rows.clear()
            self.log_key = version, size
        if version and index < size and cells[4]:
            bits = cells[5]
            n = bits >> 4
            objectives = tuple(Objective(_count(v & 4095), _count(v >> 12))
                               for v in cells[6:6+n]) if n <= 8 else None
            self.rows[index] = QuestProgress(cells[4], flags[bits & 3], flags[(bits >> 2) & 3], objectives)
        log = tuple(self.rows[i] for i in range(size)) if version and len(self.rows) == size else None

        revision, total, offset = cells[14:17]
        if self.history_key != (revision, total):
            self.pages.clear()
            self.completed = None
            self.history_key = revision, total
        if revision and self.completed is None:
            if offset < total and offset % 8 == 0:
                ids = cells[17:17 + min(8, total - offset)]
                if all(ids):
                    self.pages[offset] = ids
            if len(self.pages) == (total + 7) // 8:
                values = tuple(i for j in sorted(self.pages) for i in self.pages[j])
                if all(b > a for a, b in pairwise(values)):
                    self.completed = values
        visible = flags[cells[26] & 3]
        return Quests(log, self.completed, visible, (cells[25] or None) if visible else None)
