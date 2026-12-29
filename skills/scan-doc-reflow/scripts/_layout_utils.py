#!/usr/bin/env python3
"""Layout geometry & OCR block normalization helpers for scan-doc-reflow.

Provides:
- ``detect_fill_blank_rules``: pixel-level horizontal writing-rule scanner on
  scanned PDFs, distinguishing standalone writing blanks from inline underlines
  and table borders without heavy CV dependencies.
- ``normalize_paddleocr_blocks`` & ``detect_cross_page_tables``: preserves every
  OCR layout block (including headers/footers omitted from per-page Markdown)
  and flags adjacent cross-page table continuation candidates.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)


def _norm_compact(text: str) -> str:
    return re.sub(r"\s+", "", html.unescape(text or "")).casefold()


def _longest_dark_span_bounds(row: bytes | memoryview, width: int, threshold: int, max_gap: int = 3) -> tuple[int, int, int]:
    """Measure longest dark horizontal span (length, x0, x1) in a grayscale scanline."""
    best = 0
    best_x0 = 0
    best_x1 = 0
    start = -1
    last_dark = -1
    gap = 0
    for x in range(width):
        if row[x] < threshold:
            if start < 0:
                start = x
            last_dark = x
            gap = 0
            span = last_dark - start + 1
            if span > best:
                best = span
                best_x0 = start
                best_x1 = last_dark
        elif start >= 0:
            gap += 1
            if gap > max_gap:
                start = -1
                gap = 0
    return best, best_x0, best_x1


def _band_ink_density(samples: bytes | memoryview, stride: int, y_start: int, y_end: int,
                      x0: int, x1: int, threshold: int) -> float:
    if stride <= 0:
        return 0.0
    height = len(samples) // stride
    y0 = max(0, min(height, y_start))
    y1 = max(y0, min(height, y_end))
    cx0 = max(0, min(stride, x0))
    cx1 = max(cx0, min(stride, x1))
    if y1 <= y0 or cx1 <= cx0:
        return 0.0
    dark = 0
    total = (y1 - y0) * (cx1 - cx0)
    for y in range(y0, y1):
        row = samples[y * stride:(y + 1) * stride]
        for x in range(cx0, cx1):
            if row[x] < threshold:
                dark += 1
    return dark / total if total else 0.0


def _has_vertical_grid_walls(samples: bytes | memoryview, stride: int, width: int, height: int,
                             b0: int, b1: int, sx0: int, sx1: int, dpi: int, threshold: int) -> bool:
    """Return True when vertical table grid strokes intersect/bound this horizontal stroke."""
    vert_probe = max(12, int(dpi * 0.12))
    min_hits = max(10, int(vert_probe * 0.85))
    check_up = b0 >= vert_probe
    check_down = (b1 + 1 + vert_probe) <= height
    if not (check_up or check_down):
        return False

    wall_xs: list[int] = []
    scan_x0 = max(0, sx0 - 4)
    scan_x1 = min(width - 1, sx1 + 4)
    for x in range(scan_x0, scan_x1 + 1):
        up_hits = sum(1 for y in range(b0 - vert_probe, b0) if samples[y * stride + x] < threshold) if check_up else 0
        down_hits = sum(1 for y in range(b1 + 1, b1 + 1 + vert_probe) if samples[y * stride + x] < threshold) if check_down else 0
        if up_hits >= min_hits or down_hits >= min_hits:
            wall_xs.append(x)

    clusters = 0
    prev_x = -999
    for x in wall_xs:
        if x - prev_x > 4:
            clusters += 1
        prev_x = x
    return clusters >= 2


def detect_fill_blank_rules(pdf_path: Path, pages: list[int] | None = None, *,
                            dpi: int = 150, min_width_ratio: float = 0.45,
                            max_thickness_px: int = 10, dark_threshold: int = 185) -> dict:
    """Detect standalone full/half-width horizontal writing rules on scanned PDF pages."""
    import pymupdf

    pdf_path = Path(pdf_path).resolve()
    results = []
    total_rules = 0
    with pymupdf.open(str(pdf_path)) as doc:
        target_pages = pages if pages is not None else list(range(1, doc.page_count + 1))
        for page_no in target_pages:
            if not 1 <= page_no <= doc.page_count:
                raise ValueError(f"Page number out of range (1..{doc.page_count}): {page_no}")
            pix = doc[page_no - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
            w, h, stride = pix.width, pix.height, pix.stride
            samples = memoryview(pix.samples)
            min_span = max(30, int(w * min_width_ratio))

            # Identify scanlines containing a wide contiguous horizontal stroke and track bounds.
            rule_rows: list[tuple[int, int, int]] = []
            for y in range(h):
                row = samples[y * stride:y * stride + w]
                span_len, sx0, sx1 = _longest_dark_span_bounds(row, w, dark_threshold)
                if span_len >= min_span:
                    rule_rows.append((y, sx0, sx1))

            # Group adjacent rows into candidate horizontal strokes.
            bands: list[tuple[int, int, int, int]] = []
            for y, sx0, sx1 in rule_rows:
                if bands and y <= bands[-1][1] + 2:
                    pb0, _, px0, px1 = bands[-1]
                    bands[-1] = (pb0, y, min(px0, sx0), max(px1, sx1))
                else:
                    bands.append((y, y, sx0, sx1))

            x0, x1 = int(w * 0.10), int(w * 0.90)
            y_ratios: list[float] = []
            quiet_pad = max(4, dpi // 30)
            gap_pad = max(2, dpi // 75)
            for b0, b1, sx0, sx1 in bands:
                thickness = b1 - b0 + 1
                if thickness > max_thickness_px:
                    continue
                if _has_vertical_grid_walls(samples, stride, w, h, b0, b1, sx0, sx1, dpi, dark_threshold):
                    continue
                above = _band_ink_density(samples, stride, b0 - gap_pad - quiet_pad, b0 - gap_pad, x0, x1, dark_threshold)
                below = _band_ink_density(samples, stride, b1 + gap_pad + 1, b1 + gap_pad + 1 + quiet_pad, x0, x1, dark_threshold)
                # Genuine standalone answer rules have quiet open bands immediately above & below,
                # whereas table grid rules have intersecting vertical cell dividers or tight text.
                if above < 0.08 and below < 0.08:
                    y_ratios.append(round(((b0 + b1) / 2.0) / h, 4))

            total_rules += len(y_ratios)
            results.append({"pdf_page": page_no, "rule_count": len(y_ratios), "y_ratios": y_ratios})

    return {
        "schema_version": "1.0",
        "pdf": pdf_path.name,
        "dpi": dpi,
        "pages": results,
        "total_rules": total_rules,
    }


class _FirstRowCols(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._colspan = 1

    def handle_starttag(self, tag, attrs):
        attr_map = dict(attrs)
        if tag == "tr" and self._row is None:
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            self._cell = []
            try:
                self._colspan = max(1, int(attr_map.get("colspan", 1)))
            except ValueError:
                self._colspan = 1

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self._cell is not None and self._row is not None:
            txt = "".join(self._cell).strip()
            self._row.extend([txt] * self._colspan)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None


def _table_signature(content: str) -> tuple[int, list[str]]:
    """Return (column_count, first_row_normalized_cells) for HTML or pipe tables."""
    if "<table" in content.lower():
        parser = _FirstRowCols()
        try:
            parser.feed(content)
        except Exception:
            return 0, []
        if parser.rows:
            cols = max(len(r) for r in parser.rows)
            head = [_norm_compact(c) for c in parser.rows[0]]
            return cols, head
        return 0, []
    lines = [ln.strip() for ln in content.splitlines() if ln.strip() and "|" in ln]
    if lines:
        raw_line = re.sub(r"^\||(?<!\\)\|$", "", lines[0])
        first_cells = [c.strip() for c in re.split(r"(?<!\\)\|", raw_line)]
        return len(first_cells), [_norm_compact(c) for c in first_cells]
    return 0, []


def _is_table_block(block: dict) -> bool:
    label = str(block.get("block_label") or "").lower()
    content = str(block.get("content") or "")
    if label == "table" or "<table" in content.lower():
        return True
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    return len(lines) >= 2 and all("|" in ln for ln in lines[:2])


def detect_cross_page_tables(normalized_blocks: list[dict]) -> list[dict]:
    """Flag consecutive pages where a trailing table continues at the top of the next page."""
    by_page: dict[int, list[dict]] = {}
    for blk in normalized_blocks:
        by_page.setdefault(int(blk["source_pdf_page"]), []).append(blk)

    ignored_edges = {"header", "footer", "number", "page_number", "footnote"}
    candidates: list[dict] = []
    pages = sorted(by_page)
    for page_no in pages:
        if (page_no + 1) not in by_page:
            continue
        left_content = [b for b in by_page[page_no] if str(b.get("block_label") or "").lower() not in ignored_edges]
        right_content = [b for b in by_page[page_no + 1] if str(b.get("block_label") or "").lower() not in ignored_edges]
        if not left_content or not right_content:
            continue
        left_last, right_first = left_content[-1], right_content[0]
        if not (_is_table_block(left_last) and _is_table_block(right_first)):
            continue
        left_cols, left_head = _table_signature(str(left_last.get("content") or ""))
        right_cols, right_head = _table_signature(str(right_first.get("content") or ""))
        if left_cols and right_cols and left_cols != right_cols:
            continue
        header_repeated = bool(left_head and right_head and left_head == right_head)
        confidence = "high" if (left_cols and left_cols == right_cols) or header_repeated else "medium"
        candidates.append({
            "left_pdf_page": page_no,
            "right_pdf_page": page_no + 1,
            "left_printed_page": left_last.get("printed_page"),
            "right_printed_page": right_first.get("printed_page"),
            "left_cols": left_cols,
            "right_cols": right_cols,
            "header_repeated": header_repeated,
            "confidence": confidence,
            "reason": "consecutive_page_boundary_tables",
        })
    return candidates


def normalize_paddleocr_blocks(raw_records: list[dict], page_provenance: list[dict],
                               page_markdowns: dict[int, str] | None = None) -> tuple[list[dict], list[dict]]:
    """Normalize raw PaddleOCR-VL layout blocks so headers/footers omitted from Markdown are preserved."""
    items: list[dict] = []
    for obj in raw_records:
        res_block = obj.get("result", obj) if isinstance(obj, dict) else {}
        layout_results = res_block.get("layoutParsingResults")
        if isinstance(layout_results, list):
            items.extend(layout_results)

    normalized: list[dict] = []
    for idx, ref in enumerate(page_provenance):
        item = items[idx] if idx < len(items) and isinstance(items[idx], dict) else {}
        src_page = int(ref["source_pdf_page"])
        md_page = (page_markdowns or {}).get(src_page)
        if md_page is None:
            md_obj = item.get("markdown", {})
            md_page = md_obj.get("text", "") if isinstance(md_obj, dict) else str(md_obj or "")
        md_norm = _norm_compact(md_page)

        pruned = item.get("prunedResult") if isinstance(item.get("prunedResult"), dict) else {}
        parsing_res = pruned.get("parsing_res_list") if isinstance(pruned.get("parsing_res_list"), list) else []
        if parsing_res:
            for b_idx, raw_blk in enumerate(parsing_res):
                if not isinstance(raw_blk, dict):
                    continue
                content = str(raw_blk.get("block_content") or "")
                probe = _norm_compact(content)[:80]
                in_md = bool(probe and probe in md_norm) if md_norm else True
                normalized.append({
                    "part_id": ref["part_id"],
                    "local_page": int(ref["local_page"]),
                    "source_pdf_page": src_page,
                    "printed_page": ref.get("printed_page"),
                    "block_index": b_idx,
                    "block_id": f"{ref['part_id']}:p{ref['local_page']}:layout{b_idx}",
                    "block_label": str(raw_blk.get("block_label") or "text"),
                    "block_bbox": raw_blk.get("block_bbox"),
                    "content": content,
                    "in_page_markdown": in_md,
                })
        elif md_page.strip():
            for b_idx, para in enumerate([p.strip() for p in re.split(r"\n\s*\n", md_page) if p.strip()]):
                normalized.append({
                    "part_id": ref["part_id"],
                    "local_page": int(ref["local_page"]),
                    "source_pdf_page": src_page,
                    "printed_page": ref.get("printed_page"),
                    "block_index": b_idx,
                    "block_id": f"{ref['part_id']}:p{ref['local_page']}:b{b_idx}",
                    "block_label": "table" if ("<table" in para.lower() or para.lstrip().startswith("|")) else "text",
                    "block_bbox": None,
                    "content": para,
                    "in_page_markdown": True,
                })

    candidates = detect_cross_page_tables(normalized)
    return normalized, candidates


def main() -> int:
    parser = argparse.ArgumentParser(description="Detect standalone horizontal writing blanks in a scanned PDF.")
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--pages", default=None, help="Optional comma-separated 1-based page numbers or ranges (e.g. 57-58,71)")
    parser.add_argument("--dpi", type=int, default=150)
    parser.add_argument("--out", type=Path, help="Optional UTF-8 JSON output path")
    args = parser.parse_args()

    selected: list[int] | None = None
    if args.pages:
        selected = []
        for token in args.pages.split(","):
            token = token.strip()
            if "-" in token:
                a, b = token.split("-", 1)
                selected.extend(range(int(a), int(b) + 1))
            elif token:
                selected.append(int(token))

    report = detect_fill_blank_rules(args.pdf, pages=selected, dpi=args.dpi)
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
