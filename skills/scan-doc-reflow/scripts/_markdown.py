"""Small, loss-averse Markdown helpers shared by builders, exporters and QA.

These helpers preserve source offsets and line endings. They are not a Markdown
renderer; ambiguous/unclosed code or display math is protected conservatively.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit


HTML_TAGS = set("""a abbr address area article aside audio b base bdi bdo blockquote
body br button caption cite code col colgroup data datalist dd del details dfn
dialog div dl dt em embed fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6
head header hgroup hr html i iframe img input ins kbd label legend li link main map
mark menu meta meter nav noscript object ol optgroup option output p picture pre
progress q rp rt ruby s samp script search section select small source span strong
style sub summary sup table tbody td template textarea tfoot th thead time title tr
track u ul var video wbr svg path rect circle ellipse line polyline polygon g defs
use symbol text tspan math mi mn mo ms mtext mrow mfrac msup msub msubsup msqrt mroot
mtable mtr mtd semantics annotation annotation-xml munderover munder mover mspace""".split())
TAG_RE = re.compile(r"<\s*(/?)\s*([A-Za-z][\w:-]*)(?=[\s/>]).*>", re.S)
ANGLE_RE = re.compile(
    r'''<!--[\s\S]*?-->'''
    r'''|(?i:<!DOCTYPE\b[^>]*>)'''
    r'''|<(?i:https?://|mailto:)[^\s<>]+>'''
    r'''|</?[A-Za-z][\w:-]*(?:(?:[ \t]+(?:\r?\n[ \t]*)?|\r?\n[ \t]*)[A-Za-z_:][\w.:-]*(?:[ \t]*=[ \t]*(?:"[^"]*"|'[^']*'|[^\s"'=<>`]+))?)*[ \t]*(?:\r?\n[ \t]*)?/?>'''
    r'''|<[^\s<>"'\r\n]+>'''
)
PANDOC_MARKDOWN_READER = "markdown+tex_math_dollars+pipe_tables+raw_html+fenced_divs-fancy_lists-smart-markdown_in_html_blocks"
FENCE_OPEN_RE = re.compile(r" {0,3}(?:>[ \t]*)*(`{3,}|~{3,})[^\r\n]*(?:\r?\n|$)")
RULE_RE = re.compile(r"[ \t]*(?:[-*_][ \t]*){3,}(?:\r?\n|$)")
LINK_OPEN_RE = re.compile(r"!?\[(?:\\.|\[[^\]\n]*\]|[^\]\\\n]|\n(?![ \t]*\n))*\]\(")
ANSWER_VALUE = r"(?:(?:[①-⑳]+\s*)?[A-H]{1,8}|[①-⑳]+)(?:[.．。])?"


def strip_frontmatter(text: str) -> str:
    """Strip a leading BOM and a complete YAML frontmatter block, preserving the body."""
    text = text.removeprefix("\ufeff")
    lines = text.splitlines(keepends=True)
    if lines and lines[0].strip() == "---":
        for index in range(1, len(lines)):
            if lines[index].strip() in ("---", "..."):
                return "".join(lines[index + 1:])
    return text


def question_bank_markdown(text: str, target: str) -> str:
    """Opt-in layout for choices/statements and explicit answer labels only.

    Use the same fenced Div blocks in both writers; DOCX's custom styles carry
    the paragraph geometry. Code, display math and existing HTML remain intact.
    """
    lines = text.splitlines(keepends=True)
    masked = mask_code_and_math(text)
    # Pandoc's HTML reader owns raw block contents. Inserting fenced Divs or
    # Markdown bold inside a raw table would change its cells or leave markers.
    containers, protected = [], []
    block_tag = re.compile(r"<\s*(/?)\s*(table|div|figure|blockquote|ul|ol|section|article|details|aside)\b", re.I)
    for kind, start, end in markdown_spans(text):
        tag = block_tag.match(text[start:end]) if kind == "html" else None
        if tag:
            name = tag[2].lower()
            if tag[1]:
                if containers and containers[-1][0] == name:
                    _, opening = containers.pop()
                    if not containers:
                        protected.append((opening, end))
            elif not text[start:end].rstrip().endswith("/>"):
                containers.append((name, start))
    if containers:
        protected.append((containers[0][1], len(text)))
    for start, end in reversed(protected):
        masked = masked[:start] + re.sub(r"[^\r\n]", " ", masked[start:end]) + masked[end:]
    visible = masked.splitlines()
    option = re.compile(r"^ {0,3}([A-H])[.．、)]")
    roman = re.compile(r"^ {0,3}(?:[IVX]+[.．、)]|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+[.．、)]?)")
    explicit = re.compile(r"^ {0,3}(?:(?:\d{1,4}[.．]\s*)?(?:【(?:答案|解答|解析|解)】|(?:答案|解答|解析|Answer|Solution)\s*[:：]))", re.I)
    answer_only = re.compile(rf"^ {{0,3}}\d{{1,4}}[.．]\s*{ANSWER_VALUE}(?:\s+{ANSWER_VALUE})*\s*$")
    out, i = [], 0
    while i < len(lines):
        raw, shown = lines[i].rstrip("\r\n"), visible[i]
        match = option.match(shown) or roman.match(shown)
        if match:
            is_choice = bool(option.match(shown))
            marker = option if is_choice else roman
            indices, cursor = [i], i + 1
            while cursor < len(lines):
                if not lines[cursor].strip():
                    cursor += 1
                    continue
                if marker.match(visible[cursor]):
                    indices.append(cursor)
                    cursor += 1
                    continue
                # A wrapped continuation must be explicitly indented, never code/math.
                if re.match(r"^ {2,3}\S", visible[cursor]):
                    cursor += 1
                    continue
                break
            previous = next((visible[k].strip() for k in range(i - 1, -1, -1) if visible[k].strip()), "")
            stem = bool(previous and not re.match(r"^(?:#|>|[|!<]|:::)", previous) and not explicit.match(previous))
            labels = [option.match(visible[k])[1] for k in indices] if is_choice else []
            single_line = is_choice and bool(re.search(r"\s+B[.．、)]", shown))
            accepted = (is_choice and stem and labels[0] == "A" and
                        (len(labels) > 1 or single_line or re.match(r"^\d+[.．、)]|.*[?？:：]$", previous))) or (not is_choice and len(indices) > 1)
            if accepted:
                css, style = ("choice-options", "Choice Options") if is_choice else ("statement-list", "Statement List")
                attrs = f'.{css}' + (f' custom-style="{style}"' if target == "docx" else "")
                out.append(f'\n::: {{{attrs}}}\n\n')
                for k in range(i, cursor):
                    if k in indices and k != i:
                        out.append("\n")
                    out.append(lines[k])
                    if not lines[k].endswith("\n"):
                        out.append("\n")
                out.append("\n:::\n\n")
                i = cursor
                continue
        label = explicit.match(shown)
        if label or answer_only.fullmatch(shown):
            end = label.end() if label else len(raw.rstrip())
            # Include compact answer tokens, circled numbers and their periods.
            if label:
                tokens = re.match(rf"\s*{ANSWER_VALUE}(?:\s+{ANSWER_VALUE})*(?=\s|$)", shown[end:])
                if tokens:
                    end += tokens.end()
            heading = raw[:end].rstrip()
            # Bold numeric labels must retain their literal NN. in Pandoc.
            heading = re.sub(r"^(\s*\d+)\.", r"\1\\.", heading)
            ending = "\r\n" if lines[i].endswith("\r\n") else "\n" if lines[i].endswith("\n") else ""
            out.append("**" + heading + "**" + raw[end:] + ending)
        else:
            out.append(lines[i])
        i += 1
    return "".join(out)


def duplicate_caption_advisories(text: str, metadata=None) -> list[dict]:
    """Report potential embedded/OCR duplicates; never remove or rewrite captions."""
    lines = mask_code_and_math(text).splitlines()
    caption = re.compile(r"^\s*[*_]{0,2}(?:图\s*|Fig(?:ure)?[.\s]*)(\d+(?:[-.．－]\d+)*)(?:\s|[:：、.*_]|$)", re.I)
    strip_emph = lambda value: re.sub(r"^[*_\s]+|[*_\s]+$", "", value)
    key = lambda value: re.sub(r"\s+", "", strip_emph(value)).casefold()
    records = metadata.get("figures", []) if isinstance(metadata, dict) else metadata or []
    if not isinstance(records, list):
        raise ValueError("Figure metadata must be a list or an object with figures[]")
    by_path = {r.get("path_rel", r.get("path")): r for r in records if isinstance(r, dict)}
    warnings = []
    for ref in markdown_images(text):
        line = text.count("\n", 0, ref.start)
        following = [(n + 1, lines[n].strip()) for n in range(line + 1, min(len(lines), line + 5)) if lines[n].strip()][:2]
        meta = by_path.get(ref.target, {})
        alt_text = ref.alt
        for number, value in following:
            if not caption.match(value):
                break
            embedded = meta.get("embedded_caption") is True or meta.get("includes_caption") is True
            same = caption.match(alt_text) and caption.match(alt_text)[1] == caption.match(value)[1]
            if embedded or same or (alt_text and key(alt_text) == key(value)):
                warnings.append({"line": number, "image": ref.target, "issue": "potential_duplicate_caption",
                                 "reason": "crop_metadata_includes_caption" if embedded else "image_alt_and_adjacent_caption",
                                 "caption": value})
                break
    prior = None
    for number, value in enumerate(lines, 1):
        if not value.strip():
            continue
        match = caption.match(value)
        if match and prior and match[1] == prior[1] and number - prior[0] <= 3:
            warnings.append({"line": number, "issue": "potential_duplicate_caption", "reason": "adjacent_caption_number", "caption": value})
        prior = (number, match[1]) if match else None
    return warnings


def is_html_tag(token: str) -> bool:
    if token.startswith("<!--") or re.match(r"<!DOCTYPE\s", token, re.I):
        return True
    m = TAG_RE.fullmatch(token)
    return bool(m and m.group(2).lower() in HTML_TAGS)


def escaped(text: str, pos: int) -> bool:
    backslashes = 0
    pos -= 1
    while pos >= 0 and text[pos] == "\\":
        backslashes += 1
        pos -= 1
    return backslashes % 2 == 1


def markdown_spans(text: str):
    """Yield (kind, start, end), including multi-line code/math and escapes.

    A fence closes only with the same character and at least its opening length.
    Link destinations and HTML attributes are also shielded from prose edits.
    """
    pos = plain_start = 0
    size = len(text)
    while pos < size:
        end, kind = pos, "prose"
        if pos == 0 or text[pos - 1] == "\n":
            fence = FENCE_OPEN_RE.match(text, pos)
            if fence:
                delim = fence.group(1)
                close = re.compile(rf"(?m)^ {{0,3}}(?:>[ \t]*)*{re.escape(delim[0])}{{{len(delim)},}}[ \t]*(?:\r?\n|$)").search(text, fence.end())
                end = close.end() if close else size
                kind = "code"
            else:
                rule = RULE_RE.match(text, pos)
                if rule:
                    end, kind = rule.end(), "markup"
        if end == pos and text[pos] == "\\" and pos + 1 < size and text[pos + 1] in "$`<\\|":
            end, kind = pos + 2, "escape"
        if end == pos and text[pos] == "`" and not escaped(text, pos):
            run = re.compile(r"`+").match(text, pos).group()
            close = re.compile(rf"(?<!`){re.escape(run)}(?!`)").search(text, pos + len(run))
            if close:
                end, kind = close.end(), "code"
        if end == pos and text[pos] == "$" and not escaped(text, pos):
            delim = "$$" if text.startswith("$$", pos) else "$"
            cursor = pos + len(delim)
            while cursor < size:
                close = text.find(delim, cursor)
                if close < 0:
                    break
                if not escaped(text, close) and (delim == "$$" or not text.startswith("$$", close)):
                    end = close + len(delim)
                    break
                cursor = close + len(delim)
            if end > pos or delim == "$$":
                end = end if end > pos else size
                kind = "math_display" if delim == "$$" else "math_inline"
        if end == pos and text[pos] == "<" and not escaped(text, pos):
            tag = ANGLE_RE.match(text, pos)
            if tag:
                end, kind = tag.end(), "html"
                raw_code = re.match(r"<(pre|code|script|style)\b", tag.group(), re.I)
                if raw_code:
                    close = re.compile(rf"</{raw_code.group(1)}\s*>", re.I).search(text, end)
                    end = close.end() if close else size
                    kind = "code"
        if end == pos and text[pos] in "![" and not escaped(text, pos):
            # Protect complete inline link/image syntax (including destinations).
            link = LINK_OPEN_RE.match(text, pos)
            if link:
                cursor, depth = link.end(), 1
                while cursor < size and depth:
                    if text[cursor] == "(" and not escaped(text, cursor):
                        depth += 1
                    elif text[cursor] == ")" and not escaped(text, cursor):
                        depth -= 1
                    cursor += 1
                if depth == 0:
                    end, kind = cursor, "link"
        if end > pos:
            if plain_start < pos:
                yield "prose", plain_start, pos
            yield kind, pos, end
            pos = plain_start = end
        else:
            pos += 1
    if plain_start < size:
        yield "prose", plain_start, size


def transform_prose(text: str, prose_fn, angle_fn=None, link_fn=None) -> str:
    return "".join(
        prose_fn(text[a:b]) if kind == "prose" else
        angle_fn(text[a:b]) if kind == "html" and angle_fn else
        link_fn(text[a:b]) if kind == "link" and link_fn else text[a:b]
        for kind, a, b in markdown_spans(text)
    )


def mask_code_and_math(text: str) -> str:
    return "".join(
        re.sub(r"[^\r\n]", " ", text[a:b]) if kind in ("code", "math_inline", "math_display", "escape") else text[a:b]
        for kind, a, b in markdown_spans(text)
    )


def protect_pandoc_literals(text: str) -> str:
    """Keep literal angle text and marker-only prose; retain normal Markdown lists.

    Explicit mailto/URL autolinks remain intentional links. To intentionally link
    an email use Markdown [label](mailto:...) or <mailto:...>.
    Also shields bare CS/note placeholders colliding with HTML5 tag names
    (e.g. `<data>`, `<header>`, `<source>`, `<label>`, `<link>`, `<time>`, `<option>`)
    when they carry no attributes and have no matching closing tag in the document.
    """
    ambiguous_tags = {"data", "header", "source", "label", "link", "time", "option", "title"}
    closed_tags = {m.group(1).lower() for m in re.finditer(r"</\s*([A-Za-z][\w:-]*)\s*>", text)}

    def angle(token: str) -> str:
        if re.match(r"<(?:https?://|mailto:)", token, re.I):
            return token
        m = re.fullmatch(r"<\s*([A-Za-z][\w:-]*)\s*>", token)
        if m and m.group(1).lower() in ambiguous_tags and m.group(1).lower() not in closed_tags:
            return html.escape(token, quote=False)
        if is_html_tag(token):
            return token
        return html.escape(token, quote=False)

    def link(token: str) -> str:
        label_start = token.index("[") + 1
        label_end = LINK_OPEN_RE.match(token).end() - 2
        return token[:label_start] + protect_pandoc_literals(token[label_start:label_end]) + token[label_end:]

    return transform_prose(
        text,
        lambda prose: re.sub(r"(?m)^( {0,3})([+*-])([ \t]*)$", r"\1\\\2\3", prose),
        angle_fn=angle,
        link_fn=link,
    )


def strip_genuine_html(text: str) -> str:
    """Strip only recognized markup, preserving unknown <placeholders> and text."""
    return html.unescape("".join(
        " " if kind == "html" and is_html_tag(text[a:b]) else text[a:b]
        for kind, a, b in markdown_spans(text)
    ))


def math_boundary_warnings(text: str) -> list[dict]:
    warnings = []
    for kind, a, b in markdown_spans(text):
        line = text.count("\n", 0, a) + 1
        token = text[a:b]
        if kind == "math_display":
            for start in (a, b - 2) if token.endswith("$$") and len(token) >= 4 else (a,):
                line_start = text.rfind("\n", 0, start) + 1
                line_end = text.find("\n", start)
                whole = text[line_start:line_end if line_end >= 0 else len(text)]
                if re.sub(r"^(?:\s*>\s*)+", "", whole).strip() != "$$":
                    warnings.append({"line": text.count("\n", 0, start) + 1, "issue": "display_math_not_standalone_line", "excerpt": whole[:80]})
            if not token.endswith("$$") or len(token) < 4:
                warnings.append({"line": line, "issue": "unclosed_display_math"})
            elif re.search(r"(?m)^\s*>\s*\[![A-Za-z]+\]", token[2:-2]):
                warnings.append({"line": line, "issue": "display_math_wraps_markdown_block", "excerpt": token[:80]})
        elif kind == "math_inline":
            inner = token[1:-1]
            if inner != inner.strip():
                warnings.append({"line": line, "issue": "inline_math_edge_space", "expr": token})
            if b < len(text) and text[b].isdigit():
                warnings.append({"line": line, "issue": "inline_math_close_before_digit", "expr": token})
    return warnings


def math_environment_warnings(text: str) -> list[dict]:
    """Validate nested LaTeX environments, ignoring escaped examples and code.

    OCR sometimes emits environments outside dollar delimiters, so the stack is
    checked across all non-code text as well as inside recognized math spans.
    """
    warnings, stack = [], []
    for kind, a, b in markdown_spans(text):
        if kind in {"code", "escape", "html", "link"}:
            continue
        for match in re.finditer(r"\\(begin|end)\s*\{([^{}]+)\}", text[a:b]):
            pos = a + match.start()
            if escaped(text, pos):
                continue
            action, name = match.groups()
            location = {"line": text.count("\n", 0, pos) + 1, "environment": name}
            if action == "begin":
                stack.append(location)
            elif not stack:
                warnings.append({**location, "issue": "extra_latex_end"})
            elif stack[-1]["environment"] != name:
                warnings.append({**location, "issue": "mismatched_latex_environment", "expected": stack[-1]["environment"]})
                # Consume the offending innermost frame; retain outer frames so
                # later close tokens still receive useful diagnostics.
                stack.pop()
            else:
                stack.pop()
    warnings.extend({**item, "issue": "unclosed_latex_environment"} for item in stack)
    return warnings


def mechanical_math_warnings(text: str) -> list[dict]:
    """Loss-averse math checks shared by OCR and deliverable QA."""
    warnings = math_environment_warnings(text) + math_boundary_warnings(text)
    for kind, a, b in markdown_spans(text):
        if kind == "math_inline" and re.fullmatch(r"[+\-*/=<>×÷±]", text[a + 1:b - 1].strip()):
            warnings.append({"line": text.count("\n", 0, a) + 1, "issue": "isolated_math_symbol", "expr": text[a:b]})
        elif kind == "prose":
            for match in re.finditer(r"\$", text[a:b]):
                if not escaped(text, a + match.start()):
                    warnings.append({"line": text.count("\n", 0, a + match.start()) + 1, "issue": "unpaired_math_dollar"})
    return warnings


@dataclass(frozen=True)
class ImageReference:
    start: int
    end: int
    alt: str
    target: str | None
    title: str = ""


def _destination(raw: str) -> tuple[str, str]:
    raw = raw.strip()
    if raw.startswith("<"):
        close = raw.find(">")
        if close < 0:
            raise ValueError(f"Malformed Markdown image destination: {raw}")
        return raw[1:close], raw[close + 1:].strip()
    # Whitespace escaped with a backslash is part of the destination.
    m = re.match(r"(?:\\.|[^\s])+", raw)
    return (m.group(), raw[m.end():].strip()) if m else ("", "")


def markdown_images(text: str) -> list[ImageReference]:
    """Read inline and reference-style images outside code/math, retaining offsets."""
    visible = mask_code_and_math(text)
    definitions = {}
    for m in re.finditer(r"(?m)^ {0,3}\[([^\]\n]+)\]:[ \t]*(.+)$", visible):
        definitions[" ".join(m.group(1).lower().split())] = _destination(m.group(2))
    refs = []
    pos = 0
    while pos < len(visible):
        start = visible.find("![", pos)
        if start < 0:
            break
        pos = start + 2
        if escaped(visible, start):
            continue
        depth = 1
        while pos < len(visible) and depth:
            if visible[pos] == "[" and not escaped(visible, pos):
                depth += 1
            elif visible[pos] == "]" and not escaped(visible, pos):
                depth -= 1
            pos += 1
        if depth:
            continue
        alt = text[start + 2:pos - 1]
        target, title = None, ""
        if visible[pos:pos + 1] == "(":
            opening = pos
            pos, depth = pos + 1, 1
            angle = False
            while pos < len(visible) and depth:
                ch = visible[pos]
                if ch == "<" and not escaped(visible, pos):
                    angle = True
                elif ch == ">" and not escaped(visible, pos):
                    angle = False
                elif not angle and not escaped(visible, pos):
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                pos += 1
            if depth:
                raise ValueError(f"Unclosed Markdown image destination: {alt}")
            target, title = _destination(text[opening + 1:pos - 1])
        else:
            label = alt
            if visible[pos:pos + 1] == "[":
                close = visible.find("]", pos + 1)
                if close < 0:
                    raise ValueError(f"Unclosed Markdown image reference: {alt}")
                label = text[pos + 1:close] or alt
                pos = close + 1
            target, title = definitions.get(" ".join(label.lower().split()), (None, ""))
        refs.append(ImageReference(start, pos, alt, target, title))
    return refs


def rewrite_images(text: str, references: list[ImageReference], target_fn) -> str:
    for ref in reversed(references):
        target = target_fn(ref)
        text = text[:ref.start] + f"![{ref.alt}]({target}{' ' + ref.title if ref.title else ''})" + text[ref.end:]
    return text


def resolve_image_reference(md_path: Path, target: str | None, image_dir: Path) -> Path:
    if target is None:
        raise ValueError("Undefined Markdown image reference")
    parts = urlsplit(html.unescape(target))
    if parts.scheme or parts.netloc or not parts.path:
        raise ValueError(f"Image must resolve to a bundled local file: {target}")
    decoded = re.sub(r"\\([ ()])", r"\1", unquote(parts.path))
    resolved = (md_path.parent / decoded).resolve()
    if not resolved.is_relative_to(image_dir.resolve()):
        raise ValueError(f"Image reference escapes image/ directory: {target}")
    if not resolved.is_file():
        raise ValueError(f"Missing referenced image: {target}")
    return resolved
