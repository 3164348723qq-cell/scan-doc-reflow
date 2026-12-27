"""Regression tests for scan-doc-reflow v1.5.0 lessons from 4-book 408 reflow."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "scan-doc-reflow" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import audit_deliverables as audit  # noqa: E402
import build_deliverables as bd  # noqa: E402
from _markdown import duplicate_caption_advisories  # noqa: E402


class V15ReflowLessonsTests(unittest.TestCase):
    def test_html_table_dollars_flags_unparsed_latex_and_skips_prices(self):
        md = (
            "<table><tr><td>类型</td><td>$2^7-2$</td><td>$p-$坚持</td></tr></table>\n\n"
            "<table><tr><td>价格</td><td>$100</td><td>\\$200</td></tr></table>\n\n"
            "```html\n<table><tr><td>$x$</td></tr></table>\n```\n"
        )
        hits = audit.scan_html_table_dollars(md)
        self.assertEqual([h["token"] for h in hits], ["$2^7-2$", "$p-$"])
        self.assertEqual(audit.scan_html_table_dollars("<table><tr><td>2<sup>7</sup>−2</td></tr></table>"), [])

    def test_duplicate_caption_advisories_catches_italic_and_bold_captions(self):
        md = (
            "![图 1.3 异常和外中断的联系与区别](image/fig_01.svg)\n\n"
            "*图 1.3 异常和外中断的联系与区别*\n\n"
            "![图 2.4 QAM 星座图](image/fig_02.svg)\n\n"
            "**图 2.4 QAM 星座图**\n"
        )
        adv = duplicate_caption_advisories(md)
        self.assertEqual(len(adv), 2)
        self.assertTrue(all(item["reason"] == "image_alt_and_adjacent_caption" for item in adv))

        # Adjacent repeated italic caption lines without image alt should also flag.
        rep = duplicate_caption_advisories("*图 3.1 示意图*\n\n*图 3.1 示意图*\n")
        self.assertEqual(len(rep), 1)
        self.assertEqual(rep[0]["reason"], "adjacent_caption_number")

    def test_svg_compatibility_checks_tags_white_rect_and_dasharray(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            bad = tdir / "bad.svg"
            bad.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" width="200" height="100">'
                '<defs><marker id="a"/></defs>'
                '<rect x="0" y="0" width="200" height="100" fill="#ffffff"/>'
                '<line x1="0" y1="50" x2="200" y2="50" stroke="#000" stroke-dasharray="4,4"/>'
                '</svg>',
                encoding="utf-8",
            )
            good = tdir / "good.svg"
            good.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" width="200" height="100">'
                '<polygon points="10,10 20,15 10,20" fill="#0369a1"/>'
                '</svg>',
                encoding="utf-8",
            )
            res = audit.scan_svg_compatibility([bad, good])
            self.assertEqual(res["status"], "fail")
            self.assertEqual(res["checked"], 2)
            self.assertEqual([e["issue"] for e in res["errors"]], ["forbidden_svg_tag:marker"])
            self.assertEqual(
                {w["issue"] for w in res["warnings"]},
                {"full_canvas_white_rect", "stroke_dasharray_pymupdf_risk"},
            )

            clean_res = audit.scan_svg_compatibility([good])
            self.assertEqual(clean_res["status"], "pass")

    def test_audit_deliverables_svg_and_html_table_dollars_integration(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            (tdir / "image").mkdir()
            (tdir / "image" / "ok.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50" width="100" height="50">'
                '<rect x="10" y="10" width="30" height="20" fill="#ffffff" stroke="#0369a1"/>'
                '</svg>',
                encoding="utf-8",
            )
            md = tdir / "doc.md"
            md.write_text("![图 1 示例](image/ok.svg)\n\n正文内容。\n", encoding="utf-8")
            txt = tdir / "doc.txt"
            txt.write_text("图 1 示例\n正文内容。\n", encoding="utf-8")
            rep = audit.audit_deliverables(md, text=txt)
            self.assertEqual(rep["checks"]["html_table_dollars"]["status"], "pass")
            self.assertEqual(rep["checks"]["svg_compatibility"]["status"], "pass")
            self.assertEqual(rep["status"], "pass")

            # Without SVGs or --svg-dir, svg_compatibility is omitted so status stays clean.
            md2 = tdir / "plain.md"
            md2.write_text("正文内容。\n\n<table><tr><td>$k=1$</td></tr></table>\n", encoding="utf-8")
            rep2 = audit.audit_deliverables(md2, text=txt)
            self.assertNotIn("svg_compatibility", rep2["checks"])
            self.assertEqual(rep2["checks"]["html_table_dollars"]["status"], "fail")
            self.assertEqual(rep2["status"], "fail")

    def test_mime_map_includes_woff2_and_woff(self):
        self.assertEqual(bd.MIME_MAP[".woff2"], "font/woff2")
        self.assertEqual(bd.MIME_MAP[".woff"], "font/woff")


if __name__ == "__main__":
    unittest.main()
