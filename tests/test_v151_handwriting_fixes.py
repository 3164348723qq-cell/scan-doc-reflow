"""Regression tests for scan-doc-reflow v1.5.1 handwriting & integrity fixes."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image
import pymupdf

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "scan-doc-reflow" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import _common as common  # noqa: E402
import _layout_utils as layout  # noqa: E402
import _markdown as md_mod  # noqa: E402
import _metadata as meta_mod  # noqa: E402
import audit_deliverables as audit  # noqa: E402
import build_deliverables as bd  # noqa: E402
import export_web_ready as web  # noqa: E402
import local_verify_ocr as lvo  # noqa: E402
import package_delivery as pkg  # noqa: E402
import paddleocr_client as pclient  # noqa: E402
import validate_project as vp  # noqa: E402


class V151IntegrityAndAuditTests(unittest.TestCase):
    def test_existing_evidence_keeps_pending_ledger_with_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "source_defects.json"
            payload = {"status": "pending", "items": [{"defect_id": "D-001", "status": "open", "human_decision": "pending"}]}
            f.write_text(json.dumps(payload), encoding="utf-8")
            got = pkg.existing_evidence(f, {"status": "unknown", "items": []})
            self.assertEqual(got, payload)

    def test_merge_stage_timings_preserves_prior_stages(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "stage_timings.json"
            f.write_text(json.dumps({
                "generated_at": "old",
                "stages": {"ocr": {"status": "pass", "elapsed_sec": 83.4}, "verify": {"status": "pass", "elapsed_sec": 12.0}},
            }), encoding="utf-8")
            merged = pkg._merge_stage_timings(f, {"build": {"status": "pass", "elapsed_sec": 3.5}}, "new")
            self.assertEqual(set(merged["stages"].keys()), {"ocr", "verify", "build"})
            self.assertEqual(merged["stages"]["ocr"]["elapsed_sec"], 83.4)
            self.assertEqual(merged["stages"]["build"]["elapsed_sec"], 3.5)

    def test_quote_ps_arg_and_mixed_prefix_sort(self):
        self.assertEqual(common._quote_ps_arg("--no-gpu"), "--no-gpu")
        self.assertEqual(common._quote_ps_arg("--print-to-pdf=E:/My Notes/out.pdf"), '"--print-to-pdf=E:/My Notes/out.pdf"')
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for name in ("dl (2).jpeg", "dl.jpeg", "dl (1).jpeg", "cover.jpg"):
                (d / name).write_bytes(b"x")
            ordered = [p.name for p in common.list_source_images(d)]
            self.assertEqual(ordered, ["cover.jpg", "dl.jpeg", "dl (1).jpeg", "dl (2).jpeg"])

    def test_encode_image_for_vlm_handles_exif_and_rgba(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            p_png = d / "alpha.png"
            im = Image.new("RGBA", (20, 10), (0, 0, 0, 0))
            im.save(p_png)
            mime, b64 = common.encode_image_for_vlm(p_png)
            self.assertEqual(mime, "png")
            import base64
            with Image.open(io.BytesIO(base64.b64decode(b64))) as out:
                self.assertEqual(out.mode, "RGB")
                self.assertEqual(out.getpixel((0, 0)), (255, 255, 255))

            p_jpg = d / "rot.jpg"
            rim = Image.new("RGB", (30, 10), (10, 20, 30))
            exif = rim.getexif()
            exif[274] = 6
            rim.save(p_jpg, exif=exif)
            mime2, b64_2 = common.encode_image_for_vlm(p_jpg)
            self.assertEqual(mime2, "jpeg")
            with Image.open(io.BytesIO(base64.b64decode(b64_2))) as out2:
                self.assertEqual(out2.size, (10, 30))

    def test_band_ink_density_clips_bottom_edge(self):
        # 4 rows x 5 cols, all dark; y_end exceeds height=4
        samples = bytes([0] * 20)
        dens = layout._band_ink_density(samples, stride=5, y_start=3, y_end=9, x0=0, x1=10, threshold=128)
        self.assertEqual(dens, 1.0)

    def test_pdf_layout_accepts_vector_svg_pages(self):
        with pymupdf.open() as doc:
            pg = doc.new_page(width=200, height=200)
            pg.draw_line((10, 10), (100, 100))
            res = audit.audit_pdf_layout(doc, "![图](image/diag.svg)\n")
            self.assertEqual(res["status"], "pass")
            self.assertEqual(res["markdown_svg_figures"], 1)
            self.assertEqual(res["markdown_raster_figures"], 0)
            self.assertGreater(res["pdf_vector_drawings"], 0)

    def test_html_tables_skips_katex_duplicate_and_preserves_inline_code(self):
        html_tbl = (
            '<table><tr><th>项目</th><th>公式</th></tr>'
            '<tr><td>`0`</td><td><span class="katex"><span class="katex-mathml">'
            '<math><mi>C</mi><annotation encoding="application/x-tex">C</annotation></math>'
            '</span><span class="katex-html">C</span></span></td></tr></table>'
        )
        res = audit.audit_html_tables([[["项目", "公式"], ["`0`", "$C$"]]], html_tbl)
        self.assertEqual(res["status"], "pass", res)

    def test_latex_residue_and_html_table_dollar_refinements(self):
        md = (
            "begin{array}{ll} s->next=p->next; end{array}\n"
            "\\int _ {a}^{x}f(t)dt，记作\n"
            "x \\lt 0\n"
            "]\\quad上文 people\n"
            "<table><tr><td>$10 - $20</td><td>int $0x80</td><td>$a < b$</td></tr></table>\n"
        )
        res = audit.scan_latex_residue(md)
        kinds = {h["kind"] for h in res}
        self.assertIn("bare_begin_end", kinds)
        self.assertIn("raw_latex_cmd", kinds)
        self.assertTrue(any(h["token"] == "\\quad" for h in res))
        dhits = audit.scan_html_table_dollars(md)
        self.assertEqual([h["token"] for h in dhits], ["$a < b$"])

    def test_svg_compatibility_flags_invalid_font_weight_overflow_and_dark_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            svg = Path(tmp) / "bad.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="100" height="100">'
                '<path d="M 10 10 L 120 -15" stroke="#0f2c59"/>'
                '<text x="10" y="20" font-size="8.8" font-weight="False" fill="#0f2c59">lbl</text>'
                '</svg>',
                encoding="utf-8",
            )
            res = audit.scan_svg_compatibility([svg])
            self.assertEqual(res["status"], "fail")
            self.assertTrue(any(e["issue"] == "invalid_font_weight" for e in res["errors"]))
            wissues = {w["issue"] for w in res["warnings"]}
            self.assertIn("viewbox_overflow", wissues)
            self.assertIn("tiny_svg_font", wissues)
            self.assertEqual(len(res["dark_mode_risks"]), 1)

    def test_protect_pandoc_literals_keeps_bare_cs_placeholders(self):
        out = md_mod.protect_pandoc_literals("协议字段 <data> 和 <header> 以及 <T->")
        self.assertIn("&lt;data&gt;", out)
        self.assertIn("&lt;header&gt;", out)
        self.assertIn("&lt;T-&gt;", out)

    def test_preprocess_callouts_preserves_inline_math_in_title(self):
        res = bd.preprocess_callouts("> [!tip] 当 $x^2 > 0$ 时\n> 正文内容。\n", target="html")
        self.assertIn("$x^2 > 0$", res)

    def test_export_web_ready_auto_split_unique_ids_code_search_and_markdown(self):
        md_body = (
            "# 总标题\n\n"
            "## 第一节\n\n```c\nint solve_marker = 42;\n```\n\n---\n\n"
            "## 第二节\n\n### 1. 同名\n\n内容A $x+1$\n\n### 1. 同名\n\n内容B\n"
        )
        chs = web.slice_chapters(md_body, split_level="auto")
        self.assertEqual(len(chs), 3)
        self.assertNotIn("---", chs[1]["content"])
        for i, ch in enumerate(chs, 1):
            ch["id"] = f"ch{i:02d}"
            ch["order"] = i
            ch["file"] = f"chapters/{i:02d}.md"
            ch["page_range"] = None
        _, secs = web.build_toc_and_sections(chs)
        ids = [s["id"] for s in secs]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(any("solve_marker" in s["plain_text"] for s in secs))
        self.assertTrue(any("$x+1$" in s["markdown"] for s in secs))

    def test_docx_qa_dir_equal_outdir_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            pdf = d / "Book.pdf"
            pdf.write_bytes(b"%PDF-1.4")
            docx = d / "Book.docx"
            docx.write_bytes(b"PK")
            with self.assertRaises(ValueError):
                bd.run_adaptive_docx_render_qa(docx, d)
            self.assertTrue(pdf.is_file())

    def test_paddleocr_client_decodes_utf8_bytes_not_latin1_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            chinese_line = json.dumps({
                "result": {"layoutParsingResults": [{"markdown": {"text": "你好手写笔记", "images": {}}}]}
            }, ensure_ascii=False)
            fake_resp = mock.MagicMock()
            fake_resp.content = chinese_line.encode("utf-8")
            # Simulate requests defaulting resp.text to ISO-8859-1 mojibake
            fake_resp.text = fake_resp.content.decode("latin-1")
            with mock.patch.object(pclient, "get_with_retry", return_value=fake_resp):
                info = pclient.download_results({"data": {"resultUrl": {"jsonUrl": "https://x/r.jsonl"}}}, out)
            self.assertEqual(info["pages_extracted"], 1)
            self.assertIn("你好手写笔记", (out / "pages" / "page_0001.md").read_text(encoding="utf-8"))

    def test_validate_project_url_not_flagged_as_abs_path(self):
        sanitized = vp._URL_RE.sub("", '{"url": "https://example.com/a/home/page"}')
        self.assertIsNone(vp.ABS_PATH_RE.search(sanitized))
        self.assertIsNotNone(vp.ABS_PATH_RE.search(r'{"p": "C:\\Users\\alice"}'))
        self.assertIsNotNone(vp.ABS_PATH_RE.search('{"p": "/root/.cache"}'))

    def test_local_verify_normalize_strips_markers(self):
        norm = lvo.normalize_for_diff("[[UNCERTAIN: x]] [FIGURE: box] ![a [b]](image/f.png) 你好")
        self.assertEqual(norm, "你好")

    def test_unclosed_ocr_bracket_does_not_swallow_following_paragraphs(self):
        sample = "void f(int A[J, int n) {\n\n$$x = 1$$\n\n[link](https://example.com)\n"
        spans = list(md_mod.markdown_spans(sample))
        self.assertTrue(any(k == "math_display" for k, _, _ in spans), spans)

    def test_bare_comparison_operators_do_not_swallow_following_math(self):
        sample = (
            "while (low < high && A[high] >= pivot) --high;\n"
            "while (low < high && A[low] <= pivot) ++low;\n\n"
            "$$\n\\begin{cases} L(i) \\le L(2i) \\\\ L(i) \\le L(2i+1) \\end{cases}\n$$\n\n"
            "for (int i = len/2; i > 0; i--)\n"
        )
        spans = list(md_mod.markdown_spans(sample))
        self.assertTrue(any(k == "math_display" for k, _, _ in spans), spans)
        self.assertFalse(any(k == "html" and "begin{cases}" in sample[a:b] for k, a, b in spans), spans)
        self.assertEqual(md_mod.protect_pandoc_literals("协议字段 <协议> 和 <https://example.com> 和 <div\n class=\"a\">"), "协议字段 &lt;协议&gt; 和 <https://example.com> 和 <div\n class=\"a\">")

    def test_export_web_ready_page_range_supports_source_page_span(self):
        self.assertEqual(web.extract_page_range("> [!warning] 疑点 D-007（原页 p.19—p.21）"), [19, 21])
        self.assertEqual(web.extract_page_range("<!-- page: 5 --> 原书 p.7-9"), [5, 9])


if __name__ == "__main__":
    unittest.main()
