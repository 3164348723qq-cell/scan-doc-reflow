#!/usr/bin/env python3
"""Shared utilities for scan-doc-reflow scripts.

Centralizes cross-platform path detection (Edge/Chrome/LibreOffice),
SHA-256 hashing, image discovery & natural sorting, RGBA white-background
compositing, VLM-safe image encoding, and Ollama collision guards.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}

BROWSER_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_utf8(path: Path | str) -> str:
    """Read user text as UTF-8, accepting a single leading UTF-8 BOM."""
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return stream.read()


def utf8_env(extra: dict | None = None) -> dict:
    """Keep Python child processes independent of a Windows GBK console locale."""
    return {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8:replace", **(extra or {})}


def configure_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


POWERSHELL_UTF8 = "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false); $OutputEncoding = [Console]::OutputEncoding; "


configure_utf8_console()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def natural_sort_key(path: Path) -> tuple:
    """Sort naturally: `dl.jpeg` < `dl (1).jpeg` < `dl (2).jpeg` < `dl (10).jpeg`."""
    stem = path.stem
    m = re.match(r"^(.*?)\s*\((\d+)\)$", stem)
    if m:
        base, num = m.group(1).strip().lower(), int(m.group(2))
        return (base, 1, num, path.suffix.lower())
    parts = re.split(r"(\d+)", stem.lower())
    key_parts = [int(p) if p.isdigit() else p for p in parts]
    return (stem.lower(), 0, key_parts, path.suffix.lower())


def list_source_images(folder: Path) -> list[Path]:
    """List supported images in natural order (consistent across init & OCR runners)."""
    imgs = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]

    def _split_paren(p: Path) -> tuple[str, int, int, str]:
        stem = p.stem
        m = re.match(r"^(.*?)\s*\((\d+)\)$", stem)
        if m:
            return (m.group(1).strip().lower(), 1, int(m.group(2)), p.suffix.lower())
        return (stem.lower(), 0, 0, p.suffix.lower())

    def _sort_key(p: Path) -> tuple:
        base, has_paren, num, ext = _split_paren(p)
        parts = [(0, int(x)) if x.isdigit() else (1, x.lower()) for x in re.split(r"(\d+)", base)]
        return (parts, has_paren, num, ext, p.name.lower())

    imgs.sort(key=_sort_key)
    return imgs


def find_browser() -> str | None:
    for p in BROWSER_CANDIDATES:
        if Path(p).is_file():
            return p
    for cmd in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        hit = shutil.which(cmd)
        if hit:
            return hit
    return None


def _quote_ps_arg(arg: str) -> str:
    """Quote a single argument safely for Windows Start-Process -ArgumentList."""
    if not arg:
        return '""'
    if not re.search(r'[\s"&<>|^()]', arg):
        return arg
    escaped = arg.replace('"', '\\"')
    return f'"{escaped}"'


def run_windows_browser_start_process(
    browser: str, browser_args: list[str], *, env: dict | None = None, timeout: int = 180
) -> subprocess.CompletedProcess:
    """Launch Chrome/Edge via PowerShell Start-Process -Wait when direct GUI stub returns early."""
    quoted_args = [_quote_ps_arg(str(a)) for a in browser_args]
    ps_script = (
        "$a = $env:SDR_BROWSER_ARGS | ConvertFrom-Json; "
        "$p = Start-Process -FilePath $env:SDR_BROWSER_EXE -ArgumentList $a "
        "-WindowStyle Hidden -Wait -PassThru; "
        "exit $p.ExitCode"
    )
    merged_env = {
        **(env or os.environ),
        "SDR_BROWSER_EXE": str(browser),
        "SDR_BROWSER_ARGS": json.dumps(quoted_args, ensure_ascii=False),
    }
    return subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_script],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        env=merged_env,
        timeout=timeout,
    )


def find_libreoffice() -> str | None:
    for cmd in ("soffice.com", "soffice", "libreoffice"):
        hit = shutil.which(cmd)
        if hit:
            return hit
    candidates = [
        Path.home() / "AppData" / "Local" / "Programs" / "LibreOffice" / "program" / "soffice.com",
        Path(r"C:\Program Files\LibreOffice\program\soffice.com"),
        Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.com"),
        Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
    ]
    for p in candidates:
        if p.is_file():
            return str(p)
    return None


def composite_on_white_rgb(im):
    """Convert any PIL Image to RGB, compositing transparency onto pure white."""
    from PIL import Image

    has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
    if has_alpha:
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    if im.mode != "RGB":
        return im.convert("RGB")
    return im


def encode_image_for_vlm(image_path: Path) -> tuple[str, str]:
    """Return (mime_subtype, base64_ascii) safe for OpenAI-compatible VLM APIs.

    Directly streams unrotated opaque JPEG/PNG/WEBP; applies EXIF orientation
    transposition and white-background alpha compositing whenever a photo is
    rotated or carries transparency, and transcodes BMP/TIFF to RGB PNG.
    """
    from PIL import Image, ImageOps

    ext = image_path.suffix.lower()
    if ext in (".jpg", ".jpeg", ".png", ".webp"):
        with Image.open(image_path) as im:
            orient = im.getexif().get(274, 1)
            has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
            if orient in (None, 1) and not has_alpha:
                mime = "jpeg" if ext in (".jpg", ".jpeg") else ext.lstrip(".")
                return mime, base64.b64encode(image_path.read_bytes()).decode("ascii")
            fixed = ImageOps.exif_transpose(im)
            rgb = composite_on_white_rgb(fixed)
            buf = io.BytesIO()
            fmt = "JPEG" if ext in (".jpg", ".jpeg") else "PNG"
            save_kw = {"quality": 95} if fmt == "JPEG" else {}
            rgb.save(buf, format=fmt, **save_kw)
            return ("jpeg" if fmt == "JPEG" else "png"), base64.b64encode(buf.getvalue()).decode("ascii")

    with Image.open(image_path) as im:
        fixed = ImageOps.exif_transpose(im)
        rgb = composite_on_white_rgb(fixed)
        buf = io.BytesIO()
        rgb.save(buf, format="PNG")
        return "png", base64.b64encode(buf.getvalue()).decode("ascii")


def make_local_session():
    """Return a requests.Session that bypasses system HTTP(S) proxies for localhost OCR."""
    import requests

    sess = requests.Session()
    sess.trust_env = False
    return sess


def verify_local_openai_server(base_url: str, expected_model: str, server_label: str) -> dict:
    """Verify local OpenAI-compatible BF16 OCR server and block Ollama port collisions."""
    import requests

    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]

    sess = make_local_session()
    # Ollama exposes /api/tags; reject accidental Ollama port collisions
    try:
        r_ol = sess.get(f"{root}/api/tags", timeout=3)
        if r_ol.status_code == 200 and "models" in r_ol.text:
            sys.exit(
                f"[ERROR] Port {root} is serving Ollama! {server_label} official BF16 server is required; "
                "quantized Ollama GGUF is forbidden."
            )
    except requests.RequestException:
        pass

    try:
        r_m = sess.get(f"{root}/v1/models", timeout=5)
        r_m.raise_for_status()
        data = r_m.json()
    except Exception as e:
        sys.exit(f"[ERROR] Cannot reach {server_label} at {root}/v1/models: {e}")

    model_ids = [m.get("id") for m in data.get("data", []) if isinstance(m, dict)]
    if expected_model not in model_ids:
        sys.exit(f"[ERROR] Expected model '{expected_model}' not found in {model_ids}. Refusing to proceed.")
    return {"base_url": f"{root}/v1", "models": model_ids}
