#!/usr/bin/env python3
"""Reusable 5-format deliverable builder (MD+image, self-contained HTML, PDF, DOCX, JSON).

- Embeds vector SVGs cleanly in Markdown/HTML/PDF (with full HTML escaping & MIME support).
- Uses pre-rendered high-DPI PNG counterparts for DOCX, falling back to on-the-fly PyMuPDF
  SVG rasterization if a PNG counterpart is missing so Word/WPS never lose illustrations.
- Converts LaTeX math via Pandoc (--mathml for offline HTML/PDF, native OMML for DOCX).
- Builds accurate monotonic PDF TOC bookmarks and safe DOCX XML styles.
- Runs mechanical QA + 4-tier adaptive DOCX render QA (Word COM -> WPS COM -> LibreOffice -> XML).
"""
from __future__ import annotations

import argparse
import base64
import html
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pymupdf
import pypandoc
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Mm, Pt, RGBColor

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from _common import find_browser, find_libreoffice, now_iso

MIME_MAP = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}

BOOK_CSS = r"""
@page {
  size: A4 portrait;
  margin: 18mm 17mm 20mm 17mm;
  @bottom-center {
    content: counter(page);
    font-size: 9pt;
    color: #64748b;
  }
}
* { box-sizing: border-box; }
body {
  font-family: "Microsoft YaHei", "PingFang SC", "SimSun", sans-serif;
  font-size: 10.5pt;
  line-height: 1.68;
  color: #1e293b;
  background: #ffffff;
  max-width: 820px;
  margin: 0 auto;
  padding: 20px 24px 40px;
}
@media print {
  body { max-width: none; padding: 0; }
}
.cover-banner {
  border-left: 5px solid #1d4ed8;
  background: linear-gradient(135deg, #eff6ff 0%, #f8fafc 100%);
  padding: 18px 22px;
  border-radius: 0 8px 8px 0;
  margin-bottom: 22px;
}
.cover-banner h1 {
  margin: 0 0 6px 0;
  font-size: 20pt;
  color: #0f172a;
  border: none;
  padding: 0;
}
.cover-meta {
  font-size: 9.2pt;
  color: #475569;
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
}
.badge {
  display: inline-block;
  background: #dbeafe;
  color: #1e40af;
  padding: 1px 8px;
  border-radius: 999px;
  font-weight: 600;
  font-size: 8.8pt;
}
h1 {
  font-size: 16pt;
  color: #0f172a;
  border-bottom: 2px solid #1d4ed8;
  padding-bottom: 5px;
  margin: 26px 0 12px;
  break-after: avoid;
}
h2 {
  font-size: 13pt;
  color: #1e3a8a;
  margin: 20px 0 8px;
  padding-left: 8px;
  border-left: 3.5px solid #3b82f6;
  break-after: avoid;
}
h3 {
  font-size: 11.2pt;
  color: #0f172a;
  margin: 14px 0 6px;
  break-after: avoid;
}
p { margin: 6px 0 9px; text-align: justify; }
ul, ol { margin: 5px 0 10px 20px; padding: 0; }
li { margin: 3px 0; }
strong { color: #0f172a; }
code {
  font-family: "Cascadia Code", Consolas, monospace;
  background: #f1f5f9;
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 9.5pt;
  color: #0f172a;
}
blockquote {
  margin: 10px 0;
  padding: 9px 14px;
  background: #fff7ed;
  border-left: 4px solid #ea580c;
  border-radius: 0 6px 6px 0;
  color: #7c2d12;
  font-size: 9.8pt;
}
blockquote p { margin: 2px 0; }
table {
  width: 100%;
  border-collapse: collapse;
  margin: 10px 0 14px;
  font-size: 9.5pt;
  break-inside: avoid;
}
p:has(+ table), h3:has(+ table) { break-after: avoid; }
th, td {
  border: 1px solid #cbd5e1;
  padding: 6px 9px;
  text-align: left;
  vertical-align: middle;
}
th {
  background: #eff6ff;
  color: #1e3a8a;
  font-weight: 700;
}
tr:nth-child(even) td { background: #f8fafc; }
figure, .fig-wrap {
  margin: 12px auto 16px;
  text-align: center;
  break-inside: avoid;
}
figure img, .fig-wrap img, .fig-wrap svg {
  max-width: 98%;
  height: auto;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 6px;
  background: #ffffff;
}
figcaption {
  font-size: 9pt;
  color: #475569;
  margin-top: 5px;
}
.page-mark {
  text-align: right;
  font-size: 8.5pt;
  color: #94a3b8;
  border-bottom: 1px dashed #e2e8f0;
  padding-bottom: 4px;
  margin: 14px 0 18px;
}
math { font-size: 10.5pt; }
"""


def scan_isolated_math_operators(md_text: str) -> list[dict]:
    """Static check for inline $...$ starting with binary/relation operators that trigger StarMath '¿'."""
    warnings = []
    for idx, ln in enumerate(md_text.splitlines(), 1):
        for m in re.finditer(r"(?<!\$)\$([^$\n]+)\$(?!\$)", ln):
            expr = m.group(1).strip()
            if re.match(r"^[=*/<>]|\\(to|rightarrow|Rightarrow|le|ge|approx|ne)\b", expr):
                warnings.append({"line": idx, "expr": f"${expr}$"})
    return warnings


def _snapshot_windows_pids(proc_names: list[str]) -> set[int]:
    if platform.system() != "Windows" or not proc_names:
        return set()
    names_lit = ",".join(f"'{n}'" for n in proc_names)
    cmd = f"Get-Process -Name @({names_lit}) -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id"
    try:
        out = subprocess.check_output(["powershell", "-NoProfile", "-Command", cmd], text=True, timeout=8)
        return {int(x.strip()) for x in out.splitlines() if x.strip().isdigit()}
    except Exception:
        return set()


def _cleanup_new_headless_pids(proc_names: list[str], before_pids: set[int]) -> list[int]:
    """Safely terminate ONLY newly spawned headless COM processes (MainWindowHandle == 0).

    Never touches any pre-existing user Word/WPS process or visible user document window.
    """
    if platform.system() != "Windows" or not proc_names:
        return []
    after_pids = _snapshot_windows_pids(proc_names)
    new_pids = sorted(after_pids - before_pids)
    if not new_pids:
        return []
    killed: list[int] = []
    for pid in new_pids:
        cmd = (
            f"$p = Get-Process -Id {pid} -ErrorAction SilentlyContinue; "
            "if ($p -and [int64]$p.MainWindowHandle -eq 0) { "
            "  Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue; 'KILLED' "
            "}"
        )
        try:
            out = subprocess.check_output(["powershell", "-NoProfile", "-Command", cmd], text=True, timeout=8).strip()
            if out == "KILLED":
                killed.append(pid)
        except Exception:
            continue
    return killed


def _export_docx_via_windows_com(docx_path: Path, out_pdf: Path, prog_id: str, timeout_sec: int = 60) -> tuple[bool, str]:
    """Export DOCX to PDF via Word/WPS COM using environment variables (immune to quotes/$ in paths)."""
    proc_names = ["WINWORD"] if prog_id == "Word.Application" else ["wps", "wpsoffice"]
    before_pids = _snapshot_windows_pids(proc_names)

    ps_script = (
        "$ErrorActionPreference='Stop'; "
        "$app = New-Object -ComObject $env:SDR_PROG_ID; "
        "$app.Visible = $false; "
        "try { $app.DisplayAlerts = 0 } catch {}; "
        "try { "
        "  $doc = $app.Documents.Open($env:SDR_DOCX_PATH, $false, $true); "
        "  $doc.ExportAsFixedFormat($env:SDR_PDF_PATH, 17); "
        "  $doc.Close($false); "
        "} finally { "
        "  try { $app.Quit($false) } catch { try { $app.Quit() } catch {} } "
        "}"
    )
    env = os.environ.copy()
    env["SDR_PROG_ID"] = prog_id
    env["SDR_DOCX_PATH"] = str(docx_path)
    env["SDR_PDF_PATH"] = str(out_pdf)

    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_sec,
            env=env,
        )
        return out_pdf.is_file() and out_pdf.stat().st_size > 0, "ok"
    except subprocess.TimeoutExpired:
        cleaned = _cleanup_new_headless_pids(proc_names, before_pids)
        extra = f" (cleaned headless PIDs: {cleaned})" if cleaned else ""
        return False, f"{prog_id} timed out after {timeout_sec}s{extra}"
    except Exception as e:
        return False, f"{prog_id} unavailable: {e}"


def run_adaptive_docx_render_qa(docx_path: Path, qa_dir: Path) -> dict:
    """4-tier adaptive DOCX render QA: Word COM -> WPS COM -> LibreOffice -> pure XML fallback."""
    qa_dir.mkdir(parents=True, exist_ok=True)
    rendered_pdf = qa_dir / f"{docx_path.stem}.pdf"
    if rendered_pdf.is_file():
        rendered_pdf.unlink()

    attempts = []
    engine_used = None

    # Tier 1 & Tier 2: Windows Microsoft Word COM, then WPS COM
    if platform.system() == "Windows":
        for label, prog_id in [("microsoft-word-com", "Word.Application"), ("wps-com", "KWps.Application"), ("wps-com-alt", "wps.Application")]:
            ok, note = _export_docx_via_windows_com(docx_path, rendered_pdf, prog_id, timeout_sec=60)
            attempts.append({"engine": label, "ok": ok, "note": note})
            if ok:
                engine_used = label
                break

    # Tier 3: LibreOffice Headless (cross-platform)
    if not engine_used:
        lo = find_libreoffice()
        if lo:
            try:
                subprocess.run(
                    [lo, "--headless", "--convert-to", "pdf", "--outdir", str(qa_dir), str(docx_path)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=120,
                )
                if rendered_pdf.is_file() and rendered_pdf.stat().st_size > 0:
                    engine_used = "libreoffice-headless"
                    attempts.append({"engine": engine_used, "ok": True, "note": "ok"})
            except Exception as e:
                attempts.append({"engine": "libreoffice-headless", "ok": False, "note": str(e)})

    # Tier 4: Graceful pure-XML fallback
    if not engine_used:
        return {
            "mode": "xml_static_only",
            "engine": None,
            "note": "未检测到可用的 Word / WPS / LibreOffice 静默渲染接口，已平滑降级为纯 XML 静态全检，建议在常用办公软件中快速翻阅复核。",
            "attempts": attempts,
        }

    with pymupdf.open(str(rendered_pdf)) as doc:
        txt = "\n".join(pg.get_text("text") for pg in doc)
        qmark_pages = [i for i, pg in enumerate(doc, 1) if "¿" in pg.get_text("text")]
        dollar_pages = [i for i, pg in enumerate(doc, 1) if "$" in pg.get_text("text")]
        return {
            "mode": "rendered_pdf_qa",
            "engine": engine_used,
            "pages": doc.page_count,
            "inverted_qmark": txt.count("¿"),
            "inverted_qmark_pages": qmark_pages,
            "literal_dollar": txt.count("$"),
            "literal_dollar_pages": dollar_pages,
        }


def _set_style_east_asia_font(style_obj, font_name: str) -> None:
    """Safely ensure w:rPr and w:rFonts exist before setting w:eastAsia."""
    rPr = style_obj._element.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    rFonts.set(qn("w:eastAsia"), font_name)


def _replace_child_xml(parent, tag_qn: str, new_elem) -> None:
    for old in list(parent.findall(tag_qn)):
        parent.remove(old)
    parent.append(new_elem)


def style_docx(docx_path: Path) -> dict:
    """Apply clean readable typography, deduplicated table XML styles, and inspect OMML QA."""
    doc = Document(str(docx_path))
    for sec in doc.sections:
        sec.page_width = Mm(210)
        sec.page_height = Mm(297)
        sec.top_margin = Mm(20)
        sec.bottom_margin = Mm(20)
        sec.left_margin = Mm(19)
        sec.right_margin = Mm(19)

    normal = doc.styles["Normal"]
    normal.font.name = "宋体"
    normal.font.size = Pt(10.5)
    _set_style_east_asia_font(normal, "宋体")

    for style_name, sz in [("Heading 1", 15), ("Heading 2", 12.5), ("Heading 3", 11)]:
        if style_name in doc.styles:
            st = doc.styles[style_name]
            st.font.name = "黑体"
            st.font.size = Pt(sz)
            st.font.bold = True
            st.font.color.rgb = RGBColor(0x1E, 0x3A, 0x8A)
            _set_style_east_asia_font(st, "黑体")

    # Style all tables cleanly (replace existing tblBorders/shd to avoid duplicate OOXML tags)
    for tbl in doc.tables:
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        tblPr = tbl._tbl.tblPr
        borders = parse_xml(
            f'<w:tblBorders {nsdecls("w")}>'
            '<w:top w:val="single" w:sz="6" w:space="0" w:color="94A3B8"/>'
            '<w:left w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
            '<w:bottom w:val="single" w:sz="6" w:space="0" w:color="94A3B8"/>'
            '<w:right w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
            '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
            '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
            '</w:tblBorders>'
        )
        _replace_child_xml(tblPr, qn("w:tblBorders"), borders)
        for r_idx, row in enumerate(tbl.rows):
            for cell in row.cells:
                if r_idx == 0:
                    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="EFF6FF"/>')
                    _replace_child_xml(cell._tc.get_or_add_tcPr(), qn("w:shd"), shd)
                for p in cell.paragraphs:
                    p.paragraph_format.space_before = Pt(2)
                    p.paragraph_format.space_after = Pt(2)

    # Cap inline image widths to fit cleanly inside A4 margins (~165mm = 6.5in)
    max_w = Inches(6.2)
    for shape in doc.inline_shapes:
        if shape.width > max_w:
            ratio = max_w / shape.width
            shape.width = int(max_w)
            shape.height = int(shape.height * ratio)

    doc.save(str(docx_path))

    # XML QA check on DOCX
    with zipfile.ZipFile(docx_path, "r") as zf:
        xml_bytes = zf.read("word/document.xml")
        media = [n for n in zf.namelist() if n.startswith("word/media/")]
    root = ET.fromstring(xml_bytes)
    ns = {
        "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
        "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    }
    omaths = root.findall(".//m:oMath", ns)
    texts = "".join(t.text or "" for t in root.findall(".//w:t", ns))
    empty_sup = sum(1 for el in root.findall(".//m:sSup/m:e", ns) if len(el) == 0)
    empty_nary = sum(1 for el in root.findall(".//m:nary/m:e", ns) if len(el) == 0)
    empty_mat = sum(1 for el in root.findall(".//m:m/m:mr/m:e", ns) if len(el) == 0)
    return {
        "omml_count": len(omaths),
        "tables": len(doc.tables),
        "media_files": len(media),
        "literal_dollar": texts.count("$"),
        "literal_frac": texts.count(r"\frac"),
        "empty_omml_slots": empty_sup + empty_nary + empty_mat,
    }


def rasterize_svg_to_png(svg_path: Path, out_png: Path, dpi: int = 220) -> bool:
    """Fallback SVG -> high-DPI PNG conversion via PyMuPDF when pre-rendered PNG is missing."""
    try:
        with pymupdf.open(str(svg_path)) as sdoc:
            if sdoc.page_count < 1:
                return False
            pix = sdoc[0].get_pixmap(dpi=dpi, alpha=False)
            pix.save(str(out_png))
        return out_png.is_file() and out_png.stat().st_size > 0
    except Exception:
        return False


def inline_images_in_html(html_text: str, image_dir: Path) -> tuple[str, int]:
    """Embed image/xxx.* as base64 data URIs for 100% self-contained HTML."""
    embedded = 0

    def repl(m):
        nonlocal embedded
        src = m.group(1)
        fname = Path(src).name
        fpath = image_dir / fname
        if not fpath.is_file():
            return m.group(0)
        embedded += 1
        mime = MIME_MAP.get(fpath.suffix.lower(), "application/octet-stream")
        b64 = base64.b64encode(fpath.read_bytes()).decode("ascii")
        return f'src="data:{mime};base64,{b64}"'

    out = re.sub(r'src="(image/[^"]+)"', repl, html_text)
    return out, embedded


def build_monotonic_toc(md_text: str, page_texts_raw: list[str]) -> list[list]:
    """Build PDF bookmarks with cached normalized page text and a monotonic page cursor.

    Prevents repeated headings (e.g., multiple '本章小结' / '习题') from all pointing
    back to page 1, and avoids re-extracting PDF text per heading.
    """
    norm_pages = [re.sub(r"\s+", "", txt) for txt in page_texts_raw]
    toc: list[list] = []
    last_idx = 0

    for ln in md_text.splitlines():
        hm = re.match(r"^(#{1,3})\s+(.+)$", ln.strip())
        if not hm:
            continue
        lvl, title = len(hm.group(1)), hm.group(2).strip()
        clean_t = re.sub(r"[`*]", "", title)
        needle_full = re.sub(r"\s+", "", clean_t)
        needles = [needle_full[:18], needle_full[:10]] if len(needle_full) > 10 else [needle_full]

        matched_idx = None
        # Search forward from last matched page first (monotonic order)
        for needle in needles:
            if not needle:
                continue
            for idx in range(last_idx, len(norm_pages)):
                if needle in norm_pages[idx]:
                    matched_idx = idx
                    break
            if matched_idx is not None:
                break

        # Fallback: search earlier pages only if not found forward
        if matched_idx is None:
            for needle in needles:
                if not needle:
                    continue
                for idx in range(0, last_idx):
                    if needle in norm_pages[idx]:
                        matched_idx = idx
                        break
                if matched_idx is not None:
                    break

        if matched_idx is not None:
            found_p = matched_idx + 1
            if matched_idx >= last_idx:
                last_idx = matched_idx
        else:
            found_p = last_idx + 1

        toc.append([lvl, clean_t, found_p])

    if not toc:
        return []

    # Normalize hierarchy so item 0 is level 1 and depth never jumps > +1
    norm_toc = []
    prev_lvl = 0
    for lvl, title_str, pno in toc:
        nl = 1 if prev_lvl == 0 else max(1, min(lvl, prev_lvl + 1))
        norm_toc.append([nl, title_str, pno])
        prev_lvl = nl
    return norm_toc


def parse_structured_json(md_text: str, book_title: str, meta: dict) -> dict:
    headings = []
    page_markers = []
    figures = []
    for ln in md_text.splitlines():
        hm = re.match(r"^(#{1,4})\s+(.+)$", ln.strip())
        if hm:
            headings.append({"level": len(hm.group(1)), "title": hm.group(2).strip()})
        pm = re.search(r"(?:原笔记|原书)\s*p\.(\d+)", ln)
        if pm:
            page_markers.append(int(pm.group(1)))
        fm = re.search(r"!\[([^\]]*)\]\((image/[^)]+)\)", ln)
        if fm:
            figures.append({"caption": fm.group(1), "path_rel": fm.group(2)})
    return {
        "schema_version": "2.0",
        "book_title": book_title,
        "generated_at": now_iso(),
        "meta": meta,
        "page_markers": page_markers,
        "headings": headings,
        "figures": figures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build 5 deliverables from curated Markdown.")
    parser.add_argument("--md", required=True, help="Curated Markdown source file")
    parser.add_argument("--svg-dir", required=True, help="Directory of vector SVGs")
    parser.add_argument("--svg-png-dir", required=True, help="Directory of 2x PNG renders for DOCX")
    parser.add_argument("--outdir", required=True, help="Output directory (e.g. 02_样页审阅 or 05_最终交付)")
    parser.add_argument("--book", required=True, help="Book/project basename")
    parser.add_argument("--subtitle", default="重排样页审阅版", help="Banner subtitle")
    parser.add_argument("--badge", default="已通过异源校验", help="Verification badge text")
    parser.add_argument("--render-previews", action="store_true", help="Render PDF preview PNGs to outdir/preview/")
    parser.add_argument("--docx-render-qa", action="store_true", help="Run 4-tier adaptive DOCX render QA (Word -> WPS -> LibreOffice -> XML fallback)")
    parser.add_argument("--docx-qa-dir", default=None, help="Directory for adaptive DOCX render QA output (defaults to outdir/../01_工程/byproducts/docx_render_qa)")
    args = parser.parse_args()

    md_src = Path(args.md).resolve()
    svg_dir = Path(args.svg_dir).resolve()
    svg_png_dir = Path(args.svg_png_dir).resolve()
    outdir = Path(args.outdir).resolve()
    book = args.book

    md_pkg_dir = outdir / "markdown-with-picture"
    img_out_dir = md_pkg_dir / "image"
    img_out_dir.mkdir(parents=True, exist_ok=True)

    md_text = md_src.read_text(encoding="utf-8")

    # Copy referenced SVGs/images into markdown-with-picture/image/
    refs = sorted(set(re.findall(r"!\[[^\]]*\]\(image/([^)]+)\)", md_text)))
    missing_imgs = []
    for rname in refs:
        cand_svg = svg_dir / rname
        cand_png = svg_png_dir / rname
        if cand_svg.is_file():
            shutil.copy2(cand_svg, img_out_dir / rname)
        elif cand_png.is_file():
            shutil.copy2(cand_png, img_out_dir / rname)
        else:
            missing_imgs.append(rname)

    md_out = md_pkg_dir / f"{book}.md"
    md_out.write_text(md_text, encoding="utf-8")

    # 1. HTML via Pandoc --mathml (with proper HTML escaping for metadata)
    body_html = pypandoc.convert_text(
        md_text,
        to="html5",
        format="markdown+tex_math_dollars+pipe_tables+raw_html",
        extra_args=["--mathml"],
    )
    body_html = re.sub(
        r"<p>(〔(?:原笔记|原书)\s*p\.\d+〕)</p>",
        r'<div class="page-mark">\1</div>',
        body_html,
    )
    body_html, embedded_count = inline_images_in_html(body_html, img_out_dir)

    safe_book = html.escape(book)
    safe_subtitle = html.escape(args.subtitle)
    safe_badge = html.escape(args.badge)

    full_html = (
        f'<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="UTF-8" />\n'
        f'<title>{safe_book}</title>\n<style>{BOOK_CSS}</style>\n</head>\n<body>\n'
        f'<div class="cover-banner"><h1>{safe_book}</h1>'
        f'<div class="cover-meta"><span>{safe_subtitle}</span>'
        f'<span class="badge">{safe_badge}</span>'
        f'<span>生成时间：{now_iso()}</span></div></div>\n'
        f'{body_html}\n</body>\n</html>\n'
    )
    html_out = outdir / f"{book}.html"
    html_out.write_text(full_html, encoding="utf-8")

    # 2. PDF via headless Edge/Chrome (with timeout and stderr reporting on failure)
    pdf_out = outdir / f"{book}.pdf"
    browser = find_browser()
    if not browser:
        raise SystemExit("[ERROR] Neither Edge nor Chrome/Chromium found for PDF rendering.")
    try:
        res = subprocess.run(
            [
                browser, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                f"--print-to-pdf={pdf_out}", html_out.as_uri(),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=180,
        )
    except subprocess.TimeoutExpired:
        raise SystemExit("[ERROR] Headless browser timed out after 180s while printing PDF.")
    if res.returncode != 0 or not pdf_out.is_file():
        err_snip = (res.stderr or "").strip()[:400]
        raise SystemExit(f"[ERROR] Headless browser failed (exit={res.returncode}): {err_snip}")

    # Add monotonic bookmarks (TOC) to PDF and inspect page count / literal $ / ¿
    with pymupdf.open(str(pdf_out)) as pdf_doc:
        pdf_pages = pdf_doc.page_count
        page_texts_raw = [pg.get_text("text") for pg in pdf_doc]
        pdf_text = "\n".join(page_texts_raw)
        toc = build_monotonic_toc(md_text, page_texts_raw)
        if toc:
            pdf_doc.set_toc(toc)
            tmp_pdf = outdir / f"_{book}.tmp.pdf"
            pdf_doc.save(str(tmp_pdf), deflate=True)
        else:
            tmp_pdf = None

        if args.render_previews:
            prev_dir = outdir / "preview"
            prev_dir.mkdir(parents=True, exist_ok=True)
            prev_list = []
            for pi, pg in enumerate(pdf_doc, 1):
                pix = pg.get_pixmap(dpi=150)
                pname = f"pdf_p{pi:03d}.png"
                pix.save(str(prev_dir / pname))
                prev_list.append({"page": pi, "file": pname, "width": pix.width, "height": pix.height})
            (prev_dir / "预览清单.json").write_text(
                json.dumps({"generated_at": now_iso(), "pages": prev_list}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

    if tmp_pdf and tmp_pdf.is_file():
        try:
            tmp_pdf.replace(pdf_out)
        except PermissionError:
            raise SystemExit(
                f"[ERROR] Cannot overwrite {pdf_out} because it is currently open in a PDF viewer. "
                "Please close the PDF viewer and re-run."
            )

    # 3. DOCX via Pandoc (swap .svg -> .png from svg_png_dir, with PyMuPDF fallback if PNG missing)
    docx_work_dir = outdir / "_docx_tmp"
    docx_img_dir = docx_work_dir / "image"
    docx_img_dir.mkdir(parents=True, exist_ok=True)
    docx_md = md_text
    docx_auto_rasterized: list[str] = []
    docx_missing_imgs: list[str] = []

    for rname in refs:
        if rname.lower().endswith(".svg"):
            png_name = Path(rname).stem + ".png"
            src_png = svg_png_dir / png_name
            dst_png = docx_img_dir / png_name
            if src_png.is_file():
                shutil.copy2(src_png, dst_png)
                docx_md = docx_md.replace(f"image/{rname}", f"image/{png_name}")
            elif (img_out_dir / rname).is_file() and rasterize_svg_to_png(img_out_dir / rname, dst_png):
                docx_md = docx_md.replace(f"image/{rname}", f"image/{png_name}")
                docx_auto_rasterized.append(rname)
            else:
                docx_missing_imgs.append(rname)
        else:
            src_p = img_out_dir / rname
            if src_p.is_file():
                shutil.copy2(src_p, docx_img_dir / rname)
            else:
                docx_missing_imgs.append(rname)

    docx_out = outdir / f"{book}.docx"
    pypandoc.convert_text(
        docx_md,
        to="docx",
        format="markdown+tex_math_dollars+pipe_tables",
        outputfile=str(docx_out),
        extra_args=[f"--resource-path={docx_work_dir}"],
    )
    shutil.rmtree(docx_work_dir, ignore_errors=True)
    docx_qa = style_docx(docx_out)
    docx_qa["auto_rasterized_svgs"] = docx_auto_rasterized
    docx_qa["missing_images"] = docx_missing_imgs
    isolated_math = scan_isolated_math_operators(md_text)
    if args.docx_render_qa:
        qa_dir = Path(args.docx_qa_dir).resolve() if args.docx_qa_dir else (outdir.parent / "01_工程" / "byproducts" / "docx_render_qa")
        docx_qa["render_qa"] = run_adaptive_docx_render_qa(docx_out, qa_dir)

    # 4. Structured JSON
    json_out = outdir / f"{book}.json"
    struct = parse_structured_json(md_text, book, {"subtitle": args.subtitle, "badge": args.badge})
    json_out.write_text(json.dumps(struct, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 5. QA summary
    rqa = docx_qa.get("render_qa", {})
    render_ok = True if rqa.get("mode") != "rendered_pdf_qa" else (rqa.get("inverted_qmark", 0) == 0 and rqa.get("literal_dollar", 0) == 0)
    qa = {
        "schema_version": "2.1",
        "generated_at": now_iso(),
        "status": (
            "pass"
            if not missing_imgs
            and not docx_missing_imgs
            and not isolated_math
            and docx_qa["literal_dollar"] == 0
            and docx_qa["literal_frac"] == 0
            and docx_qa["empty_omml_slots"] == 0
            and render_ok
            else "warn"
        ),
        "markdown": {
            "missing_images": missing_imgs,
            "figures": len(refs),
            "isolated_math_operator_warnings": isolated_math,
            "bytes": md_out.stat().st_size,
        },
        "html": {
            "embedded_images": embedded_count,
            "bytes": html_out.stat().st_size,
            "external_http_refs": len([u for u in re.findall(r'https?://[^\s"\'<>]+', full_html) if not u.startswith("http://www.w3.org/")]),
        },
        "pdf": {
            "pages": pdf_pages,
            "bookmarks": len(toc),
            "literal_dollar": pdf_text.count("$"),
            "inverted_qmark": pdf_text.count("¿"),
            "bytes": pdf_out.stat().st_size,
        },
        "docx": {**docx_qa, "bytes": docx_out.stat().st_size},
        "json": {"headings": len(struct["headings"]), "figures": len(struct["figures"]), "bytes": json_out.stat().st_size},
    }
    print(json.dumps(qa, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
