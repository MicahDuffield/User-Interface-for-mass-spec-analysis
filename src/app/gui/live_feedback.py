"""Debounced field-local feedback with owned Tk lifecycle; no work or file actions."""

from __future__ import annotations

from collections.abc import Callable
import tkinter as tk
from tkinter import ttk

from .draft_feedback import FieldNotice


class LiveFeedback:
    """Publish settings-only notices after typing pauses; never alter user variables."""

    def __init__(self, owner: tk.Widget, capture: Callable[[], tuple[FieldNotice, ...]]) -> None:
        """Own one 200-ms debounce callback and private per-entry invalid-state styles."""
        self.owner, self.capture = owner, capture
        self.notices: tuple[FieldNotice, ...] = ()
        self._fields: dict[str, tuple[ttk.Label, ttk.Widget | None]] = {}
        self._after_id: str | None = None
        self._closed = False
        self._busy = False
        style = ttk.Style(owner)
        for kind in ("TEntry", "TCombobox"):
            name = f"D2Feedback.{kind}"
            options = {"foreground": [("invalid", "#9b2c16")],
                       "fieldbackground": [("invalid", "#fff2ec")]}
            # Rebuilding a parameter panel must not enqueue another global Tk
            # ThemeChanged idle event, especially immediately before shutdown.
            if not style.map(name, "foreground"):
                style.map(name, **options)
        owner.bind("<Destroy>", self._destroyed, "+")

    def register(self, field: str, label: ttk.Label, control: ttk.Widget | None = None) -> None:
        """Associate an inline message and optional entry highlight without changing values."""
        self._fields[field] = (label, control)
        if isinstance(control, (ttk.Entry, ttk.Combobox)):
            control.configure(style=f"D2Feedback.{control.winfo_class()}")
        label.bind("<Configure>", lambda event: self._wrap(label, event.width), "+")
        label.grid_remove()

    def forget_prefix(self, prefix: str) -> None:
        """Detach dynamic field references before their widgets are rebuilt."""
        for field in tuple(self._fields):
            if field.startswith(prefix):
                del self._fields[field]

    def schedule(self) -> None:
        """Coalesce typing/programmatic restoration; never schedule while busy or closed."""
        self._cancel()
        if not self._busy and not self._closed:
            self._after_id = self.owner.after(200, self.refresh)

    def refresh(self) -> None:
        """Read current GUI drafts and publish notices only; no validation-driven actions."""
        self._cancel()
        if self._closed or self._busy:
            return
        self.notices = self.capture()
        grouped: dict[str, list[FieldNotice]] = {}
        for notice in self.notices:
            field = notice.field if notice.field in self._fields else "__form__"
            grouped.setdefault(field, []).append(notice)
        for field, (label, control) in self._fields.items():
            notices = grouped.get(field, [])
            invalid = any(notice.severity == "error" for notice in notices)
            if isinstance(control, (ttk.Entry, ttk.Combobox)):
                control.state(["invalid" if invalid else "!invalid"])
            if notices:
                label.configure(text="\n".join(("Check: " if n.severity == "error" else "Advisory: ") + n.message for n in notices),
                                style="D2Error.TLabel" if invalid else "D2Warning.TLabel")
                label.grid()
            else:
                label.configure(text="")
                label.grid_remove()

    def set_busy(self, busy: bool) -> None:
        """Freeze feedback with its controls, then refresh current drafts on return to idle."""
        self._busy = busy
        if busy:
            self._cancel()
        else:
            self.schedule()

    def close(self) -> None:
        """Idempotently stop the owned callback before widget or application destruction."""
        self._closed = True
        self._cancel()
        self._fields.clear()

    def _cancel(self) -> None:
        if self._after_id is not None:
            self.owner.after_cancel(self._after_id)
            self._after_id = None

    def _destroyed(self, event: tk.Event) -> None:
        if event.widget is self.owner:
            self.close()

    @staticmethod
    def _wrap(label: ttk.Label, width: int) -> None:
        size = max(40, width - 4)
        if int(label.cget("wraplength")) != size:
            label.configure(wraplength=size)
