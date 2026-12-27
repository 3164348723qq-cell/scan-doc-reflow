# Changelog

All notable changes to `scan-doc-reflow` are documented in this file.

## [1.5.0] - 2026-12-27

### Audit Gate & Script Hardening (from 4-Book 408 Reflow, ~1,824 pages)
- Added `audit_deliverables.scan_html_table_dollars()` (`checks["html_table_dollars"]`): flags unparsed paired `$...$` math and OCR-stray paired `$` inside raw HTML `<table>...</table>` blocks (outside fenced code), which Pandoc passes through verbatim without parsing LaTeX (catching silent PDF/HTML leaks even when Word table parsers report `literal_dollar == 0`). Single currency prices (`$100`) and escaped `\$` are ignored.
- Added `audit_deliverables.scan_svg_compatibility()` (`checks["svg_compatibility"]`, optional `--svg-dir`, auto-triggered when referenced `.svg` assets exist beside `--md`): rejects invalid XML and forbidden `<marker>`, `<pattern>`, `<script>` tags (`fail`), and warns on full-canvas opaque white `<rect>` backgrounds and `stroke-dasharray` (which PyMuPDF may ignore on preview/rasterization).
- Fixed `_markdown.duplicate_caption_advisories()` to recognize emphasis-wrapped duplicate captions (`*图 1.3 ...*`, `**图 2.4 ...**`, `_..._`) beneath `![alt](image/...)` or adjacent lines, closing the gap that let 450+ duplicate italic captions slip past advisories across 4 books.
- Added `".woff2": "font/woff2"` and `".woff": "font/woff"` to `build_deliverables.MIME_MAP` to avoid Windows registry `(None, None)` fallback to `application/octet-stream`.
- Added `tests/test_v15_reflow_lessons.py` covering HTML-table `$` scanning, italic/bold duplicate captions, SVG compatibility hazards, integration gating, and font MIME mappings.

### Documentation & Troubleshooting Rules (4-Book 408 Reflow Lessons)
- Documented in `SKILL.md`, `references/build-and-qa.md`, and `references/route-a-cloud.md`:
  - SoMark `text_cross_page` direction trap (103/104 marks attached to the opening block; always order pairs by `source_ref` and never merge answer labels across pages);
  - Corrupted zero-byte `job_submit.json` recovery after crashes (delete chunk dir and resubmit to hit server cache);
  - Archive directory `image/` vs `images/` discrepancy and avoiding double `clean_image()` brightening;
  - Hex/ASCII dump table reverse-checking against raw bytes (catching OCR `$` border noise and `o`/`Q` → `O`);
  - OCR LaTeX/callout degradation repairs (`\uwave`, unbalanced `\overrightarrow`, `\\\hline`, `\end{array}\\`, `$\underline{NN}$` / `$^{N}$` before digits, `$$`-wrapped `> [!tip]`, legitimate `int $0x80` allowlist);
  - Pandoc 3.13 syntax traps (`NN\. D`, leading `N) `/`+ `, non-math `<CRLF>`/`<协议>` raw HTML stripping in DOCX, single-newline joined paragraphs, stray `(5)` blanks);
  - SVG/HTML+CSS redraw compatibility rules, Chromium 2× rasterization for DOCX (never raw SVG), viewport clipping self-checks, and parallel `tasks_*`/`done_*` + `resume_checkpoint.json` (`orig_file` key) protocol;
  - `shutil.copytree` same-directory `SameFileError` guard, explicit CLI metadata args, TOC `^\d+\.\d+\s+` filtering, standalone `@page :first { margin: 0 }` unified covers, packaging order, post-delivery cleanup allowlist (keeping `00_原始扫描件/`, `03_云端原始产物_*/`, `_unified_cover_*.pdf`), and faithful preservation of source-book print quirks.
- Bumped `plugin.json` to `1.5.0`.

## [1.4.0] - 2026-12-20

### `07_` De-duplication & `.docx` Relocation (from 442-page full-book reflow)
- Reorganized `07_网页与知识库准备/` into a flat, type-grouped layout for a single book — `md/chapters/*.md` (only chapter-split Markdown, images via `../image/...`) + `md/image/` (all-ASCII lowercase, front-matter covers included) + `json/manifest.json` + `json/structured_content.json` + `json/search_index.json` — dropping the redundant `<book-slug>/` wrapper. Multi-book collections can opt into `--subdir <slug>/`.
- Removed `full.md` entirely (no generation, no opt-in). The only whole-book readable Markdown is `05_最终交付/markdown-with-picture/<项目名>.md`; chapter/knowledge-base and Word builds consume `07_/md/chapters/*.md` + `07_/json/structured_content.json` + `07_/md/image/`.
- Moved the `.docx` deliverable to `05_最终交付/<项目名>.docx` (still built strictly downstream from `07_`, with the mandatory "generate 07_ first" notice preserved). `json/manifest.json` now records a top-level `downstream_docx` target and points `files.chapters_dir`/`image_dir`/`structured_content`/`search_index` at the new flat paths.
- `export_web_ready.py` now emits the flat `md/` + `json/` bundle (with generated `structured_content.json`, no `full.md`) and retires legacy top-level bundle entries on upgrade; `validate_project.py` (`audit_web_ready_dir`/`validate_web_ready_dir`) validates the new layout and enforces cross-artifact consistency (reachable chapter image refs, manifest path existence, `page_count` drift, orphan-image warnings).

### P0 Cleanup & Hard-Gate Upgrades
- Added `audit_deliverables.scan_latex_residue()` (reports into `checks["latex_residue"]`) for backslash-free LaTeX residue — `mathbf`, `textbf`, `textit`, `textrm`, `textsubscript`, `textsuperscript`, `mathrm`, `frac\d{1,2}`, `(?<!ane)cdot`, and CJK/bracket-adjacent naked `arrow` — catching `water mathbfvapour`, `vtextsubscript…`, `frac12`, `cdot s cdot s … arrow …` that `\...`/`$` checks miss.
- Added `audit_deliverables --layout {single-column,multi-column,card}`: dual-column vocabulary / card layouts downgrade linear-coverage and table-DOM structural failures to `warn` (verify visually) without breaking the strict single-column tests.
- Documented (in `build-and-qa.md`, `SKILL.md`, `route-a-cloud.md`) the circle-number degradation normalization (①–⑩/❶–❿ → plain digits, `®n.`, missing first-line POS) with headword-summary POS sync, and the authoritative phonetics dictionary pitfall (avoid `open-dict-data/ipa-dict/en_UK.txt`; prefer `skywind3000/ECDICT` `ecdict.csv`, MIT, clean embedded backslashes).

### P2 Typesetting & Troubleshooting Documentation
- Documented dual-column reading order and bottom-banner maxim recombination, inline-style boundary hard assertions (`vt.`/`vi.` split, `hug ging`, italic swallowing `【词组】`/`[口]`), symmetric centered-margin `|L-R|` verification and programmatic index rebuild, honest `source_defects.json` (`count=0`) semantics, and SoMark/SoPDF avoidance (`output_formats=markdown,json`; `zip+markdown` → `code=1105`; chunks `<300 pages / <200 MB`).
- Bumped `plugin.json` to `1.4.0` and synchronized README, workflows, reliability notes, skill entry, folder spec, web-export spec, build/QA reference, route guides, and onboarding.
- Added regression tests for the flat `07_` layout (no `full.md`, manifest path resolution, `01-front.md` wrong-path capture, orphan/`page_count` checks), the naked LaTeX residue scanner, and multi-column audit degradation. `pytest -q` passes (144 tests + 74 subtests).

## [1.3.0] - 2026-12-16

### Delivery Format Contract (Print PDF + Pure Readable Markdown)
- Redefined `05_最终交付/` as a reading/printing-only deliverable set: print-ready PDF(s), one clean style-free complete Markdown package at `markdown-with-picture/<book>.md` + `image/`, `delivery_manifest.json`, and `SHA256SUMS.txt`.
- Retired HTML/CSS/SVG-coupled print-compilation Markdown, intermediate `print_stage.html` / `sample_print_stage.html`, and lightweight heading/metadata/`build_binding` skeleton JSON to `01_工程/` only; none may leak into `02_样页审阅/` or `05_最终交付/`.
- Tightened clean Markdown requirements to CommonMark/GFM, normal `$` math delimiters, readable prose/tables/callouts, and zero HTML/CSS/SVG print-wrapper clutter.
- Updated `02_样页审阅/` to deliver sample PDF plus clean sample Markdown+images only; sample review no longer generates `.docx`.

### Web/Knowledge-Base Package and Sole Word Source (`07_网页与知识库准备/`)
- Defined `07_网页与知识库准备/<book-slug>/` as framework-agnostic, zero-style data containing `manifest.json`, `full.md`, chapter/unit-split `chapters/*.md`, complete `structured_content.json` (or `<book-slug>.json`) with full sections and question/option/answer/explanation data when present, all-ASCII lowercase `image/`, and optional `search_index.json`.
- Locked Word (`.docx`) generation exclusively to downstream consumption of `07_` chapter-split clean Markdown, complete structured JSON, and `image/` to avoid PDF-layout Pandoc rework and redundant token use; removed `02_样页审阅/`, default PDF build, and `01_工程/` print-source Word routes at the rule/contract level.
- Added the mandatory Agent notification: whenever the user requests Word, inform them that `07_网页与知识库准备/` must be generated first and `.docx` construction will begin immediately after `07_` finishes.
- Deprecated direct print-source `--include-docx` / `--formats pdf,docx,json,md` and `build_deliverables.py` DOCX export at the contract level while documenting current script compatibility and implementation follow-up in the build/QA and reliability references.

### Plugin Metadata and Documentation
- Bumped `plugin.json` to `1.3.0`, updated `displayName`, description, and suggested prompts for PDF + pure Markdown delivery and the `07_`-based Word workflow.
- Synchronized README, workflow diagrams, reliability notes, skill entry, onboarding, route guides, folder spec, web-export spec, build/QA reference, and validation checklists with the new architecture.

## [1.2.0] - 2026-12-14

### Delivery Format Contract (Pure 3-Format Default & Optional `.docx`)
- Switched default project initialization, deliverable building, delivery packaging, and delivery validation to a pure 3-format deliverable set (`pdf`, `json`, `md`) with Word (`.docx`) strictly opt-in at user choice (`--include-docx` on `init_project.py` or `--formats pdf,docx,json,md`).
- Added shared format-resolution and contract helpers (`ALL_DELIVERY_FORMATS`, `DEFAULT_DELIVERY_FORMATS`, `parse_formats_spec`, `resolve_delivery_formats`, `format_artifact_paths`) in `skills/scan-doc-reflow/scripts/_metadata.py`.
- Updated `build_deliverables.py`, `package_delivery.py` (`delivery_manifest.json` schema `1.1`), and `validate_project.py` so omitting `.docx` records `docx.status = "skipped"`, while requiring `.docx` in `project_manifest.json` rejects a skipped `.docx` QA summary.

### PDF Layout, Bookmarks, Cross-Page Tables, Fill-Blank Rules & Mindmap PNG
- Added `--page-size` (`a4` / `16k`), `--theme-css`, `--cover-title`, `--no-cover-banner`, and `--no-link-toc` to `build_deliverables.py`.
- Replaced fragile text-only bookmark matching with visible GoTo sentinel link extraction (`_inject_heading_ids_and_sentinel`, `_extract_sentinel_link_toc`, `chromium_link_index`) so duplicate section titles resolve accurately to exact PDF page destinations before stripping sentinel pages; masked front-matter TOC entries in text-anchor fallback mode (`_mask_toc_page_entries`).
- Fixed headless Chromium/Edge invocation on Windows (`_common.py`, `build_deliverables.py`, `render_html_mindmap.py`) to avoid restrictive `0o700` ACLs from `tempfile.mkdtemp()` and handle early stub returns cleanly via `Start-Process`.
- Added cross-page table CSS pagination (`thead { display: table-header-group; }`, `tr { break-inside: avoid; }`, removed `table { break-inside: avoid; }`) and separated standalone writing blanks (`<hr class="writing-line">` / `<div class="writing-rule">`) from inline fill blanks (`<span class="blank-inline">`).
- Added `skills/scan-doc-reflow/scripts/render_html_mindmap.py` to render JSON/YAML/outline mindmaps as HTML+CSS cards (`mint`, `blue`, `slate`), capture clipped-free auto-trimmed PNGs, and emit `<!-- mindmap-text: ... -->` comments.

### Layout Geometry Audits, OCR Block Ledger & P0/P1/P2 Fixes
- Added `skills/scan-doc-reflow/scripts/_layout_utils.py`:
  - `detect_fill_blank_rules`: pixel-level scanner for standalone horizontal writing rules on scanned PDF pages while filtering out table grids bordered by vertical cell walls.
  - `normalize_paddleocr_blocks` & `detect_cross_page_tables`: preserves all OCR layout blocks (including headers/footers omitted from per-page Markdown) into `normalized_blocks.jsonl` and flags cross-page continuation candidates into `cross_page_table_candidates.json` (wired into `paddleocr_client.py`).
- Upgraded `audit_deliverables.py` (`--html`, `audit_html_tables`, `audit_pdf_tables`, `audit_writing_lines`, `audit_pdf_layout`) and fixed heading-after-table regex anchoring (`^[ \t]*` instead of `^\s*`).
- Upgraded `build_deliverables.py` structured JSON (`schema_version = "3.1"`) with separate `source_pdf_pages`, typed `printed_pages` (`{"namespace", "folio"}`), `headings` (H1–H4), and `headings_full` (H1–H6); fixed `_count_external_http_resources` and `_count_unexpected_pdf_dollars` false positives.
- Added `resolve_printed_folio` (`_provenance.py`) and automatic `book_map.json` folio resolution (`front_matter_pages` / `folio_ranges` / `main_body`) in `build_defect_workbench.py`.
- Fixed `export_web_ready.py` H3 nesting under H2 in `manifest.json` TOC, `has_math` detection ignoring escaped `\$`, and deterministic hash-disambiguated section IDs (`chNN-sMM-<hash6>`) for non-ASCII headings.
- Added `tests/test_p3_upgrades.py` regression coverage and synchronized project documentation and references.

## [1.1.0] - 2026-12-07

- Added metadata/profile/evidence-badge enforcement, Windows/PowerShell/Bash UTF-8 BOM safety, workbench freshness checks, `export_web_ready.py`, HTML retirement to `01_工程/byproducts/print_stage.html`, CI workflow, and dual-launcher defect workbench (`cd9a411`).

## [1.0.0] - 2026-12-06

- Initial release of `scan-doc-reflow` skill, Antigravity plugin manifest, preflight/init/OCR/build/audit/package/workbench scripts, and unit tests (`fefc993`–`b3370f6`).
