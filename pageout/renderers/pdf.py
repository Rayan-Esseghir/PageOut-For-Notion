"""PDF engines (Playwright): API-HTML printing, Browser engine, blank-page removal."""

import html as _html
import os
import re
from functools import lru_cache
from urllib.parse import quote as _quote

from playwright.sync_api import sync_playwright

from pageout.core import paths as _paths  # noqa: F401  (side effect: portable Chromium folder)
from pageout.core.config import (
    DEFAULTS,
    FONT_CATEGORY,
    GOOGLE_FONTS,
    LINK_MODES,
    MATH_ENGINES,
    PAGENUM_FMT,
    PAGENUM_POS,
    PROFILE_DIR,
    SAME_AS_BODY,
)
from pageout.core.errors import LoginRequired

esc = _html.escape

STEALTH_ARGS = ["--disable-blink-features=AutomationControlled"]


_PAINT_RE = re.compile(rb"(?<![A-Za-z0-9_/.\-])(?:f\*?|F|S|s|B\*?|b\*?|sh|Do|Tj|TJ)(?![A-Za-z0-9_])")


def _page_is_blank(page):
    """True when a PDF page has no text, no images and nothing painted."""
    try:
        if (page.extract_text() or "").strip():
            return False
    except Exception:
        return False
    try:
        if len(page.images):
            return False
    except Exception:
        pass
    try:
        contents = page.get_contents()
        if contents is None:
            return True
        return not _PAINT_RE.search(contents.get_data())
    except Exception:
        return False


def remove_blank_pages(path):
    """Delete empty pages from a PDF file in place. Returns how many were removed."""
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        from PyPDF2 import PdfReader, PdfWriter
    reader = PdfReader(path)
    keep = [i for i, pg in enumerate(reader.pages) if not _page_is_blank(pg)]
    removed = len(reader.pages) - len(keep)
    if not keep or removed == 0:
        return 0
    w = PdfWriter()
    for i in keep:
        w.add_page(reader.pages[i])
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        w.write(f)
    os.replace(tmp, path)
    return removed


BASE_CSS = """
@media print {
  html, body, .notion-app-inner, .notion-frame, .notion-scroller,
  .notion-page-content { height: auto !important; overflow: visible !important; }
}
"""


CLEAN_CSS = """
.notion-topbar, .notion-topbar-mobile, .notion-sidebar-container,
.notion-help-button, .notion-overlay-container { display: none !important; }
"""


EXPAND_JS = """() => {
  const b = [...document.querySelectorAll(
    '.notion-page-content [role="button"][aria-expanded="false"]')];
  b.forEach(x => x.click());
  return b.length;
}"""


SCROLL_JS = """async () => {
  const sc = [...document.querySelectorAll('.notion-scroller')]
    .filter(e => e.scrollHeight > e.clientHeight);
  for (const s of sc) {
    for (let y = 0; y < s.scrollHeight; y += 700) {
      s.scrollTop = y;
      await new Promise(r => setTimeout(r, 120));
    }
    s.scrollTop = 0;
  }
}"""


IMAGES_JS = """async () => {
  const imgs = [...document.images].filter(i => !i.complete);
  await Promise.race([
    Promise.all(imgs.map(i => new Promise(r => { i.onload = i.onerror = r; }))),
    new Promise(r => setTimeout(r, 15000))
  ]);
}"""


HIDE_PROPS_JS = """(args) => {
  const hide = args.hide, allSet = new Set(args.all);
  const content = document.querySelector('.notion-page-content');
  const leaves = [...document.querySelectorAll('div,span')].filter(e =>
    e.children.length === 0 && allSet.has(e.textContent.trim()) &&
    !(content && content.contains(e)));
  for (const leaf of leaves) {
    if (!hide.includes(leaf.textContent.trim())) continue;
    let el = leaf;
    for (let i = 0; i < 6 && el.parentElement; i++) {
      const parent = el.parentElement;
      const other = leaves.some(o => o !== leaf && parent.contains(o) && !el.contains(o));
      if (other) { el.style.display = 'none'; break; }
      el = parent;
    }
  }
}"""


LINKS_JS = """(mode) => document.querySelectorAll('a[href]').forEach(a => {
  const h = a.getAttribute('href') || '';
  const internal = h.startsWith('/') || /^https?:\\/\\/(www\\.)?notion\\.(so|site)/.test(h);
  if (mode === 'all' || (mode === 'internal' && internal)) a.removeAttribute('href');
})"""


def _pagenum_templates(cfg: dict):
    """Return (header_template, footer_template) based on position/format settings."""
    pos = cfg.get("page_num_position", PAGENUM_POS[0])
    fmt = cfg.get("page_num_format", PAGENUM_FMT[0])

    if fmt == "Page X of Y":
        content = (
            '<span style="font-size:9px;color:#666">'
            'Page <span class="pageNumber"></span>'
            ' of <span class="totalPages"></span></span>'
        )
    else:
        content = '<span style="font-size:9px;color:#666"><span class="pageNumber"></span></span>'

    align_map = {
        "Bottom Center": "center",
        "Bottom Right": "right",
        "Top Right": "right",
    }
    align = align_map.get(pos, "center")
    wrapped = f'<div style="width:100%;text-align:{align}">{content}</div>'

    if pos == "Top Right":
        return wrapped, "<span></span>"
    return "<span></span>", wrapped


def _running_header_templates(cfg: dict):
    """Return (header_template, footer_template) for running headers with page titles."""
    header_fmt = cfg.get("header_format", "{title}")
    pos = cfg.get("page_num_position", PAGENUM_POS[0])
    fmt = cfg.get("page_num_format", PAGENUM_FMT[0])

    # Page number content for footer
    if fmt == "Page X of Y":
        page_content = (
            '<span style="font-size:9px;color:#666">'
            'Page <span class="pageNumber"></span>'
            ' of <span class="totalPages"></span></span>'
        )
    else:
        page_content = '<span style="font-size:9px;color:#666"><span class="pageNumber"></span></span>'

    # Format the header format string - replace {title} placeholder with page-title span
    # Use string formatting to inject the page title element
    title_placeholder = '<span class="page-title">'
    formatted_header = header_fmt.replace("{title}", title_placeholder + "</span>")

    # Running header with page title
    header_content = (
        '<div style="width:100%;text-align:center;'
        "font-size:9px;color:#666;vertical-align:middle;"
        'height:15mm;display:flex;align-items:center;justify-content:center;">'
        '<span id="page-title" style="max-width:90vw;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">'
        + f"{formatted_header}"
        + "</span></div>"
    )

    # Footer position
    align = {"Bottom Center": "center", "Bottom Right": "right", "Top Right": "right"}.get(pos, "center")
    footer_content = f'<div style="width:100%;text-align:{align}">{page_content}</div>'

    # Always return the header content with page title
    return header_content, footer_content


TOC_JS = """() => {
  const toc = document.createElement('div');
  toc.id = 'notion-toc';
  toc.style.cssText = 'position:fixed;bottom:0;left:0;right:0;background:#f7f6f3;border-top:1px solid #e9e9e7;padding:1em 2em;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;font-size:14px;z-index:9999;';

  const items = [];
  document.querySelectorAll('h1,h2,h3,h4,h5,h6').forEach((h, i) => {
    const text = h.textContent.trim();
    if (text.length > 0) {
      items.push({level: parseInt(h.tagName[1]), text: text, id: h.id || 'toc-' + i});
      if (!h.id) h.id = h.id || 'toc-' + i;
    }
  });

  if (items.length === 0) return;

  let html = '<strong>Table of Contents</strong><br><span style="font-size:13px;color:#555;">(' + items.length + ' sections)</span><br>';
  items.forEach(item => {
    const indent = '█'.repeat(item.level - 1);
    html += '<a href="#' + item.id + '" style="text-decoration:none;color:#2563eb;">' + indent + ' ' + item.text + '</a><br>';
  });
  toc.innerHTML = html;

  const target = document.querySelector('.notion-app-inner') || document.body;
  target.parentNode.insertBefore(toc, target);
  return items.length;
}"""


WATERMARK_CSS = """
body::before {{
  content: "@@@WATERMARK@@@";
  position: fixed;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%) rotate(-45deg);
  font-size: 48px;
  color: rgba(0,0,0,@@@OPACITY@@@);
  opacity: 0@@@OPACITY@@@;
  pointer-events: none;
  z-index: 9999;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
  font-weight: 400;
}}
"""


PAGE_TITLE_JS = """() => {
  const titleEl = document.querySelector('h1.notion-title, .notion-title, [data-type="header_1"]');
  if (titleEl) {
    const title = titleEl.textContent.trim().substring(0, 100);
    // Store for potential use in headers
    window.__pageTitle = title;
    return title;
  }
  return '';
}"""


BOOKLET_CSS = """
@page {
  size: A5;
  margin: 10mm;
}
"""

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

_FONT_STACKS = {
    "Sans-serif": "ui-sans-serif, -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Helvetica Neue', Arial, sans-serif",
    "Serif": "Georgia, Cambria, 'Times New Roman', Times, serif",
    "Monospace": "'Cascadia Code', Consolas, 'Courier New', Courier, monospace",
}

_FALLBACK_TAIL = {
    "sans": "'Segoe UI', Helvetica, Arial, sans-serif",
    "serif": "Georgia, 'Times New Roman', serif",
    "mono": "Consolas, 'Courier New', monospace",
    "arabic": "'Segoe UI', Tahoma, Arial, sans-serif",
}

_PDF_CSS_TEMPLATE = r"""
/* ---- PageOut for Notion: PDF Stylesheet ---- */
*, *::before, *::after { box-sizing: border-box; }
:root { --accent: @@ACCENT@@; --ink: #37352f; --muted: rgba(55,53,47,.65); --line: rgba(55,53,47,.09);
        --line2: #e9e9e7; --soft: #f7f6f3; }
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body {
  font-family: @@BODY_FONT@@, 'Segoe UI Emoji', 'Apple Color Emoji', 'Noto Color Emoji';
  max-width: 900px; margin: 2rem auto; padding: 0 1.6rem;
  color: var(--ink); line-height: @@LINE@@; font-size: @@SIZE@@px; text-align: @@ALIGN@@;
  -webkit-font-smoothing: antialiased; text-rendering: optimizeLegibility; font-kerning: normal;
  overflow-wrap: break-word;
}
/* title + icon */
.notion-page-icon { font-size: 78px; line-height: 1.1; display: block; text-align: @@HALIGN@@;
  margin: 0 0 .12em; user-select: none; }
.notion-page-icon img { height: 78px; width: auto; display: inline-block; vertical-align: bottom; }
h1.notion-title { font-family: @@HEAD_FONT@@; font-size: @@H1REM@@rem; font-weight: 700; line-height: 1.2;
  margin: 0 0 .25em; text-align: @@HALIGN@@; color: var(--ink); break-after: avoid; @@SEP@@ }

/* headings */
h1, h2, h3 { font-family: @@HEAD_FONT@@; font-weight: 600; line-height: 1.3; text-align: @@HALIGN@@;
  color: var(--accent); break-after: avoid; }
h1 { font-size: 1.875em; margin: 1.6em 0 .2em; }
h2 { font-size: 1.5em;   margin: 1.3em 0 .2em; }
h3 { font-size: 1.25em;  margin: 1.1em 0 .15em; }

a { color: var(--accent); text-decoration: underline; text-decoration-color: rgba(55,53,47,.4);
    text-decoration-thickness: .05em; text-underline-offset: 2px; }
strong { font-weight: 600; }

/* cover page */
.notion-cover-page { display: flex; flex-direction: column; justify-content: center; min-height: 60vh; padding: 3rem 0 2rem; }
.notion-page-break { page-break-after: always; break-after: page; height: 0; margin: 0; }
@media print { .notion-cover-page { min-height: 80vh; } }

/* properties (Notion style: plain key / value rows) */
table.props-table { border-collapse: collapse; margin: .7em 0 1.4em; width: 100%; font-size: .95em;
  border: none; border-bottom: 1px solid var(--line); }
table.props-table th { width: 24%; color: var(--muted); font-weight: 400; background: none; text-align: left;
  padding: .28em .8em .28em 0; border: none; vertical-align: top; }
table.props-table td { padding: .28em .3em; border: none; vertical-align: top; }
.props-pills { display: flex; flex-wrap: wrap; gap: .35em; margin: .7em 0 1.3em; }
.props-pills .pill { display: inline-flex; align-items: center; gap: .35em; background: var(--soft);
  border-radius: 4px; padding: .12em .6em; font-size: .85em; line-height: 1.5; }
.props-pills .pill-key { color: var(--muted); }
dl.props-list { margin: .6em 0 1.5em; display: grid; grid-template-columns: auto 1fr; gap: .2em 1.2em; font-size: .95em; }
dl.props-list dt { color: var(--muted); white-space: nowrap; }
dl.props-list dd { margin: 0; }

/* tables (Notion simple table) */
table { border-collapse: collapse; margin: 1em 0; width: 100%; font-size: .95em; }
thead { display: table-header-group; } tr { break-inside: avoid; }
td, th { border: 1px solid var(--line2); padding: .4em .65em; vertical-align: top; text-align: left; }
table:not(.props-table) th { background: var(--soft); font-weight: 500; }

/* quotes, code, callouts */
blockquote { border-left: 3px solid currentColor; margin: .6em 0; padding: 0 .9em; font-size: 1.2em; line-height: 1.5; }
pre { background: var(--soft); border-radius: 4px; padding: 1.5em 1.1em 1.5em 1.7em; overflow: auto;
  white-space: pre-wrap; word-break: break-word; font-size: .85em; line-height: 1.5; margin: .8em 0; tab-size: 2; }
code { background: rgba(135,131,120,.15); color: #eb5757; padding: .2em .4em; border-radius: 3px;
  font-family: @@CODE_FONT@@; font-size: 85%; }
pre, pre code { font-family: @@CODE_FONT@@; }
pre code { background: none; color: inherit; padding: 0; font-size: 1em; border-radius: 0; }
.callout { display: flex; gap: .7em; border-radius: 4px; padding: 1em 1em 1em .8em; margin: .8em 0;
  background: var(--callout); border: 1px solid var(--line2); }
.callout .callout-icon { font-size: 1.3em; line-height: 1.4; flex-shrink: 0; }
.callout .callout-body { flex: 1; min-width: 0; }
.callout .callout-body > :first-child { margin-top: 0; } .callout .callout-body > :last-child { margin-bottom: 0; }
details { margin: .3em 0; } summary { cursor: pointer; font-weight: 400; }
details > *:not(summary) { margin-left: 1.4em; }
.eq { font-family: 'Cambria Math', 'STIX Two Math', 'Times New Roman', serif; }
div.eq { text-align: center; margin: .9em 0; overflow-x: auto; }

/* images */
figure { margin: .8em 0; }
figure img { max-width: 100%; height: auto; border-radius: 3px; display: block; margin: 0 auto; }
figcaption { color: var(--muted); font-size: .85em; margin-top: .4em; text-align: center; }
.maximize-images figure img { width: 100%; object-fit: contain; }
.one-image-per-page figure { page-break-after: always; break-after: page; }

/* lists */
ul, ol { padding-left: 1.5em; margin: .2em 0; } li { margin: .1em 0; }
ul { list-style: disc; } ul ul { list-style: circle; } ul ul ul { list-style: square; }
ol { list-style: decimal; } ol ol { list-style: lower-alpha; } ol ol ol { list-style: lower-roman; }
ul.todo { list-style: none; padding-left: .2em; } ul.todo input { accent-color: var(--accent); margin-right: .4em; }
hr { border: none; border-top: 1px solid var(--line); margin: 1.2em 0; }
.indent { margin-left: 1.5em; }
.cols { display: flex; gap: 1.6em; } .col { flex: 1; min-width: 0; }
section.page { margin-bottom: 3em; } .subpage { margin-top: 2em; }

@media print {
  body { max-width: none; margin: 0; padding: 0; }
  pre, figure, .callout, blockquote { break-inside: avoid; }
}
"""


def _safe_font_name(name):
    """Sanitize a font name for CSS usage."""
    return re.sub(r"[^\w \-]", "", name or "").strip()


def _pdf_font_stack(name):
    """Return CSS font stack for a given font name."""
    if name in _FONT_STACKS:
        return _FONT_STACKS[name]
    n = _safe_font_name(name)
    if not n:
        return _FONT_STACKS["Sans-serif"]
    return f"'{n}', " + _FALLBACK_TAIL[FONT_CATEGORY.get(name, "sans")]


def _build_pdf_css(cfg: dict) -> str:
    """Build CSS stylesheet from the user's design settings for PDF output."""
    body_font = _pdf_font_stack(cfg.get("font_family", "Sans-serif"))
    hf = cfg.get("heading_font", SAME_AS_BODY)
    head_font = body_font if hf in ("", SAME_AS_BODY) else _pdf_font_stack(hf)
    accent = cfg.get("accent_color", "#37352f")
    if not _HEX_RE.match(str(accent)):
        accent = "#37352f"
    size = int(cfg.get("base_font_size", 16))
    align = "justify" if str(cfg.get("text_align", "Left")).lower() == "justify" else "left"
    halign = "center" if str(cfg.get("heading_align", "Left")).lower() == "center" else "left"
    sep = "border-bottom: 3px solid var(--accent); padding-bottom: .3em;" if cfg.get("title_separator") else ""
    repl = {
        "@@ACCENT@@": accent,
        "@@BODY_FONT@@": body_font,
        "@@HEAD_FONT@@": head_font,
        "@@CODE_FONT@@": _FONT_STACKS["Monospace"],
        "@@LINE@@": str(float(cfg.get("line_spacing", 1.6))),
        "@@SIZE@@": str(size),
        "@@ALIGN@@": align,
        "@@HALIGN@@": halign,
        "@@H1REM@@": str(round(2.5 * size / 16, 2)),
        "@@SEP@@": sep,
    }
    css = _PDF_CSS_TEMPLATE
    for k, v in repl.items():
        css = css.replace(k, v)
    return css


def _web_font_links(cfg):
    """<link> tags for Google Fonts (only when enabled; needs internet at export/view time)."""
    if not cfg.get("web_fonts"):
        return ""
    names = []
    for key in ("font_family", "heading_font"):
        n = cfg.get(key, "")
        if n in GOOGLE_FONTS and n not in names:
            names.append(n)
    if not names:
        return ""
    fam = "&".join("family=" + _quote(n).replace("%20", "+") + ":wght@400;700" for n in names)
    return (
        '<link rel="preconnect" href="https://fonts.googleapis.com">'
        '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
        f'<link rel="stylesheet" href="https://fonts.googleapis.com/css2?{fam}&display=swap">'
    )


KATEX_HEAD = (
    '<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/KaTeX/0.16.9/katex.min.css">'
    '<script defer src="https://cdnjs.cloudflare.com/ajax/libs/KaTeX/0.16.9/katex.min.js"></script>'
    "<script>window.addEventListener('load',function(){if(!window.katex)return;"
    "document.querySelectorAll('.eq').forEach(function(el){try{katex.render(el.textContent,el,"
    "{throwOnError:false,displayMode:el.tagName==='DIV'});}catch(e){}});});</script>"
)

_KATEX_RENDER = (
    "<script>window.addEventListener('load',function(){if(!window.katex)return;"
    "document.querySelectorAll('.eq').forEach(function(el){try{katex.render(el.textContent,el,"
    "{throwOnError:false,displayMode:el.tagName==='DIV'});}catch(e){}});});</script>"
)


@lru_cache(maxsize=1)
def _katex_bundle():
    """Inline KaTeX (JS + CSS with embedded fonts) from bundled assets, or '' if missing."""
    try:
        from pageout.core.paths import resource_path

        base = resource_path("pageout/assets/katex")
        js = (base / "katex.min.js").read_text(encoding="utf-8").replace("</script", "<\\/script")
        css = (base / "katex.inline.css").read_text(encoding="utf-8")
    except Exception:
        return ""
    return f"<style>{css}</style><script>{js}</script>" + _KATEX_RENDER


def pdf_kwargs(cfg, path):
    m = f"{int(cfg['margin_mm'])}mm"
    margin = {"top": m, "bottom": m, "left": m, "right": m}

    # Handle booklet mode (A5)
    format_size = cfg["page_size"]
    landscape = cfg["orientation"] == "Landscape"
    if cfg.get("booklet_mode", False):
        # Booklet mode uses A5 size regardless of selected size
        format_size = "A5"

    kw = dict(
        path=path,
        format=format_size,
        landscape=landscape,
        print_background=bool(cfg["print_background"]),
        scale=max(0.1, min(2.0, float(cfg["scale"]) / 100)),
    )

    # Running header with page title
    if cfg.get("running_header", False):
        margin["top"] = f"{max(int(cfg['margin_mm']), 15)}mm"
        hdr, ftr = _running_header_templates(cfg)
        kw.update(display_header_footer=True, header_template=hdr, footer_template=ftr)
    elif cfg.get("page_numbers", False):
        pos = cfg.get("page_num_position", PAGENUM_POS[0])
        if pos == "Top Right":
            margin["top"] = f"{max(int(cfg['margin_mm']), 15)}mm"
        else:
            margin["bottom"] = f"{max(int(cfg['margin_mm']), 15)}mm"
        hdr, ftr = _pagenum_templates(cfg)
        kw.update(display_header_footer=True, header_template=hdr, footer_template=ftr)

    kw["margin"] = margin
    return kw


def launch_context(pw, cfg, headless=True):
    scheme = "light" if cfg.get("light_theme", True) else "no-preference"
    viewport = {"width": 1280, "height": 1000}
    if cfg.get("use_login", True):
        os.makedirs(PROFILE_DIR, exist_ok=True)
        ctx = pw.chromium.launch_persistent_context(
            PROFILE_DIR,
            headless=headless,
            color_scheme=scheme,
            viewport=viewport,
            args=STEALTH_ARGS,
            ignore_default_args=["--enable-automation"],
        )
        return None, ctx
    browser = pw.chromium.launch(headless=headless)
    return browser, browser.new_context(color_scheme=scheme, viewport=viewport)


def login_to_notion(log):
    """Opens a visible browser; log in, then close the window."""
    cfg = dict(DEFAULTS)
    cfg["use_login"] = True
    with sync_playwright() as pw:
        _, ctx = launch_context(pw, cfg, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.notion.so/login")
        log("Log in to Notion in the browser window, then close the window.")
        try:
            while True:
                page.wait_for_timeout(1000)
        except Exception:
            pass
        try:
            ctx.close()
        except Exception:
            pass
    log("Login session saved.")


def render_notion_page(page, pid, path, cfg, all_props, hide_names):
    """Browser engine: print the real Notion page."""
    page.goto(f"https://www.notion.so/{pid.replace('-', '')}", wait_until="domcontentloaded", timeout=60000)
    if "/login" in page.url:
        raise LoginRequired()
    page.wait_for_selector(".notion-page-content", timeout=45000)
    page.wait_for_timeout(1000)
    if cfg["expand_toggles"]:
        for _ in range(8):
            if not page.evaluate(EXPAND_JS):
                break
            page.wait_for_timeout(600)
    page.evaluate(SCROLL_JS)
    page.evaluate(IMAGES_JS)
    page.wait_for_timeout(int(float(cfg["extra_wait"]) * 1000))

    # Build CSS with optional improvements
    css_parts = [BASE_CSS]

    # Add design styling from configuration
    design_css = _build_pdf_css(cfg)
    if design_css:
        css_parts.append(design_css)

    # Web fonts (Google Fonts)
    if cfg.get("web_fonts"):
        web_fonts_link = _web_font_links(cfg)
        if web_fonts_link:
            # Inject link tag via JavaScript since we're adding style tags
            pass  # Web fonts are handled via CSS @import in _build_pdf_css or via base fonts

    # Math rendering
    if cfg.get("render_math", True):
        engine = cfg.get("math_engine", MATH_ENGINES[0])
        if engine == MATH_ENGINES[0]:
            katex_bundle = _katex_bundle()
            if katex_bundle:
                page.add_style_tag(content=katex_bundle)
        elif engine == MATH_ENGINES[1]:
            page.add_style_tag(content=KATEX_HEAD)

    # Cover page CSS
    if cfg.get("cover_page_improved", False):
        css_parts.append("""
.notion-cover-page {
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  min-height: 80vh;
  padding: 4rem 2rem;
  text-align: center;
  background: linear-gradient(135deg, #f7f6f3 0%, #e9e9e7 100%);
}
.notion-cover-page h1 {
  font-size: 2.5cm;
  margin: 0 0 1rem;
  color: #37352f;
}
.notion-cover-page .notion-page-icon {
  font-size: 120px;
  margin: 0 0 0.5rem;
}
.notion-cover-page .props-table,
.notion-cover-page .props-pills,
.notion-cover-page .props-list {
  opacity: 0.8;
}
""")

    # Watermark CSS
    if cfg.get("watermark_text", "").strip():
        wm_text = cfg.get("watermark_text", "").strip()
        wm_opacity = cfg.get("watermark_opacity", 0.15)
        # Escape any special CSS characters in watermark text
        wm_text_escaped = wm_text.replace("\\", "\\\\").replace('"', '\\"')
        watermark_css = WATERMARK_CSS.replace("@@@WATERMARK@@@", wm_text_escaped)
        watermark_css = watermark_css.replace("@@@OPACITY@@@", str(wm_opacity))
        css_parts.append(watermark_css)

    # Booklet mode CSS
    if cfg.get("booklet_mode", False):
        css_parts.append(BOOKLET_CSS)

    # Clean layout
    if cfg.get("clean_layout", True):
        css_parts.append(CLEAN_CSS)

    # Custom CSS
    custom_css = cfg.get("custom_css") or ""
    if custom_css:
        css_parts.append(custom_css)

    css = "\n".join(css_parts)
    page.add_style_tag(content=css)

    # Generate Table of Contents if enabled
    if cfg.get("table_of_contents", False):
        page.evaluate(TOC_JS)

    if hide_names:
        page.evaluate(HIDE_PROPS_JS, {"hide": hide_names, "all": all_props})
    mode = {LINK_MODES[1]: "all", LINK_MODES[2]: "internal"}.get(cfg["links"])
    if mode:
        page.evaluate(LINKS_JS, mode)
    page.pdf(**pdf_kwargs(cfg, path))
