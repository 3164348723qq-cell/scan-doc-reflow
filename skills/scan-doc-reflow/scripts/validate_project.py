#!/usr/bin/env python3
"""Project structure, SHA-256, JSON integrity, and cleanliness validator.

Validates a scan-doc-reflow project directory against references/folder-spec.md
(4-format delivery: PDF, DOCX, JSON, Markdown+image; print HTML strictly kept in
`01_工程/byproducts/`; optional opt-in `07_网页与知识库准备/<book-slug>/` bundle)
and returns exit code 0 (PASS) or 1 (FAIL) with actionable fix hints.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from _common import sha256_file

FORBIDDEN_DIRS = {"assets", "images", "pictures", "pdf", "docx", "html", "json"}
ASCII_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
ASCII_ASSET_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")

# Detects Windows drive paths (C:\..., E:/...) and macOS/Linux user home paths (/Users/..., /home/...)
# without falsely matching URLs like https://example.com/home/page.
ABS_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z]:(?:\\\\|/)|(?<![A-Za-z0-9_.:])/(?:Users|home)/[^/\s\"'\\]+"
)


def verify_sha256sums(sums_file: Path) -> list[str]:
    errs = []
    base = sums_file.parent
    for ln in sums_file.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        parts = ln.split("  ", 1)
        if len(parts) != 2:
            errs.append(f"Malformed SHA256SUMS line in {sums_file.name}: {ln}")
            continue
        expected, rel = parts
        target = base / rel
        if not target.is_file():
            errs.append(f"Missing hashed file: {target.relative_to(base.parent)}")
            continue
        if sha256_file(target) != expected:
            errs.append(f"SHA-256 mismatch: {target.relative_to(base.parent)}")
    return errs


def validate_web_ready_dir(web_root: Path, project_root: Path) -> list[str]:
    """Validate optional opt-in `07_网页与知识库准备/<book-slug>/` bundles."""
    errs: list[str] = []
    slug_dirs = [p for p in web_root.iterdir() if p.is_dir()]
    if not slug_dirs:
        errs.append("07_网页与知识库准备 exists but contains no <book-slug>/ bundle directory")
        return errs
    for sd in slug_dirs:
        rel = sd.relative_to(project_root).as_posix()
        if not ASCII_SLUG_RE.match(sd.name):
            errs.append(f"Web bundle slug must be pure ASCII lowercase/hyphens: {rel}")
        for req in ("manifest.json", "full.md"):
            if not (sd / req).is_file():
                errs.append(f"Missing required web bundle file: {rel}/{req}")
        ch_dir = sd / "chapters"
        if not ch_dir.is_dir() or not list(ch_dir.glob("*.md")):
            errs.append(f"Missing chapter Markdown slices in: {rel}/chapters/")
        img_dir = sd / "image"
        if img_dir.is_dir():
            for af in img_dir.iterdir():
                if af.is_file() and not ASCII_ASSET_RE.match(af.name):
                    errs.append(f"Non-ASCII or invalid web asset filename: {rel}/image/{af.name}")
        # Enforce framework-agnostic / style-free boundary
        for stray in sd.rglob("*"):
            if stray.is_file() and stray.suffix.lower() in (".html", ".htm", ".css"):
                errs.append(f"Style/HTML file not allowed in style-free web bundle: {stray.relative_to(project_root).as_posix()}")
    return errs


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
            sm = json.loads(src_manifest_p.read_text(encoding="utf-8"))
            source_book_title = sm.get("book_title")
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
            pm = json.loads(pm_p.read_text(encoding="utf-8"))
            route = pm.get("route", {}).get("ocr_route")
            manifest_book_name = pm.get("book", {}).get("basename")
        except Exception as e:
            errors.append(f"Invalid JSON in project_manifest.json: {e}")

    cloud_dirs = [p.name for p in root.iterdir() if p.is_dir() and ("云端" in p.name or "from-" in p.name)]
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

    # 5. JSON parse + zero absolute path hardcoding check (excluding byproducts/)
    for jf in root.rglob("*.json"):
        if "byproducts" in jf.parts:
            continue
        rel = jf.relative_to(root).as_posix()
        try:
            raw = jf.read_text(encoding="utf-8")
            json.loads(raw)
        except Exception as e:
            errors.append(f"Invalid JSON ({rel}): {e}")
            continue
        if ABS_PATH_RE.search(raw):
            errors.append(f"Absolute path leak in manifest: {rel}")

    # 6. Delivery-stage checks (4 pure formats + QA summaries; prefer book.basename from project_manifest.json)
    book = (manifest_book_name or source_book_title or root.name).strip()
    if args.stage == "delivery":
        deliv = root / "05_最终交付"
        for f in [f"{book}.pdf", f"{book}.docx", f"{book}.json", "delivery_manifest.json", "SHA256SUMS.txt"]:
            if not (deliv / f).is_file():
                errors.append(f"Missing final deliverable: 05_最终交付/{f}")
        if not (deliv / "markdown-with-picture" / f"{book}.md").is_file():
            errors.append(f"Missing final Markdown: 05_最终交付/markdown-with-picture/{book}.md")
        if (deliv / "SHA256SUMS.txt").is_file():
            errors.extend(verify_sha256sums(deliv / "SHA256SUMS.txt"))

        qa = root / "06_归档QA"
        for qf in ["format_qa_matrix.json", "gate_audit.json", "quality_review.json", "source_defects.json", "artifact_metrics.json", "stage_timings.json", "ocr_telemetry_summary.json", "audit_index.json"]:
            if not (qa / qf).is_file():
                errors.append(f"Missing QA summary: 06_归档QA/{qf}")

        # Pure local route must not include cloud_ocr_quota in agent_token_usage.json
        atu = qa / "agent_token_usage.json"
        if route == "local" and atu.is_file():
            if "cloud_ocr_quota" in atu.read_text(encoding="utf-8"):
                errors.append("Local route agent_token_usage.json must not contain cloud_ocr_quota")

    # 7. Optional opt-in 07_网页与知识库准备/ validation (only if user opted in)
    web_root = root / "07_网页与知识库准备"
    if web_root.is_dir():
        errors.extend(validate_web_ready_dir(web_root, root))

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
