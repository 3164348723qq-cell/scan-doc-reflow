#!/usr/bin/env python3
"""Reusable local official lightweight OCR cross-verification client.

Verifies the endpoint is an official BF16 local OCR server (blocks Ollama GGUF
port collisions), runs targeted local OCR on specified high-risk or sampled
page images, compares against primary OCR Markdown, and logs per-page telemetry
and diff audit records.
"""
from __future__ import annotations

import argparse
import base64
import difflib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

DEFAULT_PROMPT = (
    "请逐字逐行准确识别图片中的所有手写/印刷文字、数学公式和表格，输出为 Markdown。"
    "公式用 LaTeX（行内用 $...$，独立公式用 $$...$$）；图画或架构图位置标注 [FIGURE: 简短说明]；"
    "确实模糊无法唯一辨认的个别字词标注 [[UNCERTAIN: 猜测]]，不要凭空编造，不要输出纸张页眉日期栏。"
)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def verify_official_local_ocr(base_url: str, expected_model: str = "model") -> dict:
    """Confirm server is official BF16 local OCR server and NOT Ollama."""
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]

    # 1. Ollama exposes /api/tags; reject accidental Ollama port collisions
    try:
        r_ol = requests.get(f"{root}/api/tags", timeout=3)
        if r_ol.status_code == 200 and "models" in r_ol.text:
            sys.exit(f"[ERROR] Port {root} is serving Ollama! Official BF16 local OCR server is required; quantized Ollama GGUF is forbidden.")
    except requests.RequestException:
        pass

    try:
        r_m = requests.get(f"{root}/v1/models", timeout=5)
        r_m.raise_for_status()
        data = r_m.json()
    except Exception as e:
        sys.exit(f"[ERROR] Cannot reach local OCR verifier at {root}/v1/models: {e}")

    model_ids = [m.get("id") for m in data.get("data", []) if isinstance(m, dict)]
    if expected_model not in model_ids:
        sys.exit(f"[ERROR] Expected model '{expected_model}' not found in {model_ids}. Refusing to proceed.")
    return {"base_url": f"{root}/v1", "models": model_ids}


def normalize_for_diff(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", "", text)
    return text.lower()


def ocr_image(base_url: str, model: str, image_path: Path, prompt: str, max_tokens: int = 2048) -> tuple[str, dict]:
    suffix = image_path.suffix.lower().lstrip(".") or "jpeg"
    mime = "jpeg" if suffix in ("jpg", "jpeg") else suffix
    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    payload = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/{mime};base64,{b64}"}},
                {"type": "text", "text": prompt},
            ],
        }],
        "max_tokens": max_tokens,
        "temperature": 0.0,
    }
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
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Local official lightweight OCR cross-verification runner.")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434/v1", help="Local verifier OpenAI-compatible URL")
    parser.add_argument("--model", default="model", help="Expected model ID")
    parser.add_argument("--engine-label", default="local-bf16-verifier", help="Engine label recorded in telemetry/summary")
    parser.add_argument("--images-dir", required=True, help="Directory with page-XXXX.{jpg,jpeg,png}")
    parser.add_argument("--primary-pages-dir", "--cloud-pages-dir", dest="primary_pages_dir", required=True,
                        help="Directory with primary OCR page_XXXX.md (cloud or local primary engine)")
    parser.add_argument("--primary-label", default="primary", help="Label for primary OCR source (e.g. cloud-paddleocr or local-paddleocr-vl)")
    parser.add_argument("--outdir", required=True, help="Verification stage output dir (e.g. 04_本地异源校验)")
    parser.add_argument("--pages", default="all", help="Comma-separated 1-based page numbers, or 'all'")
    parser.add_argument("--max-tokens", type=int, default=2048)
    args = parser.parse_args()

    info = verify_official_local_ocr(args.base_url, args.model)
    print(f"[verified] Official local OCR verifier ready: {info}", flush=True)

    img_dir = Path(args.images_dir)
    primary_dir = Path(args.primary_pages_dir)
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

    telem_path = outdir / "verifier_telemetry.jsonl"
    diff_path = outdir / "diff_audit.jsonl"
    summary_rows = []

    for pno in selected:
        if pno < 1 or pno > len(all_imgs):
            continue
        img_path = all_imgs[pno - 1]
        out_md = raw_dir / f"page_{pno:04d}.md"
        if out_md.is_file() and out_md.stat().st_size > 0:
            v_text = out_md.read_text(encoding="utf-8")
            stats = {"elapsed_sec": 0.0, "finish_reason": "cached", "prompt_tokens": None, "completion_tokens": None}
            print(f"[p{pno:02d}] cached ({len(v_text)} chars)", flush=True)
        else:
            print(f"[p{pno:02d}] running local verifier on {img_path.name} ...", flush=True)
            v_text, stats = ocr_image(info["base_url"], args.model, img_path, DEFAULT_PROMPT, args.max_tokens)
            out_md.write_text(v_text, encoding="utf-8")
            print(f"[p{pno:02d}] done in {stats['elapsed_sec']}s ({len(v_text)} chars, finish={stats['finish_reason']})", flush=True)

        primary_md_path = primary_dir / f"page_{pno:04d}.md"
        primary_text = primary_md_path.read_text(encoding="utf-8") if primary_md_path.is_file() else ""
        sim = round(difflib.SequenceMatcher(None, normalize_for_diff(primary_text), normalize_for_diff(v_text)).ratio(), 4)
        uncertain_hits = re.findall(r"\[\[UNCERTAIN[^\]]*\]\]", v_text)

        t_rec = {
            "pdf_page": pno,
            "engine": args.engine_label,
            "timestamp": now_iso(),
            **stats,
            "chars": len(v_text),
        }
        d_rec = {
            "pdf_page": pno,
            "primary_source": args.primary_label,
            "primary_chars": len(primary_text),
            "verifier_chars": len(v_text),
            "normalized_similarity": sim,
            "verifier_uncertain_count": len(uncertain_hits),
            "needs_visual_check": sim < 0.75 or bool(uncertain_hits) or stats.get("finish_reason") == "length",
        }
        with telem_path.open("a", encoding="utf-8") as tf:
            tf.write(json.dumps(t_rec, ensure_ascii=False) + "\n")
        with diff_path.open("a", encoding="utf-8") as df:
            df.write(json.dumps(d_rec, ensure_ascii=False) + "\n")
        summary_rows.append(d_rec)

    (outdir / "verification_summary.json").write_text(
        json.dumps({
            "schema_version": "2.0",
            "engine": args.engine_label,
            "pages_verified": len(summary_rows),
            "avg_similarity": round(sum(r["normalized_similarity"] for r in summary_rows) / max(len(summary_rows), 1), 4),
            "flagged_pages": [r["pdf_page"] for r in summary_rows if r["needs_visual_check"]],
            "rows": summary_rows,
            "completed_at": now_iso(),
        }, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"status": "ok", "verified": len(summary_rows)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
