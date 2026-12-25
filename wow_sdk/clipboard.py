"""Overwrite the Windows clipboard for a party paste. Never log the payload."""

from __future__ import annotations

import ctypes as c
import time
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes as w

TEXT = 13  # CF_UNICODETEXT


@contextmanager
def _open(hwnd: int) -> Iterator[None]:
    u = c.windll.user32
    deadline = time.monotonic() + 0.25
    while not u.OpenClipboard(w.HWND(hwnd)):
        if time.monotonic() >= deadline:
            raise OSError("clipboard_busy")
        time.sleep(0.01)
    try:
        yield
    finally:
        u.CloseClipboard()


def _write(text: str) -> None:
    u, k = c.windll.user32, c.windll.kernel32
    k.GlobalAlloc.restype = w.HANDLE
    k.GlobalLock.restype = c.c_void_p
    u.SetClipboardData.restype = w.HANDLE
    handle = None
    try:
        data = text.encode("utf-16-le", "surrogatepass") + b"\0\0"
        handle = k.GlobalAlloc(2, c.c_size_t(len(data)))  # GMEM_MOVEABLE
        ptr = k.GlobalLock(w.HANDLE(handle)) if handle else None
        if not ptr:
            raise OSError("clipboard_allocation_failed")
        c.memmove(ptr, data, len(data))
        k.GlobalUnlock(w.HANDLE(handle))
        if not u.EmptyClipboard() or not u.SetClipboardData(TEXT, w.HANDLE(handle)):
            raise OSError("clipboard_write_failed")
        handle = None  # Windows now owns the allocation.
    finally:
        if handle:
            k.GlobalFree(w.HANDLE(handle))


def _sequence() -> int:
    return int(c.windll.user32.GetClipboardSequenceNumber())


@contextmanager
def party_clipboard(text: str) -> Iterator[int]:
    u = c.windll.user32
    u.CreateWindowExW.restype = w.HWND
    hwnd = u.CreateWindowExW(0, "STATIC", "", 0, 0, 0, 0, 0, w.HWND(-3), None, None, None)
    if not hwnd:
        raise OSError("clipboard_owner_failed")
    try:
        with _open(hwnd):
            _write(text)
            token = _sequence()
        yield token
    finally:
        u.DestroyWindow(w.HWND(hwnd))
