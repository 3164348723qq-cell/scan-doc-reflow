"""Offline P1 regression tests. Files and subprocess temp paths stay in ROOT."""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "scan-doc-reflow" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import audit_deliverables as audit
import build_deliverables as build
import package_delivery as package
import paddleocr_client as client
import paddleocr_vl_local as local
import validate_project as validate
from _common import sha256_file
from _markdown import mechanical_math_warnings, math_environment_warnings
from _provenance import assemble_fragments, fragment_blocks, resolve_page_map
from test_p0_safeguards import WorkspaceCase, clean_qa


class TOCResolutionTests(WorkspaceCase):
    def test_h4_uses_same_heading_depth_as_structured_json(self):
        md = "# Alpha\n## Beta\n### Gamma\n#### Delta\n##### Ignored\n"
        toc, resolution = build.build_monotonic_toc(md, ["Alpha", "Beta", "Gamma", "Delta"], return_resolution=True)
        self.assertEqual([item[0] for item in toc], [1, 2, 3, 4])
        self.assertEqual([h["title"] for h in build.parse_structured_json(md, "N", {})["headings"]], [item[1] for item in toc])
        self.assertEqual(len(resolution["resolved"]), 4)

    def test_never_regresses_or_fabricates_cursor_page(self):
        toc, resolution = build.build_monotonic_toc("# Alpha\n## Beta\n## Alpha\n## Missing", ["Alpha", "Beta"], return_resolution=True)
        self.assertEqual([item[2] for item in toc], [1, 2])
        self.assertEqual([item["title"] for item in resolution["unresolved"]], ["Alpha", "Missing"])
        self.assertTrue(all("page" not in item for item in resolution["unresolved"]))

    def test_duplicate_heading_is_ambiguous_without_forward_anchor(self):
        toc, resolution = build.build_monotonic_toc("# Repeated", ["Repeated", "Repeated"], return_resolution=True)
        self.assertEqual(toc, [])
        self.assertEqual(resolution["ambiguous"][0]["candidate_pages"], [1, 2])
        qa = clean_qa()
        qa["toc_resolution"] = resolution
        self.assertEqual(build.evaluate_qa_gates(qa)["status"], "warn")

    def test_duplicate_heading_can_be_disambiguated_by_next_heading(self):
        toc, summary = build.build_monotonic_toc("# Repeat\n## Anchor\n# Repeat", ["Repeat", "Anchor", "Repeat"], return_resolution=True)
        self.assertEqual([item[2] for item in toc], [1, 2, 3])
        self.assertEqual(summary["ambiguous"], [])

    def test_same_page_occurrences_consumed_and_long_prefix_not_guessed(self):
        toc, summary = build.build_monotonic_toc("# Long title shared prefix ABC\n## Long title shared prefix XYZ\n## Unseen",
                                                ["Long title shared prefix ABC Long title shared prefix XYZ"], return_resolution=True)
        self.assertEqual([item[2] for item in toc], [1, 1])
        self.assertEqual(len(summary["unresolved"]), 1)

    def test_short_heading_is_not_resolved_inside_another_word(self):
        toc, summary = build.build_monotonic_toc("# Intro", ["Introduction"], return_resolution=True)
        self.assertEqual(toc, [])
        self.assertEqual(len(summary["unresolved"]), 1)

    def test_code_math_headings_and_empty_pdf_are_not_invented(self):
        md = "# Visible\n```md\n## Hidden\n```\n$$\n### Formula\n$$\n#### Deep"
        toc, summary = build.build_monotonic_toc(md, [], return_resolution=True)
        self.assertEqual(toc, [])
        self.assertEqual([h["title"] for h in summary["unresolved"]], ["Visible", "Deep"])


class COMSafetyTests(WorkspaceCase):
    def test_failed_snapshot_is_unknown_and_never_triggers_cleanup(self):
        with mock.patch.object(build.platform, "system", return_value="Windows"), mock.patch.object(build.subprocess, "check_output", side_effect=OSError("snapshot failed")) as call:
            self.assertIsNone(build._snapshot_windows_pids(build.OFFICE_PROCESS_NAMES))
            self.assertEqual(build._cleanup_new_headless_pids(build.OFFICE_PROCESS_NAMES, None), [])
            self.assertEqual(call.call_count, 1)

    def test_empty_snapshot_is_valid_but_malformed_output_is_unknown(self):
        with mock.patch.object(build.platform, "system", return_value="Windows"), mock.patch.object(build.subprocess, "check_output", return_value=""):
            self.assertEqual(build._snapshot_windows_pids(build.OFFICE_PROCESS_NAMES), set())
        with mock.patch.object(build.platform, "system", return_value="Windows"), mock.patch.object(build.subprocess, "check_output", return_value="access denied"):
            self.assertIsNone(build._snapshot_windows_pids(build.OFFICE_PROCESS_NAMES))

    def test_cleanup_only_delta_pids_with_name_and_headless_guard(self):
        def cleanup(command, **kwargs):
            script = command[-1]
            self.assertIn("MainWindowHandle -eq 0", script)
            self.assertIn("ProcessName -in", script)
            self.assertIn("wpscloudsvr", script)
            self.assertIn("wpsupdate", script)
            self.assertNotIn("Get-Process -Id 50 ", script)
            return "KILLED" if "Get-Process -Id 51 " in script else ""
        with mock.patch.object(build.platform, "system", return_value="Windows"), mock.patch.object(build, "_snapshot_windows_pids", return_value={50, 51, 52}), mock.patch.object(build.subprocess, "check_output", side_effect=cleanup):
            self.assertEqual(build._cleanup_new_headless_pids(build.OFFICE_PROCESS_NAMES, {50}), [51])

    def test_cleanup_after_every_com_exit_and_borrowed_instance_guards(self):
        output = self.root / "render.pdf"
        output.write_bytes(b"pdf")
        for error in (None, RuntimeError("export failed"), subprocess.TimeoutExpired("powershell", 1)):
            with self.subTest(error=error), mock.patch.object(build, "_snapshot_windows_pids", return_value={700}), mock.patch.object(build, "_cleanup_new_headless_pids", return_value=[]) as cleanup:
                def fake_run(command, **kwargs):
                    script = command[-1]
                    self.assertIn("$appPid -notin $before", script)
                    self.assertIn("if ($owned) {\n    $app.Visible = $false", script)
                    self.assertIn("if ($owned) { try { $app.Quit", script)
                    self.assertIn("} finally {\n    if ($null -ne $doc)", script)
                    self.assertIn("already open in an existing Office session", script)
                    self.assertEqual(kwargs["env"]["SDR_BEFORE_PIDS"], "[700]")
                    if error:
                        raise error
                    return SimpleNamespace(returncode=0)
                with mock.patch.object(build.subprocess, "run", side_effect=fake_run):
                    ok, note = build._export_docx_via_windows_com(self.root / "input.docx", output, "KWps.Application", 1)
                self.assertEqual(ok, error is None)
                cleanup.assert_called_once_with(build.OFFICE_PROCESS_NAMES, {700})

    def test_unknown_ownership_does_not_enable_owned_com_actions(self):
        with mock.patch.object(build, "_snapshot_windows_pids", return_value=None), mock.patch.object(build, "_cleanup_new_headless_pids") as cleanup, mock.patch.object(build.subprocess, "run") as run:
            build._export_docx_via_windows_com(self.root / "in.docx", self.root / "out.pdf", "Word.Application")
            self.assertEqual(run.call_args.kwargs["env"]["SDR_SNAPSHOT_OK"], "0")
            cleanup.assert_called_once_with(build.OFFICE_PROCESS_NAMES, None)


class MathAndPandocTests(WorkspaceCase):
    def test_nested_stack_detects_name_mismatch_even_with_equal_counts(self):
        issues = math_environment_warnings(r"$\begin{array}\begin{matrix}x\end{array}\end{matrix}$")
        self.assertEqual(len(issues), 2)
        self.assertTrue(all(v["issue"] == "mismatched_latex_environment" for v in issues))
        self.assertTrue(any("mismatched_latex_environment" in i for i in local.check_mechanical_anomalies(r"Long formula $\begin{array}x\end{matrix}$ end.", "stop")))

    def test_stack_unclosed_extra_and_correct_nested_environments(self):
        self.assertEqual(math_environment_warnings(r"$\begin{aligned}\begin{matrix}x\end{matrix}\end{aligned}$"), [])
        names = {v["issue"] for v in math_environment_warnings(r"\end{matrix} \begin{array}")}
        self.assertEqual(names, {"extra_latex_end", "unclosed_latex_environment"})

    def test_delimiters_symbols_and_unpaired_dollar_detected(self):
        names = {v["issue"] for v in mechanical_math_warnings("$x$2 and $+$ plus unfinished $ tail")}
        self.assertTrue({"inline_math_close_before_digit", "isolated_math_symbol", "unpaired_math_dollar"}.issubset(names))

    def test_code_and_escaped_currency_do_not_trigger_math_checks(self):
        text = '```tex\n\\begin{array} $+$ $x$2\n```\n`\\end{matrix}` price \\$10'
        self.assertEqual(mechanical_math_warnings(text), [])

    def test_real_pandoc_warning_is_captured_structurally(self):
        warnings = []
        build.pandoc_convert("Text.\n\n[^unused]: Unused note.", to="html5", format="markdown", stage="html_mathml", warnings=warnings)
        self.assertTrue(warnings)
        self.assertEqual(warnings[0]["stage"], "html_mathml")
        self.assertEqual(warnings[0]["severity"], "warning")
        qa = clean_qa()
        qa["pandoc_warnings"] = warnings
        self.assertEqual(build.evaluate_qa_gates(qa)["status"], "warn")

    def test_real_docx_reader_warning_is_retained(self):
        qa = build.convert_markdown_to_docx("Text.\n\n[^unused]: Unused note.", self.root / "warn.docx")
        self.assertTrue(qa["pandoc_warnings"])
        self.assertEqual(qa["pandoc_warnings"][0]["stage"], "docx_markdown_ast")

    def test_conversion_error_persists_failure_qa(self):
        diagnostic = {"stage": "html_mathml", "severity": "error", "message": "bad math", "returncode": 65}
        qa = self.root / "qa.json"
        argv = ["builder", "--md", str(self.root / "in.md"), "--svg-dir", str(self.root), "--svg-png-dir", str(self.root),
                "--outdir", str(self.root / "delivery"), "--book", "Notes", "--qa-out", str(qa)]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(build, "_run_build", side_effect=build.PandocConversionError([diagnostic])), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(build.main(), 1)
        data = json.loads(qa.read_text(encoding="utf-8"))
        self.assertEqual(data["status"], "fail")
        self.assertEqual(data["pandoc_warnings"], [diagnostic])

    def test_nonzero_pandoc_returncode_raises_with_stderr(self):
        process = mock.Mock(returncode=43)
        process.communicate.return_value = (b"", b"conversion broke")
        warnings = []
        with mock.patch.object(build.subprocess, "Popen", return_value=process), self.assertRaises(build.PandocConversionError):
            build.pandoc_convert("body", to="html", format="markdown", stage="html", warnings=warnings)
        self.assertEqual(warnings[0]["returncode"], 43)
        self.assertEqual(warnings[0]["severity"], "error")

    def test_failed_math_conversion_warning_blocks_qa(self):
        warnings = []
        build.pandoc_convert(r"$\unknowncommand{x}$", to="html5", format="markdown", extra_args=["--mathml"], stage="html_mathml", warnings=warnings)
        qa = clean_qa()
        qa["pandoc_warnings"] = warnings
        self.assertEqual(warnings[0]["impact"], "conversion_loss")
        self.assertEqual(build.evaluate_qa_gates(qa)["status"], "fail")


class SHAAndPackagingTests(WorkspaceCase):
    def sums(self, entries):
        sums = self.root / "SHA256SUMS.txt"
        sums.write_text("".join(f"{digest}  {name}\n" for digest, name in entries), encoding="utf-8")
        return sums

    def test_empty_and_duplicate_manifests_are_rejected(self):
        self.assertTrue(validate.verify_sha256sums(self.sums([])))
        file = self.root / "a.txt"
        file.write_text("a", encoding="utf-8")
        self.assertTrue(any("Duplicate" in e for e in validate.verify_sha256sums(self.sums([(sha256_file(file), "a.txt"), (sha256_file(file), "./a.txt")]))))

    def test_traversal_and_cross_platform_absolute_paths_are_rejected(self):
        for name in ("../outside", "sub/../a.txt", "..\\outside", "/etc/file", "C:/secret", "C:\\secret", "\\\\server\\file", "a:stream"):
            with self.subTest(name=name):
                self.assertTrue(any("Unsafe" in e for e in validate.verify_sha256sums(self.sums([("a" * 64, name)]))))

    def test_bad_hash_self_reference_and_missing_file_are_rejected(self):
        self.assertTrue(any("Malformed" in e for e in validate.verify_sha256sums(self.sums([("bad", "a")]))))
        self.assertTrue(any("self-referencing" in e for e in validate.verify_sha256sums(self.sums([("a" * 64, "SHA256SUMS.txt")]))))
        self.assertTrue(any("Missing hashed" in e for e in validate.verify_sha256sums(self.sums([("a" * 64, "missing")]))))

    def test_full_coverage_includes_manifest_nested_files_and_assets(self):
        file = self.root / "a.txt"
        file.write_text("a", encoding="utf-8")
        (self.root / "delivery_manifest.json").write_text("{}", encoding="utf-8")
        nested = self.root / "image" / "fig.svg"
        nested.parent.mkdir()
        nested.write_text("image", encoding="utf-8")
        sums = self.sums([(sha256_file(file), "a.txt")])
        errors = validate.verify_sha256sums(sums)
        self.assertTrue(any("delivery_manifest.json" in e for e in errors))
        self.assertTrue(any("image/fig.svg" in e for e in errors))
        sums = self.sums([(sha256_file(p), p.relative_to(self.root).as_posix()) for p in (file, nested, self.root / "delivery_manifest.json")])
        self.assertEqual(validate.verify_sha256sums(sums), [])
        nested.write_text("tamper", encoding="utf-8")
        self.assertTrue(any("mismatch" in e for e in validate.verify_sha256sums(sums)))

    def package_fixture(self):
        project = self.root / "project"
        delivery = project / "05_最终交付"
        md = delivery / "markdown-with-picture" / "Notes.md"
        md.parent.mkdir(parents=True)
        md.write_text("# Notes\n\nComplete measured content.", encoding="utf-8")
        build.convert_markdown_to_docx(md.read_text(encoding="utf-8"), delivery / "Notes.docx")
        (delivery / "Notes.pdf").write_bytes(b"fixture: not a measured PDF")
        (delivery / "Notes.json").write_text("{}", encoding="utf-8")
        archive = project / "06_归档QA"
        archive.mkdir()
        qa_path = archive / "build.json"
        qa = clean_qa()
        qa.update(source_md_sha256=sha256_file(md), binding_base="qa_file_parent", generated_at="2026-12-12T00:00:00+00:00",
                  source_md=build.artifact_metadata(md, archive),
                  artifacts={key: build.artifact_metadata(path, archive) for key, path in {
                      "markdown": md, "pdf": delivery / "Notes.pdf", "docx": delivery / "Notes.docx", "json": delivery / "Notes.json"}.items()},
                  stage_timings={"build": {"status": "pass", "elapsed_sec": 1.234}})
        with contextlib.redirect_stdout(io.StringIO()):
            build.write_qa_summary(qa, qa_path)
        return project, delivery, archive, qa_path, md

    def test_packaging_writes_measured_hashes_and_explicit_unrun_stages(self):
        project, delivery, archive, qa_path, md = self.package_fixture()
        manifest = package.package_delivery(project, book="Notes", build_qa=qa_path)
        self.assertEqual(manifest["status"], "degraded")
        self.assertEqual(validate.verify_sha256sums(delivery / "SHA256SUMS.txt"), [])
        self.assertIn("delivery_manifest.json", (delivery / "SHA256SUMS.txt").read_text(encoding="utf-8"))
        for filename, status in (("quality_review", "not_run"), ("source_defects", "unknown"), ("ocr_telemetry_summary", "not_run")):
            data = json.loads((archive / f"{filename}.json").read_text(encoding="utf-8"))
            self.assertEqual(data["status"], status)
        timings = json.loads((archive / "stage_timings.json").read_text(encoding="utf-8"))
        self.assertEqual(timings["stages"]["build"]["elapsed_sec"], 1.234)
        metrics = json.loads((archive / "artifact_metrics.json").read_text(encoding="utf-8"))
        for record in metrics["files"]:
            self.assertEqual(record["bytes"], (delivery / record["path"]).stat().st_size)
            self.assertEqual(record["sha256"], sha256_file(delivery / record["path"]))

    def test_absent_build_qa_is_never_claimed_pass(self):
        project, delivery, archive, qa_path, md = self.package_fixture()
        manifest = package.package_delivery(project, book="Notes")
        self.assertEqual(manifest["status"], "degraded")
        self.assertEqual(json.loads((archive / "format_qa_matrix.json").read_text(encoding="utf-8"))["status"], "not_run")
        self.assertTrue(validate.validate_qa_summary(archive / "format_qa_matrix.json", project))

    def test_stale_build_is_archived_as_failure(self):
        project, delivery, archive, qa_path, md = self.package_fixture()
        md.write_text("changed", encoding="utf-8")
        result = package.package_delivery(project, book="Notes", build_qa=qa_path)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(json.loads((archive / "gate_audit.json").read_text(encoding="utf-8"))["status"], "fail")

    def test_measured_audit_can_be_packaged_and_is_bound(self):
        project, delivery, archive, qa_path, md = self.package_fixture()
        audit_path = archive / "content_audit.json"
        data = audit.audit_deliverables(md, docx=delivery / "Notes.docx", binding_base=archive)
        self.assertEqual(data["status"], "pass", data)
        audit_path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(package.package_delivery(project, book="Notes", build_qa=qa_path, audit_json=audit_path)["status"], "pass")
        (delivery / "Notes.docx").write_bytes(b"changed")
        self.assertEqual(package.package_delivery(project, book="Notes", build_qa=qa_path, audit_json=audit_path)["status"], "fail")

    def test_manifest_and_archive_bindings_reject_changed_evidence(self):
        project, delivery, archive, qa_path, md = self.package_fixture()
        package.package_delivery(project, book="Notes", build_qa=qa_path)
        self.assertEqual(validate.validate_delivery_manifest(delivery / "delivery_manifest.json", project), [])
        (archive / "gate_audit.json").write_text('{"status":"pass","changed":true}', encoding="utf-8")
        self.assertTrue(any("Stale" in e for e in validate.validate_delivery_manifest(delivery / "delivery_manifest.json", project)))
        self.assertTrue(any("Stale" in e for e in validate.validate_qa_summary(archive / "audit_index.json", project)))

    def test_existing_source_defect_and_ocr_records_survive_repackaging(self):
        project, delivery, archive, qa_path, md = self.package_fixture()
        defects = {"status": "warn", "records": [{"status": "open", "description": "Source defect"}]}
        telemetry = {"status": "pass", "pages_processed": 2, "elapsed_sec": 9.2}
        (archive / "source_defects.json").write_text(json.dumps(defects), encoding="utf-8")
        (archive / "ocr_telemetry_summary.json").write_text(json.dumps(telemetry), encoding="utf-8")
        package.package_delivery(project, book="Notes", build_qa=qa_path)
        self.assertEqual(json.loads((archive / "source_defects.json").read_text(encoding="utf-8")), defects)
        self.assertEqual(json.loads((archive / "ocr_telemetry_summary.json").read_text(encoding="utf-8")), telemetry)


class ProvenanceTests(WorkspaceCase):
    def test_offsets_noncontiguous_maps_and_printed_pages(self):
        self.assertEqual([p["source_pdf_page"] for p in resolve_page_map(2, start_page=41)], [41, 42])
        mapping = resolve_page_map(2, page_map={"1": 6, "2": {"source_pdf_page": 19, "printed_page": "xii"}}, part_id="part-b")
        self.assertEqual([p["source_pdf_page"] for p in mapping], [6, 19])
        self.assertEqual(mapping[1]["printed_page"], "xii")
        self.assertEqual(mapping[0]["part_id"], "part-b")

    def test_invalid_missing_duplicate_and_absolute_zero_maps_rejected(self):
        for mapping in ([1], [1, 1], [0, 2], [True, 2], {"1": 2}, [1, {"local_page": 4, "source_pdf_page": 3}]):
            with self.subTest(mapping=mapping), self.assertRaises(ValueError):
                resolve_page_map(2, page_map=mapping)

    def test_download_marker_uses_source_page_and_writes_block_provenance(self):
        record = {"result": {"layoutParsingResults": [{"markdown": {"text": "# Head\n\nFirst body."}}, {"markdown": {"text": "Second body."}}]}}
        response = SimpleNamespace(text=json.dumps(record), content=json.dumps(record).encode())
        with mock.patch.object(client, "get_with_retry", return_value=response):
            result = client.download_results({"data": {"resultUrl": {"jsonUrl": "https://invalid.test/result"}}}, self.root, page_map=[8, 22], part_id="part-c")
        text = (self.root / "document.md").read_text(encoding="utf-8")
        self.assertIn("<!-- page:8 -->", text)
        self.assertIn("<!-- page:22 -->", text)
        self.assertNotIn("<!-- page:1 -->", text)
        provenance = json.loads((self.root / "provenance.json").read_text(encoding="utf-8"))
        self.assertEqual(result["page_mapping"], provenance["pages"])
        for block in provenance["blocks"]:
            self.assertTrue({"part_id", "local_page", "source_pdf_page", "printed_page", "block_id", "reading_order"}.issubset(block))

    def test_reverse_merge_request_still_uses_earlier_source_ref_as_head(self):
        first = fragment_blocks("First half", resolve_page_map(1, start_page=10, part_id="a")[0])[0]
        second = fragment_blocks("second half", resolve_page_map(1, start_page=11, part_id="b")[0])[0]
        result = assemble_fragments([second, first], [(second["block_id"], first["block_id"])])
        self.assertEqual(result["blocks"][0]["text"], "First half\nsecond half")
        self.assertEqual([r["source_pdf_page"] for r in result["blocks"][0]["source_ref"]], [10, 11])
        self.assertEqual(first["text"], "First half")

    def test_same_page_reading_order_wins_over_input_and_id_order(self):
        blocks = fragment_blocks("Earlier\n\nLater", resolve_page_map(1)[0])
        result = assemble_fragments(list(reversed(blocks)), [(blocks[1]["block_id"], blocks[0]["block_id"])])
        self.assertEqual(result["blocks"][0]["text"], "Earlier\nLater")

    def test_heading_answer_code_and_intervening_blocks_preserved(self):
        for boundary in ("# Heading", "Answer: A", "```py\nprint(1)\n```", "答案：A"):
            with self.subTest(boundary=boundary):
                blocks = fragment_blocks("Head\n\n" + boundary, resolve_page_map(1)[0])
                result = assemble_fragments(blocks, [(blocks[0]["block_id"], blocks[1]["block_id"])])
                self.assertEqual(len(result["blocks"]), 2)
                self.assertEqual(result["rejected"][0]["reason"], "protected_boundary")
        blocks = fragment_blocks("Head\n\n# Boundary\n\nTail", resolve_page_map(1)[0])
        result = assemble_fragments(blocks, [(blocks[0]["block_id"], blocks[2]["block_id"])])
        self.assertEqual(len(result["blocks"]), 3)
        self.assertEqual(result["rejected"][0]["reason"], "intervening_block")

    def test_no_automatic_merge_or_sentence_splitting_or_blank_deletion(self):
        text = "Line one.\nSentence two. (N) ___\n\nRepeated\n\nRepeated"
        blocks = fragment_blocks(text, resolve_page_map(1)[0])
        self.assertIn("Sentence two. (N) ___", blocks[0]["text"])
        self.assertEqual(len(assemble_fragments(blocks)["blocks"]), 3)

    def test_page_range_offsets_are_saved_for_resume(self):
        source = self.root / "part.pdf"
        source.write_bytes(b"upload fixture")
        response = SimpleNamespace(status_code=200, json=lambda: {"data": {"jobId": "offline-job"}})
        with mock.patch.object(client.requests, "post", return_value=response), mock.patch.object(client, "poll_job", return_value={}) as poll, contextlib.redirect_stdout(io.StringIO()):
            client.cmd_parse("not-a-token", source, self.root / "job", "model", "1,3-4", start_page=20, part_id="part-b")
        self.assertEqual(poll.call_args.kwargs["page_map"], [20, 22, 23])
        saved = json.loads((self.root / "job" / "job_submit.json").read_text(encoding="utf-8"))["page_mapping_request"]
        with mock.patch.object(sys, "argv", ["client", "resume", "offline-job", "--outdir", str(self.root / "job")]), mock.patch.object(client, "load_token", return_value="not-a-token"), mock.patch.object(client, "poll_job", return_value={}) as resumed, contextlib.redirect_stdout(io.StringIO()):
            client.main()
        self.assertEqual(resumed.call_args.kwargs, saved)


class ContentAuditTests(WorkspaceCase):
    def docx(self, markdown):
        path = self.root / "audit.docx"
        build.convert_markdown_to_docx(markdown, path)
        return path

    def rewrite_zip(self, path, part, transform):
        with zipfile.ZipFile(path) as source:
            files = {name: source.read(name) for name in source.namelist()}
        files[part] = transform(files[part].decode("utf-8")).encode("utf-8")
        with zipfile.ZipFile(path, "w") as target:
            for name, data in files.items():
                target.writestr(name, data)

    def test_sequential_prose_detects_dropped_paragraph_phrase_and_reorder(self):
        source = "Opening paragraph retains all facts.\n\nA second paragraph has a vital missing phrase.\n\nFinal paragraph."
        self.assertEqual(audit.audit_text_coverage(source, source)["status"], "pass")
        for target in (source.replace("A second paragraph has a vital missing phrase.\n\n", ""), source.replace("vital missing phrase", ""),
                       "Final paragraph.\n\n" + source.split("\n\nFinal")[0]):
            with self.subTest(target=target):
                self.assertEqual(audit.audit_text_coverage(source, target)["status"], "fail")

    def test_math_footnote_and_page_noise_do_not_hide_dropped_prose(self):
        source = "Before $\\frac{a}{b}$ after formula.\n\nA complete paragraph[^1].\n\n[^1]: Footnote body."
        target = "Before a b after formula.\n1\nA complete paragraph.\nFootnote body."
        self.assertEqual(audit.audit_text_coverage(source, target)["status"], "pass")
        self.assertEqual(audit.audit_text_coverage(source, target.replace("complete", ""))["status"], "fail")

    def test_footnotes_can_move_with_pagination_but_missing_note_is_reported(self):
        source = "First paragraph[^a].\n\nSecond paragraph[^b].\n\n[^a]: First footnote body.\n\n[^b]: Second footnote body."
        target = "First paragraph. First footnote body.\nSecond paragraph. Second footnote body."
        self.assertEqual(audit.audit_text_coverage(source, target)["status"], "pass")
        self.assertEqual(audit.audit_text_coverage(source, target.replace("First footnote body.", ""))["status"], "fail")

    def test_real_docx_formula_table_cells_and_spans_pass(self):
        source = '# Heading\n\nBefore $x_1$ after.\n\n<table><tr><th colspan="2">Header</th></tr><tr><td rowspan="2">$x_1$</td><td>$\\frac{a}{b}$</td></tr><tr><td>Tail</td></tr></table>\n\nFinal prose.'
        path = self.docx(source)
        stream, actual = audit.docx_streams(path)
        expected = audit.markdown_content(source)[1]
        self.assertEqual(audit.audit_table_cells(expected, actual)["status"], "pass", (expected, actual))
        self.assertEqual(audit.audit_text_coverage(source, stream)["status"], "pass")

    def test_deleted_cell_and_formula_cell_detected(self):
        expected = [[["Name", "Value"], ["Alpha", r"$\frac{a}{b}$"]]]
        self.assertEqual(audit.audit_table_cells(expected, [[["Name", "Value"], ["Alpha", "ab"]]])["status"], "pass")
        for actual in ([[["Name", "Value"], ["Alpha", ""]]], [[["Name", "Value"], ["", "ab"]]], []):
            with self.subTest(actual=actual):
                self.assertEqual(audit.audit_table_cells(expected, actual)["status"], "fail")

    def test_literal_placeholders_in_html_cells_are_not_stripped(self):
        source = '<table><tr><th>Header</th></tr><tr><td>Literal <CRLF> and <协议></td></tr></table>'
        expected = audit.markdown_content(source)[1]
        actual = audit.docx_streams(self.docx(source))[1]
        self.assertEqual(audit.audit_table_cells(expected, actual)["status"], "pass", (expected, actual))

    def test_pipe_table_formula_is_not_mistaken_for_missing_prose(self):
        source = "# H\n\nBefore.\n\n| Name | Formula |\n| --- | --- |\n| A | $x_1$ |\n\nAfter."
        units, tables = audit.markdown_content(source)
        self.assertEqual(tables, [[["Name", "Formula"], ["A", "$x_1$"]]])
        path = self.docx(source)
        text, actual = audit.docx_streams(path)
        self.assertEqual(audit.audit_text_coverage(units, text)["status"], "pass", units)
        self.assertEqual(audit.audit_table_cells(tables, actual)["status"], "pass")

    def test_nary_and_radical_formula_cells_pass_real_docx(self):
        source = r"| Sum | Root | Greek |" + "\n| --- | --- | --- |\n" + r"| $\sum_{i=1}^{n}x_i$ | $\sqrt{x}$ | $\alpha + \beta$ |"
        path = self.docx(source)
        expected, actual = audit.markdown_content(source)[1], audit.docx_streams(path)[1]
        self.assertEqual(audit.audit_table_cells(expected, actual)["status"], "pass", (expected, actual))

    def test_mixed_pipe_and_html_tables_retain_source_order(self):
        source = '| First |\n| --- |\n| pipe cell |\n\n<table><tr><td>second HTML cell</td></tr></table>'
        expected, actual = audit.markdown_content(source)[1], audit.docx_streams(self.docx(source))[1]
        self.assertEqual(expected[0][0][0], "First")
        self.assertEqual(audit.audit_table_cells(expected, actual)["status"], "pass", (expected, actual))

    def test_question_sequence_stem_option_and_answer_deletions(self):
        source = "# Questions\n1. First stem\nA. alpha\nB. beta\nAnswer: A\n2. Second stem\nA. one\nB. two\nAnswer: B\n3. Third stem\n"
        self.assertEqual(audit.audit_structure(source, source)["status"], "pass")
        for target in (source.replace("2. Second stem\nA. one\nB. two\nAnswer: B\n", ""), source.replace("B. beta\n", ""),
                       source.replace("Answer: A\n", ""), source.replace("1. First stem", "1.")):
            with self.subTest(target=target):
                self.assertEqual(audit.audit_structure(source, target)["status"], "fail")

    def test_structure_opt_in_and_ordinary_prose_not_forced_into_exercise(self):
        source = "# Notes\n\nItem 10. ordinary prose."
        md = self.root / "Notes.md"
        md.write_text(source, encoding="utf-8")
        report = audit.audit_deliverables(md, docx=self.docx(source))
        self.assertEqual(report["status"], "pass", report)
        self.assertEqual(report["checks"]["structure"]["status"], "not_run")

    def test_docx_package_valid_and_undefined_style_detected(self):
        path = self.docx("# Notes\n\nContent.")
        self.assertEqual(audit.audit_docx_package(path)["status"], "pass")
        self.rewrite_zip(path, "word/document.xml", lambda value: value.replace('w:val="Heading1"', 'w:val="MissingStyle"'))
        self.assertTrue(any("Undefined style" in e for e in audit.audit_docx_package(path)["errors"]))

    def test_docx_dangling_relationship_and_missing_footnote_detected(self):
        path = self.docx("[Link](https://example.org).\n\nText[^n].\n\n[^n]: Footnote body.")
        self.assertEqual(audit.audit_docx_package(path)["status"], "pass")
        self.rewrite_zip(path, "word/document.xml", lambda value: value.replace('w:footnoteReference w:id="20"', 'w:footnoteReference w:id="999"').replace('w:footnoteReference w:id="1"', 'w:footnoteReference w:id="999"'))
        # Pandoc's footnote IDs vary by version; mutate every positive reference.
        import re
        self.rewrite_zip(path, "word/document.xml", lambda value: re.sub(r'(<w:footnoteReference[^>]*w:id=")\d+', r'\g<1>999', value))
        self.assertTrue(any("Missing footnote" in e for e in audit.audit_docx_package(path)["errors"]))
        self.rewrite_zip(path, "word/_rels/document.xml.rels", lambda value: value.replace('Target="styles.xml"', 'Target="missing.xml"'))
        self.assertTrue(any("Dangling relationship" in e for e in audit.audit_docx_package(path)["errors"]))

    def test_audit_cli_failure_is_written_and_exits_nonzero(self):
        md, target, out = self.root / "source.md", self.root / "target.txt", self.root / "audit.json"
        md.write_text("A paragraph with important meaning.", encoding="utf-8")
        target.write_text("A paragraph.", encoding="utf-8")
        result = self.cli("audit_deliverables.py", "--md", md, "--text", target, "--out", out)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["status"], "fail")

    def test_docx_content_deletion_detected_end_to_end(self):
        md = self.root / "source.md"
        md.write_text("# Notes\n\nDo not drop this entire paragraph.\n\nRetained paragraph.", encoding="utf-8")
        path = self.docx(md.read_text(encoding="utf-8"))
        self.assertEqual(audit.audit_deliverables(md, docx=path)["status"], "pass")
        self.rewrite_zip(path, "word/document.xml", lambda value: value.replace("Do not drop this entire paragraph.", ""))
        self.assertEqual(audit.audit_deliverables(md, docx=path)["status"], "fail")

    def test_real_pdf_text_audit_detects_deleted_phrase(self):
        import pymupdf
        md, pdf = self.root / "source.md", self.root / "stream.pdf"
        md.write_text("# Notes\n\nEvery important phrase remains in sequence.", encoding="utf-8")
        def write_pdf(text):
            with pymupdf.open() as document:
                page = document.new_page()
                page.insert_text((30, 30), text)
                document.save(pdf)
        write_pdf("Notes\nEvery important phrase remains in sequence.")
        self.assertEqual(audit.audit_deliverables(md, pdf=pdf)["status"], "pass")
        write_pdf("Notes\nEvery phrase remains in sequence.")
        self.assertEqual(audit.audit_deliverables(md, pdf=pdf)["status"], "fail")

    def test_empty_answer_and_option_sequence_are_structural_failures(self):
        source = "1. Stem\nA. One\nB. Two\nAnswer: B\n"
        self.assertEqual(audit.audit_structure(source, source.replace("Answer: B", "Answer:"))["status"], "fail")
        self.assertEqual(audit.audit_structure(source, source.replace("B. Two", "C. Two"))["status"], "fail")

    def test_numbering_resets_follow_reference_sections_in_docx_and_pdf_text(self):
        source = "# First\n\n1. One\n\n2. Two\n\n# Second\n\n1. Again\n\n2. Last\n"
        stream = audit.docx_streams(self.docx(source))[0]
        self.assertEqual(audit.audit_structure(source, stream)["status"], "pass", stream)
        self.assertEqual(audit.audit_structure(source, source.replace("# ", ""))["status"], "pass")


if __name__ == "__main__":
    unittest.main()
