# Changelog

## [1.0.0-release1]

### Removed
- Version bump from rc.2 to release1

### Fixed
- None

### Changed
- Updated version to 1.0.0-release1

## [1.0.0-rc.3]

### Fixed
- Avoid Chromium in unit tests and run Linux CI tests under xvfb
- Make mypy checks cross-platform for Linux and optional keyring
- Fix remaining mypy type errors in core
- Sort ScrollFrame import in pageout.gui.app
- Re-export ScrollFrame in pageout.gui.app

## [1.0.0-rc.2]

- Terminal-first distribution: `pip install pageout`, `pipx install pageout`, one-line Windows installer (install.ps1)
- Removed PyInstaller exe build; lighter dependency footprint
- Optional extras: `gui`, `secure`, `yaml`, `pdf` (Browser engine)
- KaTeX and icons bundled as package data via `importlib.resources`
- Windows AppUserModelID for proper taskbar icon
- Resource loading via `pageout.core.resources` module
- Created `install.ps1` for one-line Windows installation

## [1.0.0-rc.1]

First release candidate. Final **1.0.0** follows once the manual checklist (PDF engines, GUI, exe) has
been run on a real workspace.

### Phase 1: LaTeX/AI Removal
- Removed "LaTeX & AI" tab from GUI
- Removed LaTeX export format and renderer
- Removed Gemini OCR functionality (`pageout/ocr/gemini.py`)
- Removed google-genai dependency
- KaTeX math rendering for HTML/PDF/PDF/Word/Markdown preserved (MATH_ENGINES)
- Removed LaTeX golden test files

### Architecture
- The single 3,000-line file is now the `pageout/` package: `core/` (config, naming, pipeline, IR,
  resolver, cache, assets, secrets, database exports), `sources/` (Notion API, Notion-JSON -> IR, export zip),
  `renderers/` (html, pdf, markdown, txt, docx), `plugins/hooks.py`, `gui/`, `cli.py`.
- All renderers read a typed **IR** (`core/ir.py`); only `sources/` knows Notion's JSON. The JSON export is the
  one deliberate exception (a lossless dump of the source data).
- `core.pipeline.export(config) -> Result` is the single entry point for GUI and CLI.
- `notion_exporter.py` stays as a launcher, so shortcuts and build scripts keep working.

### New
- **Links:** links and mentions between exported pages become relative links (HTML, Markdown; Obsidian
  `[[wikilinks]]`); `link_to_page` blocks render as links.
- **Images:** SHA-256 de-duplication; expired Notion image URLs are re-fetched automatically.
- **Incremental sync:** unchanged pages (same `last_edited_time` and settings) are skipped; `--force` / "Force
  full re-export" overrides. Automatically off for combined files, inline sub-pages and raw image export.
- **CLI:** `pageout export <url> --format pdf,md`, settings files (`pageout.yaml` / `.json` / `.toml`), `--set KEY=VALUE`,
  `init-config`, exit codes 0 / 1 (problems) / 2 (usage) / 130 (cancelled).
- **Hooks:** `filter_page`, `transform_node`, `transform_frontmatter` (see `examples/hooks_example.py`).
- **Markdown presets:** GFM, Vanilla, Obsidian.
- **Database extras:** index page, table of properties, CSV.
- **Offline math:** KaTeX is bundled (no internet needed); CDN / none still selectable.
- **Notion export zip** as an offline source (experimental, Markdown only).
- **Secrets:** tokens are stored in the OS keyring; plain text only if explicitly allowed.
  Old plain-text configs are migrated automatically. Tokens are redacted from logs and error messages.
- **Quality:** 80+ pytest tests (golden files, fixtures, no network), ruff, mypy on `core/`, GitHub Actions CI
  (Windows + Linux) and a tag-triggered release workflow with SHA-256 checksums.

### Fixed
- Callouts with an emoji produced empty bold text; toggles lost their title; database blocks vanished.
- Importing the module no longer crashes when Tkinter is missing (the GUI is imported only when it is started).

### Behaviour changes to be aware of
- Word export: links to Notion-internal pages are no longer written as broken hyperlinks (plain text instead).
- Unknown block types that carry rich text are rendered as paragraphs.
- Config `_ver` is now 3 (plain-text secrets are moved into the keyring on first start).

## [1.0.0-beta.1]
Initial public beta.