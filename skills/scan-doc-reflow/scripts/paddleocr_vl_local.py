#!/usr/bin/env python3
"""Reusable local PaddleOCR-VL OpenAI-compatible OCR runner (Route B primary engine).

Features:
  - Verifies endpoint is local PaddleOCR-VL server (blocks Ollama port collisions).
  - Runs per-page OCR with resume support.
  - Performs pre-write mechanical checks (truncation, runaway repetition, odd $, unbalanced \\begin/\\end)
    and automatically retries once with mild sampling temperature if an anomaly is detected.
  - Writes raw_by_page/page_XXXX.md, telemetry JSONL, and local_ocr_summary.json.
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def verify_paddleocr_local(base_url: str, expected_model: str = "PaddleOCR-VL-1.6") -> dict:
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]

    # Guard against accidental Ollama collision
    try:
        r_ol = requests.get(f"{root}/api/tags", timeout=3)
        if r_ol.status_code == 200 and "models" in r_ol.text:
            sys.exit(f"[ERROR] Port {root} is serving Ollama! Local PaddleOCR-VL BF16 server is required.")
    except requests.RequestException:
        pass

    try:
        r_m = requests.get(f"{root}/v1/models", timeout=5)
        r_m.raise_for_status()
        data = r_m.json()
    except Exception as e:
        sys.exit(f"[ERROR] Cannot reach local PaddleOCR-VL at {root}/v1/models: {e}")

    model_ids = [m.get("id") for m in data.get("data", []) if isinstance(m, dict)]
    if expected_model not in model_ids:
        sys.exit(f"[ERROR] Expected model '{expected_model}' not found in {model_ids}. Refusing to proceed.")
    return {"base_url": f"{root}/v1", "models": model_ids}


def check_mechanical_anomalies(text: str, finish_reason: str | None) -> list[str]:
    issues: list[str] = []
    if finish_reason == "length":
        issues.append("truncated_max_tokens")

    stripped = text.strip()
    if len(stripped) < 20:
        issues.append("too_short")

    # Detect runaway repetition (repeated chunks or excessive repeated lines)
    lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    if len(lines) >= 12:
        unique_ratio = len(set(lines)) / len(lines)
        if unique_ratio < 0.35:
            issues.append(f"low_line_uniqueness({unique_ratio:.2f})")
    if re.search(r"(.{10,80})\1{4,}", stripped):
        issues.append("runaway_substring_loop")

    # Check single-line odd unescaped $ (excluding $$ blocks)
    odd_dollar_lines = 0
    for ln in lines:
        cleaned = re.sub(r"\\\$", "", ln)
        cleaned = cleaned.replace("$$", "")
        if cleaned.count("$") % 2 == 1:
            odd_dollar_lines += 1
    if odd_dollar_lines > 0:
        issues.append(f"odd_inline_dollar_lines({odd_dollar_lines})")

    # Check \begin{...} / \end{...} balance
    begins = re.findall(r"\\begin\{([^}]+)\}", stripped)
    ends = re.findall(r"\\end\{([^}]+)\}", stripped)
    if len(begins) != len(ends):
        issues.append(f"unbalanced_latex_env(begin={len(begins)},end={len(ends)})")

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
    suffix = image_path.suffix.lower().lstrip(".") or "jpeg"
    mime = "jpeg" if suffix in ("jpg", "jpeg") else suffix
    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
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
    r = requests.post(f"{base_url}/chat/completions", json=payload, timeout=300)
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
    ap.add_argument("--images-dir", required=True, help="Directory with page-XXXX.{jpg,jpeg,png}")
    ap.add_argument("--outdir", required=True, help="Output dir (e.g. 01_工程/02_全书/02_本地OCR)")
    ap.add_argument("--pages", default="all", help="Comma-separated 1-based page numbers, or 'all'")
    ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--retry-temp", type=float, default=0.15, help="Temperature for automatic single retry on severe anomalies")
    ap.add_argument("--retry-rep-penalty", type=float, default=1.18, help="Repetition penalty for automatic retry on runaway loops")
    ap.add_argument("--force", action="store_true", help="Re-run pages even if cached output exists")
    args = ap.parse_args()

    info = verify_paddleocr_local(args.base_url, args.model)
    print(f"[verified] Local PaddleOCR-VL ready: {info}", flush=True)

    img_dir = Path(args.images_dir)
    outdir = Path(args.outdir)
    raw_dir = outdir / "raw_by_page"
    raw_dir.mkdir(parents=True, exist_ok=True)

    all_imgs = sorted(
        [p for p in img_dir.iterdir() if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png")],
        key=lambda p: p.name,
    )
    if args.pages.lower() == "all":
        selected = list(range(1, len(all_imgs) + 1))
    else:
        selected = [int(x.strip()) for x in args.pages.split(",") if x.strip()]

    telem_path = outdir / "paddleocr_local_telemetry.jsonl"
    rows = []
    total_elapsed = 0.0

    for pno in selected:
        if pno < 1 or pno > len(all_imgs):
            continue
        img_path = all_imgs[pno - 1]
        out_md = raw_dir / f"page_{pno:04d}.md"

        if not args.force and out_md.is_file() and out_md.stat().st_size > 0:
            text = out_md.read_text(encoding="utf-8")
            issues = check_mechanical_anomalies(text, "cached")
            rec = {
                "pdf_page": pno,
                "engine": args.model,
                "task": args.task,
                "elapsed_sec": 0.0,
                "finish_reason": "cached",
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

            # Auto-retry once on severe issues (truncation, runaway loop, empty/short)
            severe = [i for i in issues if i.startswith(("truncated_", "runaway_", "low_line_uniqueness", "too_short"))]
            if severe:
                print(f"[p{pno:02d}] anomaly detected {severe} -> auto-retrying with temp={args.retry_temp}, rep_penalty={args.retry_rep_penalty} ...", flush=True)
                text2, stats2 = ocr_image(
                    info["base_url"], args.model, img_path, args.task, args.max_tokens,
                    temperature=args.retry_temp, top_p=0.9, repetition_penalty=args.retry_rep_penalty,
                )
                issues2 = check_mechanical_anomalies(text2, stats2.get("finish_reason"))
                retried = True
                stats["elapsed_sec"] = round(stats["elapsed_sec"] + stats2["elapsed_sec"], 2)
                if len(issues2) < len(issues) or (len(issues2) == len(issues) and len(text2) > len(text) and stats2.get("finish_reason") == "stop"):
                    retry_note = f"adopted_retry(prev={issues},new={issues2})"
                    text, issues = text2, issues2
                    stats["finish_reason"] = stats2.get("finish_reason")
                    stats["completion_tokens"] = stats2.get("completion_tokens")
                    stats["prompt_tokens"] = stats2.get("prompt_tokens")
                else:
                    retry_note = f"kept_first(first={issues},retry={issues2})"

            out_md.write_text(text, encoding="utf-8")
            total_elapsed += stats["elapsed_sec"]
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

        with telem_path.open("a", encoding="utf-8") as tf:
            tf.write(json.dumps(rec, ensure_ascii=False) + "\n")
        rows.append(rec)

    summary = {
        "schema_version": "2.0",
        "engine": args.model,
        "task": args.task,
        "pages_processed": len(rows),
        "total_elapsed_sec": round(total_elapsed, 2),
        "avg_elapsed_sec": round(total_elapsed / max(len(rows), 1), 2),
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
