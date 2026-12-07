#!/usr/bin/env python3
"""Reusable 4-format deliverable builder (PDF, DOCX, JSON, Markdown+image).

Markdown (`markdown-with-picture/<book>.md`) is the Single Source of Truth.
The HTML generated for headless Chromium PDF printing is strictly an intermediate
compile artifact written to `01_工程/byproducts/print_stage.html` (never shipped
inside `05_最终交付/` or `02_样页审阅/`).

Key capabilities:
- Supports external `--print-css` template override (one-way build from Markdown + CSS).
- Protects fill-in-the-blank underscores (full-width `＿＿＿＿` and accidental `____`)
  from Markdown bold/emphasis mangling, rendering crisp solid blank lines in PDF and
  continuous underscores in DOCX.
- Renders GitHub/Obsidian semantic callouts (`> [!definition]`, `[!theorem]`,
  `[!example]`, `[!solution]`, `[!warning]`, `[!note]`, `[!tip]`) cleanly as Chinese
  titled cards in PDF and clean Chinese-labeled blockquotes in DOCX without altering
  the source Markdown.
- Converts LaTeX math via Pandoc (`--mathml` for PDF, native OMML for DOCX).
- Builds accurate monotonic PDF TOC bookmarks and deduplicated DOCX XML styles.
- Runs static QA (KaTeX math boundaries, isolated operators, fill-blank advisories,
  ASCII image check, DOCX XML checks) + 4-tier adaptive DOCX render QA.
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

CALLOUT_META = {
    "definition": ("定义", "callout-definition"),
    "theorem": ("定理 / 核心结论", "callout-theorem"),
    "example": ("例题", "callout-example"),
    "solution": ("解答", "callout-solution"),
    "warning": ("易错辨析", "callout-warning"),
    "note": ("说明", "callout-note"),
    "tip": ("提示", "callout-tip"),
}

ASCII_IMAGE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
PROTECTED_SPAN_RE = re.compile(
    r"(`+[^`\n]*?`+|\$\$[^$\n]+\$\$|(?<!\$)\$[^$\n]+?\$(?!\$)|!?\[[^\]]*\]\([^)]+\)|<[^>]+>)"
)

DEFAULT_PRINT_CSS = r"""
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
  background: #f8fafc;
  border-left: 4px solid #64748b;
  border-radius: 0 6px 6px 0;
  color: #334155;
  font-size: 9.8pt;
}
blockquote p { margin: 2px 0; }
.callout {
  margin: 11px 0 14px;
  padding: 10px 14px;
  border-left: 4px solid #3b82f6;
  border-radius: 0 6px 6px 0;
  background: #f8fafc;
  font-size: 9.9pt;
  break-inside: avoid;
}
.callout p { margin: 3px 0; }
.callout-definition { background: #eff6ff; border-left-color: #2563eb; }
.callout-theorem { background: #eef2ff; border-left-color: #4f46e5; }
.callout-example { background: #fffbeb; border-left-color: #d97706; }
.callout-solution { background: #f0fdf4; border-left-color: #16a34a; }
.callout-warning { background: #fff7ed; border-left-color: #ea580c; }
.callout-note { background: #f8fafc; border-left-color: #64748b; }
.callout-tip { background: #ecfeff; border-left-color: #0891b2; }
.fill-blank {
  display: inline-block;
  border-bottom: 1.15px solid #0f172a;
  height: 0.95em;
  vertical-align: -0.14em;
  margin: 0 2px;
}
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


def strip_yaml_frontmatter(md_text: str) -> str:
    """Return Markdown body without leading YAML frontmatter block."""
    if not md_text.startswith("---"):
        return md_text
    lines = md_text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return md_text
    for idx in range(1, len(lines)):
        if lines[idx].strip() in ("---", "..."):
            return "".join(lines[idx + 1 :])
    return md_text


def _transform_outside_code_and_math(md_text: str, prose_fn) -> str:
    """Apply prose_fn strictly outside fenced code blocks, inline code, math, links, and HTML tags."""
    out_lines: list[str] = []
    in_fence = False
    fence_char = ""
    for ln in md_text.splitlines():
        stripped = ln.strip()
        m_fence = re.match(r"^(`{3,}|~{3,})", stripped)
        if m_fence:
            ch = m_fence.group(1)[0]
            if not in_fence:
                in_fence, fence_char = True, ch
            elif ch == fence_char:
                in_fence, fence_char = False, ""
            out_lines.append(ln)
            continue
        if in_fence or re.match(r"^\s*[-*_]{3,}\s*$", ln):
            out_lines.append(ln)
            continue

        parts = PROTECTED_SPAN_RE.split(ln)
        for i in range(0, len(parts), 2):
            if parts[i]:
                parts[i] = prose_fn(parts[i])
        out_lines.append("".join(parts))
    return "\n".join(out_lines) + ("\n" if md_text.endswith("\n") else "")


def protect_fill_blanks_for_html(md_text: str) -> str:
    """Render fill-in-the-blank underscores (full-width `＿＿+` or ASCII `___+`) as solid print lines."""
    blank_re = re.compile(r"(＿{2,}|(?:\\_){3,}|(?<![A-Za-z0-9_])_{3,}(?![A-Za-z0-9_]))")

    def repl(m: re.Match) -> str:
        tok = m.group(1)
        if tok.startswith("＿"):
            em = round(max(2.2, min(14.0, len(tok) * 0.92)), 2)
        elif tok.startswith(r"\_"):
            em = round(max(2.2, min(14.0, (len(tok) // 2) * 0.55)), 2)
        else:
            em = round(max(2.2, min(14.0, len(tok) * 0.55)), 2)
        return f'<span class="fill-blank" style="min-width:{em}em" aria-label="填空横线">&#8203;</span>'

    return _transform_outside_code_and_math(md_text, lambda seg: blank_re.sub(repl, seg))


def protect_fill_blanks_for_docx(md_text: str) -> str:
    """Protect accidental unescaped prose `___+` from Pandoc emphasis mangling in DOCX.

    Full-width `＿＿＿＿` (recommended standard) passes straight through untouched and renders
    cleanly in Word/WPS; accidental unescaped ASCII `___+` is converted to proportional
    full-width `＿` so two blanks on the same line never turn intervening text bold.
    """
    ascii_blank_re = re.compile(r"(?<![\\A-Za-z0-9_])(_{3,})(?![A-Za-z0-9_])")

    def repl(m: re.Match) -> str:
        cnt = max(3, (len(m.group(1)) + 1) // 2)
        return "＿" * cnt

    return _transform_outside_code_and_math(md_text, lambda seg: ascii_blank_re.sub(repl, seg))


def preprocess_callouts(md_text: str, target: str) -> str:
    """Convert GitHub/Obsidian `> [!type]` callouts into clean Chinese print cards (HTML) or
    clean Chinese-labeled blockquotes (DOCX) in memory, without modifying the source Markdown.
    """
    lines = md_text.splitlines()
    out: list[str] = []
    i = 0
    n = len(lines)
    callout_head_re = re.compile(r"^>\s*\[!([A-Za-z]+)\](?:[ \t]+(.*))?$")

    while i < n:
        m = callout_head_re.match(lines[i])
        if m and m.group(1).lower() in CALLOUT_META:
            key = m.group(1).lower()
            label_cn, css_cls = CALLOUT_META[key]
            custom_title = (m.group(2) or "").strip()
            heading = f"**【{label_cn}】{custom_title}**" if custom_title else f"**【{label_cn}】**"

            block_body: list[str] = []
            i += 1
            while i < n and lines[i].startswith(">"):
                inner = lines[i][1:]
                if inner.startswith(" "):
                    inner = inner[1:]
                block_body.append(inner)
                i += 1

            if target == "html":
                out.append(f"::: {{.callout .{css_cls}}}")
                out.append(heading)
                if block_body and block_body[0].strip():
                    out.append("")
                out.extend(block_body)
                out.append(":::")
                out.append("")
            else:
                out.append(f"> {heading}")
                if block_body and block_body[0].strip():
                    out.append(">")
                for b_ln in block_body:
                    out.append(f"> {b_ln}" if b_ln.strip() else ">")
                out.append("")
            continue

        out.append(lines[i])
        i += 1

    return "\n".join(out) + ("\n" if md_text.endswith("\n") else "")


def scan_isolated_math_operators(md_text: str) -> list[dict]:
    """Static check for inline $...$ starting with binary/relation operators that trigger StarMath '¿'."""
    warnings = []
    in_fence = False
    for idx, ln in enumerate(md_text.splitlines(), 1):
        if re.match(r"^\s*(`{3,}|~{3,})", ln):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for m in re.finditer(r"(?<!\$)\$([^$\n]+)\$(?!\$)", ln):
            expr = m.group(1).strip()
            if re.match(r"^[=*/<>]|\\(to|rightarrow|Rightarrow|le|ge|approx|ne)\b", expr):
                warnings.append({"line": idx, "expr": f"${expr}$"})
    return warnings


def scan_katex_math_boundaries(md_text: str) -> list[dict]:
    """Check strict KaTeX / remark-math boundaries:
    1) No inner spaces right inside `$ ... $`;
    2) Display math `$$` delimiters should stand on their own lines.
    """
    warnings: list[dict] = []
    in_fence = False
    for idx, ln in enumerate(md_text.splitlines(), 1):
        if re.match(r"^\s*(`{3,}|~{3,})", ln):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        # Strip inline code and leading blockquote markers before checking math boundaries
        no_code = re.sub(r"`[^`\n]*`", "", ln)
        stripped = re.sub(r"^(?:\s*>\s*)+", "", no_code).strip()
        if "$$" in stripped and stripped != "$$":
            warnings.append({"line": idx, "issue": "display_math_not_standalone_line", "excerpt": stripped[:80]})
        no_disp = no_code.replace("$$", "")
        for m in re.finditer(r"(?<!\\)\$([^$\n]+?)(?<!\\)\$", no_disp):
            raw_inner = m.group(1)
            if raw_inner.startswith(" ") or raw_inner.endswith(" "):
                warnings.append({"line": idx, "issue": "inline_math_edge_space", "expr": f"${raw_inner}$"})
    return warnings


def scan_fill_blank_risks(md_text: str) -> list[dict]:
    """Advisory scan for lines that look like fill-in-the-blank items missing blank underscores."""
    advisories: list[dict] = []
    in_fence = False
    blank_present_re = re.compile(r"＿{2,}|_{3,}|（\s{2,}）|\(\s{2,}\)")
    for idx, ln in enumerate(md_text.splitlines(), 1):
        if re.match(r"^\s*(`{3,}|~{3,})", ln):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        s = ln.strip()
        if not s or s.startswith("#") or s.startswith("|") or s.startswith("!"):
            continue
        if blank_present_re.search(s):
            continue
        if re.search(r"[，、]\s*[。？！]$", s) or ("填空" in s and re.search(r"[，、：:]\s*$", s)):
            advisories.append({"line": idx, "issue": "possible_missing_fill_blank", "excerpt": s[:80]})
    return advisories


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

    if platform.system() == "Windows":
        for label, prog_id in [("microsoft-word-com", "Word.Application"), ("wps-com", "KWps.Application"), ("wps-com-alt", "wps.Application")]:
            ok, note = _export_docx_via_windows_com(docx_path, rendered_pdf, prog_id, timeout_sec=60)
            attempts.append({"engine": label, "ok": ok, "note": note})
            if ok:
                engine_used = label
                break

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

    max_w = Inches(6.2)
    for shape in doc.inline_shapes:
        if shape.width > max_w:
            ratio = max_w / shape.width
            shape.width = int(max_w)
            shape.height = int(shape.height * ratio)

    doc.save(str(docx_path))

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
        "raw_callout_tags": len(re.findall(r"\[!(?:definition|theorem|example|solution|warning|note|tip)\]", texts, flags=re.I)),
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
    """Embed image/xxx.* as base64 data URIs for self-contained print-stage HTML."""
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


def build_monotonic_toc(md_body: str, page_texts_raw: list[str]) -> list[list]:
    """Build PDF bookmarks with cached normalized page text and a monotonic page cursor."""
    norm_pages = [re.sub(r"\s+", "", txt) for txt in page_texts_raw]
    toc: list[list] = []
    last_idx = 0
    in_fence = False

    for ln in md_body.splitlines():
        if re.match(r"^\s*(`{3,}|~{3,})", ln):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        hm = re.match(r"^(#{1,3})\s+(.+)$", ln.strip())
        if not hm:
            continue
        lvl, title = len(hm.group(1)), hm.group(2).strip()
        clean_t = re.sub(r"[`*]", "", title)
        needle_full = re.sub(r"\s+", "", clean_t)
        needles = [needle_full[:18], needle_full[:10]] if len(needle_full) > 10 else [needle_full]

        matched_idx = None
        for needle in needles:
            if not needle:
                continue
            for idx in range(last_idx, len(norm_pages)):
                if needle in norm_pages[idx]:
                    matched_idx = idx
                    break
            if matched_idx is not None:
                break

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

    norm_toc = []
    prev_lvl = 0
    for lvl, title_str, pno in toc:
        nl = 1 if prev_lvl == 0 else max(1, min(lvl, prev_lvl + 1))
        norm_toc.append([nl, title_str, pno])
        prev_lvl = nl
    return norm_toc


def parse_structured_json(md_body: str, book_title: str, meta: dict) -> dict:
    headings = []
    page_markers = []
    figures = []
    in_fence = False
    for ln in md_body.splitlines():
        if re.match(r"^\s*(`{3,}|~{3,})", ln):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        hm = re.match(r"^(#{1,4})\s+(.+)$", ln.strip())
        if hm:
            headings.append({"level": len(hm.group(1)), "title": hm.group(2).strip()})
        pm = re.search(r"(?:原笔记|原书)\s*p\.(\d+)|<!--\s*page:(\d+)\s*-->", ln)
        if pm:
            page_markers.append(int(pm.group(1) or pm.group(2)))
        fm = re.search(r"!\[([^\]]*)\]\((image/[^)]+)\)", ln)
        if fm:
            figures.append({"caption": fm.group(1), "path_rel": fm.group(2)})
    return {
        "schema_version": "2.1",
        "book_title": book_title,
        "generated_at": now_iso(),
        "meta": meta,
        "page_markers": page_markers,
        "headings": headings,
        "figures": figures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build 4 deliverables (PDF, DOCX, JSON, Markdown+image) from curated Markdown.")
    parser.add_argument("--md", required=True, help="Curated Markdown source file (Single Source of Truth)")
    parser.add_argument("--svg-dir", required=True, help="Directory of vector SVGs")
    parser.add_argument("--svg-png-dir", required=True, help="Directory of 2x PNG renders for DOCX")
    parser.add_argument("--outdir", required=True, help="Output directory (e.g. 02_样页审阅 or 05_最终交付)")
    parser.add_argument("--book", required=True, help="Book/project basename")
    parser.add_argument("--subtitle", default="重排样页审阅版", help="Banner subtitle")
    parser.add_argument("--badge", default="已通过异源校验", help="Verification badge text")
    parser.add_argument("--print-css", default=None, help="Optional external CSS file overriding default PDF print styling")
    parser.add_argument("--print-html", default=None, help="Intermediate print-stage HTML path (defaults to 01_工程/byproducts/print_stage.html)")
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
    md_body = strip_yaml_frontmatter(md_text)

    # Copy referenced SVGs/images into markdown-with-picture/image/
    refs = sorted(set(re.findall(r"!\[[^\]]*\]\(image/([^)]+)\)", md_body)))
    missing_imgs = []
    non_ascii_imgs = [r for r in refs if not ASCII_IMAGE_NAME_RE.match(r)]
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

    # Determine CSS & intermediate print-stage HTML path (strictly in 01_工程/byproducts/, NEVER in outdir)
    print_css = Path(args.print_css).resolve().read_text(encoding="utf-8") if args.print_css else DEFAULT_PRINT_CSS
    if args.print_html:
        print_html_out = Path(args.print_html).resolve()
    else:
        byproducts_dir = outdir.parent / "01_工程" / "byproducts"
        stage_name = "sample_print_stage.html" if outdir.name == "02_样页审阅" else "print_stage.html"
        print_html_out = byproducts_dir / stage_name
    print_html_out.parent.mkdir(parents=True, exist_ok=True)

    # 1. Intermediate print-stage HTML via Pandoc --mathml (callouts + fill-blanks protected in memory)
    html_md = protect_fill_blanks_for_html(preprocess_callouts(md_body, target="html"))
    body_html = pypandoc.convert_text(
        html_md,
        to="html5",
        format="markdown+tex_math_dollars+pipe_tables+raw_html+fenced_divs",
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
        f'<title>{safe_book}</title>\n<style>{print_css}</style>\n</head>\n<body>\n'
        f'<div class="cover-banner"><h1>{safe_book}</h1>'
        f'<div class="cover-meta"><span>{safe_subtitle}</span>'
        f'<span class="badge">{safe_badge}</span>'
        f'<span>生成时间：{now_iso()}</span></div></div>\n'
        f'{body_html}\n</body>\n</html>\n'
    )
    print_html_out.write_text(full_html, encoding="utf-8")

    # 2. PDF via headless Edge/Chrome (with timeout and stderr reporting on failure)
    pdf_out = outdir / f"{book}.pdf"
    browser = find_browser()
    if not browser:
        raise SystemExit("[ERROR] Neither Edge nor Chrome/Chromium found for PDF rendering.")
    try:
        res = subprocess.run(
            [
                browser, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                f"--print-to-pdf={pdf_out}", print_html_out.as_uri(),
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

    # Add monotonic bookmarks (TOC) to PDF and inspect page count / literal $ / ¿ / raw callout tags
    with pymupdf.open(str(pdf_out)) as pdf_doc:
        pdf_pages = pdf_doc.page_count
        page_texts_raw = [pg.get_text("text") for pg in pdf_doc]
        pdf_text = "\n".join(page_texts_raw)
        toc = build_monotonic_toc(md_body, page_texts_raw)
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

    # 3. DOCX via Pandoc (callouts + fill-blanks protected in memory; SVG -> PNG with PyMuPDF fallback)
    docx_work_dir = outdir / "_docx_tmp"
    docx_img_dir = docx_work_dir / "image"
    docx_img_dir.mkdir(parents=True, exist_ok=True)
    docx_md = protect_fill_blanks_for_docx(preprocess_callouts(md_body, target="docx"))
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

    isolated_math = scan_isolated_math_operators(md_body)
    katex_warnings = scan_katex_math_boundaries(md_body)
    fill_blank_advisories = scan_fill_blank_risks(md_body)

    if args.docx_render_qa:
        qa_dir = Path(args.docx_qa_dir).resolve() if args.docx_qa_dir else (outdir.parent / "01_工程" / "byproducts" / "docx_render_qa")
        docx_qa["render_qa"] = run_adaptive_docx_render_qa(docx_out, qa_dir)

    # 4. Structured JSON
    json_out = outdir / f"{book}.json"
    struct = parse_structured_json(md_body, book, {"subtitle": args.subtitle, "badge": args.badge})
    json_out.write_text(json.dumps(struct, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 5. QA summary
    rqa = docx_qa.get("render_qa", {})
    render_ok = True if rqa.get("mode") != "rendered_pdf_qa" else (rqa.get("inverted_qmark", 0) == 0 and rqa.get("literal_dollar", 0) == 0)
    pdf_raw_callouts = len(re.findall(r"\[!(?:definition|theorem|example|solution|warning|note|tip)\]", pdf_text, flags=re.I))
    qa = {
        "schema_version": "2.2",
        "generated_at": now_iso(),
        "status": (
            "pass"
            if not missing_imgs
            and not docx_missing_imgs
            and not isolated_math
            and pdf_raw_callouts == 0
            and docx_qa["raw_callout_tags"] == 0
            and docx_qa["literal_dollar"] == 0
            and docx_qa["literal_frac"] == 0
            and docx_qa["empty_omml_slots"] == 0
            and render_ok
            else "warn"
        ),
        "markdown": {
            "missing_images": missing_imgs,
            "figures": len(refs),
            "non_ascii_image_names": non_ascii_imgs,
            "isolated_math_operator_warnings": isolated_math,
            "katex_boundary_warnings": katex_warnings,
            "fill_blank_advisories": fill_blank_advisories,
            "bytes": md_out.stat().st_size,
        },
        "print_stage_html": {
            "path": print_html_out.relative_to(outdir.parent).as_posix() if print_html_out.is_relative_to(outdir.parent) else str(print_html_out),
            "embedded_images": embedded_count,
            "bytes": print_html_out.stat().st_size,
            "external_http_refs": len([u for u in re.findall(r'https?://[^\s"\'<>]+', full_html) if not u.startswith("http://www.w3.org/")]),
        },
        "pdf": {
            "pages": pdf_pages,
            "bookmarks": len(toc),
            "literal_dollar": pdf_text.count("$"),
            "inverted_qmark": pdf_text.count("¿"),
            "raw_callout_tags": pdf_raw_callouts,
            "bytes": pdf_out.stat().st_size,
        },
        "docx": {**docx_qa, "bytes": docx_out.stat().st_size},
        "json": {"headings": len(struct["headings"]), "figures": len(struct["figures"]), "bytes": json_out.stat().st_size},
    }
    print(json.dumps(qa, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
