"""Offline P0 regression tests. All temporary/build files stay in this repository."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "scan-doc-reflow" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import pypandoc
import pymupdf
import build_deliverables as build
import export_web_ready as web
import local_verify_ocr as verify
import validate_project as validate
from _markdown import PANDOC_MARKDOWN_READER, markdown_images

NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
      "m": "http://schemas.openxmlformats.org/officeDocument/2006/math"}
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10"><circle cx="5" cy="5" r="3"/></svg>'


class WorkspaceCase(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="p0-test-", dir=ROOT)
        self.root = Path(self.workspace.name)
        self.temp_patch = mock.patch.object(tempfile, "tempdir", str(self.root))
        self.env_patch = mock.patch.dict(os.environ, {
            "TEMP": str(self.root), "TMP": str(self.root), "TMPDIR": str(self.root),
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8",
        })
        self.temp_patch.start()
        self.env_patch.start()
        self.addCleanup(self.workspace.cleanup)
        self.addCleanup(self.temp_patch.stop)
        self.addCleanup(self.env_patch.stop)

    def cli(self, script, *args):
        return subprocess.run([sys.executable, "-B", str(SCRIPTS / script), *map(str, args)],
                              cwd=ROOT, capture_output=True, text=True, encoding="utf-8")

    def project_source(self, text=None):
        project = self.root / "project"
        md = project / "05_最终交付" / "markdown-with-picture" / "Notes.md"
        (md.parent / "image").mkdir(parents=True)
        (md.parent / "image" / "fig.svg").write_text(SVG, encoding="utf-8")
        md.write_text(text or '# Chapter\n\nLiteral <CRLF>.\n\n![figure](image/fig.svg)\n', encoding="utf-8")
        return project, md

    def docx_xml(self, md):
        path = self.root / "result.docx"
        qa = build.convert_markdown_to_docx(md, path)
        with zipfile.ZipFile(path) as archive:
            return ET.fromstring(archive.read("word/document.xml")), qa


class MathProtectionTests(WorkspaceCase):
    def test_multiline_math_and_code_are_byte_preserved(self):
        protected = (
            '$$\r\nx_{___} + y_{＿＿＿} + \\$\r\n$$\r\n'
            '````text\r\n```\r\n> [!note] literal\r\n___ <CRLF>\r\n~~~~\r\n````\r\n'
            '~~~,lang\r\n___\r\n~~~\r\n'
            '``inline ` ___ <CRLF>`` and `___` and $z_{___}$ and \\$\r\n'
        )
        for protector in (build.protect_fill_blanks_for_html, build.protect_fill_blanks_for_docx):
            with self.subTest(protector=protector.__name__):
                self.assertEqual(protector(protected), protected)
                self.assertNotEqual(protector('Fill ___ here\n' + protected), 'Fill ___ here\n' + protected)
                self.assertTrue(protector('Fill ___ here\n' + protected).endswith(protected))

    def test_escaped_dollars_do_not_start_math(self):
        text = r'Price \$5; blank ___; `\$ ___`; $x_{___}$'
        fixed = build.protect_fill_blanks_for_html(text)
        self.assertIn(r'\$5', fixed)
        self.assertIn('class="fill-blank"', fixed)
        self.assertIn(r'`\$ ___`', fixed)
        self.assertIn('$x_{___}$', fixed)
        self.assertEqual(build.scan_katex_math_boundaries(r'Price \$ 5, code `$ x $`'), [])

    def test_unclosed_display_math_is_protected_and_reported(self):
        text = '$$\nx_{___}\n> [!note] formula text\n'
        self.assertEqual(build.protect_fill_blanks_for_html(text), text)
        self.assertEqual(build.preprocess_callouts(text, 'html'), text)
        self.assertTrue(any(w['issue'] == 'unclosed_display_math' for w in build.scan_katex_math_boundaries(text)))

    def test_callout_conversion_ignores_code_and_math(self):
        protected = '```md\n> [!note] literal\n```\n\n$$\n> [!note] literal\n$$\n'
        for target in ('html', 'docx'):
            self.assertEqual(build.preprocess_callouts(protected, target), protected)
            converted = build.preprocess_callouts(protected + '\n> [!note] Real\n> Body\n', target)
            self.assertTrue(converted.startswith(protected))
            self.assertIn('【说明】', converted)
            crlf = protected.replace('\n', '\r\n')
            self.assertEqual(build.preprocess_callouts(crlf, target), crlf)
            self.assertTrue(build.preprocess_callouts(crlf + '\r\n> [!note] Real\r\n> Body\r\n', target).startswith(crlf))

    def test_web_normalization_never_rewrites_math_or_code(self):
        protected = '````md\n```\n〔原书 p.1〕\n$ x $\n````\n\n$$\n# not a chapter\n$ x $ + x_{___}\n$$\n'
        fixed, warnings = web.normalize_markdown_for_web(protected + '\n〔原书 p.2〕\n')
        self.assertTrue(fixed.startswith(protected))
        self.assertIn('<!-- page:2 -->', fixed)
        self.assertNotIn('<!-- page:1 -->', fixed)
        self.assertEqual(warnings, [])
        self.assertEqual(web.normalize_markdown_for_web(fixed)[0], fixed)
        self.assertEqual(len(web.slice_chapters('# Chapter\n' + protected)), 1)

    def test_math_boundary_checks_ignore_code_and_detect_close_before_digit(self):
        text = '`$ x $`\n```\n$$bad$$\n```\n\n$x$2\n\n$ x $\n'
        issues = {w['issue'] for w in build.scan_katex_math_boundaries(text)}
        self.assertEqual(issues, {'inline_math_close_before_digit', 'inline_math_edge_space'})

    def test_heading_splitters_ignore_display_math_and_keep_inline_math_titles(self):
        text = '# $x_1$\n\n$$\n# formula text\n## more formula\n$$\n\n````\n```\n# code\n````\n'
        chapters = web.slice_chapters(text)
        self.assertEqual(len(chapters), 1)
        self.assertEqual(chapters[0]['title'], '$x_1$')
        structured = build.parse_structured_json(text, 'Notes', {})
        self.assertEqual([h['title'] for h in structured['headings']], ['$x_1$'])
        self.assertEqual(len(build.build_monotonic_toc(text, ['$x_1$ formula text'])), 1)


class LiteralAndTableTests(WorkspaceCase):
    def test_real_pandoc_preserves_literal_angle_text_and_emails(self):
        source = ('Literal <CRLF> and <协议> and <user@example.org> and <a@example.org>.\n\n'
                  '<span class="intentional">HTML content</span> and [email](mailto:other@example.org).\n\n'
                  '[<LINK-TOKEN>](https://example.org) and ![<ALT-TOKEN>](image/missing.svg)\n\n'
                  'Inline `$x$ <CRLF>` and $x_1$.\n')
        xml, qa = self.docx_xml(source.replace(' and ![<ALT-TOKEN>](image/missing.svg)', ''))
        text = ''.join(t.text or '' for t in xml.findall('.//w:t', NS))
        for literal in ('<CRLF>', '<协议>', '<user@example.org>', '<a@example.org>', '<LINK-TOKEN>', 'HTML content', '$x$ <CRLF>'):
            self.assertIn(literal, text)
        self.assertGreater(qa['omml_count'], 0)
        rendered = pypandoc.convert_text(build.prepare_markdown(source, 'html'), to='html5', format=PANDOC_MARKDOWN_READER, extra_args=['--mathml'])
        self.assertIn('&lt;CRLF&gt;', rendered)
        self.assertIn('&lt;协议&gt;', rendered)
        self.assertNotIn('href="mailto:user@example.org"', rendered)
        self.assertNotIn('href="mailto:a@example.org"', rendered)
        self.assertIn('href="mailto:other@example.org"', rendered)
        self.assertIn('<span class="intentional">', rendered)
        self.assertIn('&lt;ALT-TOKEN&gt;', rendered)

    def test_lists_and_callouts_survive_literal_protection(self):
        source = '(N) prose\n\n(1) prose\n\n+\n\n- intentional bullet\n\n1. intentional number\n\n> [!note] Real\n> Callout\n\n"straight" -- text\n'
        xml, _ = self.docx_xml(source)
        text = ''.join(t.text or '' for t in xml.findall('.//w:t', NS))
        for literal in ('(N) prose', '(1) prose', '+', 'intentional bullet', 'intentional number', '【说明】', '"straight" -- text'):
            self.assertIn(literal, text)
        rendered = pypandoc.convert_text(build.prepare_markdown(source, 'html'), to='html5', format=PANDOC_MARKDOWN_READER)
        self.assertEqual(rendered.count('<ul>'), 1)
        self.assertEqual(rendered.count('<ol'), 1)
        self.assertIn('callout-note', rendered)
        self.assertIn('<p>+</p>', rendered)

    def test_diff_normalizers_retain_placeholders_and_inner_text(self):
        text = '<div>Alpha <CRLF> <协议> <user@example.org> &lt;TOKEN&gt;</div>'
        normalized = verify.normalize_for_diff(text)
        self.assertNotEqual(normalized, verify.normalize_for_diff('Alpha'))
        for literal in ('<crlf>', '<协议>', '<user@example.org>', '<token>'):
            self.assertIn(literal, normalized)
        plain = web.strip_to_plain_text(text)
        for literal in ('Alpha', '<CRLF>', '<协议>', '<user@example.org>', '<TOKEN>'):
            self.assertIn(literal, plain)
        self.assertNotIn('<div>', plain)
        self.assertIn('<b>', verify.normalize_for_diff('`<b>`'))

    def test_real_pandoc_html_table_has_word_tables_spans_math_and_breaks(self):
        table = ('Before <CRLF>.\n\n<table>\n'
                 '<tr><th colspan="2">Header <协议></th></tr>\n'
                 '<tr><td rowspan="2">$x_1$<br>second line</td><td><CRLF></td></tr>\n'
                 '<tr><td>$\\frac{a}{b}$</td></tr>\n</table>\n\nAfter.\n')
        xml, qa = self.docx_xml(table)
        tables = xml.findall('.//w:tbl', NS)
        self.assertEqual(len(tables), 1)
        self.assertEqual(qa['html_tables_converted'], 1)
        self.assertGreater(len(tables[0].findall('.//w:gridSpan', NS)), 0)
        self.assertGreater(len(tables[0].findall('.//w:vMerge', NS)), 0)
        self.assertGreater(len(tables[0].findall('.//w:br', NS)), 0)
        self.assertGreater(len(tables[0].findall('.//m:oMath', NS)), 0)
        self.assertEqual(len(tables[0].findall('./w:tblPr/w:tblBorders', NS)), 1)
        text = ''.join(t.text or '' for t in xml.findall('.//w:t', NS))
        for literal in ('Before <CRLF>', 'Header <协议>', 'second line', '<CRLF>', 'After.'):
            self.assertIn(literal, text)

    def test_malformed_or_unsupported_tables_raise_explicit_errors(self):
        cases = [
            '<table><tr><td>missing cell close</tr></table>',
            '<table><tr><td>unclosed',
            '<table><tr><td rowspan="0">zero</td></tr></table>',
            '<table><tr><td><table><tr><td>nested</td></tr></table></td></tr></table>',
            '<table></table>',
        ]
        for source in cases:
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, '(?i)table'):
                self.docx_xml(source)

    def test_table_style_limitations_are_reported(self):
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            _, qa = self.docx_xml('<table class="custom"><tr><td>A</td></tr></table>')
        self.assertTrue(qa['html_table_warnings'])
        self.assertIn('[WARN]', stderr.getvalue())

    def test_table_like_text_in_comments_and_code_is_not_converted(self):
        source = '<!-- <table> comment -->\n\n```html\n<table><tr><td>literal</td></tr></table>\n```\n\n`<table>`\n'
        _, qa = self.docx_xml(source)
        self.assertEqual(qa['html_tables_converted'], 0)
        self.assertEqual(qa['tables'], 0)

    def test_html_table_multiline_attributes_stay_supported(self):
        xml, qa = self.docx_xml('<table\n class="custom">\n<tr><td>text</td></tr>\n</table>\n')
        self.assertEqual(qa['tables'], 1)
        self.assertEqual(len(xml.findall('.//w:tbl', NS)), 1)


class WebSafetyTests(WorkspaceCase):
    def test_output_collisions_refuse_without_changing_inputs(self):
        project, md = self.project_source()
        original_md = md.read_bytes()
        image = md.parent / 'image' / 'fig.svg'
        original_img = image.read_bytes()
        targets = [md, md.parent, image.parent, project, project.parent, project / '05_最终交付' / 'other', md.parent / 'nested']
        for out in targets:
            with self.subTest(out=out):
                result = self.cli('export_web_ready.py', '--project', project, '--md', md, '--outdir', out, '--slug', 'notes')
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn('overlap', result.stderr)
                self.assertEqual(md.read_bytes(), original_md)
                self.assertEqual(image.read_bytes(), original_img)

    def test_missing_images_fail_before_existing_bundle_is_changed(self):
        project, md = self.project_source('# Chapter\n\n![lost](image/missing.svg)\n')
        out = project / '07_网页与知识库准备' / 'notes'
        (out / 'image').mkdir(parents=True)
        sentinel = out / 'image' / 'keep.txt'
        sentinel.write_text('keep', encoding='utf-8')
        before = md.read_bytes()
        result = self.cli('export_web_ready.py', '--project', project, '--md', md, '--slug', 'notes')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Missing referenced image', result.stderr)
        self.assertEqual(sentinel.read_text(encoding='utf-8'), 'keep')
        self.assertEqual(md.read_bytes(), before)
        self.assertFalse(list(out.parent.glob('.notes-staging-*')))

    def test_export_reference_images_titles_and_encoded_paths(self):
        source = '# Chapter\n\n<CRLF>\n\n![one](<image/Figure One.svg> "title")\n\n![two][fig]\n\n[fig]: image/fig.svg\n\n`![example](image/missing.svg)`\n'
        project, md = self.project_source(source)
        (md.parent / 'image' / 'Figure One.svg').write_text(SVG, encoding='utf-8')
        result = self.cli('export_web_ready.py', '--project', project, '--md', md, '--slug', 'notes', '--include-search-index')
        self.assertEqual(result.returncode, 0, result.stderr)
        out = project / '07_网页与知识库准备'
        self.assertEqual(validate.validate_web_ready_dir(out, project), [])
        chapters_text = '\n'.join(p.read_text(encoding='utf-8') for p in (out / 'md' / 'chapters').glob('*.md'))
        self.assertIn('../image/figure-one.svg "title"', chapters_text)
        self.assertIn('<CRLF>', (out / 'json' / 'search_index.json').read_text(encoding='utf-8'))
        self.assertFalse((out / 'full.md').exists())
        (out / 'unrelated.txt').write_text('preserve me', encoding='utf-8')
        again = self.cli('export_web_ready.py', '--project', project, '--md', md, '--slug', 'notes')
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual((out / 'unrelated.txt').read_text(encoding='utf-8'), 'preserve me')
        self.assertFalse((out / 'json' / 'search_index.json').exists())

    def test_md_only_default_is_disjoint_from_source_directory(self):
        _, md = self.project_source()
        result = self.cli('export_web_ready.py', '--md', md, '--slug', 'standalone')
        self.assertEqual(result.returncode, 0, result.stderr)
        out = Path(json.loads(result.stdout)['outdir'])
        self.assertEqual(out, md.parent.parent / 'web-ready-standalone')
        self.assertTrue((out / 'md' / 'chapters').is_dir())
        self.assertTrue((out / 'json' / 'manifest.json').is_file())
        self.assertFalse((out / 'full.md').exists())

    def test_staging_build_failure_preserves_existing_bundle(self):
        project, md = self.project_source()
        out = project / '07_网页与知识库准备'
        (out / 'md' / 'chapters').mkdir(parents=True)
        sentinel = out / 'md' / 'chapters' / '01-old.md'
        sentinel.write_text('old bundle', encoding='utf-8')
        argv = ['export_web_ready.py', '--project', str(project), '--md', str(md), '--slug', 'notes']
        with mock.patch.object(sys, 'argv', argv), mock.patch.object(web, 'inspect_asset', side_effect=OSError('simulated read error')):
            with self.assertRaisesRegex(OSError, 'simulated'):
                web.main()
        self.assertEqual(sentinel.read_text(encoding='utf-8'), 'old bundle')
        self.assertTrue((md.parent / 'image' / 'fig.svg').is_file())
        self.assertFalse(list(out.parent.glob('.notes-staging-*')))

    def test_bundle_image_validation_checks_chapters(self):
        project = self.root / 'project'
        out = project / '07_网页与知识库准备'
        (out / 'md' / 'chapters').mkdir(parents=True)
        (out / 'md' / 'image').mkdir()
        (out / 'json').mkdir()
        (out / 'json' / 'manifest.json').write_text(json.dumps({'files': {
            'chapters_dir': '../md/chapters', 'image_dir': '../md/image', 'structured_content': 'structured_content.json'}}), encoding='utf-8')
        (out / 'json' / 'structured_content.json').write_text('{}', encoding='utf-8')
        (out / 'md' / 'image' / 'fig.svg').write_text(SVG, encoding='utf-8')
        (out / 'md' / 'chapters' / '01-chapter.md').write_text('![valid](../image/fig.svg)\n![lost](../image/missing.svg)\n', encoding='utf-8')
        (out / 'md' / 'chapters' / '02-bad.md').write_text('![escape](../../outside.svg)\n![undefined][nope]\n![remote](https://example.org/x.png)\n', encoding='utf-8')
        errors = validate.validate_web_ready_dir(out, project)
        self.assertTrue(any('01-chapter.md' in e and 'Missing referenced image' in e for e in errors), errors)
        self.assertEqual(sum('02-bad.md' in e for e in errors), 3, errors)

    def test_image_parser_ignores_code_and_math_and_supports_percent_paths(self):
        text = '![actual](image/a%20b.png)\n`![inline](image/no.png)`\n$$\n![math](image/no.png)\n$$\n````\n```\n![fenced](image/no.png)\n````\n'
        refs = markdown_images(text)
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0].target, 'image/a%20b.png')

    def test_output_image_directory_alias_to_source_is_refused(self):
        project, md = self.project_source()
        out = self.root / 'out'
        (out / 'md').mkdir(parents=True)
        # Directory junctions work on Windows without symlink privileges.
        alias = out / 'md' / 'image'
        if os.name == 'nt':
            creation = subprocess.run(['cmd', '/c', 'mklink', '/J', str(alias), str(md.parent / 'image')], capture_output=True)
            self.assertEqual(creation.returncode, 0, creation.stderr)
        else:
            alias.symlink_to(md.parent / 'image', target_is_directory=True)
        self.addCleanup(lambda: alias.unlink() if alias.is_symlink() else alias.rmdir())
        before = (md.parent / 'image' / 'fig.svg').read_bytes()
        result = self.cli('export_web_ready.py', '--project', project, '--md', md, '--outdir', out, '--slug', 'notes')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('alias', result.stderr)
        self.assertEqual((md.parent / 'image' / 'fig.svg').read_bytes(), before)

    def test_publish_move_failure_rolls_back_existing_bundle(self):
        out, stage = self.root / 'out', self.root / 'stage'
        out.mkdir()
        stage.mkdir()
        for base, content in [(out, 'old'), (stage, 'new')]:
            (base / 'md' / 'chapters').mkdir(parents=True)
            (base / 'md' / 'chapters' / '01.md').write_text(content, encoding='utf-8')
            (base / 'json').mkdir()
            (base / 'json' / 'manifest.json').write_text(content, encoding='utf-8')
        original_replace = Path.replace
        def fail_once(path, target):
            if path == stage / 'md' and target == out / 'md':
                raise OSError('simulated publish error')
            return original_replace(path, target)
        with mock.patch.object(Path, 'replace', fail_once), self.assertRaisesRegex(OSError, 'simulated'):
            web.publish_web_bundle(stage, out)
        self.assertEqual((out / 'md' / 'chapters' / '01.md').read_text(encoding='utf-8'), 'old')
        self.assertEqual((out / 'json' / 'manifest.json').read_text(encoding='utf-8'), 'old')


def clean_qa():
    return {
        'markdown': {'missing_images': [], 'isolated_math_operator_warnings': [], 'katex_boundary_warnings': [],
                     'non_ascii_image_names': [], 'fill_blank_advisories': []},
        'print_stage_html': {'external_http_refs': 0},
        'pdf': {'literal_dollar': 0, 'inverted_qmark': 0, 'raw_callout_tags': 0},
        'docx': {'missing_images': [], 'literal_dollar': 0, 'literal_frac': 0, 'empty_omml_slots': 0, 'raw_callout_tags': 0,
                 'render_qa': {'mode': 'rendered_pdf_qa', 'pages': 1, 'literal_dollar': 0, 'inverted_qmark': 0}},
    }


class QAGateTests(WorkspaceCase):
    def test_every_blocking_metric_fails(self):
        self.assertEqual(build.evaluate_qa_gates(clean_qa())['status'], 'pass')
        fields = [
            ('markdown', 'missing_images'), ('docx', 'missing_images'),
            ('pdf', 'literal_dollar'), ('pdf', 'inverted_qmark'), ('pdf', 'raw_callout_tags'),
            ('markdown', 'katex_boundary_warnings'), ('markdown', 'isolated_math_operator_warnings'),
            ('print_stage_html', 'external_http_refs'), ('docx', 'literal_dollar'),
            ('docx', 'literal_frac'), ('docx', 'empty_omml_slots'), ('docx', 'raw_callout_tags'),
        ]
        for section, key in fields:
            with self.subTest(field=f'{section}.{key}'):
                qa = clean_qa()
                qa[section][key] = ['fault'] if isinstance(qa[section][key], list) else 1
                self.assertEqual(build.evaluate_qa_gates(qa)['status'], 'fail')
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(build.write_qa_summary(qa, None), 1)

    def test_render_failures_degradation_not_run_and_advisories(self):
        for render in ({'mode': 'rendered_pdf_qa', 'pages': 1, 'literal_dollar': 1, 'inverted_qmark': 0},
                       {'mode': 'xml_static_only', 'status': 'fail'}, {'mode': 'error'}, {'mode': 'bogus'}):
            with self.subTest(render=render):
                qa = clean_qa()
                qa['docx']['render_qa'] = render
                self.assertEqual(build.evaluate_qa_gates(qa)['status'], 'fail')
        for mode, expected in [('xml_static_only', 'degraded'), ('not_run', 'not_run')]:
            qa = clean_qa()
            qa['docx']['render_qa'] = {'mode': mode}
            result = build.evaluate_qa_gates(qa)
            self.assertEqual(result['status'], 'degraded')
            self.assertEqual(result['checks'][-1]['status'], expected)
        qa = clean_qa()
        qa['markdown']['fill_blank_advisories'] = [{'line': 1}]
        self.assertEqual(build.evaluate_qa_gates(qa)['status'], 'warn')
        del qa['pdf']['literal_dollar']
        self.assertEqual(build.evaluate_qa_gates(qa)['status'], 'fail')
        qa['docx'] = None
        self.assertEqual(build.evaluate_qa_gates(qa)['status'], 'fail')

    def test_missing_office_renderer_is_degraded_and_installed_failure_blocks(self):
        docx = self.root / 'test.docx'
        with mock.patch.object(build.platform, 'system', return_value='Linux'), mock.patch.object(build, 'find_libreoffice', return_value=None):
            absent = build.run_adaptive_docx_render_qa(docx, self.root / 'absent')
        self.assertEqual(absent['status'], 'degraded')
        with mock.patch.object(build.platform, 'system', return_value='Linux'), mock.patch.object(build, 'find_libreoffice', return_value='lo-stub'), mock.patch.object(build.subprocess, 'run', side_effect=OSError('render failed')):
            failed = build.run_adaptive_docx_render_qa(docx, self.root / 'failed')
        qa = clean_qa()
        qa['docx']['render_qa'] = failed
        self.assertEqual(build.evaluate_qa_gates(qa)['status'], 'fail')

    def test_unreadable_office_render_is_a_recorded_failure(self):
        docx, qa_dir = self.root / 'test.docx', self.root / 'render'
        def broken_render(*args, **kwargs):
            (qa_dir / 'test.pdf').write_bytes(b'not a PDF')
        with mock.patch.object(build.platform, 'system', return_value='Linux'), mock.patch.object(build, 'find_libreoffice', return_value='lo-stub'), mock.patch.object(build.subprocess, 'run', side_effect=broken_render):
            result = build.run_adaptive_docx_render_qa(docx, qa_dir)
        self.assertEqual(result['status'], 'fail')
        self.assertIn('unreadable', result['note'])

    def test_builder_writes_utf8_bound_qa_and_exits_nonzero_on_failure(self):
        md = self.root / '输入.md'
        md.write_text('# Test\n\nLiteral <CRLF> and <协议>.\n', encoding='utf-8')
        vectors, rasters = self.root / 'svg', self.root / 'png'
        vectors.mkdir()
        rasters.mkdir()
        output = self.root / 'project' / '05_最终交付'
        qa_out = self.root / 'project' / '06_归档QA' / 'format_qa_matrix.json'
        def fake_browser(command, **kwargs):
            target = next(arg.split('=', 1)[1] for arg in command if arg.startswith('--print-to-pdf='))
            with pymupdf.open() as pdf:
                page = pdf.new_page()
                page.insert_text((30, 30), 'Bad literal $ remains')
                pdf.save(target)
            return SimpleNamespace(returncode=0, stderr='')
        argv = ['build_deliverables.py', '--md', str(md), '--svg-dir', str(vectors), '--svg-png-dir', str(rasters),
                '--outdir', str(output), '--book', '验收', '--qa-out', str(qa_out)]
        with mock.patch.object(sys, 'argv', argv), mock.patch.object(build, 'find_browser', return_value='browser-stub'), mock.patch.object(build.subprocess, 'run', side_effect=fake_browser), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(build.main(), 1)
        raw = qa_out.read_bytes()
        self.assertFalse(raw.startswith(b'\xef\xbb\xbf'))
        qa = json.loads(raw.decode('utf-8'))
        self.assertIn('验收', raw.decode('utf-8'))
        self.assertEqual(qa['status'], 'fail')
        self.assertEqual(qa['source_md_sha256'], hashlib.sha256(md.read_bytes()).hexdigest())
        for meta in qa['artifacts'].values():
            artifact = qa_out.parent / meta['path']
            self.assertEqual(meta['sha256'], hashlib.sha256(artifact.read_bytes()).hexdigest())
            self.assertEqual(meta['bytes'], artifact.stat().st_size)

    def delivery_fixture(self):
        project = self.root / 'project'
        for name in ['00_原始扫描件', '01_工程/00_共享', '02_样页审阅', '04_原书疑点核对', '05_最终交付/markdown-with-picture', '06_归档QA']:
            (project / name).mkdir(parents=True)
        source = project / '00_原始扫描件'
        (source / 'source.pdf').write_bytes(b'source')
        (source / 'source_manifest.json').write_text(json.dumps({'book_title': 'Notes'}), encoding='utf-8')
        (source / 'SHA256SUMS.txt').write_text(hashlib.sha256(b'source').hexdigest() + '  source.pdf\n', encoding='utf-8')
        (project / '01_工程/00_共享/project_manifest.json').write_text(json.dumps({'book': {'basename': 'Notes'}, 'route': {'ocr_route': 'local'}}), encoding='utf-8')
        delivery = project / '05_最终交付'
        files = ['Notes.pdf', 'Notes.docx', 'Notes.json', 'delivery_manifest.json', 'markdown-with-picture/Notes.md']
        for name in files:
            (delivery / name).write_text('{}' if name.endswith('.json') else 'content', encoding='utf-8')
        (delivery / 'SHA256SUMS.txt').write_text(''.join(hashlib.sha256((delivery / name).read_bytes()).hexdigest() + '  ' + name + '\n' for name in files), encoding='utf-8')
        for name in ['format_qa_matrix', 'gate_audit', 'quality_review', 'source_defects', 'artifact_metrics', 'stage_timings', 'ocr_telemetry_summary', 'audit_index']:
            (project / '06_归档QA' / f'{name}.json').write_text('{"status":"pass"}', encoding='utf-8')
        return project

    def test_delivery_rejects_pending_but_init_remains_compatible(self):
        project = self.delivery_fixture()
        good = self.cli('validate_project.py', '--project', project, '--stage', 'delivery')
        self.assertEqual(good.returncode, 0, good.stdout)
        path = project / '06_归档QA' / 'gate_audit.json'
        path.write_text('{"status":"pending"}', encoding='utf-8')
        bad = self.cli('validate_project.py', '--project', project, '--stage', 'delivery')
        self.assertEqual(bad.returncode, 1)
        self.assertIn('pending', bad.stdout)
        init = self.cli('validate_project.py', '--project', project, '--stage', 'init')
        self.assertEqual(init.returncode, 0, init.stdout)

    def test_delivery_rejects_fail_invalid_nested_or_missing_gate_status(self):
        project = self.delivery_fixture()
        path = project / '06_归档QA' / 'gate_audit.json'
        for data in ({'status': 'fail'}, {'status': 'banana'}, {'status': True}, {'status': 'pass', 'gates': [{'status': 'fail'}]}, {'status': 'pass', 'checks': [{'status': 'banana'}]}, {'measurements': []}, {'status': 'not_run'}):
            with self.subTest(data=data):
                path.write_text(json.dumps(data), encoding='utf-8')
                self.assertTrue(validate.validate_qa_summary(path, project))
        for data in ({'status': 'degraded', 'render_qa': {'status': 'not_run'}}, {'status': 'warn'}):
            path.write_text(json.dumps(data), encoding='utf-8')
            self.assertEqual(validate.validate_qa_summary(path, project), [])
        unbound = clean_qa()
        unbound.update(status='pass')
        unbound['pdf']['literal_dollar'] = 1
        path.write_text(json.dumps(unbound), encoding='utf-8')
        self.assertTrue(any('Measured QA gates fail' in e for e in validate.validate_qa_summary(path, project)))

    def test_delivery_checks_hash_bindings_and_actual_gate_measurements(self):
        project = self.delivery_fixture()
        qa_path = project / '06_归档QA' / 'format_qa_matrix.json'
        source = project / '05_最终交付' / 'markdown-with-picture' / 'Notes.md'
        qa = clean_qa()
        qa.update(source_md_sha256=build.sha256_file(source), binding_base='qa_file_parent',
                  source_md=build.artifact_metadata(source, qa_path.parent),
                  artifacts={name: build.artifact_metadata(path, qa_path.parent) for name, path in {
                      'markdown': source, 'pdf': project / '05_最终交付' / 'Notes.pdf',
                      'docx': project / '05_最终交付' / 'Notes.docx', 'json': project / '05_最终交付' / 'Notes.json',
                  }.items()})
        with contextlib.redirect_stdout(io.StringIO()):
            build.write_qa_summary(qa, qa_path)
        self.assertEqual(validate.validate_qa_summary(qa_path, project), [])
        source.write_text('changed after QA', encoding='utf-8')
        self.assertTrue(any('Stale' in e for e in validate.validate_qa_summary(qa_path, project)))
        qa['pdf']['literal_dollar'] = 1
        qa_path.write_text(json.dumps(qa), encoding='utf-8')
        self.assertTrue(any('Measured QA gates fail' in e for e in validate.validate_qa_summary(qa_path, project)))


if __name__ == '__main__':
    unittest.main()
