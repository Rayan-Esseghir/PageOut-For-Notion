"""Theme and styling support for the PageOut GUI.

Centralizes color tokens and ttk styling so every tab, dialog,
checkbox, button, and custom widget shares a cohesive appearance.
"""

import sys
from typing import Dict, Optional, Tuple

try:
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import ttk
except ImportError:
    tk = None
    ttk = None
    tkfont = None

try:
    from pageout.core.config import FONT_CATALOG, SAME_AS_BODY
except ImportError:
    FONT_CATALOG = []
    SAME_AS_BODY = "Same as body"

FONT_CATEGORY: Dict[str, str] = {
    "Sans-serif": "Helvetica",
    "Serif": "Times",
    "Monospace": "Courier",
}
GOOGLE_FONTS = {name for name, *_ in FONT_CATALOG}

# Theme color palettes
LIGHT_THEMES = {
    "light": {
        "bg": "#ffffff",
        "surface": "#f9fafb",
        "hover": "#f3f4f6",
        "fg": "#111827",
        "muted": "#6b7280",
        "border": "#d1d5db",
        "focus": "#3b82f6",
        "accent": "#2563eb",
        "accent_hover": "#1d4ed8",
        "select_bg": "#dbeafe",
        "select_fg": "#1e3a8a",
    },
    "Notion Classic": {
        "bg": "#ffffff",
        "surface": "#f7f6f3",
        "hover": "#efefef",
        "fg": "#37352f",
        "muted": "#6b7280",
        "border": "#d1d5db",
        "focus": "#37352f",
        "accent": "#37352f",
        "accent_hover": "#1f1e1b",
        "select_bg": "#e5e7eb",
        "select_fg": "#111827",
    },
    "Modern Blue": {
        "bg": "#ffffff",
        "surface": "#f8fafc",
        "hover": "#eff6ff",
        "fg": "#0f172a",
        "muted": "#64748b",
        "border": "#cbd5e1",
        "focus": "#2563eb",
        "accent": "#2563eb",
        "accent_hover": "#1d4ed8",
        "select_bg": "#dbeafe",
        "select_fg": "#1e3a8a",
    },
    "Clean Report": {
        "bg": "#ffffff",
        "surface": "#f8fafc",
        "hover": "#f0fdf4",
        "fg": "#0f172a",
        "muted": "#64748b",
        "border": "#cbd5e1",
        "focus": "#0f766e",
        "accent": "#0f766e",
        "accent_hover": "#115e59",
        "select_bg": "#ccfbf1",
        "select_fg": "#134e4a",
    },
}


class ThemeManager:
    """Manages GUI themes and unified ttk/tk styling."""

    def __init__(self, root):
        self.root = root
        self.current_theme = "light"
        self.colors = dict(LIGHT_THEMES["light"])
        self.style = ttk.Style(root)
        self.apply_theme("light")

    def apply_theme(self, theme_name: str = "light"):
        """Apply a theme by name and configure all shared widget styles."""
        self.current_theme = theme_name
        self.colors = dict(LIGHT_THEMES.get(theme_name, LIGHT_THEMES["light"]))
        self._select_base_theme()
        self._configure_styles()
        self._configure_tk_defaults()

    def _select_base_theme(self):
        """Select the native/clean base ttk theme before applying custom overrides."""
        try:
            available = set(self.style.theme_names())
            if sys.platform.startswith("win") and "vista" in available:
                self.style.theme_use("vista")
            elif sys.platform == "darwin" and "aqua" in available:
                self.style.theme_use("aqua")
            elif "clam" in available:
                self.style.theme_use("clam")
        except Exception:
            pass

    def _configure_styles(self):
        """Configure all ttk widget styles consistently."""
        c = self.colors
        try:
            family = "Segoe UI" if sys.platform.startswith("win") else (
                "SF Pro Text" if sys.platform == "darwin" else "Helvetica"
            )
            base_font = (family, 10)
            self.style.configure(".", font=base_font, background=c["bg"], foreground=c["fg"])
            if tkfont:
                tkfont.nametofont("TkDefaultFont").configure(size=10, family=family)
                tkfont.nametofont("TkTextFont").configure(size=10, family=family)
        except Exception:
            pass

        # Containers & labels
        self.style.configure("TFrame", background=c["bg"])
        self.style.configure("Surface.TFrame", background=c["surface"])
        self.style.configure("TLabel", background=c["bg"], foreground=c["fg"])
        self.style.configure("Hint.TLabel", background=c["bg"], foreground=c["muted"], font=("", 9))
        self.style.configure("Head.TLabel", background=c["bg"], foreground=c["fg"], font=("", 15, "bold"))
        self.style.configure("Section.TLabel", background=c["bg"], foreground="#374151", font=("", 9, "bold"))

        # LabelFrames (section cards)
        self.style.configure("TLabelframe", background=c["bg"], bordercolor=c["border"])
        self.style.configure("TLabelframe.Label", background=c["bg"], foreground="#374151", font=("", 9, "bold"))
        self.style.configure("Group.TLabelframe", background=c["bg"], bordercolor=c["border"], padding=(14, 10))
        self.style.configure(
            "Group.TLabelframe.Label", background=c["bg"], foreground="#374151", font=("", 9, "bold")
        )

        # Unified Checkbuttons & Radiobuttons
        self.style.configure("TCheckbutton", background=c["bg"], foreground=c["fg"], padding=(2, 3))
        self.style.configure("App.TCheckbutton", background=c["bg"], foreground=c["fg"], padding=(2, 3))
        self.style.map(
            "App.TCheckbutton",
            background=[("active", c["bg"]), ("disabled", c["bg"])],
            foreground=[("disabled", c["muted"])],
        )

        self.style.configure("Checklist.TCheckbutton", background=c["bg"], foreground=c["fg"], padding=(6, 4))
        self.style.map(
            "Checklist.TCheckbutton",
            background=[("active", c["hover"]), ("selected", c["bg"])],
            foreground=[("disabled", c["muted"])],
        )

        self.style.configure("TRadiobutton", background=c["bg"], foreground=c["fg"], padding=(2, 3))
        self.style.configure("App.TRadiobutton", background=c["bg"], foreground=c["fg"], padding=(2, 3))
        self.style.map(
            "App.TRadiobutton",
            background=[("active", c["bg"])],
            foreground=[("disabled", c["muted"])],
        )

        # Buttons
        self.style.configure("TButton", padding=(10, 4))
        self.style.configure("App.TButton", padding=(10, 4))
        self.style.configure("Accent.TButton", font=("", 10, "bold"), padding=(18, 7))

        # Sidebar navigation buttons
        self.style.configure("Sidebar.TButton", anchor="w", padding=(12, 8), font=("", 10))
        self.style.map(
            "Sidebar.TButton",
            background=[("pressed", c["select_bg"]), ("active", c["hover"])],
            foreground=[("pressed", c["select_fg"]), ("active", c["accent"])],
        )

        # Notebook & Treeview
        self.style.configure("TNotebook", background=c["bg"])
        self.style.configure("TNotebook.Tab", padding=(12, 6))
        self.style.configure("Treeview", rowheight=24, fieldbackground=c["bg"], background=c["bg"])
        self.style.configure("Treeview.Heading", font=("", 9, "bold"))

    def _configure_tk_defaults(self):
        """Align raw tk widgets (root, Listbox, Menu) with the active palette."""
        c = self.colors
        try:
            self.root.configure(bg=c["bg"])
            self.root.option_add("*Listbox.background", c["bg"])
            self.root.option_add("*Listbox.foreground", c["fg"])
            self.root.option_add("*Listbox.selectBackground", c["select_bg"])
            self.root.option_add("*Listbox.selectForeground", c["select_fg"])
        except Exception:
            pass

    def get_accent_color(self) -> str:
        """Get the current accent color for the active theme."""
        return self.colors.get("accent", "#37352f")


def get_font_family(installed_fonts: set, font_name: str) -> Optional[str]:
    """Get the actual font family to use for a font name, or None if not installed."""
    if font_name == SAME_AS_BODY:
        return None
    if font_name in FONT_CATEGORY:
        return FONT_CATEGORY[font_name]
    if font_name in installed_fonts:
        return font_name
    return None


def get_available_fonts(root) -> Tuple[set, list]:
    """Get set of installed fonts and list of generic font families."""
    try:
        installed = {f for f in tkfont.families(root) if not f.startswith("@")}
    except Exception:
        installed = set()
    return installed, ["Sans-serif", "Serif", "Monospace"]