"""Grid scrollbars that reserve space only when their widget can scroll."""

from tkinter import ttk


class AutoScrollbar(ttk.Scrollbar):
    """Hide a gridded scrollbar when the entire corresponding range is visible."""

    def set(self, first: str | float, last: str | float) -> None:
        """Follow the scrolled widget's fractions without changing its contents."""
        if float(first) <= 0 and float(last) >= 1:
            if self.winfo_manager():
                self.grid_remove()
        elif not self.winfo_manager():
            self.grid()
        super().set(first, last)
