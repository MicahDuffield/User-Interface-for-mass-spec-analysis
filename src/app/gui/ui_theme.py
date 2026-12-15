"""Session-only GUI colors, isolated from scientific canvases and application data."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import TYPE_CHECKING

from .plot_panel import _unbind_owned

if TYPE_CHECKING:
    from .main_window import MainWindow


_PALETTES = {
    "Light": dict(bg="#f1f3f5", field="#ffffff", fg="#20242b", muted="#505966",
                  select="#245faa", border="#adb5bf", active="#dde5ee", error="#9b2c16",
                  invalid="#fff2ec", warning="#805300", safe="#36543a"),
    "Dark": dict(bg="#20242b", field="#2b313b", fg="#f0f3f7", muted="#bdc5d0",
                 select="#285fa2", border="#667181", active="#3e4958", error="#ffb4a3",
                 invalid="#4b2925", warning="#f5ce7c", safe="#b0dbb4"),
}


class UITheme:
    """Own Light/Dark menus and native-widget colors without persisted preferences."""

    def __init__(self, window: MainWindow) -> None:
        """Create private built-in-clam themes and a window-local Map handler."""
        self.window, self.root = window, window.root
        self._closed = False
        self._busy = False
        self.current = "Light"
        self.choice = tk.StringVar(self.root, self.current)
        self.style = ttk.Style(self.root)
        self._names = {name: f"MZ_{id(self)}_{name}" for name in _PALETTES}
        for name, palette in _PALETTES.items():
            self.style.theme_create(self._names[name], parent="clam", settings=self._settings(palette))
        self.menu = tk.Menu(window.accessibility.view_menu, tearoff=False)
        for name in _PALETTES:
            self.menu.add_radiobutton(label=name, value=name, variable=self.choice,
                                     command=lambda value=name: self.set_theme(value))
        window.accessibility.view_menu.add_cascade(label="GUI theme (session only)", menu=self.menu)
        self._map_bindings: list[tuple[tk.Misc, str]] = []
        self.watch(self.root)
        self.set_theme("Light")

    @staticmethod
    def _settings(p: dict[str, str]) -> dict:
        selected = [("selected", p["select"])]
        return {
            ".": {"configure": dict(background=p["bg"], foreground=p["fg"],
                    fieldbackground=p["field"], bordercolor=p["border"],
                    lightcolor=p["bg"], darkcolor=p["border"], troughcolor=p["field"],
                    selectbackground=p["select"], selectforeground="#ffffff", arrowcolor=p["fg"], font="TkDefaultFont"),
                  "map": {"foreground": [("disabled", p["muted"])],
                          "background": [("active", p["active"])]}},
            "TButton": {"configure": {"borderwidth": 2, "relief": "raised", "padding": (8, 5),
                                      "bordercolor": p["fg"], "lightcolor": p["border"], "darkcolor": p["fg"]},
                        "map": {"relief": [("pressed", "sunken"), ("!pressed", "raised")],
                                "bordercolor": [("disabled", p["border"]), ("!disabled", p["fg"])]}},
            "TEntry": {"map": {"fieldbackground": [("readonly", p["bg"]), ("disabled", p["bg"])],
                                  "foreground": [("disabled", p["muted"])]}},
            "TCombobox": {"configure": {"arrowcolor": p["fg"]},
                          "map": {"fieldbackground": [("readonly", p["field"])],
                                  "foreground": [("disabled", p["muted"]), ("readonly", p["fg"])],
                                  "selectbackground": [("readonly", p["select"])],
                                  "selectforeground": [("readonly", "#ffffff")]}},
            "TNotebook.Tab": {"map": {"background": [("selected", p["field"]), ("active", p["active"])]}},
            "Treeview": {"configure": {"background": p["field"], "fieldbackground": p["field"]},
                         "map": {"background": selected, "foreground": [("selected", "#ffffff")]}},
            "TCheckbutton": {"configure": {"indicatorbackground": p["field"], "indicatorforeground": p["fg"]}},
            "D2Feedback.TEntry": {"map": {"foreground": [("disabled", p["muted"]), ("invalid", p["error"])],
                    "fieldbackground": [("disabled", p["bg"]), ("invalid", p["invalid"]), ("readonly", p["bg"])]}},
            "D2Feedback.TCombobox": {"map": {"foreground": [("disabled", p["muted"]), ("invalid", p["error"]), ("readonly", p["fg"])],
                    "fieldbackground": [("disabled", p["bg"]), ("invalid", p["invalid"]), ("readonly", p["field"])]}},
            "D2Error.TLabel": {"configure": {"foreground": p["error"]}},
            "D2Warning.TLabel": {"configure": {"foreground": p["warning"]}},
            "HelpHint.TLabel": {"configure": {"foreground": p["muted"]}},
            "SourceSafe.TLabel": {"configure": {"foreground": p["safe"]}},
        }

    def _available(self) -> bool:
        w = self.window
        if self._closed or self._busy or w.closed or w.accessibility._closed or w._clean_closing:
            return False
        if w.analysis_tab.runner.busy or w.analysis_tab.closing or w.analysis_tab.export_choices.active:
            return False
        try:
            return self.root.grab_current() in (None, self.menu, w.accessibility.view_menu, w.accessibility.menu)
        except (KeyError, tk.TclError):
            return False

    def set_theme(self, name: str) -> bool:
        """Switch only GUI colors when idle; keep fonts, tree row height and plot pixels."""
        if name not in _PALETTES:
            raise ValueError("GUI theme must be Light or Dark.")
        if not self._available():
            if not self._closed:
                self.choice.set(self.current)
            return False
        if self.style.theme_use() != self._names[name]:
            rowheight = self.style.lookup("MZAccess.Treeview", "rowheight")
            self.style.theme_use(self._names[name])
            if rowheight:
                self.style.configure("MZAccess.Treeview", rowheight=rowheight)
        self.current = name
        self.choice.set(name)
        for owner, _ in self._map_bindings:
            self.paint(owner)
        return True

    def watch(self, owner: tk.Misc) -> None:
        """Theme a specifically owned root/help window and its future mapped children."""
        if not self._closed and not any(item is owner for item, _ in self._map_bindings):
            self._map_bindings.append((owner, owner.bind("<Map>", self._mapped, "+")))
            self.paint(owner)

    def unwatch(self, owner: tk.Misc) -> None:
        """Remove only our Map callback before the owned popup is destroyed."""
        for item, binding in tuple(self._map_bindings):
            if item is owner:
                _unbind_owned(item, "<Map>", binding)
                self._map_bindings.remove((item, binding))

    def paint(self, widget: tk.Misc) -> None:
        """Color native controls in an owned subtree, excluding the complete plot viewport."""
        if self._closed:
            return
        try:
            owners = tuple(owner for owner, _ in self._map_bindings)
            menu_owner = widget
            while isinstance(menu_owner, tk.Menu):
                menu_owner = menu_owner.master
            if menu_owner.winfo_toplevel() not in owners:
                return
            ancestor = widget
            while ancestor is not None:
                if getattr(ancestor, "_mz_theme_exempt", False):
                    return
                ancestor = ancestor.master
            p = _PALETTES[self.current]
            if isinstance(widget, ttk.Widget) and str(widget.cget("style")).startswith("Scientific."):
                self.style.configure(widget.cget("style"), font=self.window.accessibility._mz_font)
            if isinstance(widget, (tk.Tk, tk.Toplevel, tk.Canvas)):
                widget.configure(background=p["bg"])
            elif isinstance(widget, (tk.Text, tk.Listbox)):
                options = dict(background=p["field"], foreground=p["fg"],
                               selectbackground=p["select"], selectforeground="#ffffff",
                               highlightbackground=p["border"], highlightcolor=p["select"])
                if isinstance(widget, tk.Text):
                    options["insertbackground"] = p["fg"]
                else:
                    options["disabledforeground"] = p["muted"]
                widget.configure(**options)
            elif isinstance(widget, tk.Menu):
                widget.configure(background=p["bg"], foreground=p["fg"],
                                 activebackground=p["select"], activeforeground="#ffffff",
                                 disabledforeground=p["muted"])
            for child in widget.winfo_children():
                self.paint(child)
        except tk.TclError:
            return  # A destroyed popup or native Tcl-only child is not ours to manage.

    def _mapped(self, event: tk.Event) -> None:
        if isinstance(event.widget, tk.Misc):
            self.paint(event.widget)

    def set_busy(self, busy: bool) -> None:
        """Disable the selector while the shared worker owns the workspace."""
        self._busy = busy
        if not self._closed and not self.window.accessibility._closed:
            for index in range(2):
                self.menu.entryconfigure(index, state="disabled" if busy else "normal")

    def close(self) -> None:
        """Detach owned callbacks; root teardown destroys private menus/themes normally."""
        for owner, _ in tuple(self._map_bindings):
            self.unwatch(owner)
        self._closed = True
