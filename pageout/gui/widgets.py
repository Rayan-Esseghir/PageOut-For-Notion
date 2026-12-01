"""GUI Widgets for the PageOut application.

Contains reusable, consistently styled widgets, scrolling containers,
and global mouse-wheel routing.
"""

import re
import sys
import tkinter as tk
from tkinter import colorchooser, filedialog, ttk
from typing import Any, Callable, List, Optional, Tuple

from pageout.core.config import FONT_CATALOG, SAME_AS_BODY
from pageout.gui.theme import FONT_CATEGORY, GOOGLE_FONTS

try:
    from pageout.gui.i18n import get_string as _
except Exception:
    def _(key: str) -> str:
        return key


_EV_CONFIGURE = "<Configure>"
_EV_MAP = "<Map>"
_EV_WHEEL = "<MouseWheel>"
_EV_BTN4 = "<Button-4>"
_EV_BTN5 = "<Button-5>"
_EV_ENTER = "<Enter>"
_EV_LEAVE = "<Leave>"
_EV_BPRESS = "<ButtonPress>"
_EV_ESC = "<Escape>"
_EV_RET = "<Return>"
_EV_CLICK = "<Button-1>"
_EV_DCLICK = "<Double-Button-1>"


def _sync_canvas_scrollregion(canvas: tk.Canvas, inner: Optional[tk.Misc] = None) -> None:
    """Keep a scrollable Canvas scrollregion accurate so scrollbar & wheel always work."""
    try:
        if not canvas.winfo_exists():
            return
        bbox = canvas.bbox("all")
        req_w = max(canvas.winfo_width(), 1)
        req_h = 1
        if inner is not None and inner.winfo_exists():
            req_w = max(req_w, inner.winfo_reqwidth())
            req_h = max(req_h, inner.winfo_reqheight())
        if bbox:
            req_w = max(req_w, bbox[2])
            req_h = max(req_h, bbox[3])
        canvas.configure(scrollregion=(0, 0, req_w, req_h))
        if canvas.winfo_height() > 1 and req_h <= canvas.winfo_height():
            canvas.yview_moveto(0.0)
    except Exception:
        pass


class ScrollFrame(ttk.Frame):
    """A vertically scrollable page with a guaranteed right-hand scrollbar."""

    def __init__(self, parent):
        super().__init__(parent)
        bg = ttk.Style().lookup("TFrame", "background") or "#ffffff"
        self.canvas = tk.Canvas(
            self,
            highlightthickness=0,
            borderwidth=0,
            bg=bg,
            yscrollincrement=20,
        )
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        # Pack right scrollbar FIRST so it is always visible even when window shrinks
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self._wheel_canvas = self.canvas
        self.canvas._wheel_canvas = self.canvas
        self.inner._wheel_canvas = self.canvas
        self.canvas._scroll_inner = self.inner

        self.inner.bind(_EV_CONFIGURE, self._sync_scrollregion, add="+")
        self.inner.bind(_EV_MAP, self._sync_scrollregion, add="+")
        self.canvas.bind(_EV_CONFIGURE, self._on_canvas_configure, add="+")

    def _sync_scrollregion(self, _event=None):
        _sync_canvas_scrollregion(self.canvas, self.inner)

    def _on_canvas_configure(self, event):
        try:
            if event.width > 1:
                self.canvas.itemconfigure(self._win, width=event.width)
        except Exception:
            pass
        self._sync_scrollregion()


class CheckList(ttk.Frame):
    """A scrollable list with unified ttk checkboxes and a right-hand scrollbar."""

    def __init__(
        self,
        parent,
        height=190,
        empty_text="Nothing loaded yet ? click Load above, or export directly to include all.",
    ):
        super().__init__(parent)
        self.empty_text = empty_text
        bg = ttk.Style().lookup("TFrame", "background") or "#ffffff"
        self.canvas = tk.Canvas(
            self,
            height=height,
            highlightthickness=1,
            highlightbackground="#d1d5db",
            highlightcolor="#2563eb",
            bg=bg,
            yscrollincrement=20,
        )
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        self.scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self._wheel_canvas = self.canvas
        self.canvas._wheel_canvas = self.canvas
        self.inner._wheel_canvas = self.canvas
        self.canvas._scroll_inner = self.inner

        self.inner.bind(_EV_CONFIGURE, self._sync_scrollregion, add="+")
        self.canvas.bind(_EV_CONFIGURE, self._on_canvas_configure, add="+")

        self.vars, self.labels, self._checkbuttons = [], [], []
        self.info = tk.StringVar()
        self.set_items([])

    def _sync_scrollregion(self, _event=None):
        _sync_canvas_scrollregion(self.canvas, self.inner)

    def _on_canvas_configure(self, event):
        try:
            if event.width > 1:
                self.canvas.itemconfigure(self._win, width=event.width)
                wrap = max(120, event.width - 36)
                for cb in self._checkbuttons:
                    cb.configure(wraplength=wrap)
        except Exception:
            pass
        self._sync_scrollregion()

    def _update(self, *_):
        n = sum(1 for v in self.vars if v.get())
        self.info.set(f"{n} of {len(self.vars)} selected" if self.vars else "")

    def set_items(self, labels, checked=True):
        for w in self.inner.winfo_children():
            w.destroy()
        self.vars, self.labels, self._checkbuttons = [], list(labels), []
        if not labels:
            ttk.Label(self.inner, text=self.empty_text, style="Hint.TLabel", anchor="w", wraplength=420).pack(
                fill="x", padx=10, pady=10
            )
        for lab in labels:
            v = tk.BooleanVar(value=checked)
            v.trace_add("write", self._update)
            self.vars.append(v)
            cb = ttk.Checkbutton(
                self.inner,
                text=lab,
                variable=v,
                style="Checklist.TCheckbutton",
                cursor="hand2",
            )
            cb.pack(fill="x", padx=2, pady=0)
            self._checkbuttons.append(cb)
        self.canvas.yview_moveto(0)
        self._sync_scrollregion()
        self._update()

    def select_all(self, flag=True):
        for v in self.vars:
            v.set(flag)

    def selected_indices(self):
        return [i for i, v in enumerate(self.vars) if v.get()]

    def selected_labels(self):
        return [self.labels[i] for i in self.selected_indices()]


_GENERIC_FONT_ALIAS = {"Sans-serif": "Helvetica", "Serif": "Times", "Monospace": "Courier"}


class FontPicker(tk.Toplevel):
    """Font chooser where every font name is shown in its own typeface."""

    SAMPLE = "The quick brown fox jumps over the lazy dog 0123456789"

    def __init__(
        self,
        app,
        current,
        allow_same,
        on_pick,
        favorites: Optional[List[str]] = None,
        recent: Optional[List[str]] = None,
    ):
        super().__init__(app.root)
        self.app, self.on_pick, self.current = app, on_pick, current
        self.favorites = favorites or []
        self.recent = recent or []
        self.allow_same = allow_same
        self.title(_("choose_font"))
        self.geometry("560x650")
        self.transient(app.root)
        self.bind(_EV_ESC, lambda _e: self.destroy())
        self.bind(_EV_RET, lambda _e: self.use())

        self.sections = []
        names = ([SAME_AS_BODY] if allow_same else []) + ["Sans-serif", "Serif", "Monospace"]
        self.sections.append(("Generic", names))
        if self.favorites:
            self.sections.append((_("font_favorites"), self.favorites))
        if self.recent:
            self.sections.append((_("font_recent"), self.recent))

        cat = [n for n, _, _ in FONT_CATALOG]
        self.sections.append(
            ("Recommended  (grey = not installed on this PC; Google Fonts need the option in the Design tab)", cat)
        )
        self.sections.append(
            ("Installed on this PC", [f for f in app.font_values if f not in cat and f not in _GENERIC_FONT_ALIAS])
        )

        self._build_ui()
        self.chosen = current
        self.fill()
        self._center_over_parent()
        self.grab_set()

    def _center_over_parent(self):
        self.update_idletasks()
        root = self.app.root
        x = root.winfo_rootx() + (root.winfo_width() - self.winfo_width()) // 2
        y = root.winfo_rooty() + (root.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{max(20, x)}+{max(20, y)}")

    def _build_ui(self):
        top = ttk.Frame(self)
        top.pack(fill="x", padx=14, pady=(12, 6))
        ttk.Label(top, text=_("font_search")).pack(side="left")
        self.q = tk.StringVar()
        ent = ttk.Entry(top, textvariable=self.q)
        ent.pack(side="left", fill="x", expand=True, padx=6)
        ent.focus_set()
        ttk.Button(top, text="?", width=3, style="App.TButton", command=lambda: self.q.set("")).pack(side="left")
        self.q.trace_add("write", lambda *_: self.fill())

        mid = ttk.Frame(self)
        mid.pack(fill="both", expand=True, padx=14, pady=4)
        self.txt = tk.Text(
            mid,
            wrap="none",
            cursor="hand2",
            bg="#ffffff",
            relief="solid",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground="#d1d5db",
            highlightcolor="#2563eb",
            padx=6,
            pady=4,
            spacing1=3,
            spacing3=3,
        )
        sb = ttk.Scrollbar(mid, command=self.txt.yview)
        self.txt.config(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt.pack(side="left", fill="both", expand=True)
        self.txt.tag_configure("head", font=("", 9, "bold"), foreground="#6b7280", spacing1=8)
        self.txt.tag_configure("pick", background="#dbeafe", foreground="#1e3a8a")
        self.txt.tag_configure("web", foreground="#8a8f98")
        self.txt.tag_configure("fav", foreground="#d97706")
        self.txt.bind(_EV_CLICK, self.on_click)
        self.txt.bind(_EV_DCLICK, lambda e: (self.on_click(e), self.use()))

        preview_frame = ttk.Frame(self)
        preview_frame.pack(fill="x", padx=14, pady=(6, 4))
        ttk.Label(preview_frame, text=_("font_preview"), style="Section.TLabel").pack(anchor="w")

        self.preview = tk.Label(
            preview_frame,
            text=self.SAMPLE,
            bg="#ffffff",
            relief="solid",
            borderwidth=1,
            height=2,
            wraplength=520,
        )
        self.preview.pack(fill="x", pady=4)

        size_frame = ttk.Frame(preview_frame)
        size_frame.pack(fill="x", pady=2)
        ttk.Label(size_frame, text=_("font_size_label")).pack(side="left")
        self.size_var = tk.IntVar(value=12)
        size_spin = ttk.Spinbox(
            size_frame, from_=8, to=72, textvariable=self.size_var, width=5, command=self._update_preview_size
        )
        size_spin.pack(side="left", padx=6)
        self.size_var.trace_add("write", lambda *_: self._update_preview_size())

        bt = ttk.Frame(self)
        bt.pack(fill="x", padx=14, pady=(6, 12))
        ttk.Button(bt, text=_("use_this_font"), style="Accent.TButton", command=self.use).pack(side="right")
        ttk.Button(bt, text=_("cancel_font"), style="App.TButton", command=self.destroy).pack(
            side="right", padx=(0, 6)
        )

    def _update_preview_size(self):
        fam = self.family_for(self.chosen) if self.chosen else None
        try:
            size = int(self.size_var.get())
        except Exception:
            size = 12
        self.preview.config(font=(fam, size) if fam else ("", size))

    def family_for(self, name):
        fam = _GENERIC_FONT_ALIAS.get(name, name)
        return fam if (fam in self.app.installed or fam in _GENERIC_FONT_ALIAS.values()) else None

    def fill(self):
        q = self.q.get().strip().lower()
        t = self.txt
        t.config(state="normal")
        t.delete("1.0", "end")
        self.lines = {}
        n = 0
        for title, items in self.sections:
            items = [x for x in items if q in x.lower()]
            if not items:
                continue
            t.insert("end", title + "\n", "head")
            for name in items:
                tag = "f%d" % n
                n += 1
                fam = self.family_for(name)
                tags = [tag]
                if name in self.favorites:
                    tags.append("fav")
                if fam:
                    t.tag_configure(tag, font=(fam, 13))
                    t.insert("end", "  " + name + "\n", tuple(tags))
                else:
                    t.tag_configure(tag, font=("", 11))
                    tags.append("web")
                    t.insert("end", "  " + name + "\n", tuple(tags))
                self.lines[int(t.index("end-2l").split(".")[0])] = name
        t.config(state="disabled")
        self.mark()

    def mark(self):
        self.txt.tag_remove("pick", "1.0", "end")
        for ln, name in self.lines.items():
            if name == self.chosen:
                self.txt.tag_add("pick", f"{ln}.0", f"{ln}.end+1c")
                self.txt.see(f"{ln}.0")
        self._update_preview_size()

    def on_click(self, e):
        ln = int(self.txt.index(f"@{e.x},{e.y}").split(".")[0])
        if ln in self.lines:
            self.chosen = self.lines[ln]
            self.mark()
        return "break"

    def use(self):
        if self.chosen:
            if self.chosen not in self.recent:
                self.recent.insert(0, self.chosen)
                self.recent = self.recent[:10]
            self.on_pick(self.chosen)
        self.destroy()


class Frame(ttk.Frame):
    """Base frame with common grid helpers."""

    def __init__(self, parent=None, **kwargs):
        super().__init__(parent, **kwargs)
        try:
            self.configure(style="TFrame")
        except Exception:
            pass

    def add_label(self, row: int, column: int, text: str, **kwargs) -> ttk.Label:
        label = ttk.Label(self, text=text)
        label.grid(row=row, column=column, sticky="ne", padx=(0, 12), pady=kwargs.get("pady", 4))
        return label

    def add_widget(
        self,
        row: int,
        column: int,
        widget: Any,
        sticky: str = "we",
        pady: int = 4,
        padx: int = 8,
        narrow: bool = False,
    ) -> Any:
        widget.grid(row=row, column=column, sticky=sticky, padx=padx, pady=pady)
        if narrow:
            widget._narrow = True
        return widget

    def add_separator(self, row: int, column: int, columnspan: int = 2, **kwargs):
        ttk.Separator(self, orient="horizontal").grid(
            row=row,
            column=0,
            columnspan=columnspan,
            sticky="we",
            padx=kwargs.get("padx", 8),
            pady=kwargs.get("pady", 8),
        )

    def add_section_label(self, row: int, text: str) -> ttk.Label:
        label = ttk.Label(self, text=text, style="Section.TLabel")
        label.grid(row=row, column=0, columnspan=2, sticky="w", padx=8, pady=(10, 2))
        return label


class SidebarNav(ttk.Frame):
    """Sidebar navigation widget."""

    def __init__(
        self, parent, items: List[Tuple[str, str]], command: Callable = None, on_select: Callable = None, **kwargs
    ):
        super().__init__(parent, **kwargs)
        self.items = items
        self.command = command or on_select
        self.current_key = None
        self.buttons = {}
        self._build()

    def _build(self):
        for key, label in self.items:
            btn = ttk.Button(
                self,
                text=label,
                style="Sidebar.TButton",
                cursor="hand2",
                command=lambda k=key: self._on_select(k),
            )
            btn.pack(fill="x", padx=4, pady=2)
            self.buttons[key] = btn

    def _on_select(self, key: str):
        if key == self.current_key:
            return
        self.current_key = key
        self._update_selection()
        if self.command:
            self.command(key)

    def _update_selection(self):
        for key, btn in self.buttons.items():
            if key == self.current_key:
                btn.state(["pressed"])
            else:
                btn.state(["!pressed"])

    def select(self, key: str):
        if key in self.buttons:
            self._on_select(key)

    def set_active(self, key: str):
        self.select(key)

    def get_selection(self) -> Optional[str]:
        return self.current_key


class ColorPicker(ttk.Frame):
    """Color picker widget with swatch, favorites, and contrast checking."""

    def __init__(
        self, parent, variable: tk.Variable, on_pick: Optional[Callable] = None, bg_color: str = "#ffffff", **kwargs
    ):
        super().__init__(parent, **kwargs)
        self.variable = variable
        self.on_pick = on_pick
        self.bg_color = bg_color
        self._favorites = ["#37352f", "#2563eb", "#16a34a", "#dc2626", "#d97706", "#7c3aed"]
        self._build()

    @staticmethod
    def _hex_to_rgb(hex_color: str) -> tuple:
        hex_color = hex_color.lstrip("#")
        return tuple(int(hex_color[i : i + 2], 16) for i in (0, 2, 4))

    @staticmethod
    def _luminance(rgb: tuple) -> float:
        def channel(c):
            c = c / 255.0
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

        r, g, b = rgb
        return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)

    @classmethod
    def contrast_ratio(cls, fg_color: str, bg_color: str) -> float:
        fg_lum = cls._luminance(cls._hex_to_rgb(fg_color))
        bg_lum = cls._luminance(cls._hex_to_rgb(bg_color))
        lighter = max(fg_lum, bg_lum)
        darker = min(fg_lum, bg_lum)
        return (lighter + 0.05) / (darker + 0.05)

    def _build(self):
        ttk.Label(self, text=_("accent_color") + ":").pack(side="left", padx=(0, 8))
        self.color_label = tk.Label(self, width=4, relief="solid", borderwidth=1, bg=self.variable.get())
        self.color_label.pack(side="left", padx=(0, 8), ipady=1)

        ttk.Button(self, text=_("choose"), style="App.TButton", cursor="hand2", command=self._pick_color).pack(
            side="left", padx=(0, 8)
        )

        self.value_label = ttk.Label(self, text=self.variable.get(), style="Hint.TLabel")
        self.value_label.pack(side="left", padx=(4, 0))

        self.contrast_label = ttk.Label(self, text="", style="Hint.TLabel")
        self.contrast_label.pack(side="left", padx=(8, 0))

        self.favorites_frame = ttk.Frame(self)
        self._build_favorites()

        self.variable.trace_add("write", self._update_display)
        self._update_display()

    def _build_favorites(self):
        ttk.Separator(self.favorites_frame, orient="horizontal").pack(fill="x", pady=4)
        ttk.Label(self.favorites_frame, text=_("color_favorites"), style="Hint.TLabel").pack(anchor="w")
        fav_frame = ttk.Frame(self.favorites_frame)
        fav_frame.pack(fill="x")
        for color in self._favorites:
            btn = tk.Button(
                fav_frame,
                text="  ",
                bg=color,
                width=2,
                height=1,
                relief="solid",
                borderwidth=1,
                cursor="hand2",
                command=lambda c=color: self._set_color(c),
            )
            btn.pack(side="left", padx=2)
            ToolTip(btn, color)

    def _update_display(self, *_):
        try:
            color = self.variable.get()
            self.color_label.config(bg=color)
            self.value_label.config(text=color)

            ratio = self.contrast_ratio(color, self.bg_color)
            if ratio >= 4.5:
                self.contrast_label.config(
                    text=f"? {_('color_contrast_acceptable')} ({ratio:.1f}:1)", foreground="#16a34a"
                )
            elif ratio >= 3.0:
                self.contrast_label.config(
                    text=f"? {_('color_contrast_insufficient')} ({ratio:.1f}:1)", foreground="#d97706"
                )
            else:
                self.contrast_label.config(
                    text=f"? {_('color_contrast_insufficient')} ({ratio:.1f}:1)", foreground="#dc2626"
                )
        except Exception:
            pass

    def _pick_color(self):
        color = colorchooser.askcolor(self.variable.get(), self.winfo_toplevel(), _("color_picker_title"))
        if color[1]:
            self._set_color(color[1])

    def _set_color(self, color: str):
        self.variable.set(color)
        if self.on_pick:
            self.on_pick(color)


class ModeToggle(ttk.Frame):
    """Hidden compatibility stub: Simple/Advanced Mode removed; always keeps full mode."""

    def __init__(self, parent, variable: tk.Variable, on_change: Optional[Callable] = None, **kwargs):
        super().__init__(parent, width=0, height=0, **kwargs)
        self.variable = variable
        self.on_change = on_change
        try:
            self.variable.set("advanced")
        except Exception:
            pass

    def pack(self, *args, **kwargs):
        return None

    def grid(self, *args, **kwargs):
        return None

    def place(self, *args, **kwargs):
        return None


class ToolTip:
    """Modern dark-slate tooltip with automatic screen-edge clamping."""

    def __init__(self, widget: tk.Widget, text: str, delay: int = 500):
        self.widget = widget
        self.text = text
        self.delay = delay
        self.tooltip = None
        self.after_id = None
        self._bind_events()

    def update_delay(self, delay: int):
        self.delay = delay

    def _bind_events(self):
        self.widget.bind(_EV_ENTER, self._on_enter, add="+")
        self.widget.bind(_EV_LEAVE, self._on_leave, add="+")
        self.widget.bind(_EV_BPRESS, self._on_leave, add="+")

    def _on_enter(self, _event):
        if self.after_id:
            self.widget.after_cancel(self.after_id)
        self.after_id = self.widget.after(self.delay, self._show_tooltip)

    def _on_leave(self, _event):
        if self.after_id:
            self.widget.after_cancel(self.after_id)
            self.after_id = None
        self._hide_tooltip()

    def _show_tooltip(self):
        if self.tooltip or not self.widget.winfo_exists():
            return
        self.tooltip = tk.Toplevel(self.widget)
        self.tooltip.wm_overrideredirect(True)
        family = "Segoe UI" if sys.platform.startswith("win") else "TkDefaultFont"
        label = tk.Label(
            self.tooltip,
            text=self.text,
            background="#1f2937",
            foreground="#f9fafb",
            font=(family, 9),
            justify="left",
            wraplength=320,
            relief="solid",
            borderwidth=1,
            padx=8,
            pady=5,
        )
        label.pack()

        self.tooltip.update_idletasks()
        tip_w = self.tooltip.winfo_reqwidth()
        tip_h = self.tooltip.winfo_reqheight()
        screen_w = self.widget.winfo_screenwidth()
        screen_h = self.widget.winfo_screenheight()

        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        if x + tip_w > screen_w - 12:
            x = max(12, screen_w - tip_w - 12)
        if y + tip_h > screen_h - 12:
            y = max(12, self.widget.winfo_rooty() - tip_h - 6)
        self.tooltip.wm_geometry(f"+{x}+{y}")

    def _hide_tooltip(self):
        if self.tooltip:
            try:
                self.tooltip.destroy()
            except Exception:
                pass
            self.tooltip = None


def add_font_field(g: Any, key: str, label_text: str, app: Any, allow_same: bool = False, hint: Optional[str] = None):
    """Add a font picker field to a group frame."""
    fr = ttk.Frame(g)
    ent = ttk.Entry(fr, textvariable=app.V[key])
    ent.pack(side="left", fill="x", expand=True)

    generic_aliases = {"Sans-serif": "Helvetica", "Serif": "Times", "Monospace": "Courier"}

    def refresh(*_):
        name = app.V[key].get()
        try:
            if name == SAME_AS_BODY:
                fam = None
            elif name in FONT_CATEGORY:
                fam = FONT_CATEGORY[name]
            elif name in GOOGLE_FONTS:
                fam = name
            elif getattr(app, "installed", None) and name in app.installed:
                fam = name
            else:
                fam = None

            if fam and name not in generic_aliases.values():
                ent.config(font=(fam, 11))
            else:
                ent.config(font="TkDefaultFont")
        except Exception:
            pass

    def choose():
        FontPicker(
            app,
            app.V[key].get(),
            allow_same,
            lambda n: app._on_font_selected(key, n) if hasattr(app, "_on_font_selected") else app.V[key].set(n),
            favorites=getattr(app, "_font_favorites", None),
            recent=getattr(app, "_font_recent", None),
        )

    ttk.Button(fr, text="Choose font?", style="App.TButton", cursor="hand2", command=choose).pack(
        side="left", padx=(6, 0)
    )
    app.V[key].trace_add("write", refresh)
    refresh()
    return fr, ent


def add_checkbox(parent: Any, text: str, variable: tk.Variable, command: Optional[Callable] = None) -> ttk.Checkbutton:
    kw = {"command": command} if command is not None else {}
    return ttk.Checkbutton(parent, text=text, variable=variable, style="App.TCheckbutton", cursor="hand2", **kw)


def add_spinbox(parent: Any, key: str, lo: float, hi: float, inc: float = 1, width: int = 8) -> ttk.Spinbox:
    return ttk.Spinbox(parent, from_=lo, to=hi, increment=inc, textvariable=parent.V[key], width=width)


def add_combobox(
    parent: Any, key: str, values: List[str], state: str = "readonly", width: Optional[int] = None
) -> ttk.Combobox:
    kw = {"width": width} if width else {}
    cb = ttk.Combobox(parent, textvariable=parent.V[key], values=values, state=state, **kw)
    cb._narrow = bool(width)
    return cb


def add_file_browse(parent: Any, variable: tk.Variable, button_text: str = "Browse?", title: str = "Choose") -> None:
    def browse():
        if "icon" in title.lower():
            p = filedialog.askopenfilename(
                title=title,
                filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.webp *.svg"), ("All files", "*.*")],
            )
        elif "folder" in title.lower():
            p = filedialog.askdirectory(title=title)
        else:
            p = filedialog.askopenfilename(title=title)
        if p:
            variable.set(p)

    ttk.Button(parent, text=button_text, style="App.TButton", cursor="hand2", command=browse).pack(
        side="left", padx=(6, 0)
    )


def add_swatch(parent: Any, variable: tk.Variable, _label_text: str = "Swatch") -> tk.Label:
    swatch = tk.Label(parent, width=4, relief="solid", borderwidth=1)
    try:
        swatch.config(bg=variable.get())
    except Exception:
        pass
    variable.trace_add("write", lambda *_: swatch.config(bg=variable.get()) if variable.get() else None)
    return swatch


class ScrollableFrame(ScrollFrame):
    """Alias of ScrollFrame exposing inner_frame()."""

    def __init__(self, parent, **kwargs):
        super().__init__(parent)
        self.v_scrollbar = self.scrollbar

    def inner_frame(self) -> ttk.Frame:
        return self.inner


def create_tool_tip(widget: tk.Widget, text: str, delay: int = 500, app=None):
    tooltip = ToolTip(widget, text, delay)
    if app is not None:
        if not hasattr(app, "_tooltips"):
            app._tooltips = []
        app._tooltips.append(tooltip)
    return tooltip


def bind_enter_leave(
    widget: tk.Widget,
    enter_text: Optional[str] = None,
    leave_action: Optional[Callable] = None,
):
    if enter_text:
        ToolTip(widget, enter_text)
    if leave_action:
        widget.bind(_EV_LEAVE, lambda e: leave_action(e))


def ensure_scrollable_container(parent: tk.Misc) -> tk.Misc:
    """Wrap a page frame in a ScrollFrame (with a right scrollbar) unless already scrollable."""
    w = parent
    root = parent.winfo_toplevel()
    while w is not None and w is not root:
        if isinstance(w, ScrollFrame) or getattr(w, "_wheel_canvas", None) is not None:
            return parent
        if isinstance(w, tk.Canvas):
            try:
                if str(w.cget("yscrollcommand")):
                    w._wheel_canvas = w
                    return parent
            except Exception:
                pass
        w = getattr(w, "master", None)

    sf = ScrollFrame(parent)
    sf.pack(fill="both", expand=True)
    return sf.inner


def polish_gui_tree(root: tk.Misc) -> None:
    """Apply consistent release polish across the live widget tree without breaking layout."""
    try:
        root.minsize(940, 620)
    except Exception:
        pass

    # Clean any leftover "RC " prefix from window title
    try:
        title = root.title()
        clean_title = re.sub(r"RC\s+(1\.0\.0-release1)", r"", title)
        if clean_title != title:
            root.title(clean_title)
    except Exception:
        pass

    # Walk all widgets to polish buttons/checkboxes, hide ModeToggle wrappers, and sync scrollbars
    stack = list(root.winfo_children())
    while stack:
        w = stack.pop(0)
        try:
            stack.extend(w.winfo_children())
        except Exception:
            pass

        # 1. Remove any container holding only a ModeToggle + Mode label/separator
        if isinstance(w, ModeToggle):
            parent = getattr(w, "master", None)
            if parent is not None and parent is not root:
                siblings = [c for c in parent.winfo_children() if c is not w]
                only_mode_ui = True
                for s in siblings:
                    if isinstance(s, ttk.Separator):
                        continue
                    if isinstance(s, (ttk.Label, tk.Label)):
                        try:
                            if "mode" in str(s.cget("text")).strip().lower():
                                continue
                        except Exception:
                            pass
                    only_mode_ui = False
                    break
                if only_mode_ui:
                    for fn in (parent.pack_forget, parent.grid_forget, parent.place_forget):
                        try:
                            fn()
                        except Exception:
                            pass
            continue

        # 2. Keep all ScrollFrames synced
        if isinstance(w, ScrollFrame):
            w._sync_scrollregion()
            continue

        # 3. Unify checkboxes and radiobuttons
        if isinstance(w, ttk.Checkbutton):
            try:
                cur_style = str(w.cget("style"))
                if not cur_style or cur_style == "TCheckbutton":
                    w.configure(style="App.TCheckbutton")
                w.configure(cursor="hand2")
            except Exception:
                pass
            continue

        if isinstance(w, ttk.Radiobutton):
            try:
                w.configure(style="App.TRadiobutton", cursor="hand2")
            except Exception:
                pass
            continue

        # 4. Polish buttons
        if isinstance(w, ttk.Button):
            try:
                cur_style = str(w.cget("style"))
                txt = str(w.cget("text")).strip()
                if cur_style != "Sidebar.TButton":
                    if "export" in txt.lower() and not cur_style:
                        w.configure(style="Accent.TButton")
                    elif not cur_style:
                        w.configure(style="App.TButton")
                w.configure(cursor="hand2")
            except Exception:
                pass

    def _delayed_sync():
        try:
            q = list(root.winfo_children())
            while q:
                node = q.pop(0)
                if isinstance(node, ScrollFrame):
                    node._sync_scrollregion()
                elif isinstance(node, tk.Canvas) and getattr(node, "_wheel_canvas", None) is not None:
                    _sync_canvas_scrollregion(node, getattr(node, "_scroll_inner", None))
                q.extend(node.winfo_children())
        except Exception:
            pass

    try:
        root.after(150, _delayed_sync)
        root.after(450, _delayed_sync)
    except Exception:
        pass


def install_global_wheel_scroll(root: tk.Misc) -> None:
    """Install a reliable global mouse-wheel handler across all pages and checklists."""

    def _compute_units(e) -> int:
        num = getattr(e, "num", 0)
        if num == 4:
            return -3
        if num == 5:
            return 3
        d = getattr(e, "delta", 0)
        if d == 0:
            return 0
        if sys.platform == "darwin":
            return int(-d)
        notches = d / 120.0
        units = -int(round(notches * 3))
        if units == 0:
            units = -1 if d > 0 else 1
        return units

    def _try_scroll_canvas(cv: tk.Canvas, units: int) -> bool:
        try:
            _sync_canvas_scrollregion(cv, getattr(cv, "_scroll_inner", None))
            lo, hi = cv.yview()
            if (units < 0 and lo > 0.0001) or (units > 0 and hi < 0.9999):
                cv.yview_scroll(units, "units")
                return True
        except Exception:
            pass
        return False

    def _on_global_wheel(e):
        units = _compute_units(e)
        if units == 0:
            return None

        w = None
        if hasattr(e, "x_root") and hasattr(e, "y_root"):
            try:
                w = root.winfo_containing(e.x_root, e.y_root)
            except Exception:
                w = None
        if w is None:
            w = getattr(e, "widget", None)
        if isinstance(w, str):
            try:
                w = root.nametowidget(w)
            except Exception:
                w = None

        try:
            if w is not None and w.winfo_toplevel() is not root:
                return None
        except Exception:
            return None

        # 1. Scroll Text / Listbox / Treeview directly under cursor if scrollable
        cur = w
        while cur is not None:
            if isinstance(cur, (tk.Text, tk.Listbox, ttk.Treeview)):
                try:
                    lo, hi = cur.yview()
                    if (units < 0 and lo > 0.0001) or (units > 0 and hi < 0.9999):
                        cur.yview_scroll(units, "units")
                        return "break"
                except Exception:
                    pass
                break
            cur = getattr(cur, "master", None)

        # 2. Walk UP from exact hovered widget: scrolls CheckList first, then the active page ScrollFrame
        cur = w
        seen = set()
        while cur is not None:
            cv = getattr(cur, "_wheel_canvas", None)
            if cv is None and isinstance(cur, tk.Canvas):
                try:
                    if str(cur.cget("yscrollcommand")):
                        cv = cur
                except Exception:
                    pass
            if cv is not None and id(cv) not in seen:
                seen.add(id(cv))
                if _try_scroll_canvas(cv, units):
                    return "break"
            cur = getattr(cur, "master", None)

        return None

    for seq in (_EV_WHEEL, _EV_BTN4, _EV_BTN5):
        try:
            root.unbind_all(seq)
        except Exception:
            pass
        root.bind_all(seq, _on_global_wheel)

    # Also protect against any stray widget calling unbind_all("<MouseWheel>")
    if not getattr(tk.Misc, "_pageout_wheel_guarded", False):
        _orig_unbind_all = tk.Misc.unbind_all

        def _safe_unbind_all(self, sequence):
            if sequence in (_EV_WHEEL, _EV_BTN4, _EV_BTN5):
                return None
            return _orig_unbind_all(self, sequence)

        tk.Misc.unbind_all = _safe_unbind_all
        tk.Misc._pageout_wheel_guarded = True
