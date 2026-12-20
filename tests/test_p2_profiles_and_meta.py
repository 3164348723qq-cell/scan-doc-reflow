"""Offline P2 tests; real Pandoc DOCX conversion, no browser/Office/network needed."""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import unittest
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "scan-doc-reflow" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import pymupdf
from docx import Document
import audit_deliverables as audit
import build_deliverables as build
import build_defect_workbench as workbench
import export_web_ready as web
import validate_project as validate
from _common import read_utf8, sha256_file, utf8_env
from _markdown import duplicate_caption_advisories
from _metadata import make_build_binding, resolve_build_metadata
from test_p0_safeguards import WorkspaceCase, NS, clean_qa


CHOICES = ("1. Which option?\nA. alpha $x_1$\nB. beta\nC. gamma\nD. delta\n\n"
           "2. Another question?\nA. one B. two C. three D. four\n\n"
           "I. first statement\nII. second statement\n\nⅠ. 第一条\nⅡ. 第二条\n")


class ProfileTests(WorkspaceCase):
    def render_html(self, source, profile):
        return build.pandoc_convert(build.prepare_markdown(source, "html", profile), to="html5",
                                    format=build.PANDOC_MARKDOWN_READER, stage="test", warnings=[])

    def test_default_is_general_and_does_not_add_question_classes(self):
        html = self.render_html(CHOICES, "default")
        self.assertNotIn('class="choice-options"', html)
        self.assertNotIn('class="statement-list"', html)
        target = self.root / "default.docx"
        build.convert_markdown_to_docx(CHOICES, target)
        self.assertFalse(any(p.style.name in {"Choice Options", "Statement List"} for p in Document(target).paragraphs))

    def test_question_bank_html_covers_multiline_and_single_line_choices(self):
        html = self.render_html(CHOICES, "question-bank")
        self.assertEqual(html.count('class="choice-options"'), 2)
        for literal in ("A. alpha", "B. beta", "C. gamma", "D. delta", "A. one B. two", "Ⅰ. 第一条", "II. second"):
            self.assertIn(literal, html)
        self.assertIn('class="statement-list"', html)

    def test_real_pandoc_docx_option_and_roman_indent_matches_html(self):
        target = self.root / "question.docx"
        build.convert_markdown_to_docx(CHOICES, target, profile="question-bank")
        document = Document(target)
        choices = [p for p in document.paragraphs if p.style.name == "Choice Options"]
        statements = [p for p in document.paragraphs if p.style.name == "Statement List"]
        self.assertEqual(len(choices), 5)
        self.assertEqual(len(statements), 4)
        for paragraph in choices + statements:
            self.assertEqual(paragraph.paragraph_format.left_indent.pt, 21)
            self.assertEqual(paragraph.paragraph_format.first_line_indent.pt, 0)
        with zipfile.ZipFile(target) as archive:
            xml = ET.fromstring(archive.read("word/document.xml"))
        indents = xml.findall(".//w:pPr/w:ind", NS)
        self.assertEqual(sum(i.get(f"{{{NS['w']}}}left") == "420" and i.get(f"{{{NS['w']}}}firstLine") == "0" for i in indents), 9)

    def test_math_only_options_are_detected_without_changing_the_formula(self):
        source = "1. Which expression?\nA. $x_1$\nB. $y_1$\n\nI. $x=1$\nII. $y=1$\n"
        prepared = build.prepare_markdown(source, "html", "question-bank")
        self.assertIn(".choice-options", prepared)
        self.assertIn(".statement-list", prepared)
        for formula in ("$x_1$", "$y_1$", "$x=1$", "$y=1$"):
            self.assertIn(formula, prepared)
        target = self.root / "math-options.docx"
        qa = build.convert_markdown_to_docx(source, target, profile="question-bank")
        self.assertEqual(qa["omml_count"], 4)

    def test_answer_solution_labels_circled_numbers_multiletter_and_periods(self):
        text = "12. 【解答】 推理正文\n\n答案：①② AC.\n\n13. AC.\n\n14. ①②.\n\n15. Ordinary prose.\n"
        html = self.render_html(text, "question-bank")
        for label in ("12. 【解答】", "答案：①② AC.", "13. AC.", "14. ①②."):
            self.assertIn("<strong>" + label + "</strong>", html)
        self.assertNotIn("<strong>15.", html)
        target = self.root / "labels.docx"
        build.convert_markdown_to_docx(text, target, profile="question-bank")
        document = Document(target)
        bold = "".join(run.text for p in document.paragraphs for run in p.runs if run.bold)
        for label in ("12. 【解答】", "答案：①② AC.", "13. AC.", "14. ①②."):
            self.assertIn(label, bold)
        self.assertNotIn("Ordinary", bold)
        self.assertNotIn("推理正文", bold)
        self.assertNotIn("<strong>", self.render_html(text, "default"))

    def test_profile_preserves_code_math_and_unrelated_prose(self):
        protected = "```md\nA. code\nB. code\n12. 【解答】 literal\n```\n\n$$\nI. formula\nII. formula\n$$\n"
        self.assertEqual(build.prepare_markdown(protected, "html", "question-bank"), protected)
        text = "23. This is ordinary numbered prose.\n\nNormal paragraph.\n"
        self.assertEqual(build.prepare_markdown(text, "html", "question-bank"), text)
        self.assertNotIn("choice-options", build.prepare_markdown("# Heading\n\nA. lone label\n", "html", "question-bank"))

    def test_profile_does_not_insert_markdown_into_raw_html_table_cells(self):
        source = '<table>\n<tr><td>\n1. Which?\nA. Alpha\nB. Beta\n12. 【解答】 Text\n</td></tr>\n</table>\n'
        for target in ("html", "docx"):
            self.assertEqual(build.prepare_markdown(source, target, "question-bank"), source)
        target = self.root / "html-table.docx"
        qa = build.convert_markdown_to_docx(source, target, profile="question-bank")
        self.assertEqual(qa["html_tables_converted"], 1)
        self.assertIn("12. 【解答】 Text", Document(target).tables[0].cell(0, 0).text)

    def test_circled_subanswers_and_single_option_following_stem(self):
        html = self.render_html("3. Which?\n\nA. only option\n\n3. ① A ② BC.\n\n答案：①②.\n", "question-bank")
        self.assertIn('class="choice-options"', html)
        self.assertIn("<strong>3. ① A ② BC.</strong>", html)
        self.assertIn("<strong>答案：①②.</strong>", html)

    def test_question_bank_audit_pairs_numbered_solutions_and_inline_options(self):
        source = "# Questions\n1. First?\nA. one B. two\n\n2. Second?\nA. three B. four\n\n# Answers\n1. AC.\n\n2. 【解答】 Explained.\n"
        result = audit.audit_structure(source, source)
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["questions_checked"], 2)
        missing = audit.audit_structure(source, source.replace("2. 【解答】 Explained.", ""))
        self.assertEqual(missing["status"], "fail")
        self.assertIn("missing_answer", {e["issue"] for e in missing["errors"]})

    def test_duplicate_caption_advisory_uses_adjacent_text_and_crop_metadata(self):
        text = "![图 1 示例](image/f1.png)\n\n图 1 示例\n\n![示意](image/f2.png)\n\n图 2 网络\n"
        self.assertEqual(len(duplicate_caption_advisories(text)), 1)
        result = duplicate_caption_advisories(text, {"figures": [{"path_rel": "image/f2.png", "embedded_caption": True}]})
        self.assertEqual(len(result), 2)
        self.assertIn("crop_metadata_includes_caption", {r["reason"] for r in result})
        self.assertEqual(duplicate_caption_advisories("图 3 示例\n\n图 3 示例\n")[0]["reason"], "adjacent_caption_number")
        self.assertEqual(duplicate_caption_advisories("```md\n图 3 示例\n图 3 示例\n```"), [])

    def test_caption_advisory_warns_without_mutating_or_failing(self):
        md, text = self.root / "source.md", self.root / "text.txt"
        source = "![图 1 示例](image/f.png)\n\n图 1 示例\n"
        md.write_text(source, encoding="utf-8")
        original_bytes = md.read_bytes()
        text.write_text("图 1 示例\n图 1 示例", encoding="utf-8")
        general = audit.audit_deliverables(md, text=text)
        self.assertNotIn("duplicate_captions", general["checks"])
        report = audit.audit_deliverables(md, text=text, check_duplicate_captions=True)
        self.assertEqual(report["checks"]["duplicate_captions"]["status"], "warn")
        self.assertEqual(report["status"], "warn")
        self.assertEqual(md.read_bytes(), original_bytes)
        qa = clean_qa()
        qa["markdown"]["duplicate_caption_advisories"] = [{"line": 3}]
        self.assertEqual(build.evaluate_qa_gates(qa)["status"], "warn")


class MetadataTests(WorkspaceCase):
    def config(self, **values):
        md = self.root / "input.md"
        md.write_text("# Chapter\n\nText.\n", encoding="utf-8")
        return md, SimpleNamespace(book="Notes", **values)

    def test_default_badge_is_unverified_and_date_does_not_follow_clock(self):
        md, args = self.config()
        with mock.patch.object(build, "now_iso", return_value="2099-01-01"):
            metadata = resolve_build_metadata(args, md, self.root)
        self.assertEqual(metadata["badge"], "待核验")
        self.assertEqual(metadata["date"], "")
        self.assertEqual(metadata["profile"], "default")
        self.assertEqual(metadata["verification"]["status"], "not_run")

    def test_metadata_json_bom_and_cli_override(self):
        config = self.root / "meta.json"
        config.write_text(json.dumps({"author": "作者𠀀", "subject": "网络", "version": "v3", "date": "2026-12-01", "profile": "question-bank", "ocr_route": "local"}), encoding="utf-8-sig")
        md, args = self.config(meta_json=str(config), author="Override", profile="default")
        metadata = resolve_build_metadata(args, md, self.root)
        self.assertEqual([metadata[k] for k in ("author", "subject", "version", "date", "profile")], ["Override", "网络", "v3", "2026-12-01", "default"])
        self.assertEqual(metadata["badge"], "仅本地单路待复核")

    def evidence(self, md, **overrides):
        path = self.root / "verification.json"
        data = {"status": "pass", "mode": "cross-source", "independent": True, "primary_engine": "Engine A", "verifier_engine": "Engine B",
                "book": "Notes", "version": "v3", "source_md_sha256": sha256_file(md), "scope": "document", "provenance": "QA record #42", **overrides}
        path.write_text(json.dumps(data), encoding="utf-8-sig")
        return path

    def test_verified_evidence_is_required_for_earned_badge(self):
        md, args = self.config(version="v3")
        args.verification_json = str(self.evidence(md))
        self.assertEqual(resolve_build_metadata(args, md, self.root)["badge"], "已通过异源校验")
        self.evidence(md, scope="sample")
        self.assertEqual(resolve_build_metadata(args, md, self.root)["badge"], "已通过异源抽检")

    def test_bad_evidence_stale_hash_same_engine_or_version_rejected(self):
        md, args = self.config(version="v3")
        for overrides in ({"status": "warn"}, {"source_md_sha256": "0" * 64}, {"verifier_engine": "engine a"}, {"independent": False}, {"version": "v2"}, {"provenance": ""}):
            with self.subTest(overrides=overrides):
                args.verification_json = str(self.evidence(md, **overrides))
                with self.assertRaisesRegex(ValueError, "Verification evidence"):
                    resolve_build_metadata(args, md, self.root)

    def test_override_badge_requires_and_records_provenance(self):
        md, args = self.config(badge="已通过异源校验")
        with self.assertRaisesRegex(ValueError, "provenance"):
            resolve_build_metadata(args, md, self.root)
        args.badge_provenance = "Human review record 2026-12-12"
        metadata = resolve_build_metadata(args, md, self.root)
        self.assertEqual(metadata["badge"], args.badge)
        self.assertTrue(metadata["verification"]["badge_override"])
        self.assertEqual(metadata["verification"]["status"], "not_run")

    def test_invalid_metadata_is_not_silently_ignored(self):
        config = self.root / "bad.json"
        for data in ({"verison": "v3"}, {"author": 7}, {"profile": "book-specific"}):
            config.write_text(json.dumps(data), encoding="utf-8")
            md, args = self.config(meta_json=str(config))
            with self.assertRaises(ValueError):
                resolve_build_metadata(args, md, self.root)

    def run_build(self, *, clock="2026-12-12T00:00:00Z", profile="default", formats="pdf,docx,json,md"):
        project = self.root / "build"
        project.mkdir(exist_ok=True)
        md = project / "source.md"
        md.write_text("---\nprivate: should-not-render\n---\n# Chapter\n\n" + CHOICES, encoding="utf-8-sig")
        for directory in ("svg", "png"):
            (project / directory).mkdir(exist_ok=True)
        config = project / "metadata.json"
        config.write_text(json.dumps({"author": "作者𠀀", "subject": "网络", "version": "v3", "date": "2026-12-01", "profile": profile}), encoding="utf-8-sig")
        css = project / "print.css"
        css.write_text("body { font-size: 10.5pt; }", encoding="utf-8-sig")
        qa = project / "06_归档QA" / "build.json"
        argv = ["build_deliverables.py", "--md", str(md), "--svg-dir", str(project / "svg"), "--svg-png-dir", str(project / "png"),
                "--outdir", str(project / "05_最终交付"), "--book", "Notes", "--meta-json", str(config), "--print-css", str(css), "--qa-out", str(qa)]
        if formats:
            argv.extend(["--formats", formats])
        def fake_browser(command, **kwargs):
            self.assertEqual(kwargs["encoding"], "utf-8")
            self.assertEqual(kwargs["errors"], "replace")
            self.assertEqual(kwargs["env"]["PYTHONUTF8"], "1")
            target = next(arg.split("=", 1)[1] for arg in command if arg.startswith("--print-to-pdf="))
            with pymupdf.open() as pdf:
                page = pdf.new_page()
                page.insert_text((30, 30), "Chapter")
                pdf.save(target)
            return SimpleNamespace(returncode=0, stderr="诊断𠀀😀")
        with mock.patch.object(sys, "argv", argv), mock.patch.object(build, "find_browser", return_value="browser-stub"), mock.patch.object(build.subprocess, "run", side_effect=fake_browser), mock.patch.object(build, "now_iso", return_value=clock), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(build.main(), 0)
        return project, json.loads(read_utf8(qa))

    def test_unified_metadata_in_html_docx_pdf_json_and_qa(self):
        project, qa = self.run_build(profile="question-bank", formats="pdf,docx,json,md")
        html = read_utf8(project / "01_工程/byproducts/print_stage.html")
        self.assertNotIn("private:", html)
        self.assertNotIn("\ufeff", html)
        for value in ("作者𠀀", "网络", "v3", "2026-12-01", "待核验", "margin-left: 2em; text-indent: 0", 'class="choice-options"'):
            self.assertIn(value, html)
        core = Document(project / "05_最终交付/Notes.docx").core_properties
        self.assertEqual((core.author, core.subject, core.version), ("作者𠀀", "网络", "v3"))
        self.assertIn("2026-12-01", core.comments)
        with pymupdf.open(project / "05_最终交付/Notes.pdf") as pdf:
            self.assertEqual((pdf.metadata["author"], pdf.metadata["subject"]), ("作者𠀀", "网络"))
        structured = json.loads(read_utf8(project / "05_最终交付/Notes.json"))
        self.assertEqual(structured["meta"], qa["meta"])
        self.assertEqual(structured["build_binding"]["pdf_sha256"], sha256_file(project / "05_最终交付/Notes.pdf"))

    def test_same_config_display_html_stable_despite_build_clock(self):
        project, first_qa = self.run_build(clock="2026-01-01T00:00:00Z")
        html = read_utf8(project / "01_工程/byproducts/print_stage.html")
        _, second_qa = self.run_build(clock="2027-01-01T00:00:00Z")
        self.assertEqual(html, read_utf8(project / "01_工程/byproducts/print_stage.html"))
        self.assertNotEqual(first_qa["generated_at"], second_qa["generated_at"])
        self.assertEqual(first_qa["meta"], second_qa["meta"])

    def test_web_uses_bound_delivery_badge_and_rejects_optimistic_route_label(self):
        project, qa = self.run_build()
        pm = project / "01_工程/00_共享/project_manifest.json"
        pm.parent.mkdir(parents=True)
        pm.write_text(json.dumps({"book": {"basename": "Notes"}, "route": {"delivery_cross_verify_badge": "已通过异源校验"}}), encoding="utf-8-sig")
        md = project / "05_最终交付/markdown-with-picture/Notes.md"
        out = project / "07_网页与知识库准备"
        badge = lambda: json.loads(read_utf8(out / "json" / "manifest.json"))["book"]["verified_badge"]
        result = self.cli("export_web_ready.py", "--project", project, "--slug", "notes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(badge(), "待核验")
        structured_path = project / "05_最终交付/Notes.json"
        data = json.loads(read_utf8(structured_path))
        data["meta"]["badge"] = "Reviewed with provenance"
        structured_path.write_text(json.dumps(data), encoding="utf-8")
        result = self.cli("export_web_ready.py", "--project", project, "--slug", "notes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(badge(), "Reviewed with provenance")
        with md.open("a", encoding="utf-8") as stream:
            stream.write("\nChanged source\n")
        result = self.cli("export_web_ready.py", "--project", project, "--slug", "notes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(badge(), "待核验")


class WorkbenchFreshnessTests(WorkspaceCase):
    def source(self):
        project = self.root / "project"
        locked = project / "00_原始扫描件/source.pdf"
        locked.parent.mkdir(parents=True)
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((30, 30), "Current source")
            document.save(locked)
        manifest = {"book_title": "Notes", "locked_pdf_rel": "00_原始扫描件/source.pdf", "locked_pdf_sha256": sha256_file(locked)}
        (locked.parent / "source_manifest.json").write_text(json.dumps(manifest), encoding="utf-8-sig")
        return project, locked

    def bound_pdf(self, project, directory="05_最终交付"):
        pdf = project / directory / "Notes.pdf"
        pdf.parent.mkdir(exist_ok=True)
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((30, 30), "D-001")
            document.save(pdf)
        md = project / "source.md"
        md.write_text("Current text", encoding="utf-8")
        data = {"book_title": "Notes", "build_binding": make_build_binding(project, md, pdf, {"title": "Notes", "version": "v3"})}
        pdf.with_suffix(".json").write_text(json.dumps(data), encoding="utf-8-sig")
        return pdf, md

    def test_unverified_sample_and_arbitrary_first_pdf_are_rejected(self):
        project, _ = self.source()
        directory = project / "02_样页审阅"
        directory.mkdir()
        pdf = directory / "old.pdf"
        pdf.write_bytes(b"old")
        with self.assertRaisesRegex(ValueError, "Unverified"):
            workbench.detect_reflowed_pdf(project, "Notes")
        pdf.rename(directory / "Notes.pdf")
        with self.assertRaisesRegex(ValueError, "Unverified"):
            workbench.detect_reflowed_pdf(project, "Notes")

    def test_valid_bound_final_and_sample_are_accepted(self):
        project, _ = self.source()
        pdf, _ = self.bound_pdf(project, "02_样页审阅")
        self.assertEqual(workbench.detect_reflowed_pdf(project, "Notes", "v3"), pdf)
        final, _ = self.bound_pdf(project)
        self.assertEqual(workbench.detect_reflowed_pdf(project, "Notes", "v3"), final)

    def test_sample_requires_expected_version_even_with_valid_hashes(self):
        project, _ = self.source()
        self.bound_pdf(project, "02_样页审阅")
        with self.assertRaisesRegex(ValueError, "requires --version"):
            workbench.detect_reflowed_pdf(project, "Notes")

    def test_mismatched_version_or_project_rejected(self):
        project, _ = self.source()
        pdf, _ = self.bound_pdf(project)
        with self.assertRaisesRegex(ValueError, "version"):
            workbench.detect_reflowed_pdf(project, "Notes", "v4")
        with self.assertRaisesRegex(ValueError, "book binding"):
            workbench.validate_reflowed_binding(project, pdf, "Other")

    def test_changed_markdown_and_changed_pdf_rejected(self):
        project, _ = self.source()
        pdf, md = self.bound_pdf(project)
        md.write_text("Changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Markdown"):
            workbench.detect_reflowed_pdf(project, "Notes")
        md.write_text("Current text", encoding="utf-8")
        with pdf.open("ab") as stream:
            stream.write(b"changed")
        with self.assertRaisesRegex(ValueError, "PDF hash"):
            workbench.detect_reflowed_pdf(project, "Notes")

    def test_changed_locked_source_manifest_binding_rejected(self):
        project, locked = self.source()
        self.bound_pdf(project)
        with locked.open("ab") as stream:
            stream.write(b"new source")
        with self.assertRaisesRegex(ValueError, "locked source"):
            workbench.detect_reflowed_pdf(project, "Notes")

    def test_unbound_pointer_render_is_regenerated_and_bound_cache_reused(self):
        project, _ = self.source()
        pointer = project / "stale.png"
        pointer.write_bytes(b"unverified old render")
        items = [{"defect_id": "D-001", "pdf_page": 1, "pointers": {"source_image_rel": "stale.png"}}]
        pages = project / "04_原书疑点核对/pages"
        warnings = workbench.prepare_source_page_images(project, items, pages, dpi=72)
        self.assertEqual(warnings[0]["method"], "locked_pdf_render")
        image = pages / items[0]["workbench_page_image"]
        self.assertTrue(image.read_bytes().startswith(b"\x89PNG"))
        first_hash = sha256_file(image)
        self.assertEqual(workbench.prepare_source_page_images(project, items, pages, dpi=72), [])
        image.write_bytes(b"corrupt cache")
        self.assertTrue(workbench.prepare_source_page_images(project, items, pages, dpi=72))
        self.assertEqual(sha256_file(image), first_hash)

    def test_cache_dpi_and_source_changes_force_refresh(self):
        project, locked = self.source()
        items = [{"defect_id": "D-001", "pdf_page": 1}]
        pages = project / "04_原书疑点核对/pages"
        workbench.prepare_source_page_images(project, items, pages, dpi=72)
        self.assertTrue(workbench.prepare_source_page_images(project, items, pages, dpi=96))
        with locked.open("ab") as stream:
            stream.write(b"source v2")
        manifest = json.loads(read_utf8(locked.parent / "source_manifest.json"))
        manifest["locked_pdf_sha256"] = sha256_file(locked)
        (locked.parent / "source_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.assertTrue(workbench.prepare_source_page_images(project, items, pages, dpi=96))

    def test_verified_pointer_image_is_hash_checked_before_copying(self):
        project, locked = self.source()
        pointer = project / "render.png"
        with pymupdf.open(locked) as source:
            source[0].get_pixmap(dpi=48).save(pointer)
        pointers = {"source_image_rel": "render.png", "source_image_sha256": sha256_file(pointer),
                    "source_pdf_sha256": sha256_file(locked), "source_pdf_page": 1}
        items = [{"defect_id": "D-001", "pdf_page": 1, "pointers": pointers}]
        pages = project / "04_原书疑点核对/pages"
        warnings = workbench.prepare_source_page_images(project, items, pages, dpi=72)
        self.assertEqual(warnings[0]["method"], "verified_pointer")
        self.assertEqual((pages / "source_p0001.png").read_bytes(), pointer.read_bytes())
        pointer.write_bytes(b"stale changed pointer")
        warnings = workbench.prepare_source_page_images(project, items, pages, dpi=72)
        self.assertEqual(warnings[0]["method"], "locked_pdf_render")
        self.assertTrue((pages / "source_p0001.png").read_bytes().startswith(b"\x89PNG"))

    def test_source_manifest_rebinding_makes_old_sample_stale(self):
        project, locked = self.source()
        self.bound_pdf(project, "02_样页审阅")
        with locked.open("ab") as stream:
            stream.write(b"v2")
        manifest = json.loads(read_utf8(locked.parent / "source_manifest.json"))
        manifest["locked_pdf_sha256"] = sha256_file(locked)
        (locked.parent / "source_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "source PDF binding"):
            workbench.detect_reflowed_pdf(project, "Notes")

    def test_main_requires_provenance_for_explicit_unverified_pdf(self):
        project, _ = self.source()
        pdf, _ = self.bound_pdf(project)
        pdf.with_suffix(".json").unlink()
        defects = project / "defects.json"
        defects.write_text(json.dumps({"book_title": "Notes", "items": [{"defect_id": "D-001", "pdf_page": 1}]}), encoding="utf-8-sig")
        argv = ["build_defect_workbench.py", "--project", str(project), "--defects", str(defects), "--reflowed-pdf", str(pdf)]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            workbench.main()
        with mock.patch.object(sys, "argv", argv + ["--allow-unverified-reflowed"]), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            workbench.main()
        with mock.patch.object(sys, "argv", argv + ["--allow-unverified-reflowed", "--override-reason", "Manual legacy sample review"]), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(workbench.main(), 0)
        state = json.loads(read_utf8(project / "04_原书疑点核对/defects_state.json"))
        self.assertEqual(state["reflowed_verification"]["status"], "warn")
        self.assertIn("Manual legacy", state["reflowed_verification"]["override_reason"])


class EncodingTests(WorkspaceCase):
    def test_shared_reader_preserves_crlf_and_removes_bom(self):
        path = self.root / "windows.md"
        path.write_bytes(b"\xef\xbb\xbfline1\r\nline2\r\n")
        self.assertEqual(read_utf8(path), "line1\r\nline2\r\n")

    def test_frontmatter_bom_crlf_and_bom_without_frontmatter(self):
        source = "\ufeff---\r\ntitle: 私有\r\n---\r\n# 正文𠀀\r\n"
        for strip in (build.strip_yaml_frontmatter, web.strip_frontmatter):
            self.assertEqual(strip(source), "# 正文𠀀\r\n")
            self.assertEqual(strip("\ufeff# Text\n"), "# Text\n")
            self.assertEqual(strip("\ufeff---\nunterminated"), "---\nunterminated")

    def test_web_cli_strips_bom_frontmatter(self):
        md = self.root / "input" / "source.md"
        md.parent.mkdir()
        md.write_text("---\nprivate: hidden\n---\n# 正文𠀀\n\nText.\n", encoding="utf-8-sig")
        out = self.root / "web"
        result = self.cli("export_web_ready.py", "--md", md, "--slug", "notes", "--outdir", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        chapters = sorted((out / "md" / "chapters").glob("*.md"))
        self.assertTrue(chapters)
        result_text = "\n".join(read_utf8(p) for p in chapters)
        self.assertNotIn("private:", result_text)
        self.assertNotIn("\ufeff", result_text)
        self.assertIn("正文𠀀", result_text)

    def test_validator_and_audit_accept_bom_json_md_and_text(self):
        project = self.root / "project"
        project.mkdir()
        qa = project / "quality_review.json"
        qa.write_text('{"status":"pass","note":"中文𠀀😀"}', encoding="utf-8-sig")
        self.assertEqual(validate.validate_qa_summary(qa, project), [])
        md, text = project / "source.md", project / "text.txt"
        md.write_text("---\nprivate: hidden\n---\n# Chapter\n\n中文𠀀😀。", encoding="utf-8-sig")
        text.write_text("Chapter 中文𠀀😀。", encoding="utf-8-sig")
        self.assertEqual(audit.audit_deliverables(md, text=text)["status"], "pass")

    def test_pandoc_wrapper_non_gbk_input_and_utf8_stderr(self):
        warnings = []
        text = "中文𠀀😀"
        actual = build.pandoc_convert(text, to="plain", format="markdown", stage="encoding", warnings=warnings)
        self.assertIn(text, actual)
        process = mock.Mock(returncode=0)
        process.communicate.return_value = (text.encode("utf-8"), "[WARNING] 中文𠀀😀".encode("utf-8") + b"\xff")
        with mock.patch.object(build.subprocess, "Popen", return_value=process) as popen:
            result = build.pandoc_convert(text, to="plain", format="markdown", stage="encoding", warnings=warnings)
        self.assertEqual(result, text)
        self.assertIn("中文𠀀😀", warnings[0]["message"])
        self.assertIn("\ufffd", warnings[0]["message"])
        self.assertEqual(popen.call_args.kwargs["env"]["PYTHONIOENCODING"], "utf-8:replace")
        process.communicate.assert_called_once_with(text.encode("utf-8"))

    def test_powershell_com_and_pid_wrappers_explicit_utf8(self):
        docx, pdf = self.root / "文档𠀀.docx", self.root / "文档𠀀.pdf"
        def run(command, **kwargs):
            self.assertEqual(kwargs["encoding"], "utf-8")
            self.assertEqual(kwargs["errors"], "replace")
            self.assertIn("OutputEncoding", command[-1])
            self.assertEqual(kwargs["env"]["PYTHONUTF8"], "1")
            pdf.write_bytes(b"pdf")
        with mock.patch.object(build.platform, "system", return_value="Windows"), mock.patch.object(build, "_snapshot_windows_pids", return_value=set()), mock.patch.object(build, "_cleanup_new_headless_pids"), mock.patch.object(build.subprocess, "run", side_effect=run):
            self.assertTrue(build._export_docx_via_windows_com(docx, pdf, "Word.Application")[0])
        with mock.patch.object(build.platform, "system", return_value="Windows"), mock.patch.object(build.subprocess, "check_output", return_value="123\n") as output:
            self.assertEqual(build._snapshot_windows_pids(["WINWORD"]), {123})
        self.assertEqual(output.call_args.kwargs["encoding"], "utf-8")
        self.assertEqual(output.call_args.kwargs["errors"], "replace")

    def test_utf8_console_survives_gbk_parent_and_legacy_env(self):
        result = subprocess.run([sys.executable, "-B", "-c", "import _common; print('中文𠀀😀')"], cwd=SCRIPTS,
                                env={**os.environ, "PYTHONIOENCODING": "gbk", "PYTHONUTF8": "0"}, capture_output=True,
                                encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "中文𠀀😀")
        self.assertEqual(utf8_env()["PYTHONIOENCODING"], "utf-8:replace")


if __name__ == "__main__":
    unittest.main()
