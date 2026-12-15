"""Explicit Windows clipboard publication; no files or clipboard reads.

    Ownership rules: https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setclipboarddata
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
from typing import Any

from app.export.clipboard_image import validate_dib


def _native_api() -> tuple[Any, Any]:
    if sys.platform != "win32":
        raise RuntimeError("Clipboard copying currently supports Windows only. Use Export Figure for images or copy a displayed path manually.")
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    signatures = ((user.OpenClipboard, [wintypes.HWND], wintypes.BOOL),
                  (user.EmptyClipboard, [], wintypes.BOOL),
                  (user.SetClipboardData, [wintypes.UINT, wintypes.HANDLE], wintypes.HANDLE),
                  (user.CloseClipboard, [], wintypes.BOOL),
                  (user.IsWindow, [wintypes.HWND], wintypes.BOOL),
                  (kernel.GlobalAlloc, [wintypes.UINT, ctypes.c_size_t], wintypes.HGLOBAL),
                  (kernel.GlobalLock, [wintypes.HGLOBAL], ctypes.c_void_p),
                  (kernel.GlobalUnlock, [wintypes.HGLOBAL], wintypes.BOOL),
                  (kernel.GlobalFree, [wintypes.HGLOBAL], wintypes.HGLOBAL))
    for function, args, result in signatures:
        function.argtypes, function.restype = args, result
    return user, kernel


def copy_dib(data: bytes, owner: int) -> str:
    """Replace the clipboard only after image allocation succeeds; return cleanup warnings.

    Call on the GUI thread with a live non-null window handle. A busy clipboard
    is not retried or cleared. After EmptyClipboard succeeds, publication failure
    may leave it empty: never claim atomic rollback or inspect/restore old content.
    Windows owns the movable memory only after successful SetClipboardData.
    """
    validate_dib(data)
    return _publish(data, owner, 8, "image", "Copy Figure")  # CF_DIB


def copy_text(text: str, owner: int) -> str:
    """Explicitly replace clipboard text; validate/encode before any native access.

    The same ownership/failure rules as copy_dib apply. Never read prior content
    or probe a path. Bounded UTF-16LE plus a terminator is CF_UNICODETEXT.
    """
    if not isinstance(text, str) or not text or len(text) > 32768 or "\x00" in text:
        raise ValueError("Copy Path requires nonempty text of at most 32768 characters without NUL.")
    return _publish(text.encode("utf-16-le") + b"\x00\x00", owner, 13, "path text", "Copy Path")


def _publish(data: bytes, owner: int, format_id: int, description: str, retry: str) -> str:
    # Prepare memory before opening/clearing the clipboard; share proven image
    # ownership handling with text, never fall back to reading old contents.
    if isinstance(owner, bool) or not isinstance(owner, int) or owner <= 0:
        raise ValueError("A live GUI window is required for clipboard copying.")
    user, kernel = _native_api()
    if not user.IsWindow(owner):
        raise ValueError("The GUI window is no longer available for clipboard ownership.")
    memory = kernel.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE; pointer-size-safe handles.
    if not memory:
        raise MemoryError(f"Could not allocate clipboard {description}; previous clipboard contents are unchanged.")
    opened = False
    transferred = False
    warning = ""
    try:
        pointer = kernel.GlobalLock(memory)
        if not pointer:
            raise RuntimeError(f"Could not lock clipboard {description} memory; previous clipboard contents are unchanged.")
        try:
            ctypes.memmove(pointer, data, len(data))
        finally:
            ctypes.set_last_error(0)
            unlocked = kernel.GlobalUnlock(memory)
        if not unlocked and ctypes.get_last_error():
            raise RuntimeError(f"Could not unlock clipboard {description} memory; clipboard was not changed.")
        if not user.OpenClipboard(owner):
            raise RuntimeError(f"Clipboard is busy or unavailable. Try {retry} again; previous contents were not changed.")
        opened = True
        if not user.EmptyClipboard():
            raise RuntimeError(f"Could not prepare the clipboard; {description} was not copied.")
        if not user.SetClipboardData(format_id, memory):
            raise RuntimeError(f"Could not place {description} on the clipboard after clearing it. The clipboard may now be empty.")
        transferred = True
    finally:
        if opened and not user.CloseClipboard():
            warning = f"The {description} was submitted, but Windows did not confirm clipboard release. Check pasting before retrying."
        if not transferred:
            kernel.GlobalFree(memory)
    return warning
