"""Observable regressions for continuing previews, Markdown and JSX hints."""
import copy
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import artifacts
import candidates
import codeindex
import codemask
import draft
import diff
import evidence
import guidewrites
import markdownlinks
import modules
import promotion
import test_publication

TYPESCRIPT = os.environ.get('AGENTSMD_TYPESCRIPT')


class SessionsMarkdown(unittest.TestCase):
    def preview(self):
        helper = test_publication.Publication()
        self.addCleanup(helper.doCleanups)
        return (helper,) + helper.preview()

    def test_default_generation_resumes_saved_baseline_and_rejects_final_edit_on_promotion(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        before_hash = preview['modules'][0]['final_document_hash']
        final = case.root / 'AGENTS.md'
        final.write_text(final.read_text() + '\nFinal edit after preview.\n')
        result = helper.cli(case, 'draft.py')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        saved = artifacts.read_json(case.root / '.agentsmd/drafts/modules.draft.json')
        proofs = artifacts.read_json(case.root / '.agentsmd/drafts/evidence.draft.json')
        self.assertEqual(saved['modules'][0]['final_document_hash'], before_hash)
        self.assertEqual(saved['preview']['artifact_hashes'], preview['preview']['artifact_hashes'])
        self.assertEqual(proofs['claims'], captured['claims'])
        with self.assertRaisesRegex(ValueError, 'changed since preview'):
            promotion.promote(case.root, saved, proofs, reports)
        self.assertIn('Final edit after preview.', final.read_text())

    def test_default_resume_preserves_preview_review_and_evidence_instead_of_final_records(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        preview['modules'][1]['review']['test']['reason'] = 'Preview-specific reading disposition.'
        artifacts.write_json(case.root / '.agentsmd/drafts/modules.draft.json', preview)
        resumed, claims = draft.generate(case.root, mapping, reports, ledger)
        self.assertEqual(resumed['modules'][1]['review'], preview['modules'][1]['review'])
        self.assertEqual(claims, captured['claims'])
        self.assertIn('Authored preview revision.', (case.root / resumed['modules'][0]['document']).read_text())

    def test_new_preview_uses_empty_directory_and_current_final_content_without_resetting_old_session(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        path = case.root / '.agentsmd/drafts/modules.draft.json'; old = path.read_bytes()
        final = case.root / 'AGENTS.md'; final.write_text(final.read_text() + '\nCurrent final revision.\n')
        rejected = helper.cli(case, 'draft.py', '--new-preview')
        self.assertNotEqual(rejected.returncode, 0)
        self.assertEqual(path.read_bytes(), old)
        result = helper.cli(case, 'draft.py', '--new-preview', '--out-dir', '.agentsmd/drafts/session-b')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        new = artifacts.read_json(case.root / '.agentsmd/drafts/session-b/modules.draft.json')
        self.assertIn('Current final revision.', (case.root / new['modules'][0]['document']).read_text())
        self.assertNotEqual(new['modules'][0]['final_document_hash'], preview['modules'][0]['final_document_hash'])
        self.assertEqual(path.read_bytes(), old)
        result = helper.cli(case, 'draft.py', '--map', str(case.root / '.agentsmd/drafts/session-b/modules.draft.json'))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(path.read_bytes(), old)

    def test_missing_or_corrupt_session_metadata_never_rebases_existing_preview(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        mp = case.root / '.agentsmd/drafts/modules.draft.json'
        ep = case.root / '.agentsmd/drafts/evidence.draft.json'
        old_map, old_ledger = mp.read_bytes(), ep.read_bytes()
        doc = case.root / preview['modules'][0]['document']; old_doc = doc.read_bytes()
        for action in ('missing-map', 'missing-ledger', 'corrupt-map'):
            mp.write_bytes(old_map); ep.write_bytes(old_ledger)
            if action == 'missing-map': mp.unlink()
            elif action == 'missing-ledger': ep.unlink()
            else: mp.write_text('null')
            with self.assertRaises(ValueError): draft.generate(case.root, mapping, reports, ledger)
            self.assertEqual(doc.read_bytes(), old_doc)

    def test_incompatible_layout_and_rebased_input_metadata_are_rejected(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        changed = copy.deepcopy(mapping); changed['modules'][1]['document'] = 'AGENTS.renamed.md'
        with self.assertRaisesRegex(ValueError, 'layout/scope changed'):
            draft.generate(case.root, changed, reports)
        changed = copy.deepcopy(preview); changed['modules'][0]['final_document_hash'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'baseline changed'):
            draft.generate(case.root, changed, reports, captured)

    def test_empty_directories_left_by_recovery_do_not_block_new_generation(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        (case.root / '.agentsmd/drafts/recovered/empty/nested').mkdir(parents=True)
        generated, _ = draft.generate(case.root, mapping, reports, ledger, out_dir='.agentsmd/drafts/recovered')
        self.assertEqual(generated['preview']['directory'], '.agentsmd/drafts/recovered')

    def test_session_metadata_edit_during_generation_is_not_overwritten(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        mp = case.root / '.agentsmd/drafts/modules.draft.json'
        doc = case.root / preview['modules'][0]['document']; old_doc = doc.read_bytes()
        old_replace, edited = draft.replace_managed, []
        def concurrent(text, name, content):
            if not edited:
                value = artifacts.read_json(mp); value['session_note'] = 'Concurrent edit.'
                artifacts.write_json(mp, value); edited.append(True)
            return old_replace(text, name, content)
        with patch.object(draft, 'replace_managed', side_effect=concurrent):
            with self.assertRaisesRegex(ValueError, 'preview input changed'):
                draft.generate(case.root, mapping, reports, ledger)
        self.assertEqual(doc.read_bytes(), old_doc)
        self.assertEqual(artifacts.read_json(mp)['session_note'], 'Concurrent edit.')

    def test_relocation_changes_only_destinations_and_preserves_code_examples(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        source = ('[AGENTS.md](AGENTS.md "AGENTS.md")\n'
                  '`[guide](AGENTS.md)`\n``[guide](AGENTS.md) ` nested``\n'
                  '```md\n[guide](AGENTS.md)\n```\n'
                  '> ~~~md\n> [guide](AGENTS.md)\n> ~~~\n'
                  '    [guide](AGENTS.md)\n\\[guide](AGENTS.md)\n'
                  '<!-- [guide](AGENTS.md) -->\n')
        result = draft.relocate_links(case.root, source, 'AGENTS.example.md', 'docs/AGENTS.example.md')
        self.assertEqual(result, source.replace('[AGENTS.md](AGENTS.md "AGENTS.md")', '[AGENTS.md](../AGENTS.md "AGENTS.md")'))

    def test_list_context_and_multiline_definitions_preserve_offsets(self):
        source = ('- 父项\n  1. ~~~md\n     [example](skip.md)\n     ~~~\n'
                  '  2. 子项\n      [child](child.md)\n\n    [next](next.md)\n'
                  '-     [example](code.md)\n\n[guide][doc]\n\n'
                  '[doc]: <guide.md>\n  "first [example](hidden.md)\n   last"\n'
                  '[other]: other.md\n\n"可见段落"\n')
        links, visible = markdownlinks.analyze(source)
        self.assertEqual([link.target for link in links], ['child.md', 'next.md', 'guide.md'])
        self.assertEqual(len(source), len(visible))
        self.assertNotIn('first', visible)
        self.assertNotIn('last', visible)
        self.assertIn('可见段落', visible)
        expected = source.replace('child.md', '../child.md').replace('next.md', '../next.md').replace('guide.md', '../guide.md')
        self.assertEqual(markdownlinks.rewrite(source, lambda target: '../' + target), expected)

    def test_reference_forms_images_titles_queries_and_nested_parentheses_are_preserved(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        source = ('[visible][Guide ID] [Guide ID][] [Guide ID]\n\n'
                  '[Guide ID]: <AGENTS.md?mode=full#usage> "Visible title"\n'
                  '[unused]: do-not-touch.md\n'
                  '[![icon](img/a(b).png "icon")](AGENTS.md)\n')
        result = draft.relocate_links(case.root, source, 'AGENTS.example.md', 'docs/AGENTS.example.md')
        self.assertIn('[visible][Guide ID] [Guide ID][] [Guide ID]\n', result)
        self.assertIn('[Guide ID]: <../AGENTS.md?mode=full#usage> "Visible title"', result)
        self.assertIn('[unused]: do-not-touch.md', result)
        self.assertIn('[![icon](../img/a%28b%29.png "icon")](../AGENTS.md)', result)
        self.assertEqual(len(markdownlinks.links(source)), 5)

    def test_comment_contents_cannot_change_following_blocks(self):
        for marker in ('<pre>', '<textarea>', '<div hidden>', '```', '~~~', '`', '[s]: hidden.md'):
            for prefix in ('', '> '):
                with self.subTest(marker=marker, prefix=prefix):
                    comment = ''.join(prefix + line + '\n' for line in
                                      ('<!--', marker, '[example](skip.md)', '-->'))
                    source = comment + prefix + '[doc](visible.md) `example`\n'
                    self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path),
                                     source.replace('visible.md', '../visible.md'))
                    self.assertEqual(markdownlinks.references(source), {})
        example = '```html\n<!--\n```\n[doc](visible.md)'
        self.assertEqual([link.target for link in markdownlinks.links(example)], ['visible.md'])

    def test_comment_blocks_consume_the_closing_line_but_inline_comments_do_not(self):
        for prefix in ('<!-- note --> ', '<!--\nnote\n--> ', '> <!-- note --> ', '- <!-- note --> '):
            with self.subTest(prefix=prefix):
                text = prefix + '[example](skip.md)\n[doc](file.md)'
                self.assertEqual([link.target for link in markdownlinks.links(text)], ['file.md'])
        for prefix in ('文字 <!-- note --> ', '文字 <!-- ` --> ', '`<!--` '):
            with self.subTest(prefix=prefix):
                text = prefix + '[doc](file.md) `代码`'
                self.assertEqual([link.target for link in markdownlinks.links(text)], ['file.md'])

    def test_html_after_a_literal_still_controls_link_visibility(self):
        for literal in ('<!-- note -->', '<!--\n</div>\n-->', '<pre><div hidden></pre>',
                        '<script>"</div>"</script>', '<style></style>', '<textarea>foo</textarea>',
                        '<?x ?>', '<![CDATA[</div>]]>'):
            with self.subTest(literal=literal):
                source = (literal + ' <div hidden> [example](skip.md)\n\n[hidden](skip.md)\n\n'
                          + literal + ' </div> [example](skip.md)\n\n[doc](file.md)')
                self.assertEqual([link.target for link in markdownlinks.links(source)], ['file.md'])
                self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path),
                                 source.replace('file.md', '../file.md'))

    def test_inline_code_cannot_jump_across_blocks(self):
        for prefix in ('说明 `\n\n', '## 说明 `\n', '说明 `\n---\n', '说明 `\n```\n```\n',
                       '- 示例 `\n- ', '> 示例 `\n>\n> ', '<div>\n`\n</div>\n\n'):
            with self.subTest(prefix=prefix):
                text = prefix + '[doc](file.md) `example`'
                self.assertEqual(markdownlinks.rewrite(text, lambda path: '../' + path),
                                 text.replace('file.md', '../file.md'))
        for text in ('说明 `第一行\n[示例](skip.md)`', '- `第一行\n  [示例](skip.md)`',
                     '> `第一行\n> [示例](skip.md)`'):
            self.assertEqual(markdownlinks.links(text), [])

    def test_escaped_tags_and_hidden_reference_definitions(self):
        for prefix in ('说明 \\<span hidden>', '说明 \\<template>', '说明 \\<!--',
                       '<div>\n<!-- <span hidden> -->\n</div>', '<div>\n<!--\n<template>\n-->\n</div>'):
            with self.subTest(prefix=prefix):
                self.assertEqual([link.target for link in markdownlinks.links(prefix + '\n\n[doc](file.md)')],
                                 ['file.md'])
        self.assertEqual(markdownlinks.links('说明 \\\\<span hidden>[doc](skip.md)</span>'), [])
        text = ('[doc][s]\n\n<div hidden>\n\n[s]: <first.md> "title"\n\n[hidden][s]\n\n</div>\n\n'
                '[s]: second.md\n')
        self.assertEqual(markdownlinks.references(text), {'s': 'first.md'})
        self.assertEqual([link.target for link in markdownlinks.links(text)], ['first.md'])
        self.assertEqual(markdownlinks.rewrite(text, lambda path: '../' + path),
                         text.replace('first.md', '../first.md'))
        for example in ('<div hidden>\n[s]: skip.md\n</div>', '<!--\n[s]: skip.md\n-->',
                        '```\n[s]: skip.md\n```'):
            self.assertEqual(markdownlinks.references(example), {})

    def test_ordered_list_requires_one_to_interrupt_paragraph(self):
        for prefix in ('正文\n2. 例子\n\n    ', '正文\n3) 例子\n\n    ',
                       '> 正文\n> 2. 例子\n>\n>     ', '- 正文\n  2. 例子\n\n      '):
            with self.subTest(prefix=prefix):
                self.assertFalse(markdownlinks.links(prefix + '[example](skip.md)'))
        for prefix in ('正文\n1. 条目\n\n    ', '正文\n\n2. 条目\n\n    ',
                       '1. 内容\n2. 条目\n\n    ', '[ref]: foo.md\n2. 条目\n\n    '):
            with self.subTest(prefix=prefix):
                self.assertEqual([link.target for link in markdownlinks.links(prefix + '[doc](visible.md)')],
                                 ['visible.md'])

    def test_reference_definitions_end_before_standalone_html(self):
        for definition in ('[s]: #notes', '[s]:\n  #notes\n  "title"', '[s]: #notes\n[t]: next.md'):
            for prefix in ('', '> '):
                with self.subTest(definition=definition, prefix=prefix):
                    raw = definition + '\n<span>\n[example](skip.md)\n</span>\n'
                    source = ''.join(prefix + line + '\n' for line in raw.splitlines()) + '\n[doc][s]'
                    self.assertEqual([link.target for link in markdownlinks.links(source)], ['#notes'])

    def test_blank_line_ends_an_empty_item_but_keeps_its_parent(self):
        for prefix in ('-\n\n    ', '- \n\n    ', '1.\n\n    ', '*\n\n    ', '+\n\n    ', '2)\n\n    ',
                       '> -\n>\n>     ', '- 父项\n\n  -\n\n      '):
            with self.subTest(prefix=prefix):
                source = prefix + '[example](code.md)'
                self.assertEqual(markdownlinks.links(source), [])
                self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path), source)
        for prefix in ('-\n    ', '- [ ]\n\n    ', '- 示例\n\n    ', '- 父项\n\n  -\n\n    '):
            with self.subTest(prefix=prefix):
                self.assertEqual([link.target for link in markdownlinks.links(prefix + '[doc](file.md)')], ['file.md'])

    def test_reference_ids_keep_raw_entities_and_escapes(self):
        for first, second in (('a&amp;b', 'a&b'), (r'a\-b', 'a-b')):
            source = (f'[{second}][{second}] [{first}][] [{second}]\n\n'
                      f'[{first}]: one.md\n[{second}]: two.md\n[{second.upper()}]: unused.md')
            with self.subTest(first=first):
                links = markdownlinks.links(source)
                self.assertEqual([link.target for link in links], ['two.md', 'one.md', 'two.md'])
                self.assertEqual(links[1].label, second)
                self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path),
                                 source.replace('one.md', '../one.md').replace('two.md', '../two.md'))
        self.assertEqual(markdownlinks.links('[doc][ A   B ]\n\n[a b]: first.md\n[A B]: second.md')[0].target,
                         'first.md')

    def test_reference_ids_are_literal_only_when_the_link_resolves(self):
        for key in ('<span hidden>', '<template>', '<!--'):
            with self.subTest(key=key):
                source = f'[guide][{key}]\n\n[doc](file.md)\n\n[{key}]: guide.md'
                self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path),
                                 source.replace('file.md', '../file.md').replace('guide.md', '../guide.md'))
        for text in ('[guide][<span hidden>] [doc](file.md)</span>',
                     '[<span hidden>guide][guide] [doc](file.md)</span>\n\n[guide]: guide.md'):
            self.assertNotIn('file.md', [l.target for l in markdownlinks.links(text)])

    def test_only_empty_reference_ids_collapse(self):
        for suffix in ('[ ]', '[\t]', '[\n]', '[  \n  ]'):
            for prefix in ('', '!'):
                with self.subTest(suffix=suffix, prefix=prefix):
                    source = prefix + '[doc]' + suffix + '\n\n[doc]: file.md'
                    self.assertEqual(markdownlinks.links(source), [])
                    self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path), source)
        for suffix in ('[]', '[  doc  ]', '', '[incomplete'):
            source = '[doc]' + suffix + '\n\n[doc]: file.md'
            self.assertEqual([l.target for l in markdownlinks.links(source)], ['file.md'])

    def test_preformatted_examples_obey_markdown_cell_boundaries(self):
        table = '| 示例 | 引用 |\n|---|---|\n'
        for example in ('<pre>未闭合 [示例](skip.md)', '<PRE title="</pre>">[示例](skip.md)',
                        '<div hidden><pre>示例</pre>[隐藏](skip.md)</div>',
                        '<span hidden><pre><pre>示例</pre></pre>[隐藏](skip.md)</span>'):
            with self.subTest(example=example):
                text = table + f'| {example} | [同一行](file.md) |\n| 下一行 | [可见](file.md) |\n\n[后文](file.md)'
                self.assertEqual([link.target for link in markdownlinks.links(text)], ['file.md'] * 3)
                self.assertEqual(markdownlinks.rewrite(text, lambda p: '../' + p), text.replace('file.md', '../file.md'))
        cell = '<div hidden><pre>示例</pre>[隐藏](skip.md)</div>[显示](file.md)'
        self.assertEqual([link.target for link in markdownlinks.links(table + f'| {cell} | ok |')], ['file.md'])

    def test_html_literal_regions_do_not_change_hidden_ancestors(self):
        for body in ('<![CDATA[\n{}\n]]>', '<?custom\n{}\n?>', '<textarea id="x">\n{}\n</textarea>',
                     '<script>const text = "{}"</script>', '<style>/* {} */</style>'):
            with self.subTest(body=body):
                text = '<div>\n' + body.format('<span hidden>') + '\n</div>\n\n[doc](file.md)'
                self.assertEqual([l.target for l in markdownlinks.links(text)], ['file.md'])
                text = ('<div hidden>\n' + body.format('</div>') + '\n\n[hidden](skip.md)\n\n</div>\n\n[doc](file.md)')
                self.assertEqual([l.target for l in markdownlinks.links(text)], ['file.md'])

    def test_literal_html_regions_span_blank_lines_and_ignore_tag_examples(self):
        for wrapper in ('<div>\n<!-- note\n\n{}\n\n<div> -->\n</div>',
                        '<div>\n<?custom\n\n{}\n?>\n</div>', '<div>\n<![CDATA[\n\n{}\n]]>\n</div>',
                        '示例 <textarea>{}</textarea>', '示例 <title>{}</title>',
                        '示例 <script>let s = "<script>{}"</script>', '示例 <style>/* {} */</style>'):
            with self.subTest(wrapper=wrapper):
                source = wrapper.format('<span hidden>\n[example](skip.md)') + '\n\n[doc](file.md)'
                self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path),
                                 source.replace('file.md', '../file.md'))
                hidden = '<div hidden>\n\n' + wrapper.format('</div>') + '\n\n[hidden](skip.md)\n\n</div>\n\n[doc](file.md)'
                self.assertEqual([link.target for link in markdownlinks.links(hidden)], ['file.md'])

    def test_references_unescape_table_pipes_only_inside_cells(self):
        for use in (r'[doc][a\|b]', r'[a\|b][]', r'[a\|b]', r'![<span hidden>][a\|b]'):
            with self.subTest(use=use):
                source = (f'名称 | 来源\n---|---\nrun | {use} [after](next.md)\n\n{use}\n\n'
                          '[a|b]: table.md\n[a\\|b]: prose.md\n')
                self.assertEqual([l.target for l in markdownlinks.links(source)], ['table.md', 'next.md', 'prose.md'])
                self.assertEqual(markdownlinks.rewrite(source, lambda p: '../' + p),
                                 source.replace('table.md', '../table.md').replace('next.md', '../next.md')
                                 .replace('prose.md', '../prose.md'))

    def test_autolinks_and_raw_html_are_not_markdown_evidence(self):
        for block in ('<![CDATA[\n\n[example](ignore.md)\n]]>', '<?custom\n[example](ignore.md)\n?>',
                      '<!DOCTYPE\n[example](ignore.md)\n>', 'inline <?custom [example](ignore.md) ?>',
                      'inline <![CDATA[ [example](ignore.md) ]]>',
                      '<https://example.org/[example](ignore.md)>', '<https://example.org/`>'):
            with self.subTest(block=block):
                source = block + ('\n' if '\n' in block else ' ') + '[doc](file.md) `run`'
                self.assertEqual(markdownlinks.rewrite(source, lambda p: '../' + p),
                                 source.replace('file.md', '../file.md'))
        self.assertEqual([l.target for l in markdownlinks.links('[doc](<file.md>)')], ['file.md'])
        self.assertEqual(markdownlinks.status_mask('<unknown@example.org>').strip(), '')

    def test_inline_links_cannot_cross_blocks_or_consume_a_masked_comment(self):
        for start in ('- 示例', '> 示例', '# 标题', '1. 示例', '\n下一段'):
            with self.subTest(start=start):
                text = '[doc](file.md "说明\n' + start + '")\n[after](next.md)'
                self.assertEqual([link.target for link in markdownlinks.links(text)], ['next.md'])
                self.assertEqual(markdownlinks.rewrite(text, lambda path: '../' + path),
                                 text.replace('next.md', '../next.md'))
        for source in ('[doc](file.md <!-- 说明 -->)', '[doc](file.md `示例`)', '[doc](file.md <i>)',
                       '[doc\n- child](file.md)', '[doc](\n> file.md)'):
            self.assertEqual(markdownlinks.links(source), [])
        self.assertEqual(markdownlinks.links('[doc](file.md "说明\n普通续行")')[0].target, 'file.md')

    def test_quoted_multiline_links_keep_destination_offsets(self):
        for source in ('> [doc](\n>   file.md)', '> > [doc](\n> >\tfile.md)',
                       '- > [doc](\n  >   <file.md>\n  >   "说明"\n  > )',
                       '> [doc](\nfile.md)', '> [doc][two\n> words]\n\n[two words]: file.md'):
            with self.subTest(source=source):
                links, visible = markdownlinks.analyze(source)
                self.assertEqual(len(visible), len(source))
                self.assertEqual([link.target for link in links], ['file.md'])
                self.assertEqual(source[links[0].destination_start:links[0].destination_end], 'file.md')
                self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path),
                                 source.replace('file.md', '../file.md'))

    def test_inner_link_wins_over_enclosing_link_but_not_image_alt_text(self):
        for source in ('[详见 [分支](file.md)](#notes)', '[详见 [分支][s]](outer.md)\n\n[s]: file.md',
                       '[正文 [普通文本]](file.md)', '![说明 [分支](ignored.md)](file.md)'):
            with self.subTest(source=source):
                self.assertEqual([link.target for link in markdownlinks.links(source)], ['file.md'])
                self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path),
                                 source.replace('file.md', '../file.md'))

    def test_code_spans_and_nested_link_titles_are_read_in_source_order(self):
        for title in ('"示例 <span hidden>"', '"示例 `"', '"<!--"', '"[示例](ignore.md)"', '"a ] b"', '"a [ b"'):
            with self.subTest(title=title):
                source = f'[![图标](icon.svg {title})](notes.md) [doc](file.md) `run`'
                self.assertEqual([link.target for link in markdownlinks.links(source)],
                                 ['notes.md', 'icon.svg', 'file.md'])
                expected = source.replace('icon.svg', '../icon.svg').replace('notes.md', '../notes.md')
                self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path),
                                 expected.replace('file.md', '../file.md'))
        for example in ('` [x](skip.md "`")', '`` [x](skip.md "``")', '`[x](skip.md "title")`',
                        '示例 <!-- [x](skip.md "`") -->', r'\[x](skip.md "`")`'):
            with self.subTest(example=example):
                source = example + ' [doc](file.md) `run`'
                self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path),
                                 source.replace('file.md', '../file.md'))

    def test_reference_ids_and_parenthesized_titles_reject_unescaped_nesting(self):
        for source in ('[doc][src[run]]\n\n[src[run]]: file.md', '[src[run]][]\n\n[src[run]]: file.md',
                       '[doc][s]\n\n[s]: file.md (A (B\nC)', '[doc][s]\n\n[s]: file.md (A\n(B\nC)',
                       '[doc](file.md (说明 (run))', '[doc][src]\n\n[src]: file.md (说明 (run))'):
            with self.subTest(source=source):
                self.assertFalse(markdownlinks.links(source))
                self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path), source)
        for source in ('[doc [nested]](file.md)', r'[doc](file.md (说明 \(run\)))',
                       '[doc](file.md "调用 run()")', '[doc][s]\n\n[s]: file.md (调用 run)',
                       '[doc][s]\n\n[s]: file.md (A \\(B\nC\\))', '[doc][s]\n\n[s]: file.md "A (B\nC"',
                       r'[doc][src\[run\]]' + '\n\n' + r'[src\[run\]]: file.md'):
            with self.subTest(source=source):
                self.assertEqual([link.target for link in markdownlinks.links(source)], ['file.md'])
        source = '[doc][s]\n\n[s]: <>\n\n[s]: later.md'
        self.assertEqual([link.target for link in markdownlinks.links(source)], [''])
        # An invalid title starting on its own line leaves a complete definition
        # and a separate paragraph whose links are still live.
        source = '[doc][s]\n\n[s]: file.md\n(A (B [next](next.md)\nC)'
        self.assertEqual([link.target for link in markdownlinks.links(source)], ['file.md', 'next.md'])

    def test_html_tags_cannot_consume_comparisons_or_cross_paragraphs(self):
        for example in ('若 x <limit 且 {} > 0', 'x <limit and {} > 0', '说明 <span\n\n{}\n\n>',
                        '说明 <span data-id=1 hidden>\n\n{}\n\n</span>', '说明 <label hidden>内容\n\n{}',
                        '说明 <span title="\n\n{}\n\n">', '说明 <span title= hidden>{}</span>'):
            with self.subTest(example=example):
                source = example.format('[doc](file.md)')
                self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path),
                                 source.replace('file.md', '../file.md'))
        for example in ('说明 <span\n title="[example](skip.md)">内容</span>',
                        '说明 <span data-id=1 hidden>\n[example](skip.md)\n</span>',
                        '说明 <em hidden>内容\n\n[example](skip.md)\n\n</em>',
                        '<span hidden>\n\n[example](skip.md)\n\n</span>',
                        '说明 <div hidden>\n\n[example](skip.md)\n\n</div>',
                        '<span hidden>\n\n正文 <span>同名</span>\n\n[example](skip.md)\n\n</span>',
                        '<div\n hidden>\n\n[example](skip.md)\n\n</div>'):
            with self.subTest(example=example):
                source = example + '\n\n[doc](file.md)'
                self.assertEqual([link.target for link in markdownlinks.links(source)], ['file.md'])

    def test_hidden_elements_close_with_their_markdown_containers(self):
        for example in ('<p hidden>提示\n\n{}\n\n</p>', '正文 <p hidden>提示\n\n{}\n\n</p>',
                        '> <div hidden>说明\n\n{}', '> <!-- note --> <div hidden>\n\n{}',
                        '- <span hidden>\n\n{}', '1. <div hidden>\n2. {}',
                        '> - <div hidden>\n> - {}', '- > <div hidden>\n\n  {}',
                        '> > <span hidden>\n>\n> {}', '正文 <p hidden>[x](skip.md)\n\n{}'):
            with self.subTest(example=example):
                text = example.format('[doc](file.md)')
                self.assertEqual(markdownlinks.rewrite(text, lambda p: '../' + p), text.replace('file.md', '../file.md'))
        for example in ('> <div hidden>\n>\n> [x](skip.md)', '- <div hidden>\n\n  [x](skip.md)',
                        '> <div hidden>\n>\n> - [x](skip.md)\n>\n> [y](skip.md)',
                        '<div hidden>\n\n> <div>\n\n[x](skip.md)\n\n</div>',
                        '说明 <button hidden>标题\n\n[x](skip.md)\n\n</button>'):
            with self.subTest(example=example):
                text = example + '\n\n[doc](file.md)'
                self.assertEqual([link.target for link in markdownlinks.links(text)], ['file.md'])

    def test_hidden_html_table_only_hides_content_rendered_inside_it(self):
        for start, end in (('<table hidden>', '</table>'), ('<table><tr hidden>', '</tr></table>')):
            for cell in ('td', 'th', 'caption'):
                with self.subTest(start=start, cell=cell):
                    text = (start + '\n\n[outside](visible.md)\n\n' + f'<{cell}>\n\n[inside](skip.md)\n\n</{cell}>\n'
                            + end + '\n\n[after](later.md)')
                    # A caption is a child of the table, never of a hidden row.
                    visible = ['visible.md', 'later.md']
                    if cell == 'caption' and '<tr hidden>' in start:
                        visible.insert(1, 'skip.md')
                    self.assertEqual([item.target for item in markdownlinks.links(text)], visible)
        table = '<table><tr hidden><td>\n\n[hidden](skip.md)\n\n</td></tr>\n<tr><td>\n\n[doc](file.md)\n\n</td></tr></table>'
        self.assertEqual([item.target for item in markdownlinks.links(table)], ['file.md'])

    def test_implicit_cell_end_respects_siblings_and_hidden_table_ancestors(self):
        for start, middle, end, expected in (
                ('<table><tr><td hidden>', '<th>', '</tr></table>', ['second.md', 'after.md']),
                ('<table><tr><th hidden>', '<td>', '</table>', ['second.md', 'after.md']),
                ('<table><tr hidden><td>', '<td>', '</table>', ['after.md']),
                ('<table><tr hidden><td>', '<tr><td>', '</table>', ['second.md', 'after.md']),
                ('<table hidden><tr><td>', '</tr><tr><td>', '</table>', ['after.md']),
                ('<table><thead hidden><tr><th>', '<tbody><tr><td>', '</tbody></table>', ['second.md', 'after.md']),
                ('<table><tr><td hidden>', '<table><tr><td>inner</td></tr></table>', '</table>', ['after.md'])):
            with self.subTest(start=start, middle=middle):
                text = (start + '\n\n[first](skip.md)\n\n' + middle + '\n\n[second](second.md)\n\n'
                        + end + '\n\n[after](after.md)')
                self.assertEqual([item.target for item in markdownlinks.links(text)], expected)

    def test_container_headings_keep_links_for_validation_and_relocation(self):
        for body in ('> ## [doc](file.md)', '- ### [doc](file.md)', '> [doc](file.md)\n> ---'):
            with self.subTest(body=body):
                self.assertEqual(markdownlinks.rewrite(body, lambda _: 'other.md'), body.replace('file.md', 'other.md'))

    def test_quote_prefixes_are_not_part_of_multiline_html_tags(self):
        for prefix in ('> ', '> > ', '>\t'):
            for title, expected in (('hidden', []), ('title="<span hidden>"', ['file.md']),
                                    ('title="<!-- agentsmd:endclaim -->"', ['file.md'])):
                with self.subTest(prefix=prefix, title=title):
                    text = '\r\n'.join(prefix + line for line in
                                       ('<div', title + '>', '', '[doc](file.md)', '', '</div>'))
                    self.assertEqual([link.target for link in markdownlinks.links(text)], expected)
                    self.assertNotIn('agentsmd:endclaim', markdownlinks.active_mask(text, keep_comments=True))
                    self.assertEqual(markdownlinks.rewrite(text, lambda p: '../' + p),
                                     text.replace('file.md', '../file.md') if expected else text)

    def test_table_cells_bound_inline_syntax_and_keep_destination_offsets(self):
        header = '| 名称 | 来源 |\n|:---|---:|\n'
        for body in ('| ` | [doc](file.md) ` |', '| run | ` |\n| next | [doc](file.md) ` |',
                     '| <span title=" | [doc](file.md) "> |',
                     '| run | [doc](file.md) | [extra](skip.md) |',
                     '| `a\\|[example](skip.md)` | [doc](file.md) |'):
            for prefix in ('', '> '):
                with self.subTest(body=body, prefix=prefix):
                    source = '\r\n'.join(prefix + line for line in (header + body).splitlines())
                    self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path),
                                     source.replace('file.md', '../file.md'))
        for body in ('| [doc](skip.md "说明 | 补充") |', '| run | [doc](skip.md "说明 |\n| next | 补充") |',
                     '| [doc | label](skip.md) |', '| run | [doc][s] |\n[s]: skip.md'):
            self.assertEqual(markdownlinks.links(header + body), [])
        source = '名称 | 来源\n:- | -:\nrun | [doc][s]\n---\n\n[s]: file.md'
        self.assertEqual(markdownlinks.rewrite(source, lambda path: '../' + path),
                         source.replace('file.md', '../file.md'))

    def test_raw_text_in_a_table_ends_at_the_real_closing_tag(self):
        header = '| 名称 | 来源 |\n|---|---|\n'
        for name in ('textarea', 'title', 'script', 'style'):
            for opening in (f'<{name}>', f'<{name} />'):
                with self.subTest(opening=opening):
                    text = header + f'| {opening} | [cell](skip.md) |\n| `</{name}>` | [row](skip.md) |\n\n'
                    text += '[hidden](skip.md)\n\n'
                    self.assertFalse(markdownlinks.links(text))
                    for closing in (f'</{name}>', header + f'| 备注 | </{name}> |'):
                        source = text + closing + '\n\n[doc](file.md)'
                        self.assertEqual(markdownlinks.rewrite(source, lambda p: '../' + p),
                                         source.replace('file.md', '../file.md'))
        # Ordinary inline formatting cannot hide the next cell or paragraph.
        source = header + '| <span hidden>[x](skip.md) | [y](ok.md) |\n\n[z](also.md)'
        self.assertEqual([link.target for link in markdownlinks.links(source)], ['ok.md', 'also.md'])
        for tag in ('<span>', '</span>'):
            source = '<span hidden>\n\n' + header + f'| {tag} | [x](skip.md) |\n\n</span>\n\n[z](also.md)'
            self.assertEqual([link.target for link in markdownlinks.links(source)], ['also.md'])

    def test_self_closing_syntax_only_closes_void_html_elements(self):
        for tag in ('span hidden /', 'span hidden/', 'template/', 'textarea /'):
            with self.subTest(tag=tag):
                name = tag.split()[0].rstrip('/')
                text = f'说明 <{tag}>[x](skip.md)</{name}> [doc](file.md)'
                self.assertEqual([link.target for link in markdownlinks.links(text)], ['file.md'])
        text = '说明 <span hidden><span/>[x](skip.md)</span>[y](skip.md)</span> <br hidden/> [doc](file.md)'
        self.assertEqual([link.target for link in markdownlinks.links(text)], ['file.md'])

    def test_reference_title_stops_before_a_table_in_the_same_container(self):
        for prefix in ('', '> '):
            for table in ('功能 | 说明\n---|---\nrun | [doc](file.md)"',
                          '| 功能 | 说明 |\n|---|---|\n| run | [doc](file.md) |\n结尾"'):
                for separator in (' ', '\n'):
                    with self.subTest(prefix=prefix, table=table, separator=separator):
                        source = '[ref][s]\n\n[s]: src.md' + separator + '"说明\n' + table
                        source = '\n'.join(prefix + line for line in source.splitlines())
                        expected = (['src.md'] if separator == '\n' else []) + ['file.md']
                        self.assertEqual([l.target for l in markdownlinks.links(source)], expected)
                        rewritten = source.replace('file.md', '../file.md')
                        if separator == '\n':
                            rewritten = rewritten.replace('src.md', '../src.md')
                        self.assertEqual(markdownlinks.rewrite(source, lambda p: '../' + p), rewritten)
        # A pipe in an ordinary title is not a table.
        self.assertEqual([l.target for l in markdownlinks.links('[ref][s]\n\n[s]: src.md "说明\nA | B\n结束"')],
                         ['src.md'])

    def test_image_alt_markup_has_no_effect_on_the_surrounding_html(self):
        for tag in ('textarea', 'script', 'style', 'title'):
            for image in (f'![示例 <{tag}>](icon.svg)', f'![<{tag}>][img]',
                          f'[![示例 <{tag}>](icon.svg)](#guide)'):
                with self.subTest(image=image):
                    text = image + ' [doc](file.md)\n\n[img]: icon.svg'
                    self.assertEqual([link.target for link in markdownlinks.links(text) if not link.image][-1:],
                                     ['file.md'])
                    self.assertEqual(markdownlinks.rewrite(text, lambda p: '../doc.md' if p == 'file.md' else None),
                                     text.replace('file.md', '../doc.md'))
        for image, definition in (('![示例 <span hidden>](icon.svg)', ''),
                                  ('![<template>][img]', '\n\n[img]: icon.svg'),
                                  ('![<span hidden>][]', '\n\n[<span hidden>]: icon.svg'),
                                  ('![<span hidden>]', '\n\n[<span hidden>]: icon.svg'),
                                  ('[![<span hidden>](icon.svg)](#guide)', ''),
                                  ('![示例 <span hidden title="]">](icon.svg)', '')):
            with self.subTest(image=image):
                text = image + ' [doc](file.md)' + definition
                self.assertEqual(markdownlinks.rewrite(text, lambda p: None if p.startswith('#') else '../' + p),
                                 text.replace('icon.svg', '../icon.svg').replace('file.md', '../file.md'))
        for example in ('![示例 <span hidden>][missing]', r'\![示例 <span hidden>](icon.svg)'):
            self.assertFalse(markdownlinks.links(example + ' [doc](file.md)</span>'))
        self.assertFalse(markdownlinks.links('正文 <span hidden>![</span>](icon.svg) [doc](file.md)</span>'))

    def test_code_cannot_terminate_literal_html_across_paragraphs(self):
        for start, stop, actual in (('<div>\n<!-- ignore', '-->', '<div> -->\n</div>'),
                                    ('示例 <textarea>', '</textarea>', '</textarea>'),
                                    ('说明 <script>', '</script>', '</script>')):
            for code in ('`{}`', '```\n{}\n```', '    {}'):
                with self.subTest(start=start, code=code):
                    source = (start + '\n\n' + code.format(stop) + '\n\n[example](skip.md)\n\n'
                              + actual + '\n\n[doc](file.md)')
                    self.assertEqual(markdownlinks.rewrite(source, lambda p: '../' + p),
                                     source.replace('file.md', '../file.md'))
        # Ordinary Markdown text is escaped too. A later raw HTML comment
        # contains the first literal terminator even when it starts a new block.
        for example in ('-->', '![<!-- -->](icon.svg)', '![<![CDATA[-->]]>](icon.svg)'):
            with self.subTest(example=example):
                text = f'<div>\n<!-- note\n\n{example}\n\n[hidden](skip.md)\n\n'
                self.assertFalse(markdownlinks.links(text + '[still hidden](skip.md)'))
                for close in ('<!-- -->', '正文 <!-- -->', '正文 <![CDATA[-->]]>'):
                    source = text + close + '\n</div>\n\n[doc](file.md)'
                    self.assertEqual([link.target for link in markdownlinks.links(source)], ['file.md'])

    def test_inline_html_attributes_cannot_open_code_or_comments(self):
        for attribute, tail in (('`', '`run`'), ('<!--', '<!-- note -->'), ('[sample](`)', '`run`')):
            with self.subTest(attribute=attribute):
                text = f'<span title="{attribute}">内容</span> [doc](file.md) {tail}'
                self.assertEqual(markdownlinks.rewrite(text, lambda path: '../' + path),
                                 text.replace('file.md', '../file.md'))
                hidden = f'<span hidden title="{attribute}">[sample](hidden.md)</span> [doc](file.md) {tail}'
                self.assertEqual([link.target for link in markdownlinks.links(hidden)], ['file.md'])

    def test_definitions_must_start_a_block_in_their_own_container(self):
        for use, continuation, separator in (('[doc][s]', '', '\n'), ('> [doc][s]', '> ', '>\n'),
                                             ('- [doc][s]', '  ', '\n')):
            with self.subTest(use=use):
                definition = continuation + '[s]: file.md\n'
                invalid = use + '\n' + definition
                self.assertEqual(markdownlinks.links(invalid), [])
                self.assertEqual(markdownlinks.rewrite(invalid, lambda path: '../' + path), invalid)
                valid = use + '\n' + separator + definition
                self.assertEqual(markdownlinks.rewrite(valid, lambda path: '../' + path),
                                 valid.replace('file.md', '../file.md'))
        self.assertEqual(markdownlinks.references('[a]: one.md\n[b]: two.md'), {'a': 'one.md', 'b': 'two.md'})
        for use in ('- [doc][s]', '1. [doc][s]', '> [doc][s]', '> - [doc][s]', '- > [doc][s]'):
            with self.subTest(use=use):
                self.assertEqual(markdownlinks.links(use + '\n[s]: file.md'), [])
                self.assertEqual(markdownlinks.links(use + '\n续行\n[s]: file.md'), [])
                self.assertEqual([l.target for l in markdownlinks.links(use + '\n\n[s]: file.md')], ['file.md'])
        self.assertEqual(markdownlinks.references('- 条目\n- [s]: file.md'), {'s': 'file.md'})

    def test_html_inside_inline_titles_is_literal_and_raw_blocks_have_no_markdown_links(self):
        for title in ('"使用 <span hidden> 隐藏元素"', "'<script>'", '(示例 <div hidden>)',
                      '"<span hidden> [示例](skip.md)"', '"<!-- 示例"', '"`字面量"'):
            with self.subTest(title=title):
                source = '[doc](<guide> ' + title + ')\n\n[after](file.md) `关闭`\n'
                self.assertEqual(markdownlinks.rewrite(source, lambda target: '../' + target),
                                 source.replace('<guide>', '<../guide>').replace('file.md', '../file.md'))
        for example in ('<pre>\n\n[example](skip.md)\n</pre>', '<div>\n[example](skip.md)\n</div>',
                        '- <pre>\n  [example](skip.md)\n  </pre>', '> <div>\n> [example](skip.md)\n> </div>',
                        '<span>\n[example](skip.md)\n</span>', '<custom>\n[example](skip.md)\n</custom>',
                        '<pre>[example](skip.md)</pre>', '<textarea>[example](skip.md)</textarea>'):
            with self.subTest(example=example):
                text = example + '\n\n<span>[visible](file.md)</span>'
                self.assertEqual(markdownlinks.rewrite(text, lambda path: '../' + path),
                                 text.replace('file.md', '../file.md'))
        self.assertEqual([link.target for link in markdownlinks.links('<div>\n\n[doc](file.md)\n\n</div>')], ['file.md'])
        self.assertEqual([link.target for link in markdownlinks.links('说明\n<span>\n[doc](file.md)\n</span>')], ['file.md'])
        self.assertEqual(markdownlinks.links('<div hidden>\n\n[doc](file.md)\n\n</div>'), [])

    def test_reference_definitions_in_containers_keep_original_destination_offsets(self):
        source = ('[first][a] [second][b] [third][c] [inline](<file.md>) [last][two words]\n\n'
                  '> [a]: <one.md>\n>   "ignored [example](sample.md)"\n\n'
                  '- [b]: two.md "ignored"\n'
                  '- 父项\n\n  > [c]:\n  >   <three.md>\n  >   "ignored\n  >   title"\n\n'
                  '> [d]: four.md\n\n"visible"\n\n[two\n  words]: five.md\n'
                  '> [e]: #note\n>   "<span hidden>ignored"\n\n[after](<guide>)\n')
        links, visible = markdownlinks.analyze(source)
        self.assertEqual(len(visible), len(source))
        self.assertNotIn('ignored', visible)
        self.assertIn('"visible"', visible)
        self.assertEqual([link.target for link in links], ['one.md', 'two.md', 'three.md', 'file.md', 'five.md', 'guide'])
        expected = source
        for link in links:
            self.assertEqual(source[link.destination_start:link.destination_end], link.target)
            expected = expected.replace(link.target, '../' + link.target)
        self.assertEqual(markdownlinks.rewrite(source, lambda target: '../' + target), expected)

    def test_lazy_definition_continuation_preserves_first_destination_and_offsets(self):
        for lead, continuation in (('- ', ''), ('1. ', '  '), ('> ', ''), ('> > ', '> '), ('> - ', '> ')):
            with self.subTest(lead=lead):
                source = ('[doc][s]\n\n' + lead + '[s]:\n' + continuation + '<first.md>\n'
                          '"title [literal](skip.md)"\n\n[s]: second.md')
                self.assertEqual(markdownlinks.references(source), {'s': 'first.md'})
                self.assertEqual(markdownlinks.rewrite(source, lambda target: '../' + target),
                                 source.replace('first.md', '../first.md'))
        for stop in ('\n', '## Heading\n', '- next\n', '```\n```\n', '> next\n'):
            source = '[doc][s]\n\n- [s]:\n' + stop + 'next.md\n\n[s]: other.md'
            self.assertEqual(markdownlinks.references(source), {'s': 'other.md'})

    def test_breaks_and_indented_examples_are_relative_to_containers(self):
        for prefix in ('* * *\n\n    ', '- - -\n\n    ', '  _\t_ _\n\n    ',
                       '> - - -\n>\n>     ', '- item\n  * * *\n\n      ', '### 说明\n    ',
                       '<!-- agentsmd:claim run -->\n    ', '[doc]: file.md\n    ',
                       '[doc]:\n  file.md\n    ', '> [doc]: file.md\n>   "title"\n>     ',
                       '说明\n-\n    ', '说明\n--\n    ', '> 说明\n> --\n>     ', '- 说明\n  --\n      '):
            with self.subTest(prefix=prefix):
                self.assertFalse(markdownlinks.links(prefix + '[sample](missing.md)'))
        for prefix in ('文字\n    ', '- 文字\n      ', '> 文字\n>     '):
            with self.subTest(prefix=prefix):
                self.assertEqual([link.target for link in markdownlinks.links(prefix + '[doc](file.md)')], ['file.md'])

    def test_reference_navigation_and_source_evidence_outside_claim_pass_promotion(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        claim = captured['claims'][0]; doc = case.root / claim['document']
        link = next(x for x in markdownlinks.links(doc.read_text()) if x.label.startswith('src/service.py:L'))
        text = doc.read_text()
        text = text[:link.start] + '[' + link.label + '][source]' + text[link.end:]
        doc.write_text(text + '\n[source]: ' + link.target + ' "Source evidence"\n')
        root_doc = case.root / preview['modules'][0]['document']
        child = Path(preview['modules'][1]['document']).name
        with root_doc.open('a') as stream: stream.write('\n[Detailed module][child-guide]\n\n[child-guide]: ' + child + '\n')
        captured = evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success'])
        self.assertEqual(evidence.check(case.root, captured, preview, reports)[0], [])
        artifacts.write_json(artifacts.ledger_path(case.root, preview), captured)
        out, promoted = promotion.promote(case.root, preview, captured, reports)
        final_doc = case.root / promoted['claims'][0]['document']
        self.assertIn('[src/service.py:L1-L3][source]', final_doc.read_text())
        self.assertIn('[source]: src/service.py#L1-L3 "Source evidence"', final_doc.read_text())
        self.assertEqual(promoted['claims'][0]['evidence'], claim['evidence'])
        self.assertEqual(evidence.check(case.root, promoted, out, reports)[0], [])
        result = helper.cli(case, 'verify.py', '--require-reviewed', '--strict', '--json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_changed_reference_definition_cannot_bypass_evidence_or_dead_link_checks(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        doc = case.root / captured['claims'][0]['document']; text = doc.read_text()
        link = next(x for x in markdownlinks.links(text) if x.label.startswith('src/service.py:L'))
        doc.write_text(text[:link.start] + '[' + link.label + '][source]' + text[link.end:] + '\n[source]: ' + link.target + '\n')
        captured = evidence.capture(case.root, captured, reports)
        original_hash = captured['claims'][0]['statement_hash']
        doc.write_text(doc.read_text().replace('[source]: ' + link.target, '[source]: missing.py#L1'))
        self.assertEqual(evidence.blocks(case.root, captured['claims'][0]['document'])['run-success'], captured['claims'][0]['statement'])
        errors, _ = evidence.check(case.root, captured, preview, reports)
        self.assertTrue(any('mismatch' in e or 'anchor' in e for e in errors), errors)
        self.assertEqual(original_hash, captured['claims'][0]['statement_hash'])

    def test_code_example_source_labels_are_not_live_evidence(self):
        from citations import validate_citations
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        statement = '`[missing.py:L99](missing.py#L99)`\n'
        self.assertEqual(validate_citations(case.root, 'AGENTS.md', statement, []), [])
        self.assertTrue(validate_citations(case.root, 'AGENTS.md', statement, [{'path': 'src/service.py', 'line': 1}]))
        self.assertEqual(markdownlinks.links('\\[escaped](missing.py)\n'), [])

    def test_incremental_doc_impact_resolves_references_and_ignores_code_examples(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        case.write('AGENTS.probe.md', '`[src/service.py:L1](src/service.py#L1)`\n[Service][src]\n\n[src]: src/service.py#L1\n')
        affected = diff.affected_docs(case.root, {'src/service.py'})
        self.assertEqual(affected['AGENTS.probe.md'], [(2, 'src/service.py')])

    @unittest.skipUnless(TYPESCRIPT, 'real TypeScript compiler required')
    def test_jsx_ast_excludes_display_text_attributes_and_handlers_but_keeps_outer_code(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        source = ('const emoji = "😀";\nexport function View(input) {\n'
                  ' if (!input) throw new Error("real failure");\n'
                  ' return <div>\nthrow new Error("display text")\n'
                  '<button title="throw Error" onClick={() => { throw Error("handler"); }}>raise Error</button>\n'
                  '</div>;\n}\n')
        case.write('view.tsx', source)
        report = codeindex.scan(case.root, js_parser='typescript', typescript=TYPESCRIPT)
        file = next(f for f in report['files'] if f['path'] == 'view.tsx')
        self.assertTrue(file['candidate_syntax_valid'])
        self.assertEqual(len(file['jsx_ranges']), 1)
        masked = codemask.code_mask('view.tsx', source, file['candidate_exclusions'])
        self.assertEqual(len(masked.splitlines()), len(source.splitlines()))
        self.assertNotIn('display text', masked)
        files = artifacts.file_map([report]); module = {'files': ['view.tsx']}
        self.assertEqual([r['line'] for r in candidates.candidate_refs(case.root, module, files, 'failure')], [3])
        self.assertEqual([r['line'] for r in candidates.candidate_refs(case.root, module, files, 'success')], [4])

    @unittest.skipUnless(TYPESCRIPT, 'real TypeScript compiler required')
    def test_jsx_fragment_same_line_and_javascript_extension_have_no_text_failures(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        for name in ('view.jsx', 'view.tsx', 'view.js'):
            case.write(name, 'export function View() { return <>throw new Error()<span>panic()</span></>; }\n')
        report = codeindex.scan(case.root, js_parser='typescript', typescript=TYPESCRIPT)
        self.assertEqual(report['diagnostics'], [])
        files = artifacts.file_map([report])
        for name in ('view.jsx', 'view.tsx', 'view.js'):
            self.assertEqual(candidates.candidate_refs(case.root, {'files': [name]}, files, 'failure'), [])
            self.assertTrue(candidates.candidate_refs(case.root, {'files': [name]}, files, 'success'))

    def test_jsx_without_reliable_ast_or_invalid_ranges_produces_no_candidates(self):
        helper, case, reports, mapping, ledger, preview, captured = self.preview()
        source = 'export function View() { return <div>throw Error()</div>; }\n'
        case.write('view.tsx', source)
        report = codeindex.scan(case.root, js_parser='regex')
        self.assertEqual(candidates.candidate_refs(case.root, {'files': ['view.tsx']}, artifacts.file_map([report]), 'failure'), [])
        self.assertIsNone(codemask.code_mask('view.tsx', source))
        self.assertIsNone(codemask.code_mask('view.tsx', source, [{'start': True, 'end': 3}]))
        self.assertIsNone(codemask.code_mask('view.tsx', source, [], syntax_valid=False))


if __name__ == '__main__': unittest.main()
