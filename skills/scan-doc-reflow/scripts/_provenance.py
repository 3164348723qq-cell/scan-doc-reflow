"""Provider-neutral page provenance and explicit, loss-averse block assembly.

Pages are one-based; reading_order is zero-based within a source PDF page.
Merges are opt-in ID pairs. Input direction never determines head/tail order.
"""
from __future__ import annotations

import copy
import re

from _markdown import markdown_spans


def resolve_page_map(page_count: int, *, start_page: int = 1, page_map=None,
                     part_id: str = "part-1") -> list[dict]:
    if type(start_page) is not int or start_page < 1 or type(page_count) is not int or page_count < 0:
        raise ValueError("Page counts/offsets must be nonnegative/positive integers")
    if not isinstance(part_id, str) or not part_id.strip():
        raise ValueError("part_id must be a nonempty string")
    if isinstance(page_map, dict) and "pages" in page_map:
        page_map = page_map["pages"]
    if isinstance(page_map, dict):
        if set(page_map) != {str(i) for i in range(1, page_count + 1)}:
            raise ValueError("Page map must cover every local page exactly once")
        page_map = [page_map[str(i)] for i in range(1, page_count + 1)]
    if page_map is None:
        page_map = list(range(start_page, start_page + page_count))
    if not isinstance(page_map, list) or len(page_map) != page_count:
        raise ValueError("Page map length must match the extracted page count")
    result, seen = [], set()
    for local, item in enumerate(page_map, 1):
        item = copy.deepcopy(item) if isinstance(item, dict) else {"source_pdf_page": item}
        source = item.get("source_pdf_page")
        if type(source) is not int or source < 1 or source in seen:
            raise ValueError("source_pdf_page must be a unique positive integer within a part")
        if item.get("local_page", local) != local:
            raise ValueError("Page map entries must be in local_page order")
        printed = item.get("printed_page")
        if printed is not None and (not isinstance(printed, (str, int)) or isinstance(printed, bool)):
            raise ValueError("printed_page must be a string, integer, or null")
        entry_part = item.get("part_id", part_id)
        if not isinstance(entry_part, str) or not entry_part.strip():
            raise ValueError("part_id must be a nonempty string")
        result.append({"part_id": entry_part, "local_page": local,
                       "source_pdf_page": source, "printed_page": printed})
        seen.add(source)
    return result


def fragment_blocks(markdown: str, page_ref: dict) -> list[dict]:
    """Split only blank paragraph boundaries outside code/math; preserve text."""
    protected = [(a, b) for kind, a, b in markdown_spans(markdown) if kind in {"code", "math_display", "math_inline"}]
    starts, cursor = [], 0
    for match in re.finditer(r"\r?\n[ \t]*\r?\n", markdown):
        if not any(a <= match.start() < b for a, b in protected):
            starts.append((cursor, match.start()))
            cursor = match.end()
    starts.append((cursor, len(markdown)))
    blocks = []
    for a, b in starts:
        text = markdown[a:b]
        if not text.strip():
            continue
        order = len(blocks)
        ref = {**page_ref, "block_id": f"{page_ref['part_id']}:p{page_ref['local_page']}:b{order}", "reading_order": order}
        blocks.append({**ref, "text": text, "kind": boundary_kind(text), "source_ref": [ref]})
    return blocks


def boundary_kind(text: str) -> str:
    if re.search(r"(?m)^\s*#{1,6}\s+", text):
        return "heading"
    if re.search(r"(?m)^\s*(?:`{3,}|~{3,})", text):
        return "code"
    if re.search(r"(?im)^\s*(?:>\s*\[!(?:answer|solution)\]|(?:answer|solution|答案|解答)\s*[:：])", text):
        return "answer"
    return "prose"


def _references(block: dict) -> list[dict]:
    refs = block.get("source_ref", [block])
    if isinstance(refs, dict):
        refs = [refs]
    if not isinstance(refs, list) or not refs:
        raise ValueError("A block needs nonempty source_ref provenance")
    for ref in refs:
        for key in ("part_id", "local_page", "source_pdf_page", "block_id", "reading_order"):
            if key not in ref:
                raise ValueError(f"Missing block provenance: {key}")
        if any(type(ref[key]) is not int or ref[key] < (0 if key == "reading_order" else 1)
               for key in ("local_page", "source_pdf_page", "reading_order")):
            raise ValueError("Invalid page/reading_order in source_ref")
    return refs


def _order(ref: dict) -> tuple:
    return ref["source_pdf_page"], ref["reading_order"], ref["part_id"], ref["local_page"]


def assemble_fragments(blocks: list[dict], merges: list[tuple[str, str]] | None = None,
                       *, separator: str = "\n") -> dict:
    normalized, ids = [], set()
    for original in blocks:
        block = copy.deepcopy(original)
        if not isinstance(block.get("text"), str):
            raise ValueError("Block text must be a string")
        refs = sorted([{"printed_page": None, **copy.deepcopy(ref)} for ref in _references(block)], key=_order)
        block["source_ref"] = refs
        block_id = block.get("block_id", refs[0]["block_id"])
        if block_id in ids:
            raise ValueError(f"Duplicate block_id: {block_id}")
        block["block_id"] = block_id
        ids.add(block_id)
        normalized.append(block)
    normalized.sort(key=lambda b: _order(b["source_ref"][0]))
    report = {"blocks": normalized, "merges": [], "rejected": []}
    for pair in merges or []:
        if len(pair) != 2 or pair[0] == pair[1]:
            raise ValueError("Each merge needs two distinct block IDs")
        selected = [(i, b) for i, b in enumerate(normalized) if b["block_id"] in pair]
        reason = None
        if len(selected) != 2:
            reason = "unknown_or_already_merged_block"
        else:
            (head_index, head), (tail_index, tail) = selected
            if tail_index != head_index + 1:
                reason = "intervening_block"
            elif any(b.get("kind", "prose") in {"heading", "answer", "solution", "code"}
                     or boundary_kind(b["text"]) != "prose" for b in (head, tail)):
                reason = "protected_boundary"
            elif tail["source_ref"][0]["source_pdf_page"] - head["source_ref"][-1]["source_pdf_page"] > 1:
                reason = "source_page_gap"
        if reason:
            report["rejected"].append({"requested": list(pair), "reason": reason})
            continue
        head["text"] += separator + tail["text"]
        head["source_ref"] = sorted(head["source_ref"] + tail["source_ref"], key=_order)
        normalized.pop(tail_index)
        report["merges"].append({"head": head["block_id"], "tail": tail["block_id"], "requested": list(pair)})
    return report


def resolve_printed_folio(source_pdf_page: int, book_map: dict | None = None) -> dict:
    """Map a 1-based source PDF page to its printed folio and namespace using book_map."""
    if not isinstance(book_map, dict):
        return {"source_pdf_page": source_pdf_page, "printed_page": source_pdf_page, "namespace": ""}

    # Explicit multi-range protocol: [{"pdf_start": int, "pdf_end": int, "printed_start": int, "namespace": str}, ...]
    for key in ("folio_ranges", "printed_page_ranges"):
        ranges = book_map.get(key)
        if isinstance(ranges, list):
            for entry in ranges:
                if not isinstance(entry, dict):
                    continue
                p0, p1 = entry.get("pdf_start"), entry.get("pdf_end")
                pr0 = entry.get("printed_start", 1)
                if isinstance(p0, int) and isinstance(p1, int) and p0 <= source_pdf_page <= p1 and isinstance(pr0, int):
                    return {
                        "source_pdf_page": source_pdf_page,
                        "printed_page": pr0 + (source_pdf_page - p0),
                        "namespace": str(entry.get("namespace") or ""),
                    }

    # Backward-compatible support for front_matter_pages (preface/toc) + main_body offset maps.
    front = book_map.get("front_matter_pages")
    if isinstance(front, dict):
        for section, label_key, ns in (("preface", "printed_labels", "前言"), ("toc", "printed_toc_labels", "目录")):
            sec = front.get(section)
            if isinstance(sec, dict) and isinstance(sec.get("pdf_pages"), list) and len(sec["pdf_pages"]) == 2:
                p0, p1 = sec["pdf_pages"]
                labels = sec.get(label_key) or [1, p1 - p0 + 1]
                pr0 = labels[0] if isinstance(labels, list) and labels else 1
                if isinstance(p0, int) and isinstance(p1, int) and p0 <= source_pdf_page <= p1:
                    return {
                        "source_pdf_page": source_pdf_page,
                        "printed_page": pr0 + (source_pdf_page - p0),
                        "namespace": ns,
                    }

    main_body = book_map.get("main_body")
    if isinstance(main_body, dict) and isinstance(main_body.get("pdf_pages"), list) and len(main_body["pdf_pages"]) == 2:
        p0, p1 = main_body["pdf_pages"]
        if isinstance(p0, int) and isinstance(p1, int) and p0 <= source_pdf_page <= p1:
            if isinstance(main_body.get("printed_page_offset"), int):
                return {
                    "source_pdf_page": source_pdf_page,
                    "printed_page": source_pdf_page - main_body["printed_page_offset"],
                    "namespace": "",
                }
            if isinstance(main_body.get("printed_pages"), list) and len(main_body["printed_pages"]) == 2:
                pr0 = main_body["printed_pages"][0]
                if isinstance(pr0, int):
                    return {"source_pdf_page": source_pdf_page, "printed_page": pr0 + (source_pdf_page - p0), "namespace": ""}

    if isinstance(book_map.get("body_offset"), int):
        return {"source_pdf_page": source_pdf_page, "printed_page": source_pdf_page - book_map["body_offset"], "namespace": ""}

    return {"source_pdf_page": source_pdf_page, "printed_page": source_pdf_page, "namespace": ""}

