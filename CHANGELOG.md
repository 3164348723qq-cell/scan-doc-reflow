# Changelog

All notable changes to `scan-doc-reflow` are documented in this file.

## [1.5.1] - 2026-12-29

### Integrity, Security, Audit Accuracy & Handwritten-Note Hardening
- **`package_delivery.py` / `validate_project.py`**:
  - Merge `stage_timings.json` by stage key instead of overwriting OCR/verify/sample timings on repackage.
  - Retain non-empty `source_defects.json` ledgers (`items` or `records`) even if top-level `status` is `"pending"`; standardize fallback schema on `"items"`.
  - Verify `content_audit.json` input bindings match the actual packaged deliverables for the current book (not only self-reported hashes).
  - Scope `validate_project.py` `ABS_PATH_RE` after stripping URLs (preventing false hits on `https://example.com/a/home/page`) and extend checks to `/root/`, `/opt/`, raw `03_` dumps excluded, `media/` & `07_/full.md` blocked, and `human_decision: "pending"` / free-text notes separated from QA gate statuses.
- **`build_deliverables.py` / `_common.py` / `_metadata.py` / `_layout_utils.py`**:
  - Guard `--docx-qa-dir == outdir` (prevents deleting delivered `<book>.pdf`), `SameFileError` on image copy/MD self-write, `--print-html` input collision, `pdf_doc.metadata or {}`, and PID-independent `.sdr_chromium_*` dirs; render PDF via temp file so early stub exits cannot silently reuse stale PDFs.
  - Quote Windows `Start-Process -ArgumentList` args containing spaces/metacharacters (`_common._quote_ps_arg`).
  - Apply EXIF orientation transposition and white-background alpha compositing to rotated/transparent JPEG/PNG/WEBP in `encode_image_for_vlm()`, fix mixed-prefix sorting in `list_source_images()`, and bypass system proxies via `trust_env=False` for localhost OCR health/requests.
  - Keep `build_binding["book"]` stable (`args.book`) when `--cover-title` overrides display title, and check `locked_pdf_bytes` in `locked_source()`.
  - Preserve inline math/code inside callout titles by extracting `custom_title` from the original unmasked line in `preprocess_callouts()`, and avoid false `scan_fill_blank_risks()` warnings caused by masked math.
  - Clip `y_end` and `x1` in `_layout_utils._band_ink_density()` to prevent `IndexError` on bottom-edge blanks, and ignore escaped `\|` in `_table_signature()`.
- **`audit_deliverables.py` / `_markdown.py`**:
  - Count raster XObjects and vector SVG drawings separately in `audit_pdf_layout()` (eliminating false "missing images" failures on vector-SVG PDFs).
  - Skip `<style>`, `<script>`, KaTeX `<annotation>`, and `.katex-html` duplicate visual trees in `_HTMLTables`; guard non-numeric spans; preserve inline code inside pipe table cells and trailing escaped `\|`.
  - Extend `canonical_cell()` math symbols (`\le`, `\ge`, `\ne`, `\pm`, `\mp`, `\approx`, `\in`, `\Delta`, `\Sigma`, `\Omega`, etc.) and strip invisible Unicode math chars (`U+2061`–`U+2064`) in `normalize_text()`.
  - Detect naked `begin{array}`/`end{array}` and leaked `\int`/`\frac`/`\leq`/`\quad`/`\lt`/`\gt` outside math in `scan_latex_residue()`; ignore currency ranges and assembly immediates (`$0x80`) in `scan_html_table_dollars()`; report invalid `font-weight` (e.g. `False`), `viewBox` overflow, tiny fonts (`< 9.5`), and `dark_mode_risks` in `scan_svg_compatibility()`; add `deliverable_purity` advisories for verbose multi-line VLM alt text and leaked OCR engine debug strings; protect `--figure-meta-json` and scanned SVGs from `--out` overwrite.
  - Protect bare HTML5-colliding placeholders (`<data>`, `<header>`, `<source>`, `<label>`, `<link>`, `<time>`, `<option>`, `<title>`), flag display math wrapping Markdown callout blocks, add `|` to backslash-escape spans so escaped `\|` in pipe tables is preserved, prevent `LINK_OPEN_RE` from crossing blank lines when OCR emits an unclosed `[` (e.g. `A[J, int n)`), tighten `ANGLE_RE` so bare comparisons like `<= pivot` cannot swallow following display math as HTML spans, and omit `svg_compatibility` when a document references 0 SVGs.
  - Match `audit_pdf_tables()` using `canonical_cell()` across both `sort=True` and content-stream (`sort=False`) PDF text so multi-line wrapped cells interleaved by adjacent columns still verify cleanly; when `sort=True` shuffles inline `<code>`/math baselines relative to CJK in `audit_deliverables()`, fall back to content-stream (`sort=False`) only if it strictly improves prose coverage (recording `stream_order` on `pdf_prose` and `pdf_tables`); use `(?![A-Za-z])` in `raw_latex_cmd` so CJK-adjacent residue like `\quad上文` is caught.
- **`export_web_ready.py`**:
  - Add `--split-level {1,2,auto}` for single-H1 handwritten notes, strip trailing `---` separators from non-final chapters, prevent chapter/section ID collisions, preserve lossless `markdown` inside `structured_content.json` sections, retain fenced code body text in `search_index.json` `plain_text`, handle `"build_binding": null`, skip multi-line HTML comment headings, parse `原页 p.X—p.Y` ranges in `extract_page_range()`, and inspect the full SVG tree for white backdrops, invalid `font-weight`, and dark-mode contrast risks.
- **`paddleocr_client.py` / `paddleocr_vl_local.py` / `local_verify_ocr.py` / `build_defect_workbench.py` / `init_project.py`**:
  - Decode JSONL via `resp.content.decode("utf-8-sig")`, tighten `cmd_check()`, fail fast on non-zero API `code` or empty results, atomically write `job_submit.json`, verify `job_id` on `resume`, and rewrite `pages/*.md` images to `../image/` using global `source_pdf_page` ASCII names.
  - Add HTTP 400 fallback for non-standard `repetition_penalty`, skip penalty retry on `too_short`, prefer non-truncated retries, write atomically with hash-bound `page_cache_meta.json`, compute `avg_elapsed_sec` over freshly run pages, and support `--pages` ranges.
  - Move `local_verify_ocr.py` default port off `11434` (to `18000`), emit `--verification-json`-compatible summary fields with honest `"warn"` when flagged/low-similarity pages remain, strip `[[UNCERTAIN]]`/`[FIGURE:]` in diffs, and record primary/verifier hashes.
  - Fix workbench `excerpt_primary` fallback display, `escapeHtml` XSS, `Origin`/`Host` + `Content-Length` checks, `beforeunload` `isExporting` guard, `pymupdf.open()` context manager, empty `section` guard, and `status: "resolved"` sync; keep `init_project.py` init-time badges honest (`待核验`/`仅本地单路待复核`), preserve lossless PNG on rotated PNG/TIFF, and validate `--book`/`--provider` basenames.
- Added `tests/test_v151_handwriting_fixes.py` regression suite covering all fixes above.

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
- Added cross-page table CSS pagination (`thead { display: table-header-group; }`, `tr { break-inside: avoid; }`, removed `table { break-inside: avoid; }`) and separated standalone writing blanks (`<p class="fill-blank-line-wrap"><span class="fill-blank-line">`) from inline fill blanks (`<span class="fill-blank">`).
- Added `skills/scan-doc-reflow/scripts/render_html_mindmap.py` to render JSON/YAML/outline mindmaps as HTML+CSS cards (`mint`, `blue`, `slate`), capture clipped-free auto-trimmed PNGs, and emit `<!-- mindmap-text: ... -->` comments.

### Layout Geometry Audits, OCR Block Ledger & P0/P1/P2 Fixes
- Added `skills/scan-doc-reflow/scripts/_layout_utils.py`:
  - `detect_fill_blank_rules`: pixel-level scanner for standalone horizontal writing rules on scanned PDF pages while filtering out table grids bordered by vertical cell walls.
  - `normalize_paddleocr_blocks` & `detect_cross_page_tables`: preserves all OCR layout blocks (including headers/footers omitted from per-page Markdown) into `normalized_blocks.jsonl` and flags cross-page continuation candidates into `cross_page_table_candidates.json` (wired into `paddleocr_client.py`).
- Upgraded `audit_deliverables.py` (`--html`, `audit_html_tables`, `audit_pdf_tables`, `audit_writing_lines`, `audit_pdf_layout`) and fixed heading-after-table regex anchoring (`^[ \t]*` instead of `^\s*`).
- Upgraded `build_deliverables.py` structured JSON (`schema_version = "2.2"`; QA JSON `"3.1"`) with separate `source_pdf_pages`, typed `printed_pages` (`{"namespace", "folio"}`), `headings` (H1–H4), and `headings_full` (H1–H6); fixed `_count_external_http_resources` and `_count_unexpected_pdf_dollars` false positives.
- Added `resolve_printed_folio` (`_provenance.py`) and automatic `book_map.json` folio resolution (`front_matter_pages` / `folio_ranges` / `main_body`) in `build_defect_workbench.py`.
- Fixed `export_web_ready.py` H3 nesting under H2 in `manifest.json` TOC, `has_math` detection ignoring escaped `\$`, and deterministic hash-disambiguated section IDs (`chNN-sMM-<hash6>`) for non-ASCII headings.
- Added `tests/test_p3_upgrades.py` regression coverage and synchronized project documentation and references.

## [1.1.0] - 2026-12-07

- Added metadata/profile/evidence-badge enforcement, Windows/PowerShell/Bash UTF-8 BOM safety, workbench freshness checks, `export_web_ready.py`, HTML retirement to `01_工程/byproducts/print_stage.html`, CI workflow, and dual-launcher defect workbench (`cd9a411`).

## [1.0.0] - 2026-12-06

- Initial release of `scan-doc-reflow` skill, Antigravity plugin manifest, preflight/init/OCR/build/audit/package/workbench scripts, and unit tests (`fefc993`–`b3370f6`).
