#!/usr/bin/env python3
"""Reusable local PaddleOCR-VL OpenAI-compatible OCR runner (Route B primary engine).

Features:
  - Verifies endpoint is local PaddleOCR-VL server (blocks Ollama port collisions).
  - Supports all image formats from init_project.py in natural order with resume support.
  - Performs linear-time pre-write mechanical checks (truncation, runaway repetition
    without Markdown table false positives, odd $, unbalanced \\begin/\\end) and
    automatically retries once with mild sampling + repetition_penalty.
  - Writes raw_by_page/page_XXXX.md, deduplicated telemetry JSONL, and local_ocr_summary.json.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import requests

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from _common import encode_image_for_vlm, list_source_images, make_local_session, now_iso, verify_local_openai_server, read_utf8, sha256_file
from _markdown import mechanical_math_warnings

TABLE_RULE_LINE_RE = re.compile(r"^[\s|:=\-_*+]+$")


def has_runaway_substring_loop(text: str, min_period: int = 10, max_period: int = 80, min_repeats: int = 5) -> bool:
    """Linear-time, zero-backtracking detector for consecutive repeating substrings.

    Filters out Markdown table separator rows and decorative rules first so wide
    tables (e.g. `|---|---|---|---|`) never trigger false-positive retries.
    """
    filtered_lines = [ln for ln in text.splitlines() if ln.strip() and not TABLE_RULE_LINE_RE.match(ln)]
    cleaned = "\n".join(filtered_lines)
    n = len(cleaned)
    if n < min_period * min_repeats:
        return False

    # Stepping by min_period guarantees landing inside the first period of any
    # >= min_repeats consecutive repeat, leaving >= (min_repeats - 1) full copies.
    needed_copies = min_repeats - 1
    for i in range(0, n - min_period * needed_copies, min_period):
        max_p = min(max_period, (n - i) // needed_copies)
        for p in range(min_period, max_p + 1):
            chunk = cleaned[i : i + p]
            if cleaned[i + p : i + 2 * p] != chunk:
                continue
            # Ignore whitespace/punctuation-only padding chunks
            if sum(ch.isalnum() for ch in chunk) < 4:
                continue
            if all(cleaned[i + k * p : i + (k + 1) * p] == chunk for k in range(2, needed_copies)):
                return True
    return False


def check_mechanical_anomalies(text: str, finish_reason: str | None) -> list[str]:
    issues: list[str] = []
    if finish_reason == "length":
        issues.append("truncated_max_tokens")

    stripped = text.strip()
    if len(stripped) < 20:
        issues.append("too_short")

    # Detect runaway repetition (line uniqueness excluding table rules + sliding-window loop)
    lines = [ln.strip() for ln in stripped.splitlines() if ln.strip() and not TABLE_RULE_LINE_RE.match(ln)]
    if len(lines) >= 12:
        unique_ratio = len(set(lines)) / len(lines)
        if unique_ratio < 0.35:
            issues.append(f"low_line_uniqueness({unique_ratio:.2f})")
    if has_runaway_substring_loop(stripped):
        issues.append("runaway_substring_loop")

    for warning in mechanical_math_warnings(text):
        issues.append(f"{warning['issue']}(line={warning['line']})")

    return issues


def ocr_image(
    base_url: str,
    model: str,
    image_path: Path,
    task_prompt: str,
    max_tokens: int,
    temperature: float = 0.0,
    top_p: float = 1.0,
    repetition_penalty: float | None = None,
) -> tuple[str, dict]:
    mime, b64 = encode_image_for_vlm(image_path)
    payload = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/{mime};base64,{b64}"}},
                {"type": "text", "text": task_prompt},
            ],
        }],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "top_p": top_p,
    }
    if repetition_penalty is not None and repetition_penalty != 1.0:
        payload["repetition_penalty"] = repetition_penalty
    t0 = time.time()
    sess = make_local_session()
    r = sess.post(f"{base_url}/chat/completions", json=payload, timeout=300)
    if r.status_code == 400 and "repetition_penalty" in payload:
        payload.pop("repetition_penalty", None)
        r = sess.post(f"{base_url}/chat/completions", json=payload, timeout=300)
    r.raise_for_status()
    resp = r.json()
    elapsed = round(time.time() - t0, 2)
    choice = resp["choices"][0]
    content = choice["message"]["content"]
    usage = resp.get("usage", {})
    return content, {
        "elapsed_sec": elapsed,
        "finish_reason": choice.get("finish_reason"),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "temperature": temperature,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Local PaddleOCR-VL batch OCR runner.")
    ap.add_argument("--base-url", default="http://127.0.0.1:11435/v1", help="Local PaddleOCR-VL OpenAI-compatible URL")
    ap.add_argument("--model", default="PaddleOCR-VL-1.6", help="Expected model ID")
    ap.add_argument("--task", default="OCR:", help="Official PaddleOCR-VL task prompt (e.g. 'OCR:', 'Table Recognition:')")
    ap.add_argument("--images-dir", required=True, help="Directory with page images")
    ap.add_argument("--outdir", required=True, help="Output dir (e.g. 01_工程/02_全书/02_本地OCR)")
    ap.add_argument("--pages", default="all", help="Comma-separated 1-based page numbers, or 'all'")
    ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--retry-temp", type=float, default=0.15, help="Temperature for automatic single retry on severe anomalies")
    ap.add_argument("--retry-rep-penalty", type=float, default=1.18, help="Repetition penalty for automatic retry on runaway loops")
    ap.add_argument("--force", action="store_true", help="Re-run pages even if cached output exists")
    args = ap.parse_args()

    info = verify_local_openai_server(args.base_url, args.model, "Local PaddleOCR-VL")
    print(f"[verified] Local PaddleOCR-VL ready: {info}", flush=True)

    img_dir = Path(args.images_dir)
    outdir = Path(args.outdir)
    raw_dir = outdir / "raw_by_page"
    raw_dir.mkdir(parents=True, exist_ok=True)

    all_imgs = list_source_images(img_dir)
    if args.pages.lower() == "all":
        selected = list(range(1, len(all_imgs) + 1))
    else:
        selected = []
        for tok in args.pages.split(","):
            tok = tok.strip()
            if not tok:
                continue
            if "-" in tok:
                a, b = tok.split("-", 1)
                selected.extend(range(int(a), int(b) + 1))
            else:
                selected.append(int(tok))

    cache_meta_path = outdir / "page_cache_meta.json"
    cache_meta: dict = json.loads(read_utf8(cache_meta_path)) if cache_meta_path.is_file() else {}
    telem_path = outdir / "paddleocr_local_telemetry.jsonl"
    rows = []
    total_elapsed = 0.0
    fresh_count = 0

    for pno in selected:
        if pno < 1 or pno > len(all_imgs):
            print(f"[WARN] skipping out-of-range page {pno} (valid 1..{len(all_imgs)})", file=sys.stderr, flush=True)
            continue
        img_path = all_imgs[pno - 1]
        img_sha = sha256_file(img_path)
        out_md = raw_dir / f"page_{pno:04d}.md"
        meta_key = str(pno)
        cached_entry = cache_meta.get(meta_key) if isinstance(cache_meta.get(meta_key), dict) else {}
        cache_valid = (
            not args.force
            and out_md.is_file()
            and out_md.stat().st_size > 0
            and cached_entry.get("image_sha256") == img_sha
            and cached_entry.get("model") == args.model
            and cached_entry.get("task") == args.task
            and cached_entry.get("max_tokens") == args.max_tokens
            and cached_entry.get("finish_reason") != "length"
        )

        if cache_valid:
            text = read_utf8(out_md)
            issues = check_mechanical_anomalies(text, cached_entry.get("finish_reason", "cached"))
            rec = {
                "pdf_page": pno,
                "engine": args.model,
                "task": args.task,
                "elapsed_sec": 0.0,
                "finish_reason": "cached",
                "orig_finish_reason": cached_entry.get("finish_reason"),
                "chars": len(text),
                "retried": False,
                "anomalies": issues,
                "timestamp": now_iso(),
            }
            print(f"[p{pno:02d}] cached ({len(text)} chars, anomalies={issues})", flush=True)
        else:
            print(f"[p{pno:02d}] running {args.model} on {img_path.name} ...", flush=True)
            text, stats = ocr_image(info["base_url"], args.model, img_path, args.task, args.max_tokens, temperature=0.0)
            issues = check_mechanical_anomalies(text, stats.get("finish_reason"))
            retried = False
            retry_note = None

            # Auto-retry once on truncation/runaway loops (skip rep_penalty for too_short pages).
            loop_issues = [i for i in issues if i.startswith(("truncated_", "runaway_", "low_line_uniqueness"))]
            if loop_issues:
                print(f"[p{pno:02d}] anomaly detected {loop_issues} -> auto-retrying with temp={args.retry_temp}, rep_penalty={args.retry_rep_penalty} ...", flush=True)
                try:
                    text2, stats2 = ocr_image(
                        info["base_url"], args.model, img_path, args.task, args.max_tokens,
                        temperature=args.retry_temp, top_p=0.9, repetition_penalty=args.retry_rep_penalty,
                    )
                    issues2 = check_mechanical_anomalies(text2, stats2.get("finish_reason"))
                    retried = True
                    stats["elapsed_sec"] = round(stats["elapsed_sec"] + stats2["elapsed_sec"], 2)
                    # Prefer a non-truncated finish="stop" candidate over a length-truncated run.
                    first_trunc = stats.get("finish_reason") == "length"
                    retry_trunc = stats2.get("finish_reason") == "length"
                    better = (first_trunc and not retry_trunc) or (
                        first_trunc == retry_trunc
                        and (len(issues2) < len(issues) or (len(issues2) == len(issues) and len(text2) > len(text)))
                    )
                    if better:
                        retry_note = f"adopted_retry(prev={issues},new={issues2})"
                        text, issues = text2, issues2
                        stats["finish_reason"] = stats2.get("finish_reason")
                        stats["completion_tokens"] = stats2.get("completion_tokens")
                        stats["prompt_tokens"] = stats2.get("prompt_tokens")
                    else:
                        retry_note = f"kept_first(first={issues},retry={issues2})"
                except Exception as exc:
                    retry_note = f"retry_failed({str(exc)[:120]})"

            tmp_md = out_md.with_suffix(".md.tmp")
            tmp_md.write_text(text, encoding="utf-8")
            tmp_md.replace(out_md)
            cache_meta[meta_key] = {
                "image_sha256": img_sha,
                "model": args.model,
                "task": args.task,
                "max_tokens": args.max_tokens,
                "finish_reason": stats.get("finish_reason"),
            }
            cache_meta_path.write_text(json.dumps(cache_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            total_elapsed += stats["elapsed_sec"]
            fresh_count += 1
            rec = {
                "pdf_page": pno,
                "engine": args.model,
                "task": args.task,
                "timestamp": now_iso(),
                **stats,
                "chars": len(text),
                "retried": retried,
                "retry_note": retry_note,
                "anomalies": issues,
            }
            print(
                f"[p{pno:02d}] done in {stats['elapsed_sec']}s ({len(text)} chars, "
                f"finish={stats['finish_reason']}, anomalies={issues})",
                flush=True,
            )
            # Only append freshly executed pages to JSONL to avoid duplicate resume logs
            with telem_path.open("a", encoding="utf-8") as tf:
                tf.write(json.dumps(rec, ensure_ascii=False) + "\n")

        rows.append(rec)

    summary = {
        "schema_version": "2.1",
        "engine": args.model,
        "task": args.task,
        "pages_processed": len(rows),
        "fresh_pages": fresh_count,
        "total_elapsed_sec": round(total_elapsed, 2),
        "avg_elapsed_sec": round(total_elapsed / max(fresh_count, 1), 2) if fresh_count else 0.0,
        "anomaly_pages": [r["pdf_page"] for r in rows if r["anomalies"]],
        "retried_pages": [r["pdf_page"] for r in rows if r.get("retried")],
        "rows": rows,
        "completed_at": now_iso(),
    }
    (outdir / "local_ocr_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({
        "status": "ok",
        "pages": len(rows),
        "total_elapsed_sec": summary["total_elapsed_sec"],
        "anomaly_pages": summary["anomaly_pages"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
