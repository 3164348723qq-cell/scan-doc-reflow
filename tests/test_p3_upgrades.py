"""Regression tests for 3-format default, sentinel GoTo bookmarks, fill-blank/table audits, OCR block ledger, and P2 upgrades."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "scan-doc-reflow" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import pymupdf
import _layout_utils as layout
import _metadata as meta
import _provenance as prov
import audit_deliverables as audit
import build_defect_workbench as workbench
import build_deliverables as build
import export_web_ready as web
import package_delivery as package
import paddleocr_client as client
import render_html_mindmap as mindmap
import validate_project as validate
from _common import find_browser, sha256_file
from test_p0_safeguards import WorkspaceCase, clean_qa


class ThreeFormatContractTests(WorkspaceCase):
    def _init_project(self, extra_args=()):
        img = self.root / "src_imgs" / "p1.png"
        img.parent.mkdir(parents=True, exist_ok=True)
        from PIL import Image
        Image.new("RGB", (300, 420), (255, 255, 255)).save(img)
        proj = self.root / "proj"
        res = self.cli("init_project.py", "--route", "a", "--book", "SampleBook", "--source", str(img.parent), "--out", str(proj), *extra_args)
        self.assertEqual(res.returncode, 0, res.stderr)
        return proj

    def test_init_defaults_to_three_formats_and_include_docx_opts_in(self):
        proj3 = self._init_project()
        pm3 = json.loads((proj3 / "01_工程/00_共享/project_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(pm3["delivery"]["formats"], ["pdf", "json", "md"])
        self.assertTrue(pm3["delivery"]["docx_optional"])

        proj4 = self.root / "proj4"
        from PIL import Image
        img_dir = self.root / "src_imgs"
        res4 = self.cli("init_project.py", "--route", "a", "--book", "Sample4", "--source", str(img_dir), "--out", str(proj4), "--include-docx")
        self.assertEqual(res4.returncode, 0, res4.stderr)
        pm4 = json.loads((proj4 / "01_工程/00_共享/project_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(pm4["delivery"]["formats"], ["pdf", "docx", "json", "md"])
        self.assertFalse(pm4["delivery"]["docx_optional"])

    def test_default_3format_build_package_and_delivery_validate_pass_without_docx(self):
        proj = self._init_project()
        md = proj / "01_工程/02_全书/curated.md"
        md.parent.mkdir(parents=True, exist_ok=True)
        md.write_text(
            "<!-- page:1 -->\n\n〔原书 p.1〕\n\n# 第一章 导论\n\n正文含转义金额 \\$12.5 与网址 https://example.org/docs 。\n\n"
            "＿＿＿＿＿＿\n\n| 列一 | 列二 |\n| --- | --- |\n| Alpha | Beta |\n",
            encoding="utf-8",
        )
        svg_dir = proj / "01_工程/00_共享/svgs"
        svg_dir.mkdir(parents=True, exist_ok=True)
        deliv = proj / "05_最终交付"
        qa_out = proj / "01_工程/byproducts/build_qa.json"

        def fake_browser(command, **kwargs):
            target = next(arg.split("=", 1)[1] for arg in command if arg.startswith("--print-to-pdf="))
            with pymupdf.open() as pdf:
                pg = pdf.new_page(width=524, height=737)
                pg.insert_text((36, 50), "〔原书 p.1〕\n第一章 导论\n正文含转义金额 $12.5 与网址 https://example.org/docs 。\n列一 列二\nAlpha Beta", fontname="china-s")
                pdf.save(target)
            return SimpleNamespace(returncode=0, stderr="")

        argv = [
            "build_deliverables.py", "--md", str(md), "--svg-dir", str(svg_dir),
            "--outdir", str(deliv), "--book", "SampleBook", "--cover-title", "示例教材",
            "--page-size", "16k", "--no-cover-banner", "--qa-out", str(qa_out),
        ]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(build, "find_browser", return_value="browser-stub"), mock.patch.object(build.subprocess, "run", side_effect=fake_browser), contextlib.redirect_stdout(io.StringIO()):
            rc = build.main()
        self.assertEqual(rc, 0)
        self.assertFalse((deliv / "SampleBook.docx").exists())
        qa_data = json.loads(qa_out.read_text(encoding="utf-8"))
        self.assertEqual(qa_data["formats"], ["pdf", "json", "md"])
        self.assertEqual(qa_data["docx"]["status"], "skipped")
        self.assertEqual(qa_data["pdf"]["literal_dollar"], 0)
        self.assertEqual(qa_data["print_stage_html"]["external_http_refs"], 0)
        self.assertEqual(qa_data["meta"]["title"], "示例教材")

        audit_out = proj / "01_工程/byproducts/content_audit.json"
        audit_report = audit.audit_deliverables(
            md, pdf=deliv / "SampleBook.pdf",
            html=proj / "01_工程/byproducts/print_stage.html",
            binding_base=audit_out.parent,
        )
        self.assertEqual(audit_report["status"], "pass", audit_report)
        audit_out.write_text(json.dumps(audit_report, ensure_ascii=False, indent=2), encoding="utf-8")

        manifest = package.package_delivery(proj, book="SampleBook", build_qa=qa_out, audit_json=audit_out)
        self.assertEqual(manifest["formats"], ["pdf", "json", "md"])
        self.assertEqual(manifest["status"], "pass")

        v_res = self.cli("validate_project.py", "--project", str(proj), "--stage", "delivery")
        self.assertEqual(v_res.returncode, 0, v_res.stdout)

        # Flipping manifest to require docx must reject skipped docx QA.
        pm_path = proj / "01_工程/00_共享/project_manifest.json"
        pm = json.loads(pm_path.read_text(encoding="utf-8"))
        pm["delivery"]["formats"] = ["pdf", "docx", "json", "md"]
        pm_path.write_text(json.dumps(pm, ensure_ascii=False, indent=2), encoding="utf-8")
        v_fail = self.cli("validate_project.py", "--project", str(proj), "--stage", "delivery")
        self.assertEqual(v_fail.returncode, 1)


class BugfixAndGeometryAuditTests(WorkspaceCase):
    def test_audit_regex_no_longer_merges_post_table_heading(self):
        md = (
            "前一段正文内容。\n\n"
            "| 列一 | 列二 |\n| --- | --- |\n| 数据A | 数据B |\n\n"
            "#### 三、形容词用法\n\n后一段说明正文。"
        )
        units, tables = audit.markdown_content(md)
        self.assertEqual(len(tables), 1)
        self.assertEqual(len(units), 3)
        self.assertIn("形容词用法", units[1])
        target = "前一段正文内容。\n列一 列二 数据A 数据B\n三、形容词用法\n后一段说明正文。"
        res = audit.audit_text_coverage(units, target)
        self.assertEqual(res["status"], "pass", res)

    def test_resource_url_and_currency_filters_ignore_prose_but_catch_real_faults(self):
        html_ok = '<p>See https://example.org and <a href="https://example.org/ref">ref</a></p>'
        html_bad_img = '<img src="https://cdn.example.org/x.png">'
        html_bad_css = '<style>body{background:url(http://bad.test/a.png)}</style>'
        self.assertEqual(build._count_external_http_resources(html_ok), 0)
        self.assertEqual(build._count_external_http_resources(html_bad_img), 1)
        self.assertEqual(build._count_external_http_resources(html_bad_css), 1)

        md = r"Cost is \$10 and \$13.5."
        self.assertEqual(build._count_unexpected_pdf_dollars("Cost is $10 and $13.5.", md), 0)
        self.assertEqual(build._count_unexpected_pdf_dollars("Cost is $10 and $x.", md), 1)

    def test_sentinel_link_toc_resolves_duplicate_headings_and_deletes_sentinel_pages(self):
        md = "# Part 1\n## Summary\n\nBody A\n\n# Part 2\n## Summary\n\nBody B\n"
        body_html = "<h1>Part 1</h1><h2>Summary</h2><p>Body A</p><h1>Part 2</h1><h2>Summary</h2><p>Body B</p>"
        injected, headings, ok = build._inject_heading_ids_and_sentinel(body_html, md)
        self.assertTrue(ok)
        self.assertEqual(len(headings), 4)
        self.assertIn('id="sdr-h-3"', injected)
        self.assertIn("[SDR:0003]", injected)

        doc = pymupdf.open()
        p1 = doc.new_page(width=400, height=600)
        p1.insert_text((40, 60), "Part 1 Summary")
        p2 = doc.new_page(width=400, height=600)
        p2.insert_text((40, 60), "Part 2 Summary")
        doc.new_page(width=400, height=600)
        doc.new_page(width=400, height=600)
        # Out-of-order rects on multi-page sentinels still map 1-to-1 by [SDR:NNNN] text.
        links_spec = [(2, 3, 1, 200.0), (2, 1, 0, 120.0), (3, 2, 1, 40.0), (3, 0, 0, 40.0)]
        for i, (pg_idx, h_idx, target_idx, y) in enumerate(links_spec):
            pg = doc[pg_idx]
            rect = pymupdf.Rect(40, 40 + i * 25, 130, 58 + i * 25)
            pg.insert_text((42, 52 + i * 25), f"[SDR:{h_idx:04d}]")
            pg.insert_link({"kind": pymupdf.LINK_GOTO, "from": rect, "page": target_idx, "to": pymupdf.Point(0, y)})

        raw_doc = pymupdf.open("pdf", doc.tobytes())
        toc, res = build._extract_sentinel_link_toc(raw_doc, headings)
        self.assertEqual(raw_doc.page_count, 2)
        self.assertEqual(len(toc), 4)
        self.assertEqual([row[1] for row in toc], ["Part 1", "Summary", "Part 2", "Summary"])
        self.assertEqual([row[2] for row in toc], [1, 1, 2, 2])
        self.assertEqual(res["ambiguous"], [])
        self.assertEqual(res["unresolved"], [])

    def test_fill_blank_pixel_detector_distinguishes_answer_rules_from_table_grid(self):
        pdf = self.root / "rules.pdf"
        doc = pymupdf.open()
        pg = doc.new_page(width=500, height=700)
        pg.insert_text((40, 60), "1. Translate this sentence:")
        for y in (120, 160, 200):
            pg.draw_line((40, y), (460, y), color=(0, 0, 0), width=1.5)
        # Small compact gridded box at bottom should NOT be counted as open writing rules
        for y in (420, 445, 470):
            pg.draw_line((40, y), (460, y), color=(0, 0, 0), width=1.0)
        for x in (40, 250, 460):
            pg.draw_line((x, 420), (x, 470), color=(0, 0, 0), width=1.0)
        pg.insert_text((50, 437), "Header Left")
        pg.insert_text((260, 437), "Header Right")
        pg.insert_text((50, 462), "Cell Text A")
        doc.save(pdf)
        doc.close()

        detected = layout.detect_fill_blank_rules(pdf, dpi=120)
        self.assertEqual(detected["total_rules"], 3, detected)

    def test_ocr_ledger_captures_omitted_footer_and_flags_cross_page_table(self):
        raw_records = [{
            "result": {
                "layoutParsingResults": [
                    {
                        "prunedResult": {
                            "parsing_res_list": [
                                {"block_label": "text", "block_bbox": [10, 10, 200, 40], "block_content": "Intro text"},
                                {"block_label": "table", "block_bbox": [10, 80, 200, 300], "block_content": "| Col1 | Col2 |\n| --- | --- |\n| R1 | V1 |"},
                                {"block_label": "footer", "block_bbox": [10, 310, 200, 330], "block_content": "小结：记住跨页表尾提示"},
                            ]
                        },
                        "markdown": {"text": "Intro text\n\n| Col1 | Col2 |\n| --- | --- |\n| R1 | V1 |"},
                    },
                    {
                        "prunedResult": {
                            "parsing_res_list": [
                                {"block_label": "header", "block_bbox": [10, 5, 200, 20], "block_content": "第一章"},
                                {"block_label": "table", "block_bbox": [10, 30, 200, 200], "block_content": "| Col1 | Col2 |\n| --- | --- |\n| R2 | V2 |"},
                            ]
                        },
                        "markdown": {"text": "| Col1 | Col2 |\n| --- | --- |\n| R2 | V2 |"},
                    },
                ]
            }
        }]
        prov_pages = [
            {"part_id": "part-1", "local_page": 1, "source_pdf_page": 103, "printed_page": 92},
            {"part_id": "part-1", "local_page": 2, "source_pdf_page": 104, "printed_page": 93},
        ]
        blocks, candidates = layout.normalize_paddleocr_blocks(raw_records, prov_pages)
        footers = [b for b in blocks if b["block_label"] == "footer"]
        self.assertEqual(len(footers), 1)
        self.assertFalse(footers[0]["in_page_markdown"])
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["left_pdf_page"], 103)
        self.assertEqual(candidates[0]["right_pdf_page"], 104)
        self.assertEqual(candidates[0]["confidence"], "high")

    def test_workbench_folio_ranges_and_json_page_split(self):
        book_map = {
            "front_matter_pages": {"preface": {"pdf_pages": [5, 8], "printed_labels": [1, 4]}},
            "main_body": {"pdf_pages": [12, 50], "printed_page_offset": 11},
        }
        self.assertEqual(prov.resolve_printed_folio(6, book_map), {"source_pdf_page": 6, "printed_page": 2, "namespace": "前言"})
        self.assertEqual(prov.resolve_printed_folio(20, book_map), {"source_pdf_page": 20, "printed_page": 9, "namespace": ""})

        pdf = self.root / "reflowed.pdf"
        doc = pymupdf.open()
        p1 = doc.new_page()
        p1.insert_text((30, 30), "〔原书 前言 p.2〕\nPreface flaw", fontname="china-s")
        p2 = doc.new_page()
        p2.insert_text((30, 30), "〔原书 p.9〕\nBody defect text", fontname="china-s")
        doc.save(pdf)
        doc.close()
        mapping = workbench.map_defects_to_reflowed_pdf(
            [{"defect_id": "D-1", "pdf_page": 6}, {"defect_id": "D-2", "pdf_page": 20}],
            pdf, self.root / "wb_pages", dpi=72, book_map=book_map,
        )
        self.assertEqual(mapping["D-1"], [1])
        self.assertEqual(mapping["D-2"], [2])

        md = "<!-- page:20 -->\n\n〔原书 p.9〕\n\n# H1\n\n##### Deep H5\n"
        parsed = build.parse_structured_json(md, "Book", {})
        self.assertEqual(parsed["source_pdf_pages"], [20])
        self.assertEqual(parsed["printed_pages"], [{"namespace": "", "folio": 9}])
        self.assertEqual(len(parsed["headings"]), 1)
        self.assertEqual(len(parsed["headings_full"]), 2)

    def test_pdf_table_geometry_audit_catches_missing_cell(self):
        md = self.root / "tbl.md"
        md.write_text("# Doc\n\nIntro paragraph.\n\n| Item | Val |\n| --- | --- |\n| Alpha | 100 |\n| Beta | 200 |\n\nOutro paragraph.", encoding="utf-8")
        pdf = self.root / "tbl.pdf"
        doc = pymupdf.open()
        pg = doc.new_page()
        pg.insert_text((30, 40), "Doc\nIntro paragraph.\nItem Val\nAlpha 100\nOutro paragraph.")
        doc.save(pdf)
        doc.close()
        rep = audit.audit_deliverables(md, pdf=pdf)
        self.assertEqual(rep["checks"]["pdf_tables"]["status"], "fail")
        self.assertEqual(rep["status"], "fail")

    def test_web_exporter_h3_nesting_escaped_dollar_and_chinese_slugs(self):
        proj = self.root / "web_proj"
        md_dir = proj / "05_最终交付/markdown-with-picture"
        (md_dir / "image").mkdir(parents=True)
        md = md_dir / "web_proj.md"
        md.write_text(
            "# 第一章 语法\n\n## 第一节 基础\n\nPrice is \\$10 only.\n\n### 子节 一\n\nMore prose.\n\n## 第二节 进阶\n\nMath $a+b$.\n",
            encoding="utf-8",
        )
        res = self.cli("export_web_ready.py", "--project", str(proj), "--slug", "demo-book", "--include-search-index")
        self.assertEqual(res.returncode, 0, res.stderr)
        bundle = proj / "07_网页与知识库准备"
        toc = json.loads((bundle / "json" / "manifest.json").read_text(encoding="utf-8"))["toc"]
        ch1_children = toc[0]["children"]
        self.assertEqual(len(ch1_children), 2)  # H2 nodes only; H3 nested under first H2
        self.assertEqual(ch1_children[0]["children"][0]["level"], 3)
        self.assertNotEqual(ch1_children[0]["id"], ch1_children[1]["id"])
        idx = json.loads((bundle / "json" / "search_index.json").read_text(encoding="utf-8"))
        has_math_by_title = {s["title"]: s["has_math"] for s in idx["sections"]}
        self.assertFalse(has_math_by_title["第一节 基础"])
        self.assertTrue(has_math_by_title["第二节 进阶"])

    def test_mindmap_spec_parsing_and_comment(self):
        spec = {"title": "名词用法", "root": {"label": "名词", "children": [{"label": "可数", "note": "复数变化"}, "不可数"]}}
        title, _, _, _, root = mindmap.normalize_mindmap_spec(spec)
        comment = mindmap.mindmap_comment(title, root)
        self.assertEqual(comment, "<!-- mindmap-text: 名词用法 | 名词 | 可数 | 复数变化 | 不可数 -->")
        html_out = mindmap.build_mindmap_html(title, "", "MINDMAP", "Footer", root, theme="mint")
        self.assertIn("可数", html_out)

    @unittest.skipUnless(find_browser(), "Edge/Chrome required for live Chromium GoTo link & mindmap test")
    def test_live_chromium_sentinel_bookmarks_and_mindmap_png(self):
        # Use standard inherited-ACL directory under ROOT instead of mkdtemp(0o700) so Chromium can write profiles/PDFs on Windows.
        live_root = ROOT / f"p3-live-{os.getpid()}"
        shutil.rmtree(live_root, ignore_errors=True)
        live_root.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, live_root, True)
        proj = live_root / "live_proj"
        md = proj / "01_工程/02_全书/book.md"
        md.parent.mkdir(parents=True, exist_ok=True)
        (proj / "01_工程/00_共享/svgs").mkdir(parents=True, exist_ok=True)
        md.write_text(
            "# 第一章\n\n## 小结\n\n内容一。\n\n# 第二章\n\n## 小结\n\n内容二。\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n",
            encoding="utf-8",
        )
        qa_out = proj / "06_归档QA/build.json"
        res = self.cli(
            "build_deliverables.py", "--md", str(md), "--svg-dir", str(proj / "01_工程/00_共享/svgs"),
            "--outdir", str(proj / "05_最终交付"), "--book", "LiveTest", "--page-size", "16k", "--qa-out", str(qa_out),
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        qa = json.loads(qa_out.read_text(encoding="utf-8"))
        self.assertEqual(qa["toc_resolution"]["method"], "chromium_link_index")
        self.assertEqual(qa["toc_resolution"]["ambiguous"], [])
        self.assertEqual(qa["pdf"]["bookmarks"], 4)
        with pymupdf.open(str(proj / "05_最终交付/LiveTest.pdf")) as pdf_doc:
            for pg in pdf_doc:
                self.assertNotIn("[SDR:0000]", pg.get_text("text"))

        mm_png = live_root / "mm.png"
        mm_res = mindmap.render_mindmap_png(
            {"title": "导图测试", "root": {"label": "核心", "children": ["节点A", "节点B"]}},
            mm_png, scale=2.5,
        )
        self.assertTrue(mm_png.is_file())
        self.assertGreater(mm_res["size"][0], 200)


class V140FlatLayoutAndResidueTests(WorkspaceCase):
    def _project(self):
        from PIL import Image
        project = self.root / "proj"
        md = project / "05_最终交付/markdown-with-picture/Notes.md"
        (md.parent / "image").mkdir(parents=True)
        Image.new("RGB", (24, 12), (255, 255, 255)).save(md.parent / "image" / "cover.png")
        md.write_text("# 第一章\n\n![cover](image/cover.png)\n\n正文段落。\n", encoding="utf-8")
        pm = project / "01_工程/00_共享"
        pm.mkdir(parents=True)
        (pm / "project_manifest.json").write_text(
            json.dumps({"book": {"basename": "Notes", "page_count": 9}}), encoding="utf-8")
        return project, md

    def test_flat_layout_manifest_paths_and_no_full_md(self):
        project, _ = self._project()
        res = self.cli("export_web_ready.py", "--project", project, "--slug", "notes", "--include-search-index")
        self.assertEqual(res.returncode, 0, res.stderr)
        root = project / "07_网页与知识库准备"
        self.assertTrue((root / "md" / "chapters").is_dir())
        self.assertTrue((root / "md" / "image" / "cover.png").is_file())
        self.assertFalse((root / "full.md").exists())
        self.assertFalse((root / "chapters").exists())
        manifest = json.loads((root / "json" / "manifest.json").read_text(encoding="utf-8"))
        json_dir = root / "json"
        for key, want_dir in [("chapters_dir", True), ("image_dir", True),
                              ("structured_content", False), ("search_index", False)]:
            target = (json_dir / manifest["files"][key]).resolve()
            self.assertTrue(target.is_dir() if want_dir else target.is_file(), (key, manifest["files"][key]))
        self.assertEqual(manifest["downstream_docx"]["path"], "05_最终交付/Notes.docx")
        structured = json.loads((root / "json" / "structured_content.json").read_text(encoding="utf-8"))
        self.assertEqual(structured["book"]["page_count"], 9)
        self.assertEqual(validate.validate_web_ready_dir(root, project), [])

    def test_front_chapter_wrong_relative_image_path_is_caught(self):
        project = self.root / "proj2"
        root = project / "07_网页与知识库准备"
        (root / "md" / "chapters").mkdir(parents=True)
        (root / "md" / "image").mkdir()
        (root / "json").mkdir()
        (root / "json" / "manifest.json").write_text(json.dumps({"files": {
            "chapters_dir": "../md/chapters", "image_dir": "../md/image",
            "structured_content": "structured_content.json"}}), encoding="utf-8")
        (root / "json" / "structured_content.json").write_text("{}", encoding="utf-8")
        (root / "md" / "image" / "cover.png").write_bytes(b"\x89PNG")
        # Wrong: missing ../ -> resolves under md/chapters/image/cover.png
        (root / "md" / "chapters" / "01-front.md").write_text("![cover](image/cover.png)\n", encoding="utf-8")
        errors = validate.validate_web_ready_dir(root, project)
        self.assertTrue(any("01-front.md" in e for e in errors), errors)
        (root / "md" / "chapters" / "01-front.md").write_text("![cover](../image/cover.png)\n", encoding="utf-8")
        self.assertEqual(validate.validate_web_ready_dir(root, project), [])

    def test_orphan_image_warns_and_page_count_drift_errors(self):
        project, _ = self._project()
        self.assertEqual(self.cli("export_web_ready.py", "--project", project, "--slug", "notes").returncode, 0)
        root = project / "07_网页与知识库准备"
        (root / "md" / "image" / "orphan.png").write_bytes(b"\x89PNG")
        report = validate.audit_web_ready_dir(root, project)
        self.assertTrue(any("orphan.png" in w for w in report["warnings"]), report)
        manifest_path = root / "json" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["book"]["page_count"] = 7
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        self.assertTrue(any("page_count drift" in e for e in validate.validate_web_ready_dir(root, project)))

    def test_scan_latex_residue_flags_naked_commands(self):
        for text in ("water mathbfvapour rising", "vtextsubscript2 bad", "value frac12 here",
                     "cdot s cdot s → 逻辑 arrow 学"):
            self.assertTrue(audit.scan_latex_residue(text), text)
        kinds = {hit["kind"] for hit in audit.scan_latex_residue("water mathbfvapour frac12")}
        self.assertTrue({"mathbf", "frac"} <= kinds, kinds)
        self.assertEqual(audit.scan_latex_residue("Draw an arrow here in English"), [])
        self.assertTrue(audit.scan_latex_residue("推理 arrow 逻辑"))
        self.assertEqual(audit.scan_latex_residue("an anecdote proceeds"), [])
        self.assertEqual(audit.scan_latex_residue("$\\mathbf{x}$"), [])
        md = self.root / "res.md"
        md.write_text("# T\n\nwater mathbfvapour rising\n", encoding="utf-8")
        target = self.root / "res.txt"
        target.write_text("T water mathbfvapour rising\n", encoding="utf-8")
        report = audit.audit_deliverables(md, text=target)
        self.assertEqual(report["checks"]["latex_residue"]["status"], "fail")
        self.assertEqual(report["status"], "fail")

    def test_multicolumn_layout_downgrades_structural_failures(self):
        md = self.root / "two.md"
        md.write_text("# Doc\n\nLeft column text.\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n", encoding="utf-8")
        txt = self.root / "two.txt"
        txt.write_text("Doc Right column text only.\n", encoding="utf-8")
        single = audit.audit_deliverables(md, text=txt)
        self.assertEqual(single["checks"]["text_prose"]["status"], "fail")
        self.assertEqual(single["status"], "fail")
        multi = audit.audit_deliverables(md, text=txt, layout="multi-column")
        self.assertEqual(multi["checks"]["text_prose"]["status"], "warn")
        self.assertIn("advisory", multi["checks"]["text_prose"].get("note", ""))
        self.assertNotEqual(multi["status"], "fail")


if __name__ == "__main__":
    unittest.main()
