"""Tkinter GUI (thin view layer over Presenter and core.pipeline)."""

import json
import os
import queue
import subprocess
import sys
import threading
import webbrowser

from notion_client import Client

try:
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import colorchooser, filedialog, messagebox, ttk
except ImportError:  # headless use / tests
    tk = None

from pageout.core.config import (
    APP_NAME,
    APP_STAGE,
    APP_VERSION,
    CAPTION_FMTS,
    CONFIG_DIR,
    DATE_PRESETS,
    DB_EXPORT_MODES,
    DEFAULTS,
    FONT_CATALOG,
    FORMAT_LABELS,
    FORMATS,
    HEAD_ALIGNS,
    ICON_MODES,
    IMG_MODES,
    IMG_PRESETS,
    LINK_MODES,
    MATH_ENGINES,
    MD_PRESETS,
    NAME_PRESETS,
    OUTPUT_MODES,
    PAGE_SIZES,
    PAGENUM_FMT,
    PAGENUM_POS,
    PROP_LAYOUTS,
    SORT_BUILTIN,
    SOURCE_TYPES,
    STYLE_PRESETS,
    SUB_MODES,
    TEXT_ALIGNS,
    load_config,
    save_config,
)
from pageout.core.errors import Cancelled
from pageout.core.naming import build_name
from pageout.core.pipeline import Exporter, export
from pageout.core.resources import app_icon_ico, app_icon_png
from pageout.core.secrets import keyring_available, redact
from pageout.core.sources import get_recent_sources
from pageout.gui.i18n import _
from pageout.gui.shell import create_shell
from pageout.gui.theme import ThemeManager
from pageout.gui.widgets import ensure_scrollable_container, polish_gui_tree
from pageout.gui.widgets import (
    install_global_wheel_scroll,
    _GENERIC_FONT_ALIAS,
    CheckList,
    FontPicker,
    ScrollFrame,  # noqa: F401
    create_tool_tip,
)
from pageout.renderers.html import _HEX_RE
from pageout.sources.notion_api import load_property_names, page_fields


def _windows_integration():
    """Set Windows AppUserModelID so the taskbar groups and icons the window properly."""
    if sys.platform.startswith("win"):
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PageOut.Exporter")
        except Exception:
            pass


def apply_icon(root):
    """Set the window icon using bundled pageout.ico, falling back to icon.png."""
    try:
        ico_path = app_icon_ico()
        if ico_path.exists():
            root.iconbitmap(str(ico_path))
            return
    except Exception:
        pass

    try:
        png_path = app_icon_png()
        if png_path.exists():
            from PIL import Image, ImageTk

            img = Image.open(str(png_path)).resize((64, 64), Image.LANCZOS)
            ph = ImageTk.PhotoImage(img)
            root.iconphoto(True, ph)
            root._icon_ref = ph
    except Exception:
        pass


class App:
    def __init__(self):
        self.cfg0 = load_config()
        self.root = tk.Tk()
        self.root.title(f"{APP_NAME}  —  {APP_STAGE} {APP_VERSION}")
        sh = self.root.winfo_screenheight()
        self.root.geometry(f"880x{min(1000, sh - 80)}")
        self.root.minsize(800, 640)
        self.root.resizable(True, True)

        apply_icon(self.root)

        self.theme = ThemeManager(self.root)
        self.theme.apply_theme("light")

        self.V = {}
        for key, default in DEFAULTS.items():
            if key == "custom_css":
                continue
            val = self.cfg0.get(key, default)
            if isinstance(default, bool):
                self.V[key] = tk.BooleanVar(value=bool(val))
            elif isinstance(default, int):
                self.V[key] = tk.IntVar(value=int(val))
            elif isinstance(default, float):
                self.V[key] = tk.DoubleVar(value=float(val))
            elif isinstance(default, list):
                self.V[key] = tk.StringVar(value=json.dumps(val) if isinstance(val, list) else str(val))
            else:
                self.V[key] = tk.StringVar(value=str(val))

        self._font_favorites = self._load_json_preference(
            "font_favorites", ["Inter", "Roboto", "Segoe UI", "Arial", "Source Sans 3"]
        )
        self._font_recent = self._load_json_preference("font_recent", [])

        try:
            installed = sorted({f for f in tkfont.families(self.root) if not f.startswith("@")})
        except Exception:
            installed = []
        cat = [n for n, _, _ in FONT_CATALOG]
        self.installed = set(installed)
        self.font_values = ["Sans-serif", "Serif", "Monospace"] + cat + [f for f in installed if f not in cat]

        self.loaded_props, self.loaded_pages, self.loaded_source = [], [], ""
        self.q = queue.Queue()
        self.cancel = threading.Event()
        self._tooltips = []
        self.presenter = None

        self.build()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(100, self.poll)

    # ---- styling ----
    def _configure_styles(self):
        """Establish unified ttk styles across all tabs, checkboxes, and controls."""
        style = ttk.Style(self.root)
        try:
            if sys.platform.startswith("win") and style.theme_use() == "winnative":
                style.theme_use("vista")
            base = tkfont.nametofont("TkDefaultFont")
            family = "Segoe UI" if sys.platform.startswith("win") else base.actual("family")
            base.configure(size=10, family=family)
            tkfont.nametofont("TkTextFont").configure(size=10, family=family)
        except Exception:
            pass

        style.configure("Hint.TLabel", foreground="#6b7280", font=("", 9))
        style.configure("Head.TLabel", font=("", 15, "bold"))
        style.configure("Section.TLabel", foreground="#374151", font=("", 9, "bold"))
        style.configure("App.TCheckbutton", padding=(2, 3))
        style.configure("App.TButton", padding=(10, 4))
        style.configure("Accent.TButton", font=("", 10, "bold"), padding=(18, 7))
        style.configure("Group.TLabelframe", padding=(14, 10))
        style.configure("Group.TLabelframe.Label", font=("", 9, "bold"), foreground="#374151")

    def style_text_widget(self, widget, monospace=False):
        """Apply consistent border, padding, and typography to raw tk.Text widgets."""
        font_family = ("Consolas" if sys.platform.startswith("win") else "Courier") if monospace else "TkDefaultFont"
        widget.configure(
            relief="solid",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground="#d1d5db",
            highlightcolor="#3b82f6",
            padx=8,
            pady=6,
            font=(font_family, 9 if monospace else 10),
        )

    # ---- font preferences ----
    def _load_json_preference(self, key: str, default) -> list:
        val = self.cfg0.get(key, str(default))
        try:
            return json.loads(val) if isinstance(val, str) else val
        except (json.JSONDecodeError, TypeError):
            return default

    def _on_font_selected(self, key, font_name):
        self.V[key].set(font_name)

        if font_name in self._font_favorites:
            self._font_favorites.remove(font_name)
        self._font_favorites.insert(0, font_name)
        self._font_favorites = self._font_favorites[:10]

        if font_name in self._font_recent:
            self._font_recent.remove(font_name)
        self._font_recent.insert(0, font_name)
        self._font_recent = self._font_recent[:10]

        self._save_font_preferences()

    def _save_font_preferences(self):
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            config_path = os.path.join(CONFIG_DIR, "config.json")
            if os.path.exists(config_path):
                with open(config_path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
            else:
                cfg = {}

            cfg["font_favorites"] = json.dumps(self._font_favorites)
            cfg["font_recent"] = json.dumps(self._font_recent)

            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
        except Exception:
            pass

    # ---- state helpers ----
    def collect(self):
        c = {k: v.get() for k, v in self.V.items()}
        c["custom_css"] = self.css_text.get("1.0", "end").strip() if hasattr(self, "css_text") else ""
        c["token"] = c["token"].strip()
        if "sources" in c and isinstance(c.get("sources"), str):
            try:
                c["sources"] = json.loads(c["sources"])
            except (json.JSONDecodeError, TypeError):
                c["sources"] = []
        return c

    def log(self, msg):
        self.q.put(("log", msg))

    def progress(self, i, n):
        self.q.put(("progress", i, n))

    def append_log(self, msg):
        self.log_box.config(state="normal")
        self.log_box.insert("end", msg + "\n")
        self.log_box.see("end")
        self.log_box.config(state="disabled")

    @staticmethod
    def open_folder(path):
        try:
            if sys.platform.startswith("win"):
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception:
            pass

    def set_running(self, on):
        self.export_btn.config(state="disabled" if on else "normal")
        self.cancel_btn.config(state="normal" if on else "disabled")

    def need_basic(self, c):
        if not c["token"] or not c["database"].strip():
            messagebox.showerror("Missing info", "Enter the Notion token and a database / page ID or URL.")
            return False
        return True

    # ---- unified widget builders ----
    def row(self, parent, r, label, widget, pady=4):
        ttk.Label(parent, text=label).grid(row=r, column=0, sticky="ne", padx=8, pady=pady)
        widget.grid(row=r, column=1, sticky="we", padx=8, pady=pady)
        parent.columnconfigure(1, weight=1)

    def combo(self, parent, key, values, state="readonly", width=None):
        kw = {"width": width} if width else {}
        cb = ttk.Combobox(parent, textvariable=self.V[key], values=values, state=state, **kw)
        cb._narrow = bool(width)
        return cb

    def check(self, parent, text, variable=None, key=None, command=None):
        """Create a consistently styled checkbox anywhere in the UI."""
        var = variable if variable is not None else self.V[key]
        kw = {"command": command} if command is not None else {}
        return ttk.Checkbutton(
            parent,
            text=text,
            variable=var,
            style="App.TCheckbutton",
            cursor="hand2",
            **kw,
        )

    def section(self, parent, row, text):
        ttk.Separator(parent, orient="horizontal").grid(
            row=row, column=0, columnspan=2, sticky="we", padx=8, pady=(10, 2)
        )
        ttk.Label(parent, text=text, style="Section.TLabel").grid(
            row=row + 1, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 2)
        )

    # ---- background worker & polling ----
    def poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == "log":
                    self.append_log(item[1])
                elif kind == "progress":
                    _, i, n = item
                    self.bar.config(maximum=max(n, 1), value=i)
                    self.status.set(f"{i} / {n}")
                elif kind == "done":
                    out = item[1]
                    count = item[2]
                    failed = item[3]
                    skipped = item[4] if len(item) > 4 else 0
                    timing_summary = item[5] if len(item) > 5 else None
                    self.set_running(False)
                    text = f"Exported {count - skipped} page(s)."
                    if skipped:
                        text += f'\n{skipped} unchanged page(s) skipped (tick "Force full re-export" to redo them).'
                    if timing_summary:
                        text += f"\n\nTiming: {timing_summary}"
                    text += f"\n\n{out}"
                    if failed:
                        text += f"\n\n{len(failed)} problem(s):\n" + "\n".join(f"- {f}: {r}" for f, r in failed[:10])
                    messagebox.showinfo("Done", text)
                    self.open_folder(out)
                elif kind == "cancelled":
                    self.set_running(False)
                    self.append_log("Cancelled. Files exported so far were kept.")
                elif kind == "error":
                    self.set_running(False)
                    messagebox.showerror("Export failed", item[1])
                elif kind == "call":
                    _, fn, res, err = item
                    self.root.config(cursor="")
                    fn(res, err)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def bg(self, work, done):
        """Run `work` in a background thread; `done(result, error)` runs on the UI thread."""
        self.root.config(cursor="watch")

        def runner():
            try:
                res, err = work(), None
            except Exception as e:
                res, err = None, e
            self.q.put(("call", done, res, err))

        threading.Thread(target=runner, daemon=True).start()

    # ---- delegated actions (Presenter-backed with standalone fallback) ----
    def start_export(self):
        if self.presenter:
            return self.presenter.start_export()
        try:
            c = self.collect()
        except Exception:
            messagebox.showerror("Invalid value", "Check the numeric fields.")
            return
        if not self.need_basic(c):
            return
        if not c["save_dir"].strip():
            messagebox.showerror("Missing folder", "Choose an output folder on the Output tab.")
            return
        warn = save_config(c)
        if warn:
            messagebox.showwarning("Secrets not saved", warn)
        shown = self.props_list.selected_labels()
        selected = None
        if self.loaded_pages and self.loaded_source == c["database"].strip():
            sel = self.pages_list.selected_indices()
            if not sel:
                messagebox.showerror(
                    "No pages ticked",
                    "Tick at least one page in the Pages tab, or clear the list by loading pages again.",
                )
                return
            selected = [self.loaded_pages[i] for i in sel]
        self.cancel.clear()
        self.set_running(True)
        self.bar.config(value=0)

        def worker():
            try:
                res = export(
                    c,
                    self.progress,
                    self.cancel,
                    self.log,
                    selected_roots=selected,
                    all_props=self.loaded_props,
                    shown_props=shown,
                )
                timing_summary = res.timing.summary() if res.timing else None
                self.q.put(("done", res.out_dir, res.total, res.failed, res.skipped, timing_summary))
            except Cancelled:
                self.q.put(("cancelled",))
            except Exception as e:
                self.q.put(("error", redact(e, [c.get("token", "")])))

        threading.Thread(target=worker, daemon=True).start()

    def cancel_export(self):
        if self.presenter:
            return self.presenter.cancel_export()
        self.cancel.set()
        self.append_log("Cancelling after the current page...")

    def load_props(self):
        if self.presenter:
            return self.presenter.load_properties()
        c = self.collect()
        if not self.need_basic(c):
            return

        def work():
            return load_property_names(Client(auth=c["token"]), c["database"], c["source_type"])

        def done(names, err):
            if err:
                messagebox.showerror("Could not load properties", str(err))
                return
            self.loaded_props = names
            self.props_list.set_items(names)
            self.sort_combo.config(values=SORT_BUILTIN + names)
            self.filter_combo.config(values=[""] + names + ["Title", "Date"])
            self.hint.set(
                "Placeholders: {title} {date} {index} {created} {edited} {parent}\n"
                "Your properties: "
                + " ".join("{%s}" % n for n in names)
                + "\nFormats: {date:%d-%m-%Y}   {title:40} (truncate)"
            )
            self.append_log(f"Loaded {len(names)} properties.")

        self.bg(work, done)

    load_properties = load_props

    def load_pages(self):
        if self.presenter:
            return self.presenter.load_pages()
        c = self.collect()
        if not self.need_basic(c):
            return

        def done(pages, err):
            if err:
                messagebox.showerror("Could not load pages", str(err))
                return
            self.loaded_pages, self.loaded_source = pages, c["database"].strip()
            labels = []
            for p in pages:
                f = page_fields(p)
                labels.append(f"{f['date'] or '—'}   {f['title']}")
            self.pages_list.set_items(labels)
            self.append_log(f"Loaded {len(pages)} pages. Deselect the ones you don't want.")

        self.bg(lambda: Exporter(c).fetch_roots(), done)

    def preview_names(self):
        if self.presenter:
            return self.presenter.preview_names()
        try:
            c = self.collect()
        except Exception:
            messagebox.showerror("Invalid value", "Check the numeric fields.")
            return
        if not self.need_basic(c):
            return

        def work():
            return Exporter(c).fetch_roots()[:8]

        def done(pages, err):
            if err:
                messagebox.showerror("Preview failed", str(err))
                return
            names = [build_name(c["name_format"], page_fields(p, i, 2)) for i, p in enumerate(pages, 1)]
            img = [
                build_name(
                    c["img_format"], dict(page_fields(p, i, 2), page=n, n="01", caption="caption", original="image")
                )
                for i, (p, n) in enumerate(zip(pages, names), 1)
            ][:3]
            messagebox.showinfo(
                "Name preview", "Files:\n" + "\n".join(names) + "\n\nImages:\n" + "\n".join(x + ".png" for x in img)
            )

        self.bg(work, done)

    def choose_folder(self):
        if self.presenter:
            return self.presenter.choose_folder()
        d = filedialog.askdirectory(title="Choose output folder")
        if d:
            self.V["save_dir"].set(d)

    def choose_icon_file(self):
        if self.presenter:
            return self.presenter.choose_icon_file()
        p = filedialog.askopenfilename(
            title="Choose custom icon image",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.webp *.svg"), ("All files", "*.*")],
        )
        if p:
            self.V["icon_custom_file"].set(p)

    def select_pages(self, all_):
        if self.presenter:
            return self.presenter.select_pages(all_)
        self.pages_list.select_all(all_)

    def on_close(self):
        if self.presenter:
            return self.presenter.on_close()
        try:
            save_config(self.collect())
        except Exception:
            pass
        self.root.destroy()

    def show_about(self):
        if self.presenter:
            return self.presenter.show_about()
        messagebox.showinfo(f"About {APP_NAME}", f"{APP_NAME}\nVersion {APP_VERSION} ({APP_STAGE})")

    # ---- layout helpers ----
    def group(self, parent, title):
        g = ttk.LabelFrame(parent, text=" " + title + " ", style="Group.TLabelframe")
        g.pack(fill="x", padx=14, pady=(10, 2))
        g.columnconfigure(0, minsize=155)
        g.columnconfigure(1, weight=1)
        g._r = 0
        return g

    def field(self, g, label, widget, hint=None, tooltip=None):
        r = g._r
        if label:
            ttk.Label(g, text=label).grid(row=r, column=0, sticky="ne", padx=(0, 12), pady=4)
        narrow = isinstance(widget, (ttk.Button, ttk.Spinbox)) or getattr(widget, "_narrow", False)
        widget.grid(row=r, column=1, sticky="w" if narrow else "we", pady=4)
        r += 1
        if hint:
            ttk.Label(g, text=hint, style="Hint.TLabel", wraplength=540, justify="left").grid(
                row=r, column=1, sticky="w", pady=(0, 5)
            )
            r += 1
        if tooltip:
            delay_var = self.V.get("prefs_tooltip_delay")
            delay = delay_var.get() if delay_var else 500
            create_tool_tip(widget, tooltip, delay=delay, app=self)
        g._r = r

    def tick(self, g, key, text, hint=None, tooltip=None):
        """Place a checkbox cleanly aligned with the control column (column 1)."""
        r = g._r
        cb = self.check(g, text=text, key=key)
        cb.grid(row=r, column=1, sticky="w", pady=3)
        r += 1
        if hint:
            ttk.Label(g, text=hint, style="Hint.TLabel", wraplength=540, justify="left").grid(
                row=r, column=1, sticky="w", padx=(22, 0), pady=(0, 5)
            )
            r += 1
        if tooltip:
            delay_var = self.V.get("prefs_tooltip_delay")
            delay = delay_var.get() if delay_var else 500
            create_tool_tip(cb, tooltip, delay=delay, app=self)
        g._r = r
        return cb

    def note(self, g, text, var=None):
        lab = ttk.Label(g, text=text, textvariable=var, style="Hint.TLabel", wraplength=540, justify="left")
        lab.grid(row=g._r, column=1, sticky="w", pady=(0, 4))
        g._r += 1
        return lab

    def spin(self, parent, key, lo, hi, inc=1, w=8):
        return ttk.Spinbox(parent, from_=lo, to=hi, increment=inc, textvariable=self.V[key], width=w)

    def _on_wheel(self, e):
        """Global mouse-wheel handler: scrolls CheckLists/Text under cursor, else the active page."""
        w = None
        if hasattr(e, "x_root") and hasattr(e, "y_root"):
            try:
                w = self.root.winfo_containing(e.x_root, e.y_root)
            except Exception:
                w = None
        if w is None:
            w = getattr(e, "widget", None)
        if isinstance(w, str):
            try:
                w = self.root.nametowidget(w)
            except Exception:
                return None
        if w is None:
            return None

        try:
            if w.winfo_toplevel() is not self.root or w.winfo_class() == "Text":
                return None
        except Exception:
            return None

        num = getattr(e, "num", 0)
        if num == 4:
            steps = -1
        elif num == 5:
            steps = 1
        else:
            d = getattr(e, "delta", 0)
            if d == 0:
                return None
            if sys.platform == "darwin":
                steps = -d
            else:
                steps = -int(d / 120) if abs(d) >= 120 else (-1 if d > 0 else 1)

        cur = w
        while cur is not None:
            cv = getattr(cur, "_wheel_canvas", None)
            if cv is None and isinstance(cur, tk.Canvas):
                try:
                    if str(cur.cget("yscrollcommand")):
                        cv = cur
                except Exception:
                    pass
            if cv is not None:
                bbox = cv.bbox("all")
                if bbox:
                    cv.configure(scrollregion=bbox)
                lo, hi = cv.yview()
                if (steps < 0 and lo > 0.0) or (steps > 0 and hi < 1.0):
                    cv.yview_scroll(steps * 3, "units")
                    return "break"
            cur = getattr(cur, "master", None)
        return None

    def _wheel_block(self, e):
        self._on_wheel(e)
        return "break"

    def font_field(self, g, label, key, allow_same=False, hint=None):
        fr = ttk.Frame(g)
        ent = ttk.Entry(fr, textvariable=self.V[key])
        ent.pack(side="left", fill="x", expand=True)

        def refresh(*_):
            name = self.V[key].get()
            fam = _GENERIC_FONT_ALIAS.get(name, name)
            try:
                ent.config(
                    font=(fam, 11) if fam in self.installed or fam in _GENERIC_FONT_ALIAS.values() else "TkDefaultFont"
                )
            except Exception:
                pass

        def choose():
            FontPicker(
                self,
                self.V[key].get(),
                allow_same,
                lambda n: self._on_font_selected(key, n),
                favorites=self._font_favorites,
                recent=self._font_recent,
            )

        ttk.Button(fr, text="Choose font...", style="App.TButton", command=choose).pack(side="left", padx=(6, 0))
        self.V[key].trace_add("write", refresh)
        refresh()
        self.field(g, label, fr, hint)

    def apply_preset(self, *_):
        preset = STYLE_PRESETS.get(self.V["theme_preset"].get())
        if preset:
            for k, v in preset.items():
                self.V[k].set(v)

    def pick_color(self):
        cur = self.V["accent_color"].get()
        _rgb, hexv = colorchooser.askcolor(
            color=cur if _HEX_RE.match(cur or "") else "#37352f",
            title="Accent color (headings, links, quote bars)",
        )
        if hexv:
            self.V["accent_color"].set(hexv)

    def update_swatch(self, *_):
        try:
            val = self.V["accent_color"].get()
            if _HEX_RE.match(val or ""):
                self.swatch.config(bg=val)
        except Exception:
            pass

    def update_summary(self, *_):
        if not hasattr(self, "summary"):
            return
        try:
            fm = [FORMAT_LABELS[k] for k in FORMATS if self.V["fmt_" + k].get()]
            out = self.V["save_dir"].get().strip() or "(choose an output folder in the Output tab)"
            self.summary.set(
                "Will export: " + (", ".join(fm) if fm else "nothing selected (Formats tab)") + "   →   " + out
            )
        except Exception:
            pass

    def _build_source_combo(self, parent, V):
        sources = get_recent_sources(limit=20)
        source_names = [s["name"] for s in sources]

        combo_frame = ttk.Frame(parent)
        self.source_combo = ttk.Combobox(combo_frame, values=source_names, width=30, state="readonly")
        self.source_combo.pack(side="left", fill="x", expand=True)

        def on_select(_event):
            selection = self.source_combo.current()
            if 0 <= selection < len(sources):
                src = sources[selection]
                V["database"].set(src.get("url", ""))
                V["source_type"].set(src.get("source_type", "Auto-detect"))

        self.source_combo.bind("<<ComboboxSelected>>", on_select)

        ttk.Button(
            combo_frame,
            text="Manage...",
            style="App.TButton",
            command=lambda: self.presenter.manage_sources() if self.presenter else None,
        ).pack(side="left", padx=(6, 0))

        return combo_frame

    # ---- main build ----
    def build(self):
        """Build the UI shell, status variables, and bottom bar."""
        self._configure_styles()

        # Mouse wheel handling
        self.root.bind_all("<MouseWheel>", self._on_wheel)
        self.root.bind_all("<Button-4>", self._on_wheel)
        self.root.bind_all("<Button-5>", self._on_wheel)
        for cls in ("TCombobox", "TSpinbox"):
            self.root.bind_class(cls, "<MouseWheel>", self._wheel_block)
            self.root.bind_class(cls, "<Button-4>", self._wheel_block)
            self.root.bind_class(cls, "<Button-5>", self._wheel_block)

        # Initialize status variables before shell & traces bind to them
        self.status = tk.StringVar()
        self.status_var = self.status  # Alias for Presenter compatibility
        self.queue_status = tk.StringVar()
        self.summary = tk.StringVar()

        from pageout.gui.presenter import Presenter

        self.presenter = Presenter(self.root, self)
        self.shell = create_shell(self.root, self, self.presenter)
        self.root.bind_all("<MouseWheel>", self._on_wheel)
        self.root.bind_all("<Button-4>", self._on_wheel)
        self.root.bind_all("<Button-5>", self._on_wheel)
        if not self.cfg0.get("first_run_complete", False):
            self.presenter.show_onboarding_wizard()

        self.presenter.apply_window_geometry()

        for k in FORMATS:
            self.V["fmt_" + k].trace_add("write", self.update_summary)
        self.V["save_dir"].trace_add("write", self.update_summary)
        self.update_summary()

        # ---- bottom bar (summary, controls, progress, log) ----
        ttk.Separator(self.root, orient="horizontal").pack(side="bottom", fill="x")

        logf = ttk.Frame(self.root)
        self.log_box = tk.Text(logf, height=8, state="disabled", bg="#f9fafb", wrap="word")
        self.style_text_widget(self.log_box, monospace=True)
        lsb = ttk.Scrollbar(logf, command=self.log_box.yview)
        self.log_box.config(yscrollcommand=lsb.set)
        self.log_box.pack(side="left", fill="both", expand=True)
        lsb.pack(side="right", fill="y")
        logf.pack(side="bottom", fill="x", padx=14, pady=(2, 10))

        self.bar = ttk.Progressbar(self.root, mode="determinate")
        self.bar.pack(side="bottom", fill="x", padx=14, pady=(2, 4))

        run = ttk.Frame(self.root)
        self.export_btn = ttk.Button(run, text="▶  Export", style="Accent.TButton", command=self.start_export)
        self.export_btn.pack(side="left")
        self.cancel_btn = ttk.Button(
            run, text="Cancel", style="App.TButton", command=self.cancel_export, state="disabled"
        )
        self.cancel_btn.pack(side="left", padx=(8, 0))
        ttk.Label(run, textvariable=self.status).pack(side="right")
        ttk.Label(run, textvariable=self.queue_status, style="Hint.TLabel").pack(side="right", padx=12)
        run.pack(side="bottom", fill="x", padx=14, pady=(4, 2))

        sumlab = ttk.Label(self.root, textvariable=self.summary, style="Hint.TLabel")
        sumlab.pack(side="bottom", fill="x", padx=14, pady=(6, 0))
        polish_gui_tree(self.root)
        install_global_wheel_scroll(self.root)

    # ========================================================================
    # PAGE BUILDER METHODS
    # ========================================================================

    def build_source_page(self, parent):
        """Build the Source page."""
        parent = ensure_scrollable_container(parent)
        V = self.V
        g = self.group(parent, _("notion_connection"))
        self.token_entry = ttk.Entry(g, textvariable=V["token"], show="•")
        self.field(
            g,
            _("integration_token"),
            self.token_entry,
            "Create one at notion.so/my-integrations, then in Notion open your page → ••• → "
            "Connections → add your integration.",
        )
        self.show_token = tk.BooleanVar(value=False)
        o = ttk.Frame(g)
        self.check(
            o,
            text=_("show_token"),
            variable=self.show_token,
            command=lambda: self.token_entry.config(show="" if self.show_token.get() else "•"),
        ).pack(side="left")
        self.check(o, text=_("remember_token"), key="remember_token").pack(side="left", padx=(16, 12))
        ttk.Button(
            o,
            text=_("open_integrations"),
            style="App.TButton",
            command=lambda: webbrowser.open("https://www.notion.so/my-integrations"),
        ).pack(side="left")
        self.field(g, "", o)
        self.tick(
            g,
            "allow_plaintext_secrets",
            _("allow_plaintext"),
            _("keyring_saving") if keyring_available() else _("no_keyring"),
        )

        g = self.group(parent, _("what_to_export"))
        self.field(
            g,
            _("saved_source"),
            self._build_source_combo(g, V),
            "Select a saved source or enter a new link below.",
        )
        self.field(
            g,
            _("database_page_link"),
            ttk.Entry(g, textvariable=V["database"]),
            "Paste the Notion link (or ID). To export several, separate links with spaces or commas.",
        )
        self.field(
            g,
            _("it_is_a"),
            self.combo(g, "source_type", SOURCE_TYPES, width=18),
            "Leave on Auto-detect unless the app guesses wrong.",
        )

    def build_pages_page(self, parent):
        """Build the Pages page."""
        parent = ensure_scrollable_container(parent)
        V = self.V
        g = self.group(parent, _("choose_pages"))
        pr = ttk.Frame(g)
        ttk.Button(pr, text=_("load_pages"), style="App.TButton", command=self.load_pages).pack(side="left")
        ttk.Button(pr, text=_("select_all"), style="App.TButton", command=lambda: self.select_pages(True)).pack(
            side="left", padx=6
        )
        ttk.Button(pr, text=_("clear"), style="App.TButton", command=lambda: self.select_pages(False)).pack(side="left")
        self.field(g, _("page_list"), pr, _("page_list_hint"))
        self.pages_list = CheckList(g, height=210, empty_text=_("page_list_hint"))
        self.field(g, "", self.pages_list)
        self.field(g, "", ttk.Label(g, textvariable=self.pages_list.info, style="Hint.TLabel"))

        g = self.group(parent, _("order_filter"))
        sr = ttk.Frame(g)
        self.sort_combo = ttk.Combobox(sr, textvariable=V["sort_by"], values=SORT_BUILTIN, width=22)
        self.sort_combo.pack(side="left")
        self.check(sr, text=_("descending"), key="sort_desc").pack(side="left", padx=(12, 0))
        self.field(g, _("sort_by"), sr)

        fr = ttk.Frame(g)
        self.filter_combo = ttk.Combobox(fr, textvariable=V["filter_prop"], width=16)
        self.filter_combo.pack(side="left")
        ttk.Combobox(
            fr,
            textvariable=V["filter_op"],
            values=["contains", "does not contain", "equals"],
            state="readonly",
            width=15,
        ).pack(side="left", padx=6)
        ttk.Entry(fr, textvariable=V["filter_value"], width=18).pack(side="left")
        self.field(g, _("only_pages_where"), fr, "Leave empty for no filter.")
        self.field(g, _("max_pages"), self.spin(g, "max_pages", 0, 100000), "0 = no limit.")

        g = self.group(parent, _("file_names"))
        self.field(g, _("name_format"), ttk.Entry(g, textvariable=V["name_format"]))
        pre = ttk.Combobox(g, values=NAME_PRESETS, state="readonly")
        pre.bind("<<ComboboxSelected>>", lambda _e: V["name_format"].set(pre.get()))
        self.field(g, _("examples"), pre)
        self.hint = tk.StringVar(
            value="Placeholders: {title} {date} {index} {created} {edited} {parent}\n"
            'Click "Load properties" (Design tab) to list your own.\n'
            "Formats: {date:%d-%m-%Y}   {title:40} (truncate)"
        )
        self.note(g, "", self.hint)
        self.field(g, "", ttk.Button(g, text=_("preview_names"), style="App.TButton", command=self.preview_names))

    def build_formats_page(self, parent):
        """Build the Formats page."""
        parent = ensure_scrollable_container(parent)
        V = self.V
        g = self.group(parent, _("export_as"))
        ff = ttk.Frame(g)
        for col in range(4):
            ff.columnconfigure(col, minsize=110)
        for n, k in enumerate(FORMATS):
            self.check(ff, text=FORMAT_LABELS[k], key="fmt_" + k).grid(
                row=n // 4, column=n % 4, sticky="w", padx=(0, 16), pady=3
            )
        self.field(g, _("formats"), ff)

        g = self.group(parent, _("sub_pages"))
        self.field(
            g,
            _("sub_pages"),
            self.combo(g, "sub_mode", SUB_MODES),
            "Skip, put inside the parent page, or export each as its own file.",
        )
        self.field(g, _("depth"), self.spin(g, "sub_depth", 1, 10), _("depth_hint"))
        self.tick(g, "sub_dbs", _("sub_dbs"))

        g = self.group(parent, _("combined_file"))
        self.tick(g, "combine", _("combined_file"))

        g = self.group(parent, _("markdown_databases"))
        self.field(
            g,
            _("markdown_flavour"),
            self.combo(g, "md_preset", MD_PRESETS, width=18),
            "GFM = tables, task lists, <details>.  Vanilla = no raw HTML.  Obsidian = [[wikilinks]], callouts, tags.",
        )
        self.field(
            g,
            _("database_extras"),
            self.combo(g, "db_export", DB_EXPORT_MODES, width=22),
            "Index page / table of properties (links to every exported file) or a CSV of all properties.",
        )

    def build_design_page(self, parent):
        """Build the Design page."""
        parent = ensure_scrollable_container(parent)
        V = self.V
        g = self.group(parent, _("quick_style"))
        pc = ttk.Combobox(g, textvariable=V["theme_preset"], values=list(STYLE_PRESETS), state="readonly")
        pc.bind("<<ComboboxSelected>>", self.apply_preset)
        self.field(
            g,
            _("style_preset"),
            pc,
            "Picks fonts, spacing and colors in one click. You can still change every setting below.",
        )

        g = self.group(parent, _("fonts"))
        self.font_field(
            g,
            _("body_font"),
            "font_family",
            False,
            'Press "Choose font..." to see every font in its own style.',
        )
        self.font_field(g, _("heading_font"), "heading_font", True)
        self.tick(
            g,
            "web_fonts",
            _("google_fonts"),
            "Fonts such as Inter, Lora, Playfair Display or Cairo are not on most PCs. Tick this to use them.",
        )
        self.field(g, _("font_size"), self.spin(g, "base_font_size", 10, 28))
        self.field(g, _("line_spacing"), self.spin(g, "line_spacing", 1.0, 3.0, 0.1))
        self.field(g, _("text_alignment"), self.combo(g, "text_align", TEXT_ALIGNS, width=14))
        self.field(g, _("title_alignment"), self.combo(g, "heading_align", HEAD_ALIGNS, width=14))

        g = self.group(parent, _("color"))
        cr = ttk.Frame(g)
        ttk.Entry(cr, textvariable=V["accent_color"], width=10).pack(side="left")
        self.swatch = tk.Label(cr, width=4, relief="solid", borderwidth=1)
        self.swatch.pack(side="left", padx=8, ipady=1)
        ttk.Button(cr, text=_("choose"), style="App.TButton", command=self.pick_color).pack(side="left")
        V["accent_color"].trace_add("write", self.update_swatch)
        self.update_swatch()
        self.field(g, _("accent_color"), cr, "Used for headings, links, quote bars and the title line.")

        g = self.group(parent, _("title_area"))
        self.tick(g, "title_separator", _("show_line"))
        self.field(g, _("page_icon"), self.combo(g, "icon_mode", ICON_MODES, width=22))
        icon_row = ttk.Frame(g)
        ttk.Entry(icon_row, textvariable=V["icon_custom_file"]).pack(side="left", fill="x", expand=True)
        ttk.Button(icon_row, text=_("choose"), style="App.TButton", command=self.choose_icon_file).pack(
            side="left", padx=(6, 0)
        )
        self.field(g, _("custom_icon"), icon_row, 'Used only when "Custom icon file" is selected above.')
        self.tick(g, "cover_page", _("cover_page"))

        g = self.group(parent, _("properties"))
        self.field(
            g,
            _("layout"),
            self.combo(g, "prop_layout", PROP_LAYOUTS, width=22),
            "Notion Table · Inline Pills · Minimalist List · Hidden",
        )
        self.field(
            g,
            _("date_format"),
            self.combo(g, "date_format_props", DATE_PRESETS, state="normal", width=22),
            "Or type any pattern, e.g. %d.%m.%Y",
        )
        self.field(
            g,
            "",
            ttk.Button(g, text=_("load_properties"), style="App.TButton", command=self.load_props),
            "Load the list, then keep selected only the properties you want shown.",
        )
        self.props_list = CheckList(
            g, height=150, empty_text='Press "Load properties" first (all are shown until then).'
        )
        self.field(g, _("show_these"), self.props_list, "Untick the properties you do not want in the export.")
        pb = ttk.Frame(g)
        ttk.Button(pb, text=_("tick_all"), style="App.TButton", command=lambda: self.props_list.select_all(True)).pack(
            side="left"
        )
        ttk.Button(
            pb, text=_("untick_all"), style="App.TButton", command=lambda: self.props_list.select_all(False)
        ).pack(side="left", padx=6)
        ttk.Label(pb, textvariable=self.props_list.info, style="Hint.TLabel").pack(side="left", padx=8)
        self.field(g, "", pb)

        g = self.group(parent, _("content"))
        self.tick(g, "render_math", _("render_math"))
        self.field(
            g,
            _("math_engine"),
            self.combo(g, "math_engine", MATH_ENGINES, width=22),
            "Bundled = works offline (adds ~600 KB to each HTML file). CDN = needs internet. None = plain LaTeX text.",
        )
        self.tick(
            g,
            "rewrite_links",
            _("linked_pages"),
            "Links to pages that are exported too become relative links that work offline (HTML and Markdown).",
        )
        self.tick(g, "expand_toggles", _("expand_toggles"))
        self.field(g, _("links"), self.combo(g, "links", LINK_MODES))
        self.tick(g, "clean_layout", _("clean_layout"))
        self.css_text = tk.Text(g, height=5, width=50, bg="#ffffff", wrap="word")
        self.style_text_widget(self.css_text, monospace=True)
        self.css_text.insert("1.0", self.cfg0.get("custom_css", ""))
        self.field(g, _("custom_css"), self.css_text, "For experts. Example: h1 { color: #c00; }")

    def build_images_page(self, parent):
        """Build the Images page."""
        parent = ensure_scrollable_container(parent)
        V = self.V
        g = self.group(parent, _("images_inside"))
        self.field(
            g,
            _("handling"),
            self.combo(g, "img_handling", IMG_MODES),
            'Notion image links expire after about an hour, so "Embed" or "Save locally" is safest.',
        )
        self.tick(g, "optimize_images", _("optimize"))
        self.field(
            g,
            _("max_image_size"),
            self.spin(g, "image_max_px", 600, 4000, 100, 8),
            "Saved image files are never changed — only the copy inside the PDF / Word file.",
        )

        g = self.group(parent, _("image_layout"))
        self.tick(g, "maximize_images", _("maximize"))
        self.tick(g, "one_image_per_page", _("one_per_page"))
        self.tick(g, "show_image_names", _("show_names"))
        cf = ttk.Frame(g)
        ttk.Combobox(cf, textvariable=V["caption_format"], values=CAPTION_FMTS, width=28).pack(side="left")
        self.field(g, _("caption_format"), cf, "Placeholders: {name} {ext} {n} {original} {caption}")

        g = self.group(parent, _("save_images"))
        self.field(
            g,
            _("file_name_format"),
            ttk.Entry(g, textvariable=V["img_format"]),
            "Placeholders: {page} {title} {n} {caption} {original} {date} {index} {parent}",
        )
        ip = ttk.Combobox(g, values=IMG_PRESETS, state="readonly")
        ip.bind("<<ComboboxSelected>>", lambda _e: V["img_format"].set(ip.get()))
        self.field(g, _("examples"), ip)
        self.tick(g, "img_subfolder", _("img_subfolder"))
        self.tick(g, "img_cover", _("img_cover"))

    def build_pdf_page(self, parent):
        """Build the PDF page."""
        parent = ensure_scrollable_container(parent)
        g = self.group(parent, _("page"))
        self.field(g, _("page_size"), self.combo(g, "page_size", PAGE_SIZES, width=14))
        self.field(g, _("orientation"), self.combo(g, "orientation", ["Portrait", "Landscape"], width=14))
        self.field(
            g, _("margin"), self.spin(g, "margin_mm", 0, 50), "20 mm is comfortable for A4. Use 10 for denser pages."
        )
        self.field(g, _("scale"), self.spin(g, "scale", 10, 200))
        self.tick(g, "print_background", _("print_background"))
        self.tick(
            g,
            "remove_blank_pages",
            _("remove_blank"),
            "Deletes pages that contain no text, image or drawing (for example after a page break).",
        )

        g = self.group(parent, _("page_numbers"))
        self.tick(g, "page_numbers", _("page_numbers"))
        self.field(g, _("position"), self.combo(g, "page_num_position", PAGENUM_POS, width=18))
        self.field(g, _("format"), self.combo(g, "page_num_format", PAGENUM_FMT, width=18))

    def build_output_page(self, parent):
        """Build the Output page."""
        parent = ensure_scrollable_container(parent)
        V = self.V
        g = self.group(parent, _("save_location"))
        orow = ttk.Frame(g)
        ttk.Entry(orow, textvariable=V["save_dir"]).pack(side="left", fill="x", expand=True)
        ttk.Button(orow, text=_("browse"), style="App.TButton", command=self.choose_folder).pack(
            side="left", padx=(6, 0)
        )
        self.field(g, _("output_folder"), orow)

        g = self.group(parent, _("pdf_files"))
        self.field(g, _("pdf_output"), self.combo(g, "output_mode", OUTPUT_MODES))
        self.field(g, _("merged_name"), ttk.Entry(g, textvariable=V["merged_name"]))
        self.tick(g, "bookmarks", _("bookmarks"))

        g = self.group(parent, _("speed_reliability"))
        self.field(
            g,
            _("parallel_downloads"),
            self.spin(g, "workers", 1, 8),
            _("download_hint"),
        )
        self.tick(g, "incremental", _("incremental_sync"), _("incremental_hint"))
        self.tick(g, "force", _("force_export"))
        self.tick(g, "skip_existing", _("skip_existing"))
        self.field(g, _("retries"), self.spin(g, "retries", 0, 5))
        self.tick(g, "profile_timing", _("profile_timing"))

    def build_databases_page(self, parent):
        """Build the Databases page."""
        parent = ensure_scrollable_container(parent)
        g = self.group(parent, _("database_settings"))
        self.field(
            g,
            _("db_export"),
            self.combo(g, "db_export", DB_EXPORT_MODES, width=22),
            "Index page / table of properties (links to every exported file) or a CSV of all properties.",
        )

        g = self.group(parent, _("property_display"))
        self.field(
            g,
            _("prop_layout"),
            self.combo(g, "prop_layout", PROP_LAYOUTS, width=22),
            "Notion Table · Inline Pills · Minimalist List · Hidden",
        )
        self.field(
            g,
            _("date_format_props"),
            self.combo(g, "date_format_props", DATE_PRESETS, state="normal", width=22),
            "Or type any pattern, e.g. %d.%m.%Y",
        )

        g = self.group(parent, _("database_sources"))
        sr = ttk.Frame(g)
        ttk.Button(
            sr,
            text=_("manage_sources"),
            style="App.TButton",
            command=lambda: self.presenter.manage_sources() if self.presenter else None,
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            sr,
            text=_("add_source"),
            style="App.TButton",
            command=lambda: self.presenter.show_add_source_dialog() if self.presenter else None,
        ).pack(side="left")
        self.field(
            g, _("saved_sources"), sr, "Add, edit, or delete saved database sources with their export settings."
        )

    def run(self):
        install_global_wheel_scroll(self.root)
        polish_gui_tree(self.root)
        install_global_wheel_scroll(self.root)
        self.root.mainloop()


def main():
    if tk is None:
        raise SystemExit("Tkinter is not available in this Python installation.")
    _windows_integration()

    import traceback

    try:
        App().run()
        return 0
    except Exception as e:
        error_msg = traceback.format_exc()
        print(f"Fatal error: {error_msg}", file=sys.stderr)
        try:
            temp_root = tk.Tk()
            temp_root.withdraw()
            messagebox.showerror("PageOut Error", f"An unexpected error occurred:\n\n{e}\n\nSee console for details.")
            temp_root.destroy()
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())