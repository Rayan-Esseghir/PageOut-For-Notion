<p align="center">
  <img src="pageout/assets/banner.jpg" alt="PageOut for Notion" width="100%">
</p>

# PageOut for Notion

**Export your Notion pages to PDF, HTML, Markdown, Word, EPUB, reStructuredText, AsciiDoc and more** — with full control over styling, images and formatting. Use it as a desktop app or from the command line.

PageOut only reads your Notion content; nothing is ever modified. Your token is stored in your OS keyring when available.

---

## Features

| | |
|---|---|
| **Formats** | PDF, HTML, Markdown, Text, Word (.docx), JSON, EPUB, reStructuredText, AsciiDoc, raw images |
| **Output quality** | Clean layouts, KaTeX math, code highlighting, callouts, tables |
| **Images** | Embed, save locally or link; custom filenames and captions |
| **Typography** | 45+ built-in fonts or any installed font; Arabic flows right-to-left |
| **PDF options** | Page numbers, covers, headers, margins, line spacing, alignment |
| **Offline** | Export from Notion's `.zip` download, no token needed |
| **Incremental sync** | Unchanged pages are skipped on re-export |
| **Automation** | CLI flags, YAML config files, Python hooks |

---

## Install

Requires Python 3.10+. Run these in PowerShell (`pwsh`):

```powershell
git clone https://github.com/Rayan-Esseghir/PageOut-For-Notion
cd PageOut-For-Notion
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[gui,secure,yaml]"
```

Extras (all optional):

| Extra | Adds |
|---|---|
| `gui` | Pillow, for the desktop app |
| `secure` | keyring, for secure token storage |
| `yaml` | PyYAML, for `pageout.yaml` config files |
| `pdf` | Playwright, the browser engine for PDF |
| `dev` | pytest, ruff, mypy |

Run it:

```powershell
python -m pageout            # desktop app
pageout --help               # CLI
```

---

## Notion setup

1. Create an integration at <https://www.notion.so/my-integrations> and copy the **Internal Integration Token**.
2. In Notion, open the page or database → **⋯** → **Connections** → add your integration.

PageOut asks for the token once and remembers it.

---

## Usage

```powershell
# Basic export
pageout export https://www.notion.so/<page> -f pdf,md -o ./export

# Use a settings file
pageout export -c pageout.yaml

# Obsidian-friendly Markdown
pageout export <url> -f md --md-preset obsidian --db-export index --sub-pages inline

# Offline, from Notion's .zip export
pageout export --zip notion-export.zip -f html,md

# Override single settings
pageout export <url> -f md --set margin_mm=10 --set math_engine=None

# Pass a token directly
pageout export <url> -f md --token secret_xxx
```

**Settings priority** (last wins): defaults < `~/.notion_pdf_exporter/config.json` < `pageout.yaml` < command flags.

**Exit codes:** `0` success · `1` some pages failed · `2` usage/config error · `130` cancelled.

### Incremental sync

After the first export PageOut remembers what it wrote and skips unchanged pages.

```powershell
pageout export <url> -f md           # skips unchanged pages
pageout export <url> -f md --force   # re-exports everything
```

### Databases

- **Index page** listing every page in the database
- **Table** export of all properties as CSV
- **Properties** metadata for each page

### Hooks

Customize the export with your own Python (see `examples/hooks_example.py`):

```python
def filter_page(page):                    # return False to skip a page
    return page.title != "Draft"

def transform_node(block, doc):           # modify or drop blocks
    return block

def transform_frontmatter(fm, doc):       # customize Markdown front matter
    fm["author"] = "Your Name"
    return fm
```

```powershell
pageout export <url> -f md --hooks my_hooks.py
```

---

## Desktop app tabs

**Source** → **Pages** → **Formats** → **Design** → **Images** → **PDF** → **Output**, each with built-in explanations.

---

## Development

```powershell
pip install -e ".[gui,secure,yaml,dev]"
python -m pytest -q                       # no network needed
ruff check pageout tests; ruff format --check pageout tests; mypy

# Update golden files after intentional output changes
$env:UPDATE_GOLDEN = 1; python -m pytest tests/test_golden.py; Remove-Item Env:UPDATE_GOLDEN
```

### Project structure

```
pageout/core/        config, naming, pipeline, cache, database
pageout/sources/     notion_api, notion_ir, notion_zip
pageout/renderers/   html, pdf, markdown, txt, docx, epub, rst, asciidoc
pageout/plugins/     hooks and template loading
pageout/templates/   default HTML / Markdown templates
pageout/gui/         Tkinter desktop app
pageout/assets/      icons, banner, bundled KaTeX
examples/            sample hooks and config
tests/               offline test suite with golden files
tools/               maintenance scripts
```

See [CHANGELOG.md](CHANGELOG.md) for history.

---

## License

MIT
