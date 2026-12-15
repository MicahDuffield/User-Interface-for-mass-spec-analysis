"""Small UI-only guards against redundant layout and display updates."""

from collections.abc import Callable
import tkinter as tk


def set_text(variable: tk.Variable, value: str) -> None:
    """Avoid notifying Tk when a polled status string has not changed."""
    if variable.get() != value:
        variable.set(value)


def configure_changed(widget: tk.Widget, **options: object) -> None:
    """Preserve transient widget states when configured options already match."""
    changed = {key: value for key, value in options.items() if str(widget.cget(key)) != str(value)}
    if changed:
        widget.configure(**changed)


class CanvasLayout:
    """Ignore position-only events; combine genuine size changes within 16 ms.

    The first pass is immediate. Later passes use current requested/actual sizes,
    never a captured event position. This class never moves a viewport or edits
    controls, settings, figures, or files.
    """

    def __init__(self, owner: tk.Widget, canvas: tk.Canvas, body: tk.Widget,
                 apply: Callable[[], None], *, delay_ms: int = 16) -> None:
        self.owner, self.canvas, self.body, self.apply = owner, canvas, body, apply
        self.delay_ms = delay_ms
        self._geometry = None
        self._pending = None
        self._closed = False
        owner.bind("<Destroy>", self._destroyed, "+")

    def geometry(self) -> tuple[int, ...]:
        return (self.canvas.winfo_width(), self.canvas.winfo_height(),
                self.body.winfo_width(), self.body.winfo_height(),
                self.body.winfo_reqwidth(), self.body.winfo_reqheight())

    def request(self, event: tk.Event | None = None) -> None:
        if self._closed or self._pending is not None or self.geometry() == self._geometry:
            return
        if self._geometry is None or not self.delay_ms:
            self.flush()
        else:
            self._pending = self.owner.after(self.delay_ms, self.flush)

    def flush(self) -> None:
        if self._pending is not None:
            self.owner.after_cancel(self._pending)
            self._pending = None
        if self._closed:
            return
        geometry = self.geometry()
        if geometry != self._geometry:
            self._geometry = geometry
            self.apply()

    def _destroyed(self, event: tk.Event) -> None:
        if event.widget is self.owner:
            self.close()

    def close(self) -> None:
        self._closed = True
        if self._pending is not None:
            self.owner.after_cancel(self._pending)
            self._pending = None
