"""Temporary Windows clipboard text for a single paste. Never log either payload."""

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


def _read() -> str | None:
    u, k = c.windll.user32, c.windll.kernel32
    fmt = 0
    while fmt := u.EnumClipboardFormats(fmt):
        if fmt not in (1, 7, TEXT, 16):  # ANSI, OEM, Unicode, locale
            raise OSError("clipboard_not_plain_text")
    if not u.CountClipboardFormats():
        return None
    u.GetClipboardData.restype = w.HANDLE
    k.GlobalLock.restype = c.c_void_p
    handle = u.GetClipboardData(TEXT)
    ptr = k.GlobalLock(w.HANDLE(handle)) if handle else None
    if not ptr:
        raise OSError("clipboard_unreadable")
    try:
        k.GlobalSize.restype = c.c_size_t
        size = k.GlobalSize(w.HANDLE(handle))
        return c.wstring_at(ptr, size // c.sizeof(c.c_wchar)).split("\0", 1)[0]
    finally:
        k.GlobalUnlock(w.HANDLE(handle))


def _write(text: str | None) -> None:
    u, k = c.windll.user32, c.windll.kernel32
    k.GlobalAlloc.restype = w.HANDLE
    k.GlobalLock.restype = c.c_void_p
    u.SetClipboardData.restype = w.HANDLE
    handle = None
    try:
        if text is not None:
            data = text.encode("utf-16-le", "surrogatepass") + b"\0\0"
            handle = k.GlobalAlloc(2, c.c_size_t(len(data)))  # GMEM_MOVEABLE
            ptr = k.GlobalLock(w.HANDLE(handle)) if handle else None
            if not ptr:
                raise OSError("clipboard_allocation_failed")
            c.memmove(ptr, data, len(data))
            k.GlobalUnlock(w.HANDLE(handle))
        if not u.EmptyClipboard() or (handle and not u.SetClipboardData(TEXT, w.HANDLE(handle))):
            raise OSError("clipboard_write_failed")
        handle = None  # Windows now owns the allocation.
    finally:
        if handle:
            k.GlobalFree(w.HANDLE(handle))


def _sequence() -> int:
    return int(c.windll.user32.GetClipboardSequenceNumber())


@contextmanager
def temporary_text(text: str) -> Iterator[int]:
    u = c.windll.user32
    u.CreateWindowExW.restype = w.HWND
    hwnd = u.CreateWindowExW(0, "STATIC", "", 0, 0, 0, 0, 0, w.HWND(-3), None, None, None)
    if not hwnd:
        raise OSError("clipboard_owner_failed")
    try:
        with _open(hwnd):
            previous = _read()
            try:
                _write(text)
            except OSError:
                if not u.CountClipboardFormats():
                    _write(previous)
                raise
            token = _sequence()
        try:
            yield token
        finally:
            with _open(hwnd):
                if _sequence() == token:
                    _write(previous)
    finally:
        u.DestroyWindow(w.HWND(hwnd))
