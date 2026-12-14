#!/usr/bin/env python3
"""Environment preflight checker for scan-doc-reflow.

Inspects Python version, core pip packages, Pandoc binary availability,
headless Edge/Chrome, available DOCX QA renderers (Microsoft Word / WPS /
LibreOffice), and optional NVIDIA GPU VRAM without modifying system state.
"""
from __future__ import annotations

import importlib
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from _common import find_browser, find_libreoffice, utf8_env, POWERSHELL_UTF8

REQUIRED_MODULES = [
    ("pymupdf", "pymupdf"),
    ("PIL", "Pillow"),
    ("pypandoc", "pypandoc-binary"),
    ("docx", "python-docx"),
    ("requests", "requests"),
]

OPTIONAL_MODULES = [
    ("cv2", "opencv-python-headless"),
]


def check_pandoc_binary() -> tuple[bool, str | None, str | None]:
    """Verify an actual pandoc executable is reachable via pypandoc or PATH."""
    try:
        import pypandoc

        ver = str(pypandoc.get_pandoc_version())
        path = str(pypandoc.get_pandoc_path())
        return True, ver, path
    except Exception:
        hit = shutil.which("pandoc")
        if hit:
            try:
                out = subprocess.check_output([hit, "--version"], encoding="utf-8", errors="replace", env=utf8_env(), timeout=8).splitlines()
                ver = out[0].split()[-1] if out else "unknown"
            except Exception:
                ver = "unknown"
            return True, ver, hit
        return False, None, None


def check_windows_com(prog_id: str) -> bool:
    if platform.system() != "Windows":
        return False
    cmd = f"$t = [Type]::GetTypeFromProgID('{prog_id}'); if ($t) {{ 'YES' }} else {{ 'NO' }}"
    try:
        out = subprocess.check_output(["powershell", "-NoProfile", "-Command", POWERSHELL_UTF8 + cmd], encoding="utf-8", errors="replace", env=utf8_env(), timeout=8).strip()
        return out == "YES"
    except Exception:
        return False


def check_gpu() -> list[dict]:
    if not shutil.which("nvidia-smi"):
        return []
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free", "--format=csv,noheader"],
            encoding="utf-8", errors="replace", env=utf8_env(),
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

    pandoc_ok, pandoc_ver, _pandoc_path = check_pandoc_binary()
    browser = find_browser()
    docx_renderers = {
        "microsoft_word_com": check_windows_com("Word.Application"),
        "wps_com": check_windows_com("KWps.Application") or check_windows_com("wps.Application"),
        "libreoffice_headless": bool(find_libreoffice()),
        "xml_static_fallback": True,
    }
    gpus = check_gpu()

    fix_hints = []
    if missing_req:
        fix_hints.append(f"Install missing packages: pip install {' '.join(missing_req)}")
    if not pandoc_ok:
        fix_hints.append("Pandoc executable not found. Run: pip install --upgrade pypandoc-binary (or install pandoc on PATH)")
    if not browser:
        fix_hints.append("No Chromium/Edge/Chrome browser detected for headless PDF rendering.")

    ready = (not missing_req) and pandoc_ok and bool(browser)

    report = {
        "status": "ok" if ready else "missing_dependencies",
        "os": f"{platform.system()} {platform.release()}",
        "python": sys.version.split()[0],
        "required_packages": mods,
        "missing_required_packages": missing_req,
        "pandoc_binary_found": pandoc_ok,
        "pandoc_version": pandoc_ver,
        "optional_packages": opt_mods,
        "headless_browser_found": bool(browser),
        "docx_qa_renderers": docx_renderers,
        "nvidia_gpus": gpus,
        "recommended_local_mode": (
            "B1 dual-model serial (check >=8GB VRAM)" if gpus else "Cloud Route A (or low-spec degraded)"
        ),
        "fix_hints": fix_hints,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
