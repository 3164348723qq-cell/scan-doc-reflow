# Reliability, provenance and content audits

All page numbers in page maps are **one-based source PDF pages**, independent of
printed page labels. No book-specific correction rules are installed.

## Page maps and block assembly

```powershell
python -B skills/scan-doc-reflow/scripts/paddleocr_client.py parse project/part.pdf --outdir project/part-ocr --start-page 41 --part-id part-b
python -B skills/scan-doc-reflow/scripts/paddleocr_client.py resume JOB_ID --outdir project/part-ocr
```

The offset makes uploaded page 1 correspond to source PDF page 41. When using
`--page-ranges 1,3-4`, the client records source pages 41, 43, 44. The mapping
request is saved with the submission and reused on resume. Explicit options on
resume override saved options. `--page-map path.json` overrides offset-based
mapping and supports `[41, 43, 50]`, `{"1":41,"2":43,"3":50}`, or records:

```json
{"pages":[
  {"source_pdf_page":41,"printed_page":"ix","part_id":"part-b"},
  {"source_pdf_page":43,"printed_page":1,"part_id":"part-b"}
]}
```

The map must cover all returned local pages, in return order, without duplicate
source pages within a part. The client writes source page markers to
`document.md` and page/block records to `provenance.json`. `local_page` is the
one-based position in the returned part/selection; `reading_order` is zero-based
within that page. `printed_page` defaults to null rather than guessing.

Import `_provenance.resolve_page_map`, `fragment_blocks`, and
`assemble_fragments` for other providers. Assembly accepts explicit block-ID
pairs, sorts their `source_ref` records by source PDF page and reading order, and
always puts the earlier fragment first. It rejects intervening blocks, missing
source pages, and heading/answer/code boundaries. It retains both source refs
and both texts. It performs no automatic sentence splitting, duplicate-text
removal, or fill-blank deletion.

## Measured build diagnostics

Use `build_deliverables.py --qa-out project/06_归档QA/format_qa_matrix.json`
with the existing build arguments. QA includes source/artifact hashes, actual
build timestamps and elapsed time, `pandoc_warnings`, and `toc_resolution` with
`resolved`, `ambiguous`, and `unresolved` lists. H1–H4 bookmarks match the
structured JSON heading depth. Unresolved/ambiguous entries are omitted from
bookmarks and produce a QA warning; page numbers are never filled in from the
cursor. The importable TOC API retains its list return; use
`return_resolution=True` to receive `(toc, summary)`.

Pandoc stderr is recorded by conversion stage and severity, including DOCX AST
and HTML-table conversion stages. Converter errors and warnings about failed
conversions block QA; other converter warnings produce `warn`. Math checks
validate nested environment names, unclosed/extra environments, dollar
boundaries and isolated operators. Code examples and escaped dollars are
shielded.

Word/WPS automation treats reused/unknown COM instances as borrowed: only a
positively identified new headless process may be hidden or quit. The document
has its own close-finally block. Normal, error and timeout exits attempt cleanup
only for process IDs absent from a successful pre-snapshot and still headless.
The process family includes Word and WPS helper processes. Failed snapshots
disable speculative cleanup. Opening an input already present in a user's
session is refused. Offline tests mock the automation boundary; installed
Office behavior still depends on the local renderer.

## Content audits

```powershell
python -B skills/scan-doc-reflow/scripts/audit_deliverables.py --md project/05_最终交付/markdown-with-picture/Notes.md --pdf project/05_最终交付/Notes.pdf --docx project/05_最终交付/Notes.docx --out project/06_归档QA/content_audit.json
```

Add `--profile question-bank` (legacy alias: `exercise`) or `--check-numbering` to opt into `NN.` continuity and
stem/option/answer pairing checks. Ordinary prose does not enable them. `--text`
can audit an additional UTF-8 text stream. Output includes measured input
SHA-256/byte bindings, check-level status, missing prose excerpts, logical cell
coordinates and DOCX package failures. Failures return exit code 1.

Prose is compared sequentially after removing formatting and source math.
Inserted formula/page-number noise is tolerated; footnote bodies are checked
separately to allow pagination to move them. DOCX tables are compared by logical
cell position, expanding spans and comparing linear formula text across TeX and
OMML. This is a text-fidelity check, not a proof of mathematical equivalence.
PDF prose uses its text layer; PDF cell topology is explicitly `not_run`, with
DOCX providing the logical-cell audit. Scanned/image-only PDFs require OCR or a
separate text stream. DOCX checks include style definitions/dependencies,
footnote/endnote definitions, relationship IDs/targets, XML and ZIP integrity.
These checks supplement visual review.

## Packaging and QA archive persistence

```powershell
python -B skills/scan-doc-reflow/scripts/package_delivery.py --project project --book Notes --build-qa project/06_归档QA/format_qa_matrix.json --audit-json project/06_归档QA/content_audit.json
python -B skills/scan-doc-reflow/scripts/validate_project.py --project project --stage delivery
```

Packaging reads an existing build (default three-format `pdf,json,md`, or explicit `--formats` including opt-in `docx`), re-evaluates measured QA and
validates bindings, then writes all eight required archive summaries and
`delivery_manifest.json`. It preserves existing source-defect and OCR telemetry
records. Without evidence, content review is `not_run`, source defects are
`unknown`, OCR metrics are null/`not_run`, and unmeasured timing is null/`unknown`.
Only supplied measured build timing is copied. Visual review remains separately
`not_run`; packaging does not claim an accuracy percentage or an Office render
that never occurred. Incomplete gate summaries (or `docx.status == "skipped"` when
the manifest requires `docx`) fail delivery validation.

`05_最终交付/SHA256SUMS.txt` is written last and covers **every file recursively**,
including `delivery_manifest.json`, excluding only the root checksum file
itself. Empty lists, duplicate entries, invalid hashes, traversal, absolute
paths, self-references, missing files, changed files and unlisted delivery files
are rejected. New delivery manifests and archive indices also bind QA evidence
by SHA-256 and size. Source-lock checksum lists retain their existing scope.

## Offline verification

CI syntax-checks all scripts, runs `python -B -m unittest discover -s tests -v` (locally prefer `python -B -X utf8 -m unittest discover -s tests -v`),
and retains the original init/validate/web-export smoke test. Tests create all
temporary files under the repository and exercise real Pandoc/PyMuPDF DOCX/PDF
paths plus mocked COM/network boundaries.

Build profile `default` remains general-purpose; selecting the audit profile
does not enable question-bank formatting in the builder. The builder needs its
own `--profile question-bank` or explicit config. See [build and QA reference](../skills/scan-doc-reflow/references/build-and-qa.md)
for unified metadata, stable display date, evidence-bound verification badges,
stale workbench/cache checks, BOM input handling and PowerShell/cmd/Bash UTF-8.
