#!/usr/bin/env python3
"""Framework-agnostic, style-free knowledge-base / web-ready data bundle exporter.

Opt-in post-delivery tool: reads `05_最终交付/markdown-with-picture/<book>.md`
(Single Source of Truth) and emits a clean, zero-CSS, zero-framework bundle.

Single-book layout (flat, the extra `<book-slug>/` wrapper is dropped):

    07_网页与知识库准备/
    ├── md/
    │   ├── chapters/*.md      # only chapter-split Markdown; images use ../image/...
    │   └── image/             # all-ASCII lowercase assets (front-matter covers included)
    └── json/
        ├── manifest.json      # points to ../md/chapters, ../md/image/, structured_content.json,
        │                      # search_index.json, and records downstream_docx
        ├── structured_content.json
        └── search_index.json  # optional (--include-search-index)

Multi-book collections may nest each book under an explicit `--subdir <slug>/`
(i.e. `07_网页与知识库准备/<slug>/md|json`) while a lone book stays flat.

`full.md` is never emitted: the only whole-book readable Markdown lives at
`05_最终交付/markdown-with-picture/<book>.md`; chapter-split Markdown plus the
structured JSON are the sole inputs for knowledge-base use and Word (.docx)
downstream builds. The Word deliverable always lands at
`05_最终交付/<book>.docx` and is built only after 07_ exists.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from PIL import Image

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from _common import now_iso, read_utf8, sha256_file
from _markdown import (
    markdown_images, markdown_spans, mask_code_and_math, math_boundary_warnings,
    resolve_image_reference, rewrite_images, strip_genuine_html, strip_frontmatter as _strip_frontmatter,
)

ASCII_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
ASCII_ASSET_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")

MANAGED_ENTRIES = ("md", "json")
LEGACY_ENTRIES = ("full.md", "chapters", "image", "manifest.json", "search_index.json", "structured_content.json")


def slugify_ascii(text: str, fallback_prefix: str = "item") -> str:
    """Convert arbitrary text to a clean lowercase ASCII hyphenated slug."""
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", text.lower()).strip("-")
    if cleaned:
        return cleaned[:48].rstrip("-")
    short_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:6]
    return f"{fallback_prefix}-{short_hash}"


def normalize_asset_filename(orig_name: str, used: set[str], seq: int) -> str:
    """Ensure every asset filename under `image/` is pure ASCII lowercase with no spaces."""
    p = Path(orig_name)
    ext = p.suffix.lower() or ".png"
    if ASCII_ASSET_RE.match(orig_name) and orig_name not in used:
        used.add(orig_name)
        return orig_name
    stem_ascii = re.sub(r"[^a-z0-9._-]+", "-", p.stem.lower()).strip("-._")
    if not stem_ascii:
        stem_ascii = f"fig-{seq:03d}"
    cand = f"{stem_ascii}{ext}"
    idx = 2
    while cand in used:
        cand = f"{stem_ascii}-{idx}{ext}"
        idx += 1
    used.add(cand)
    return cand


def strip_frontmatter(md_text: str) -> str:
    return _strip_frontmatter(md_text)


def inspect_asset(asset_path: Path) -> tuple[int | None, int | None, list[str]]:
    """Extract (width, height) and check SVG dark-mode compatibility (viewBox & solid white backdrop)."""
    warnings: list[str] = []
    ext = asset_path.suffix.lower()
    if ext == ".svg":
        try:
            root = ET.fromstring(read_utf8(asset_path))
        except Exception as exc:
            return None, None, [f"svg_parse_error: {exc}"]

        w = h = None
        vb = root.attrib.get("viewBox") or root.attrib.get("viewbox")
        if vb:
            try:
                parts = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
                if len(parts) == 4:
                    w, h = int(round(parts[2])), int(round(parts[3]))
            except ValueError:
                warnings.append("svg_invalid_viewBox")
        else:
            warnings.append("svg_missing_viewBox")

        def parse_dim(val: str | None) -> int | None:
            if not val:
                return None
            m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)", val)
            return int(round(float(m.group(1)))) if m else None

        if w is None:
            w = parse_dim(root.attrib.get("width"))
        if h is None:
            h = parse_dim(root.attrib.get("height"))

        # Inspect full SVG tree for opaque white backdrop rects, invalid font-weight, and dark-mode risks.
        has_theme_var = False
        has_dark_fg = False
        dark_tokens = {"#0f2c59", "#334155", "#1e40af", "#0f172a", "#1e293b", "#000", "#000000"}
        for elem in root.iter():
            tag = elem.tag.split("}")[-1].lower()
            style = elem.attrib.get("style") or ""
            if "var(" in style or "currentColor" in (elem.attrib.get("fill") or "") or "currentColor" in (elem.attrib.get("stroke") or "") or "prefers-color-scheme" in style:
                has_theme_var = True
            for col_attr in (elem.attrib.get("fill"), elem.attrib.get("stroke")):
                if col_attr and col_attr.strip().lower() in dark_tokens:
                    has_dark_fg = True
            fw = elem.attrib.get("font-weight")
            if fw is not None and fw.strip().lower() not in {"normal", "bold", "bolder", "lighter", "100", "200", "300", "400", "500", "600", "700", "800", "900"}:
                warnings.append(f"svg_invalid_font_weight:{fw}")
            if tag != "rect":
                continue
            fill = (elem.attrib.get("fill") or "").strip().lower().replace(" ", "")
            if not fill and "fill:" in style.lower():
                fm = re.search(r"fill\s*:\s*([^;]+)", style, re.I)
                fill = fm.group(1).strip().lower().replace(" ", "") if fm else ""
            if fill not in ("#fff", "#ffffff", "white", "rgb(255,255,255)"):
                continue
            op = (elem.attrib.get("fill-opacity") or elem.attrib.get("opacity") or "1").strip()
            try:
                if float(op) <= 0:
                    continue
            except ValueError:
                pass
            rw = elem.attrib.get("width", "").strip()
            rh = elem.attrib.get("height", "").strip()
            full_w = rw == "100%" or (w and parse_dim(rw) is not None and parse_dim(rw) >= w * 0.9)
            full_h = rh == "100%" or (h and parse_dim(rh) is not None and parse_dim(rh) >= h * 0.9)
            if full_w and full_h and "svg_opaque_white_background_rect" not in warnings:
                warnings.append("svg_opaque_white_background_rect")
        if has_dark_fg and not has_theme_var:
            warnings.append("svg_low_dark_mode_contrast")
        return w, h, warnings

    try:
        with Image.open(asset_path) as im:
            return im.size[0], im.size[1], warnings
    except Exception as exc:
        return None, None, [f"image_read_error: {exc}"]


def normalize_markdown_for_web(md_body: str) -> tuple[str, list[dict]]:
    """Add page anchors in prose. Report math issues without rewriting math/code."""
    out = []
    previous = ""
    for line, visible in zip(md_body.splitlines(keepends=True), mask_code_and_math(md_body).splitlines(keepends=True)):
        marker = re.fullmatch(r"[ \t]*〔(?:原笔记|原书)\s*p\.(\d+)〕\s*", visible)
        if marker:
            anchor = f"<!-- page:{marker.group(1)} -->"
            if anchor not in previous:
                out.append(anchor + ("\r\n" if line.endswith("\r\n") else "\n"))
        out.append(line)
        previous = line
    return "".join(out), math_boundary_warnings(md_body)


def strip_to_plain_text(md_text: str) -> str:
    """Strip Markdown/HTML/LaTeX boilerplate into clean searchable plain text.

    Retains fenced code body text (dropping only fence markers) so code snippets
    in CS notes remain searchable in search_index.json.
    """
    txt = re.sub(r"(?m)^[ \t]*(?:`{3,}|~{3,})[^\n]*$", " ", md_text)
    txt = re.sub(r"<!--[\s\S]*?-->", " ", txt)
    try:
        refs = markdown_images(txt)
        for ref in reversed(refs):
            txt = txt[:ref.start] + f" {ref.alt} " + txt[ref.end:]
    except ValueError:
        txt = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r" \1 ", txt)
    txt = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", txt)
    txt = re.sub(r"^\s*>\s*\[![A-Za-z]+\]\s*", "", txt, flags=re.M)
    txt = re.sub(r"^\s*#{1,6}\s+", "", txt, flags=re.M)
    txt = re.sub(r"^\s*>\s?", "", txt, flags=re.M)
    txt = re.sub(r"(?m)^[ \t]*\|?(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*:?-{3,}:?[ \t]*\|?[ \t]*$", " ", txt)
    txt = strip_genuine_html(txt)
    txt = re.sub(r"[\*`~|]", " ", txt)
    txt = re.sub(r"\$\$?", " ", txt)
    txt = re.sub(r"\s+", " ", txt)
    return txt.strip()


def extract_page_range(text: str) -> list[int] | None:
    pages: list[int] = []
    for m in re.finditer(r"<!--\s*page:\s*(\d+)\s*-->|(?:原笔记|原书|原页)\s*p\.(\d+)(?:\s*[—–\-~到至]\s*p?\.?\s*(\d+))?", text):
        if m.group(1):
            pages.append(int(m.group(1)))
        else:
            pages.append(int(m.group(2)))
            if m.group(3):
                pages.append(int(m.group(3)))
    if not pages:
        return None
    return [min(pages), max(pages)]


def yaml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def build_frontmatter(fields: dict) -> str:
    lines = ["---"]
    for k, v in fields.items():
        if v is None:
            continue
        if isinstance(v, list):
            if not v:
                lines.append(f"{k}: []")
            else:
                joined = ", ".join(yaml_quote(str(x)) if not isinstance(x, (int, float)) else str(x) for x in v)
                lines.append(f"{k}: [{joined}]")
        elif isinstance(v, bool):
            lines.append(f"{k}: {'true' if v else 'false'}")
        elif isinstance(v, (int, float)):
            lines.append(f"{k}: {v}")
        else:
            lines.append(f"{k}: {yaml_quote(str(v))}")
    lines.append("---\n")
    return "\n".join(lines) + "\n"


def slice_chapters(md_body: str, split_level: str = "1") -> list[dict]:
    """Slice Markdown cleanly on H1 (or H2 when split_level='2' or single-H1 'auto')."""
    lines = md_body.splitlines()
    visible_lines = mask_code_and_math(md_body).splitlines()
    target_lvl = 1
    if split_level == "2":
        target_lvl = 2
    elif split_level == "auto":
        h1_cnt = sum(1 for ln, vis in zip(lines, visible_lines) if re.match(r"^\s*#\s+", vis) and re.match(r"^#\s+.+$", ln.strip()))
        h2_cnt = sum(1 for ln, vis in zip(lines, visible_lines) if re.match(r"^\s*##\s+", vis) and re.match(r"^##\s+.+$", ln.strip()))
        if h1_cnt <= 1 and h2_cnt >= 2:
            target_lvl = 2

    hdr_re = re.compile(rf"^{'#' * target_lvl}\s+(.+)$")
    vis_re = re.compile(rf"^\s*{'#' * target_lvl}\s+")
    chapters: list[dict] = []
    cur_title: str | None = None
    cur_lines: list[str] = []
    in_comment = False
    for ln, visible in zip(lines, visible_lines):
        if "<!--" in ln and "-->" not in ln:
            in_comment = True
            cur_lines.append(ln)
            continue
        if in_comment:
            cur_lines.append(ln)
            if "-->" in ln:
                in_comment = False
            continue
        m_h = hdr_re.match(ln.strip()) if vis_re.match(visible) else None
        if m_h:
            if cur_lines and any(x.strip() for x in cur_lines):
                body = "\n".join(cur_lines).strip()
                body = re.sub(r"(?:\n+[ \t]*---[ \t]*)+\Z", "", body).strip()
                if body:
                    chapters.append({"title": cur_title or "前言", "content": body + "\n"})
            cur_title = m_h.group(1).strip()
            cur_lines = [ln]
            continue
        cur_lines.append(ln)

    if cur_lines and any(x.strip() for x in cur_lines):
        body = "\n".join(cur_lines).strip()
        chapters.append({"title": cur_title or "正文", "content": body + "\n"})
    return chapters


def build_toc_and_sections(chapters: list[dict]) -> tuple[list[dict], list[dict]]:
    """Build nested tree TOC and flat searchable sections across sliced chapters."""
    toc_tree: list[dict] = []
    sections: list[dict] = []
    used_ids: set[str] = {ch["id"] for ch in chapters}

    def unique_id(prefix: str, title: str, sec_idx: int = 0) -> str:
        slug = slugify_ascii(title, "sec")
        if slug.startswith("sec-") and sec_idx > 0:
            short_hash = hashlib.sha256(title.encode("utf-8")).hexdigest()[:6]
            base = f"{prefix}-s{sec_idx:02d}-{short_hash}"
        else:
            base = f"{prefix}-{slug}"
        cid = base
        k = 2
        while cid in used_ids:
            cid = f"{base}-{k}"
            k += 1
        used_ids.add(cid)
        return cid

    for ch in chapters:
        ch_id = ch["id"]
        ch_file = ch["file"]
        ch_node = {
            "id": ch_id,
            "level": 1,
            "title": ch["title"],
            "file": ch_file,
            "page_range": ch["page_range"],
            "children": [],
        }
        toc_tree.append(ch_node)

        # Split chapter into nested H2/H3 tree nodes and flat searchable sections
        cur_sec_title = ch["title"]
        cur_sec_id = ch_id
        cur_sec_lines: list[str] = []
        current_h2: dict | None = None
        sub_seq = 0

        def flush_sec():
            body = "\n".join(cur_sec_lines).strip()
            if not body:
                return
            plain = strip_to_plain_text(body)
            has_math = any(kind in {"math_inline", "math_display"} for kind, _, _ in markdown_spans(body))
            sections.append({
                "id": cur_sec_id,
                "chapter_id": ch_id,
                "title": cur_sec_title,
                "file": ch_file,
                "page_range": extract_page_range(body) or ch["page_range"],
                "markdown": body,
                "plain_text": plain,
                "has_math": has_math,
            })

        for ln, visible in zip(ch["content"].splitlines(), mask_code_and_math(ch["content"]).splitlines()):
            hm = re.match(r"^(#{2,3})\s+(.+)$", ln.strip()) if re.match(r"^\s*#{2,3}\s+", visible) else None
            if hm:
                flush_sec()
                sub_seq += 1
                lvl = len(hm.group(1))
                stitle = hm.group(2).strip()
                sid = unique_id(f"ch{ch['order']:02d}", stitle, sub_seq)
                node = {"id": sid, "level": lvl, "title": stitle, "file": ch_file}
                if lvl == 2:
                    ch_node["children"].append(node)
                    current_h2 = node
                elif current_h2 is not None:
                    current_h2.setdefault("children", []).append(node)
                else:
                    ch_node["children"].append(node)
                cur_sec_title = stitle
                cur_sec_id = sid
                cur_sec_lines = [ln]
                continue
            cur_sec_lines.append(ln)
        flush_sec()

    return toc_tree, sections


def build_structured_content(chapters: list[dict], sections: list[dict], *,
                             slug: str, book_title: str, subject: str, tags: list[str],
                             source_type: str | None, page_count: int | None,
                             verified_badge: str, stats: dict, updated_at: str) -> dict:
    """Emit a framework-agnostic structured representation of the whole book.

    Generated purely from the delivered Markdown so downstream Word / knowledge-base
    consumers can rebuild chapter text, headings and page ranges without the
    print-compilation sources. This is not the `01_工程/` skeleton JSON.
    """
    by_chapter: dict[str, list[dict]] = {}
    for sec in sections:
        by_chapter.setdefault(sec["chapter_id"], []).append(sec)
    chapter_blocks: list[dict] = []
    for ch in chapters:
        chapter_blocks.append({
            "id": ch["id"],
            "order": ch["order"],
            "title": ch["title"],
            "file": ch["file"],
            "page_range": ch["page_range"],
            "sections": [
                {
                    "id": sec["id"],
                    "title": sec["title"],
                    "file": sec["file"],
                    "page_range": sec["page_range"],
                    "has_math": sec["has_math"],
                    "markdown": sec.get("markdown", ""),
                    "plain_text": sec["plain_text"],
                }
                for sec in by_chapter.get(ch["id"], [])
            ],
        })
    return {
        "schema_version": "1.0",
        "format": "scan-doc-reflow-structured-content",
        "generated_at": updated_at,
        "book": {
            "slug": slug,
            "title": book_title,
            "subject": subject,
            "tags": tags,
            "source_type": source_type,
            "page_count": page_count,
            "verified_badge": verified_badge,
        },
        "stats": stats,
        "chapters": chapter_blocks,
    }


def _bundle_targets(out_root: Path) -> list[Path]:
    return [
        out_root,
        out_root / "md",
        out_root / "md" / "chapters",
        out_root / "md" / "image",
        out_root / "json",
        out_root / "json" / "manifest.json",
        out_root / "json" / "structured_content.json",
        out_root / "json" / "search_index.json",
    ]


def validate_export_paths(out_root: Path, md_src: Path, src_img_dir: Path,
                          project_root: Path | None, intended: Path | None) -> Path:
    """Resolve every managed target before writes, staging, moves or deletion."""
    out_root, md_src, src_img_dir = out_root.resolve(), md_src.resolve(), src_img_dir.resolve()
    project_root = project_root.resolve() if project_root else None
    targets = _bundle_targets(out_root)
    protected = [md_src, md_src.parent, src_img_dir]
    for target in targets:
        resolved = target.resolve()
        if target != resolved:
            raise ValueError(f"Unsafe web output alias/symlink: {target} -> {resolved}")
        for source in protected:
            if resolved == source or resolved.is_relative_to(source) or source.is_relative_to(resolved):
                raise ValueError(f"Unsafe web output path overlap: {resolved} overlaps input {source}")
        if project_root and (resolved.is_relative_to(project_root) or project_root.is_relative_to(resolved)):
            if intended is None or resolved != intended.resolve() and not resolved.is_relative_to(intended.resolve()):
                raise ValueError(f"Unsafe web output path overlap with project: {resolved}; use {intended} or a separate directory")
    if out_root.exists() and not out_root.is_dir():
        raise ValueError(f"Web output must be a directory: {out_root}")
    return out_root


def publish_web_bundle(stage: Path, out_root: Path) -> None:
    """Publish managed `md/` and `json/` after a complete build, rolling back move failures.

    Legacy v1.3.0 top-level bundle entries (`full.md`, `chapters/`, `image/`,
    `manifest.json`, `search_index.json`, `structured_content.json`) are retired
    into the backup so an upgrade cannot leave a stale `full.md` behind. Other
    unrelated files in `out_root` remain untouched.
    """
    backup = stage / "previous"
    backup.mkdir()
    out_root.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    installed: list[str] = []
    try:
        for name in (*MANAGED_ENTRIES, *LEGACY_ENTRIES):
            target = out_root / name
            if target.exists() or target.is_symlink():
                target.replace(backup / name)
                saved.append(name)
        for name in MANAGED_ENTRIES:
            if (stage / name).exists():
                (stage / name).replace(out_root / name)
                installed.append(name)
    except Exception:
        for name in reversed(installed):
            (out_root / name).replace(stage / name)
        for name in reversed(saved):
            (backup / name).replace(out_root / name)
        raise


def main() -> int:
    ap = argparse.ArgumentParser(description="Export framework-agnostic web / knowledge-base Markdown bundle.")
    ap.add_argument("--project", default=None, help="Project root directory (auto-locates 05_最终交付/markdown-with-picture)")
    ap.add_argument("--md", default=None, help="Explicit source Markdown path (overrides --project auto-discovery)")
    ap.add_argument("--slug", default=None, help="Pure ASCII lowercase book slug recorded in the manifest")
    ap.add_argument("--subdir", default=None, help="Optional ASCII subdirectory for multi-book collections (07_网页与知识库准备/<subdir>/)")
    ap.add_argument("--outdir", default=None, help="Explicit bundle root (defaults to <project>/07_网页与知识库准备 flat)")
    ap.add_argument("--subject", default=None, help="Optional subject category (e.g. 计算机基础)")
    ap.add_argument("--tags", default="", help="Optional comma-separated tags")
    ap.add_argument("--split-level", choices=("1", "2", "auto"), default="1", help="Chapter split heading level (auto falls back to H2 for single-H1 notes)")
    ap.add_argument("--include-search-index", action="store_true", help="Also emit json/search_index.json with stripped plain_text")
    args = ap.parse_args()

    if not args.project and not args.md:
        sys.exit("[ERROR] Provide either --project or --md.")

    project_root = Path(args.project).resolve() if args.project else None
    book_title = None
    source_type = None
    page_count = None
    verified_badge = None

    if project_root:
        pm_path = project_root / "01_工程" / "00_共享" / "project_manifest.json"
        if pm_path.is_file():
            pm = json.loads(read_utf8(pm_path))
            book_title = pm.get("book", {}).get("basename")
            source_type = pm.get("book", {}).get("source_type")
            page_count = pm.get("book", {}).get("page_count")

    if args.md:
        md_src = Path(args.md).resolve()
        if not book_title:
            book_title = md_src.stem
    else:
        assert project_root is not None
        book_title = book_title or project_root.name
        md_src = project_root / "05_最终交付" / "markdown-with-picture" / f"{book_title}.md"

    if not md_src.is_file():
        sys.exit(f"[ERROR] Source Markdown not found: {md_src}")

    # A route manifest describes planned engines, not completed verification.
    verified_badge = "待核验"
    companion = md_src.parent.parent / f"{book_title}.json"
    if companion.is_file():
        delivered = json.loads(read_utf8(companion))
        if (delivered.get("book_title") == book_title and
                (delivered.get("build_binding") or {}).get("markdown_sha256") == sha256_file(md_src)):
            verified_badge = delivered.get("meta", {}).get("badge") or "待核验"
        elif ((delivered.get("build_binding") or {}).get("book") == book_title and
                (delivered.get("build_binding") or {}).get("markdown_sha256") == sha256_file(md_src)):
            verified_badge = delivered.get("meta", {}).get("badge") or "待核验"

    src_img_dir = (md_src.parent / "image").resolve()
    slug = (args.slug or "").strip().lower()
    if slug:
        if not ASCII_SLUG_RE.match(slug):
            sys.exit(f"[ERROR] --slug must be pure ASCII lowercase letters/digits/hyphens: {slug}")
    else:
        slug = slugify_ascii(book_title, fallback_prefix="book")

    subdir = (args.subdir or "").strip().lower().strip("/")
    if subdir and not ASCII_SLUG_RE.match(subdir):
        sys.exit(f"[ERROR] --subdir must be pure ASCII lowercase letters/digits/hyphens: {subdir}")

    if args.outdir:
        out_root = Path(args.outdir).resolve()
        intended = None
    elif project_root:
        base = project_root / "07_网页与知识库准备"
        out_root = (base / subdir) if subdir else base
        intended = out_root
    else:
        out_root = md_src.parent.parent / f"web-ready-{slug}"
        intended = None

    try:
        out_root = validate_export_paths(out_root, md_src, src_img_dir, project_root, intended)
    except ValueError as exc:
        sys.exit(f"[ERROR] {exc}")

    raw_md = read_utf8(md_src)
    md_body, katex_warnings = normalize_markdown_for_web(strip_frontmatter(raw_md))

    # Track caption & original page per image reference
    ref_info: dict[str, dict] = {}
    try:
        references = markdown_images(md_body)
        source_files = {}
        pages = list(re.finditer(r"<!--\s*page:(\d+)\s*-->|(?:原笔记|原书)\s*p\.(\d+)", mask_code_and_math(md_body)))
        page_index, current_page = 0, None
        for ref in references:
            source_files[ref.target] = resolve_image_reference(md_src, ref.target, src_img_dir)
            while page_index < len(pages) and pages[page_index].start() < ref.start:
                current_page = int(pages[page_index].group(1) or pages[page_index].group(2))
                page_index += 1
            ref_info.setdefault(ref.target, {"caption": ref.alt, "orig_page": current_page})
    except ValueError as exc:
        sys.exit(f"[ERROR] {exc}")

    out_root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{slug}-staging-", dir=out_root.parent) as tmp:
        summary = write_web_bundle(Path(tmp), md_body, references, ref_info, source_files, slug, book_title,
                                   source_type, page_count, verified_badge, katex_warnings, args, project_root)
        validate_export_paths(out_root, md_src, src_img_dir, project_root, intended)
        publish_web_bundle(Path(tmp), out_root)
    summary["outdir"] = str(out_root)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def write_web_bundle(stage_root, md_body, references, ref_info, source_files, slug, book_title,
                     source_type, page_count, verified_badge, katex_warnings, args, project_root):
    md_root, json_root = stage_root / "md", stage_root / "json"
    chapters_dir, out_img_dir = md_root / "chapters", md_root / "image"
    json_root.mkdir()
    chapters_dir.mkdir(parents=True)
    out_img_dir.mkdir(parents=True)
    used_names: set[str] = set()
    rename_map: dict[str, str] = {}
    assets_meta: list[dict] = []
    svg_dark_warnings: list[dict] = []
    for seq, (orig_fname, info) in enumerate(ref_info.items(), 1):
        src_file = source_files[orig_fname]
        new_name = normalize_asset_filename(src_file.name, used_names, seq)
        rename_map[orig_fname] = new_name
        dst_file = out_img_dir / new_name
        shutil.copy2(src_file, dst_file)
        w, h, warns = inspect_asset(dst_file)
        if warns:
            svg_dark_warnings.append({"file": f"image/{new_name}", "warnings": warns})
        assets_meta.append({
            "file": f"image/{new_name}",
            "original_name": orig_fname,
            "caption": info["caption"],
            "width": w,
            "height": h,
            "orig_page": info["orig_page"],
            "warnings": warns,
        })

    md_body = rewrite_images(md_body, references, lambda ref: f"image/{rename_map[ref.target]}" + (f"#{urlsplit(ref.target).fragment}" if urlsplit(ref.target).fragment else ""))

    # Remove empty image/ dir if document had no figures
    if not assets_meta:
        out_img_dir.rmdir()

    tags = [t.strip() for t in args.tags.split(",") if t.strip()]
    updated_at = now_iso()

    # Slice into md/chapters/*.md with ../image/ links and prev/next frontmatter
    raw_chapters = slice_chapters(md_body, split_level=getattr(args, "split_level", "1"))
    for idx, ch in enumerate(raw_chapters, 1):
        ch_slug = slugify_ascii(ch["title"], fallback_prefix=f"part-{idx:02d}")
        fname = f"{idx:02d}-{ch_slug}.md"
        ch["id"] = f"ch{idx:02d}-{ch_slug}"
        ch["order"] = idx
        ch["file"] = f"chapters/{fname}"
        ch["page_range"] = extract_page_range(ch["content"])

    chapters_meta: list[dict] = []
    for idx, ch in enumerate(raw_chapters):
        prev_file = raw_chapters[idx - 1]["file"] if idx > 0 else None
        next_file = raw_chapters[idx + 1]["file"] if idx + 1 < len(raw_chapters) else None
        ch_fm = build_frontmatter({
            "id": ch["id"],
            "order": ch["order"],
            "title": ch["title"],
            "book_slug": slug,
            "page_range": ch["page_range"],
            "prev": prev_file,
            "next": next_file,
        })
        # Adjust image links from image/... -> ../image/... for chapter files inside md/chapters/
        ch_body = rewrite_images(ch["content"], markdown_images(ch["content"]), lambda ref: "../" + ref.target)
        (chapters_dir / Path(ch["file"]).name).write_text(ch_fm + ch_body, encoding="utf-8")
        chapters_meta.append({
            "id": ch["id"],
            "order": ch["order"],
            "title": ch["title"],
            "file": ch["file"],
            "page_range": ch["page_range"],
        })

    toc_tree, sections = build_toc_and_sections(raw_chapters)

    plain_all = strip_to_plain_text(md_body)
    char_count = len(re.sub(r"\s+", "", plain_all))
    math_count = len(re.findall(r"\$\$[\s\S]*?\$\$|(?<!\$)\$[^$\n]+?\$(?!\$)", md_body))
    est_read_min = max(1, round(char_count / 450))
    stats = {
        "char_count": char_count,
        "math_count": math_count,
        "figure_count": len(assets_meta),
        "chapter_count": len(chapters_meta),
        "estimated_read_min": est_read_min,
    }

    # downstream_docx: canonical Word deliverable lives beside the print PDF.
    downstream_docx_path = (f"05_最终交付/{book_title}.docx" if project_root else f"{book_title}.docx")
    downstream_docx = {
        "path": downstream_docx_path,
        "built_from": ["md/chapters", "json/structured_content.json", "md/image"],
        "status": "not_built",
        "note": "Build Word only after 07_ is complete; it consumes chapter Markdown + structured_content.json + image.",
    }

    manifest = {
        "schema_version": "2.0",
        "format": "framework-agnostic-markdown-bundle",
        "book": {
            "slug": slug,
            "title": book_title,
            "subject": args.subject,
            "tags": tags,
            "source_type": source_type,
            "page_count": page_count,
            "verified_badge": verified_badge,
            "updated_at": updated_at,
        },
        "stats": stats,
        "files": {
            "chapters_dir": "../md/chapters",
            "image_dir": "../md/image" if assets_meta else None,
            "structured_content": "structured_content.json",
            "search_index": "search_index.json" if args.include_search_index else None,
        },
        "downstream_docx": downstream_docx,
        "chapters": chapters_meta,
        "toc": toc_tree,
        "assets": assets_meta,
        "warnings": {
            "katex_boundary_warnings": katex_warnings,
            "svg_dark_mode_warnings": svg_dark_warnings,
        },
    }
    (json_root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    structured = build_structured_content(
        raw_chapters, sections, slug=slug, book_title=book_title, subject=args.subject,
        tags=tags, source_type=source_type, page_count=page_count,
        verified_badge=verified_badge, stats=stats, updated_at=updated_at,
    )
    (json_root / "structured_content.json").write_text(
        json.dumps(structured, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.include_search_index:
        (json_root / "search_index.json").write_text(
            json.dumps({"schema_version": "1.0", "book_slug": slug, "sections": sections}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    return {
        "status": "ok",
        "slug": slug,
        "chapters": len(chapters_meta),
        "assets": len(assets_meta),
        "search_index_generated": bool(args.include_search_index),
        "structured_content_generated": True,
        "katex_warnings": len(katex_warnings),
        "svg_dark_mode_warnings": len(svg_dark_warnings),
    }


if __name__ == "__main__":
    raise SystemExit(main())
