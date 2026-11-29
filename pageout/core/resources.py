"""Resource loading helpers that work from source and installed wheel."""

import importlib.resources
from pathlib import Path


def resource_path(rel_path: str) -> Path:
    """
    Return an absolute filesystem Path to a package resource.
    Works both when running from source and from an installed wheel.
    """
    # When running from source (editable install or python -m pageout),
    # the package is available as a directory.
    # When installed as a wheel, use importlib.resources.
    try:
        # Convert Traversable to Path via as_posix() for mypy safety
        return Path(str(importlib.resources.files("pageout") / rel_path))
    except (ImportError, AttributeError):
        # Fallback for older Python or edge cases
        base = Path(__file__).parent.parent
        return base / rel_path


def resource_bytes(rel_path: str) -> bytes:
    """Read a resource as bytes."""
    try:
        return importlib.resources.files("pageout").joinpath(rel_path).read_bytes()
    except (ImportError, AttributeError, FileNotFoundError):
        # Fallback
        path = resource_path(rel_path)
        if path.exists():
            return path.read_bytes()
        raise FileNotFoundError(f"Resource not found: {rel_path}")


def resource_text(rel_path: str, encoding: str = "utf-8") -> str:
    """Read a resource as text."""
    try:
        return importlib.resources.files("pageout").joinpath(rel_path).read_text(encoding=encoding)
    except (ImportError, AttributeError, FileNotFoundError):
        path = resource_path(rel_path)
        if path.exists():
            return path.read_text(encoding=encoding)
        raise FileNotFoundError(f"Resource not found: {rel_path}")


# Specific resource accessors
def katex_js() -> str:
    """Get KaTeX JavaScript content."""
    return resource_text("assets/katex/katex.min.js")


def katex_css() -> str:
    """Get KaTeX CSS content."""
    return resource_text("assets/katex/katex.inline.css")


def banner_image() -> bytes:
    """Get banner image bytes."""
    return resource_bytes("assets/banner.jpg")


def app_icon_ico() -> Path:
    """Get path to icon.ico (for Tkinter iconbitmap)."""
    return resource_path("assets/icon.ico")


def app_icon_png() -> Path:
    """Get path to icon.png."""
    return resource_path("assets/icon.png")
