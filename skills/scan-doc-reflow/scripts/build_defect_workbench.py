#!/usr/bin/env python3
"""Reusable generator for 04_原书疑点核对 HTML review workbench.

Creates a self-contained local micro-server (.bat + workbench_server.py + index.html)
that provides:
  - Left pane: defect cards (with Primary vs Verifier OCR diff) + decision + instruction input
  - Right pane: 3-mode viewer (Side-by-Side Original | Reflowed PDF, Original Only, Reflowed PDF Only)
    with independent pan/zoom & red pen/rect/arrow annotations on BOTH Original and per-page Reflowed PDF pages!
  - Per-page reflowed annotation buckets (`reflowed_by_page[fname]`) so multi-page defects never bleed across tabs
  - Real-time auto-save to disk on every edit/stroke (with debounce race guard on batch export)
  - 1-click batch mark remaining as confirmed-delete
  - 1-click batch export: renders marked PNG + padded zoomed crop PNG for annotated original and ALL
    annotated reflowed PDF pages, syncs 06_归档QA/source_defects.json, writes feedback_manifest.json,
    and copies Agent prompt.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
from pathlib import Path

import pymupdf

from _common import read_utf8, sha256_file
from _metadata import load_json, locked_source

WORKBENCH_SERVER_PY = r'''#!/usr/bin/env python3
"""Local auto-save & batch-export micro-server for 04_原书疑点核对."""
from __future__ import annotations

import json
import math
import socket
import sys
import threading
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
STATE_FILE = HERE / "defects_state.json"
ANNOT_FILE = HERE / "annotations_vectors.json"
FEEDBACK_FILE = HERE / "feedback_manifest.json"
SOURCE_DEFECTS_FILE = PROJECT_ROOT / "06_归档QA" / "source_defects.json"
PAGES_DIR = HERE / "pages"
REFLOWED_DIR = HERE / "reflowed_pages"
EXPORTS_DIR = HERE / "exports"
LOCK = threading.Lock()


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_json(path: Path, default):
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8-sig"))
    return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def draw_arrow(draw: ImageDraw.ImageDraw, x1: float, y1: float, x2: float, y2: float, color, width: int):
    draw.line([(x1, y1), (x2, y2)], fill=color, width=width)
    angle = math.atan2(y2 - y1, x2 - x1)
    head_len = max(22, width * 4.5)
    for delta in (math.pi / 6, -math.pi / 6):
        hx = x2 - head_len * math.cos(angle + delta)
        hy = y2 - head_len * math.sin(angle + delta)
        draw.line([(x2, y2), (hx, hy)], fill=color, width=width)


def render_annotations(page_img_path: Path, strokes: list[dict], out_marked: Path, out_crop: Path, color=(230, 30, 30)) -> bool:
    if not strokes or not page_img_path.is_file():
        return False
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    with Image.open(page_img_path) as base:
        im = base.convert("RGB")
    w, h = im.size
    draw = ImageDraw.Draw(im)
    line_w = max(5, int(min(w, h) * 0.0038))

    xs, ys = [], []
    for st in strokes:
        kind = st.get("tool", "pen")
        pts = st.get("points", [])
        if not pts:
            continue
        px_pts = [(p[0] * w, p[1] * h) for p in pts]
        for x, y in px_pts:
            xs.append(x)
            ys.append(y)
        if kind == "pen":
            if len(px_pts) == 1:
                x, y = px_pts[0]
                draw.ellipse([(x - line_w, y - line_w), (x + line_w, y + line_w)], fill=color)
            else:
                draw.line(px_pts, fill=color, width=line_w, joint="curve")
        elif kind == "rect" and len(px_pts) >= 2:
            x0, y0 = px_pts[0]
            x1, y1 = px_pts[-1]
            draw.rectangle([min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)], outline=color, width=line_w)
        elif kind == "arrow" and len(px_pts) >= 2:
            draw_arrow(draw, px_pts[0][0], px_pts[0][1], px_pts[-1][0], px_pts[-1][1], color, line_w)

    im.save(out_marked, format="PNG")
    if xs and ys:
        pad_x = max(140, int(w * 0.09))
        pad_y = max(140, int(h * 0.06))
        box = (
            max(0, int(min(xs) - pad_x)),
            max(0, int(min(ys) - pad_y)),
            min(w, int(max(xs) + pad_x)),
            min(h, int(max(ys) + pad_y)),
        )
        im.crop(box).save(out_crop, format="PNG")
    return True


def normalize_annot_entry(raw, default_reflowed_file: str | None = None) -> dict:
    """Support legacy list / {source, reflowed} and per-page {source, reflowed_by_page} formats."""
    if isinstance(raw, list):
        return {"source": raw, "reflowed_by_page": {}}
    if isinstance(raw, dict):
        src = raw.get("source", []) if isinstance(raw.get("source"), list) else []
        by_page: dict[str, list] = {}
        raw_by_page = raw.get("reflowed_by_page")
        if isinstance(raw_by_page, dict):
            for fname, strokes in raw_by_page.items():
                if isinstance(strokes, list) and strokes:
                    by_page[Path(fname).name] = strokes
        # Backward compatibility: migrate legacy single reflowed[] array to default_reflowed_file
        legacy_ref = raw.get("reflowed")
        if isinstance(legacy_ref, list) and legacy_ref and default_reflowed_file:
            key = Path(default_reflowed_file).name
            if key not in by_page:
                by_page[key] = legacy_ref
        return {"source": src, "reflowed_by_page": by_page}
    return {"source": [], "reflowed_by_page": {}}


def run_batch_export() -> dict:
    with LOCK:
        state = load_json(STATE_FILE, {"items": []})
        annots = load_json(ANNOT_FILE, {})
        items = state.get("items", [])

        actionable = []
        marked_count = 0
        for it in items:
            did = it["defect_id"]
            default_ref = it.get("active_reflowed_image") or (
                it.get("workbench_reflowed_images", [None])[0]
            )
            entry = normalize_annot_entry(annots.get(did), default_ref)
            src_strokes = entry["source"]
            ref_by_page = entry["reflowed_by_page"]

            page_file = it.get("workbench_page_image")
            src_marked_rel = src_crop_rel = None
            ref_exports: list[dict] = []

            if src_strokes and page_file:
                out_m = EXPORTS_DIR / f"{did}_source_marked.png"
                out_c = EXPORTS_DIR / f"{did}_source_crop.png"
                if render_annotations(PAGES_DIR / page_file, src_strokes, out_m, out_c, color=(230, 30, 30)):
                    src_marked_rel = f"04_原书疑点核对/exports/{out_m.name}"
                    src_crop_rel = f"04_原书疑点核对/exports/{out_c.name}"
                    marked_count += 1

            for ref_fname in sorted(ref_by_page.keys()):
                strokes = ref_by_page[ref_fname]
                if not strokes:
                    continue
                stem = Path(ref_fname).stem
                out_rm = EXPORTS_DIR / f"{did}_{stem}_marked.png"
                out_rc = EXPORTS_DIR / f"{did}_{stem}_crop.png"
                if render_annotations(REFLOWED_DIR / ref_fname, strokes, out_rm, out_rc, color=(230, 30, 30)):
                    ref_exports.append({
                        "image": ref_fname,
                        "marked_image_rel": f"04_原书疑点核对/exports/{out_rm.name}",
                        "crop_image_rel": f"04_原书疑点核对/exports/{out_rc.name}",
                    })
                    marked_count += 1

            first_ref_export = ref_exports[0] if ref_exports else {}
            ref_marked_rel = first_ref_export.get("marked_image_rel")
            ref_crop_rel = first_ref_export.get("crop_image_rel")

            it["marked_image_rel"] = src_marked_rel
            it["crop_image_rel"] = src_crop_rel
            it["reflowed_marked_image_rel"] = ref_marked_rel
            it["reflowed_crop_image_rel"] = ref_crop_rel
            it["reflowed_exports"] = ref_exports
            it["has_annotations"] = bool(src_strokes or ref_exports)
            decision = it.get("human_decision", "pending")
            if decision in ("confirmed_delete", "restore_with_fix", "keep_as_is"):
                it["status"] = "resolved"
            it["updated_at"] = now_iso()

            note = (it.get("human_note") or "").strip()
            if decision != "pending" or note or src_strokes or ref_exports:
                actionable.append({
                    "defect_id": did,
                    "pdf_page": it.get("pdf_page"),
                    "reflowed_pdf_page": it.get("active_reflowed_page") or (it.get("reflowed_pdf_pages") or [None])[0],
                    "reflowed_pdf_pages": it.get("reflowed_pdf_pages", []),
                    "section": it.get("section"),
                    "category": it.get("category"),
                    "human_decision": decision,
                    "human_note": note,
                    "source_marked_image_rel": src_marked_rel,
                    "source_crop_image_rel": src_crop_rel,
                    "reflowed_marked_image_rel": ref_marked_rel,
                    "reflowed_crop_image_rel": ref_crop_rel,
                    "reflowed_exports": ref_exports,
                    "pointers": it.get("pointers", {}),
                })

        state["last_batch_export_at"] = now_iso()
        save_json(STATE_FILE, state)

        if SOURCE_DEFECTS_FILE.parent.exists():
            ssot = load_json(SOURCE_DEFECTS_FILE, {"schema_version": "2.0", "items": []})
            ssot["items"] = items
            ssot["updated_at"] = now_iso()
            save_json(SOURCE_DEFECTS_FILE, ssot)

        feedback = {
            "schema_version": "2.1",
            "book_title": state.get("book_title", ""),
            "exported_at": now_iso(),
            "total_defects": len(items),
            "processed_count": len(actionable),
            "annotated_images_generated": marked_count,
            "items": actionable,
        }
        save_json(FEEDBACK_FILE, feedback)

        rel_fb = "04_原书疑点核对/feedback_manifest.json"
        agent_prompt = (
            f"我已在《{state.get('book_title', '')}》的疑点核对台完成原图与重排 PDF 对照核对并执行了一键批处理。"
            f"请读取 {PROJECT_ROOT / rel_fb}（含已合成的原图/重排页红圈批注图与局部裁片），"
            f"按每条 defect_id 的处理意见批量修正对应页面、更新 source_defects.json 状态，并重新生成交付物。"
        )
        return {
            "status": "ok",
            "processed_count": len(actionable),
            "total_defects": len(items),
            "annotated_images_generated": marked_count,
            "feedback_file": rel_fb,
            "agent_prompt": agent_prompt,
            "state": state,
        }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send_json(self, code: int, obj: dict):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_file(self, path: Path, content_type: str):
        if not path.is_file():
            self.send_error(404)
            return
        raw = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urlparse(self.path)
        p = unquote(parsed.path)
        if p in ("/", "/index.html"):
            return self._send_file(HERE / "index.html", "text/html; charset=utf-8")
        if p == "/api/state":
            with LOCK:
                state = load_json(STATE_FILE, {"items": []})
                annots = load_json(ANNOT_FILE, {})
            return self._send_json(200, {"state": state, "annotations": annots})
        if p.startswith("/pages/"):
            fname = Path(p[len("/pages/"):]).name
            target = PAGES_DIR / fname
            ctype = "image/png" if target.suffix.lower() == ".png" else "image/jpeg"
            return self._send_file(target, ctype)
        if p.startswith("/reflowed/"):
            fname = Path(p[len("/reflowed/"):]).name
            target = REFLOWED_DIR / fname
            ctype = "image/png" if target.suffix.lower() == ".png" else "image/jpeg"
            return self._send_file(target, ctype)
        self.send_error(404)

    def do_POST(self):
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if origin and urlparse(origin).netloc not in {host, f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}:
            return self._send_json(403, {"error": "cross-origin request blocked"})
        parsed = urlparse(self.path)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._send_json(400, {"error": "invalid Content-Length"})
        if length < 0 or length > 20 * 1024 * 1024:
            return self._send_json(413, {"error": "payload too large"})
        body = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(body.decode("utf-8"))
        except Exception:
            return self._send_json(400, {"error": "invalid json"})

        if parsed.path == "/api/save":
            with LOCK:
                if "state" in payload:
                    payload["state"]["last_autosave_at"] = now_iso()
                    save_json(STATE_FILE, payload["state"])
                if "annotations" in payload:
                    save_json(ANNOT_FILE, payload["annotations"])
            return self._send_json(200, {"status": "saved", "saved_at": now_iso()})

        if parsed.path == "/api/batch_process":
            if "state" in payload or "annotations" in payload:
                with LOCK:
                    if "state" in payload:
                        save_json(STATE_FILE, payload["state"])
                    if "annotations" in payload:
                        save_json(ANNOT_FILE, payload["annotations"])
            res = run_batch_export()
            return self._send_json(200, res)

        self.send_error(404)


def pick_port(preferred: int = 18420) -> int:
    for port in range(preferred, preferred + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 0


def main() -> int:
    port = pick_port(18420)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    print(f"[疑点核对台] 已启动：{url}", flush=True)
    print("提示：原图与重排 PDF 各页均可独立红圈批注，所有修改实时自动落盘，关闭浏览器不丢数据。", flush=True)
    print("按 Ctrl+C 可关闭本地服务。", flush=True)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[疑点核对台] 已安全退出。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

WORKBENCH_HTML = r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>原书疑点核对台（原图 × 重排PDF 双页对照）</title>
<style>
  :root {
    --bg: #0f172a; --panel: #1e293b; --card: #273449; --border: #334155;
    --text: #f1f5f9; --muted: #94a3b8; --accent: #38bdf8; --danger: #ef4444;
    --ok: #22c55e; --warn: #f59e0b;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: "Microsoft YaHei", "PingFang SC", system-ui, sans-serif; background: var(--bg); color: var(--text); height: 100vh; display: flex; flex-direction: column; overflow: hidden; }
  header { height: 48px; background: #0b1120; border-bottom: 1px solid var(--border); padding: 0 12px; display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-shrink: 0; }
  .brand { display: flex; align-items: center; gap: 8px; font-weight: 700; font-size: 14px; min-width: 0; }
  .pill { font-size: 11.5px; padding: 2px 8px; border-radius: 999px; background: var(--card); color: var(--muted); font-weight: 500; white-space: nowrap; }
  .pill.saved { color: #86efac; background: rgba(34,197,94,.14); }
  .top-actions { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
  button { border: 1px solid var(--border); background: var(--card); color: var(--text); padding: 4px 10px; border-radius: 6px; cursor: pointer; font-size: 12px; transition: .15s; white-space: nowrap; }
  button:hover { background: #334155; }
  button.primary { background: #0284c7; border-color: #38bdf8; font-weight: 600; }
  button.primary:hover { background: #0369a1; }
  button.danger { background: rgba(239,68,68,.16); border-color: #ef4444; color: #fecaca; }
  button.danger:hover { background: rgba(239,68,68,.3); }
  button.active { background: #0284c7; border-color: #38bdf8; color: #fff; }
  main { flex: 1; display: flex; min-height: 0; overflow: hidden; }

  /* Resizable splitters */
  .splitter-v {
    width: 6px; flex-shrink: 0; background: #0b1120; cursor: col-resize; position: relative;
    transition: background .15s; user-select: none; touch-action: none;
  }
  .splitter-v::after {
    content: ""; position: absolute; top: 50%; left: 2px; width: 2px; height: 34px;
    transform: translateY(-50%); background: #475569; border-radius: 2px;
  }
  .splitter-v:hover, .splitter-v.dragging { background: #0284c7; }
  .splitter-v:hover::after, .splitter-v.dragging::after { background: #e0f2fe; }
  .splitter-v.hidden { display: none; }

  .splitter-h {
    height: 6px; flex-shrink: 0; background: #0b1120; cursor: row-resize; position: relative;
    transition: background .15s; user-select: none; touch-action: none;
  }
  .splitter-h::after {
    content: ""; position: absolute; left: 50%; top: 2px; height: 2px; width: 38px;
    transform: translateX(-50%); background: #475569; border-radius: 2px;
  }
  .splitter-h:hover, .splitter-h.dragging { background: #0284c7; }
  .splitter-h:hover::after, .splitter-h.dragging::after { background: #e0f2fe; }

  /* Left Pane */
  .left { width: 34%; min-width: 240px; max-width: 65%; display: flex; flex-direction: column; background: var(--panel); flex-shrink: 0; min-height: 0; }
  .left.collapsed { display: none; }
  .filters { padding: 7px 10px; border-bottom: 1px solid var(--border); display: flex; gap: 5px; align-items: center; flex-wrap: wrap; flex-shrink: 0; }
  .defect-list { flex: 1; min-height: 110px; overflow-y: auto; padding: 8px 10px; display: flex; flex-direction: column; gap: 7px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; cursor: pointer; transition: .15s; }
  .card:hover { border-color: #64748b; }
  .card.selected { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); background: #1e3a5f; }
  .card-head { display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 4px; }
  .did { font-weight: 700; color: var(--accent); font-size: 12.5px; }
  .badge { font-size: 11px; padding: 1.5px 6px; border-radius: 4px; font-weight: 600; flex-shrink: 0; }
  .b-pending { background: rgba(245,158,11,.2); color: #fcd34d; }
  .b-delete { background: rgba(239,68,68,.2); color: #fca5a5; }
  .b-fix { background: rgba(56,189,248,.22); color: #7dd3fc; }
  .b-keep { background: rgba(34,197,94,.2); color: #86efac; }
  .meta { font-size: 11.5px; color: var(--muted); margin-bottom: 4px; }
  .reason { font-size: 12.5px; line-height: 1.45; color: #e2e8f0; }

  .editor { height: 225px; min-height: 150px; max-height: 65%; background: #162033; padding: 9px 10px; display: flex; flex-direction: column; gap: 7px; flex-shrink: 0; overflow: hidden; }
  .ocr-compare { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; font-size: 11.5px; flex-shrink: 0; }
  .ocr-box { background: #0f172a; border: 1px solid var(--border); border-radius: 6px; padding: 5px 7px; max-height: 76px; overflow-y: auto; line-height: 1.4; color: #cbd5e1; }
  .ocr-box b { display: block; color: var(--muted); margin-bottom: 2px; font-size: 10.5px; }
  .decision-row { display: flex; gap: 5px; flex-shrink: 0; }
  .decision-row button { flex: 1; font-size: 11.5px; padding: 5px 4px; }
  textarea { flex: 1; min-height: 52px; width: 100%; resize: none; background: #0f172a; color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 7px 9px; font-size: 12.5px; font-family: inherit; line-height: 1.45; }
  textarea:focus { outline: none; border-color: var(--accent); }

  /* Right Pane */
  .right { flex: 1; display: flex; flex-direction: column; min-width: 300px; background: #090d16; overflow: hidden; }
  .toolbar { padding: 6px 10px; background: #0f172a; border-bottom: 1px solid var(--border); display: flex; align-items: center; gap: 5px; flex-wrap: wrap; flex-shrink: 0; }
  .toolbar .sep { width: 1px; height: 18px; background: var(--border); margin: 0 2px; }
  .viewports { flex: 1; display: flex; min-height: 0; overflow: hidden; }
  .pane { display: flex; flex-direction: column; min-width: 180px; min-height: 0; overflow: hidden; }
  #pane-source { flex: 0 0 50%; }
  #pane-reflowed { flex: 1 1 50%; }
  .pane.full { flex: 1 1 100% !important; width: auto !important; }
  .pane.hidden { display: none; }
  .pane-bar { height: 32px; background: #111827; border-bottom: 1px solid #1f2937; padding: 0 8px; display: flex; align-items: center; justify-content: space-between; gap: 6px; font-size: 12px; color: #cbd5e1; flex-shrink: 0; }
  .pane-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
  .pane-bar .mini-btns { display: flex; align-items: center; gap: 4px; flex-shrink: 0; }
  .pane-bar button { padding: 2px 7px; font-size: 11px; }
  .canvas-wrap { flex: 1; overflow: auto; display: flex; justify-content: center; align-items: flex-start; padding: 12px; }
  .stage { position: relative; display: inline-block; box-shadow: 0 8px 28px rgba(0,0,0,.55); background: #fff; }
  .stage img { display: block; user-select: none; -webkit-user-drag: none; }
  .stage canvas { position: absolute; left: 0; top: 0; cursor: crosshair; }
  .empty-ref { color: #64748b; font-size: 13px; padding: 40px 20px; text-align: center; }
  .modal-bg { position: fixed; inset: 0; background: rgba(0,0,0,.72); display: none; align-items: center; justify-content: center; z-index: 99; }
  .modal { width: 640px; max-width: 92vw; background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 18px; display: flex; flex-direction: column; gap: 12px; }
  .prompt-box { background: #0f172a; border: 1px solid var(--border); border-radius: 6px; padding: 10px; font-size: 13px; line-height: 1.5; color: #e2e8f0; white-space: pre-wrap; word-break: break-all; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <button id="toggleLeftBtn" title="折叠/展开左侧疑点栏" onclick="toggleLeftPane()">◧</button>
    <span id="bookTitle">原书疑点核对台</span>
    <span class="pill" id="progressPill">加载中...</span>
    <span class="pill saved" id="savePill">已连接本地自动存档</span>
  </div>
  <div class="top-actions">
    <button class="danger" onclick="batchMarkRemainingDelete()">其余未改项一键标【确认删除】</button>
    <button class="primary" onclick="batchExportToAgent()">⚡ 一键批处理并复制指令给 Agent</button>
  </div>
</header>
<main id="mainLayout">
  <section class="left" id="leftPane">
    <div class="filters">
      <button class="active" data-filter="all" onclick="setFilter('all', this)">全部</button>
      <button data-filter="pending" onclick="setFilter('pending', this)">待处理</button>
      <button data-filter="done" onclick="setFilter('done', this)">已处理</button>
      <button data-filter="annotated" onclick="setFilter('annotated', this)">已圈点</button>
    </div>
    <div class="defect-list" id="defectList"></div>
    <div class="splitter-h" id="splitEditor" title="上下拖动调整编辑区高度（双击重置）"></div>
    <div class="editor" id="editorPane">
      <div class="ocr-compare">
        <div class="ocr-box"><b id="primaryEngineTitle">主引擎 OCR 识别片段</b><div id="primaryExcerpt">—</div></div>
        <div class="ocr-box"><b id="verifierEngineTitle">异源校验引擎片段</b><div id="verifierExcerpt">—</div></div>
      </div>
      <div class="decision-row">
        <button id="btn-confirmed_delete" onclick="setDecision('confirmed_delete')">🗑️ 确认删除</button>
        <button id="btn-restore_with_fix" onclick="setDecision('restore_with_fix')">✏️ 按意见修正/补全</button>
        <button id="btn-keep_as_is" onclick="setDecision('keep_as_is')">✅ 现稿无误保留</button>
      </div>
      <textarea id="noteInput" placeholder="输入人工核对意见（例如：右侧重排页的公式/文字改成 xxx，原图红圈处是 yyy）。输入即自动存档..."></textarea>
    </div>
  </section>

  <div class="splitter-v" id="splitMain" title="左右拖动调整左栏宽度（双击重置）"></div>

  <section class="right" id="rightPane">
    <div class="toolbar">
      <button class="active" id="mode-split" onclick="setViewMode('split')">🔀 双页</button>
      <button id="mode-source" onclick="setViewMode('source')">📷 原图</button>
      <button id="mode-reflowed" onclick="setViewMode('reflowed')">📄 重排PDF</button>
      <div class="sep"></div>
      <button class="active" id="tool-pen" onclick="setTool('pen')">🔴 红笔</button>
      <button id="tool-rect" onclick="setTool('rect')">⬜ 红框</button>
      <button id="tool-arrow" onclick="setTool('arrow')">➡️ 箭头</button>
      <div class="sep"></div>
      <button onclick="changeZoom(-0.15)">➖</button>
      <span id="zoomLabel" style="font-size:11.5px;color:#94a3b8;min-width:38px;text-align:center;">100%</span>
      <button onclick="changeZoom(0.15)">➕</button>
      <button onclick="fitAll()">适配宽度</button>
      <button onclick="resetLayout()" title="重置所有窗口分隔比例">重置布局</button>
      <span class="pill" title="输入备注时自动屏蔽快捷键；按 Esc 可退出备注框" style="margin-left:auto;">快捷键：↑/↓ 切换 · 1/2/3 决策 · Ctrl+Z 撤销</span>
    </div>

    <div class="viewports" id="viewports">
      <!-- 原图面板 -->
      <div class="pane" id="pane-source">
        <div class="pane-bar">
          <span class="pane-title" id="sourceLabel">📷 原始扫描/手写页</span>
          <div class="mini-btns">
            <button onclick="undoStroke('source')">↩️ 撤销</button>
            <button onclick="clearStrokes('source')">🧹 清空</button>
          </div>
        </div>
        <div class="canvas-wrap" id="wrap-source">
          <div class="stage">
            <img id="img-source" alt="原页高清图" />
            <canvas id="canvas-source"></canvas>
          </div>
        </div>
      </div>

      <div class="splitter-v" id="splitPages" title="左右拖动调整原图与重排PDF比例（双击重置）"></div>

      <!-- 重排 PDF 面板 -->
      <div class="pane" id="pane-reflowed">
        <div class="pane-bar">
          <span class="pane-title" id="reflowedLabel">📄 重排后 PDF 问题页</span>
          <div class="mini-btns">
            <span id="reflowedPageTabs" style="display:flex;gap:4px;"></span>
            <button onclick="undoStroke('reflowed')">↩️ 撤销</button>
            <button onclick="clearStrokes('reflowed')">🧹 清空</button>
          </div>
        </div>
        <div class="canvas-wrap" id="wrap-reflowed">
          <div class="stage" id="stage-reflowed">
            <img id="img-reflowed" alt="重排PDF对应页" />
            <canvas id="canvas-reflowed"></canvas>
          </div>
          <div class="empty-ref" id="empty-reflowed" style="display:none;">当前疑点暂无匹配的重排 PDF 渲染页</div>
        </div>
      </div>
    </div>
  </section>
</main>

<div class="modal-bg" id="modalBg">
  <div class="modal">
    <h3 style="font-size:16px;">✅ 批处理完成，已生成红圈批注图与返工清单</h3>
    <div id="modalStats" style="font-size:13px;color:#cbd5e1;"></div>
    <div class="prompt-box" id="agentPromptText"></div>
    <div style="display:flex;justify-content:flex-end;gap:8px;">
      <button onclick="copyPrompt()">重新复制指令</button>
      <button class="primary" onclick="document.getElementById('modalBg').style.display='none'">关闭</button>
    </div>
  </div>
</div>

<script>
let appState = { book_title: '', items: [] };
let annotations = {};
let activeId = null;
let currentFilter = 'all';
let currentTool = 'pen';
let viewMode = 'split';
let zoom = 1.0;
let baseW = { source: 440, reflowed: 440 };
let drawingSide = null;
let lastCanvasSide = 'source';
let currentStroke = null;
let saveTimer = null;
let isExporting = false;

const LAYOUT_KEY = 'defect_workbench_layout_v2';
const noteInput = document.getElementById('noteInput');
const els = {
  source: { img: document.getElementById('img-source'), canvas: document.getElementById('canvas-source'), wrap: document.getElementById('wrap-source') },
  reflowed: { img: document.getElementById('img-reflowed'), canvas: document.getElementById('canvas-reflowed'), wrap: document.getElementById('wrap-reflowed') },
};

function saveLayoutPref(patch) {
  try {
    const cur = JSON.parse(localStorage.getItem(LAYOUT_KEY) || '{}');
    localStorage.setItem(LAYOUT_KEY, JSON.stringify({ ...cur, ...patch }));
  } catch (e) {}
}

function restoreLayoutPref() {
  try {
    const pref = JSON.parse(localStorage.getItem(LAYOUT_KEY) || '{}');
    if (pref.leftPct) document.getElementById('leftPane').style.width = pref.leftPct + '%';
    if (pref.editorPx) document.getElementById('editorPane').style.height = pref.editorPx + 'px';
    if (pref.sourcePct) document.getElementById('pane-source').style.flex = `0 0 ${pref.sourcePct}%`;
  } catch (e) {}
}

function resetLayout() {
  document.getElementById('leftPane').classList.remove('collapsed');
  document.getElementById('splitMain').classList.remove('hidden');
  document.getElementById('leftPane').style.width = '34%';
  document.getElementById('editorPane').style.height = '225px';
  document.getElementById('pane-source').style.flex = '0 0 50%';
  try { localStorage.removeItem(LAYOUT_KEY); } catch (e) {}
  setTimeout(fitAll, 30);
}

function toggleLeftPane() {
  const lp = document.getElementById('leftPane');
  const sp = document.getElementById('splitMain');
  const collapsed = lp.classList.toggle('collapsed');
  sp.classList.toggle('hidden', collapsed);
  setTimeout(fitAll, 30);
}

function initSplitters() {
  const sMain = document.getElementById('splitMain');
  const leftPane = document.getElementById('leftPane');
  const mainEl = document.getElementById('mainLayout');
  let dragMain = false;
  sMain.addEventListener('pointerdown', (e) => {
    dragMain = true; sMain.classList.add('dragging'); sMain.setPointerCapture(e.pointerId);
  });
  sMain.addEventListener('pointermove', (e) => {
    if (!dragMain) return;
    const rect = mainEl.getBoundingClientRect();
    const pct = Math.min(62, Math.max(16, ((e.clientX - rect.left) / rect.width) * 100));
    leftPane.style.width = pct.toFixed(2) + '%';
    saveLayoutPref({ leftPct: Number(pct.toFixed(2)) });
  });
  sMain.addEventListener('pointerup', () => {
    if (!dragMain) return;
    dragMain = false; sMain.classList.remove('dragging'); fitAll();
  });
  sMain.addEventListener('dblclick', () => {
    leftPane.style.width = '34%'; saveLayoutPref({ leftPct: 34 }); fitAll();
  });

  const sPages = document.getElementById('splitPages');
  const srcPane = document.getElementById('pane-source');
  const vpEl = document.getElementById('viewports');
  let dragPages = false;
  sPages.addEventListener('pointerdown', (e) => {
    dragPages = true; sPages.classList.add('dragging'); sPages.setPointerCapture(e.pointerId);
  });
  sPages.addEventListener('pointermove', (e) => {
    if (!dragPages) return;
    const rect = vpEl.getBoundingClientRect();
    const pct = Math.min(82, Math.max(18, ((e.clientX - rect.left) / rect.width) * 100));
    srcPane.style.flex = `0 0 ${pct.toFixed(2)}%`;
    saveLayoutPref({ sourcePct: Number(pct.toFixed(2)) });
  });
  sPages.addEventListener('pointerup', () => {
    if (!dragPages) return;
    dragPages = false; sPages.classList.remove('dragging'); fitAll();
  });
  sPages.addEventListener('dblclick', () => {
    srcPane.style.flex = '0 0 50%'; saveLayoutPref({ sourcePct: 50 }); fitAll();
  });

  const sEd = document.getElementById('splitEditor');
  const edPane = document.getElementById('editorPane');
  let dragEd = false;
  sEd.addEventListener('pointerdown', (e) => {
    dragEd = true; sEd.classList.add('dragging'); sEd.setPointerCapture(e.pointerId);
  });
  sEd.addEventListener('pointermove', (e) => {
    if (!dragEd) return;
    const rect = leftPane.getBoundingClientRect();
    const h = Math.min(rect.height * 0.65, Math.max(150, rect.bottom - e.clientY));
    edPane.style.height = Math.round(h) + 'px';
    saveLayoutPref({ editorPx: Math.round(h) });
  });
  sEd.addEventListener('pointerup', () => {
    if (!dragEd) return;
    dragEd = false; sEd.classList.remove('dragging');
  });
  sEd.addEventListener('dblclick', () => {
    edPane.style.height = '225px'; saveLayoutPref({ editorPx: 225 });
  });
}

function itemById(did) {
  return appState.items.find(x => x.defect_id === did) || null;
}

function normAnnot(did) {
  const raw = annotations[did];
  if (Array.isArray(raw)) {
    annotations[did] = { source: raw, reflowed_by_page: {} };
  } else if (!raw || typeof raw !== 'object') {
    annotations[did] = { source: [], reflowed_by_page: {} };
  } else {
    if (!Array.isArray(raw.source)) raw.source = [];
    if (!raw.reflowed_by_page || typeof raw.reflowed_by_page !== 'object') {
      raw.reflowed_by_page = {};
    }
    // Migrate legacy single reflowed[] array cleanly onto the item's primary reflowed page
    if (Array.isArray(raw.reflowed) && raw.reflowed.length > 0) {
      const it = itemById(did);
      const fallbackFile = it && (it.active_reflowed_image || (it.workbench_reflowed_images || [])[0]);
      if (fallbackFile && !raw.reflowed_by_page[fallbackFile]) {
        raw.reflowed_by_page[fallbackFile] = raw.reflowed;
      }
      delete raw.reflowed;
    }
  }
  return annotations[did];
}

function getStrokeList(did, side) {
  const a = normAnnot(did);
  if (side === 'source') return a.source;
  const it = itemById(did);
  const fname = it && it.active_reflowed_image;
  if (!fname) return [];
  if (!Array.isArray(a.reflowed_by_page[fname])) a.reflowed_by_page[fname] = [];
  return a.reflowed_by_page[fname];
}

function annotCount(did) {
  const a = normAnnot(did);
  let refCount = 0;
  for (const arr of Object.values(a.reflowed_by_page || {})) {
    if (Array.isArray(arr)) refCount += arr.length;
  }
  return a.source.length + refCount;
}

async function init() {
  restoreLayoutPref();
  initSplitters();
  const res = await fetch('/api/state');
  const data = await res.json();
  appState = data.state || { items: [] };
  annotations = data.annotations || {};
  document.getElementById('bookTitle').textContent = `原书疑点核对台 · ${appState.book_title || ''}`;
  if (appState.items.length > 0) activeId = appState.items[0].defect_id;
  bindCanvas('source');
  bindCanvas('reflowed');
  renderList();
  loadActive();
}

function activeItem() {
  return itemById(activeId);
}

function badgeInfo(dec) {
  if (dec === 'confirmed_delete') return ['已标删除', 'b-delete'];
  if (dec === 'restore_with_fix') return ['按意见修正', 'b-fix'];
  if (dec === 'keep_as_is') return ['保留现稿', 'b-keep'];
  return ['待处理', 'b-pending'];
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
}

function getFilteredItems() {
  return appState.items.filter(it => {
    const dec = it.human_decision || 'pending';
    const hasAnn = annotCount(it.defect_id) > 0;
    if (currentFilter === 'pending') return dec === 'pending';
    if (currentFilter === 'done') return dec !== 'pending';
    if (currentFilter === 'annotated') return hasAnn;
    return true;
  });
}

function renderList() {
  const total = appState.items.length;
  const done = appState.items.filter(x => x.human_decision && x.human_decision !== 'pending').length;
  document.getElementById('progressPill').textContent = `已核对 ${done} / ${total}`;

  const list = document.getElementById('defectList');
  list.innerHTML = '';
  const filtered = getFilteredItems();

  for (const it of filtered) {
    const [label, cls] = badgeInfo(it.human_decision || 'pending');
    const totalAnn = annotCount(it.defect_id);
    const annTag = totalAnn ? ` · 圈点${totalAnn}` : '';
    const refPages = (it.reflowed_pdf_pages || []).length ? ` → 重排p.${it.reflowed_pdf_pages.join(',')}` : '';
    const div = document.createElement('div');
    div.className = 'card' + (it.defect_id === activeId ? ' selected' : '');
    div.onclick = () => { activeId = it.defect_id; renderList(); loadActive(); };
    div.innerHTML = `
      <div class="card-head">
        <span class="did">${escapeHtml(String(it.defect_id || ''))} · 原图p.${escapeHtml(String(it.pdf_page ?? ''))}${escapeHtml(refPages)}</span>
        <span class="badge ${cls}">${label}${annTag}</span>
      </div>
      <div class="meta">${escapeHtml(it.section || '')} ｜ ${escapeHtml(it.category || '')}</div>
      <div class="reason">${escapeHtml(it.reason || '')}</div>
    `;
    list.appendChild(div);
  }
}

function renderReflowedTabs(it) {
  const refImgs = it.workbench_reflowed_images || [];
  const refPages = it.reflowed_pdf_pages || [];
  const tabsEl = document.getElementById('reflowedPageTabs');
  tabsEl.innerHTML = '';
  if (refImgs.length <= 1) return;
  const a = normAnnot(it.defect_id);
  refImgs.forEach((fname, idx) => {
    const b = document.createElement('button');
    const cnt = (a.reflowed_by_page[fname] || []).length;
    b.textContent = `p.${refPages[idx] || idx + 1}` + (cnt > 0 ? ` (${cnt})` : '');
    b.className = fname === it.active_reflowed_image ? 'active' : '';
    b.onclick = () => {
      it.active_reflowed_image = fname;
      it.active_reflowed_page = refPages[idx] || null;
      loadActive();
      scheduleSave();
    };
    tabsEl.appendChild(b);
  });
}

function loadActive() {
  const it = activeItem();
  if (!it) return;
  if (appState.primary_label) document.getElementById('primaryEngineTitle').textContent = appState.primary_label;
  if (appState.verifier_label) document.getElementById('verifierEngineTitle').textContent = appState.verifier_label;
  document.getElementById('primaryExcerpt').textContent = it.primary_excerpt || it.excerpt_primary || it.cloud_excerpt || '（无）';
  document.getElementById('verifierExcerpt').textContent = it.verifier_excerpt || it.xiaomi_excerpt || '（无）';
  noteInput.value = it.human_note || '';
  for (const k of ['confirmed_delete', 'restore_with_fix', 'keep_as_is']) {
    document.getElementById('btn-' + k).classList.toggle('active', it.human_decision === k);
  }

  document.getElementById('sourceLabel').textContent = `📷 原图 第${it.pdf_page}页`;
  document.getElementById('sourceLabel').title = it.workbench_page_image || '';
  if (it.workbench_page_image) {
    const srcUrl = '/pages/' + encodeURIComponent(it.workbench_page_image);
    if (!els.source.img.src.endsWith(srcUrl)) {
      els.source.img.onload = () => fitSide('source');
      els.source.img.src = srcUrl;
    } else {
      redrawSide('source');
    }
  }

  const refImgs = it.workbench_reflowed_images || [];
  const refPages = it.reflowed_pdf_pages || [];

  if (refImgs.length > 0) {
    document.getElementById('stage-reflowed').style.display = 'inline-block';
    document.getElementById('empty-reflowed').style.display = 'none';
    if (!it.active_reflowed_image || !refImgs.includes(it.active_reflowed_image)) {
      it.active_reflowed_image = refImgs[0];
      it.active_reflowed_page = refPages[0] || null;
    }
    renderReflowedTabs(it);
    const pLabel = it.active_reflowed_page ? `第${it.active_reflowed_page}页` : it.active_reflowed_image;
    document.getElementById('reflowedLabel').textContent = `📄 重排PDF ${pLabel}`;
    const refUrl = '/reflowed/' + encodeURIComponent(it.active_reflowed_image);
    if (!els.reflowed.img.src.endsWith(refUrl)) {
      els.reflowed.img.onload = () => fitSide('reflowed');
      els.reflowed.img.src = refUrl;
    } else {
      redrawSide('reflowed');
    }
  } else {
    document.getElementById('reflowedPageTabs').innerHTML = '';
    document.getElementById('reflowedLabel').textContent = '📄 重排PDF：未匹配';
    document.getElementById('stage-reflowed').style.display = 'none';
    document.getElementById('empty-reflowed').style.display = 'block';
  }
}

function setViewMode(mode) {
  viewMode = mode;
  for (const m of ['split', 'source', 'reflowed']) {
    document.getElementById('mode-' + m).classList.toggle('active', m === mode);
  }
  const pSrc = document.getElementById('pane-source');
  const pRef = document.getElementById('pane-reflowed');
  const sPages = document.getElementById('splitPages');
  pSrc.classList.toggle('hidden', mode === 'reflowed');
  pRef.classList.toggle('hidden', mode === 'source');
  pSrc.classList.toggle('full', mode === 'source');
  pRef.classList.toggle('full', mode === 'reflowed');
  sPages.classList.toggle('hidden', mode !== 'split');
  setTimeout(fitAll, 30);
}

function setFilter(f, btn) {
  currentFilter = f;
  document.querySelectorAll('.filters button').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  renderList();
}

function setDecision(dec) {
  const it = activeItem();
  if (!it) return;
  it.human_decision = dec;
  renderList();
  loadActive();
  scheduleSave();
}

noteInput.addEventListener('input', () => {
  const it = activeItem();
  if (!it) return;
  it.human_note = noteInput.value;
  if (noteInput.value.trim() && (!it.human_decision || it.human_decision === 'pending')) {
    it.human_decision = 'restore_with_fix';
    renderList();
    for (const k of ['confirmed_delete', 'restore_with_fix', 'keep_as_is']) {
      document.getElementById('btn-' + k).classList.toggle('active', it.human_decision === k);
    }
  }
  scheduleSave();
});

function setTool(t) {
  currentTool = t;
  for (const k of ['pen', 'rect', 'arrow']) {
    document.getElementById('tool-' + k).classList.toggle('active', k === t);
  }
}

function fitSide(side) {
  const wrap = els[side].wrap;
  if (!wrap || wrap.clientWidth <= 0) return;
  baseW[side] = Math.max(160, wrap.clientWidth - 28);
  applySize(side);
}

function fitAll() {
  zoom = 1.0;
  fitSide('source');
  fitSide('reflowed');
}

function changeZoom(delta) {
  zoom = Math.min(2.6, Math.max(0.45, zoom + delta));
  applySize('source');
  applySize('reflowed');
}

function applySize(side) {
  const img = els[side].img;
  const cvs = els[side].canvas;
  if (!img.naturalWidth) return;
  const w = Math.round(baseW[side] * zoom);
  const h = Math.round(w * (img.naturalHeight / img.naturalWidth));
  img.style.width = w + 'px';
  img.style.height = h + 'px';
  cvs.width = w;
  cvs.height = h;
  document.getElementById('zoomLabel').textContent = Math.round(zoom * 100) + '%';
  redrawSide(side);
}

function redrawSide(side) {
  const cvs = els[side].canvas;
  const ctx = cvs.getContext('2d');
  ctx.clearRect(0, 0, cvs.width, cvs.height);
  const it = activeItem();
  if (!it) return;
  const strokes = getStrokeList(it.defect_id, side);
  const all = (drawingSide === side && currentStroke) ? [...strokes, currentStroke] : strokes;
  ctx.strokeStyle = '#ef4444';
  ctx.fillStyle = '#ef4444';
  ctx.lineWidth = Math.max(2.4, cvs.width * 0.0045);
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';

  for (const st of all) {
    const pts = st.points || [];
    if (!pts.length) continue;
    const px = pts.map(p => [p[0] * cvs.width, p[1] * cvs.height]);
    if (st.tool === 'pen') {
      ctx.beginPath();
      ctx.moveTo(px[0][0], px[0][1]);
      for (let i = 1; i < px.length; i++) ctx.lineTo(px[i][0], px[i][1]);
      ctx.stroke();
    } else if (st.tool === 'rect' && px.length >= 2) {
      const [x0, y0] = px[0], [x1, y1] = px[px.length - 1];
      ctx.strokeRect(Math.min(x0, x1), Math.min(y0, y1), Math.abs(x1 - x0), Math.abs(y1 - y0));
    } else if (st.tool === 'arrow' && px.length >= 2) {
      const [x1, y1] = px[0], [x2, y2] = px[px.length - 1];
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      const ang = Math.atan2(y2 - y1, x2 - x1);
      const hl = 13;
      ctx.beginPath();
      ctx.moveTo(x2, y2); ctx.lineTo(x2 - hl * Math.cos(ang - 0.5), y2 - hl * Math.sin(ang - 0.5));
      ctx.moveTo(x2, y2); ctx.lineTo(x2 - hl * Math.cos(ang + 0.5), y2 - hl * Math.sin(ang + 0.5));
      ctx.stroke();
    }
  }
}

function getNormPoint(cvs, e) {
  const rect = cvs.getBoundingClientRect();
  return [
    Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width)),
    Math.min(1, Math.max(0, (e.clientY - rect.top) / rect.height)),
  ];
}

function bindCanvas(side) {
  const cvs = els[side].canvas;
  cvs.addEventListener('pointerdown', (e) => {
    const it = activeItem();
    if (!it) return;
    if (side === 'reflowed' && !it.active_reflowed_image) return;
    drawingSide = side;
    lastCanvasSide = side;
    cvs.setPointerCapture(e.pointerId);
    currentStroke = { tool: currentTool, points: [getNormPoint(cvs, e)] };
    redrawSide(side);
  });
  cvs.addEventListener('pointermove', (e) => {
    if (drawingSide !== side || !currentStroke) return;
    const pt = getNormPoint(cvs, e);
    if (currentStroke.tool === 'pen') currentStroke.points.push(pt);
    else currentStroke.points = [currentStroke.points[0], pt];
    redrawSide(side);
  });
  cvs.addEventListener('pointerup', () => {
    if (drawingSide !== side || !currentStroke || !activeId) return;
    getStrokeList(activeId, side).push(currentStroke);
    drawingSide = null;
    currentStroke = null;
    redrawSide(side);
    const it = activeItem();
    if (it && side === 'reflowed') renderReflowedTabs(it);
    renderList();
    scheduleSave();
  });
}

function undoStroke(side) {
  if (!activeId) return;
  const arr = getStrokeList(activeId, side);
  if (!arr.length) return;
  arr.pop();
  redrawSide(side);
  const it = activeItem();
  if (it && side === 'reflowed') renderReflowedTabs(it);
  renderList();
  scheduleSave();
}

function clearStrokes(side) {
  const it = activeItem();
  if (!it) return;
  const a = normAnnot(it.defect_id);
  if (side === 'source') {
    a.source = [];
  } else if (it.active_reflowed_image) {
    a.reflowed_by_page[it.active_reflowed_image] = [];
    renderReflowedTabs(it);
  }
  redrawSide(side);
  renderList();
  scheduleSave();
}

function cancelPendingSave() {
  if (saveTimer) {
    clearTimeout(saveTimer);
    saveTimer = null;
  }
}

function scheduleSave() {
  if (isExporting) return;
  document.getElementById('savePill').textContent = '保存中...';
  cancelPendingSave();
  saveTimer = setTimeout(doSave, 300);
}

async function doSave() {
  if (isExporting) return;
  saveTimer = null;
  try {
    const res = await fetch('/api/save', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ state: appState, annotations }),
    });
    const d = await res.json();
    document.getElementById('savePill').textContent = `✅ 已自动存档 ${(d.saved_at || '').slice(11, 19)}`;
  } catch (err) {
    document.getElementById('savePill').textContent = '⚠️ 本地服务未响应';
  }
}

function batchMarkRemainingDelete() {
  let count = 0;
  for (const it of appState.items) {
    if (!it.human_decision || it.human_decision === 'pending') {
      it.human_decision = 'confirmed_delete';
      count++;
    }
  }
  renderList();
  loadActive();
  cancelPendingSave();
  doSave();
  alert(`已将剩余 ${count} 条未处理疑点全部标记为【确认删除】并自动存档。`);
}

let lastPrompt = '';
async function batchExportToAgent() {
  // Prevent a queued debounced /api/save from arriving after /api/batch_process and overwriting exports
  cancelPendingSave();
  isExporting = true;
  document.getElementById('savePill').textContent = '批处理导出中...';
  try {
    const res = await fetch('/api/batch_process', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ state: appState, annotations }),
    });
    const data = await res.json();
    if (data.state) appState = data.state;
    lastPrompt = data.agent_prompt || '';
    document.getElementById('savePill').textContent = '✅ 批处理已落盘';
    document.getElementById('modalStats').textContent =
      `共 ${data.total_defects} 条疑点，已整理 ${data.processed_count} 条意见，合成并裁切 ${data.annotated_images_generated} 组红圈高清批注图（含原图与各重排页，已写入 ${data.feedback_file} 并同步 06_归档QA/source_defects.json）。`;
    document.getElementById('agentPromptText').textContent = lastPrompt;
    document.getElementById('modalBg').style.display = 'flex';
    copyPrompt();
  } finally {
    isExporting = false;
  }
}

function copyPrompt() {
  if (navigator.clipboard && lastPrompt) navigator.clipboard.writeText(lastPrompt).catch(() => {});
}

function stepDefect(delta) {
  const filtered = getFilteredItems();
  if (!filtered.length) return;
  const idx = filtered.findIndex(x => x.defect_id === activeId);
  const nextIdx = idx < 0 ? 0 : Math.min(filtered.length - 1, Math.max(0, idx + delta));
  activeId = filtered[nextIdx].defect_id;
  renderList();
  loadActive();
  const sel = document.querySelector('.defect-list .card.selected');
  if (sel) sel.scrollIntoView({ block: 'nearest' });
}

document.addEventListener('keydown', (e) => {
  const modalOpen = document.getElementById('modalBg').style.display === 'flex';
  if (modalOpen) {
    if (e.key === 'Escape') document.getElementById('modalBg').style.display = 'none';
    return;
  }
  const tag = (e.target && e.target.tagName) || '';
  const inEditable = tag === 'TEXTAREA' || tag === 'INPUT' || tag === 'SELECT' || (e.target && e.target.isContentEditable);
  if (inEditable) {
    if (e.key === 'Escape') e.target.blur();
    return;
  }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
    e.preventDefault();
    undoStroke(lastCanvasSide);
    return;
  }
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === 'ArrowUp') { e.preventDefault(); stepDefect(-1); }
  else if (e.key === 'ArrowDown') { e.preventDefault(); stepDefect(1); }
  else if (e.key === '1') { e.preventDefault(); setDecision('confirmed_delete'); }
  else if (e.key === '2') { e.preventDefault(); setDecision('restore_with_fix'); }
  else if (e.key === '3') { e.preventDefault(); setDecision('keep_as_is'); }
});

window.addEventListener('resize', () => { fitSide('source'); fitSide('reflowed'); });
window.addEventListener('beforeunload', () => {
  if (typeof isExporting !== 'undefined' && isExporting) return;
  cancelPendingSave();
  navigator.sendBeacon('/api/save', JSON.stringify({ state: appState, annotations }));
});

init();
</script>
</body>
</html>
'''

LAUNCH_BAT = r'''@echo off
chcp 65001 >nul
cd /d "%~dp0"
python workbench_server.py
pause
'''

LAUNCH_SH = '''#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if command -v python3 >/dev/null 2>&1; then
  exec python3 workbench_server.py
else
  exec python workbench_server.py
fi
'''


def validate_reflowed_binding(root: Path, pdf: Path, book_title: str, expected_version: str | None = None) -> dict:
    root, pdf = root.resolve(), pdf.resolve()
    if not pdf.is_relative_to(root) or not pdf.is_file():
        raise ValueError("Reflowed PDF must exist inside the project")
    companion = pdf.with_suffix(".json")
    if not companion.is_file():
        raise ValueError(f"Unverified reflowed PDF: missing build binding {companion.name}")
    data = load_json(companion)
    binding = data.get("build_binding", {})
    if not isinstance(binding, dict) or data.get("book_title") != book_title or binding.get("book") != book_title:
        raise ValueError("Reflowed PDF project/book binding mismatch")
    if expected_version is not None and binding.get("version") != expected_version:
        raise ValueError("Stale reflowed PDF: version mismatch")
    if binding.get("pdf_sha256") != sha256_file(pdf):
        raise ValueError("Stale reflowed PDF: PDF hash mismatch")
    source = locked_source(root, required=True)
    if binding.get("source_pdf") != source:
        raise ValueError("Stale reflowed PDF: source PDF binding mismatch")
    md = binding.get("source_md")
    if not isinstance(md, dict) or not isinstance(md.get("path"), str):
        raise ValueError("Unverified reflowed PDF: missing source Markdown binding")
    md_path = (root / md["path"]).resolve()
    if Path(md["path"]).is_absolute() or not md_path.is_relative_to(root) or not md_path.is_file() or sha256_file(md_path) != md.get("sha256"):
        raise ValueError("Stale reflowed PDF: source Markdown changed or missing")
    if pdf.parent.name == "02_样页审阅" and (not isinstance(expected_version, str) or not expected_version.strip()):
        raise ValueError("Sample PDF fallback requires --version or current defect/project version metadata")
    return binding


def detect_reflowed_pdf(root: Path, book_title: str, expected_version: str | None = None) -> Path | None:
    """Use only a named, hash-bound current build; never pick an arbitrary PDF."""
    for sub in ("05_最终交付", "02_样页审阅"):
        candidate = root / sub / f"{book_title}.pdf"
        if candidate.is_file():
            validate_reflowed_binding(root, candidate, book_title, expected_version)
            return candidate
        if (root / sub).is_dir() and any((root / sub).glob("*.pdf")):
            raise ValueError(f"Unverified PDFs in {sub}; use --reflowed-pdf with a current build binding")
    return None


def prepare_source_page_images(root: Path, items: list[dict], pages: Path, dpi: int = 180) -> list[dict]:
    """Reuse only hash-bound renders. Unbound/stale pointer images are rerendered."""
    if not items:
        return []
    source = locked_source(root, required=True)
    cache_path = pages.parent / "source_page_cache.json"
    try:
        cache = load_json(cache_path) if cache_path.is_file() else {}
    except (ValueError, OSError):
        cache = {}
    records, warnings = {}, []
    pages.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(root / source["path"]) as document:
        for item in items:
            page = item.get("pdf_page")
            if type(page) is not int or not 1 <= page <= len(document):
                raise ValueError(f"Invalid source pdf_page for {item.get('defect_id')}")
            filename = f"source_p{page:04d}.png"
            output = pages / filename
            pointers = item.get("pointers", {})
            src_rel = pointers.get("source_image_rel")
            pointer = (root / src_rel).resolve() if isinstance(src_rel, str) else None
            if pointer and not pointer.is_relative_to(root.resolve()):
                raise ValueError("Source image pointer escapes project")
            valid_pointer = (pointer and pointer.is_file() and pointers.get("source_pdf_sha256") == source["sha256"]
                             and pointers.get("source_image_sha256") == sha256_file(pointer)
                             and pointers.get("source_pdf_page") == page)
            expected = {"source_pdf_sha256": source["sha256"], "pdf_page": page, "dpi": dpi,
                        "pointer_sha256": sha256_file(pointer) if valid_pointer else None}
            old = records.get(filename, cache.get(filename, {}))
            fresh = (isinstance(old, dict) and all(old.get(k) == v for k, v in expected.items())
                     and output.is_file() and old.get("image_sha256") == sha256_file(output))
            if not fresh:
                if valid_pointer:
                    shutil.copy2(pointer, output)
                else:
                    document[page - 1].get_pixmap(dpi=dpi).save(output)
                warnings.append({"page": page, "issue": "source_page_cache_refreshed",
                                 "reason": "stale_or_unbound_image", "method": "verified_pointer" if valid_pointer else "locked_pdf_render"})
            records[filename] = {**expected, "image_sha256": sha256_file(output)}
            item["workbench_page_image"] = filename
    cache_path.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return warnings


def map_defects_to_reflowed_pdf(items: list[dict], pdf_path: Path, out_dir: Path, dpi: int = 180,
                                *, book_map: dict | None = None) -> dict[str, list[int]]:
    """Locate which reflowed PDF page(s) correspond to each defect_id, and render only those pages."""
    from _provenance import resolve_printed_folio

    out_dir.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(str(pdf_path)) as doc:
        page_texts = [pg.get_text("text", sort=True) for pg in doc]
        total_pages = len(page_texts)

        # Probe ONLY leading front-matter pages for an optional front defect summary table,
        # stopping immediately once actual body page markers appear (never mis-triggers on body/appendix text).
        body_start_idx = 0
        front_probe_limit = min(5, max(0, total_pages - 1))
        page_marker_re = re.compile(r"(?:原笔记|原书)(?:\s+(前言|目录))?\s*p\.(\d+)\b")
        for idx in range(front_probe_limit):
            txt = page_texts[idx]
            if page_marker_re.search(txt):
                break
            if any(kw in txt for kw in ("疑点汇总", "疑点核对状态", "原书疑点清单", "待确认疑点汇总")):
                body_start_idx = idx + 1

        ns_page_spans: dict[tuple[str, int], list[int]] = {}
        orig_page_spans: dict[int, list[int]] = {}
        last_end_page = body_start_idx + 1
        for idx in range(body_start_idx, total_pages):
            for m in page_marker_re.finditer(page_texts[idx]):
                ns = (m.group(1) or "").strip()
                orig_no = int(m.group(2))
                end_p = idx + 1
                start_p = min(last_end_page, end_p)
                span = list(range(start_p, end_p + 1))
                ns_page_spans[(ns, orig_no)] = span
                if not ns or orig_no not in orig_page_spans:
                    orig_page_spans[orig_no] = span
                last_end_page = end_p + 1 if end_p < total_pages else end_p

        compact_pages = [re.sub(r"\s+", "", t).casefold() for t in page_texts]
        needed_pages: set[int] = set()
        mapping: dict[str, list[int]] = {}

        for it in items:
            did = it["defect_id"]
            orig_p = it.get("pdf_page")
            hits: list[int] = []

            did_re = re.compile(rf"(?:疑点|复核)\s*{re.escape(did)}|{re.escape(did)}\b")
            for idx in range(body_start_idx, total_pages):
                if did_re.search(page_texts[idx]):
                    hits.append(idx + 1)

            probe = it.get("reflowed_probe")
            if not hits and isinstance(probe, str) and probe.strip():
                needle = re.sub(r"\s+", "", probe).casefold()
                for idx in range(body_start_idx, len(compact_pages)):
                    if needle in compact_pages[idx]:
                        hits.append(idx + 1)

            if not hits:
                if isinstance(it.get("printed_page"), int):
                    folio_ns = str(it.get("folio_namespace") or "").strip()
                    folio_no = int(it["printed_page"])
                    hits = list(ns_page_spans.get((folio_ns, folio_no)) or orig_page_spans.get(folio_no) or [])
                elif isinstance(orig_p, int):
                    folio = resolve_printed_folio(orig_p, book_map) if book_map else {"printed_page": orig_p, "namespace": ""}
                    f_ns, f_no = folio.get("namespace", ""), folio.get("printed_page")
                    if isinstance(f_no, int) and (f_ns, f_no) in ns_page_spans:
                        hits = list(ns_page_spans[(f_ns, f_no)])
                    elif isinstance(f_no, int) and not f_ns and f_no in orig_page_spans:
                        hits = list(orig_page_spans[f_no])
                    elif orig_p in orig_page_spans:
                        hits = list(orig_page_spans[orig_p])

            if not hits and isinstance(it.get("section"), str):
                parts = it["section"].split()
                sec_key = parts[-1][:8] if parts else ""
                for idx in range(body_start_idx, total_pages):
                    if sec_key and sec_key in page_texts[idx]:
                        hits.append(idx + 1)

            hits = sorted(set(hits))
            mapping[did] = hits
            needed_pages.update(hits)

        for pno in sorted(needed_pages):
            pix = doc[pno - 1].get_pixmap(dpi=dpi)
            pix.save(str(out_dir / f"reflowed_p{pno:03d}.png"))
    return mapping


def main() -> int:
    parser = argparse.ArgumentParser(description="Build 04_原书疑点核对 HTML workbench with Original | Reflowed PDF dual view.")
    parser.add_argument("--project", required=True, help="Project root directory")
    parser.add_argument("--defects", default=None, help="Path to source_defects.json")
    parser.add_argument("--reflowed-pdf", default=None, help="Project-local reflowed PDF with current build binding")
    parser.add_argument("--version", help="Expected build version (defaults to defect/project metadata when present)")
    parser.add_argument("--allow-unverified-reflowed", action="store_true", help="Explicit --reflowed-pdf override; requires --override-reason")
    parser.add_argument("--override-reason", help="Provenance/reason for accepting an unverified PDF")
    parser.add_argument("--pdf-dpi", type=int, default=180, help="Render DPI for reflowed PDF pages")
    args = parser.parse_args()

    root = Path(args.project).resolve()
    defects_path = Path(args.defects).resolve() if args.defects else (root / "06_归档QA" / "source_defects.json")
    if not defects_path.is_file():
        raise SystemExit(f"[ERROR] Defects file not found: {defects_path}")

    wb_dir = root / "04_原书疑点核对"
    pages_dir = wb_dir / "pages"
    reflowed_dir = wb_dir / "reflowed_pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    ssot = json.loads(read_utf8(defects_path))
    book_title = ssot.get("book_title", root.name)
    items = ssot.get("items", [])
    for item in items:
        for key in ("reflowed_pdf_pages", "workbench_reflowed_images", "active_reflowed_page", "active_reflowed_image"):
            item.pop(key, None)
    pm_path = root / "01_工程" / "00_共享" / "project_manifest.json"
    pm = load_json(pm_path) if pm_path.is_file() else {}
    expected_version = args.version if args.version is not None else ssot.get("version", pm.get("book", {}).get("version"))
    if args.allow_unverified_reflowed and not (args.reflowed_pdf and args.override_reason and args.override_reason.strip()):
        parser.error("--allow-unverified-reflowed requires --reflowed-pdf and --override-reason")
    try:
        reflowed_pdf = Path(args.reflowed_pdf).resolve() if args.reflowed_pdf else detect_reflowed_pdf(root, book_title, expected_version)
        if reflowed_pdf and (not reflowed_pdf.is_relative_to(root) or not reflowed_pdf.is_file()):
            raise ValueError("Reflowed PDF must exist inside project")
        if reflowed_pdf and not args.allow_unverified_reflowed:
            validate_reflowed_binding(root, reflowed_pdf, book_title, expected_version)
        image_warnings = prepare_source_page_images(root, items, pages_dir, args.pdf_dpi)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

    # Preserve any existing user decisions/notes already saved in defects_state.json
    prev_map = {}
    state_file = wb_dir / "defects_state.json"
    if state_file.is_file():
        try:
            prev = json.loads(read_utf8(state_file))
            prev_map = {x["defect_id"]: x for x in prev.get("items", []) if "defect_id" in x}
        except Exception:
            pass

    for it in items:
        did = it["defect_id"]
        if did in prev_map:
            if prev_map[did].get("human_decision") and it.get("human_decision") in (None, "pending"):
                it["human_decision"] = prev_map[did]["human_decision"]
            if prev_map[did].get("human_note") and not it.get("human_note"):
                it["human_note"] = prev_map[did]["human_note"]

    # Map & render reflowed PDF pages (reading optional book_map.json for multi-range folio offsets)
    book_map_path = root / "01_工程" / "00_共享" / "book_map.json"
    book_map = load_json(book_map_path) if book_map_path.is_file() else None
    reflowed_mapping = {}
    if reflowed_pdf and reflowed_pdf.is_file():
        reflowed_mapping = map_defects_to_reflowed_pdf(items, reflowed_pdf, reflowed_dir, dpi=args.pdf_dpi, book_map=book_map)
        for it in items:
            did = it["defect_id"]
            pnos = reflowed_mapping.get(did, [])
            it["reflowed_pdf_pages"] = pnos
            it["workbench_reflowed_images"] = [f"reflowed_p{p:03d}.png" for p in pnos]
            if pnos:
                it["active_reflowed_page"] = pnos[0]
                it["active_reflowed_image"] = f"reflowed_p{pnos[0]:03d}.png"

    # Detect engine labels from project_manifest.json (supports both Route A cloud and Route B local)
    primary_label = "主引擎 OCR 识别片段"
    verifier_label = "异源校验引擎片段"
    pm_path = root / "01_工程" / "00_共享" / "project_manifest.json"
    if pm_path.is_file():
        try:
            pm = json.loads(read_utf8(pm_path))
            rt = pm.get("route", {})
            if rt.get("ocr_route") == "local":
                primary_label = f"本地主引擎 ({rt.get('local_primary_engine') or 'Local OCR'}) 片段"
                verifier_label = f"本地异源校验 ({rt.get('local_verifier') or '校验引擎'}) 片段"
            elif rt.get("cloud_provider"):
                primary_label = f"云端主 OCR ({rt.get('cloud_provider')}) 片段"
                verifier_label = f"本机校验 ({rt.get('local_verifier') or '校验引擎'}) 片段"
        except Exception:
            pass

    state_payload = {
        "schema_version": "2.0",
        "book_title": book_title,
        "version": expected_version,
        "source_page_warnings": image_warnings,
        "reflowed_verification": {"status": "warn" if args.allow_unverified_reflowed else "pass" if reflowed_pdf else "not_run",
                                  "override_reason": args.override_reason if args.allow_unverified_reflowed else None,
                                  "pdf_sha256": sha256_file(reflowed_pdf) if reflowed_pdf else None,
                                  "sample": bool(reflowed_pdf and reflowed_pdf.parent.name == "02_样页审阅")},
        "primary_label": primary_label,
        "verifier_label": verifier_label,
        "reflowed_pdf_rel": reflowed_pdf.relative_to(root).as_posix() if reflowed_pdf and reflowed_pdf.is_relative_to(root) else None,
        "items": items,
    }
    state_file.write_text(json.dumps(state_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not (wb_dir / "annotations_vectors.json").exists():
        (wb_dir / "annotations_vectors.json").write_text("{}\n", encoding="utf-8")
    (wb_dir / "workbench_server.py").write_text(WORKBENCH_SERVER_PY, encoding="utf-8")
    (wb_dir / "index.html").write_text(WORKBENCH_HTML, encoding="utf-8")
    (wb_dir / "打开疑点核对台.bat").write_text(LAUNCH_BAT, encoding="utf-8")
    sh_path = wb_dir / "打开疑点核对台.sh"
    sh_path.write_text(LAUNCH_SH, encoding="utf-8", newline="\n")
    try:
        os.chmod(sh_path, 0o755)
    except OSError:
        pass

    print(json.dumps({
        "status": "ok",
        "workbench_dir": str(wb_dir),
        "defect_count": len(items),
        "source_pages_copied": len(list(pages_dir.iterdir())),
        "reflowed_pdf": state_payload["reflowed_pdf_rel"],
        "reflowed_mapping": reflowed_mapping,
        "reflowed_verification": state_payload["reflowed_verification"],
        "source_page_warnings": image_warnings,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
