#!/usr/bin/env python3
"""Render a crisp HTML+CSS mindmap card into an auto-trimmed PNG plus semantic text sidecar.

Supports JSON, optional YAML (when PyYAML is installed), or simple indented plain text.
Outputs:
- A 2.5x-3.0x opaque RGB PNG at ``--out`` with no coordinate clipping;
- One ``<!-- mindmap-text: ... -->`` comment to stdout (or ``--comment-out``) for
  Markdown full-text search and RAG indexing.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from _common import find_browser, read_utf8, run_windows_browser_start_process

THEME_PRESETS = {
    "mint": {
        "dark": "#064e3b", "accent": "#059669", "mid": "#10b981", "light": "#a7f3d0",
        "tint": "#ecfdf5", "border": "#b8ecd5", "ink": "#123c2d", "muted": "#587468",
        "bg": "#e9fbf2",
    },
    "blue": {
        "dark": "#1e3a8a", "accent": "#2563eb", "mid": "#3b82f6", "light": "#bfdbfe",
        "tint": "#eff6ff", "border": "#c7ddfb", "ink": "#0f172a", "muted": "#475569",
        "bg": "#eff6ff",
    },
    "slate": {
        "dark": "#0f172a", "accent": "#334155", "mid": "#64748b", "light": "#cbd5e1",
        "tint": "#f8fafc", "border": "#cbd5e1", "ink": "#0f172a", "muted": "#475569",
        "bg": "#f1f5f9",
    },
}


@dataclass
class MindNode:
    label: str
    note: str = ""
    children: list["MindNode"] = field(default_factory=list)


def _css_for_theme(theme_name: str) -> str:
    t = THEME_PRESETS.get(theme_name, THEME_PRESETS["mint"])
    return f"""
@page {{ size: auto; margin: 0; }}
* {{ box-sizing: border-box; }}
html, body {{ margin: 0; padding: 0; background: transparent; }}
body {{
  color: {t['ink']};
  font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC", "PingFang SC", sans-serif;
  -webkit-font-smoothing: antialiased;
}}
.stage {{
  display: inline-block;
  padding: 52px 58px;
  background: linear-gradient(145deg, {t['tint']} 0%, #ffffff 55%, {t['tint']} 100%);
}}
.card {{
  position: relative;
  width: max-content;
  max-width: 1120px;
  min-width: 500px;
  padding: 32px 38px 24px;
  border: 1px solid {t['border']};
  border-radius: 22px;
  background: #ffffff;
  box-shadow: 0 22px 54px rgba(15, 23, 42, 0.12);
}}
.card::before {{
  content: "";
  position: absolute;
  inset: 0 0 auto;
  height: 7px;
  border-radius: 22px 22px 0 0;
  background: linear-gradient(90deg, {t['dark']}, {t['light']}, {t['accent']});
}}
.card-header {{
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 24px;
  padding-bottom: 18px;
  margin-bottom: 22px;
  border-bottom: 1px dashed {t['border']};
}}
.eyebrow {{
  margin-bottom: 6px;
  color: {t['accent']};
  font-size: 12px;
  font-weight: 800;
  letter-spacing: 0.16em;
  text-transform: uppercase;
}}
h1 {{
  margin: 0;
  color: {t['dark']};
  font-size: 28px;
  font-weight: 800;
  line-height: 1.32;
}}
.subtitle {{
  margin: 8px 0 0;
  color: {t['muted']};
  font-size: 15px;
}}
.tree, .tree ul {{
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 0;
  padding: 0;
  list-style: none;
}}
.tree ul {{
  margin: 10px 0 0 20px;
  padding-left: 28px;
  border-left: 2px solid {t['border']};
}}
.tree li {{
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
}}
.tree ul > li::before {{
  content: "";
  position: absolute;
  left: -28px;
  top: 22px;
  width: 28px;
  border-top: 2px solid {t['border']};
}}
.node {{
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: max-content;
  max-width: 900px;
  min-width: 210px;
  padding: 10px 15px;
  border: 1px solid {t['border']};
  border-left: 4px solid {t['accent']};
  border-radius: 10px;
  background: #ffffff;
}}
.node .label {{
  color: {t['ink']};
  font-size: 17px;
  font-weight: 650;
  line-height: 1.48;
  overflow-wrap: anywhere;
}}
.node .note {{
  color: {t['muted']};
  font-size: 13px;
  line-height: 1.48;
  overflow-wrap: anywhere;
}}
.root > .node {{
  min-width: 300px;
  padding: 15px 20px;
  border: 0;
  border-radius: 14px;
  background: linear-gradient(120deg, {t['dark']} 0%, {t['accent']} 65%, {t['mid']} 100%);
}}
.root > .node .label {{ color: #ffffff; font-size: 20px; font-weight: 800; }}
.root > .node .note {{ color: {t['tint']}; font-size: 14px; }}
.depth-1 > .node {{ background: {t['tint']}; }}
.card-footer {{
  margin-top: 20px;
  padding-top: 14px;
  border-top: 1px dashed {t['border']};
  color: {t['muted']};
  font-size: 12px;
}}
"""


def _read_spec_text(spec: str) -> tuple[str, str]:
    if spec == "-":
        return sys.stdin.read(), ""
    path = Path(spec).expanduser().resolve()
    if not path.is_file():
        raise SystemExit(f"[ERROR] Mindmap spec not found: {path}")
    return read_utf8(path), path.suffix.lower()


def _load_spec(text: str, suffix: str) -> object | str:
    stripped = text.lstrip()
    structured = (
        suffix in {".json", ".yaml", ".yml"}
        or stripped.startswith(("{", "[", "---"))
        or bool(re.search(r"(?m)^(title|subtitle|root|tree|nodes)\s*:", text))
    )
    if not structured:
        return text
    if suffix == ".json" or stripped.startswith(("{", "[")):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            if suffix == ".json":
                raise
    if yaml is not None:
        data = yaml.safe_load(text)
        if data is not None:
            return data
    elif suffix in {".yaml", ".yml"}:
        raise SystemExit("[ERROR] PyYAML is required for YAML mindmap specs; install pyyaml or use JSON/outline.")
    return text


def _outline_indent(line: str) -> int:
    width = 0
    for ch in line:
        if ch == "\t":
            width += 4
        elif ch == " ":
            width += 1
        else:
            break
    return width


def parse_outline(text: str) -> list[MindNode]:
    roots: list[MindNode] = []
    stack: list[tuple[int, MindNode]] = []
    for raw in text.splitlines():
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        indent = _outline_indent(raw)
        label = re.sub(r"^(?:[-*+•])\s+", "", raw.strip()).strip()
        if not label:
            continue
        node = MindNode(label=label)
        while stack and indent <= stack[-1][0]:
            stack.pop()
        if not stack:
            roots.append(node)
            stack = [(indent, node)]
        else:
            stack[-1][1].children.append(node)
            stack.append((indent, node))
    if not roots:
        raise ValueError("Mindmap outline contains no node labels")
    return roots


def _node_from_obj(value: object) -> MindNode:
    if isinstance(value, str):
        label = value.strip()
        if not label:
            raise ValueError("Empty mindmap node label")
        return MindNode(label=label)
    if isinstance(value, dict):
        label = value.get("label") or value.get("text") or value.get("title")
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"Mindmap node lacks label: {value!r}")
        note = str(value.get("note") or value.get("detail") or "").strip()
        raw_children = value.get("children") or value.get("nodes") or []
        if isinstance(raw_children, str):
            children = [MindNode(label=re.sub(r"^(?:[-*+•])\s+", "", ln.strip()))
                        for ln in raw_children.splitlines() if ln.strip()]
        elif isinstance(raw_children, list):
            children = [_node_from_obj(c) for c in raw_children]
        else:
            raise ValueError(f"Unsupported mindmap children: {raw_children!r}")
        return MindNode(label=label.strip(), note=note, children=children)
    raise ValueError(f"Unsupported mindmap node: {value!r}")


def normalize_mindmap_spec(data: object, fallback_title: str = "结构导图") -> tuple[str, str, str, str, MindNode]:
    title = fallback_title
    subtitle = ""
    eyebrow = "MINDMAP"
    footer = "结构导图"
    root_value: object = data
    if isinstance(data, dict):
        title = str(data.get("title") or fallback_title).strip()
        subtitle = str(data.get("subtitle") or "").strip()
        eyebrow = str(data.get("eyebrow") or eyebrow).strip()
        footer = str(data.get("footer") or footer).strip()
        root_value = data.get("root") or data.get("tree") or data.get("nodes") or data.get("outline") or data
        if root_value is data:
            raise ValueError("Structured mindmap spec requires root/tree/nodes/outline")
    if isinstance(root_value, str):
        roots = parse_outline(root_value)
        root = roots[0] if len(roots) == 1 else MindNode(label=title, children=roots)
    elif isinstance(root_value, list):
        roots = [_node_from_obj(item) for item in root_value]
        root = roots[0] if len(roots) == 1 else MindNode(label=title, children=roots)
    else:
        root = _node_from_obj(root_value)
    return title or root.label, subtitle, eyebrow, footer, root


def tree_html(node: MindNode, depth: int = 0) -> str:
    label = html.escape(node.label)
    note = f'<span class="note">{html.escape(node.note)}</span>' if node.note else ""
    children = f"<ul>{''.join(tree_html(c, depth + 1) for c in node.children)}</ul>" if node.children else ""
    root_cls = " root" if depth == 0 else ""
    return f'<li class="depth-{depth}{root_cls}"><div class="node"><span class="label">{label}</span>{note}</div>{children}</li>'


def mindmap_comment(title: str, root: MindNode) -> str:
    parts = [title]
    stack = [root]
    while stack:
        node = stack.pop()
        if node.label and node.label != parts[-1]:
            parts.append(node.label)
        if node.note:
            parts.append(node.note)
        stack.extend(reversed(node.children))
    linear = re.sub(r"\s+", " ", " | ".join(p for p in parts if p.strip())).replace("--", "—").strip()
    return f"<!-- mindmap-text: {linear} -->"


def build_mindmap_html(title: str, subtitle: str, eyebrow: str, footer: str,
                       root: MindNode, *, theme: str = "mint", custom_css: str | None = None) -> str:
    css = custom_css if custom_css is not None else _css_for_theme(theme)
    sub_html = f'<p class="subtitle">{html.escape(subtitle)}</p>' if subtitle else ""
    return (
        '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8" />\n'
        f'<title>{html.escape(title)}</title>\n<style>{css}</style>\n</head>\n<body>\n'
        '<main class="stage"><section class="card">\n'
        '<header class="card-header"><div>'
        f'<div class="eyebrow">{html.escape(eyebrow)}</div>'
        f'<h1>{html.escape(title)}</h1>{sub_html}'
        '</div></header>\n'
        f'<div class="tree-wrap"><ul class="tree">{tree_html(root)}</ul></div>\n'
        f'<footer class="card-footer">{html.escape(footer)}</footer>\n'
        '</section></main>\n</body>\n</html>\n'
    )


def _estimate_viewport(root: MindNode) -> tuple[int, int]:
    width = 1360
    total = 0
    count = 0
    stack = [root]
    while stack:
        node = stack.pop()
        count += 1
        units_lbl = sum(2 if ord(c) > 127 else 1 for c in node.label)
        units_note = sum(2 if ord(c) > 127 else 1 for c in node.note) if node.note else 0
        total += 26 + 26 * max(1, math.ceil(units_lbl / 80)) + 20 * math.ceil(units_note / 105) + 12
        stack.extend(node.children)
    return width, min(14000, max(820, math.ceil((260 + total + max(0, count - 1) * 4) * 1.28)))


def render_mindmap_png(spec_data: object | str, out_png: Path, *, theme: str = "mint",
                       scale: float = 3.0, browser: str | None = None,
                       title: str | None = None, subtitle: str | None = None,
                       eyebrow: str | None = None, footer: str | None = None,
                       fallback_title: str = "结构导图") -> dict:
    from PIL import Image

    if not 1.5 <= scale <= 4.0:
        raise ValueError("--scale must be between 1.5 and 4.0")
    browser_exe = browser or find_browser()
    if not browser_exe:
        raise SystemExit("[ERROR] Neither Chrome nor Edge found for mindmap rendering.")

    t, sub, eye, foot, root = normalize_mindmap_spec(spec_data, fallback_title=fallback_title)
    t = title or t
    sub = subtitle if subtitle is not None else sub
    eye = eyebrow or eye
    foot = footer or foot
    page_html = build_mindmap_html(t, sub, eye, foot, root, theme=theme)
    comment = mindmap_comment(t, root)

    out_png = Path(out_png).resolve()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    workdir = out_png.parent / f".mindmap_tmp_{os.getpid()}"
    shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True, exist_ok=True)
    bg_rgb = tuple(int(THEME_PRESETS.get(theme, THEME_PRESETS["mint"])["bg"][i:i + 2], 16) for i in (1, 3, 5))
    try:
        html_path = workdir / "mindmap.html"
        html_path.write_text(page_html, encoding="utf-8")
        width, height = _estimate_viewport(root)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        for attempt in range(1, 5):
            shot = workdir / f"capture_{attempt}.png"
            prof = workdir / f"profile_{attempt}"
            prof_win = workdir / f"profile_{attempt}_win"
            prof.mkdir(parents=True, exist_ok=True)
            common_args = [
                "--headless=new", "--disable-gpu", "--hide-scrollbars",
                "--no-first-run", "--disable-extensions",
                f"--window-size={width},{height}",
                f"--force-device-scale-factor={scale:g}", "--default-background-color=00000000",
                f"--screenshot={shot}", html_path.as_uri(),
            ]
            subprocess.run(
                [browser_exe, *common_args[:5], f"--user-data-dir={prof}", *common_args[5:]],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=120, creationflags=creationflags,
            )
            if os.name == "nt" and not shot.is_file():
                prof_win.mkdir(parents=True, exist_ok=True)
                run_windows_browser_start_process(
                    browser_exe,
                    [*common_args[:5], f"--user-data-dir={prof_win}", *common_args[5:]],
                    timeout=120,
                )
            for _ in range(100):
                if shot.is_file() and shot.stat().st_size > 0:
                    break
                time.sleep(0.05)
            if not shot.is_file() or shot.stat().st_size == 0:
                continue
            with Image.open(shot) as raw_im:
                rgba = raw_im.convert("RGBA")
                box = rgba.getchannel("A").point(lambda v: 255 if v >= 250 else 0).getbbox()
                if box and box[2] < rgba.width - 1 and box[3] < rgba.height - 1:
                    cropped = rgba.crop(box)
                    flat = Image.new("RGB", cropped.size, bg_rgb)
                    flat.paste(cropped, mask=cropped.getchannel("A"))
                    flat.save(out_png, "PNG", optimize=True)
                    return {"png": str(out_png), "size": list(flat.size), "comment": comment}
            width = min(2400, math.ceil(width * 1.35))
            height = min(18000, math.ceil(height * 1.6))
        raise SystemExit("[ERROR] Failed to render unclipped mindmap PNG after retries.")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, help="JSON/YAML/outline file, or - for stdin")
    parser.add_argument("--out", required=True, type=Path, help="Output PNG path")
    parser.add_argument("--theme", choices=tuple(THEME_PRESETS), default="mint")
    parser.add_argument("--scale", type=float, default=3.0)
    parser.add_argument("--title", default=None)
    parser.add_argument("--subtitle", default=None)
    parser.add_argument("--eyebrow", default=None)
    parser.add_argument("--footer", default=None)
    parser.add_argument("--browser", default=None)
    parser.add_argument("--comment-out", type=Path, default=None)
    args = parser.parse_args()

    text, suffix = _read_spec_text(args.spec)
    data = _load_spec(text, suffix)
    fallback = Path(args.spec).stem if args.spec != "-" else "结构导图"
    result = render_mindmap_png(
        data, args.out, theme=args.theme, scale=args.scale, browser=args.browser,
        title=args.title, subtitle=args.subtitle, eyebrow=args.eyebrow, footer=args.footer,
        fallback_title="" if isinstance(data, str) else fallback,
    )
    if args.comment_out:
        args.comment_out.parent.mkdir(parents=True, exist_ok=True)
        args.comment_out.write_text(result["comment"] + "\n", encoding="utf-8")
    print(result["comment"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
