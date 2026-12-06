#!/usr/bin/env python3
"""Reusable project initializer for textbook/notes OCR reflow projects.

Supports both PDF files and image folders (natural sort + EXIF orientation fix
+ lossless PDF assembly). All manifest paths are stored relative to project root.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def natural_sort_key(path: Path) -> tuple:
    """Sort naturally: `dl.jpeg` < `dl (1).jpeg` < `dl (2).jpeg` < `dl (10).jpeg`."""
    stem = path.stem
    # Special handling for browser download pattern: "name" vs "name (N)"
    m = re.match(r"^(.*?)\s*\((\d+)\)$", stem)
    if m:
        base, num = m.group(1).strip().lower(), int(m.group(2))
        return (base, 1, num, path.suffix.lower())
    parts = re.split(r"(\d+)", stem.lower())
    key_parts = [int(p) if p.isdigit() else p for p in parts]
    return (stem.lower(), 0, key_parts, path.suffix.lower())


def list_source_images(folder: Path) -> list[Path]:
    imgs = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
    # Check if browser "name" + "name (N)" pattern dominates
    bases = set()
    for p in imgs:
        m = re.match(r"^(.*?)\s*\((\d+)\)$", p.stem)
        bases.add(m.group(1).strip().lower() if m else p.stem.lower())
    if len(bases) == 1 and len(imgs) > 1:
        imgs.sort(key=natural_sort_key)
    else:
        def general_nat(p: Path):
            return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", p.name)]
        imgs.sort(key=general_nat)
    return imgs


def build_lossless_pdf_from_images(images: list[Path], out_pdf: Path, dpi: float = 200.0) -> list[dict]:
    """Pack images into a PDF without re-compressing upright JPEGs."""
    doc = pymupdf.open()
    page_records = []
    for idx, img_path in enumerate(images, 1):
        with Image.open(img_path) as im:
            orig_w, orig_h = im.size
            orient = im.getexif().get(274, 1)
            needs_transpose = orient not in (None, 1)
            if needs_transpose:
                fixed = ImageOps.exif_transpose(im)
                w, h = fixed.size
                buf = io.BytesIO()
                fixed.convert("RGB").save(buf, format="JPEG", quality=95)
                img_bytes = buf.getvalue()
            else:
                w, h = orig_w, orig_h
                if img_path.suffix.lower() in (".jpg", ".jpeg"):
                    img_bytes = img_path.read_bytes()
                else:
                    buf = io.BytesIO()
                    im.convert("RGB").save(buf, format="PNG")
                    img_bytes = buf.getvalue()

        # Fit page dimensions in points preserving aspect ratio (standard A4 width 595.28pt)
        page_w = 595.28
        page_h = round(page_w * (h / w), 2)
        page = doc.new_page(width=page_w, height=page_h)
        page.insert_image(page.rect, stream=img_bytes)
        page_records.append({
            "pdf_page": idx,
            "source_filename": img_path.name,
            "width_px": w,
            "height_px": h,
            "exif_transposed": needs_transpose,
            "sha256": sha256_file(img_path),
        })

    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_pdf), deflate=True)
    doc.close()
    return page_records


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Initialize OCR reflow project directory.")
    parser.add_argument("--route", choices=["a", "b"], required=True, help="a=cloud+local verify, b=local only")
    parser.add_argument("--book", required=True, help="Project/book display name (folder basename)")
    parser.add_argument("--source", required=True, help="Source PDF path or folder containing images")
    parser.add_argument("--out", required=True, help="Target project root directory")
    parser.add_argument("--provider", default="PaddleOCR", help="Cloud OCR provider name for route a")
    parser.add_argument("--local-primary", default=None, help="Local primary OCR engine name for route b (e.g. PaddleOCR-VL-1.6)")
    parser.add_argument("--verifier", default=None, help="Verification stage name (e.g. 本地异源校验 or 脚本与结构校验)")
    parser.add_argument("--force", action="store_true", help="Allow initializing into an existing empty/target dir")
    args = parser.parse_args()

    src = Path(args.source).resolve()
    root = Path(args.out).resolve()
    book = args.book.strip()

    if not src.exists():
        sys.exit(f"[ERROR] Source not found: {src}")
    if root.exists() and any(root.iterdir()) and not args.force:
        sys.exit(f"[ERROR] Target directory already exists and is non-empty: {root} (use --force to override)")

    # Core top-level structure (new v2 consensus numbering)
    d_source = root / "00_原始扫描件"
    d_eng = root / "01_工程"
    d_shared = d_eng / "00_共享"
    d_byproducts = d_eng / "byproducts"
    d_sample_eng = d_eng / "01_样页"
    d_full_eng = d_eng / "02_全书"
    d_sample_rev = root / "02_样页审阅"
    d_cloud = root / f"03_云端原始产物_from-{args.provider}" if args.route == "a" else None
    d_defects = root / "04_原书疑点核对"
    d_delivery = root / "05_最终交付"
    d_qa = root / "06_归档QA"

    for d in [d_source, d_shared, d_byproducts, d_sample_eng, d_full_eng, d_sample_rev, d_defects, d_delivery, d_qa]:
        d.mkdir(parents=True, exist_ok=True)
    if d_cloud:
        d_cloud.mkdir(parents=True, exist_ok=True)

    # Lock source (PDF or image folder)
    locked_pdf = d_source / f"{book}.pdf"
    sha_lines = []
    source_type = "pdf"
    image_records = []

    if src.is_file() and src.suffix.lower() == ".pdf":
        shutil.copy2(src, locked_pdf)
        orig_sha = sha256_file(src)
        copy_sha = sha256_file(locked_pdf)
        if orig_sha != copy_sha:
            sys.exit("[ERROR] Copied PDF SHA-256 mismatch!")
        with pymupdf.open(str(locked_pdf)) as doc:
            page_count = doc.page_count
        sha_lines.append(f"{copy_sha}  {locked_pdf.name}")
    elif src.is_dir():
        source_type = "image_folder"
        imgs = list_source_images(src)
        if not imgs:
            sys.exit(f"[ERROR] No supported images found in: {src}")
        raw_img_dir = d_source / "raw_images"
        raw_img_dir.mkdir(parents=True, exist_ok=True)
        copied_imgs = []
        for idx, img in enumerate(imgs, 1):
            dst_name = f"page-{idx:04d}{img.suffix.lower()}"
            dst_path = raw_img_dir / dst_name
            shutil.copy2(img, dst_path)
            if sha256_file(img) != sha256_file(dst_path):
                sys.exit(f"[ERROR] Image SHA-256 mismatch: {img.name}")
            copied_imgs.append(dst_path)
        image_records = build_lossless_pdf_from_images(copied_imgs, locked_pdf)
        # Preserve original filenames in manifest records
        for rec, orig_img, copied in zip(image_records, imgs, copied_imgs):
            rec["original_filename"] = orig_img.name
            rec["locked_rel_path"] = f"00_原始扫描件/raw_images/{copied.name}"
            sha_lines.append(f"{rec['sha256']}  raw_images/{copied.name}")
        copy_sha = sha256_file(locked_pdf)
        page_count = len(imgs)
        sha_lines.insert(0, f"{copy_sha}  {locked_pdf.name}")
    else:
        sys.exit(f"[ERROR] Unsupported source: {src}")

    (d_source / "SHA256SUMS.txt").write_text("\n".join(sha_lines) + "\n", encoding="utf-8")

    source_manifest = {
        "schema_version": "2.0",
        "book_title": book,
        "source_type": source_type,
        "locked_pdf_rel": f"00_原始扫描件/{locked_pdf.name}",
        "locked_pdf_bytes": locked_pdf.stat().st_size,
        "locked_pdf_sha256": copy_sha,
        "page_count": page_count,
        "verified": True,
        "readonly_policy": "never_modify_locked_source",
        "created_at": now_iso(),
    }
    if image_records:
        source_manifest["raw_images_dir_rel"] = "00_原始扫描件/raw_images"
        source_manifest["images"] = image_records
    write_json(d_source / "source_manifest.json", source_manifest)

    if args.route == "a":
        verifier_name = args.verifier or "本地异源校验"
        independent_engine = verifier_name != "脚本与结构校验"
        route_mode = "cloud_with_local_verify" if independent_engine else "cloud_low_spec_degraded"
        badge = "已通过本地异源校验" if independent_engine else "未经异源校验"
        local_primary = None
    else:
        local_primary = (args.local_primary or "local-ocr").strip()
        verifier_name = args.verifier or "脚本与结构校验"
        if verifier_name.lower() == local_primary.lower():
            sys.exit("[ERROR] Verifier engine must differ from primary local OCR engine (same-model re-run is forbidden).")
        independent_engine = verifier_name != "脚本与结构校验"
        route_mode = "local_dual_serial" if independent_engine else "local_single_degraded"
        badge = "已通过本地双引擎异源校验" if independent_engine else "未经异源校验"

    project_manifest = {
        "schema_version": "2.1",
        "project_state": "initialized",
        "book": {
            "basename": book,
            "source_type": source_type,
            "source_copy_rel": f"00_原始扫描件/{locked_pdf.name}",
            "source_sha256": copy_sha,
            "page_count": page_count,
        },
        "route": {
            "ocr_route": "cloud" if args.route == "a" else "local",
            "route_mode": route_mode,
            "cloud_provider": args.provider if args.route == "a" else None,
            "local_primary_engine": local_primary,
            "local_verifier": verifier_name,
            "independent_engine": independent_engine,
            "delivery_cross_verify_badge": badge,
        },
        "paths": {
            "shared_rel": "01_工程/00_共享",
            "byproducts_rel": "01_工程/byproducts",
            "sample_eng_rel": "01_工程/01_样页",
            "full_eng_rel": "01_工程/02_全书",
            "sample_review_rel": "02_样页审阅",
            "cloud_raw_rel": f"03_云端原始产物_from-{args.provider}" if args.route == "a" else None,
            "defect_workbench_rel": "04_原书疑点核对",
            "final_delivery_rel": "05_最终交付",
            "archive_qa_rel": "06_归档QA",
        },
        "created_at": now_iso(),
    }
    write_json(d_shared / "project_manifest.json", project_manifest)

    print(json.dumps({
        "status": "ok",
        "project_root": str(root),
        "book": book,
        "source_type": source_type,
        "page_count": page_count,
        "locked_pdf_mb": round(locked_pdf.stat().st_size / 1024 / 1024, 2),
        "sha256": copy_sha[:16] + "...",
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
