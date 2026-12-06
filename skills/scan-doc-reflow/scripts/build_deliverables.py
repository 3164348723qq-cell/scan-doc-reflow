#!/usr/bin/env python3
"""Reusable 5-format deliverable builder (MD+image, self-contained HTML, PDF, DOCX, JSON).

- Embeds vector SVGs cleanly in Markdown/HTML/PDF.
- Uses pre-rendered high-DPI PNG counterparts for DOCX so Word and WPS display diagrams crisply.
- Converts LaTeX math via Pandoc (--mathml for offline HTML/PDF, native OMML for DOCX).
- Runs mechanical QA (literal $, literal \\frac, OMML count, missing images, PDF/DOCX render checks).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET
import zipfile

import pymupdf
import pypandoc
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Mm, Pt, RGBColor

BROWSER_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]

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


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for ch in iter(lambda: f.read(1 << 20), b""):
            h.update(ch)
    return h.hexdigest()


def find_browser() -> str:
    for p in BROWSER_CANDIDATES:
        if Path(p).is_file():
            return p
    for cmd in ("msedge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        hit = shutil.which(cmd)
        if hit:
            return hit
    raise FileNotFoundError("Neither Edge nor Chrome/Chromium found for PDF rendering.")


def scan_isolated_math_operators(md_text: str) -> list[dict]:
    """Static check for inline $...$ starting with binary/relation operators that trigger StarMath '¿'."""
    warnings = []
    for idx, ln in enumerate(md_text.splitlines(), 1):
        for m in re.finditer(r"(?<!\$)\$([^$\n]+)\$(?!\$)", ln):
            expr = m.group(1).strip()
            if re.match(r"^[=*/<>]|\\(to|rightarrow|Rightarrow|le|ge|approx|ne)\b", expr):
                warnings.append({"line": idx, "expr": f"${expr}$"})
    return warnings


def find_libreoffice() -> str | None:
    for cmd in ("soffice.com", "soffice", "libreoffice"):
        hit = shutil.which(cmd)
        if hit:
            return hit
    candidates = [
        Path.home() / "AppData" / "Local" / "Programs" / "LibreOffice" / "program" / "soffice.com",
        Path(r"C:\Program Files\LibreOffice\program\soffice.com"),
        Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.com"),
        Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
    ]
    for p in candidates:
        if p.is_file():
            return str(p)
    return None


def _export_docx_via_windows_com(docx_path: Path, out_pdf: Path, prog_id: str, timeout_sec: int = 60) -> tuple[bool, str]:
    ps_script = (
        "$ErrorActionPreference='Stop'; "
        f"$app = New-Object -ComObject '{prog_id}'; "
        "$app.Visible = $false; "
        "try { $app.DisplayAlerts = 0 } catch {}; "
        "try { "
        f"  $doc = $app.Documents.Open('{str(docx_path)}', $false, $true); "
        f"  $doc.ExportAsFixedFormat('{str(out_pdf)}', 17); "
        "  $doc.Close($false); "
        "} finally { "
        "  try { $app.Quit($false) } catch { try { $app.Quit() } catch {} } "
        "}"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_sec,
        )
        return out_pdf.is_file() and out_pdf.stat().st_size > 0, "ok"
    except subprocess.TimeoutExpired:
        return False, f"{prog_id} timed out after {timeout_sec}s"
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


def style_docx(docx_path: Path) -> dict:
    """Apply clean readable typography, table borders/shading, and inspect OMML QA."""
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
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

    for style_name, sz in [("Heading 1", 15), ("Heading 2", 12.5), ("Heading 3", 11)]:
        if style_name in doc.styles:
            st = doc.styles[style_name]
            st.font.name = "黑体"
            st.font.size = Pt(sz)
            st.font.bold = True
            st.font.color.rgb = RGBColor(0x1E, 0x3A, 0x8A)
            st._element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")

    # Style all tables with crisp borders and shaded header row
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
        tblPr.append(borders)
        for r_idx, row in enumerate(tbl.rows):
            for cell in row.cells:
                if r_idx == 0:
                    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="EFF6FF"/>')
                    cell._tc.get_or_add_tcPr().append(shd)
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


def inline_images_in_html(html_text: str, image_dir: Path) -> tuple[str, int]:
    """Embed image/xxx.svg (inline SVG) or PNG (base64) for 100% self-contained HTML."""
    embedded = 0

    def repl(m):
        nonlocal embedded
        src = m.group(1)
        fname = Path(src).name
        fpath = image_dir / fname
        if not fpath.is_file():
            return m.group(0)
        embedded += 1
        if fpath.suffix.lower() == ".svg":
            b64 = base64.b64encode(fpath.read_bytes()).decode("ascii")
            return f'src="data:image/svg+xml;base64,{b64}"'
        mime = "image/png" if fpath.suffix.lower() == ".png" else "image/jpeg"
        b64 = base64.b64encode(fpath.read_bytes()).decode("ascii")
        return f'src="data:{mime};base64,{b64}"'

    out = re.sub(r'src="(image/[^"]+)"', repl, html_text)
    return out, embedded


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

    # Copy referenced SVGs into markdown-with-picture/image/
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

    # 1. HTML via Pandoc --mathml
    body_html = pypandoc.convert_text(
        md_text,
        to="html5",
        format="markdown+tex_math_dollars+pipe_tables+raw_html",
        extra_args=["--mathml"],
    )
    # Enhance page marker paragraphs cleanly
    body_html = re.sub(
        r"<p>(〔(?:原笔记|原书)\s*p\.\d+〕)</p>",
        r'<div class="page-mark">\1</div>',
        body_html,
    )
    body_html, embedded_count = inline_images_in_html(body_html, img_out_dir)

    full_html = (
        f'<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="UTF-8" />\n'
        f'<title>{book}</title>\n<style>{BOOK_CSS}</style>\n</head>\n<body>\n'
        f'<div class="cover-banner"><h1>{book}</h1>'
        f'<div class="cover-meta"><span>{args.subtitle}</span>'
        f'<span class="badge">{args.badge}</span>'
        f'<span>生成时间：{now_iso()}</span></div></div>\n'
        f'{body_html}\n</body>\n</html>\n'
    )
    html_out = outdir / f"{book}.html"
    html_out.write_text(full_html, encoding="utf-8")

    # 2. PDF via headless Edge
    pdf_out = outdir / f"{book}.pdf"
    browser = find_browser()
    subprocess.run([
        browser, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
        f"--print-to-pdf={pdf_out}", html_out.as_uri()
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # Add bookmarks (TOC) to PDF and inspect page count / literal $ / ¿
    with pymupdf.open(str(pdf_out)) as pdf_doc:
        pdf_pages = pdf_doc.page_count
        pdf_text = "\n".join(pg.get_text("text") for pg in pdf_doc)
        # Build TOC by locating heading texts on PDF pages
        toc = []
        for ln in md_text.splitlines():
            hm = re.match(r"^(#{1,3})\s+(.+)$", ln.strip())
            if not hm:
                continue
            lvl, title = len(hm.group(1)), hm.group(2).strip()
            clean_t = re.sub(r"[`*]", "", title)
            found_p = 1
            for pi, pg in enumerate(pdf_doc, 1):
                if clean_t[:12] in pg.get_text("text"):
                    found_p = pi
                    break
            toc.append([lvl, clean_t, found_p])
        if toc:
            # Normalize hierarchy so item 0 is always level 1 and never jumps > +1
            norm_toc = []
            prev_lvl = 0
            for lvl, title_str, pno in toc:
                if prev_lvl == 0:
                    nl = 1
                else:
                    nl = min(lvl, prev_lvl + 1)
                    nl = max(1, nl)
                norm_toc.append([nl, title_str, pno])
                prev_lvl = nl
            toc = norm_toc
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

    # 3. DOCX via Pandoc (swap .svg -> .png from svg_png_dir so Word & WPS render crisply)
    docx_work_dir = outdir / "_docx_tmp"
    docx_img_dir = docx_work_dir / "image"
    docx_img_dir.mkdir(parents=True, exist_ok=True)
    docx_md = md_text
    for rname in refs:
        if rname.endswith(".svg"):
            png_name = Path(rname).stem + ".png"
            src_png = svg_png_dir / png_name
            if src_png.is_file():
                shutil.copy2(src_png, docx_img_dir / png_name)
                docx_md = docx_md.replace(f"image/{rname}", f"image/{png_name}")
        else:
            src_p = img_out_dir / rname
            if src_p.is_file():
                shutil.copy2(src_p, docx_img_dir / rname)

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
        "status": "pass" if not missing_imgs and not isolated_math and docx_qa["literal_dollar"] == 0 and docx_qa["literal_frac"] == 0 and docx_qa["empty_omml_slots"] == 0 and render_ok else "warn",
        "markdown": {"missing_images": missing_imgs, "figures": len(refs), "isolated_math_operator_warnings": isolated_math, "bytes": md_out.stat().st_size},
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
