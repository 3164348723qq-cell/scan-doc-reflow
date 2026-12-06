#!/usr/bin/env python3
"""Reusable PaddleOCR-VL v2 async API client.

Reads token silently from PADDLEOCR_ACCESS_TOKEN, PADDLEOCR_ACCESS_TOKEN_FILE,
--key-file, or ~/.config/scan-doc-reflow/secrets/PaddleOCR.txt (utf-8-sig).
Never prints or logs the token.

Outputs images to `image/` (aligned with references/folder-spec.md), retries
transient polling/download errors with exponential backoff, and records any
failed image downloads explicitly in metadata.json.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import requests

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from _common import now_iso

API_URL = "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs"


def load_token(key_file_arg: str | None = None) -> str:
    env_tok = os.environ.get("PADDLEOCR_ACCESS_TOKEN", "").strip()
    if env_tok:
        return env_tok
    candidates = []
    if key_file_arg:
        candidates.append(Path(key_file_arg))
    env_file = os.environ.get("PADDLEOCR_ACCESS_TOKEN_FILE", "").strip()
    if env_file:
        candidates.append(Path(env_file))
    candidates.append(Path.home() / ".config" / "scan-doc-reflow" / "secrets" / "PaddleOCR.txt")
    for p in candidates:
        if p.is_file():
            tok = p.read_text(encoding="utf-8-sig").strip()
            if tok:
                return tok
    sys.exit("[ERROR] PaddleOCR access token not found. Set PADDLEOCR_ACCESS_TOKEN or provide --key-file.")


def headers_for(token: str) -> dict[str, str]:
    return {"Authorization": f"bearer {token}"}


def get_with_retry(url: str, timeout: int = 60, retries: int = 3, headers: dict | None = None) -> requests.Response:
    """GET with exponential backoff for transient network or 5xx/429 errors."""
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            r = requests.get(url, headers=headers, timeout=timeout)
            if r.status_code in (429, 500, 502, 503, 504):
                last_err = RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
            else:
                r.raise_for_status()
                return r
        except requests.RequestException as e:
            last_err = e
        if attempt < retries:
            time.sleep(min(8, 2 ** (attempt - 1)))
    raise RuntimeError(f"GET failed after {retries} attempts ({url}): {last_err}")


def cmd_check(token: str) -> int:
    r = requests.get(f"{API_URL}/nonexistent-auth-probe", headers=headers_for(token), timeout=15)
    # 404 with code 11001 means auth succeeded and job lookup ran; 401/403 means bad token
    if r.status_code in (200, 404):
        try:
            body = r.json()
        except Exception:
            body = {"raw": r.text[:200]}
        if body.get("code") == 11001 or r.status_code == 200:
            print(json.dumps({"status": "ok", "provider": "PaddleOCR-VL", "auth": "verified"}, ensure_ascii=False))
            return 0
    print(json.dumps({"status": "fail", "http_status": r.status_code, "detail": r.text[:200]}, ensure_ascii=False))
    return 1


def download_results(result_payload: dict, outdir: Path) -> dict:
    """Download JSONL/JSON results and extract per-page Markdown and images into `image/`."""
    outdir.mkdir(parents=True, exist_ok=True)
    pages_dir = outdir / "pages"
    image_dir = outdir / "image"
    pages_dir.mkdir(parents=True, exist_ok=True)
    image_dir.mkdir(parents=True, exist_ok=True)

    (outdir / "job_response.json").write_text(
        json.dumps(result_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    data = result_payload.get("data", {})
    result_url = data.get("resultUrl", {})
    jsonl_url = result_url.get("jsonUrl") if isinstance(result_url, dict) else None
    if not jsonl_url:
        for k in ("jsonUrl", "jsonlUrl", "resultUrl", "url"):
            v = data.get(k)
            if isinstance(v, str) and v.startswith("http"):
                jsonl_url = v
                break

    page_markdowns = []
    downloaded_images = 0
    failed_images: list[dict] = []
    raw_records = []

    if jsonl_url:
        resp = get_with_retry(jsonl_url, timeout=120, retries=3)
        (outdir / "paddleocr_raw.jsonl").write_bytes(resp.content)
        lines = [ln for ln in resp.text.splitlines() if ln.strip()]
        for line in lines:
            obj = json.loads(line)
            raw_records.append(obj)
            # PaddleOCR-VL v2 JSONL structure: obj["result"]["layoutParsingResults"]
            res_block = obj.get("result", obj)
            layout_results = res_block.get("layoutParsingResults")
            if isinstance(layout_results, list):
                for item in layout_results:
                    page_idx = len(page_markdowns) + 1
                    md_obj = item.get("markdown", {})
                    md_text = md_obj.get("text", "") if isinstance(md_obj, dict) else str(md_obj)
                    md_images = md_obj.get("images", {}) if isinstance(md_obj, dict) else {}
                    for img_rel, img_url in md_images.items():
                        if isinstance(img_url, str) and img_url.startswith("http"):
                            safe_name = f"p{page_idx:04d}_{Path(img_rel).name}"
                            local_img = image_dir / safe_name
                            try:
                                ir = get_with_retry(img_url, timeout=60, retries=3)
                                local_img.write_bytes(ir.content)
                                md_text = md_text.replace(img_rel, f"image/{safe_name}")
                                downloaded_images += 1
                            except Exception as exc:
                                failed_images.append({
                                    "page": page_idx,
                                    "img_rel": img_rel,
                                    "error": str(exc)[:240],
                                })
                                print(
                                    f"[WARN] p{page_idx:04d} failed to download image {img_rel}: {exc}",
                                    file=sys.stderr,
                                    flush=True,
                                )
                    (pages_dir / f"page_{page_idx:04d}.md").write_text(md_text, encoding="utf-8")
                    page_markdowns.append((page_idx, md_text))

        (outdir / "paddleocr_result.json").write_text(
            json.dumps(raw_records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    full_md_parts = [f"<!-- page:{idx} -->\n\n{txt.strip()}\n" for idx, txt in page_markdowns]
    (outdir / "document.md").write_text("\n\n---\n\n".join(full_md_parts) + "\n", encoding="utf-8")

    return {
        "pages_extracted": len(page_markdowns),
        "images_downloaded": downloaded_images,
        "failed_image_count": len(failed_images),
        "failed_images": failed_images,
        "jsonl_url_found": bool(jsonl_url),
    }


def poll_job(token: str, job_id: str, outdir: Path, poll_sec: int = 5, max_wait_sec: int = 900) -> dict:
    t0 = time.time()
    url = f"{API_URL}/{job_id}"
    consecutive_errors = 0
    max_consecutive_errors = 6

    while True:
        try:
            r = requests.get(url, headers=headers_for(token), timeout=30)
        except requests.RequestException as exc:
            consecutive_errors += 1
            print(
                f"[poll warn {consecutive_errors}/{max_consecutive_errors}] transient network error: {exc}",
                file=sys.stderr,
                flush=True,
            )
            if consecutive_errors >= max_consecutive_errors:
                raise RuntimeError(f"Poll aborted after {max_consecutive_errors} consecutive network errors: {exc}")
            time.sleep(min(30, poll_sec * consecutive_errors))
            continue

        if r.status_code in (429, 500, 502, 503, 504):
            consecutive_errors += 1
            print(
                f"[poll warn {consecutive_errors}/{max_consecutive_errors}] transient HTTP {r.status_code}",
                file=sys.stderr,
                flush=True,
            )
            if consecutive_errors >= max_consecutive_errors:
                raise RuntimeError(f"Poll HTTP {r.status_code} persisted: {r.text[:300]}")
            time.sleep(min(30, poll_sec * consecutive_errors))
            continue

        if r.status_code != 200:
            raise RuntimeError(f"Poll HTTP {r.status_code}: {r.text[:300]}")

        consecutive_errors = 0
        payload = r.json()
        data = payload.get("data", {})
        state = str(data.get("state") or data.get("status") or "").lower()
        progress = data.get("extractProgress") or {}
        elapsed = round(time.time() - t0, 1)
        print(f"[poll {elapsed}s] job={job_id} state={state} progress={progress}", flush=True)

        if state in ("done", "completed", "success", "finished"):
            dl_info = download_results(payload, outdir)
            meta = {
                "provider": "PaddleOCR-VL",
                "job_id": job_id,
                "state": state,
                "elapsed_sec": elapsed,
                "completed_at": now_iso(),
                **dl_info,
            }
            (outdir / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return meta
        if state in ("failed", "error", "canceled", "cancelled"):
            (outdir / "job_error.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            raise RuntimeError(f"PaddleOCR job failed: {payload}")
        if time.time() - t0 > max_wait_sec:
            raise TimeoutError(f"Timed out waiting for job {job_id} after {max_wait_sec}s")
        time.sleep(poll_sec)


def cmd_parse(token: str, file_path: Path, outdir: Path, model: str, page_ranges: str | None) -> int:
    if not file_path.is_file():
        sys.exit(f"[ERROR] Input file not found: {file_path}")
    size_mb = file_path.stat().st_size / 1024 / 1024
    if size_mb > 200:
        sys.exit(f"[ERROR] File exceeds 200 MB PaddleOCR limit ({size_mb:.1f} MB). Split PDF first.")

    outdir.mkdir(parents=True, exist_ok=True)
    opt = {
        "useDocOrientationClassify": False,
        "useDocUnwarping": False,
        "useLayoutDetection": True,
        "useChartRecognition": False,
        "useOcrForImageBlock": True,
    }
    if page_ranges:
        opt["pageRanges"] = page_ranges

    data = {
        "model": model,
        "optionalPayload": json.dumps(opt, ensure_ascii=False),
    }
    t_sub = time.time()
    with file_path.open("rb") as f:
        files = {"file": (file_path.name, f, "application/pdf" if file_path.suffix.lower() == ".pdf" else "application/octet-stream")}
        r = requests.post(API_URL, headers=headers_for(token), data=data, files=files, timeout=180)
    if r.status_code != 200:
        sys.exit(f"[ERROR] Submit HTTP {r.status_code}: {r.text[:400]}")
    res = r.json()
    job_id = res.get("data", {}).get("jobId") or res.get("jobId")
    if not job_id:
        sys.exit(f"[ERROR] No jobId in response: {res}")

    (outdir / "job_submit.json").write_text(
        json.dumps({"job_id": job_id, "model": model, "submitted_at": now_iso(), "upload_sec": round(time.time() - t_sub, 1), "response": res}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[submitted] job_id={job_id} model={model} size={size_mb:.2f}MB", flush=True)
    meta = poll_job(token, job_id, outdir)
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Reusable PaddleOCR-VL v2 async client.")
    parser.add_argument("--key-file", default=None, help="Optional token file path")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="Check token authentication")

    p_parse = sub.add_parser("parse", help="Submit PDF/image and download OCR results")
    p_parse.add_argument("file", help="Path to PDF or image")
    p_parse.add_argument("--outdir", required=True, help="Output directory")
    p_parse.add_argument("--model", default="PaddleOCR-VL-1.6", help="PaddleOCR model name")
    p_parse.add_argument("--page-ranges", default=None, help="Optional page range string e.g. 1-50")

    p_res = sub.add_parser("resume", help="Resume polling and downloading an existing job")
    p_res.add_argument("job_id", help="Existing jobId")
    p_res.add_argument("--outdir", required=True, help="Output directory")

    args = parser.parse_args()
    token = load_token(args.key_file)
    if args.cmd == "check":
        return cmd_check(token)
    if args.cmd == "parse":
        return cmd_parse(token, Path(args.file), Path(args.outdir), args.model, args.page_ranges)
    if args.cmd == "resume":
        meta = poll_job(token, args.job_id, Path(args.outdir))
        print(json.dumps(meta, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
