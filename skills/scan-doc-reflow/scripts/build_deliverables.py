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
import tempfile
import time
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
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

from _common import (
    find_browser, find_libreoffice, now_iso, sha256_file, read_utf8, utf8_env,
    POWERSHELL_UTF8, run_windows_browser_start_process,
)
from _metadata import ALL_DELIVERY_FORMATS, resolve_build_metadata, resolve_delivery_formats, make_build_binding, locked_source
from _markdown import (
    PANDOC_MARKDOWN_READER, markdown_images, markdown_spans, mask_code_and_math,
    math_boundary_warnings, math_environment_warnings, protect_pandoc_literals, transform_prose,
    strip_frontmatter, question_bank_markdown, duplicate_caption_advisories,
)

MIME_MAP = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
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
.fill-blank-line-wrap {
  text-indent: 0 !important;
  margin: 4px 0 8px;
}
.fill-blank-line {
  display: block;
  width: 100%;
  height: 1.45em;
  border-bottom: 1.15px solid #0f172a;
}
table {
  width: 100%;
  border-collapse: collapse;
  margin: 10px 0 14px;
  font-size: 9.5pt;
}
thead { display: table-header-group; }
tr { break-inside: avoid; page-break-inside: avoid; }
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
.sdr-sentinel-toc a {
  display: inline-block;
  margin: 1px 4px;
  color: #0f172a;
  text-decoration: none;
}
math { font-size: 10.5pt; }
"""

PAGE_SIZE_CSS = {
    "a4": "",
    "16k": "@page { size: 185mm 260mm; margin: 20mm 18mm 22mm 18mm; }\n",
    "b5": "@page { size: 176mm 250mm; margin: 18mm 16mm 20mm 16mm; }\n",
}


def strip_yaml_frontmatter(md_text: str) -> str:
    """Return Markdown body without leading YAML frontmatter block."""
    return strip_frontmatter(md_text)


def _transform_outside_code_and_math(md_text: str, prose_fn) -> str:
    """Apply prose_fn strictly outside fenced code blocks, inline code, math, links, and HTML tags."""
    return transform_prose(md_text, prose_fn)


def protect_fill_blanks_for_html(md_text: str) -> str:
    """Render standalone writing rules full-width and inline underscores proportional in HTML/PDF."""
    standalone_re = re.compile(r"(?m)^[ \t]*(＿{3,})[ \t]*$")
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

    def transform_segment(seg: str) -> str:
        # Promote standalone full-width blanks only when bounded by line start/end and blank separation.
        seg = standalone_re.sub(
            lambda _m: '<p class="fill-blank-line-wrap" aria-label="作答横线"><span class="fill-blank-line">&#8203;</span></p>',
            seg,
        )
        return blank_re.sub(repl, seg)

    return _transform_outside_code_and_math(md_text, transform_segment)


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
    original_lines = md_text.splitlines(keepends=True)
    lines = md_text.splitlines()
    visible_lines = mask_code_and_math(md_text).splitlines()
    out: list[str] = []
    i = 0
    n = len(lines)
    callout_head_re = re.compile(r"^>\s*\[!([A-Za-z]+)\](?:[ \t]+(.*))?$")

    while i < n:
        m = callout_head_re.match(visible_lines[i])
        if m and m.group(1).lower() in CALLOUT_META:
            key = m.group(1).lower()
            label_cn, css_cls = CALLOUT_META[key]
            # Extract custom title from the ORIGINAL unmasked line so inline math/code survives.
            raw_m = callout_head_re.match(lines[i])
            custom_title = ((raw_m.group(2) if raw_m else m.group(2)) or "").strip()
            heading = f"**【{label_cn}】{custom_title}**" if custom_title else f"**【{label_cn}】**"

            block_body: list[str] = []
            i += 1
            while i < n and lines[i].startswith(">"):
                inner = lines[i][1:]
                if inner.startswith(" "):
                    inner = inner[1:]
                block_body.append(inner)
                i += 1

            replacement = []
            if target == "html":
                replacement.append(f"::: {{.callout .{css_cls}}}")
                replacement.append(heading)
                if block_body and block_body[0].strip():
                    replacement.append("")
                replacement.extend(block_body)
                replacement.append(":::")
                replacement.append("")
            else:
                replacement.append(f"> {heading}")
                if block_body and block_body[0].strip():
                    replacement.append(">")
                for b_ln in block_body:
                    replacement.append(f"> {b_ln}" if b_ln.strip() else ">")
                replacement.append("")
            newline = "\r\n" if "\r\n" in md_text else "\n"
            out.append(newline.join(replacement) + newline)
            continue

        out.append(original_lines[i])
        i += 1

    return "".join(out)


def scan_isolated_math_operators(md_text: str) -> list[dict]:
    """Static check for inline $...$ starting with binary/relation operators that trigger StarMath '¿'."""
    warnings = []
    for kind, a, b in markdown_spans(md_text):
        if kind == "math_inline":
            expr = md_text[a + 1:b - 1].strip()
            if expr in {"-", "×", "÷", "±"} or re.match(r"^[+=*/<>]|\\(to|rightarrow|Rightarrow|le|ge|approx|ne)\b", expr):
                warnings.append({"line": md_text.count("\n", 0, a) + 1, "expr": f"${expr}$"})
    return warnings


def scan_katex_math_boundaries(md_text: str) -> list[dict]:
    """Check strict KaTeX / remark-math boundaries:
    1) No inner spaces right inside `$ ... $`;
    2) Display math `$$` delimiters should stand on their own lines.
    """
    return math_boundary_warnings(md_text)


def scan_fill_blank_risks(md_text: str) -> list[dict]:
    """Advisory scan for lines that look like fill-in-the-blank items missing blank underscores."""
    advisories: list[dict] = []
    blank_present_re = re.compile(r"＿{2,}|_{3,}|（\s{2,}）|\(\s{2,}\)")
    raw_lines = md_text.splitlines()
    for idx, (raw, ln) in enumerate(zip(raw_lines, mask_code_and_math(md_text).splitlines()), 1):
        s = ln.strip()
        if not s or s.startswith("#") or s.startswith("|") or s.startswith("!"):
            continue
        if blank_present_re.search(s):
            continue
        # Do not flag lines whose trailing whitespace before punctuation came from masked math ($...$).
        if re.search(r"[，、]\s*[。？！]$", s) and not re.search(r"[，、]\s*[。？！]$", raw.strip()):
            continue
        if re.search(r"[，、]\s*[。？！]$", s) or ("填空" in s and re.search(r"[，、：:]\s*$", s)):
            advisories.append({"line": idx, "issue": "possible_missing_fill_blank", "excerpt": s[:80]})
    return advisories


OFFICE_PROCESS_NAMES = ["wps", "wpsoffice", "wpscloudsvr", "wpsupdate", "WINWORD"]


def _snapshot_windows_pids(proc_names: list[str]) -> set[int] | None:
    if platform.system() != "Windows" or not proc_names:
        return None
    names_lit = ",".join(f"'{n}'" for n in proc_names)
    cmd = ("$ErrorActionPreference='Stop'; "
           f"Get-Process | Where-Object {{ $_.ProcessName -in @({names_lit}) }} | Select-Object -ExpandProperty Id; exit 0")
    try:
        out = subprocess.check_output(["powershell", "-NoProfile", "-Command", POWERSHELL_UTF8 + cmd], encoding="utf-8", errors="replace", env=utf8_env(), timeout=8)
        lines = [x.strip() for x in out.splitlines() if x.strip()]
        return {int(x) for x in lines} if all(x.isdigit() for x in lines) else None
    except Exception:
        return None


def _cleanup_new_headless_pids(proc_names: list[str], before_pids: set[int] | None) -> list[int]:
    """Safely terminate ONLY newly spawned headless COM processes (MainWindowHandle == 0).

    Never touches any pre-existing user Word/WPS process or visible user document window.
    """
    if platform.system() != "Windows" or not proc_names or before_pids is None:
        return []
    after_pids = _snapshot_windows_pids(proc_names)
    if after_pids is None:
        return []
    new_pids = sorted(after_pids - before_pids)
    if not new_pids:
        return []
    killed: list[int] = []
    names_lit = ",".join(f"'{n}'" for n in proc_names)
    for pid in new_pids:
        cmd = (
            f"$p = Get-Process -Id {pid} -ErrorAction SilentlyContinue; "
            f"if ($p -and $p.ProcessName -in @({names_lit}) -and [int64]$p.MainWindowHandle -eq 0) {{ "
            "  Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue; 'KILLED' "
            "}"
        )
        try:
            out = subprocess.check_output(["powershell", "-NoProfile", "-Command", POWERSHELL_UTF8 + cmd], encoding="utf-8", errors="replace", env=utf8_env(), timeout=8).strip()
            if out == "KILLED":
                killed.append(pid)
        except Exception:
            continue
    return killed


def _export_docx_via_windows_com(docx_path: Path, out_pdf: Path, prog_id: str, timeout_sec: int = 60) -> tuple[bool, str]:
    """Export DOCX to PDF via Word/WPS COM using environment variables (immune to quotes/$ in paths)."""
    proc_names = OFFICE_PROCESS_NAMES
    before_pids = _snapshot_windows_pids(proc_names)

    # COM activation can reuse WPS's single user instance. Only a positively
    # identified new headless process is ours. Unknown ownership is borrowed.
    ps_script = r"""
$ErrorActionPreference='Stop'
Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices;
public class SDRWindow { [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p); }'
$before = @($env:SDR_BEFORE_PIDS | ConvertFrom-Json)
$owned = $false
$app = $null
try {
  $app = New-Object -ComObject $env:SDR_PROG_ID
  try {
    $hwnd = [IntPtr]$app.Hwnd
    [uint32]$appPid = 0
    [void][SDRWindow]::GetWindowThreadProcessId($hwnd, [ref]$appPid)
    $proc = Get-Process -Id $appPid -ErrorAction Stop
    $owned = ($env:SDR_SNAPSHOT_OK -eq '1' -and $appPid -notin $before -and
      $proc.ProcessName -in @('wps','wpsoffice','wpscloudsvr','wpsupdate','WINWORD') -and
      [int64]$proc.MainWindowHandle -eq 0)
  } catch { $owned = $false }
  if ($owned) {
    $app.Visible = $false
    try { $app.DisplayAlerts = 0 } catch {}
  }
  $doc = $null
  try {
    foreach ($openDoc in $app.Documents) {
      if ($openDoc.FullName -eq $env:SDR_DOCX_PATH) { throw 'Input is already open in an existing Office session' }
    }
    $doc = $app.Documents.Open($env:SDR_DOCX_PATH, $false, $true)
    $doc.ExportAsFixedFormat($env:SDR_PDF_PATH, 17)
  } finally {
    if ($null -ne $doc) { try { $doc.Close($false) } finally {
      [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($doc)
    } }
  }
} finally {
  if ($null -ne $app) {
    if ($owned) {
      try { $owned = [int64](Get-Process -Id $appPid -ErrorAction Stop).MainWindowHandle -eq 0 } catch { $owned = $false }
      if ($owned) { try { $app.Quit($false) } catch { try { $app.Quit() } catch {} } }
    }
    [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($app)
  }
}
"""
    env = utf8_env()
    env["SDR_PROG_ID"] = prog_id
    env["SDR_DOCX_PATH"] = str(docx_path)
    env["SDR_PDF_PATH"] = str(out_pdf)
    env["SDR_BEFORE_PIDS"] = json.dumps(sorted(before_pids or []))
    env["SDR_SNAPSHOT_OK"] = "1" if before_pids is not None else "0"

    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", POWERSHELL_UTF8 + ps_script],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace",
            timeout=timeout_sec,
            env=env,
        )
        return out_pdf.is_file() and out_pdf.stat().st_size > 0, "ok"
    except subprocess.TimeoutExpired:
        return False, f"{prog_id} timed out after {timeout_sec}s"
    except Exception as e:
        return False, f"{prog_id} unavailable: {e}"
    finally:
        _cleanup_new_headless_pids(proc_names, before_pids)


def run_adaptive_docx_render_qa(docx_path: Path, qa_dir: Path) -> dict:
    """4-tier adaptive DOCX render QA: Word COM -> WPS COM -> LibreOffice -> pure XML fallback."""
    if qa_dir.resolve() == docx_path.resolve().parent:
        raise ValueError(f"--docx-qa-dir must not equal the deliverable directory (would risk deleting {docx_path.name}): {qa_dir}")
    qa_dir.mkdir(parents=True, exist_ok=True)
    rendered_pdf = qa_dir / f"{docx_path.stem}.pdf"
    if rendered_pdf.is_file():
        rendered_pdf.unlink()

    attempts = []
    engine_used = None

    if platform.system() == "Windows":
        for label, prog_id in [("microsoft-word-com", "Word.Application"), ("wps-com", "KWps.Application"), ("wps-com-alt", "wps.Application")]:
            import winreg
            try:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id + r"\CLSID"):
                    pass
            except OSError:
                attempts.append({"engine": label, "ok": False, "available": False, "note": "COM renderer not installed"})
                continue
            ok, note = _export_docx_via_windows_com(docx_path, rendered_pdf, prog_id, timeout_sec=60)
            attempts.append({"engine": label, "ok": ok, "available": True, "note": note})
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
                    encoding="utf-8", errors="replace", env=utf8_env(),
                    timeout=120,
                )
                if rendered_pdf.is_file() and rendered_pdf.stat().st_size > 0:
                    engine_used = "libreoffice-headless"
                    attempts.append({"engine": engine_used, "ok": True, "available": True, "note": "ok"})
                else:
                    attempts.append({"engine": "libreoffice-headless", "ok": False, "available": True, "note": "Renderer produced no PDF"})
            except Exception as e:
                attempts.append({"engine": "libreoffice-headless", "ok": False, "available": True, "note": str(e)})

    if not engine_used:
        return {
            "mode": "xml_static_only",
            "status": "fail" if any(a.get("available") for a in attempts) else "degraded",
            "engine": None,
            "note": "未完成 DOCX 渲染；仅有 XML 静态检查。已安装引擎的渲染失败会阻断 QA；未安装引擎则标记 degraded。",
            "attempts": attempts,
        }

    try:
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
                "raw_callout_tags": len(re.findall(r"\[!(?:definition|theorem|example|solution|warning|note|tip)\]", txt, flags=re.I)),
            }
    except Exception as exc:
        return {"mode": "failed", "status": "fail", "engine": engine_used, "note": f"Rendered PDF is unreadable: {exc}", "attempts": attempts}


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


def style_docx(docx_path: Path, profile: str = "default", metadata: dict | None = None) -> dict:
    """Apply clean readable typography, deduplicated table XML styles, and inspect OMML QA."""
    doc = Document(str(docx_path))
    # Pandoc reference documents can derive Table from the latent built-in
    # TableNormal style without defining it. Materialize that standard base so
    # every style reference is resolvable in the delivered package.
    if not any(st.style_id == "TableNormal" for st in doc.styles):
        base_table = OxmlElement("w:style")
        base_table.set(qn("w:type"), "table")
        base_table.set(qn("w:styleId"), "TableNormal")
        base_table.set(qn("w:default"), "1")
        name = OxmlElement("w:name")
        name.set(qn("w:val"), "Normal Table")
        base_table.append(name)
        doc.styles.element.append(base_table)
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

    if metadata is not None:
        core = doc.core_properties
        core.title, core.author, core.subject = metadata["title"], metadata["author"], metadata["subject"]
        core.version = metadata["version"]
        core.comments = " | ".join(value for value in (metadata["date"], metadata["badge"], metadata["subtitle"]) if value)
    if profile == "question-bank":
        # Paragraphs can also be nested in callout blockquotes and native tables.
        from docx.text.paragraph import Paragraph
        for element in doc.element.body.iter(qn("w:p")):
            paragraph = Paragraph(element, doc)
            if paragraph.style.name in {"Choice Options", "Statement List"}:
                paragraph.paragraph_format.left_indent = Pt(21)  # 2 em at the shared 10.5pt body size
                paragraph.paragraph_format.first_line_indent = Pt(0)
                paragraph.style.paragraph_format.left_indent = Pt(21)
                paragraph.style.paragraph_format.first_line_indent = Pt(0)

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


def markdown_headings(md_body: str, max_depth: int = 4) -> list[dict]:
    if not 1 <= max_depth <= 6:
        raise ValueError("Heading depth must be between 1 and 6")
    headings = []
    pattern = rf"^(#{{1,{max_depth}}})\s+(.+)$"
    for line, (raw, visible) in enumerate(zip(md_body.splitlines(), mask_code_and_math(md_body).splitlines()), 1):
        match = re.match(pattern, raw.strip()) if re.match(rf"^#{{1,{max_depth}}}\s+", visible.lstrip()) else None
        if match:
            headings.append({"level": len(match[1]), "title": re.sub(r"\s+#+\s*$", "", match[2]).strip(), "line": line})
    return headings


def build_monotonic_toc(md_body: str, page_texts_raw: list[str], max_depth: int = 4,
                        *, return_resolution: bool = False):
    """Resolve only evidenced forward heading occurrences; report all omissions.

    Exact full-title matches avoid colliding prefixes. Character positions also
    prevent duplicate headings on a page from reusing the same occurrence. A
    unique later heading may disambiguate duplicates; otherwise omit the entry.
    The default list result preserves existing callers; opt in to (toc, summary).
    """
    pages = [re.sub(r"\s+", "", text) for text in page_texts_raw]
    raw_positions = [[i for i, ch in enumerate(text) if not ch.isspace()] for text in page_texts_raw]
    headings = markdown_headings(md_body, max_depth)
    summary = {"resolved": [], "ambiguous": [], "unresolved": []}
    cursor, toc, prev_level = (0, 0), [], 0

    def occurrences(title):
        needle = re.sub(r"\s+", "", re.sub(r"[`*]", "", title))
        hits = []
        if not needle:
            return hits
        for p, text in enumerate(pages):
            raw = page_texts_raw[p]
            for match in re.finditer(re.escape(needle), text):
                start, end = raw_positions[p][match.start()], raw_positions[p][match.end() - 1] + 1
                # Do not resolve a short Latin heading inside a longer word.
                if (re.match(r"[A-Za-z0-9_]", needle[0]) and start and re.match(r"[A-Za-z0-9_]", raw[start - 1]) or
                    re.match(r"[A-Za-z0-9_]", needle[-1]) and end < len(raw) and re.match(r"[A-Za-z0-9_]", raw[end])):
                    continue
                hits.append((p, match.start(), match.end()))
        return hits

    matches = [occurrences(h["title"]) for h in headings]
    for index, heading in enumerate(headings):
        candidates = [hit for hit in matches[index] if hit[:2] >= cursor]
        if len(candidates) > 1:
            # The next distinct, uniquely located heading is an order anchor.
            for following in range(index + 1, len(headings)):
                if headings[following]["title"] == heading["title"]:
                    continue
                anchors = [hit for hit in matches[following] if hit[:2] >= cursor]
                if len(anchors) == 1:
                    narrowed = [hit for hit in candidates if hit[:2] < anchors[0][:2]]
                    if narrowed:
                        candidates = narrowed
                    break
        if len(candidates) != 1:
            kind = "ambiguous" if candidates else "unresolved"
            summary[kind].append({**heading, "candidate_pages": sorted({p + 1 for p, _, _ in candidates}),
                                  "reason": "multiple_forward_occurrences" if candidates else "no_forward_match"})
            continue
        page, start, end = candidates[0]
        level = 1 if not prev_level else min(heading["level"], prev_level + 1)
        toc.append([level, re.sub(r"[`*]", "", heading["title"]), page + 1])
        summary["resolved"].append({**heading, "page": page + 1, "offset": start, "bookmark_level": level})
        prev_level, cursor = level, (page, end)
    return (toc, summary) if return_resolution else toc


def _collect_image_refs(md_body: str) -> list[str]:
    """Collect unique image/<rel> references from Markdown links and raw <img> tags outside code/math."""
    refs: set[str] = set()
    for ref in markdown_images(md_body):
        if ref.target:
            decoded = unquote(urlsplit(html.unescape(ref.target)).path).replace("\\", "/")
            if decoded.startswith("image/"):
                refs.add(decoded[len("image/"):])
    visible = mask_code_and_math(md_body)
    for m in re.finditer(r"""<img\b[^>]*\bsrc\s*=\s*["']([^"']+)["']""", visible, flags=re.I):
        decoded = unquote(urlsplit(html.unescape(m.group(1))).path).replace("\\", "/")
        if decoded.startswith("image/"):
            refs.add(decoded[len("image/"):])
    return sorted(refs)


def _count_external_http_resources(full_html: str) -> int:
    """Count external http(s) asset/stylesheet dependencies while ignoring body prose and <a href>."""
    urls: list[str] = []
    for m in re.finditer(r"""<(?:img|script|iframe|embed|source|video|audio|track|object)\b[^>]*?\b(?:src|data|poster)\s*=\s*["']?(https?://[^\s"'<>]+)["']?""", full_html, flags=re.I):
        urls.append(m.group(1))
    for m in re.finditer(r"""<link\b[^>]*?\bhref\s*=\s*["']?(https?://[^\s"'<>]+)["']?""", full_html, flags=re.I):
        urls.append(m.group(1))
    for m in re.finditer(r"""url\(\s*["']?(https?://[^)"'\s]+)["']?\s*\)""", full_html, flags=re.I):
        urls.append(m.group(1))
    return len([u for u in urls if not u.startswith("http://www.w3.org/")])


def _count_unexpected_pdf_dollars(pdf_text: str, md_body: str) -> int:
    """Count `$` in PDF text that are NOT verified escaped currency amounts (e.g., `\\$10`)."""
    # Keep "escape" spans intact while stripping code and genuine math spans.
    non_math_prose = "".join(
        md_body[a:b] for kind, a, b in markdown_spans(md_body)
        if kind not in ("code", "math_inline", "math_display")
    )
    allowed_amounts = sorted(set(re.findall(r"\\\$(\d+(?:\.\d+)?)", non_math_prose)))
    allowed_patterns = [re.compile(r"\$" + re.escape(amount) + r"(?!\d)(?!\.\d)") for amount in allowed_amounts]
    unexpected = 0
    for idx, ch in enumerate(pdf_text):
        if ch != "$":
            continue
        if any(pat.match(pdf_text, idx) for pat in allowed_patterns):
            continue
        unexpected += 1
    return unexpected


def _inject_heading_ids_and_sentinel(body_html: str, md_body: str, max_depth: int = 4) -> tuple[str, list[dict], bool]:
    """Attach unique anchors to body headings and append visible sentinel GoTo links for exact PDF TOC resolution."""
    headings = markdown_headings(md_body, max_depth=max_depth)
    if not headings:
        return body_html, headings, False

    pre_spans = [m.span() for m in re.finditer(r"<pre\b[\s\S]*?</pre>", body_html, flags=re.I)]
    matches = [
        m for m in re.finditer(rf"<h[1-{max_depth}]\b[^>]*>", body_html, flags=re.I)
        if not any(a <= m.start() < b for a, b in pre_spans)
    ]
    if len(matches) != len(headings):
        return body_html, headings, False

    pieces = []
    cursor = 0
    for idx, m in enumerate(matches):
        pieces.append(body_html[cursor:m.end()])
        pieces.append(f'<span id="sdr-h-{idx}" class="sdr-anchor"></span>')
        cursor = m.end()
    pieces.append(body_html[cursor:])
    links = "".join(f'<a href="#sdr-h-{idx}">[SDR:{idx:04d}]</a>' for idx in range(len(headings)))
    sentinel = f'\n<div class="sdr-sentinel-toc" style="break-before:page;page-break-before:always;font-size:7pt;line-height:1.35;">{links}</div>'
    return "".join(pieces) + sentinel, headings, True


def _extract_sentinel_link_toc(pdf_doc, headings: list[dict]) -> tuple[list, dict] | None:
    """Resolve exact heading (page, y) destinations via sentinel links, then remove sentinel pages."""
    first_sentinel_idx = None
    for p_idx in range(pdf_doc.page_count):
        txt = pdf_doc[p_idx].get_text("text") or ""
        if "[SDR:0000]" in txt or re.search(r"\[SDR:\d{4}\]", txt):
            first_sentinel_idx = p_idx
            break
    if first_sentinel_idx is None:
        return None

    matched: dict[int, tuple[int, object]] = {}
    for p_idx in range(first_sentinel_idx, pdf_doc.page_count):
        pg = pdf_doc[p_idx]
        for lnk in pg.get_links():
            kind = lnk.get("kind")
            if kind not in (pymupdf.LINK_GOTO, pymupdf.LINK_NAMED):
                continue
            target_p = lnk.get("page")
            if not isinstance(target_p, int) or target_p < 0 or target_p >= first_sentinel_idx:
                continue
            m = re.match(r"^sdr-h-(\d+)$", str(lnk.get("nameddest") or ""))
            if not m:
                lbl = (pg.get_textbox(lnk["from"]) or "").strip()
                m = re.search(r"\[SDR:(\d{4})\]", lbl)
            if not m:
                continue
            h_idx = int(m.group(1))
            if 0 <= h_idx < len(headings) and h_idx not in matched:
                pt = lnk.get("to")
                if kind == pymupdf.LINK_NAMED and isinstance(pt, pymupdf.Point):
                    # LINK_NAMED preserves raw bottom-up PDF /XYZ Y; set_toc expects top-down MuPDF Y.
                    target_h = float(pdf_doc[target_p].rect.height)
                    pt = pymupdf.Point(pt.x, max(0.0, min(target_h, target_h - pt.y)))
                matched[h_idx] = (target_p + 1, pt)

    # Always strip sentinel pages from the deliverable PDF before returning or falling back.
    pdf_doc.delete_pages(from_page=first_sentinel_idx, to_page=pdf_doc.page_count - 1)

    if len(matched) != len(headings):
        return None
    toc, resolved = [], []
    prev_level, prev_page = 0, 0
    for idx, heading in enumerate(headings):
        page_1, pt = matched[idx]
        if page_1 < prev_page:
            return None
        level = 1 if not prev_level else min(heading["level"], prev_level + 1)
        clean_title = re.sub(r"[`*]", "", heading["title"])
        dest = {"kind": pymupdf.LINK_GOTO, "to": pt if isinstance(pt, pymupdf.Point) else pymupdf.Point(0, 0), "zoom": 0}
        toc.append([level, clean_title, page_1, dest])
        resolved.append({**heading, "page": page_1, "offset": 0, "bookmark_level": level})
        prev_level, prev_page = level, page_1
    return toc, {"method": "chromium_link_index", "resolved": resolved, "ambiguous": [], "unresolved": []}


def _mask_toc_page_entries(page_texts: list[str]) -> list[str]:
    """Strip printed front-matter TOC listing lines before running anchor-based TOC fallback."""
    out = list(page_texts)
    in_toc = False
    for idx, text in enumerate(out):
        compact = re.sub(r"\s+", "", text)
        if not in_toc:
            if re.search(r"目录|Contents", compact) and idx < max(15, len(out) // 6):
                in_toc = True
            else:
                continue
        elif re.search(r"(?:原书|原笔记)\s*p\.1\b", compact):
            break
        kept = [
            ln for ln in text.splitlines()
            if not re.match(r"^\s*[-•·*]?\s*.*[（(]\d+[）)]\s*$", ln)
        ]
        out[idx] = "\n".join(kept)
    return out


def parse_structured_json(md_body: str, book_title: str, meta: dict) -> dict:
    headings = [{"level": h["level"], "title": h["title"]} for h in markdown_headings(md_body, max_depth=4)]
    headings_full = [{"level": h["level"], "title": h["title"]} for h in markdown_headings(md_body, max_depth=6)]
    source_pdf_pages: list[int] = []
    printed_pages: list[dict] = []
    figures = []
    for ln, visible in zip(md_body.splitlines(), mask_code_and_math(md_body).splitlines()):
        src_m = re.search(r"<!--\s*page:(\d+)\s*-->", visible)
        if src_m:
            source_pdf_pages.append(int(src_m.group(1)))
        pr_m = re.search(r"(?:原笔记|原书)(?:\s+(前言|目录))?\s*p\.(\d+)\b", visible)
        if pr_m:
            printed_pages.append({"namespace": (pr_m.group(1) or "").strip(), "folio": int(pr_m.group(2))})
    for ref in markdown_images(md_body):
        if ref.target and ref.target.startswith("image/"):
            figures.append({"caption": ref.alt, "path_rel": ref.target})
    page_markers = source_pdf_pages if source_pdf_pages else [p["folio"] for p in printed_pages]
    return {
        "schema_version": "2.2",
        "book_title": book_title,
        "generated_at": now_iso(),
        "meta": meta,
        "page_markers": page_markers,
        "source_pdf_pages": source_pdf_pages,
        "printed_pages": printed_pages,
        "headings": headings,
        "headings_full": headings_full,
        "figures": figures,
    }


def prepare_markdown(md_body: str, target: str, profile: str = "default") -> str:
    if profile not in {"default", "question-bank"}:
        raise ValueError(f"Unknown build profile: {profile}")
    if profile == "question-bank":
        md_body = question_bank_markdown(md_body, target)
    text = protect_pandoc_literals(preprocess_callouts(md_body, target=target))
    return protect_fill_blanks_for_html(text) if target == "html" else protect_fill_blanks_for_docx(text)


class _TableValidator(HTMLParser):
    """Reject tables the HTML reader might silently repair or flatten."""
    structural = {"table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "colgroup"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.tables = self.cells = 0
        self.warnings = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if self.stack:
                raise ValueError("Nested HTML tables are unsupported for DOCX; split them into separate tables.")
            self.tables += 1
        if tag in self.structural:
            parent = self.stack[-1] if self.stack else None
            allowed = {
                "table": {None}, "thead": {"table"}, "tbody": {"table"}, "tfoot": {"table"},
                "caption": {"table"}, "colgroup": {"table"},
                "tr": {"table", "thead", "tbody", "tfoot"}, "td": {"tr"}, "th": {"tr"},
            }
            if parent not in allowed[tag]:
                raise ValueError(f"Malformed HTML table: <{tag}> inside <{parent}>; use explicit closing tags.")
            self.stack.append(tag)
        if tag in {"td", "th"}:
            self.cells += 1
            for key, value in attrs:
                if key in {"rowspan", "colspan"} and (not value or not value.isdigit() or not 1 <= int(value) <= 1000):
                    raise ValueError(f"Unsupported HTML table {key}={value!r}; expected a positive span <= 1000.")
        if self.stack and tag in {"script", "iframe", "object", "embed"}:
            raise ValueError(f"Unsupported <{tag}> inside an HTML table.")
        if self.stack and any(key in {"style", "class"} for key, _ in attrs):
            self.warnings.append("HTML table CSS/classes are replaced by native Word table styling.")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in self.structural:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in self.structural:
            if not self.stack or self.stack[-1] != tag:
                raise ValueError(f"Malformed HTML table: unmatched </{tag}>; use explicit closing tags.")
            self.stack.pop()


class PandocConversionError(RuntimeError):
    def __init__(self, diagnostics):
        self.diagnostics = diagnostics
        super().__init__("; ".join(item["message"] for item in diagnostics))


def pandoc_convert(text: str, *, to: str, format: str, stage: str,
                   warnings: list[dict], outputfile: str | None = None,
                   extra_args: list[str] | None = None) -> str:
    """Capture Pandoc stderr without relying on pypandoc's console logger."""
    command = [pypandoc.get_pandoc_path(), f"--from={format}", f"--to={to}", *(extra_args or [])]
    if outputfile:
        command.append(f"--output={outputfile}")
    try:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=utf8_env())
        stdout, stderr = process.communicate(text.encode("utf-8"))
    except OSError as exc:
        diagnostic = {"stage": stage, "severity": "error", "message": f"Pandoc could not start: {exc}", "returncode": None}
        warnings.append(diagnostic)
        raise PandocConversionError([diagnostic]) from exc
    message = stderr.decode("utf-8", errors="replace").strip()
    diagnostics = []
    if message:
        # Keep continuation lines (including formula snippets) with their warning.
        for chunk in re.split(r"(?m)(?=^\[(?:WARNING|ERROR|INFO)\])", message):
            if chunk.strip():
                severity = "error" if process.returncode or chunk.startswith("[ERROR]") else "info" if chunk.startswith("[INFO]") else "warning"
                impact = "conversion_loss" if re.search(r"could not convert|not rendered|could not fetch|discarded|omitting", chunk, re.I) else "advisory"
                diagnostics.append({"stage": stage, "severity": severity, "impact": impact, "message": chunk.strip(), "returncode": process.returncode})
    if process.returncode and not diagnostics:
        diagnostics.append({"stage": stage, "severity": "error", "message": f"Pandoc exited with {process.returncode}", "returncode": process.returncode})
    warnings.extend(diagnostics)
    if process.returncode:
        raise PandocConversionError(diagnostics)
    return stdout.decode("utf-8", errors="replace")


def convert_markdown_to_docx(md_body: str, output: Path, resource_path: Path | None = None,
                             profile: str = "default", metadata: dict | None = None) -> dict:
    """Convert Markdown plus supported raw HTML tables through Pandoc's native AST.

    The HTML reader supports spans, line breaks and dollar-delimited cell math.
    Using its Table AST avoids the Markdown DOCX writer's raw-HTML flattening.
    """
    prepared = prepare_markdown(md_body, "docx", profile)
    pandoc_warnings = []
    ast = json.loads(pandoc_convert(prepared, to="json", format=PANDOC_MARKDOWN_READER,
                                   stage="docx_markdown_ast", warnings=pandoc_warnings))
    table_count = 0
    table_warnings = []

    def native_tables(node):
        nonlocal table_count
        if isinstance(node, list):
            return [native_tables(item) for item in node]
        if not isinstance(node, dict):
            return node
        raw_html = node.get("t") in {"RawBlock", "RawInline"} and node["c"][0] == "html"
        has_table = raw_html and any(kind == "html" and re.match(r"<\s*/?\s*table\b", node["c"][1][a:b], re.I) for kind, a, b in markdown_spans(node["c"][1]))
        if has_table:
            if node["t"] != "RawBlock":
                raise ValueError("HTML table must be a block, separated from prose by blank lines.")
            raw = node["c"][1]
            validator = _TableValidator()
            validator.feed(raw)
            validator.close()
            if validator.stack or not validator.tables or not validator.cells:
                raise ValueError("Malformed/empty HTML table: explicit rows, cells and closing tags are required.")
            parsed = json.loads(pandoc_convert(raw, to="json", format="html+tex_math_dollars",
                                              stage="docx_html_table_ast", warnings=pandoc_warnings))
            blocks = parsed["blocks"]
            tables = [block for block in blocks if block.get("t") == "Table"]
            if len(tables) != 1 or len(blocks) != 1 or validator.tables != 1:
                raise ValueError("Unsupported HTML table block: expected exactly one native table with no surrounding raw HTML.")
            table_count += 1
            table_warnings.extend(validator.warnings)
            return tables[0]
        return {key: native_tables(value) for key, value in node.items()}

    ast = native_tables(ast)
    extra_args = [f"--resource-path={resource_path}"] if resource_path else []
    pandoc_convert(json.dumps(ast, ensure_ascii=False), to="docx", format="json", outputfile=str(output),
                   extra_args=extra_args, stage="docx", warnings=pandoc_warnings)
    qa = style_docx(output, profile, metadata)
    if qa["tables"] < table_count:
        raise ValueError(f"DOCX lost HTML table structure: expected >= {table_count} native Word tables, got {qa['tables']}.")
    qa["html_tables_converted"] = table_count
    qa["html_table_warnings"] = sorted(set(table_warnings))
    qa["pandoc_warnings"] = pandoc_warnings
    for warning in qa["html_table_warnings"]:
        print(f"[WARN] {warning}", file=sys.stderr)
    return qa


def evaluate_qa_gates(qa: dict) -> dict:
    """Evaluate measured QA. Failures block delivery; absent rendering is explicit.

    Static rendering/content faults (including math boundaries and external HTTP
    dependencies) fail. Naming/fill-blank/style advisories warn. A missing Office
    renderer or an unrequested render is degraded, never a full render pass.
    DOCX checks are skipped only when `"docx"` is explicitly omitted from `formats`.
    """
    checks = []
    raw_formats = qa.get("formats")
    active_formats = set(raw_formats) if isinstance(raw_formats, list) and raw_formats else set(ALL_DELIVERY_FORMATS)
    docx_section = qa.get("docx")
    docx_omitted = ("docx" not in active_formats) and isinstance(docx_section, dict) and docx_section.get("status") == "skipped"

    blocking = [
        ("markdown", "missing_images"), ("docx", "missing_images"),
        ("pdf", "literal_dollar"), ("pdf", "inverted_qmark"), ("pdf", "raw_callout_tags"),
        ("markdown", "katex_boundary_warnings"), ("markdown", "isolated_math_operator_warnings"),
        ("print_stage_html", "external_http_refs"), ("docx", "literal_dollar"),
        ("docx", "literal_frac"), ("docx", "empty_omml_slots"), ("docx", "raw_callout_tags"),
    ]
    for section, key in blocking:
        if section == "docx" and docx_omitted:
            checks.append({"name": f"{section}.{key}", "status": "skipped", "value": None})
            continue
        group = qa.get(section)
        value = group.get(key) if isinstance(group, dict) else None
        valid = isinstance(value, list) if key.endswith(("images", "warnings")) else type(value) is int and value >= 0
        checks.append({"name": f"{section}.{key}", "status": "fail" if not valid or bool(value) else "pass", "value": value})
    for section, key in [("markdown", "non_ascii_image_names"), ("markdown", "fill_blank_advisories"), ("markdown", "duplicate_caption_advisories"), ("docx", "html_table_warnings")]:
        if section == "docx" and docx_omitted:
            checks.append({"name": f"{section}.{key}", "status": "skipped", "value": None})
            continue
        group = qa.get(section)
        value = group.get(key, []) if isinstance(group, dict) else []
        checks.append({"name": f"{section}.{key}", "status": "warn" if value else "pass", "value": value})

    # Optional on legacy summaries, always emitted by new builds. All actual
    # converter warnings block a clean pass; informational messages do not.
    diagnostics = qa.get("pandoc_warnings", [])
    bad = not isinstance(diagnostics, list) or any(not isinstance(w, dict) or w.get("severity") not in {"warning", "error", "info"} for w in diagnostics)
    checks.append({"name": "pandoc_warnings", "status": "fail" if bad or any(w.get("severity") == "error" or w.get("impact") == "conversion_loss" for w in diagnostics if isinstance(w, dict)) else
                   "warn" if any(w.get("severity") == "warning" for w in diagnostics if isinstance(w, dict)) else "pass", "value": diagnostics})
    for name, value in [("toc_resolution", qa.get("toc_resolution")),
                        ("math_environment_warnings", qa.get("markdown", {}).get("math_environment_warnings") if isinstance(qa.get("markdown"), dict) else None)]:
        if value is not None:
            faults = (value.get("ambiguous") or value.get("unresolved")) if name == "toc_resolution" else value
            checks.append({"name": name, "status": "warn" if faults and name == "toc_resolution" else "fail" if faults else "pass", "value": value})

    if docx_omitted:
        checks.append({"name": "docx.render_qa", "status": "skipped", "mode": "skipped"})
    else:
        render = docx_section.get("render_qa", {}) if isinstance(docx_section, dict) else {"mode": "failed"}
        if not isinstance(render, dict):
            render = {"mode": "failed"}
        mode = render.get("mode", "not_run")
        if render.get("status") == "fail" or render.get("failures") or render.get("errors") or mode in {"failed", "error"}:
            render_status = "fail"
        elif mode == "rendered_pdf_qa":
            values = [render.get("inverted_qmark"), render.get("literal_dollar"), render.get("raw_callout_tags", 0)]
            render_status = "pass" if all(type(v) is int and v == 0 for v in values) and render.get("pages", 0) > 0 else "fail"
        elif mode == "xml_static_only":
            render_status = "degraded"
        elif mode == "not_run":
            render_status = "not_run"
        else:
            render_status = "fail"
        checks.append({"name": "docx.render_qa", "status": render_status, "mode": mode})
    statuses = {item["status"] for item in checks}
    status = "fail" if "fail" in statuses else "warn" if "warn" in statuses else "degraded" if statuses & {"degraded", "not_run"} else "pass"
    return {"status": status, "checks": checks}


def artifact_metadata(path: Path, base: Path) -> dict:
    return {"path": Path(os.path.relpath(path, base)).as_posix(), "sha256": sha256_file(path), "bytes": path.stat().st_size}


def write_qa_summary(qa: dict, qa_out: Path | None) -> int:
    gates = evaluate_qa_gates(qa)
    qa.update(status=gates["status"], gates=gates)
    serialized = json.dumps(qa, ensure_ascii=False, indent=2) + "\n"
    if qa_out:
        qa_out.parent.mkdir(parents=True, exist_ok=True)
        qa_out.write_text(serialized, encoding="utf-8")
    print(serialized, end="")
    return 1 if qa["status"] == "fail" else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Build 3-format default (PDF, JSON, Markdown+image) or optional 4-format (+DOCX) deliverables.")
    parser.add_argument("--md", required=True, help="Curated Markdown source file (Single Source of Truth)")
    parser.add_argument("--svg-dir", required=True, help="Directory of vector SVGs/cropped images")
    parser.add_argument("--svg-png-dir", default=None, help="Optional directory of 2x PNG renders for DOCX (auto-rasterizes if omitted)")
    parser.add_argument("--outdir", required=True, help="Output directory (e.g. 02_样页审阅 or 05_最终交付)")
    parser.add_argument("--book", required=True, help="Artifact filename stem (and fallback display title)")
    parser.add_argument("--cover-title", default=None, help="Optional display title shown on cover/PDF metadata without renaming files")
    parser.add_argument("--formats", default=None, help="Comma-separated formats: default pdf,json,md (add docx if requested)")
    parser.add_argument("--subtitle", default=None, help="Banner subtitle (CLI overrides --meta-json)")
    parser.add_argument("--profile", choices=("default", "question-bank"), default=None, help="Layout profile (effective default: default; question-bank is opt-in)")
    for name in ("author", "subject", "version", "date"):
        parser.add_argument(f"--{name}", default=None, help=f"Display metadata: {name} (date is stable text, independent of build time)")
    parser.add_argument("--meta-json", help="UTF-8 JSON metadata/config; CLI fields override config")
    parser.add_argument("--verification-json", help="Passing cross-source evidence bound to Markdown/book/version")
    parser.add_argument("--badge", default=None, help="Explicit badge override; requires provenance")
    parser.add_argument("--badge-provenance", help="Review record/reason supporting an explicit badge override")
    parser.add_argument("--check-duplicate-captions", action="store_true", help="Advisory only; also enabled by question-bank profile")
    parser.add_argument("--figure-meta-json", help="Optional crop metadata with figures[].path_rel and embedded_caption")
    parser.add_argument("--page-size", choices=("a4", "16k", "b5"), default="a4", help="Print PDF page size preset (ignored if --print-css fully overrides)")
    parser.add_argument("--theme-css", default=None, help="Optional extra theme CSS file layered after DEFAULT_PRINT_CSS")
    parser.add_argument("--print-css", default=None, help="Optional external CSS file replacing default PDF print styling")
    parser.add_argument("--no-cover-banner", action="store_true", help="Do not prepend default .cover-banner (use when source Markdown provides its own cover)")
    parser.add_argument("--no-link-toc", action="store_true", help="Disable sentinel HTML link-index bookmarks and use sorted text-anchor fallback")
    parser.add_argument("--print-html", default=None, help="Intermediate print-stage HTML path (defaults to 01_工程/byproducts/print_stage.html)")
    parser.add_argument("--render-previews", action="store_true", help="Render PDF preview PNGs to outdir/preview/")
    parser.add_argument("--docx-render-qa", action="store_true", help="Run 4-tier adaptive DOCX render QA (only when docx is built)")
    parser.add_argument("--docx-qa-dir", default=None, help="Directory for adaptive DOCX render QA output (defaults to outdir/../01_工程/byproducts/docx_render_qa)")
    parser.add_argument("--qa-out", default=None, help="Write measured QA JSON directly as UTF-8, with source and artifact SHA-256 bindings")
    args = parser.parse_args()
    try:
        return _run_build(args)
    except ValueError as exc:
        parser.error(str(exc))
    except PandocConversionError as exc:
        return write_qa_summary({"schema_version": "3.1", "generated_at": now_iso(),
                                 "build_stage": "failed", "pandoc_warnings": exc.diagnostics},
                                Path(args.qa_out).resolve() if args.qa_out else None)


def _run_build(args) -> int:
    started_at, started_clock = now_iso(), time.monotonic()
    md_src = Path(args.md).resolve()
    svg_dir = Path(args.svg_dir).resolve()
    outdir = Path(args.outdir).resolve()
    svg_png_dir = Path(args.svg_png_dir).resolve() if args.svg_png_dir else (outdir.parent / "01_工程" / "00_共享" / "svg_pngs").resolve()
    qa_out = Path(args.qa_out).resolve() if args.qa_out else None
    book = args.book

    # Validate inputs, metadata, active formats and source locks BEFORE creating/mutating deliverables.
    metadata = resolve_build_metadata(args, md_src, outdir.parent)
    active_formats = resolve_delivery_formats(outdir.parent, explicit=args.formats)
    locked_source(outdir.parent)
    profile = metadata["profile"]
    figure_metadata = json.loads(read_utf8(args.figure_meta_json)) if args.figure_meta_json else None

    source_inputs = {md_src, *(Path(value).resolve() for value in (args.meta_json, args.print_css, args.theme_css, args.figure_meta_json) if value)}
    if qa_out and (qa_out in {*source_inputs, outdir / "markdown-with-picture" / f"{book}.md", *[outdir / f"{book}.{ext}" for ext in ("pdf", "docx", "json")]} or qa_out.is_relative_to(svg_dir) or (svg_png_dir != outdir and qa_out.is_relative_to(svg_png_dir))):
        raise SystemExit("[ERROR] --qa-out must not overwrite source files, source images or deliverables.")

    md_text = read_utf8(md_src)
    source_md_sha256 = sha256_file(md_src)
    md_body = strip_yaml_frontmatter(md_text)

    md_pkg_dir = outdir / "markdown-with-picture"
    img_out_dir = md_pkg_dir / "image"
    img_out_dir.mkdir(parents=True, exist_ok=True)

    # Copy referenced SVGs/images into markdown-with-picture/image/
    refs = _collect_image_refs(md_body)
    missing_imgs = []
    non_ascii_imgs = [r for r in refs if not ASCII_IMAGE_NAME_RE.match(r)]
    for rname in refs:
        cand_svg = svg_dir / rname
        cand_png = svg_png_dir / rname
        dst_img = img_out_dir / rname
        if not dst_img.resolve().is_relative_to(img_out_dir.resolve()):
            raise ValueError(f"Image reference escapes output image/ dir: {rname}")
        dst_img.parent.mkdir(parents=True, exist_ok=True)
        if cand_svg.is_file():
            if cand_svg.resolve() != dst_img.resolve():
                shutil.copy2(cand_svg, dst_img)
        elif cand_png.is_file():
            if cand_png.resolve() != dst_img.resolve():
                shutil.copy2(cand_png, dst_img)
        else:
            missing_imgs.append(rname)

    md_out = md_pkg_dir / f"{book}.md"
    if md_src.resolve() != md_out.resolve():
        md_out.write_text(md_text, encoding="utf-8", newline="")

    # Determine CSS & intermediate print-stage HTML path (strictly in 01_工程/byproducts/, NEVER in outdir)
    if args.print_css:
        print_css = read_utf8(Path(args.print_css).resolve())
    else:
        print_css = DEFAULT_PRINT_CSS + ("\n" + PAGE_SIZE_CSS[args.page_size] if PAGE_SIZE_CSS.get(args.page_size) else "")
        if args.theme_css:
            print_css += "\n" + read_utf8(Path(args.theme_css).resolve())
    if profile == "question-bank":
        print_css += "\n.choice-options, .choice-options p, .statement-list, .statement-list p { margin-left: 2em; text-indent: 0; }\n.choice-options p, .statement-list p { margin-left: 0; }\n"
    if args.print_html:
        print_html_out = Path(args.print_html).resolve()
        if print_html_out in source_inputs:
            raise ValueError("--print-html must not overwrite a source input file")
    else:
        byproducts_dir = outdir.parent / "01_工程" / "byproducts"
        stage_name = "sample_print_stage.html" if outdir.name == "02_样页审阅" else "print_stage.html"
        print_html_out = byproducts_dir / stage_name
    print_html_out.parent.mkdir(parents=True, exist_ok=True)

    # 1. Intermediate print-stage HTML via Pandoc --mathml (callouts + fill-blanks protected in memory)
    html_md = prepare_markdown(md_body, target="html", profile=profile)
    pandoc_warnings = []
    body_html = pandoc_convert(
        html_md,
        to="html5",
        format=PANDOC_MARKDOWN_READER,
        extra_args=["--mathml"],
        stage="html_mathml", warnings=pandoc_warnings,
    )
    body_html = re.sub(
        r"<p>(〔(?:原笔记|原书)(?:\s+(?:前言|目录))?\s*p\.\d+〕)</p>",
        r'<div class="page-mark">\1</div>',
        body_html,
    )
    body_html, embedded_count = inline_images_in_html(body_html, img_out_dir)

    body_html_for_print = body_html
    sentinel_headings: list[dict] = []
    used_sentinel = False
    if not args.no_link_toc:
        body_html_for_print, sentinel_headings, used_sentinel = _inject_heading_ids_and_sentinel(body_html, md_body)

    display_title = metadata["title"]
    safe_title = html.escape(display_title)
    safe_subtitle = html.escape(metadata["subtitle"])
    safe_badge = html.escape(metadata["badge"])
    display_fields = [("作者", "author"), ("主题", "subject"), ("版本", "version"), ("日期", "date")]
    cover_meta = "".join(f'<span>{label}：{html.escape(metadata[key])}</span>' for label, key in display_fields if metadata[key])
    head_meta = "".join(f'<meta name="{key}" content="{html.escape(metadata[key], quote=True)}" />\n' for key in ("author", "subject", "version", "date"))
    cover_block = "" if args.no_cover_banner else (
        f'<div class="cover-banner"><h1>{safe_title}</h1>'
        f'<div class="cover-meta"><span>{safe_subtitle}</span>'
        f'<span class="badge">{safe_badge}</span>'
        f'{cover_meta}</div></div>\n'
    )

    def _assemble_html(inner_body: str) -> str:
        return (
            f'<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="UTF-8" />\n'
            f'{head_meta}'
            f'<title>{safe_title}</title>\n<style>{print_css}</style>\n</head>\n<body>\n'
            f'{cover_block}'
            f'{inner_body}\n</body>\n</html>\n'
        )

    clean_print_html = _assemble_html(body_html)
    chromium_html = _assemble_html(body_html_for_print)
    print_html_out.write_text(clean_print_html, encoding="utf-8")
    render_html_path = print_html_out
    if used_sentinel:
        render_html_path = print_html_out.with_name(print_html_out.stem + "_toc_probe.html")
        render_html_path.write_text(chromium_html, encoding="utf-8")

    # 2. PDF via headless Edge/Chrome (with timeout and temp output to never reuse stale PDFs)
    pdf_out = outdir / f"{book}.pdf"
    raw_pdf_tmp = outdir / f"_{book}.raw_chrome.tmp.pdf"
    try:
        if "pdf" in active_formats:
            browser = find_browser()
            if not browser:
                raise SystemExit("[ERROR] Neither Edge nor Chrome/Chromium found for PDF rendering.")
            raw_pdf_tmp.unlink(missing_ok=True)
            uid = os.urandom(4).hex()
            profile_dir = print_html_out.parent / f".sdr_chromium_{uid}"
            win_profile_dir = print_html_out.parent / f".sdr_chromium_{uid}_win"
            shutil.rmtree(profile_dir, ignore_errors=True)
            shutil.rmtree(win_profile_dir, ignore_errors=True)
            profile_dir.mkdir(parents=True, exist_ok=True)
            base_browser_flags = [
                "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                "--no-first-run", "--disable-extensions",
            ]
            try:
                res = subprocess.run(
                    [browser, *base_browser_flags, f"--user-data-dir={profile_dir}", f"--print-to-pdf={raw_pdf_tmp}", render_html_path.as_uri()],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    encoding="utf-8", errors="replace", env=utf8_env(),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=180,
                )
                if platform.system() == "Windows" and not raw_pdf_tmp.is_file():
                    win_profile_dir.mkdir(parents=True, exist_ok=True)
                    res = run_windows_browser_start_process(
                        browser,
                        [*base_browser_flags, f"--user-data-dir={win_profile_dir}", f"--print-to-pdf={raw_pdf_tmp}", render_html_path.as_uri()],
                        env=utf8_env(), timeout=180,
                    )
            except subprocess.TimeoutExpired:
                raise SystemExit("[ERROR] Headless browser timed out after 180s while printing PDF.")
            finally:
                shutil.rmtree(profile_dir, ignore_errors=True)
                shutil.rmtree(win_profile_dir, ignore_errors=True)
            if res.returncode != 0 or not raw_pdf_tmp.is_file() or raw_pdf_tmp.stat().st_size == 0:
                err_snip = (res.stderr or "").strip()[:400]
                raw_pdf_tmp.unlink(missing_ok=True)
                raise SystemExit(f"[ERROR] Headless browser failed (exit={res.returncode}): {err_snip}")
            try:
                raw_pdf_tmp.replace(pdf_out)
            except PermissionError:
                raw_pdf_tmp.unlink(missing_ok=True)
                raise SystemExit(
                    f"[ERROR] Cannot overwrite {pdf_out} because it is currently open in a PDF viewer. "
                    "Please close the PDF viewer and re-run."
                )
    finally:
        raw_pdf_tmp.unlink(missing_ok=True)
        if used_sentinel and render_html_path != print_html_out and render_html_path.is_file():
            render_html_path.unlink(missing_ok=True)

    # Add monotonic bookmarks (TOC) to PDF and inspect page count / literal $ / ¿ / raw callout tags
    toc: list = []
    toc_resolution: dict = {"resolved": [], "ambiguous": [], "unresolved": []}
    pdf_pages = 0
    pdf_text = ""
    if "pdf" in active_formats:
        with pymupdf.open(str(pdf_out)) as pdf_doc:
            pdf_doc.set_metadata({**(pdf_doc.metadata or {}), "title": display_title, "author": metadata["author"], "subject": metadata["subject"],
                                  "keywords": " | ".join(v for v in (metadata["version"], metadata["date"], metadata["badge"]) if v)})
            extracted = _extract_sentinel_link_toc(pdf_doc, sentinel_headings) if used_sentinel else None
            pdf_pages = pdf_doc.page_count
            page_texts_raw = [pg.get_text("text", sort=True) for pg in pdf_doc]
            pdf_text = "\n".join(page_texts_raw)
            if extracted is not None:
                toc, toc_resolution = extracted
            else:
                masked_texts = _mask_toc_page_entries(page_texts_raw)
                toc, toc_resolution = build_monotonic_toc(md_body, masked_texts, return_resolution=True)
                toc_resolution["method"] = "text_anchor_fallback"
            if toc:
                pdf_doc.set_toc(toc)
            tmp_pdf = outdir / f"_{book}.tmp.pdf"
            pdf_doc.save(str(tmp_pdf), deflate=True, garbage=4)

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

    # 3. Optional DOCX via Pandoc (skipped cleanly unless `docx` is requested in formats)
    docx_out = outdir / f"{book}.docx"
    if "docx" in active_formats:
        docx_work_dir = outdir / "_docx_tmp"
        docx_img_dir = docx_work_dir / "image"
        docx_img_dir.mkdir(parents=True, exist_ok=True)
        docx_md = md_body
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

        try:
            docx_qa = convert_markdown_to_docx(docx_md, docx_out, docx_work_dir, profile=profile, metadata=metadata)
        finally:
            shutil.rmtree(docx_work_dir, ignore_errors=True)
        docx_qa["auto_rasterized_svgs"] = docx_auto_rasterized
        docx_qa["missing_images"] = docx_missing_imgs
        pandoc_warnings.extend(docx_qa.get("pandoc_warnings", []))

        if args.docx_render_qa:
            qa_dir = Path(args.docx_qa_dir).resolve() if args.docx_qa_dir else (outdir.parent / "01_工程" / "byproducts" / "docx_render_qa")
            docx_qa["render_qa"] = run_adaptive_docx_render_qa(docx_out, qa_dir)
        else:
            docx_qa["render_qa"] = {"mode": "not_run", "status": "not_run", "note": "Enable --docx-render-qa for local Office rendering."}
        docx_qa["bytes"] = docx_out.stat().st_size
    else:
        docx_qa = {"status": "skipped", "reason": "omitted_by_delivery_formats"}

    isolated_math = scan_isolated_math_operators(md_body)
    katex_warnings = scan_katex_math_boundaries(md_body)
    fill_blank_advisories = scan_fill_blank_risks(md_body)

    # 4. Structured JSON
    json_out = outdir / f"{book}.json"
    struct = parse_structured_json(md_body, display_title, metadata)
    if "pdf" in active_formats and pdf_out.is_file():
        struct["build_binding"] = make_build_binding(outdir.parent, md_src, pdf_out, metadata)
        struct["build_binding"]["markdown_sha256"] = sha256_file(md_out)
    json_out.write_text(json.dumps(struct, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 5. QA summary
    qa_base = qa_out.parent if qa_out else outdir
    artifact_targets: dict[str, Path] = {"print_stage_html": print_html_out}
    if "md" in active_formats:
        artifact_targets["markdown"] = md_out
    if "pdf" in active_formats:
        artifact_targets["pdf"] = pdf_out
    if "docx" in active_formats:
        artifact_targets["docx"] = docx_out
    if "json" in active_formats:
        artifact_targets["json"] = json_out
    for name in refs:
        if (img_out_dir / name).is_file():
            artifact_targets[f"image/{name}"] = img_out_dir / name

    pdf_raw_callouts = len(re.findall(r"\[!(?:definition|theorem|example|solution|warning|note|tip)\]", pdf_text, flags=re.I))
    qa = {
        "schema_version": "3.1",
        "generated_at": now_iso(),
        "formats": list(active_formats),
        "meta": metadata,
        "build_binding": struct.get("build_binding"),
        "stage_timings": {"build": {"status": "pass", "started_at": started_at,
                                     "completed_at": now_iso(), "elapsed_sec": round(time.monotonic() - started_clock, 6)}},
        "pandoc_warnings": pandoc_warnings,
        "toc_resolution": toc_resolution,
        "source_md_sha256": source_md_sha256,
        "binding_base": "qa_file_parent" if qa_out else "outdir",
        "source_md": artifact_metadata(md_src, qa_base),
        "artifacts": {key: artifact_metadata(path, qa_base) for key, path in artifact_targets.items()},
        "markdown": {
            "missing_images": missing_imgs,
            "figures": len(refs),
            "non_ascii_image_names": non_ascii_imgs,
            "isolated_math_operator_warnings": isolated_math,
            "katex_boundary_warnings": katex_warnings,
            "math_environment_warnings": math_environment_warnings(md_body),
            "fill_blank_advisories": fill_blank_advisories,
            "duplicate_caption_advisories": duplicate_caption_advisories(md_body, figure_metadata) if profile == "question-bank" or args.check_duplicate_captions else [],
            "bytes": md_out.stat().st_size,
        },
        "print_stage_html": {
            "path": print_html_out.relative_to(outdir.parent).as_posix() if print_html_out.is_relative_to(outdir.parent) else str(print_html_out),
            "embedded_images": embedded_count,
            "bytes": print_html_out.stat().st_size,
            "external_http_refs": _count_external_http_resources(clean_print_html),
        },
        "pdf": {
            "pages": pdf_pages,
            "bookmarks": len(toc),
            "literal_dollar": _count_unexpected_pdf_dollars(pdf_text, md_body),
            "inverted_qmark": pdf_text.count("¿"),
            "raw_callout_tags": pdf_raw_callouts,
            "bytes": pdf_out.stat().st_size if pdf_out.is_file() else 0,
        },
        "docx": docx_qa,
        "json": {"headings": len(struct["headings"]), "figures": len(struct["figures"]), "bytes": json_out.stat().st_size},
    }
    return write_qa_summary(qa, qa_out)


if __name__ == "__main__":
    raise SystemExit(main())
