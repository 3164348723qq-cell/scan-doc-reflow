# Changelog

All notable changes to `scan-doc-reflow` are documented in this file.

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
