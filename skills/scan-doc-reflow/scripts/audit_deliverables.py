#!/usr/bin/env python3
"""Offline content-fidelity audits for Markdown -> PDF/DOCX deliveries.

Prose is checked in sequence; inserted math/footnote/page-number noise is
allowed, while missing source characters are reported with excerpts. Tables
are compared by logical cell position, including merged cells and formula text.
Question continuity/pairing is explicitly opt-in. This is not a visual review.
"""
from __future__ import annotations

import argparse
import difflib
import html
import json
import os
import posixpath
import re
import unicodedata
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from _common import now_iso, sha256_file, read_utf8
from _markdown import is_html_tag, markdown_images, markdown_spans, strip_genuine_html, strip_frontmatter, duplicate_caption_advisories, mask_code_and_math, ANSWER_VALUE

NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
      "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
W, M, R = ("{" + NS[key] + "}" for key in ("w", "m", "r"))
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"


_INVISIBLE_MATH_CHARS = dict.fromkeys(map(ord, "\u2061\u2062\u2063\u2064\u200b\u200c\u200d\ufeff"), None)


def normalize_text(text: str) -> str:
    cleaned = unicodedata.normalize("NFKC", html.unescape(text)).translate(_INVISIBLE_MATH_CHARS).casefold()
    return "".join(ch for ch in cleaned if ch.isalnum())


def canonical_cell(text: str) -> str:
    """Compare semantic cell text across TeX and OMML's linear text stream."""
    text = strip_genuine_html(text)
    greek = {"alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "theta": "θ", "lambda": "λ",
             "mu": "μ", "pi": "π", "sigma": "σ", "phi": "φ", "varphi": "φ", "omega": "ω",
             "xi": "ξ", "varepsilon": "ε", "epsilon": "ε",
             "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Pi": "Π", "Sigma": "Σ",
             "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
             "infty": "∞", "times": "×", "cdot": "·", "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥",
             "neq": "≠", "ne": "≠", "pm": "±", "mp": "∓", "approx": "≈", "in": "∈", "notin": "∉",
             "subset": "⊂", "subseteq": "⊆", "cup": "∪", "cap": "∩",
             "sum": "∑", "prod": "∏", "int": "∫", "to": "→", "rightarrow": "→",
             "Rightarrow": "⇒", "Leftrightarrow": "⇔", "partial": "∂", "nabla": "∇",
             "cdots": "…", "ldots": "…", "dots": "…"}
    text = re.sub(r"\\(?:begin|end)\s*\{[^}]+\}", "", text)
    text = re.sub(r"\\([A-Za-z]+)", lambda m: greek.get(m[1], "" if m[1] in {
        "frac", "dfrac", "tfrac", "binom", "left", "right", "mathrm", "mathbf", "mathit",
        "mathbb", "mathcal", "mathsf", "text", "operatorname", "displaystyle", "limits", "hline"
    } else "√" if m[1] == "sqrt" else m[1]), text)
    text = unicodedata.normalize("NFKC", text).translate(_INVISIBLE_MATH_CHARS).casefold().replace("−", "-")
    return "".join(ch for ch in text if ch.isalnum() or ch in "+-=<>/√∞×·≤≥≠±∓≈∈∉⊂⊆∪∩∑∏∫→⇒⇔∂∇…")


FOOTNOTE_RE = re.compile(r"(?m)^ {0,3}\[\^([^\]]+)\]:[ \t]*(.*)(?:\n(?:[ \t]{4,}|\t)[^\n]*)*")


def footnote_bodies(markdown: str) -> list[str]:
    code_ranges = [(a, b) for kind, a, b in markdown_spans(markdown) if kind == "code"]
    return [re.sub(r"^ {0,3}\[\^[^\]]+\]:[ \t]*", "", m.group()) for m in FOOTNOTE_RE.finditer(markdown)
            if not any(a <= m.start() < b for a, b in code_ranges)]


# Naked (backslash-free) LaTeX command residue that survives OCR/font cleanup and
# slips past `\...`/`$` checks: e.g. `water mathbfvapour`, `vtextsubscript...`,
# `frac12`, `cdot s cdot s`. Each pattern requires no preceding backslash so real
# `\mathbf`/`\frac` inside math (already masked) are not double-reported.
_NAKED_LATEX_PATTERNS = [
    ("mathbf", re.compile(r"(?<!\\)mathbf")),
    ("textbf", re.compile(r"(?<!\\)textbf")),
    ("textit", re.compile(r"(?<!\\)textit")),
    ("textrm", re.compile(r"(?<!\\)textrm")),
    ("textsubscript", re.compile(r"(?<!\\)textsubscript")),
    ("textsuperscript", re.compile(r"(?<!\\)textsuperscript")),
    ("mathrm", re.compile(r"(?<!\\)mathrm")),
    ("frac", re.compile(r"(?<!\\)frac\d{1,2}")),
    ("cdot", re.compile(r"(?<![A-Za-z\\])cdot")),
    ("bare_begin_end", re.compile(r"(?<![A-Za-z\\])(?:begin|end)\{(?:array|cases|align|aligned|matrix|pmatrix|bmatrix)\}")),
    ("raw_latex_cmd", re.compile(r"\\(?:int|iint|iiint|frac|dfrac|sqrt|lim|sum|prod|leq|geq|neq|Leftrightarrow|Rightarrow|rightarrow|quad|qquad|left|right|begin|end|lt|gt)(?![A-Za-z])")),
]
_NAKED_ARROW_RE = re.compile(r"(?<![A-Za-z\\])arrow(?![A-Za-z])")
_CJK_OR_BRACKET_RE = re.compile(r"[\u3400-\u9fff\u3000-\u303f（）()【】\[\]{}<>《》「」『』，、,。]")


def scan_latex_residue(text: str, *, masked: bool = True) -> list[dict]:
    """Report backslash-free LaTeX command residue (e.g. `mathbfvapour`, `frac12`).

    `arrow` is only flagged when it sits next to CJK text or brackets/commas so
    ordinary English prose ("draw an arrow") is not misread as a residue token.
    """
    scan = mask_code_and_math(text) if masked else text
    hits: list[dict] = []

    def record(pos: int, token: str, kind: str) -> None:
        line_start = text.rfind("\n", 0, pos) + 1
        line_end = text.find("\n", pos)
        hits.append({
            "line": text.count("\n", 0, pos) + 1,
            "token": token,
            "kind": kind,
            "issue": "naked_latex_residue",
            "excerpt": text[line_start: line_end if line_end >= 0 else len(text)][:120],
        })

    for kind, pattern in _NAKED_LATEX_PATTERNS:
        for match in pattern.finditer(scan):
            record(match.start(), match.group(), kind)
    for match in _NAKED_ARROW_RE.finditer(scan):
        window = scan[max(0, match.start() - 4): match.end() + 4]
        if _CJK_OR_BRACKET_RE.search(window):
            record(match.start(), match.group(), "arrow")
    hits.sort(key=lambda hit: (hit["line"], hit["token"]))
    return hits


def _latex_residue_check(reference_md: str) -> dict:
    hits = scan_latex_residue(reference_md)
    return {"status": "fail" if hits else "pass", "count": len(hits), "hits": hits}


_RAW_HTML_TABLE_RE = re.compile(r"<table\b[^>]*>.*?</table>", re.I | re.S)
_HTML_CELL_RE = re.compile(r"<(td|th)\b[^>]*>([\s\S]*?)</\1\s*>", re.I)
_HTML_TABLE_DOLLAR_PAIR_RE = re.compile(r"(?<!\\)\$\$?(?:(?!\$)[\s\S]){1,300}?(?<!\\)\$\$?")
_CURRENCY_OR_ASM_RE = re.compile(r"^\$\d+(?:\.\d+)?\s*[-–—~]\s*\$|^\$0x[0-9a-fA-F]+$", re.I)
_FENCED_CODE_RE = re.compile(r"(?ms)^[ \t]*(?:>[ \t]*)*(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*(?:>[ \t]*)*\1[ \t]*(?:\n|$)")


def scan_html_table_dollars(text: str) -> list[dict]:
    """Detect unparsed `$...$` math or paired stray `$` inside raw HTML `<table>` cells.

    Pandoc passes raw HTML `<table>...</table>` through verbatim without parsing
    LaTeX `$...$` math inside `<td>`/`<th>`, so PDF/HTML builds can silently leak
    literal `$` even when separate DOCX table parsers report `literal_dollar == 0`.
    Single currency symbols (`<td>$100</td>`), currency ranges (`$10 - $20`),
    assembly immediates (`int $0x80`), and escaped `\\$` are ignored.
    """
    masked = _FENCED_CODE_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
    masked = re.sub(r"<!--[\s\S]*?-->", lambda m: re.sub(r"[^\n]", " ", m.group(0)), masked)
    hits: list[dict] = []
    for table_match in _RAW_HTML_TABLE_RE.finditer(masked):
        t_start = table_match.start()
        block = table_match.group(0)
        for cm in _HTML_CELL_RE.finditer(block):
            c_offset = t_start + cm.start(2)
            cell_txt = cm.group(2)
            for dm in _HTML_TABLE_DOLLAR_PAIR_RE.finditer(cell_txt):
                tok_raw = dm.group(0)
                if _CURRENCY_OR_ASM_RE.search(tok_raw):
                    continue
                if re.fullmatch(r"\$\d+(?:\.\d+)?(?:\s*(?:[-–—~]|to|到)\s*)\$", tok_raw.strip(), re.I):
                    continue
                abs_pos = c_offset + dm.start()
                line_start = text.rfind("\n", 0, abs_pos) + 1
                line_end = text.find("\n", abs_pos)
                hits.append({
                    "line": text.count("\n", 0, abs_pos) + 1,
                    "token": text[abs_pos: abs_pos + len(tok_raw)],
                    "issue": "unparsed_dollar_in_html_table",
                    "excerpt": text[line_start: line_end if line_end >= 0 else len(text)][:120],
                })
    return hits


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _parse_svg_len(raw: str | None) -> float | None:
    if not raw:
        return None
    m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(?:px)?\s*$", raw, re.I)
    return float(m.group(1)) if m else None


def _is_white_fill(raw: str | None) -> bool:
    if not raw:
        return False
    val = raw.strip().lower().replace(" ", "")
    return val in {"#fff", "#ffffff", "white", "rgb(255,255,255)"}


def _is_full_canvas_rect(elem: ET.Element, vb_w: float | None, vb_h: float | None) -> bool:
    w_raw = (elem.get("width") or "").strip()
    h_raw = (elem.get("height") or "").strip()
    if w_raw == "100%" and h_raw == "100%":
        return True
    if not vb_w or not vb_h:
        return False
    w = _parse_svg_len(w_raw)
    h = _parse_svg_len(h_raw)
    return bool(w and h and w >= 0.9 * vb_w and h >= 0.9 * vb_h)


_VALID_FONT_WEIGHTS = {"normal", "bold", "bolder", "lighter", "100", "200", "300", "400", "500", "600", "700", "800", "900"}
_DARK_UNSAFE_COLORS = {"#0f2c59", "#334155", "#1e40af", "#0f172a", "#1e293b", "#000", "#000000"}


def scan_svg_compatibility(
    svg_paths: list[Path],
) -> dict:
    """Check SVG assets for cross-renderer (Chromium / PyMuPDF / Word) hazards.

    - Errors (`fail`): invalid XML, `<marker>`, `<pattern>`, `<script>`, invalid `font-weight` (e.g. `False`).
    - Warnings (`warn`): full-canvas opaque white `<rect>`, `stroke-dasharray`, `viewBox` overflow, tiny `font-size < 9.5`.
    - Advisories (`dark_mode_risks`): hardcoded dark foreground strokes/fills without theme variables.
    """
    errors: list[dict] = []
    warnings: list[dict] = []
    dark_mode_risks: list[dict] = []
    checked = 0
    for svg_path in svg_paths:
        if not svg_path.is_file():
            continue
        checked += 1
        try:
            root = ET.parse(svg_path).getroot()
        except ET.ParseError as exc:
            errors.append({"file": svg_path.name, "issue": "invalid_xml", "detail": str(exc)})
            continue
        vb_min_x, vb_min_y = 0.0, 0.0
        vb_w = _parse_svg_len(root.get("width"))
        vb_h = _parse_svg_len(root.get("height"))
        vb = root.get("viewBox") or ""
        parts = re.split(r"[\s,]+", vb.strip())
        if len(parts) == 4:
            try:
                vb_min_x, vb_min_y, vb_w, vb_h = (float(p) for p in parts)
            except ValueError:
                errors.append({"file": svg_path.name, "issue": "invalid_viewBox", "detail": vb})
        has_dasharray = False
        has_theme_var = False
        has_dark_hardcode = False
        overflow_hit = False
        tiny_font_min: float | None = None
        for elem in root.iter():
            tag = _local_tag(elem.tag)
            if tag in {"marker", "pattern", "script"}:
                errors.append({"file": svg_path.name, "issue": f"forbidden_svg_tag:{tag}"})
            fw = elem.get("font-weight")
            if fw is not None and fw.strip().lower() not in _VALID_FONT_WEIGHTS:
                errors.append({"file": svg_path.name, "issue": "invalid_font_weight", "detail": fw})
            fs_raw = elem.get("font-size")
            if fs_raw is not None:
                fs = _parse_svg_len(fs_raw)
                if fs is not None and fs < 9.5:
                    tiny_font_min = fs if tiny_font_min is None else min(tiny_font_min, fs)
            style = elem.get("style") or ""
            if "var(" in style or "currentColor" in (elem.get("fill") or "") or "currentColor" in (elem.get("stroke") or "") or "prefers-color-scheme" in style:
                has_theme_var = True
            for col_attr in (elem.get("fill"), elem.get("stroke")):
                if col_attr and col_attr.strip().lower() in _DARK_UNSAFE_COLORS:
                    has_dark_hardcode = True
            if "stroke-dasharray" in elem.attrib and elem.get("stroke-dasharray", "").strip().lower() != "none":
                has_dasharray = True
            elif "stroke-dasharray" in style.lower() and not re.search(r"stroke-dasharray\s*:\s*none", style, re.I):
                has_dasharray = True
            if tag == "rect":
                fill = elem.get("fill")
                if not fill and "fill:" in style.lower():
                    fm = re.search(r"fill\s*:\s*([^;]+)", style, re.I)
                    fill = fm.group(1) if fm else None
                opacity = (elem.get("fill-opacity") or elem.get("opacity") or "1").strip()
                try:
                    op_val = float(opacity)
                except ValueError:
                    op_val = 1.0
                if _is_white_fill(fill) and op_val > 0 and _is_full_canvas_rect(elem, vb_w, vb_h):
                    warnings.append({"file": svg_path.name, "issue": "full_canvas_white_rect"})
            if tag == "path" and vb_w and vb_h and not overflow_hit:
                d_attr = elem.get("d") or ""
                for pm in re.finditer(r"([ML])\s*(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)", d_attr):
                    px, py = float(pm.group(2)), float(pm.group(3))
                    if (px < vb_min_x - 1.5 or px > vb_min_x + vb_w + 1.5
                            or py < vb_min_y - 1.5 or py > vb_min_y + vb_h + 1.5):
                        warnings.append({"file": svg_path.name, "issue": "viewbox_overflow", "detail": f"({px},{py})"})
                        overflow_hit = True
                        break
        if tiny_font_min is not None:
            warnings.append({"file": svg_path.name, "issue": "tiny_svg_font", "detail": str(tiny_font_min)})
        if has_dasharray:
            warnings.append({"file": svg_path.name, "issue": "stroke_dasharray_pymupdf_risk"})
        if has_dark_hardcode and not has_theme_var:
            dark_mode_risks.append({"file": svg_path.name, "issue": "hardcoded_dark_color_on_transparent_canvas"})
    status = "fail" if errors else "warn" if warnings else "pass" if checked else "not_run"
    return {"status": status, "checked": checked, "errors": errors, "warnings": warnings, "dark_mode_risks": dark_mode_risks}


class _HTMLTables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.rows, self.row, self.cell = [], None, None, None
        self._skip_stack: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {"style", "script", "annotation"}:
            self._skip_stack.append(tag)
            return
        if tag == "span" and "katex-html" in (attrs.get("class") or "").split():
            self._skip_stack.append("katex-html")
            return
        if self._skip_stack:
            if tag == self._skip_stack[-1] or (self._skip_stack[-1] == "katex-html" and tag == "span"):
                self._skip_stack.append(self._skip_stack[-1])
            return
        if tag == "table":
            if self.rows is not None:
                raise ValueError("Nested HTML tables need an explicit reference table stream")
            self.rows = []
        elif tag == "tr" and self.rows is not None:
            self.row = []
        elif tag in {"td", "th"} and self.row is not None:
            try:
                rspan = int(str(attrs.get("rowspan", 1) or 1).strip())
                cspan = int(str(attrs.get("colspan", 1) or 1).strip())
            except ValueError as exc:
                raise ValueError(f"Invalid non-integer HTML table span: {attrs}") from exc
            self.cell = [[], rspan, cspan]
            if not 1 <= self.cell[1] <= 1000 or not 1 <= self.cell[2] <= 1000:
                raise ValueError("Invalid HTML table span")
        elif tag == "br" and self.cell is not None:
            self.cell[0].append("\n")
        elif self.cell is not None and not is_html_tag(self.get_starttag_text()):
            self.cell[0].append(self.get_starttag_text())

    def handle_data(self, data):
        if self._skip_stack:
            return
        if self.cell is not None:
            self.cell[0].append(data)

    def handle_endtag(self, tag):
        if self._skip_stack:
            top = self._skip_stack[-1]
            if tag == top or (top == "katex-html" and tag == "span"):
                self._skip_stack.pop()
            return
        if tag in {"td", "th"} and self.cell is not None:
            self.row.append(("".join(self.cell[0]), self.cell[1], self.cell[2]))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == "table" and self.rows is not None:
            grid = {}
            for r, row in enumerate(self.rows):
                c = 0
                for text, rowspan, colspan in row:
                    while (r, c) in grid:
                        c += 1
                    for dr in range(rowspan):
                        for dc in range(colspan):
                            if (r + dr, c + dc) in grid:
                                raise ValueError("Overlapping HTML table cells")
                            grid[r + dr, c + dc] = text
                    c += colspan
            height = max((r for r, _ in grid), default=-1) + 1
            width = max((c for _, c in grid), default=-1) + 1
            self.tables.append([[grid.get((r, c), "") for c in range(width)] for r in range(height)])
            self.rows = None
        elif self.cell is not None and not is_html_tag(f"</{tag}>"):
            self.cell[0].append(f"</{tag}>")


def _pipe_cells(line: str) -> list[str]:
    protected = [(a, b) for kind, a, b in markdown_spans(line) if kind in {"math_inline", "code", "escape"}]
    cuts = [i for i, ch in enumerate(line) if ch == "|" and not any(a <= i < b for a, b in protected)]
    if not cuts:
        return []
    values, last = [], 0
    for cut in cuts:
        values.append(line[last:cut].strip())
        last = cut + 1
    values.append(line[last:].strip())
    if line.lstrip().startswith("|"):
        values.pop(0)
    if line.rstrip().endswith("|") and not line.rstrip().endswith(r"\|"):
        values.pop()
    return values


def markdown_content(markdown: str) -> tuple[list[str], list[list[list[str]]]]:
    """Return prose units and logical tables, shielding code/math from parsing."""
    text = markdown
    if text.startswith("---\n") or text.startswith("---\r\n"):
        text = re.sub(r"\A---\r?\n.*?\r?\n(?:---|\.\.\.)\r?\n", "", text, count=1, flags=re.S)
    # Keep source offsets until tables, code, math and images are all located.
    # Removing math first would split pipe-table rows into stray prose units.
    source = text
    source = FOOTNOTE_RE.sub("", source)
    spans = list(markdown_spans(source))
    code_masked = "".join(re.sub(r"[^\r\n]", " ", source[a:b]) if kind == "code" else source[a:b] for kind, a, b in spans)
    removals = [(a, b) for kind, a, b in spans if kind in {"code", "math_inline", "math_display"}
                or kind == "link" and source[a:b].startswith("!")]
    parser = _HTMLTables()
    tables, table_positions = [], []
    for match in re.finditer(r"<table\b[\s\S]*?</table\s*>", code_masked, flags=re.I):
        previous_tables = len(parser.tables)
        parser.feed(match.group())
        table_positions.extend((match.start(), table) for table in parser.tables[previous_tables:])
        removals.append(match.span())
    original_lines = code_masked.splitlines()
    raw_lines = source.splitlines()
    line_offsets, offset = [], 0
    for line in code_masked.splitlines(keepends=True):
        line_offsets.append(offset)
        offset += len(line)
    table_line_indices = set()
    index = 0
    while index + 1 < len(original_lines):
        headers_vis, divider = _pipe_cells(original_lines[index]), _pipe_cells(original_lines[index + 1])
        if headers_vis and divider and len(headers_vis) == len(divider) and all(re.fullmatch(r":?-{3,}:?", c.replace(" ", "")) for c in divider):
            table_start = line_offsets[index]
            rows = [_pipe_cells(raw_lines[index])]
            table_line_indices.update((index, index + 1))
            index += 2
            while index < len(original_lines) and _pipe_cells(original_lines[index]):
                rows.append(_pipe_cells(raw_lines[index]))
                table_line_indices.add(index)
                index += 1
            table_positions.append((table_start, rows))
        else:
            index += 1
    offset = 0
    for index, line in enumerate(source.splitlines(keepends=True)):
        if index in table_line_indices:
            removals.append((offset, offset + len(line)))
        offset += len(line)
    merged = []
    for a, b in sorted(removals):
        if merged and a <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(merged[-1][1], b)
        else:
            merged.append((a, b))
    parts, cursor = [], 0
    for a, b in merged:
        parts.extend((source[cursor:a], "\n\n"))
        cursor = b
    text = "".join(parts) + source[cursor:]
    text = re.sub(r"\[\^[^\]]+\](?!:)", "", text)
    text = re.sub(r"(?m)^[ \t]*\[\^[^\]]+\]:[ \t]*", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(?m)^[ \t]*(?:#{1,6}[ \t]+|>[ \t]*(?:\[![^\]]+\][ \t]*)?)", "", text)
    text = re.sub(r"(?m)^[ \t]*\[![^\]]+\][ \t]*", "", text)
    text = strip_genuine_html(text)
    units = [p.strip() for p in re.split(r"\n\s*\n", text) if normalize_text(p)]
    tables = [table for _, table in sorted(table_positions, key=lambda item: item[0])]
    return units, tables


def _table_gap_indices(markdown: str) -> list[dict]:
    """Return expected tables paired with the number of prose units preceding each table."""
    text = strip_frontmatter(markdown)
    source = FOOTNOTE_RE.sub("", text)
    spans = list(markdown_spans(source))
    code_masked = "".join(re.sub(r"[^\r\n]", " ", source[a:b]) if kind == "code" else source[a:b] for kind, a, b in spans)
    removals = [(a, b) for kind, a, b in spans if kind in {"code", "math_inline", "math_display"}
                or kind == "link" and source[a:b].startswith("!")]
    parser = _HTMLTables()
    table_positions = []
    for match in re.finditer(r"<table\b[\s\S]*?</table\s*>", code_masked, flags=re.I):
        prev_cnt = len(parser.tables)
        parser.feed(match.group())
        for tbl in parser.tables[prev_cnt:]:
            table_positions.append((match.start(), match.end(), tbl))
        removals.append(match.span())
    original_lines = code_masked.splitlines()
    raw_lines = source.splitlines()
    line_offsets, offset = [], 0
    for line in code_masked.splitlines(keepends=True):
        line_offsets.append(offset)
        offset += len(line)
    table_line_indices = set()
    idx = 0
    while idx + 1 < len(original_lines):
        headers_vis, divider = _pipe_cells(original_lines[idx]), _pipe_cells(original_lines[idx + 1])
        if headers_vis and divider and len(headers_vis) == len(divider) and all(re.fullmatch(r":?-{3,}:?", c.replace(" ", "")) for c in divider):
            t_start = line_offsets[idx]
            rows = [_pipe_cells(raw_lines[idx])]
            table_line_indices.update((idx, idx + 1))
            idx += 2
            while idx < len(original_lines) and _pipe_cells(original_lines[idx]):
                rows.append(_pipe_cells(raw_lines[idx]))
                table_line_indices.add(idx)
                idx += 1
            t_end = line_offsets[idx - 1] + len(original_lines[idx - 1])
            table_positions.append((t_start, t_end, rows))
        else:
            idx += 1

    table_positions.sort(key=lambda item: item[0])
    # Count prose units emitted before each table using the same removal rule as markdown_content.
    all_removals = sorted([*removals, *((line_offsets[i], line_offsets[i] + len(line))
                          for i, line in enumerate(source.splitlines(keepends=True)) if i in table_line_indices)])
    merged = []
    for a, b in all_removals:
        if merged and a <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(merged[-1][1], b)
        else:
            merged.append((a, b))

    def units_before(char_pos: int) -> int:
        seg_parts, cur = [], 0
        for a, b in merged:
            if a >= char_pos:
                break
            seg_parts.extend((source[cur:min(a, char_pos)], "\n\n"))
            cur = min(b, char_pos)
        seg_parts.append(source[cur:char_pos])
        seg = "".join(seg_parts)
        seg = re.sub(r"\[\^[^\]]+\](?!:)", "", seg)
        seg = re.sub(r"(?m)^[ \t]*\[\^[^\]]+\]:[ \t]*", "", seg)
        seg = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", seg)
        seg = re.sub(r"(?m)^[ \t]*(?:#{1,6}[ \t]+|>[ \t]*(?:\[![^\]]+\][ \t]*)?)", "", seg)
        seg = re.sub(r"(?m)^[ \t]*\[![^\]]+\][ \t]*", "", seg)
        seg = strip_genuine_html(seg)
        return len([p for p in re.split(r"\n\s*\n", seg) if normalize_text(p)])

    return [{"unit_index": units_before(start), "rows": rows} for start, _, rows in table_positions]


def audit_text_coverage(reference: str | list[str], target: str, *, max_missing_chars: int = 0) -> dict:
    units = markdown_content(reference)[0] if isinstance(reference, str) else reference
    stream = normalize_text(target)
    cursor, total, matched, missing = 0, 0, 0, []
    normalized = [normalize_text(unit) for unit in units]
    for index, (unit, expected) in enumerate(zip(units, normalized)):
        total += len(expected)
        if not expected:
            continue
        found = stream.find(expected, cursor)
        if found >= 0:
            matched += len(expected)
            cursor = found + len(expected)
            continue
        # Bound alignment by the next intact source unit when available, so a
        # missing paragraph cannot consume the rest of the document.
        limit = min(len(stream), cursor + max(800, len(expected) * 4))
        if index + 1 < len(normalized) and normalized[index + 1]:
            anchor = stream.find(normalized[index + 1], cursor)
            if anchor >= 0:
                limit = min(limit, anchor)
        candidate = stream[cursor:limit]
        matcher = difflib.SequenceMatcher(None, expected, candidate, autojunk=False)
        lost, interleaved, last_end = [], [], 0
        for op, a, b, c, d in matcher.get_opcodes():
            if op == "equal":
                matched += b - a
                last_end = max(last_end, d)
            elif op in {"replace", "delete"}:
                lost.append(expected[a:b])
            elif op == "insert" and 0 < a < len(expected) and any(ch.isalpha() for ch in candidate[c:d]):
                # Math has already split source units. Arbitrary inserted prose
                # inside a unit cannot be used to stitch two unrelated phrases
                # into a false match; numeric page/footnote noise remains OK.
                interleaved.append(candidate[c:d][:100])
        cursor += last_end
        if sum(map(len, lost)) > max_missing_chars or interleaved:
            missing.append({"unit": index + 1, "excerpt": unit[:180], "missing": lost, "unexpected_interleaving": interleaved})
    result = {"status": "fail" if missing else "pass" if total else "not_run", "expected_chars": total,
              "matched_chars": matched, "coverage": matched / total if total else None, "missing": missing}
    if isinstance(reference, str):
        notes = [audit_text_coverage(markdown_content(note)[0], target) for note in footnote_bodies(reference)]
        result["footnotes"] = notes
        if any(note["status"] == "fail" for note in notes):
            result["status"] = "fail"
    return result


def _unit_stream_positions(units: list[str], stream: str) -> list[tuple[int, int]]:
    positions: list[tuple[int, int]] = []
    cursor = 0
    for unit in units:
        expected = normalize_text(unit)
        if not expected:
            positions.append((cursor, cursor))
            continue
        found = stream.find(expected, cursor)
        if found >= 0:
            positions.append((found, found + len(expected)))
            cursor = found + len(expected)
        else:
            positions.append((cursor, cursor))
    return positions


def audit_html_tables(expected_tables: list[list[list[str]]], html_text: str) -> dict:
    """Verify print-stage HTML tables against Markdown logical grids cell-by-cell."""
    parser = _HTMLTables()
    parser.feed(html_text)
    result = audit_table_cells(expected_tables, parser.tables)
    result["html_tables_detected"] = len(parser.tables)
    return result


def audit_pdf_tables(reference_md: str, pdf_doc, stream: str, units: list[str], *, sort: bool = True) -> dict:
    """Verify PDF tables using PyMuPDF page.find_tables() grids + spatial row-band cell matching."""
    table_records = _table_gap_indices(reference_md)
    if not table_records:
        return {"status": "pass", "tables_checked": 0, "cells_checked": 0, "errors": []}

    positions = _unit_stream_positions(units, stream)
    # Build page offset table in normalized stream + collect spatial word bands per page.
    page_ranges: list[tuple[int, int, int]] = []
    pos_cursor = 0
    for page_idx, pg in enumerate(pdf_doc, 1):
        pg_norm = normalize_text(pg.get_text("text", sort=sort))
        start = pos_cursor
        end = pos_cursor + len(pg_norm)
        page_ranges.append((page_idx, start, end))
        pos_cursor = end

    def pages_for_span(a: int, b: int) -> list[int]:
        hits = [pno for pno, s, e in page_ranges if e >= a and s <= b]
        return hits or [1]

    errors: list[dict] = []
    cells_checked = 0
    structured_grids_used = 0
    for tbl_idx, rec in enumerate(table_records, 1):
        u_idx = rec["unit_index"]
        gap_start = positions[u_idx - 1][1] if 0 < u_idx <= len(positions) else 0
        gap_end = positions[u_idx][0] if u_idx < len(positions) else len(stream)
        gap_stream = stream[gap_start:gap_end]
        covered_pages = pages_for_span(gap_start, gap_end)

        # Try structured table grids via PyMuPDF find_tables() first.
        extracted_rows: list[list[str]] = []
        for pno in covered_pages:
            pg = pdf_doc[pno - 1]
            if hasattr(pg, "find_tables"):
                try:
                    found = pg.find_tables()
                    for ft in getattr(found, "tables", []):
                        for row in ft.extract():
                            cleaned = [str(c or "") for c in row]
                            if any(canonical_cell(c) for c in cleaned):
                                extracted_rows.append(cleaned)
                except Exception:
                    pass

        # Collect horizontal y-row clusters of words across the covered pages for multi-line column fallback.
        row_band_streams: list[str] = []
        for pno in covered_pages:
            pg = pdf_doc[pno - 1]
            words = pg.get_text("words", sort=True)
            bands: list[tuple[float, list[str]]] = []
            for w in words:
                y_mid = (w[1] + w[3]) / 2.0
                if bands and abs(y_mid - bands[-1][0]) <= 5.0:
                    bands[-1][1].append(w[4])
                else:
                    bands.append((y_mid, [w[4]]))
            row_band_streams.extend(canonical_cell(" ".join(tokens)) for _, tokens in bands)

        gap_canon = "".join(canonical_cell(pdf_doc[pno - 1].get_text("text", sort=sort)) for pno in covered_pages)
        # Also collect unsorted PDF content-stream text so wrapped table cells are not
        # split mid-sentence by adjacent columns under `sort=True`.
        gap_canon_unsorted = "".join(canonical_cell(pdf_doc[pno - 1].get_text("text", sort=False)) for pno in covered_pages)
        grid_stream = canonical_cell(" ".join(" ".join(r) for r in extracted_rows))
        if extracted_rows:
            structured_grids_used += 1

        row_cursor = 0
        for r_no, row in enumerate(rec["rows"], 1):
            for c_no, cell in enumerate(row, 1):
                exp = canonical_cell(cell)
                exp_norm = normalize_text(cell)
                if not exp and not exp_norm:
                    continue
                cells_checked += 1
                token = exp or exp_norm
                pos = gap_canon.find(token, row_cursor)
                if pos >= 0:
                    row_cursor = pos + len(token)
                    continue
                if gap_canon_unsorted and token in gap_canon_unsorted:
                    continue
                if exp_norm and gap_stream.find(exp_norm) >= 0:
                    continue
                # Fallback 1: check structured PyMuPDF table extraction stream.
                if grid_stream and token in grid_stream:
                    continue
                # Fallback 2: cell wrapped within same multi-line PDF row band(s) inside covered pages.
                tokens = [t for t in (canonical_cell(part) for part in re.split(r"\s+", cell.strip()) if part.strip()) if t]
                if tokens and all(any(tok in band for band in row_band_streams) for tok in tokens):
                    continue
                errors.append({
                    "table": tbl_idx,
                    "row": r_no,
                    "column": c_no,
                    "issue": "missing_or_broken_table_cell",
                    "cell": cell[:120],
                })
    return {
        "status": "fail" if errors else "pass",
        "tables_checked": len(table_records),
        "cells_checked": cells_checked,
        "structured_grids_used": structured_grids_used,
        "errors": errors,
    }


def audit_writing_lines(reference_md: str, *, html_text: str | None = None) -> dict:
    """Count standalone full-width and inline writing blanks in Markdown and compare with rendered HTML."""
    visible = mask_code_and_math(strip_frontmatter(reference_md))
    standalone_md = len(re.findall(r"(?m)^[ \t]*＿{3,}[ \t]*$", visible))
    inline_md = len(re.findall(r"(＿{2,}|(?:\\_){3,}|(?<![A-Za-z0-9_])_{3,}(?![A-Za-z0-9_]))", visible)) - standalone_md
    result: dict = {
        "status": "pass",
        "markdown_standalone": standalone_md,
        "markdown_inline": max(0, inline_md),
        "markdown_total": standalone_md + max(0, inline_md),
    }
    if html_text is not None:
        html_standalone = len(re.findall(r'class="fill-blank-line"', html_text))
        html_inline = len(re.findall(r'class="fill-blank"', html_text))
        html_total = html_standalone + html_inline
        result.update({
            "html_standalone": html_standalone,
            "html_inline": html_inline,
            "html_total": html_total,
        })
        if html_total != result["markdown_total"]:
            result["status"] = "fail"
            result["mismatch"] = {"expected": result["markdown_total"], "actual": html_total}
    return result


def audit_pdf_layout(pdf_doc, reference_md: str) -> dict:
    """Verify PDF has no empty pages, clipped/missing raster images, or lost SVG vectors."""
    empty_pages: list[int] = []
    embedded_images = 0
    vector_pages = 0
    total_drawings = 0
    zero_rect_images = 0
    for idx, pg in enumerate(pdf_doc, 1):
        txt = (pg.get_text("text", sort=True) or "").strip()
        imgs = pg.get_images(full=True)
        drawings = pg.get_drawings() if hasattr(pg, "get_drawings") else []
        embedded_images += len(imgs)
        if drawings:
            vector_pages += 1
            total_drawings += len(drawings)
        if not txt and not imgs and not drawings:
            empty_pages.append(idx)
        for img in imgs:
            rects = pg.get_image_rects(img[0])
            if not rects or any(r.width <= 1.0 or r.height <= 1.0 for r in rects):
                zero_rect_images += 1
    unique_refs = {ref.target for ref in markdown_images(strip_frontmatter(reference_md)) if ref.target}
    svg_refs = {t for t in unique_refs if urlsplit(t).path.lower().endswith(".svg")}
    raster_refs = unique_refs - svg_refs
    errors: list[str] = []
    if empty_pages:
        errors.append(f"Empty PDF pages detected: {empty_pages}")
    if zero_rect_images:
        errors.append(f"Clipped/zero-area PDF images detected: {zero_rect_images}")
    if raster_refs and embedded_images < len(raster_refs):
        errors.append(f"PDF embedded fewer raster images ({embedded_images}) than Markdown raster references ({len(raster_refs)})")
    if svg_refs and total_drawings == 0 and embedded_images < len(unique_refs):
        errors.append(f"Markdown references {len(svg_refs)} SVG figure(s) but PDF contains zero vector drawings and only {embedded_images} raster image(s)")
    return {
        "status": "fail" if errors else "pass",
        "pages": pdf_doc.page_count,
        "empty_pages": empty_pages,
        "markdown_figures": len(unique_refs),
        "markdown_raster_figures": len(raster_refs),
        "markdown_svg_figures": len(svg_refs),
        "pdf_embedded_images": embedded_images,
        "pdf_vector_pages": vector_pages,
        "pdf_vector_drawings": total_drawings,
        "zero_rect_images": zero_rect_images,
        "errors": errors,
    }


def audit_table_cells(expected: list, actual: list) -> dict:
    errors = []
    if len(expected) != len(actual):
        errors.append({"issue": "table_count", "expected": len(expected), "actual": len(actual)})
    for table_index, table in enumerate(expected):
        target = actual[table_index] if table_index < len(actual) else []
        if len(table) != len(target):
            errors.append({"table": table_index + 1, "issue": "row_count", "expected": len(table), "actual": len(target)})
        for r, row in enumerate(table):
            cells = target[r] if r < len(target) else []
            if len(row) != len(cells):
                errors.append({"table": table_index + 1, "row": r + 1, "issue": "column_count"})
            for c, text in enumerate(row):
                value = cells[c] if c < len(cells) else ""
                if canonical_cell(text) != canonical_cell(value):
                    errors.append({"table": table_index + 1, "row": r + 1, "column": c + 1,
                                   "issue": "cell_content", "expected": text, "actual": value})
    return {"status": "fail" if errors else "pass", "tables_checked": len(expected), "errors": errors}


def _xml_text(node) -> str:
    if node.tag in {W + "t", M + "t"}:
        return node.text or ""
    if node.tag == M + "chr":
        return node.get(M + "val", "")
    return ("√" if node.tag == M + "rad" else "") + "".join(_xml_text(child) for child in node)


def docx_streams(path: Path) -> tuple[str, list]:
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
        lines, tables = [], []
        numbering, counters = {}, {}
        if "word/numbering.xml" in archive.namelist():
            numroot = ET.fromstring(archive.read("word/numbering.xml"))
            abstracts = {el.get(W + "abstractNumId"): el for el in numroot.findall("w:abstractNum", NS)}
            for num in numroot.findall("w:num", NS):
                ref = num.find("w:abstractNumId", NS)
                abstract = abstracts.get(ref.get(W + "val")) if ref is not None else None
                if abstract is None:
                    continue
                for lvl in abstract.findall("w:lvl", NS):
                    fmt, start = lvl.find("w:numFmt", NS), lvl.find("w:start", NS)
                    level = lvl.get(W + "ilvl", "0")
                    override = num.find(f"w:lvlOverride[@w:ilvl='{level}']/w:startOverride", NS)
                    numbering[num.get(W + "numId"), level] = (fmt.get(W + "val") if fmt is not None else None,
                        int(override.get(W + "val")) if override is not None else int(start.get(W + "val")) if start is not None else 1)
        for node in root.find("w:body", NS):
            if node.tag == W + "p":
                text = _xml_text(node)
                style = node.find("w:pPr/w:pStyle", NS)
                heading = re.fullmatch(r"Heading([1-6])", style.get(W + "val", "")) if style is not None else None
                if heading:
                    text = "#" * int(heading[1]) + " " + text
                numid, level = node.find("w:pPr/w:numPr/w:numId", NS), node.find("w:pPr/w:numPr/w:ilvl", NS)
                if numid is not None:
                    key = numid.get(W + "val"), level.get(W + "val", "0") if level is not None else "0"
                    fmt, start = numbering.get(key, (None, 1))
                    if fmt == "decimal":
                        counters[key] = counters.get(key, start - 1) + 1
                        text = f"{counters[key]}. {text}"
                    elif fmt in {"upperLetter", "lowerLetter"}:
                        counters[key] = counters.get(key, start - 1) + 1
                        text = f"{chr((65 if fmt == 'upperLetter' else 97) + counters[key] - 1)}. {text}"
                lines.append(text)
            elif node.tag == W + "tbl":
                rows, previous = [], []
                for row in node.findall("w:tr", NS):
                    cells = []
                    for cell in row.findall("w:tc", NS):
                        span = cell.find("w:tcPr/w:gridSpan", NS)
                        width = int(span.get(W + "val")) if span is not None else 1
                        merge = cell.find("w:tcPr/w:vMerge", NS)
                        value = _xml_text(cell)
                        if merge is not None and merge.get(W + "val", "continue") == "continue" and len(previous) > len(cells):
                            value = previous[len(cells)]
                        cells.extend([value] * width)
                    rows.append(cells)
                    previous = cells
                tables.append(rows)
        if "word/footnotes.xml" in archive.namelist():
            notes = ET.fromstring(archive.read("word/footnotes.xml"))
            lines.extend(_xml_text(note) for note in notes if int(note.get(W + "id", "0")) > 0)
        return "\n\n".join(lines), tables


def audit_docx_package(path: Path) -> dict:
    errors = []
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                errors.append("Duplicate ZIP members")
            bad_crc = archive.testzip()
            if bad_crc:
                errors.append(f"ZIP CRC failure: {bad_crc}")
            for required in ("[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml"):
                if required not in names:
                    errors.append(f"Missing DOCX part: {required}")
            xml = {name: ET.fromstring(archive.read(name)) for name in names if name.endswith((".xml", ".rels"))}
            styles = xml.get("word/styles.xml")
            style_ids = [s.get(W + "styleId") for s in styles if s.tag == W + "style"] if styles is not None else []
            if len(style_ids) != len(set(style_ids)):
                errors.append("Duplicate style definitions")
            relationships = {}
            for name, root in xml.items():
                if not name.endswith(".rels"):
                    continue
                part_dir = posixpath.dirname(posixpath.dirname(name))
                owner = posixpath.join(part_dir, posixpath.basename(name)[:-5]) if name != "_rels/.rels" else ""
                ids = []
                for relation in root:
                    rel_id, target = relation.get("Id"), relation.get("Target", "")
                    ids.append(rel_id)
                    if relation.get("TargetMode") != "External":
                        target_path = unquote(urlsplit(target).path)
                        resolved = posixpath.normpath(posixpath.join(part_dir, target_path)) if not target_path.startswith("/") else target_path.lstrip("/")
                        if resolved.startswith("../") or resolved not in names:
                            errors.append(f"Dangling relationship: {name}:{rel_id} -> {target}")
                if len(ids) != len(set(ids)):
                    errors.append(f"Duplicate relationship IDs: {name}")
                relationships[owner] = set(ids)
            for name, root in xml.items():
                if not name.startswith("word/") or name.endswith(".rels"):
                    continue
                for node in root.iter():
                    if node.tag in {W + key for key in ("pStyle", "rStyle", "tblStyle", "basedOn", "next", "link")} and node.get(W + "val") not in style_ids:
                        errors.append(f"Undefined style {node.get(W + 'val')}: {name}")
                    for key, value in node.attrib.items():
                        if key in {R + "id", R + "embed", R + "link"} and value not in relationships.get(name, set()):
                            errors.append(f"Missing relationship {value}: {name}")
            doc = xml.get("word/document.xml")
            if doc is not None:
                for kind in ("footnote", "endnote"):
                    refs = {el.get(W + "id") for el in doc.iter(W + kind + "Reference")}
                    notes = xml.get(f"word/{kind}s.xml")
                    note_ids = [n.get(W + "id") for n in notes] if notes is not None else []
                    if len(note_ids) != len(set(note_ids)):
                        errors.append(f"Duplicate {kind} IDs")
                    if refs - set(note_ids):
                        errors.append(f"Missing {kind} definitions: {sorted(refs - set(note_ids))}")
                    if refs and not any(rel.get("Type", "").endswith("/" + kind + "s") for rel in xml.get("word/_rels/document.xml.rels", [])):
                        errors.append(f"Missing {kind} relationship")
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, ET.ParseError) as exc:
        errors.append(f"Unreadable DOCX package: {exc}")
    return {"status": "fail" if errors else "pass", "errors": sorted(set(errors))}


def _exercise_items(text: str) -> tuple[list[dict], list[dict]]:
    items, errors, current, previous = [], [], None, None
    for line, (raw, visible) in enumerate(zip(text.splitlines(), mask_code_and_math(text).splitlines()), 1):
        if raw.strip() and not visible.strip():
            continue
        raw = raw.replace("**", "")
        if re.match(r"^\s*#{1,6}\s", raw):
            previous = None
            current = None
            continue
        label = re.match(r"^\s*(\d{1,4})[.．]\s*(?:【(?:答案|解答|解析)】|(?:答案|解答|解析)[:：])\s*(.*)$", raw)
        compact = re.fullmatch(rf"\s*(\d{{1,4}})[.．]\s*({ANSWER_VALUE}(?:\s+{ANSWER_VALUE})*)\s*", raw)
        if label or compact:
            answer_line = label or compact
            question = next((item for item in reversed(items) if item["number"] == int(answer_line[1])), None)
            if question is not None:
                current = question
                current["answer_started"] = True
                current["answer"] += answer_line[2]
                continue
        match = re.match(r"^\s*(\d{1,4})[.．]\s*(.*)$", raw)
        if match:
            number = int(match[1])
            if previous is not None and number != previous + 1:
                errors.append({"issue": "numbering_gap", "line": line, "item": len(items), "previous": previous, "actual": number})
            current = {"number": number, "stem": match[2], "options": [], "answer": "", "answer_started": False}
            items.append(current)
            previous = number
        elif current is not None:
            option = re.match(r"^\s*([A-H])[.．、)]\s*(.+)$", raw)
            if option:
                current["options"].extend(re.findall(r"(?:^|\s)([A-H])[.．、)]\s*", raw))
            else:
                answer = re.match(r"^\s*(?:>\s*\[!(?:answer|solution)\]|【(?:答案|解答|解析)】|(?:answer|solution|答案|解答|解析)\s*[:：])\s*(.*)", raw, re.I)
                if answer:
                    current["answer_started"] = True
                    current["answer"] = answer[1]
                elif raw.strip():
                    if current["answer_started"]:
                        current["answer"] += " " + raw.strip().lstrip("> ")
                    elif not current["options"] and not raw.lstrip().startswith("#"):
                        current["stem"] += " " + raw.strip()
    for item in items:
        if item["options"] and item["options"] != [chr(65 + i) for i in range(len(item["options"]))]:
            errors.append({"issue": "option_sequence", "number": item["number"], "actual": item["options"]})
    return items, errors


def audit_structure(reference: str, target: str) -> dict:
    expected, reference_errors = _exercise_items(reference)
    actual, errors = _exercise_items(target)
    reference_gaps = {e.get("item") for e in reference_errors if e["issue"] == "numbering_gap"}
    def expected_section_reset(error):
        index = error.get("item", 0)
        return (error["issue"] == "numbering_gap" and 0 < index < len(expected) and index not in reference_gaps
                and expected[index]["number"] == error["actual"] and expected[index - 1]["number"] == error["previous"])
    errors = [error for error in errors if not expected_section_reset(error)]
    errors = [{**e, "stream": "reference"} for e in reference_errors] + [{**e, "stream": "target"} for e in errors]
    if [v["number"] for v in expected] != [v["number"] for v in actual]:
        errors.append({"issue": "question_sequence_changed", "expected": [v["number"] for v in expected], "actual": [v["number"] for v in actual]})
    for index, item in enumerate(expected):
        if index >= len(actual) or actual[index]["number"] != item["number"]:
            continue
        other = actual[index]
        if not normalize_text(other["stem"]):
            errors.append({"issue": "missing_stem", "number": item["number"]})
        if item["options"] != other["options"]:
            errors.append({"issue": "option_pairing", "number": item["number"], "expected": item["options"], "actual": other["options"]})
        if item["answer"] and not other["answer"]:
            errors.append({"issue": "missing_answer", "number": item["number"]})
    return {"status": "fail" if errors else "pass" if expected else "not_run", "questions_checked": len(expected), "errors": errors}


def audit_deliverables(md: Path, *, pdf: Path | None = None, docx: Path | None = None,
                       text: Path | None = None, html: Path | None = None,
                       profile: str = "default", check_numbering: bool = False,
                       binding_base: Path | None = None, check_duplicate_captions: bool = False,
                       figure_metadata=None, layout: str = "single-column",
                       svg_dir: Path | None = None) -> dict:
    reference = strip_frontmatter(read_utf8(md))
    units, expected_tables = markdown_content(reference)
    base = binding_base or md.parent
    inputs = {
        "markdown": md,
        **({"pdf": pdf} if pdf else {}),
        **({"docx": docx} if docx else {}),
        **({"html": html} if html else {}),
        **({"text": text} if text else {}),
    }
    report = {"schema_version": "1.1", "generated_at": now_iso(), "profile": profile,
              "layout": layout,
              "inputs": {name: {"path": Path(os.path.relpath(path.resolve(), base.resolve())).as_posix(), "sha256": sha256_file(path),
                                  "bytes": path.stat().st_size} for name, path in inputs.items()}, "checks": {}}
    checks = report["checks"]
    if check_duplicate_captions or profile == "question-bank":
        advisories = duplicate_caption_advisories(reference, figure_metadata)
        checks["duplicate_captions"] = {"status": "warn" if advisories else "pass", "advisories": advisories,
                                        "note": "Advisory only; inspect source/crop before editing captions."}
    html_text = read_utf8(html) if html else None
    if html_text is not None:
        checks["html_tables"] = audit_html_tables(expected_tables, html_text)
    checks["writing_lines"] = audit_writing_lines(reference, html_text=html_text)
    streams = {}
    precomputed_prose: dict[str, dict] = {}
    if pdf:
        import pymupdf
        with pymupdf.open(pdf) as document:
            sorted_stream = "\n\n".join(page.get_text("text", sort=True) for page in document)
            sorted_cov = audit_text_coverage(units, sorted_stream)
            use_unsorted = False
            chosen_stream = sorted_stream
            chosen_cov = sorted_cov
            if sorted_cov["status"] == "fail":
                unsorted_stream = "\n\n".join(page.get_text("text", sort=False) for page in document)
                unsorted_cov = audit_text_coverage(units, unsorted_stream)
                if unsorted_cov["status"] == "pass" or (
                    (len(unsorted_cov["missing"]), -(unsorted_cov["coverage"] or 0.0))
                    < (len(sorted_cov["missing"]), -(sorted_cov["coverage"] or 0.0))
                ):
                    use_unsorted = True
                    chosen_stream = unsorted_stream
                    chosen_cov = unsorted_cov
            stream_order = "content_stream" if use_unsorted else "sorted"
            chosen_cov["stream_order"] = stream_order
            streams["pdf"] = chosen_stream
            precomputed_prose["pdf"] = chosen_cov
            checks["pdf_tables"] = audit_pdf_tables(
                reference, document, normalize_text(chosen_stream), units, sort=not use_unsorted
            )
            checks["pdf_tables"]["stream_order"] = stream_order
            checks["pdf_layout"] = audit_pdf_layout(document, reference)
    if docx:
        checks["docx_package"] = audit_docx_package(docx)
        if checks["docx_package"]["status"] == "pass":
            streams["docx"], actual_tables = docx_streams(docx)
            checks["docx_tables"] = audit_table_cells(expected_tables, actual_tables)
    if text:
        streams["text"] = read_utf8(text)
    for name, stream in streams.items():
        checks[name + "_prose"] = precomputed_prose[name] if name in precomputed_prose else audit_text_coverage(units, stream)
        notes = [audit_text_coverage(markdown_content(note)[0], stream) for note in footnote_bodies(reference)]
        if notes:
            checks[name + "_footnotes"] = {"status": "fail" if any(note["status"] == "fail" for note in notes) else "pass", "notes": notes}
        if profile in {"exercise", "question-bank"} or check_numbering:
            checks[name + "_structure"] = audit_structure(reference, stream)
    if not (profile in {"exercise", "question-bank"} or check_numbering):
        checks["structure"] = {"status": "not_run", "note": "Opt in with --profile question-bank (legacy: exercise) or --check-numbering."}
    checks["latex_residue"] = _latex_residue_check(reference)
    table_dollar_hits = scan_html_table_dollars(reference)
    checks["html_table_dollars"] = {"status": "fail" if table_dollar_hits else "pass",
                                    "count": len(table_dollar_hits), "hits": table_dollar_hits}
    svg_candidates: list[Path] = []
    seen_svgs: set[Path] = set()
    if svg_dir is not None and svg_dir.is_dir():
        for sp in sorted(svg_dir.glob("*.svg")):
            rp = sp.resolve()
            if rp not in seen_svgs:
                seen_svgs.add(rp)
                svg_candidates.append(sp)
    for ref in markdown_images(reference):
        if not ref.target:
            continue
        target_path = urlsplit(ref.target).path
        if target_path.lower().endswith(".svg") and not re.match(r"^(?:https?:|data:|//)", ref.target, re.I):
            sp = (md.parent / unquote(target_path)).resolve()
            if sp.is_relative_to(md.parent.resolve()) and sp.is_file() and sp not in seen_svgs:
                seen_svgs.add(sp)
                svg_candidates.append(sp)
    if svg_candidates:
        checks["svg_compatibility"] = scan_svg_compatibility(svg_candidates)
    # Advisory hygiene check for deliverable purity (verbose VLM alt text, internal OCR engine debug leaks)
    purity_advisories: list[dict] = []
    for ref in markdown_images(reference):
        if "\n" in ref.alt or len(ref.alt) > 100 or any(tok in ref.alt for tok in ("这幅图展示", "可能用于讲解", "主要特征包括")):
            purity_advisories.append({"line": reference.count("\n", 0, ref.start) + 1, "issue": "verbose_or_multiline_image_alt", "target": ref.target, "len": len(ref.alt)})
    no_fences = _FENCED_CODE_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), reference)
    for dbg_tok in ("PaddleOCR-VL", "Xiaomi OCR", "死循环截断", "救场恢复", "B1 模式"):
        for dm in re.finditer(re.escape(dbg_tok), no_fences):
            purity_advisories.append({"line": reference.count("\n", 0, dm.start()) + 1, "issue": "internal_ocr_telemetry_in_deliverable", "token": dbg_tok})
    if purity_advisories:
        checks["deliverable_purity"] = {"status": "warn", "count": len(purity_advisories), "advisories": purity_advisories}
    # Dual-column vocabulary books / card layouts cannot be compared by a single
    # linear text stream or per-table DOM. In those opt-in modes the structural
    # checks are advisory (visually verifiable) instead of hard failures; the
    # default single-column mode keeps them blocking.
    if layout != "single-column":
        structural_names = {"html_tables", "pdf_tables", "docx_tables"}
        for name, check in checks.items():
            if check.get("status") == "fail" and (name.endswith("_prose") or name.endswith("_tables") or name in structural_names):
                check["status"] = "warn"
                check.setdefault("note", "multi-column/card layout: linear/structural comparison is advisory; verify the rendered output visually.")
    measured = [c["status"] for name, c in checks.items() if name != "structure"]
    report["status"] = "fail" if "fail" in measured else "degraded" if not measured or "not_run" in measured else "warn" if "warn" in measured else "pass"
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--md", required=True, type=Path)
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--docx", type=Path)
    parser.add_argument("--html", type=Path, help="Optional print-stage HTML to check exact table topology and rendered fill-blank spans")
    parser.add_argument("--text", type=Path, help="Additional UTF-8 text stream to audit")
    parser.add_argument("--profile", choices=("default", "question-bank", "general", "exercise"), default="default", help="Question structure is opt-in; general/exercise remain compatible aliases")
    parser.add_argument("--check-numbering", action="store_true")
    parser.add_argument("--check-duplicate-captions", action="store_true")
    parser.add_argument("--figure-meta-json", type=Path)
    parser.add_argument("--svg-dir", type=Path, help="Optional SVG directory to scan for forbidden tags (<marker>/<pattern>/<script>), white backgrounds, and stroke-dasharray.")
    parser.add_argument("--layout", choices=("single-column", "multi-column", "card"), default="single-column",
                        help="Set multi-column/card for vocabulary books and card layouts: structural coverage/table checks report warn (verify visually) instead of hard fail.")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if not (args.pdf or args.docx or args.text):
        parser.error("Provide at least one of --pdf, --docx, or --text")
    protected_outs = {p.resolve() for p in (args.md, args.pdf, args.docx, args.html, args.text, args.figure_meta_json) if p}
    if args.svg_dir and args.svg_dir.is_dir():
        protected_outs.update(sp.resolve() for sp in args.svg_dir.glob("*.svg"))
    if args.out and args.out.resolve() in protected_outs:
        parser.error("--out must not overwrite an audit input")
    report = audit_deliverables(args.md, pdf=args.pdf, docx=args.docx, text=args.text, html=args.html,
                                profile=args.profile, check_numbering=args.check_numbering,
                                check_duplicate_captions=args.check_duplicate_captions,
                                figure_metadata=json.loads(read_utf8(args.figure_meta_json)) if args.figure_meta_json else None,
                                layout=args.layout,
                                svg_dir=args.svg_dir,
                                binding_base=args.out.resolve().parent if args.out else args.md.resolve().parent)
    serialized = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(serialized, encoding="utf-8")
    print(serialized, end="")
    return 1 if report["status"] == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())
