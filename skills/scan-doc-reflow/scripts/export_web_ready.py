#!/usr/bin/env python3
"""Framework-agnostic, style-free knowledge-base / web-ready data bundle exporter.

Opt-in post-delivery tool: reads `05_最终交付/markdown-with-picture/<book>.md`
(Single Source of Truth) and emits a clean, zero-CSS, zero-framework bundle into
`07_网页与知识库准备/<book-slug>/` (or a custom `--outdir`):

    <book-slug>/
    ├── manifest.json          # Compact metadata, stats, nested TOC, chapters, assets w/ dimensions
    ├── full.md                # Standard CommonMark/GFM + YAML Frontmatter + <!-- page:N --> + callouts
    ├── chapters/              # H1-sliced Markdown chapters (with prev/next frontmatter & ../image/ links)
    │   ├── 01-chapter.md
    │   └── ...
    ├── image/                 # Pure lowercase ASCII hyphenated assets (SVG viewBox & dark-mode checked)
    └── search_index.json      # Optional (--include-search-index): stripped plain_text for custom search
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from _common import now_iso

ASCII_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
ASCII_ASSET_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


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
    if not md_text.startswith("---"):
        return md_text
    lines = md_text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return md_text
    for idx in range(1, len(lines)):
        if lines[idx].strip() in ("---", "..."):
            return "".join(lines[idx + 1 :])
    return md_text


def inspect_asset(asset_path: Path) -> tuple[int | None, int | None, list[str]]:
    """Extract (width, height) and check SVG dark-mode compatibility (viewBox & solid white backdrop)."""
    warnings: list[str] = []
    ext = asset_path.suffix.lower()
    if ext == ".svg":
        try:
            root = ET.fromstring(asset_path.read_text(encoding="utf-8", errors="ignore"))
        except Exception as exc:
            return None, None, [f"svg_parse_error: {exc}"]

        w = h = None
        vb = root.attrib.get("viewBox") or root.attrib.get("viewbox")
        if vb:
            parts = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
            if len(parts) == 4:
                w, h = int(round(parts[2])), int(round(parts[3]))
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

        # Check for full-canvas opaque white background <rect> that breaks dark mode
        for elem in list(root)[:4]:
            tag = elem.tag.split("}")[-1].lower()
            if tag != "rect":
                continue
            fill = (elem.attrib.get("fill") or "").strip().lower()
            if fill not in ("#fff", "#ffffff", "white", "rgb(255,255,255)"):
                continue
            rw = elem.attrib.get("width", "").strip()
            rh = elem.attrib.get("height", "").strip()
            full_w = rw == "100%" or (w and parse_dim(rw) is not None and parse_dim(rw) >= w * 0.9)
            full_h = rh == "100%" or (h and parse_dim(rh) is not None and parse_dim(rh) >= h * 0.9)
            if full_w and full_h:
                warnings.append("svg_opaque_white_background_rect")
                break
        return w, h, warnings

    try:
        with Image.open(asset_path) as im:
            return im.size[0], im.size[1], warnings
    except Exception as exc:
        return None, None, [f"image_read_error: {exc}"]


def normalize_markdown_for_web(md_body: str) -> tuple[str, list[dict]]:
    """Ensure machine-readable <!-- page:N --> anchors and tighten inline $...$ edge spaces."""
    out_lines: list[str] = []
    katex_warnings: list[dict] = []
    in_fence = False
    prev_line = ""

    for idx, ln in enumerate(md_body.splitlines(), 1):
        if re.match(r"^\s*(`{3,}|~{3,})", ln):
            in_fence = not in_fence
            out_lines.append(ln)
            prev_line = ln
            continue
        if in_fence:
            out_lines.append(ln)
            prev_line = ln
            continue

        # Inject machine-readable <!-- page:N --> above 〔原书/原笔记 p.N〕 if not already present
        m_pm = re.match(r"^\s*〔(?:原笔记|原书)\s*p\.(\d+)〕\s*$", ln)
        if m_pm:
            anchor = f"<!-- page:{m_pm.group(1)} -->"
            if anchor not in prev_line:
                out_lines.append(anchor)

        # Tighten trivial `$ x + 1 $` -> `$x + 1$` outside inline code
        parts = re.split(r"(`+[^`\n]*?`+)", ln)
        for pi in range(0, len(parts), 2):
            seg = parts[pi]
            seg_no_bq = re.sub(r"^(?:\s*>\s*)+", "", seg).strip()
            if "$$" in seg_no_bq and seg_no_bq != "$$":
                katex_warnings.append({"line": idx, "issue": "display_math_not_standalone_line", "excerpt": seg_no_bq[:80]})
            # Normalize single-dollar inline edge spaces safely (skip $$)
            seg = re.sub(
                r"(?<!\$)\$(?!\$)[ \t]+([^$\n]+?)[ \t]*(?<!\\)\$(?!\$)",
                lambda m: f"${m.group(1).strip()}$",
                seg,
            )
            seg = re.sub(
                r"(?<!\$)\$(?!\$)([^$\n]+?)[ \t]+(?<!\\)\$(?!\$)",
                lambda m: f"${m.group(1).strip()}$",
                seg,
            )
            parts[pi] = seg
        fixed = "".join(parts)
        out_lines.append(fixed)
        prev_line = fixed

    return "\n".join(out_lines).strip() + "\n", katex_warnings


def strip_to_plain_text(md_text: str) -> str:
    """Strip Markdown/HTML/LaTeX boilerplate into clean searchable plain text."""
    txt = re.sub(r"```[\s\S]*?```", " ", md_text)
    txt = re.sub(r"<!--[\s\S]*?-->", " ", txt)
    txt = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r" \1 ", txt)
    txt = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", txt)
    txt = re.sub(r"^\s*>\s*\[![A-Za-z]+\]\s*", "", txt, flags=re.M)
    txt = re.sub(r"^\s*#{1,6}\s+", "", txt, flags=re.M)
    txt = re.sub(r"^\s*>\s?", "", txt, flags=re.M)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"[\*`~|]", " ", txt)
    txt = re.sub(r"\$\$?", " ", txt)
    txt = re.sub(r"\s+", " ", txt)
    return txt.strip()


def extract_page_range(text: str) -> list[int] | None:
    pages = [int(m.group(1) or m.group(2)) for m in re.finditer(r"<!--\s*page:(\d+)\s*-->|(?:原笔记|原书)\s*p\.(\d+)", text)]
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


def slice_chapters(md_body: str) -> list[dict]:
    """Slice Markdown cleanly on H1 (`# `) headings outside fenced code blocks."""
    chapters: list[dict] = []
    cur_title: str | None = None
    cur_lines: list[str] = []
    in_fence = False

    for ln in md_body.splitlines():
        if re.match(r"^\s*(`{3,}|~{3,})", ln):
            in_fence = not in_fence
            cur_lines.append(ln)
            continue
        if not in_fence:
            m_h1 = re.match(r"^#\s+(.+)$", ln.strip())
            if m_h1:
                if cur_lines and any(x.strip() for x in cur_lines):
                    chapters.append({"title": cur_title or "前言", "content": "\n".join(cur_lines).strip() + "\n"})
                cur_title = m_h1.group(1).strip()
                cur_lines = [ln]
                continue
        cur_lines.append(ln)

    if cur_lines and any(x.strip() for x in cur_lines):
        chapters.append({"title": cur_title or "正文", "content": "\n".join(cur_lines).strip() + "\n"})
    return chapters


def build_toc_and_sections(chapters: list[dict]) -> tuple[list[dict], list[dict]]:
    """Build nested tree TOC and flat searchable sections across sliced chapters."""
    toc_tree: list[dict] = []
    sections: list[dict] = []
    used_ids: set[str] = set()

    def unique_id(prefix: str, title: str) -> str:
        base = f"{prefix}-{slugify_ascii(title, 'sec')}"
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

        # Split chapter into H2/H3 sections for TOC children and optional search_index.json
        cur_sec_title = ch["title"]
        cur_sec_id = ch_id
        cur_sec_lines: list[str] = []
        in_fence = False

        def flush_sec():
            body = "\n".join(cur_sec_lines).strip()
            if not body:
                return
            plain = strip_to_plain_text(body)
            sections.append({
                "id": cur_sec_id,
                "chapter_id": ch_id,
                "title": cur_sec_title,
                "file": ch_file,
                "page_range": extract_page_range(body) or ch["page_range"],
                "plain_text": plain,
                "has_math": bool(re.search(r"\$[^$\n]+\$|\$\$", body)),
            })

        for ln in ch["content"].splitlines():
            if re.match(r"^\s*(`{3,}|~{3,})", ln):
                in_fence = not in_fence
                cur_sec_lines.append(ln)
                continue
            if not in_fence:
                hm = re.match(r"^(#{2,3})\s+(.+)$", ln.strip())
                if hm:
                    flush_sec()
                    lvl = len(hm.group(1))
                    stitle = hm.group(2).strip()
                    sid = unique_id(f"ch{ch['order']:02d}", stitle)
                    node = {"id": sid, "level": lvl, "title": stitle, "file": ch_file}
                    ch_node["children"].append(node)
                    cur_sec_title = stitle
                    cur_sec_id = sid
                    cur_sec_lines = [ln]
                    continue
            cur_sec_lines.append(ln)
        flush_sec()

    return toc_tree, sections


def main() -> int:
    ap = argparse.ArgumentParser(description="Export framework-agnostic web / knowledge-base Markdown bundle.")
    ap.add_argument("--project", default=None, help="Project root directory (auto-locates 05_最终交付/markdown-with-picture)")
    ap.add_argument("--md", default=None, help="Explicit source Markdown path (overrides --project auto-discovery)")
    ap.add_argument("--slug", default=None, help="Pure ASCII lowercase book slug (e.g. data-structures-notes)")
    ap.add_argument("--outdir", default=None, help="Target output dir (defaults to <project>/07_网页与知识库准备/<slug>)")
    ap.add_argument("--subject", default=None, help="Optional subject category (e.g. 计算机基础)")
    ap.add_argument("--tags", default="", help="Optional comma-separated tags")
    ap.add_argument("--include-search-index", action="store_true", help="Also emit standalone search_index.json with stripped plain_text")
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
            pm = json.loads(pm_path.read_text(encoding="utf-8"))
            book_title = pm.get("book", {}).get("basename")
            source_type = pm.get("book", {}).get("source_type")
            page_count = pm.get("book", {}).get("page_count")
            verified_badge = pm.get("route", {}).get("delivery_cross_verify_badge")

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

    src_img_dir = md_src.parent / "image"
    slug = (args.slug or "").strip().lower()
    if slug:
        if not ASCII_SLUG_RE.match(slug):
            sys.exit(f"[ERROR] --slug must be pure ASCII lowercase letters/digits/hyphens: {slug}")
    else:
        slug = slugify_ascii(book_title, fallback_prefix="book")

    if args.outdir:
        out_root = Path(args.outdir).resolve()
    elif project_root:
        out_root = project_root / "07_网页与知识库准备" / slug
    else:
        out_root = md_src.parent / f"web-ready-{slug}"

    chapters_dir = out_root / "chapters"
    out_img_dir = out_root / "image"
    if chapters_dir.is_dir():
        shutil.rmtree(chapters_dir)
    if out_img_dir.is_dir():
        shutil.rmtree(out_img_dir)
    chapters_dir.mkdir(parents=True, exist_ok=True)
    out_img_dir.mkdir(parents=True, exist_ok=True)

    raw_md = md_src.read_text(encoding="utf-8")
    md_body, katex_warnings = normalize_markdown_for_web(strip_frontmatter(raw_md))

    # Copy & ASCII-normalize all referenced images, rewriting paths in md_body
    used_names: set[str] = set()
    rename_map: dict[str, str] = {}
    assets_meta: list[dict] = []
    svg_dark_warnings: list[dict] = []
    current_page: int | None = None

    # Track caption & original page per image reference
    ref_info: dict[str, dict] = {}
    for ln in md_body.splitlines():
        pm = re.search(r"<!--\s*page:(\d+)\s*-->|(?:原笔记|原书)\s*p\.(\d+)", ln)
        if pm:
            current_page = int(pm.group(1) or pm.group(2))
        for fm in re.finditer(r"!\[([^\]]*)\]\(image/([^)]+)\)", ln):
            cap, fname = fm.group(1).strip(), fm.group(2).strip()
            if fname not in ref_info:
                ref_info[fname] = {"caption": cap, "orig_page": current_page}

    for seq, (orig_fname, info) in enumerate(ref_info.items(), 1):
        src_file = src_img_dir / orig_fname
        if not src_file.is_file():
            continue
        new_name = normalize_asset_filename(orig_fname, used_names, seq)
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

    for old_name, new_name in rename_map.items():
        if old_name != new_name:
            md_body = md_body.replace(f"(image/{old_name})", f"(image/{new_name})")

    # Remove empty image/ dir if document had no figures
    if not assets_meta:
        out_img_dir.rmdir()

    tags = [t.strip() for t in args.tags.split(",") if t.strip()]
    updated_at = now_iso()

    # Write full.md with universal YAML frontmatter
    full_fm = build_frontmatter({
        "slug": slug,
        "title": book_title,
        "subject": args.subject,
        "tags": tags,
        "source_type": source_type,
        "page_count": page_count,
        "verified_badge": verified_badge,
        "updated_at": updated_at,
    })
    (out_root / "full.md").write_text(full_fm + md_body, encoding="utf-8")

    # Slice into chapters/*.md with ../image/ links and prev/next frontmatter
    raw_chapters = slice_chapters(md_body)
    chapters_meta: list[dict] = []
    for idx, ch in enumerate(raw_chapters, 1):
        ch_slug = slugify_ascii(ch["title"], fallback_prefix=f"part-{idx:02d}")
        fname = f"{idx:02d}-{ch_slug}.md"
        ch["id"] = f"ch{idx:02d}-{ch_slug}"
        ch["order"] = idx
        ch["file"] = f"chapters/{fname}"
        ch["page_range"] = extract_page_range(ch["content"])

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
        # Adjust image links from image/... -> ../image/... for chapter files inside chapters/
        ch_body = re.sub(r"(!\[[^\]]*\]\()image/", r"\1../image/", ch["content"])
        (out_root / ch["file"]).write_text(ch_fm + ch_body, encoding="utf-8")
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

    manifest = {
        "schema_version": "1.0",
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
        "stats": {
            "char_count": char_count,
            "math_count": math_count,
            "figure_count": len(assets_meta),
            "chapter_count": len(chapters_meta),
            "estimated_read_min": est_read_min,
        },
        "files": {
            "full_md": "full.md",
            "chapters_dir": "chapters",
            "image_dir": "image" if assets_meta else None,
            "search_index": "search_index.json" if args.include_search_index else None,
        },
        "chapters": chapters_meta,
        "toc": toc_tree,
        "assets": assets_meta,
        "warnings": {
            "katex_boundary_warnings": katex_warnings,
            "svg_dark_mode_warnings": svg_dark_warnings,
        },
    }
    (out_root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.include_search_index:
        (out_root / "search_index.json").write_text(
            json.dumps({"schema_version": "1.0", "book_slug": slug, "sections": sections}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    print(json.dumps({
        "status": "ok",
        "slug": slug,
        "outdir": str(out_root),
        "chapters": len(chapters_meta),
        "assets": len(assets_meta),
        "search_index_generated": bool(args.include_search_index),
        "katex_warnings": len(katex_warnings),
        "svg_dark_mode_warnings": len(svg_dark_warnings),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
