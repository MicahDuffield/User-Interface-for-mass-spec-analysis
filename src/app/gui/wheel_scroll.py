"""Pointer-local wheel scrolling for custom and native Tk views; no file/data I/O."""

from __future__ import annotations

import math
import tkinter as tk

from .plot_panel import _unbind_owned


class WheelRouter:
    """Route gestures before widget defaults, without global bindings or setting edits.

    A private bind tag on this window's widgets precedes Tk/Matplotlib handlers.
    The innermost view under the pointer scrolls first; at its edge the enclosing
    view may scroll. New/replaced widgets join when mapped. Dialogs are excluded.
    """

    def __init__(self, root: tk.Tk) -> None:
        """Install owned UI-only bindings on one existing application window."""
        self.root = root
        self._tag = f"MZWheel_{id(self)}"
        self._system = str(root.tk.call("tk", "windowingsystem"))
        self._closed = False
        self._key: tuple[str, str] | None = None
        self._remainder = 0.0
        self._bindings: list[tuple[str, str]] = []
        for sequence in ("<MouseWheel>", "<Shift-MouseWheel>", "<Button-4>", "<Button-5>",
                         "<Shift-Button-4>", "<Shift-Button-5>"):
            identifier = root.bind_class(self._tag, sequence, self._wheel)
            self._bindings.append((sequence, identifier))
        self._map_binding = root.bind("<Map>", self._mapped, "+")
        self._attach_tree(root)

    def _attach_tree(self, widget: tk.Misc) -> None:
        if widget.winfo_toplevel() != self.root:
            return
        tags = widget.bindtags()
        if self._tag in tags:
            return  # Later child Map events attach new controls individually.
        widget.bindtags((self._tag, *tags))
        for child in widget.winfo_children():
            self._attach_tree(child)

    def _mapped(self, event: tk.Event) -> None:
        if self._closed or not isinstance(event.widget, tk.Misc):
            return
        try:
            self._attach_tree(event.widget)
        except tk.TclError:
            pass  # A queued Map can refer to an already-replaced panel.

    def _ticks(self, event: tk.Event) -> float:
        if getattr(event, "num", None) in (4, 5):
            return -1.0 if event.num == 4 else 1.0
        try:
            delta = float(event.delta)
        except (AttributeError, TypeError, ValueError):
            return 0.0
        if not math.isfinite(delta):
            return 0.0
        ticks = -delta / (1.0 if self._system == "aqua" else 120.0)
        return max(-20.0, min(20.0, ticks))

    def _view(self, widget: tk.Misc, axis: str) -> tuple[float, float] | None:
        kind = widget.winfo_class()
        if kind == "Canvas":
            # The inner Matplotlib canvas has no scroll commands. Its parent
            # viewport does; do not confuse figure events with viewport motion.
            if not widget.cget(axis + "scrollcommand") or not widget.cget("scrollregion"):
                return None
        elif kind not in ("Text", "Listbox", "Treeview"):
            return None
        return tuple(float(value) for value in getattr(widget, axis + "view")())

    def _scroll(self, widget: tk.Misc, axis: str, ticks: float, first: float) -> None:
        canvas = widget.winfo_class() == "Canvas"
        key = (str(widget), axis)
        amount = ticks * (48.0 if canvas else 3.0)
        if key != self._key or amount * self._remainder < 0:
            self._remainder = 0.0
        self._key = key
        amount += self._remainder
        steps = math.trunc(amount)
        self._remainder = amount - steps
        if not steps:
            return
        if canvas:
            region = tuple(float(value) for value in widget.tk.splitlist(widget.cget("scrollregion")))
            index = 0 if axis == "x" else 1
            extent = region[index + 2] - region[index]
            if extent > 0:
                getattr(widget, axis + "view_moveto")(first + steps / extent)
        else:
            getattr(widget, axis + "view_scroll")(steps, "units")

    def _wheel(self, event: tk.Event) -> str | None:
        if self._closed:
            return None
        ticks = self._ticks(event)
        if not ticks:
            return None
        try:
            hovered = self.root.winfo_containing(event.x_root, event.y_root)
            if hovered is None or hovered.winfo_toplevel() != self.root:
                self._key, self._remainder = None, 0.0
                return None
            # Closed combo/spin controls must not change scientific values just
            # because their parent view has reached its scrolling boundary.
            consume = hovered.winfo_class() in ("TCombobox", "Spinbox", "TSpinbox")
            axis = "x" if int(event.state) & 1 else "y"
            widget = hovered
            while widget is not None:
                view = self._view(widget, axis)
                if view is not None:
                    consume = True
                    first, last = view
                    if (ticks < 0 and first > 1e-9) or (ticks > 0 and last < 1.0 - 1e-9):
                        self._scroll(widget, axis, ticks, first)
                        return "break"
                if widget == self.root:
                    break
                widget = widget.master
            self._key, self._remainder = None, 0.0
            return "break" if consume else None
        except (tk.TclError, KeyError):
            # Native dialog/popdown windows need not have Python widget objects;
            # leave their normal handlers alone. No app-global wheel binding.
            self._key, self._remainder = None, 0.0
            return None

    def close(self) -> None:
        """Remove only this router's tags/commands; retain other Tk/plot bindings."""
        if self._closed:
            return
        self._closed = True
        _unbind_owned(self.root, "<Map>", self._map_binding)
        for sequence, identifier in self._bindings:
            self.root.unbind_class(self._tag, sequence)
            self.root.deletecommand(identifier)
        self._bindings.clear()

        def detach(widget: tk.Misc) -> None:
            widget.bindtags(tuple(tag for tag in widget.bindtags() if tag != self._tag))
            for child in widget.winfo_children():
                detach(child)

        detach(self.root)
        self._key, self._remainder = None, 0.0
