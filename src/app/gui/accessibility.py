"""Window-local text sizing, keyboard navigation and contextual help; no data I/O."""

from __future__ import annotations

from collections.abc import Callable
import re
import tkinter as tk
from tkinter import font as tkfont, messagebox, ttk

from .plot_panel import _unbind_owned
from .workflow_actions import SHORTCUT_GUIDE

TEXT_SCALES = (100, 125, 150)
_GUIDE = ("Tab / Shift+Tab: move between controls. Focused controls scroll into view.\n"
          "Alt+1 through Alt+7: select a main tab. Ctrl+Page Up / Page Down: switch "
          "tabs in the focused notebook.\nF1: help for the focused control.\n"
          "Hover a described control briefly for a tooltip. Escape or moving away dismisses it.\n"
          "View > GUI text size: 100%, 125% or 150%, for this session only.\n\n"
          "GUI text size does not change plot fonts, preview dimensions, export DPI, "
          "scientific settings or source files. No pre-run confirmation is added.\n\n" + SHORTCUT_GUIDE)


def describe_control(widget: tk.Misc, title: str, description: str) -> None:
    """Attach static in-memory help to a widget; never inspect its entered value."""
    widget._mz_control_help = (title, description)


class Accessibility:
    """Own reversible UI-only adjustments and bindings on one existing Tk root."""

    def __init__(self, root: tk.Tk, notebook: ttk.Notebook, *,
                 heading: ttk.Label, unavailable: Callable[[], bool]) -> None:
        """Install a View menu and focus/help strip without extra roots or persistence."""
        self.root, self.notebook = root, notebook
        self._unavailable = unavailable
        self._closed = False
        self._tag = f"MZAccess_{id(self)}"
        self._bindings: list[tuple[str, str]] = []
        self._tag_bindings: list[tuple[str, str]] = []
        self._reveal_id: str | None = None
        self._tooltip_id: str | None = None
        self._tooltip: tk.Toplevel | None = None
        self._tooltip_target: tk.Misc | None = None
        self._fonts = [(tkfont.nametofont(name, root=root), int(root.tk.call("font", "configure", name, "-size")))
                       for name in tkfont.names(root=root) if name.startswith("Tk")]
        self._mz_font = tkfont.Font(root=root, font="TkDefaultFont")
        self._mz_font.configure(slant="italic")
        self._fonts.append((self._mz_font, self._mz_font.cget("size")))
        self._heading, self._old_heading_font = heading, heading.cget("font")
        self._heading_font = tkfont.Font(root=root, font=self._old_heading_font)
        self._heading_size = self._heading_font.cget("size")
        heading.configure(font=self._heading_font)
        self.scale = tk.IntVar(root, 100)
        self._percent = 100
        self.notice = tk.StringVar(root, "Keyboard: Tab / Shift+Tab, Alt+1–7 for tabs; F1 for help. View menu: GUI text size.")
        self.footer = ttk.Label(root, textvariable=self.notice, padding=(12, 3), wraplength=750)
        self.footer.grid(row=2, column=0, sticky="ew")
        def wrap_help(event: tk.Event) -> None:
            width = max(100, event.width - 24)
            if int(self.footer.cget("wraplength")) != width:
                self.footer.configure(wraplength=width)
        self.footer.bind("<Configure>", wrap_help)
        self._style = ttk.Style(root)
        self._row_height = int(self._style.lookup("Treeview", "rowheight") or 20)
        self._old_menu = root.cget("menu")
        self.menu = tk.Menu(root, tearoff=False)
        self.view_menu = tk.Menu(self.menu, tearoff=False)
        self.size_menu = tk.Menu(self.view_menu, tearoff=False)
        for percent in TEXT_SCALES:
            self.size_menu.add_radiobutton(label=f"{percent}%", variable=self.scale, value=percent,
                                          command=lambda value=percent: self.set_scale(value))
        self.view_menu.add_cascade(label="GUI text size (session only)", menu=self.size_menu)
        self.tab_menu = tk.Menu(self.view_menu, tearoff=False)
        for index, tab in enumerate(notebook.tabs()):
            self.tab_menu.add_command(label=notebook.tab(tab, "text"), accelerator=f"Alt+{index + 1}",
                                      command=lambda value=index: self.select_tab(value))
            self._bind(f"<Alt-Key-{index + 1}>", lambda event, value=index: self._tab_key(event, value))
        self.view_menu.add_cascade(label="Go to tab", menu=self.tab_menu)
        self.view_menu.add_separator()
        self.view_menu.add_command(label="Keyboard and display help", command=self.show_guide)
        self.menu.add_cascade(label="View", menu=self.view_menu, underline=0)
        root.configure(menu=self.menu)
        self._bind("<F1>", self._help_key)
        self._bind("<Control-Prior>", lambda event: self._cycle_tab(event, -1))
        self._bind("<Control-Next>", lambda event: self._cycle_tab(event, 1))
        self._bind("<Map>", self._mapped)
        for sequence, callback in (("<FocusIn>", self._focused), ("<Enter>", self._hovered),
                                   ("<Leave>", self._dismiss_tooltip), ("<ButtonPress>", self._dismiss_tooltip),
                                   ("<KeyPress>", self._dismiss_tooltip), ("<Unmap>", self._dismiss_tooltip),
                                   ("<Destroy>", self._dismiss_tooltip)):
            self._tag_bindings.append((sequence, root.bind_class(self._tag, sequence, callback)))
        self._attach_tree(root)

    def _bind(self, sequence: str, callback: Callable) -> None:
        self._bindings.append((sequence, self.root.bind(sequence, callback, "+")))

    def _belongs(self, widget: object) -> bool:
        try:
            return isinstance(widget, tk.Misc) and widget.winfo_exists() and widget.winfo_toplevel() == self.root
        except tk.TclError:
            return False

    def _attach_tree(self, widget: tk.Misc) -> None:
        if not self._belongs(widget) or self._tag in widget.bindtags():
            return
        widget.bindtags((*widget.bindtags(), self._tag))
        if isinstance(widget, (ttk.Label, ttk.LabelFrame, ttk.Button, ttk.Checkbutton)):
            text = str(widget.cget("text"))
            if re.search(r"\b(?:m/z|mz)\b", text):
                widget.configure(text=re.sub(r"\bmz\b", "m/z", text))
                if isinstance(widget, ttk.Label):
                    widget.configure(font=self._mz_font)
                else:
                    style = "Scientific." + (widget.cget("style") or widget.winfo_class())
                    ttk.Style(self.root).configure(style, font=self._mz_font)
                    widget.configure(style=style)
        if widget.winfo_class() == "Treeview":
            widget._mz_original_tree_style = widget.cget("style")
            widget.configure(style="MZAccess.Treeview")
        for child in widget.winfo_children():
            self._attach_tree(child)

    def _mapped(self, event: tk.Event) -> None:
        if not self._closed:
            self._attach_tree(event.widget)

    def set_busy(self, busy: bool) -> None:
        """Disable text resizing while a worker or shutdown owns the workspace."""
        if not self._closed:
            if busy:
                self._hide_tooltip()
            self.view_menu.entryconfigure(0, state="disabled" if busy else "normal")
            self.view_menu.entryconfigure(1, state="disabled" if busy else "normal")

    def set_scale(self, percent: int) -> bool:
        """Resize Tk text only from its original baseline; reject busy/invalid requests."""
        if type(percent) is not int or percent not in TEXT_SCALES:
            raise ValueError("GUI text size must be 100, 125 or 150 percent.")
        if self._closed:
            return False
        if self._unavailable():
            # A menu opened while idle can remain posted as a worker starts.
            # Tk radiobuttons change the variable before invoking the command.
            self.scale.set(self._percent)
            return False
        for font, original in self._fonts:
            font.configure(size=(1 if original >= 0 else -1) * max(1, round(abs(original) * percent / 100)))
        self._heading_font.configure(size=round(self._heading_size * percent / 100))
        # Tree row heights do not follow named-font sizes automatically.
        self._style.configure("MZAccess.Treeview", rowheight=max(self._row_height,
                              tkfont.nametofont("TkDefaultFont", root=self.root).metrics("linespace") + 8))
        self.scale.set(percent)
        self._percent = percent
        self.notice.set(f"GUI text: {percent}% (session only). Plot fonts and export DPI are unchanged. View > Go to tab reaches every tab.")
        self._queue_reveal(self.root.focus_get())
        return True

    def select_tab(self, index: int) -> bool:
        """Select an existing main page without applying, saving or changing controls."""
        if self._closed or self._unavailable():
            return False
        tabs = self.notebook.tabs()
        if type(index) is not int or not 0 <= index < len(tabs):
            raise ValueError("Select an existing GUI tab.")
        self.notebook.select(tabs[index])
        self.notebook.focus_set()
        return True

    def _tab_key(self, event: tk.Event, index: int) -> str | None:
        if self._belongs(event.widget):
            self.select_tab(index)
            return "break"
        return None

    def _cycle_tab(self, event: tk.Event, step: int) -> str | None:
        if not self._belongs(event.widget) or self._closed or self._unavailable():
            return None
        widget = event.widget
        while widget != self.root and not isinstance(widget, ttk.Notebook):
            widget = widget.master
        notebook = widget if isinstance(widget, ttk.Notebook) else self.notebook
        tabs = notebook.tabs()
        if tabs:
            notebook.select(tabs[(notebook.index("current") + step) % len(tabs)])
            notebook.focus_set()
        return "break"

    def _description(self, widget: tk.Misc) -> tuple[str, str]:
        explicit = getattr(widget, "_mz_control_help", None)
        if explicit is not None:
            return explicit
        # Caption only, never Entry.get(), Text contents or file-path values.
        if widget.winfo_class() in ("TButton", "TCheckbutton", "TRadiobutton", "TMenubutton"):
            return str(widget.cget("text")) or "Option", "Use Tab / Shift+Tab to focus this control; Space activates it."
        return "GUI control", _GUIDE

    def _focused(self, event: tk.Event) -> None:
        if not self._closed and self._belongs(event.widget):
            self._hide_tooltip()
            title, _ = self._description(event.widget)
            self.notice.set(f"Focus: {title} — F1 for help. Tab / Shift+Tab moves between controls.")
            self._queue_reveal(event.widget)

    def _hovered(self, event: tk.Event) -> None:
        self._hide_tooltip()
        if (not self._hover_help_blocked() and self._belongs(event.widget)
                and getattr(event.widget, "_mz_control_help", None)):
            title, description = self._description(event.widget)
            # Keep the footer compact at large text; F1 supplies complete help.
            brief = description if len(description) <= 100 else description[:97] + "…"
            self.notice.set(f"{title}: {brief} (Focus + F1 for full help.)")
            self._tooltip_target = event.widget
            self._tooltip_id = self.root.after(550, self._show_tooltip)

    def _hover_help_blocked(self) -> bool:
        # Native combobox popdowns are Tcl-only widgets: Tkinter.grab_current()
        # can raise KeyError while resolving them. Check the raw Tcl grab instead.
        # A competing Toplevel must never cover or interrupt an open choice list.
        if self._closed or self._unavailable():
            return True
        try:
            return bool(self.root.tk.call("grab", "current"))
        except tk.TclError:
            return True

    def _dismiss_tooltip(self, event: tk.Event) -> None:
        # An owned additive binding never consumes native editing/scrolling events.
        self._hide_tooltip()

    def _hide_tooltip(self) -> None:
        if self._tooltip_id is not None:
            self.root.after_cancel(self._tooltip_id)
            self._tooltip_id = None
        if self._tooltip is not None:
            tooltip, self._tooltip = self._tooltip, None
            tooltip.destroy()
        self._tooltip_target = None

    def _show_tooltip(self) -> None:
        self._tooltip_id = None
        target = self._tooltip_target
        if (self._hover_help_blocked() or not self._belongs(target) or
                not target.winfo_ismapped()):
            self._tooltip_target = None
            return
        # A parented, non-focusable popup, never another Tk root or a modal grab.
        title, description = self._description(target)
        popup = tk.Toplevel(self.root, takefocus=False)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.transient(self.root)
        self._tooltip = popup
        label = ttk.Label(popup, text=f"{title}\n{description}", padding=10,
                          wraplength=360, relief="solid", borderwidth=1)
        label.pack()
        popup.update_idletasks()
        # Idle layout handlers may have dismissed this tip or opened another
        # native control. Recheck before mapping the newly prepared window.
        if self._tooltip is not popup or self._hover_help_blocked():
            self._hide_tooltip()
            return
        x = min(target.winfo_rootx() + 12, self.root.winfo_screenwidth() - popup.winfo_reqwidth() - 8)
        y = min(target.winfo_rooty() + target.winfo_height() + 4,
                self.root.winfo_screenheight() - popup.winfo_reqheight() - 8)
        popup.geometry(f"+{max(0, x)}+{max(0, y)}")
        popup.deiconify()

    def _queue_reveal(self, widget: tk.Misc | None) -> None:
        if self._reveal_id is not None:
            self.root.after_cancel(self._reveal_id)
            self._reveal_id = None
        if self._belongs(widget) and not getattr(widget, "_mz_no_focus_scroll", False):
            self._reveal_id = self.root.after_idle(lambda: self._reveal(widget))

    def _reveal(self, target: tk.Misc, remaining: int = 2) -> None:
        self._reveal_id = None
        if (self._closed or not self._belongs(target) or not target.winfo_ismapped()
                or getattr(target, "_mz_no_focus_scroll", False)):
            return
        try:
            ancestor = target.master
            while ancestor is not None and ancestor != self.root:
                if ancestor.winfo_class() == "Canvas" and ancestor.cget("scrollregion"):
                    region = tuple(float(v) for v in ancestor.tk.splitlist(ancestor.cget("scrollregion")))
                    for axis, offset in (("y", 1), ("x", 0)):
                        if not ancestor.cget(axis + "scrollcommand"):
                            continue
                        screen = "winfo_rooty" if axis == "y" else "winfo_rootx"
                        dimension = "winfo_height" if axis == "y" else "winfo_width"
                        start = getattr(target, screen)() - getattr(ancestor, screen)()
                        size, viewport = getattr(target, dimension)(), getattr(ancestor, dimension)()
                        shift = start - 4 if start < 4 else max(0, start + min(size, viewport - 8) + 4 - viewport)
                        extent = region[offset + 2] - region[offset]
                        if shift and extent > 0:
                            first = getattr(ancestor, axis + "view")()[0]
                            getattr(ancestor, axis + "view_moveto")(first + shift / extent)
                ancestor = ancestor.master
            # Font/help wrapping can resize the viewport after this idle pass.
            # Two bounded follow-ups let geometry settle; no perpetual timer or
            # response to manual wheel scrolling is installed.
            if remaining:
                self._reveal_id = self.root.after_idle(lambda: self._reveal(target, remaining - 1))
        except (tk.TclError, KeyError):
            pass  # A queued focus event may outlive replaced controls.

    def _help_key(self, event: tk.Event) -> str | None:
        if not self._closed and self._belongs(event.widget):
            self._hide_tooltip()
            title, description = self._description(event.widget)
            messagebox.showinfo(title, description, parent=self.root)
            return "break"
        return None

    def show_guide(self) -> None:
        """Show static navigation guidance in an explicitly requested parented dialog."""
        if not self._closed:
            messagebox.showinfo("Keyboard and display help", _GUIDE, parent=self.root)

    def close(self) -> None:
        """Remove owned bindings and restore root-local fonts/menu, without file I/O."""
        if self._closed:
            return
        self._closed = True
        self._hide_tooltip()
        if self._reveal_id is not None:
            self.root.after_cancel(self._reveal_id)
            self._reveal_id = None
        for sequence, identifier in self._bindings:
            _unbind_owned(self.root, sequence, identifier)
        for sequence, identifier in self._tag_bindings:
            self.root.unbind_class(self._tag, sequence)
            self.root.deletecommand(identifier)

        def detach(widget: tk.Misc) -> None:
            widget.bindtags(tuple(tag for tag in widget.bindtags() if tag != self._tag))
            if hasattr(widget, "_mz_original_tree_style"):
                widget.configure(style=widget._mz_original_tree_style)
            for child in widget.winfo_children():
                detach(child)

        detach(self.root)
        for font, original in self._fonts:
            font.configure(size=original)
        self._heading.configure(font=self._old_heading_font)
        self.root.configure(menu=self._old_menu)
        self.menu.destroy()
        self.footer.destroy()
