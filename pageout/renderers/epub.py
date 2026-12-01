from typing import Any

"""EPUB renderer (reads IR only)."""

import uuid

from pageout.core.ir import plain_text
from pageout.renderers.base import R
from pageout.renderers.html import blocks_html, esc

_EPUB_CSS = """
@charset "UTF-8";
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; margin: 0 1.5cm; }
h1, h2, h3 { color: #37352f; }
h1 { border-bottom: 2px solid #37352f; padding-bottom: 0.3em; }
h2 { border-bottom: 1px solid #d1d5db; padding-bottom: 0.2em; }
p { margin: 0.8em 0; }
code { background: #f4f4f4; padding: 0.2em 0.4em; border-radius: 3px; font-family: Consolas, monospace; }
pre { background: #f4f4f4; padding: 1em; border-radius: 5px; overflow-x: auto; }
"""

_EPUB_PAGE_TEMPLATE = """<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">
<head>
    <meta charset="UTF-8" />
    <title>{title}</title>
    <link rel="stylesheet" type="text/css" href="style/nav.css" />
</head>
<body>
{body}
</body>
</html>
"""


def build_epub(title: str, icon_text: str, rows: list, tree, r: R, path: str, cfg: dict) -> None:
    """Build an EPUB file using ebooklib."""
    try:
        from ebooklib import epub
    except ImportError:
        raise Exception("EPUB export needs: pip install ebooklib")

    book = epub.EpubBook()
    lang = cfg.get("epub_language", "en")

    book.set_identifier(str(uuid.uuid4()))
    book.set_title(title)
    book.set_language(lang)
    book.add_author(cfg.get("epub_author", "PageOut for Notion"))

    desc = cfg.get("epub_description", "Notion export")
    if desc:
        book.add_metadata("DC", "description", desc)

    publisher = cfg.get("epub_publisher", "PageOut for Notion")
    book.add_metadata("DC", "publisher", publisher)

    # CSS
    style = cfg.get("custom_css", "") or _EPUB_CSS
    nav_css = epub.EpubItem(
        uid="style_nav",
        file_name="style/nav.css",
        media_type="text/css",
        content=style,
    )
    book.add_item(nav_css)

    # Table of contents page
    toc_page = epub.EpubHtml(
        title="Table of Contents",
        file_name="toc.xhtml",
        lang=lang,
        content=_build_toc(title, rows, cfg),
    )
    toc_page.add_item(nav_css)
    book.add_item(toc_page)

    # Main content
    img_counter = [0]
    body_content = blocks_html(tree, r, img_counter)
    if cfg.get("cover_page"):
        body_content = _page_icon_html(icon_text, cfg) + body_content

    main_item = epub.EpubHtml(
        title=title,
        file_name="content.xhtml",
        lang=lang,
        content=_EPUB_PAGE_TEMPLATE.format(title=esc(title), body=body_content),
    )
    main_item.add_item(nav_css)
    book.add_item(main_item)

    # Chapters
    chapters = []
    for sub in _extract_chapters(tree):
        chap = epub.EpubHtml(
            title=sub["title"],
            file_name=f"chapter-{sub['id']}.xhtml",
            lang=lang,
            content=_build_chapter(sub, cfg),
        )
        chap.add_item(nav_css)
        book.add_item(chap)
        chapters.append(chap)

    # Navigation & spine
    book.toc = [main_item] + chapters
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", toc_page, main_item] + chapters

    epub.write_epub(path, book, {})


def _page_icon_html(icon_text: str, cfg: dict) -> str:
    """Return HTML for page icon."""
    mode = cfg.get("icon_mode", "Show page icon")
    if mode == "Hide icon" or not icon_text:
        return ""
    return f'<p class="page-icon">{esc(icon_text)}&nbsp;</p>'


def _build_toc(title: str, rows: list, cfg: dict) -> str:
    """Build table of contents page."""
    lines = [f"<h1>{esc(title)}</h1>", '<ol class="toc">']
    for k, v in rows:
        lines.append(f"<li><span>{esc(k)}: </span><span>{esc(v)}</span></li>")
    lines.append("</ol>")

    return f"""<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">
<head>
    <meta charset="UTF-8" />
    <title>Table of Contents</title>
    <link rel="stylesheet" type="text/css" href="style/nav.css" />
</head>
<body>
{"".join(lines)}
</body>
</html>"""


def _build_nav(title: str, chapters: list) -> str:
    """Build navigation page."""
    if not chapters:
        return f"""<!DOCTYPE html>
<html>
<head><title>Navigation</title></head>
<body><h1>{esc(title)}</h1><p>No chapters.</p></body>
</html>"""

    toc_items = "".join(f'<li><a href="chapter-{c["id"]}.xhtml">{esc(c["title"])}</a></li>' for c in chapters)
    return f"""<!DOCTYPE html>
<html>
<head><title>Navigation</title></head>
<body><h1>{esc(title)}</h1><ol>{toc_items}</ol></body>
</html>"""


def _extract_chapters(tree) -> list:
    """Extract chapters from the block tree."""
    chapters: list[dict[str, Any]] = []

    def walk_blocks(blocks, depth=0):
        for b in blocks:
            if b.kind == "heading" and b.level == 1:
                # Found a potential chapter heading
                chapters.append({"id": str(len(chapters) + 1), "title": plain_text(b.text), "blocks": b.children or []})
            elif b.kind == "child_page" and b.sub:
                chapters.append({"id": str(len(chapters) + 1), "title": b.sub.title, "blocks": b.sub.blocks})
            walk_blocks(b.children, depth + 1)

    walk_blocks(tree)
    return chapters


def _build_chapter(chapter: dict, cfg: dict) -> str:
    """Build chapter content."""
    r = R(cfg, "epub")
    img_counter = [0]
    body = blocks_html(chapter.get("blocks", []), r, img_counter)
    return f"""<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">
<head>
    <meta charset="UTF-8" />
    <title>{esc(chapter["title"])}</title>
    <link rel="stylesheet" type="text/css" href="style/nav.css" />
</head>
<body>
<h1>{esc(chapter["title"])}</h1>
{body}
</body>
</html>
"""
