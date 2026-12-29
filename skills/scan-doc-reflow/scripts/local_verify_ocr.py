#!/usr/bin/env python3
"""Reusable local official lightweight OCR cross-verification client.

Verifies the endpoint is an official BF16 local OCR server (blocks Ollama GGUF
port collisions), runs targeted local OCR on specified high-risk or sampled
page images (all formats from init_project.py in natural order), compares
against primary OCR Markdown, and logs deduplicated telemetry and diff records.
"""
from __future__ import annotations

import argparse
import difflib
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
from _markdown import markdown_images, strip_genuine_html

DEFAULT_PROMPT = (
    "请逐字逐行准确识别图片中的所有手写/印刷文字、数学公式和表格，输出为 Markdown。"
    "公式用 LaTeX（行内用 $...$ 且内侧不留空格，独立公式用 $$...$$ 独占行）；"
    "填空题的空白横线必须保留为连续全角下划线（如 ＿＿＿＿＿＿），严禁忽略或丢弃；"
    "图画或架构图位置标注 [FIGURE: 简短说明]；"
    "确实模糊无法唯一辨认的个别字词标注 [[UNCERTAIN: 猜测]]，不要凭空编造，不要输出纸张页眉日期栏。"
)


def normalize_for_diff(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"\[\[UNCERTAIN[^\]]*\]\]|\[FIGURE[^\]]*\]", "", text)
    try:
        refs = markdown_images(text)
        for ref in reversed(refs):
            text = text[:ref.start] + text[ref.end:]
    except ValueError:
        text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = strip_genuine_html(text)
    text = re.sub(r"\s+", "", text)
    return text.lower()


def ocr_image(base_url: str, model: str, image_path: Path, prompt: str, max_tokens: int = 2048) -> tuple[str, dict]:
    mime, b64 = encode_image_for_vlm(image_path)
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
    r = make_local_session().post(f"{base_url}/chat/completions", json=payload, timeout=300)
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


def load_recorded_pages(jsonl_path: Path) -> set[int]:
    pages: set[int] = set()
    if not jsonl_path.is_file():
        return pages
    for ln in read_utf8(jsonl_path).splitlines():
        if not ln.strip():
            continue
        try:
            obj = json.loads(ln)
            if isinstance(obj.get("pdf_page"), int):
                pages.add(obj["pdf_page"])
        except Exception:
            continue
    return pages


def main() -> int:
    parser = argparse.ArgumentParser(description="Local official lightweight OCR cross-verification runner.")
    parser.add_argument("--base-url", default="http://127.0.0.1:18000/v1", help="Local verifier OpenAI-compatible URL (avoid Ollama 11434)")
    parser.add_argument("--model", default="model", help="Expected model ID")
    parser.add_argument("--engine-label", default="local-bf16-verifier", help="Engine label recorded in telemetry/summary")
    parser.add_argument("--images-dir", required=True, help="Directory with page images")
    parser.add_argument("--primary-pages-dir", "--cloud-pages-dir", dest="primary_pages_dir", required=True,
                        help="Directory with primary OCR page_XXXX.md (cloud or local primary engine)")
    parser.add_argument("--primary-label", default="primary", help="Label for primary OCR source (e.g. cloud-paddleocr or local-paddleocr-vl)")
    parser.add_argument("--outdir", required=True, help="Verification stage output dir (e.g. 04_本地异源校验)")
    parser.add_argument("--pages", default="all", help="Comma-separated 1-based page numbers, or 'all'")
    parser.add_argument("--max-tokens", type=int, default=2048)
    args = parser.parse_args()

    info = verify_local_openai_server(args.base_url, args.model, "Local OCR verifier")
    print(f"[verified] Official local OCR verifier ready: {info}", flush=True)

    img_dir = Path(args.images_dir)
    primary_dir = Path(args.primary_pages_dir)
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

    telem_path = outdir / "verifier_telemetry.jsonl"
    diff_path = outdir / "diff_audit.jsonl"
    recorded_diff_pages = load_recorded_pages(diff_path)
    summary_rows = []

    for pno in selected:
        if pno < 1 or pno > len(all_imgs):
            continue
        img_path = all_imgs[pno - 1]
        out_md = raw_dir / f"page_{pno:04d}.md"
        freshly_run = False
        if out_md.is_file() and out_md.stat().st_size > 0:
            v_text = read_utf8(out_md)
            stats = {"elapsed_sec": 0.0, "finish_reason": "cached", "prompt_tokens": None, "completion_tokens": None}
            print(f"[p{pno:02d}] cached ({len(v_text)} chars)", flush=True)
        else:
            print(f"[p{pno:02d}] running local verifier on {img_path.name} ...", flush=True)
            v_text, stats = ocr_image(info["base_url"], args.model, img_path, DEFAULT_PROMPT, args.max_tokens)
            tmp_md = out_md.with_suffix(".md.tmp")
            tmp_md.write_text(v_text, encoding="utf-8")
            tmp_md.replace(out_md)
            freshly_run = True
            print(f"[p{pno:02d}] done in {stats['elapsed_sec']}s ({len(v_text)} chars, finish={stats['finish_reason']})", flush=True)

        primary_md_path = primary_dir / f"page_{pno:04d}.md"
        primary_text = read_utf8(primary_md_path) if primary_md_path.is_file() else ""
        primary_sha = sha256_file(primary_md_path) if primary_md_path.is_file() else None
        verifier_sha = sha256_file(out_md) if out_md.is_file() else None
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
            "primary_sha256": primary_sha,
            "verifier_sha256": verifier_sha,
            "primary_chars": len(primary_text),
            "verifier_chars": len(v_text),
            "normalized_similarity": sim,
            "verifier_uncertain_count": len(uncertain_hits),
            "needs_visual_check": sim < 0.75 or bool(uncertain_hits) or stats.get("finish_reason") == "length",
        }
        # Avoid appending duplicate cached rows on resume
        if freshly_run:
            with telem_path.open("a", encoding="utf-8") as tf:
                tf.write(json.dumps(t_rec, ensure_ascii=False) + "\n")
        if freshly_run or pno not in recorded_diff_pages:
            with diff_path.open("a", encoding="utf-8") as df:
                df.write(json.dumps(d_rec, ensure_ascii=False) + "\n")
            recorded_diff_pages.add(pno)
        summary_rows.append(d_rec)

    avg_sim = round(sum(r["normalized_similarity"] for r in summary_rows) / max(len(summary_rows), 1), 4)
    flagged = [r["pdf_page"] for r in summary_rows if r["needs_visual_check"]]
    verify_status = "pass" if (summary_rows and not flagged and avg_sim >= 0.70) else "warn"
    (outdir / "verification_summary.json").write_text(
        json.dumps({
            "schema_version": "2.1",
            "status": verify_status,
            "mode": "cross-source",
            "independent": args.primary_label.strip().casefold() != args.engine_label.strip().casefold(),
            "primary_engine": args.primary_label,
            "verifier_engine": args.engine_label,
            "engine": args.engine_label,
            "pages_verified": len(summary_rows),
            "avg_similarity": avg_sim,
            "flagged_pages": flagged,
            "rows": summary_rows,
            "completed_at": now_iso(),
        }, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"status": verify_status, "verified": len(summary_rows), "flagged": len(flagged), "avg_similarity": avg_sim}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
