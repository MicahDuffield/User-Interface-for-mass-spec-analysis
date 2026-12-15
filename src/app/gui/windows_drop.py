"""Windows filename-only drops; no shell file operations or third-party packages.

Native callbacks copy bounded Unicode path text into a Python queue, never call
Tk or open a file. Only owned label HWNDs are subclassed, on the GUI thread.
See Microsoft Learn: shellapi/DragAcceptFiles, DragQueryFileW, DragFinish and
commctrl/SetWindowSubclass, RemoveWindowSubclass, DefSubclassProc.
"""

from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
import sys
from threading import get_ident
from typing import Any


WM_DROPFILES = 0x0233
WM_NCDESTROY = 0x0082
MAX_PATH_CHARS = 32767
# Keep the C callback alive until every owned subclass has been removed, even
# if ordinary cleanup fails. A dangling ctypes callback would crash Python.
_LIVE_BRIDGES: set[WindowsFileDrops] = set()


def _native_api() -> tuple[Any, Any, Any, Any]:
    if sys.platform != "win32":
        raise RuntimeError("File drops currently support Windows only. Use Select/Load instead.")
    user = ctypes.WinDLL("user32", use_last_error=True)
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    common = ctypes.WinDLL("comctl32", use_last_error=True)
    callback = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                  ctypes.c_size_t, ctypes.c_ssize_t,
                                  ctypes.c_size_t, ctypes.c_size_t)
    signatures = (
        (common.SetWindowSubclass, [wintypes.HWND, callback, ctypes.c_size_t, ctypes.c_size_t], wintypes.BOOL),
        (common.RemoveWindowSubclass, [wintypes.HWND, callback, ctypes.c_size_t], wintypes.BOOL),
        (common.DefSubclassProc, [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t], ctypes.c_ssize_t),
        (shell.DragAcceptFiles, [wintypes.HWND, wintypes.BOOL], None),
        (shell.DragQueryFileW, [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT], wintypes.UINT),
        (shell.DragFinish, [wintypes.HANDLE], None),
        (user.IsWindow, [wintypes.HWND], wintypes.BOOL),
        (user.IsWindowVisible, [wintypes.HWND], wintypes.BOOL),
        (user.IsWindowEnabled, [wintypes.HWND], wintypes.BOOL),
        (user.GetAncestor, [wintypes.HWND, wintypes.UINT], wintypes.HWND),
        (user.GetActiveWindow, [], wintypes.HWND),
    )
    for function, arguments, result in signatures:
        function.argtypes, function.restype = arguments, result
    return user, shell, common, callback


class WindowsFileDrops:
    """Own local Win32 drop registrations, forwarding only bounded path messages."""

    def __init__(self, receive: Callable[[int, tuple[str, ...], str], None], *,
                 unavailable: Callable[[], bool]) -> None:
        """Prepare native APIs; receive/unavailable must be memory-only, never Tk."""
        self.user, self.shell, self.common, callback = _native_api()
        self._receive, self._unavailable = receive, unavailable
        self._thread = get_ident()
        self._handles: set[int] = set()
        self._enabled = True
        self._closed = False
        self._callback = callback(self._message)
        self._id = id(self)

    def _check_thread(self) -> None:
        if get_ident() != self._thread:
            raise RuntimeError("File-drop registration belongs to the GUI thread.")

    def attach(self, handle: int) -> None:
        """Register one owned live label; preserve all other native handlers."""
        self._check_thread()
        if self._closed:
            raise RuntimeError("File-drop receiver is closed.")
        if handle in self._handles:
            return
        if not handle or not self.user.IsWindow(handle):
            raise RuntimeError("The file-drop target is no longer available.")
        if not self.common.SetWindowSubclass(handle, self._callback, self._id, 0):
            raise RuntimeError("Windows could not enable this file-drop target. Use Select/Load.")
        self._handles.add(handle)
        _LIVE_BRIDGES.add(self)
        self.shell.DragAcceptFiles(handle, self._enabled)

    def detach(self, handle: int) -> None:
        """Remove only this receiver's subclass; retain callback on removal failure."""
        self._check_thread()
        if handle not in self._handles:
            return
        if self.user.IsWindow(handle):
            self.shell.DragAcceptFiles(handle, False)
            if not self.common.RemoveWindowSubclass(handle, self._callback, self._id):
                raise RuntimeError("Windows could not release a file-drop handler; it remains safely retained until window destruction.")
        self._handles.discard(handle)
        if not self._handles:
            _LIVE_BRIDGES.discard(self)

    def set_enabled(self, enabled: bool) -> None:
        """Enable/disable filename receipt without changing any filesystem object."""
        self._check_thread()
        enabled = bool(enabled) and not self._closed
        if enabled != self._enabled:
            self._enabled = enabled
            for handle in tuple(self._handles):
                self.shell.DragAcceptFiles(handle, enabled)

    def close(self) -> None:
        """Stop receipt and detach all owned labels; no queued drop is processed."""
        self._check_thread()
        self._closed = True
        self.set_enabled(False)
        failures = []
        for handle in tuple(self._handles):
            try:
                self.detach(handle)
            except RuntimeError as error:
                failures.append(str(error))
        if failures:
            raise RuntimeError("; ".join(failures))

    def _read_paths(self, drop: int) -> tuple[str, ...]:
        count = self.shell.DragQueryFileW(drop, 0xFFFFFFFF, None, 0)
        if count != 1:
            raise ValueError("Drop exactly one file at a time; no selections were changed.")
        length = self.shell.DragQueryFileW(drop, 0, None, 0)
        if not 0 < length <= MAX_PATH_CHARS:
            raise ValueError("The dropped filename is empty or too long.")
        buffer = ctypes.create_unicode_buffer(length + 1)
        if self.shell.DragQueryFileW(drop, 0, buffer, length + 1) != length:
            raise ValueError("Windows could not read the complete dropped filename.")
        return (buffer.value,)

    def _message(self, handle: int, message: int, wparam: int, lparam: int,
                 subclass: int, reference: int) -> int:
        if message == WM_DROPFILES:
            paths, error = (), ""
            try:
                owner = self.user.GetAncestor(handle, 2)  # GA_ROOT, not a hidden window.
                active = self.user.GetActiveWindow()
                if (self._closed or not self._enabled or self._unavailable()
                        or not self.user.IsWindowVisible(handle)
                        or not self.user.IsWindowEnabled(owner)
                        or (active and active != owner)):
                    error = "Drop ignored while work, a dialog, or shutdown is active. Try again when ready."
                else:
                    paths = self._read_paths(wparam)
            except BaseException as failure:
                # Never propagate an exception through a ctypes C callback.
                error = f"File drop not accepted: {failure}"
            finally:
                self.shell.DragFinish(wparam)  # Frees only the OS drop message, not a file.
            try:
                if not self._closed:
                    self._receive(handle, paths, error)
            except BaseException:
                pass  # Receive is a bounded memory queue, never user/application code.
            return 0
        if message == WM_NCDESTROY:
            # Destruction removes this exact subclass before forwarding to Tk.
            self.common.RemoveWindowSubclass(handle, self._callback, self._id)
            self._handles.discard(handle)
            if not self._handles:
                _LIVE_BRIDGES.discard(self)
        return self.common.DefSubclassProc(handle, message, wparam, lparam)
