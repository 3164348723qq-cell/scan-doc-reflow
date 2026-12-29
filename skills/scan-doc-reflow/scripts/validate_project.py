#!/usr/bin/env python3
"""Project structure, SHA-256, JSON integrity, and cleanliness validator.

Validates a scan-doc-reflow project directory against references/folder-spec.md
(4-format delivery: PDF, DOCX, JSON, Markdown+image; print HTML strictly kept in
`01_工程/byproducts/`; optional opt-in flat `07_网页与知识库准备/` (`md/` + `json/`) bundle)
and returns exit code 0 (PASS) or 1 (FAIL) with actionable fix hints.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from _common import sha256_file, read_utf8
from _markdown import markdown_images, resolve_image_reference
from _metadata import format_artifact_paths, resolve_delivery_formats

FORBIDDEN_DIRS = {"assets", "images", "pictures", "media", "pdf", "docx", "html", "json"}
ASCII_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
ASCII_ASSET_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")

# Detects Windows drive paths (C:\..., E:/...) and macOS/Linux absolute paths (/Users/..., /home/..., /root/..., /opt/...)
# without falsely matching URLs like https://example.com/a/home/page.
_URL_RE = re.compile(r"https?://[^\s\"'<>\\]+", re.I)
ABS_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z]:(?:\\\\|/)|(?<![A-Za-z0-9_.:/])/(?:Users|home|root|opt)/[^/\s\"'\\]+"
)
_FREE_TEXT_KEYS = {"note", "reason", "excerpt", "excerpt_primary", "primary_excerpt", "cloud_excerpt", "description", "human_note", "suggested_fix", "summary", "content", "block_content", "title", "anchor"}


def verify_sha256sums(sums_file: Path, *, full_coverage: bool | None = None) -> list[str]:
    errs = []
    if sums_file.is_symlink():
        return ["SHA256SUMS must be a regular manifest, not a symlink"]
    sums_file = sums_file.resolve()
    base = sums_file.parent.resolve()
    if full_coverage is None:
        full_coverage = base.name == "05_最终交付" or (base / "delivery_manifest.json").exists()
    try:
        lines = read_utf8(sums_file).splitlines()
    except (OSError, UnicodeError) as exc:
        return [f"Unreadable SHA256SUMS: {exc}"]
    listed, targets = set(), set()
    for ln in lines:
        if not ln.strip():
            continue
        parts = ln.split("  ", 1)
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            errs.append(f"Malformed SHA256SUMS line in {sums_file.name}: {ln}")
            continue
        expected, rel = parts
        normalized = rel.replace("\\", "/")
        rel_path = PurePosixPath(normalized)
        if (not rel or rel_path.is_absolute() or PureWindowsPath(rel).drive or
                ".." in rel_path.parts or ":" in rel or "\x00" in rel):
            errs.append(f"Unsafe SHA256SUMS path: {rel!r}")
            continue
        canonical = rel_path.as_posix()
        target = (base / canonical).resolve()
        if not target.is_relative_to(base) or target == sums_file.resolve():
            errs.append(f"Unsafe/self-referencing SHA256SUMS path: {rel!r}")
            continue
        if canonical in listed or target in targets:
            errs.append(f"Duplicate SHA256SUMS entry: {rel}")
            continue
        listed.add(canonical)
        targets.add(target)
        if not target.is_file():
            errs.append(f"Missing hashed file: {target.relative_to(base.parent)}")
            continue
        if sha256_file(target) != expected.lower():
            errs.append(f"SHA-256 mismatch: {target.relative_to(base.parent)}")
    if not listed:
        errs.append(f"Empty SHA256SUMS manifest: {sums_file.name}")
    if full_coverage:
        for path in base.rglob("*"):
            if path.is_dir() and path.resolve() != path.absolute():
                errs.append(f"Delivery directory alias prevents complete coverage: {path.relative_to(base)}")
            if path.is_file() and path != sums_file:
                if not path.resolve().is_relative_to(base):
                    errs.append(f"Delivery file escapes manifest directory: {path.relative_to(base)}")
                elif path.relative_to(base).as_posix() not in listed:
                    errs.append(f"Unlisted delivery file: {path.relative_to(base).as_posix()}")
    return errs


def _find_web_bundle_roots(web_root: Path) -> list[Path]:
    """Locate bundle roots: a flat single book at the root, else `--subdir` collections."""
    if (web_root / "md").is_dir() or (web_root / "json").is_dir():
        return [web_root]
    roots: list[Path] = []
    for sub in sorted((p for p in web_root.iterdir() if p.is_dir()), key=lambda p: p.name):
        if (sub / "md").is_dir() or (sub / "json").is_dir():
            roots.append(sub)
    return roots


def audit_web_ready_dir(web_root: Path, project_root: Path) -> dict:
    """Audit optional opt-in `07_网页与知识库准备/` bundles (flat or `--subdir`).

    Strict problems (missing required artifacts, unreachable image references,
    manifest path drift, page_count drift, style leaks) go to `errors`; advisory
    findings (orphan images, missing downstream_docx record) go to `warnings`.
    """
    errors: list[str] = []
    warnings: list[str] = []
    if not web_root.is_dir():
        return {"errors": [f"07_网页与知识库准备 is not a directory: {web_root}"], "warnings": [], "bundle_roots": []}
    roots = _find_web_bundle_roots(web_root)
    if not roots:
        errors.append("07_网页与知识库准备 exists but contains no md/ + json/ bundle "
                      "(expected md/chapters/*.md and json/manifest.json)")
        return {"errors": errors, "warnings": warnings, "bundle_roots": []}

    baseline_page_count = None
    pm_path = project_root / "01_工程" / "00_共享" / "project_manifest.json"
    if pm_path.is_file():
        try:
            baseline_page_count = json.loads(read_utf8(pm_path)).get("book", {}).get("page_count")
        except (OSError, ValueError):
            baseline_page_count = None

    def label(path: Path) -> str:
        try:
            return path.relative_to(project_root).as_posix()
        except ValueError:
            return path.name

    for root in roots:
        rel = label(root) if root != web_root else "07_网页与知识库准备"
        md_dir, json_dir = root / "md", root / "json"
        chapters_dir, img_dir = md_dir / "chapters", md_dir / "image"
        for req in (json_dir / "manifest.json", json_dir / "structured_content.json"):
            if not req.is_file():
                errors.append(f"Missing required web bundle file: {rel}/json/{req.name}")
        if not chapters_dir.is_dir() or not list(chapters_dir.glob("*.md")):
            errors.append(f"Missing chapter Markdown slices in: {rel}/md/chapters/")
        if img_dir.is_symlink():
            errors.append(f"Web image directory must stay inside the bundle (no aliases): {rel}/md/image")
        if img_dir.is_dir():
            for af in img_dir.iterdir():
                if af.is_file() and not ASCII_ASSET_RE.match(af.name):
                    errors.append(f"Non-ASCII or invalid web asset filename: {rel}/md/image/{af.name}")

        referenced: set[str] = set()
        for md_file in sorted(chapters_dir.glob("*.md")):
            try:
                for ref in markdown_images(read_utf8(md_file)):
                    try:
                        referenced.add(resolve_image_reference(md_file, ref.target, img_dir).name)
                    except ValueError as exc:
                        errors.append(f"{label(md_file)}: {exc}")
            except (ValueError, UnicodeError) as exc:
                errors.append(f"Invalid Markdown image references in {label(md_file)}: {exc}")
        if img_dir.is_dir():
            for af in sorted(img_dir.iterdir()):
                if af.is_file() and af.name not in referenced:
                    warnings.append(f"Unreferenced (orphan) image in {rel}/md/image: {af.name}")

        # Enforce framework-agnostic / style-free boundary
        for stray in root.rglob("*"):
            if stray.is_file() and stray.suffix.lower() in (".html", ".htm", ".css"):
                errors.append(f"Style/HTML file not allowed in style-free web bundle: {label(stray)}")

        manifest_path = json_dir / "manifest.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(read_utf8(manifest_path))
            except (OSError, ValueError) as exc:
                errors.append(f"Invalid manifest.json in {rel}: {exc}")
                continue
            if not isinstance(manifest, dict):
                errors.append(f"manifest.json in {rel} must be an object")
                continue
            files = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}

            def check_ref(key: str, want_dir: bool) -> None:
                ref = files.get(key)
                if ref is None:
                    return
                if not isinstance(ref, str) or not ref:
                    errors.append(f"manifest.files.{key} invalid in {rel}: {ref!r}")
                    return
                target = (json_dir / ref).resolve()
                if not target.is_relative_to(root.resolve()):
                    errors.append(f"manifest.files.{key} escapes bundle in {rel}: {ref}")
                elif want_dir and not target.is_dir():
                    errors.append(f"manifest.files.{key} missing directory in {rel}: {ref}")
                elif not want_dir and not target.is_file():
                    errors.append(f"manifest.files.{key} missing file in {rel}: {ref}")

            check_ref("chapters_dir", True)
            check_ref("image_dir", True)
            check_ref("structured_content", False)
            check_ref("search_index", False)

            book = manifest.get("book") if isinstance(manifest.get("book"), dict) else {}
            manifest_page_count = book.get("page_count")
            if baseline_page_count is not None and manifest_page_count is not None and manifest_page_count != baseline_page_count:
                errors.append(
                    f"manifest page_count drift in {rel}: {manifest_page_count} != project_manifest {baseline_page_count}")
            sc_path = json_dir / "structured_content.json"
            if sc_path.is_file():
                try:
                    sc = json.loads(read_utf8(sc_path))
                    if isinstance(sc, dict) and isinstance(sc.get("book"), dict):
                        sc_page_count = sc["book"].get("page_count")
                        if manifest_page_count is not None and sc_page_count is not None and sc_page_count != manifest_page_count:
                            errors.append(
                                f"structured_content page_count ({sc_page_count}) != manifest ({manifest_page_count}) in {rel}")
                except (OSError, ValueError):
                    pass
            if (root / "md" / "full.md").exists() or (root / "full.md").exists():
                errors.append(f"Deprecated full.md is not allowed in {rel}/ (keep whole-book MD in 05_最终交付/markdown-with-picture/)")
            if "downstream_docx" not in manifest:
                warnings.append(f"manifest.json in {rel} missing downstream_docx record (canonical 05_最终交付/<book>.docx)")
    return {"errors": errors, "warnings": warnings, "bundle_roots": [label(r) for r in roots]}


def validate_web_ready_dir(web_root: Path, project_root: Path) -> list[str]:
    """Strict validation of `07_网页与知识库准备/` bundles; returns error strings only."""
    return audit_web_ready_dir(web_root, project_root)["errors"]


QA_STATUSES = {"pass", "warn", "fail", "degraded", "not_run", "unknown"}
QA_GATE_SUMMARIES = {"format_qa_matrix.json", "gate_audit.json", "quality_review.json"}
DEFECT_STATUSES = {"open", "resolved", "confirmed", "corrected", "excluded", "accepted", "waived", "reviewed", "closed"}


def verify_file_binding(meta: dict, base: Path, project_root: Path) -> list[str]:
    if not isinstance(meta, dict) or not isinstance(meta.get("path"), str):
        return ["Invalid file metadata binding"]
    rel = meta["path"]
    if Path(rel).is_absolute() or PureWindowsPath(rel).drive:
        return [f"Absolute file binding: {rel}"]
    target = (base / rel).resolve()
    if not target.is_relative_to(project_root.resolve()):
        return [f"File binding escapes project: {rel}"]
    if not target.is_file():
        return [f"Missing bound file: {rel}"]
    if sha256_file(target) != meta.get("sha256") or target.stat().st_size != meta.get("bytes"):
        return [f"Stale file binding (SHA-256/bytes mismatch): {rel}"]
    return []


def validate_delivery_manifest(path: Path, project_root: Path) -> list[str]:
    try:
        data = json.loads(read_utf8(path))
    except (OSError, ValueError) as exc:
        return [f"Invalid delivery_manifest.json: {exc}"]
    # Legacy Batch 1 manifests may have no schema. New packaging is enforced.
    if not isinstance(data, dict):
        return ["delivery_manifest.json must be an object"]
    if "schema_version" not in data:
        return []
    errors = []
    if data.get("status") not in {"pass", "warn", "degraded"}:
        errors.append(f"Delivery manifest is not accepted: {data.get('status')}")
    for group in ("artifacts", "qa"):
        values = data.get(group)
        if not isinstance(values, list) or not values:
            errors.append(f"Delivery manifest has no {group} file bindings")
            continue
        for meta in values:
            errors.extend(verify_file_binding(meta, path.parent, project_root))
    return errors


def validate_qa_summary(path: Path, project_root: Path, *, active_formats: tuple[str, ...] | None = None) -> list[str]:
    """Validate measured status fields, placeholders and optional build bindings.

    Gate/review documents need a summary status. Data-only ledgers (metrics,
    defects, timings and indices) need not invent a gate status, but any status
    they do declare is checked. Init-stage validation never calls this function.
    """
    errors = []
    rel = path.relative_to(project_root).as_posix()
    try:
        data = json.loads(read_utf8(path))
    except (ValueError, UnicodeError, OSError) as exc:
        return [f"Invalid QA JSON ({rel}): {exc}"]
    if not isinstance(data, dict) or not data:
        return [f"QA summary must be a nonempty object: {rel}"]
    if path.name in QA_GATE_SUMMARIES and "status" not in data:
        errors.append(f"QA gate summary missing status: {rel}")

    formats = active_formats or resolve_delivery_formats(project_root, qa=data)
    docx_omitted = "docx" not in formats

    def inspect(value, location="", record=False, parent_key=""):
        if isinstance(value, dict):
            for key, item in value.items():
                loc = f"{location}.{key}" if location else key
                if key == "status" or key.endswith("_status"):
                    allowed = set(QA_STATUSES)
                    if record and path.name == "source_defects.json":
                        allowed |= DEFECT_STATUSES
                    if docx_omitted and (location == "docx" or loc.startswith("docx.")):
                        allowed.add("skipped")
                    elif docx_omitted and value.get("name") in {"docx.missing_images", "docx.literal_dollar", "docx.literal_frac", "docx.empty_omml_slots", "docx.raw_callout_tags", "docx.html_table_warnings", "docx.render_qa"}:
                        allowed.add("skipped")
                    if not isinstance(item, str) or item.lower() not in allowed:
                        errors.append(f"Invalid QA status at {rel}:{loc}: {item!r}")
                    elif item.lower() == "fail":
                        errors.append(f"Failing QA status at {rel}:{loc}")
                    elif not location and path.name in QA_GATE_SUMMARIES and item.lower() in {"not_run", "unknown"}:
                        errors.append(f"QA gate has not run: {rel}:{loc}")
                elif key.lower() == "pending" and item:
                    errors.append(f"Pending QA placeholder at {rel}:{loc}")
                inspect(item, loc, record or isinstance(item, (list, dict)), key)
        elif isinstance(value, list):
            for i, item in enumerate(value):
                inspect(item, f"{location}[{i}]", True, parent_key)
        elif isinstance(value, str) and value.strip().lower() in {"pending", "todo", "tbd"}:
            # Allow honest workbench `human_decision: "pending"` inside source_defects items,
            # and never misread ordinary prose fields as QA placeholders.
            if parent_key.lower() in _FREE_TEXT_KEYS:
                return
            if path.name == "source_defects.json" and record and parent_key == "human_decision":
                return
            errors.append(f"Pending QA placeholder at {rel}:{location}")

    inspect(data)
    if isinstance(data.get("summaries"), list):
        for meta in data["summaries"]:
            errors.extend(verify_file_binding(meta, path.parent, project_root))
    if "audit_evidence" in data:
        errors.extend(verify_file_binding(data["audit_evidence"], path.parent, project_root))
        if isinstance(data.get("audit"), dict):
            for meta in data["audit"].get("inputs", {}).values():
                errors.extend(verify_file_binding(meta, path.parent, project_root))
    if "source_md_sha256" in data:
        digest = data["source_md_sha256"]
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            errors.append(f"Invalid source_md_sha256 in {rel}")
        if data.get("binding_base") != "qa_file_parent":
            errors.append(f"QA bindings must be relative to the QA file parent: {rel}; use build_deliverables --qa-out")
        expected_artifact_keys = {
            {"md": "markdown", "pdf": "pdf", "docx": "docx", "json": "json"}[fmt]
            for fmt in formats
        }
        artifacts = data.get("artifacts")
        if not isinstance(artifacts, dict) or not expected_artifact_keys.issubset(artifacts):
            errors.append(f"QA artifact bindings are incomplete: {rel}")
            artifacts = {}
        for name, meta in {"source_md": data.get("source_md"), **artifacts}.items():
            if not isinstance(meta, dict) or not isinstance(meta.get("path"), str) or not isinstance(meta.get("sha256"), str):
                errors.append(f"Invalid QA file binding {rel}:{name}")
                continue
            target = (path.parent / meta["path"]).resolve()
            if Path(meta["path"]).is_absolute() or not target.is_relative_to(project_root.resolve()):
                errors.append(f"QA binding escapes project: {rel}:{name}")
            elif not target.is_file():
                errors.append(f"Missing QA-bound file: {rel}:{name}")
            elif sha256_file(target) != meta["sha256"] or target.stat().st_size != meta.get("bytes"):
                errors.append(f"Stale QA file binding (SHA-256/bytes mismatch): {rel}:{name}")
            if name == "source_md" and meta["sha256"] != digest:
                errors.append(f"Source Markdown hash binding mismatch: {rel}")
    if all(key in data for key in ("markdown", "pdf", "print_stage_html")) and ("docx" in data or docx_omitted):
        from build_deliverables import evaluate_qa_gates
        if evaluate_qa_gates({**data, "formats": data.get("formats", list(formats))})["status"] == "fail":
            errors.append(f"Measured QA gates fail despite declared summary status: {rel}")
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description="Validate scan-doc-reflow project compliance.")
    ap.add_argument("--project", required=True, help="Path to <ProjectName> root directory")
    ap.add_argument("--stage", choices=["init", "delivery"], default="init", help="Validation strictness level")
    args = ap.parse_args()

    root = Path(args.project).resolve()
    errors: list[str] = []
    warnings: list[str] = []

    if not root.is_dir():
        raise SystemExit(f"[FAIL] Project directory not found: {root}")

    # 1. Core top-level dirs
    for req in ["00_原始扫描件", "01_工程", "02_样页审阅", "04_原书疑点核对", "05_最终交付", "06_归档QA"]:
        if not (root / req).is_dir():
            errors.append(f"Missing required top-level directory: {req}")

    # 2. Source lock & SHA-256
    src_dir = root / "00_原始扫描件"
    src_manifest_p = src_dir / "source_manifest.json"
    src_sums_p = src_dir / "SHA256SUMS.txt"
    source_book_title = None
    if not src_manifest_p.is_file():
        errors.append("Missing 00_原始扫描件/source_manifest.json")
    else:
        try:
            sm = json.loads(read_utf8(src_manifest_p))
            source_book_title = sm.get("book_title") if isinstance(sm, dict) else None
        except Exception as e:
            errors.append(f"Invalid JSON in source_manifest.json: {e}")

    if not src_sums_p.is_file():
        errors.append("Missing 00_原始扫描件/SHA256SUMS.txt")
    else:
        errors.extend(verify_sha256sums(src_sums_p))

    # 3. Project manifest & route isolation
    pm_p = root / "01_工程" / "00_共享" / "project_manifest.json"
    route = None
    manifest_book_name = None
    if not pm_p.is_file():
        errors.append("Missing 01_工程/00_共享/project_manifest.json")
    else:
        try:
            pm = json.loads(read_utf8(pm_p))
            if isinstance(pm, dict):
                route = pm.get("route", {}).get("ocr_route") if isinstance(pm.get("route"), dict) else None
                manifest_book_name = pm.get("book", {}).get("basename") if isinstance(pm.get("book"), dict) else None
        except Exception as e:
            errors.append(f"Invalid JSON in project_manifest.json: {e}")

    cloud_dirs = [p.name for p in root.iterdir() if p.is_dir() and ("云端" in p.name or (p.name.startswith("03_") and "from-" in p.name))]
    if route == "local" and cloud_dirs:
        errors.append(f"Route B local project must NOT contain cloud directories: {cloud_dirs}")
    if route == "cloud" and not cloud_dirs:
        errors.append("Route A cloud project missing 03_云端原始产物_from-{Provider} directory")

    # 4. Forbidden wrapper / assets dirs inside review, cloud, and final delivery
    for scope in ["02_样页审阅", "05_最终交付", *cloud_dirs]:
        sd = root / scope
        if not sd.is_dir():
            continue
        for sub in sd.rglob("*"):
            if sub.is_dir() and sub.name.lower() in FORBIDDEN_DIRS:
                errors.append(f"Forbidden directory found: {sub.relative_to(root).as_posix()}")

    # 4b. Print-stage HTML must stay strictly in 01_工程/byproducts/, never in 02_样页审阅 or 05_最终交付
    for scope in ["02_样页审阅", "05_最终交付"]:
        sd = root / scope
        if not sd.is_dir():
            continue
        for hf in sd.glob("*.html"):
            errors.append(
                f"Print-stage HTML must not be placed in {scope}/ (move to 01_工程/byproducts/): {hf.relative_to(root).as_posix()}"
            )

    # 5. JSON parse + zero absolute path hardcoding check (excluding byproducts/ and raw OCR dumps)
    for jf in root.rglob("*.json"):
        if "byproducts" in jf.parts:
            continue
        rel = jf.relative_to(root).as_posix()
        try:
            raw = read_utf8(jf)
            json.loads(raw)
        except Exception as e:
            errors.append(f"Invalid JSON ({rel}): {e}")
            continue
        if jf.name in {"paddleocr_result.json", "job_response.json"}:
            continue
        sanitized = _URL_RE.sub("", raw)
        if ABS_PATH_RE.search(sanitized):
            errors.append(f"Absolute path leak in manifest: {rel}")

    # 6. Delivery-stage checks (format-aware: 3-format default or explicit 4-format opt-in; prefer book.basename from project_manifest.json)
    book = (manifest_book_name or source_book_title or root.name).strip()
    if args.stage == "delivery":
        deliv = root / "05_最终交付"
        active_formats = resolve_delivery_formats(root)
        required_files = [*format_artifact_paths(book, active_formats), "delivery_manifest.json", "SHA256SUMS.txt"]
        for f in required_files:
            if not (deliv / f).is_file():
                errors.append(f"Missing final deliverable: 05_最终交付/{f}")
        if (deliv / "SHA256SUMS.txt").is_file():
            errors.extend(verify_sha256sums(deliv / "SHA256SUMS.txt", full_coverage=True))
        if (deliv / "delivery_manifest.json").is_file():
            errors.extend(validate_delivery_manifest(deliv / "delivery_manifest.json", root))

        qa = root / "06_归档QA"
        for qf in ["format_qa_matrix.json", "gate_audit.json", "quality_review.json", "source_defects.json", "artifact_metrics.json", "stage_timings.json", "ocr_telemetry_summary.json", "audit_index.json"]:
            if not (qa / qf).is_file():
                errors.append(f"Missing QA summary: 06_归档QA/{qf}")
            else:
                errors.extend(validate_qa_summary(qa / qf, root, active_formats=active_formats))
        required_qa = {"format_qa_matrix.json", "gate_audit.json", "quality_review.json", "source_defects.json", "artifact_metrics.json", "stage_timings.json", "ocr_telemetry_summary.json", "audit_index.json"}
        for extra in qa.glob("*.json"):
            if extra.name not in required_qa and extra.name != "agent_token_usage.json":
                errors.extend(validate_qa_summary(extra, root, active_formats=active_formats))

        # Pure local route must not include cloud_ocr_quota in agent_token_usage.json
        atu = qa / "agent_token_usage.json"
        if route == "local" and atu.is_file():
            if "cloud_ocr_quota" in read_utf8(atu):
                errors.append("Local route agent_token_usage.json must not contain cloud_ocr_quota")

    # 7. Optional opt-in 07_网页与知识库准备/ validation (only if user opted in)
    web_root = root / "07_网页与知识库准备"
    if web_root.is_dir():
        web_audit = audit_web_ready_dir(web_root, root)
        errors.extend(web_audit["errors"])
        warnings.extend(web_audit["warnings"])

    status = "PASS" if not errors else "FAIL"
    print(json.dumps({
        "status": status,
        "project": root.name,
        "book": book,
        "stage": args.stage,
        "route": route,
        "error_count": len(errors),
        "errors": errors,
        "warnings": warnings,
    }, ensure_ascii=False, indent=2))
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
