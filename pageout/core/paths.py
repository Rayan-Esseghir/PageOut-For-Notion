"""Resource paths (works as .py and as PyInstaller .exe)."""

import sys
from pathlib import Path


def _resource_dir() -> Path:
    """Return the directory where bundled resources live (or the script dir)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent.parent  # project root (contains icon.ico)


RESOURCE_DIR = _resource_dir()


def resource_path(rel: str) -> Path:
    """Resolve a resource path that works both as .py and compiled .exe."""
    return RESOURCE_DIR / rel
