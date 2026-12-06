#!/usr/bin/env python3
"""Environment preflight checker for scan-doc-reflow.

Inspects Python version, core pip packages, headless Edge/Chrome,
available DOCX QA renderers (Microsoft Word / WPS / LibreOffice),
and optional NVIDIA GPU VRAM without modifying system state.
"""
from __future__ import annotations

import importlib
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path

REQUIRED_MODULES = [
    ("pymupdf", "pymupdf"),
    ("PIL", "Pillow"),
    ("pypandoc", "pypandoc"),
    ("docx", "python-docx"),
    ("requests", "requests"),
]

OPTIONAL_MODULES = [
    ("cv2", "opencv-python-headless"),
]


def check_browser() -> str | None:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ]
    for p in candidates:
        if Path(p).is_file():
            return p
    for cmd in ("msedge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        hit = shutil.which(cmd)
        if hit:
            return hit
    return None


def check_libreoffice() -> str | None:
    for cmd in ("soffice.com", "soffice", "libreoffice"):
        hit = shutil.which(cmd)
        if hit:
            return hit
    for p in [
        Path.home() / "AppData" / "Local" / "Programs" / "LibreOffice" / "program" / "soffice.com",
        Path(r"C:\Program Files\LibreOffice\program\soffice.com"),
        Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
    ]:
        if p.is_file():
            return str(p)
    return None


def check_windows_com(prog_id: str) -> bool:
    if platform.system() != "Windows":
        return False
    cmd = f"$t = [Type]::GetTypeFromProgID('{prog_id}'); if ($t) {{ 'YES' }} else {{ 'NO' }}"
    try:
        out = subprocess.check_output(["powershell", "-NoProfile", "-Command", cmd], text=True, timeout=8).strip()
        return out == "YES"
    except Exception:
        return False


def check_gpu() -> list[dict]:
    if not shutil.which("nvidia-smi"):
        return []
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free", "--format=csv,noheader"],
            text=True,
            timeout=8,
        ).strip()
        gpus = []
        for ln in out.splitlines():
            parts = [x.strip() for x in ln.split(",")]
            if len(parts) == 4:
                gpus.append({"name": parts[0], "total": parts[1], "used": parts[2], "free": parts[3]})
        return gpus
    except Exception:
        return []


def main() -> int:
    mods = {}
    missing_req = []
    for mod, pkg in REQUIRED_MODULES:
        try:
            importlib.import_module(mod)
            mods[pkg] = True
        except Exception:
            mods[pkg] = False
            missing_req.append(pkg)

    opt_mods = {}
    for mod, pkg in OPTIONAL_MODULES:
        try:
            importlib.import_module(mod)
            opt_mods[pkg] = True
        except Exception:
            opt_mods[pkg] = False

    browser = check_browser()
    docx_renderers = {
        "microsoft_word_com": check_windows_com("Word.Application"),
        "wps_com": check_windows_com("KWps.Application") or check_windows_com("wps.Application"),
        "libreoffice_headless": bool(check_libreoffice()),
        "xml_static_fallback": True,
    }
    gpus = check_gpu()
    ready = (not missing_req) and bool(browser)

    report = {
        "status": "ok" if ready else "missing_dependencies",
        "os": f"{platform.system()} {platform.release()}",
        "python": sys.version.split()[0],
        "required_packages": mods,
        "missing_required_packages": missing_req,
        "optional_packages": opt_mods,
        "headless_browser_found": bool(browser),
        "docx_qa_renderers": docx_renderers,
        "nvidia_gpus": gpus,
        "recommended_local_mode": (
            "B1 dual-model serial (check >=8GB VRAM)" if gpus else "Cloud Route A (or low-spec degraded)"
        ),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
