"""Complete publication cannot silently accept sampled module reading."""
import copy
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import artifacts
import completeness
import draft
import evidence
import modules
import promotion
from review import confirm_sections
import test_publication
from test_quality import FEATURE_DESCRIPTION, FEATURE_TABLE


def legacy_errors(text):
    """Keep the read-only compatibility reader covered alongside strict publication."""
    return completeness.section_errors(text, capabilities=[{'id': 'run', 'title': 'Run', 'claims': ['run-success']}],
                                      confirmed_ids={'run-success'})


def with_feature_table(text):
    prefix, marker, rest = text.partition('<!-- agentsmd:content behavior -->')
    _, end, suffix = rest.partition('<!-- agentsmd:endcontent -->')
    return prefix + marker + '\n' + FEATURE_TABLE + '\n' + end + suffix


def publish_capture(case, preview, ledger, reports):
    """Persist an in-memory capture just as evidence.py does before promotion."""
    artifacts.write_json(artifacts.ledger_path(case.root, preview), ledger)
    return promotion.promote(case.root, preview, ledger, reports)


class CompletePublication(unittest.TestCase):
    def helper(self):
        helper = test_publication.Publication()
        self.addCleanup(helper.doCleanups)
        return helper

    def sampled(self, helper):
        case = helper.case()
        case.write('src/other.py', 'def other(): return 2\n')
        reports, mapping, module, ledger = case.fixture()
        case.complete(mapping, module, strict=True)
        mapping['delivery']['mode'] = 'sampled'
        module['review']['scope'] = 'sampled'
        module['review']['reviewed_files'] = ['src/service.py']
        module['review']['capabilities'][0]['status'] = 'pending'
        module['review']['sections']['behavior'] = {'status': 'pending'}
        doc = case.root / module['document']
        doc.write_text(doc.read_text().replace('run 对合法输入返回输入加一。', '待核实：run 的结果尚未完成核对。')
                       .replace('[src/service.py:L1-L3](src/service.py#L1-L3) |', ' |'))
        ledger['claims'][0].update(status='unknown', reason='Partial reading in progress')
        ledger = evidence.capture(case.root, ledger, reports)
        helper.save(case, reports, mapping, ledger)
        preview, claims = draft.generate(case.root, mapping, reports, ledger)
        captured = evidence.capture(case.root, {'claims': claims}, reports)
        artifacts.write_json(case.root / '.agentsmd/drafts/evidence.draft.json', captured)
        return case, reports, mapping, preview, captured

    def test_sampled_preview_is_rejected_by_default_before_any_final_write(self):
        helper = self.helper()
        case, reports, mapping, preview, captured = self.sampled(helper)
        before = helper.final_bytes(case, mapping)
        with self.assertRaisesRegex(ValueError, 'requires delivery.mode=complete'):
            promotion.promote(case.root, preview, captured, reports)
        result = helper.cli(case, 'draft.py', '--promote')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('requires delivery.mode=complete', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertEqual(helper.final_bytes(case, mapping), before)

    def test_explicit_sampled_publication_preserves_partial_reading_and_unknown_claims(self):
        helper = self.helper()
        case, reports, mapping, preview, captured = self.sampled(helper)
        result = helper.cli(case, 'draft.py', '--promote', '--delivery', 'sampled')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        out = artifacts.read_json(case.root / '.agentsmd/modules.json')
        ledger = artifacts.read_json(case.root / '.agentsmd/evidence.json')
        self.assertEqual([m['review'] for m in out['modules']], [m['review'] for m in preview['modules']])
        self.assertEqual(out['delivery']['mode'], 'sampled')
        self.assertEqual(ledger['claims'][0]['status'], 'unknown')
        module = next(m for m in out['modules'] if m['files'])
        self.assertNotIn('src/other.py', module['review']['reviewed_files'])
        self.assertIn('抽样审阅', (case.root / module['document']).read_text())
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'sampled', '--json').returncode, 0)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--json').returncode, 1)

    def assert_sampled_blocked(self, helper, case, mapping, error):
        before = helper.final_bytes(case, mapping)
        path = case.root / '.agentsmd/drafts/modules.draft.json'
        for script, args in [('verify.py', ('--modules', str(path), '--json')), ('draft.py', ('--promote',))]:
            result = helper.cli(case, script, *args, '--delivery', 'sampled')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stdout + result.stderr)
            self.assertEqual(helper.final_bytes(case, mapping), before)

    def test_pending_claims_keep_their_owner_and_registered_aspect(self):
        helper = self.helper()
        case, reports, mapping, preview, captured = self.sampled(helper)
        directory = case.root / '.agentsmd/drafts'
        path = directory / 'evidence.draft.json'
        doc = case.root / captured['claims'][0]['document']
        original = doc.read_text()
        for status, label in [('unknown', '待核实'), ('inferred', '推断')]:
            doc.write_text(original.replace('待核实：run', label + '：run'))
            captured['claims'][0]['status'] = status
            valid = evidence.capture(case.root, captured, reports)
            self.assertEqual(evidence.check(case.root, valid, preview, reports)[0], [])
            for field, value in [('capability', 'other'), ('aspect', 'failure'), ('aspect', None)]:
                with self.subTest(status=status, field=field, value=value):
                    bad = copy.deepcopy(valid)
                    if value:
                        bad['claims'][0][field] = value
                    else:
                        del bad['claims'][0][field]
                    artifacts.write_json(path, bad)
                    self.assert_sampled_blocked(helper, case, mapping, 'claim ownership mismatch')
        artifacts.write_json(path, valid)
        for args in [('--promote', '--delivery', 'sampled'), ('--new-preview', '--out-dir', '.agentsmd/drafts/next')]:
            result = helper.cli(case, 'draft.py', *args)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_sampled_primary_claim_requires_an_active_aspect_assignment(self):
        helper = self.helper()
        case, reports, mapping, preview, captured = self.sampled(helper)
        directory = case.root / '.agentsmd/drafts'
        mp = directory / 'modules.draft.json'
        ep = directory / 'evidence.draft.json'
        aspects = preview['modules'][1]['review']['capabilities'][0]['aspects']
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        original = doc.read_text()
        for status, label in [('unknown', '待核实'), ('inferred', '推断')]:
            doc.write_text(original.replace('待核实：run', label + '：run'))
            claim['status'] = status
            for item, aspect in [(dict(status='pending'), 'configuration'),
                                 (dict(status='pending', claims=['future-success']), 'success'),
                                 (dict(status='not_applicable', reason='无结果', claims=['run-success']), None)]:
                with self.subTest(status=status, item=item, aspect=aspect):
                    aspects['success'] = item
                    if aspect:
                        claim['aspect'] = aspect
                    else:
                        claim.pop('aspect', None)
                    artifacts.write_json(mp, preview)
                    artifacts.write_json(ep, evidence.capture(case.root, captured, reports))
                    self.assert_sampled_blocked(helper, case, mapping, 'claim ownership mismatch')
            aspects['success'] = dict(status='pending', claims=['run-success'])
            claim['aspect'] = 'success'
            valid = evidence.capture(case.root, captured, reports)
            self.assertEqual(evidence.check(case.root, valid, preview, reports)[0], [])
        artifacts.write_json(mp, preview)
        artifacts.write_json(ep, valid)
        result = helper.cli(case, 'draft.py', '--promote', '--delivery', 'sampled')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'sampled', '--json').returncode, 0)

    def test_unreviewed_module_cannot_publish_stale_review_navigation(self):
        helper = self.helper()
        case, reports, mapping, preview, captured = self.sampled(helper)
        path = case.root / '.agentsmd/drafts/modules.draft.json'
        module = next(m for m in preview['modules'] if m['files'])
        module['review'].update(scope='unreviewed', reviewed_files=[])
        doc = case.root / module['document']
        for scope in ('unreviewed', None):
            if not scope:
                del module['review']['scope']
            artifacts.write_json(path, preview)
            self.assert_sampled_blocked(helper, case, mapping, 'generated review status is stale')
            doc.write_text(doc.read_text().replace('抽样审阅，未完成整个模块。', '已登记完整审阅范围；仍须运行交付校验。'))
        result = helper.cli(case, 'draft.py', '--map', str(path))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('待核实：尚未完成实现阅读。', doc.read_text())
        result = helper.cli(case, 'draft.py', '--promote', '--delivery', 'sampled')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'sampled', '--json').returncode, 0)

    def test_pending_claim_ids_are_checked_before_sampled_publication(self):
        helper = self.helper()
        case, reports, mapping, preview, captured = self.sampled(helper)
        path = case.root / '.agentsmd/drafts/modules.draft.json'
        for bad_id, conflict, error in [('invalid id', None, 'invalid claim ID'),
                                       ('future-claim', 'failure', 'duplicate claim ID'),
                                       ('future-claim', 'parent', 'duplicate claim ID')]:
            with self.subTest(conflict=conflict):
                current = copy.deepcopy(preview)
                aspects = current['modules'][1]['review']['capabilities'][0]['aspects']
                aspects['input'] = dict(status='pending', claims=[bad_id])
                if conflict == 'failure':
                    aspects['failure'] = dict(status='pending', claims=[bad_id])
                elif conflict == 'parent':
                    current['modules'][0]['review']['capabilities'] = [
                        dict(id='other', title='其他', aspects=dict(input=dict(status='pending', claims=[bad_id])))]
                artifacts.write_json(path, current)
                self.assert_sampled_blocked(helper, case, mapping, error)
                result = helper.cli(case, 'draft.py', '--map', str(path))
                self.assertIn(error, result.stderr)
        # Distinct, pending IDs can be generated in the following session.
        aspects = preview['modules'][1]['review']['capabilities'][0]['aspects']
        aspects['input'] = dict(status='pending', claims=['future-input'])
        aspects['failure'] = dict(status='pending', claims=['future-failure'])
        artifacts.write_json(path, preview)
        for args in [('--promote', '--delivery', 'sampled'), ('--new-preview', '--out-dir', '.agentsmd/drafts/next')]:
            result = helper.cli(case, 'draft.py', *args)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        claims = artifacts.read_json(path.parent / 'next/evidence.draft.json')['claims']
        self.assertEqual({c['id'] for c in claims}, {'run-success', 'future-input', 'future-failure'})

    def test_sampled_publication_requires_title_for_future_claim_drafts(self):
        helper = self.helper()
        case, reports, mapping, preview, captured = self.sampled(helper)
        path = case.root / '.agentsmd/drafts/modules.draft.json'
        cap = preview['modules'][1]['review']['capabilities'][0]
        cap['aspects']['input'] = dict(status='pending', claims=['future-input'])
        del cap['title']
        artifacts.write_json(path, preview)
        self.assert_sampled_blocked(helper, case, mapping, 'capability needs a title')
        cap['title'] = '单项计算'
        artifacts.write_json(path, preview)
        for args in [('--promote', '--delivery', 'sampled'), ('--new-preview', '--out-dir', '.agentsmd/drafts/next')]:
            result = helper.cli(case, 'draft.py', *args)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        next_doc = path.parent / 'next' / preview['modules'][1]['final_document']
        self.assertIn('单项计算的输入与校验', next_doc.read_text())

    def test_legacy_missing_title_is_repairable_in_a_new_preview(self):
        helper = self.helper()
        case, reports, mapping, preview, captured = self.sampled(helper)
        path = case.root / '.agentsmd/modules.json'
        old = artifacts.read_json(path)
        cap = old['modules'][1]['review']['capabilities'][0]
        del cap['title']
        cap['aspects']['input'] = dict(status='pending', claims=['future-input'])
        artifacts.write_json(path, old)
        before = helper.final_bytes(case, old)
        result = helper.cli(case, 'draft.py', '--new-preview', '--out-dir', '.agentsmd/drafts/repair')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        directory = case.root / '.agentsmd/drafts/repair'
        self.assertIn('待核实：run的输入与校验', (directory / old['modules'][1]['document']).read_text())
        proposed = artifacts.read_json(directory / 'modules.draft.json')
        self.assertNotIn('title', proposed['modules'][1]['review']['capabilities'][0])
        self.assertEqual(helper.final_bytes(case, old), before)

    def test_changing_delivery_flag_or_json_cannot_bypass_incomplete_reading_and_evidence(self):
        helper = self.helper()
        case, reports, mapping, preview, captured = self.sampled(helper)
        before = helper.final_bytes(case, mapping)
        relabeled = copy.deepcopy(preview)
        relabeled['delivery']['mode'] = 'complete'
        for change_scope in (False, True):
            if change_scope:
                for module in relabeled['modules']:
                    if module['files']: module['review']['scope'] = 'complete'
            with self.assertRaises(ValueError) as caught:
                promotion.promote(case.root, relabeled, captured, reports)
            self.assertIn('unconfirmed capability claim', str(caught.exception))
            self.assertIn('every owned source', str(caught.exception))
            self.assertEqual(helper.final_bytes(case, mapping), before)
        with self.assertRaisesRegex(ValueError, 'requires delivery.mode=sampled'):
            promotion.promote(case.root, relabeled, captured, reports, delivery='sampled')
        artifacts.write_json(case.root / '.agentsmd/drafts/modules.draft.json', relabeled)
        result = helper.cli(case, 'draft.py', '--promote', '--delivery', 'complete')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('every owned source', result.stderr)
        self.assertEqual(helper.final_bytes(case, mapping), before)

    def test_completed_preview_requires_refresh_of_sampled_navigation_and_keeps_authored_features(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        module = next(m for m in preview['modules'] if m['files'])
        doc = case.root / module['document']
        authored = doc.read_text().split('<!-- agentsmd:enddraft-navigation -->')[1]
        doc.write_text(doc.read_text().replace('已登记完整审阅范围；仍须运行交付校验。', '抽样审阅，未完成整个模块。'))
        before = helper.final_bytes(case, mapping)
        with self.assertRaisesRegex(ValueError, 'generated review status is stale'):
            promotion.promote(case.root, preview, captured, reports)
        self.assertEqual(helper.final_bytes(case, mapping), before)
        # Updating the current preview, rather than the final map, refreshes status.
        result = helper.cli(case, 'draft.py', '--map', str(case.root / '.agentsmd/drafts/modules.draft.json'))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(doc.read_text().split('<!-- agentsmd:enddraft-navigation -->')[1], authored)
        self.assertNotIn('抽样审阅，未完成整个模块。', doc.read_text())
        self.assertEqual(modules.check(case.root, preview, reports, require_reviewed=True)[0], [])
        self.assertEqual(helper.cli(case, 'draft.py', '--promote').returncode, 0)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict', '--json').returncode, 0)

    def test_status_statistics_and_real_feature_section_are_separate_even_for_legacy_navigation(self):
        helper = self.helper(); case = helper.case()
        reports, mapping, module, ledger = case.fixture()
        module['review']['scope'] = 'sampled'
        # An old managed feature heading contained only status and measured counts.
        doc = case.root / module['document']
        doc.write_text(doc.read_text() + '\n<!-- agentsmd:draft-navigation -->\n## 功能点清单\n抽样审阅，未完成整个模块。\n<!-- agentsmd:enddraft-navigation -->\n')
        preview, claims = draft.generate(case.root, mapping, reports, ledger)
        generated = next(m for m in preview['modules'] if m['id'] == module['id'])
        text = (case.root / generated['document']).read_text()
        navigation = re.search(r'<!-- agentsmd:draft-navigation -->(.*?)<!-- agentsmd:enddraft-navigation -->', text, re.S)[1]
        self.assertIn('## 审阅状态与源码统计', navigation)
        self.assertNotIn('## 功能点清单', navigation)
        self.assertEqual(text.count('## 功能点清单'), 1)
        self.assertTrue(any('behavior' in error for error in completeness.section_errors(text)))
        self.assertTrue(all(c['status'] == 'unknown' for c in claims if c['id'] != 'run-success'))
        self.assertEqual(generated['review']['scope'], 'sampled')

    def test_delivery_option_cannot_change_scope_during_draft_generation(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        before = helper.final_bytes(case, mapping)
        result = helper.cli(case, 'draft.py', '--delivery', 'complete')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('only to --promote', result.stderr)
        self.assertEqual(helper.final_bytes(case, mapping), before)

    def assert_blocked(self, helper, case, mapping, preview, captured, message):
        directory = case.root / preview['preview']['directory']
        artifacts.write_json(directory / 'evidence.draft.json', captured)
        before = helper.final_bytes(case, mapping)
        for script, args in [('verify.py', ('--modules', str(directory / 'modules.draft.json'),
                                            '--delivery', 'complete', '--strict', '--json')),
                             ('draft.py', ('--promote',))]:
            result = helper.cli(case, script, *args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stdout + result.stderr)
        self.assertEqual(helper.final_bytes(case, mapping), before)

    def test_same_line_management_markers_keep_their_original_offsets(self):
        opening, closing = '<!-- agentsmd:claim run -->', '<!-- agentsmd:endclaim -->'
        section = '<!-- agentsmd:section tests -->'
        for left, right in ((opening + ' <!-- agentsmd:claim nested -->', closing),
                            (opening, closing + ' ' + closing),
                            (section + opening, closing + opening + closing)):
            with self.subTest(left=left, right=right), self.assertRaises(ValueError):
                evidence.parse_blocks(left + '\n正文\n' + right, 'guide.md')
        self.assertTrue(completeness.has_section(section + ' <!-- agentsmd:section behavior -->', 'behavior'))
        for example in ('`{}`', '    {}', '```\n{}\n```', '<pre>{}</pre>', '<textarea>{}</textarea>',
                        '正文 <span title="{}">例子</span>', '<!-- note --> <div title="{}"></div>',
                        '[例子](#test "{}")', '![{}](icon.svg)', r'正文 \{}'):
            with self.subTest(example=example):
                body = '正文\n\n' + example.format(opening) + '\n\n' + example.format(closing)
                text = section + ' ' + opening + '\n' + body + '\n<!-- note --> ' + closing
                self.assertEqual(evidence.parse_blocks(text, 'guide.md'), {'run': body + '\n<!-- note --> '})

    def test_second_marker_on_a_line_is_checked_before_publication(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        doc = case.root / captured['claims'][0]['document']
        original = doc.read_text()
        marker = '\n<!-- agentsmd:section tests --> '
        for opening, closing, error in (('claim extra', 'endclaim', 'claim extra missing from ledger'),
                                        ('placeholder tests', 'endplaceholder', 'unfinished draft placeholder')):
            with self.subTest(opening=opening):
                doc.write_text(original + marker + f'<!-- agentsmd:{opening} -->\n正文' +
                               marker + f'<!-- agentsmd:{closing} -->\n')
                self.assert_blocked(helper, case, mapping, preview, captured, error)

    def test_claim_hash_covers_examples_but_ignores_their_markers(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        original = doc.read_text()
        for example in ('    run(-1) -> 0', '<pre>run(-1) -> 0</pre>',
                        '```text\n<!-- agentsmd:endclaim -->\nrun(-1) -> 0\n```',
                        '    <!-- agentsmd:claim example -->\n    run(-1) -> 0\n    <!-- agentsmd:endclaim -->'):
            with self.subTest(example=example):
                body = claim['statement'] + '\n\n' + example
                text = original.replace(claim['statement'], body)
                doc.write_text(text)
                before = evidence.capture(case.root, captured, reports)
                self.assertEqual(before['claims'][0]['statement'], body)
                doc.write_text(text.replace('run(-1) -> 0', 'run(-1) -> 999'))
                self.assert_blocked(helper, case, mapping, preview, before, 'missing or changed Markdown claim')
        current = evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success'])
        _, final = publish_capture(case, preview, current, reports)
        self.assertIn('run(-1) -> 999', final['claims'][0]['statement'])
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_incomplete_review_cannot_supply_both_claim_and_feature(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        original = doc.read_text()
        for note in ('仅抽样复核了主流程，未完成整个模块。', '仅完成抽样审阅，详见审阅状态。',
                     '仅抽样审阅了其中 2/15 个文件，未完成整个模块。', '已审阅 2/15 个文件（约 13.3%）。',
                     '已审阅 2/15 个文件，剩下 13 个未审阅。', '仅抽样审阅，未完成整个模块的分析与验证。',
                     '已审阅 2/15 个文件，剩下的 13 个文件未审阅。', '本模块仅抽样审阅了 2 个文件（占比 13.33%）。',
                     'Only 2 out of 15 files were reviewed.', '已审阅 2/15 个文件（完成率 13%）。',
                     'Only 2 of 15 files reviewed.', '_https://example.org/guide_', '__www.example.org__',
                     '仅完成抽样审阅，详情见 __https://example.org/guide__ 。',
                     '只审阅了其中 2 个文件。', '已完成 2 项抽样审阅，未完成整个模块。'):
            with self.subTest(note=note):
                text = original.replace(claim['statement'].splitlines()[0], note)
                doc.write_text(text.replace(FEATURE_DESCRIPTION, note))
                current = evidence.capture(case.root, captured, reports)
                self.assertTrue(any('behavior' in e for e in
                                    modules.check(case.root, preview, reports, require_reviewed=True)[0]))
                self.assert_blocked(helper, case, mapping, preview, current, 'claim confirmation')

    def test_feature_list_needs_behavior_even_when_a_claim_exists_elsewhere(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        module = next(m for m in preview['modules'] if m['files'])
        doc = case.root / module['document']
        original = doc.read_text()
        desc = FEATURE_TABLE
        for body in ('抽样审阅，未完成整个模块。', '- **审阅状态**：仅完成抽样审阅。',
                     '- run：仅完成抽样审阅，详见 https://example.org/review 。',
                     '- run：详见https://example.org/guide?q=1#run。',
                     '- run：www.example.org/guide',
                     '- run：仅完成抽样审阅，未完成整个模块的功能分析。',
                     '- run：详见入口、测试与验证。', '- run：<https://example.org/guide>',
                     '- run：仅抽样审阅，尚未完成对整个模块的分析。',
                     '- run：本模块只进行了抽样审阅，尚未完成整体分析。',
                     '- run：详见入口和测试。', 'run：详见下文。',
                     'run：目前只看过几个文件，其他部分后续再补。',
                     'run：审阅进度 2/15', 'run：抽样审阅（未完成整个模块）。',
                     'run：尚未审阅', 'run：仅作抽样检查，尚未阅读整个模块。',
                     'run：审阅未完成。', 'run：已阅读全部源码。', 'run：已抽样，尚未完成。',
                     'run：已完成全量审阅。', 'run：抽样审阅，尚未完成整个模块的分析。',
                     'run：已审阅 2 个文件，剩余 13 个文件。', 'run：全部 5 个文件均已审阅。',
                     'run：已完成全模块审阅。', 'run：审阅进度：2/15，剩余 13 个文件。',
                     '- run：**已审阅** 2 个文件，**剩余** 13 个文件。',
                     '- run：仅抽样审阅了 2 个文件，还需审阅 13 个文件。',
                     '| 功能 | 平台 | 文件数 | 符号数 |\n|---|---|---|---|\n| run | Windows Server | `1` | `3` |',
                     'run 计算结果\n===', 'run 计算结果\n---',
                     '| 功能 | 状态 |\n|---|---|\n| run | 已审阅 **2/15** 个文件 |',
                     'run: Code review complete.', 'run: All files reviewed.',
                     '| 功能 | 状态 |\n|---|---|\n| run | 覆盖 100% |',
                     '- _run 校验输入后返回结果。', '- __run 校验输入后返回结果。',
                     'run\n--\n    run 返回输入加一。', 'run\n-\n    run 返回输入加一。',
                     '| 功能 | 状态 |\n|---|---|\n| run | 审阅中 |',
                     '- run\n---\n本文还包含下游模块说明。', '- run\n***\n本文还包含下游模块说明。',
                     '- [x] `run`：已抽查 2 / 15 个源文件（13%）。',
                     'run: Review progress 2/15 (13.3%)', 'run\n> 此表未包含全部功能。',
                     '| 功能 | 状态 |\n|---|---|\n| run | 已审阅 2 / 15 个文件（13%） |',
                     'run: reviewed 2 of 15 source files.', 'run 仅抽样审阅了 2 / 15 个源文件。',
                     '| 能力 | 审阅状态 |\n|---|---|\n| run | 已抽查 2 / 15 个源文件 |',
                     '- [x] **run**：已抽查 2 / 15 个源文件。',
                     '- run\n- 另一个条目描述返回值。', 'run\n\n下一段描述返回值。',
                     '| 能力 | 说明 |\n|---|---|\n| run | |\n| 其他 | 返回结果 |',
                     '- [x] 抽样审阅，未完成整个模块。', '本次仅抽查了入口文件，其他实现尚待审阅。',
                     '- [x] `run`：本次仅抽查了入口文件，其他实现尚待审阅。',
                     '| 事项 | 状态 |\n|---|---|\n| 历史审阅进度 | 部分完成 |',
                     '无关功能会自行运行。<!-- run -->',
                     '### 检查记录 <!-- run -->\n除了几个入口，其他实现都留到下周。',
                     '当前仅抽样审阅了 2 个文件，未覆盖整个模块。', 'Review status: sampled review only.',
                     '抽样审阅，未完成整个模块。\n### 测试与验证\n本地用例尚未运行。',
                     '| 状态 | 范围 |\n| --- | --- |\n| 部分审阅 | 未完成整个模块 |',
                     '[运行结果](#missing)'):
            with self.subTest(body=body):
                doc.write_text(original.replace(desc, body))
                self.assertTrue(any('behavior' in e for e in legacy_errors(doc.read_text())))
                self.assert_blocked(helper, case, mapping, preview, captured, 'behavior')
        # A feature may really perform sampling; a described claim can also be linked.
        for body in ('- [x] `run` 按采样率筛选事件并返回样本。',
                     'run 审阅订单并保存审批结果。', 'run 接收 int | float 并返回输入加一。',
                     'run 抽样 13% 的请求并上传报告。',
                     '### run\n校验输入，返回原值加一。详见[测试与验证](#测试与验证)。',
                     '| 功能 | 审阅状态 |\n|---|---|\n| run 校验输入并返回加一结果，负数抛出异常。 | 已阅读 |',
                     '| 功能 | 状态 |\n|---|---|\n| run | 校验成功后将任务从 pending 改成 running，失败则回滚。 |',
                     '| Feature | Status |\n|---|---|\n| run | Moves the job to running after validation. |',
                     '- **run**\n  对合法输入计算结果，负值触发异常。',
                     '- **run：** 校验输入并返回结果。', '- **`run`：** 校验输入并返回结果。',
                     '- __`run`：__ 校验输入并返回结果。',
                     '- **run:** Validates input and returns a value.',
                     '- **run(value)** 校验输入并返回结果。', '- **run 校验输入并返回结果。**',
                     '1. `run`\n    对合法输入计算结果，负值触发异常。',
                     '`run`\n对合法输入计算结果，负值触发异常。',
                     '| 功能 | 行为 | 审阅状态 |\n|---|---|---|\n| `run` | 接收 int \\| float 并返回结果 | 已核对 |',
                     '[运行结果][result]\n\n[result]: #运行-run'):
            text = original.replace('<!-- agentsmd:claim run-success -->', '## 运行 `run`\n<!-- agentsmd:claim run-success -->')
            doc.write_text(text.replace(desc, body))
            self.assertEqual(legacy_errors(doc.read_text()), [])
        doc.write_text(with_feature_table(doc.read_text()))
        self.assertEqual(helper.cli(case, 'draft.py', '--promote').returncode, 0)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_feature_list_can_bind_a_confirmed_claim_without_repeating_the_capability_name(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        block = '<!-- agentsmd:claim run-success -->\n' + claim['statement'] + '\n<!-- agentsmd:endclaim -->'
        text = doc.read_text().replace(block, '') + '\n' + block
        doc.write_text(text.replace('run 对合法输入返回输入加一。', '合法输入会返回原值加一。'))
        captured = evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success'])
        artifacts.write_json(case.root / '.agentsmd/drafts/evidence.draft.json', captured)
        self.assertEqual(helper.cli(case, 'draft.py', '--promote').returncode, 0)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_feature_link_must_point_to_confirmed_claim_text(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = dict(captured['claims'][0], id='timeout', status='unknown', reason='Execution not observed.')
        doc = case.root / claim['document']
        text = doc.read_text().replace(FEATURE_TABLE, '[超时行为](#超时行为)')
        citation = claim['statement'].splitlines()[-1]
        doc.write_text(text + '\n## 超时行为\n<!-- agentsmd:claim timeout -->\n待核实：超时时是否重试。\n' +
                       citation + '\n<!-- agentsmd:endclaim -->\n')
        captured = evidence.capture(case.root, {'claims': captured['claims'] + [claim]}, reports)
        self.assert_blocked(helper, case, mapping, preview, captured, 'behavior')

    def test_hidden_citations_and_feature_links_do_not_count_for_publication(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        original = doc.read_text().replace('<!-- agentsmd:claim run-success -->',
                                           '## 执行结果\n<!-- agentsmd:claim run-success -->')
        citation = claim['statement'].splitlines()[-1]
        desc = FEATURE_TABLE
        feature = '[运行](#执行结果)'
        for wrapper in ('<span hidden>{}</span>', '<span title="{}">无可点击引用</span>',
                        '<template>{}</template>'):
            with self.subTest(wrapper=wrapper):
                doc.write_text(original.replace(citation, wrapper.format(citation), 1))
                recaptured = evidence.capture(case.root, captured, reports)
                self.assert_blocked(helper, case, mapping, preview, recaptured, 'evidence missing visible citation')
                doc.write_text(original.replace(desc, wrapper.format(feature)))
                self.assert_blocked(helper, case, mapping, preview, captured, 'behavior')
        doc.write_text(original.replace('<!-- agentsmd:claim ', '<div hidden>\n<!-- agentsmd:claim ')
                       .replace('<!-- agentsmd:endclaim -->', '<!-- agentsmd:endclaim -->\n</div>'))
        self.assert_blocked(helper, case, mapping, preview, captured, 'evidence missing visible citation')
        doc.write_text((original + '\n\n<span>' + feature + '</span>')
                       .replace(citation, '<span title="not hidden">' + citation + '</span>', 1))
        current = evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success'])
        publish_capture(case, preview, current, reports)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_confirmed_claim_requires_its_own_visible_explanation(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        module = next(m for m in preview['modules'] if m['files'])
        doc = case.root / module['document']
        original = doc.read_text()
        claim = captured['claims'][0]
        prose, citation = claim['statement'].split('\n')
        label, target = citation.split('](')
        definition = '\n[fixture]: ' + target.removesuffix(')') + '\n'
        ref = label + '][fixture]'
        for body in (citation, '源码证据：' + ref, '<!-- ' + prose + ' -->\n' + citation,
                     '未完成整个模块的分析。详见 https://example.org/review\n' + citation,
                     'https://example.org/guide\n' + citation,
                     'https://example.org/guide?q=one,two;lang=zh\n' + citation,
                     '已检查 `配置.yaml` 和 `user.yaml` 文件。\n' + citation,
                     '已检查 `配置.yaml`、`user.yaml` 文件。\n' + citation,
                     '已审阅 `配置.yaml`、`user.yaml` 和 `job.yaml` 文件。\n' + citation,
                     '仅完成抽样审阅，未完成整个模块的功能分析。\n' + citation,
                     '详见入口、测试与验证。\n' + citation, '<https://example.org/guide>\n' + citation,
                     '仅抽样审阅，尚未完成对整个模块的分析。\n' + citation,
                     '本模块只进行了抽样审阅，尚未完成整体分析。\n' + citation,
                     '已检查 `config.yaml` 文件。\n' + citation,
                     '已审阅，详见入口、测试与验证。\n' + citation,
                     '只检查 `2/15` 个文件。\n' + citation,
                     '详见入口和测试。\n' + citation,
                     '名称 | 文件数 | 符号数\n---|---|---\n`prod` | 1 | 3\n\n' + citation,
                     '[details]: #notes\n  "返回输入值加一。"\n\n' + citation,
                     '[details]: #notes "返回输入\n加一。"\n\n' + citation,
                     '> [details]: #notes\n>   "返回输入值加一。"\n\n' + citation,
                     '- [details]: #notes "返回输入值加一。"\n\n' + citation,
                     '* * *\n\n    run 返回输入加一。\n\n' + citation,
                     'run：尚未审阅\n' + citation,
                     'run：审阅未完成。\n' + citation, 'run：已阅读全部源码。\n' + citation,
                     'run：已完成全部代码审阅。\n' + citation, 'run：已阅读全部源代码。\n' + citation,
                     'run：已审阅 2 个文件，剩余 13 个文件。\n' + citation,
                     'run：已审阅 **2/15** 个文件。\n' + citation,
                     'run：**抽样**审阅，未完成整个模块。\n' + citation,
                     'run：仅抽样审阅了 2 个文件，还需审阅 13 个文件。\n' + citation,
                     '运行结果\n---\n\n' + citation, '运行结果\n===\n\n' + citation,
                     '运行结果\n成功路径\n===\n\n' + citation,
                     '| 业务域 | 文件数 | 符号数 |\n|---|---|---|\n| 支付 | `1` | `3` |\n\n' + citation,
                     '| 业务域 | 文件数 | 符号数 |\n|---|---|---|\n| 支付 | [1](#文件) | [3](#符号) |\n\n' + citation,
                     '| 业务域 | 文件数 | 符号数 |\n|---|---|---|\n| 支付 | 1 | 3 |\n\n' + citation,
                     '| Platform | Files | Symbols |\n|---|---|---|\n| Windows Server | 1 | 3 |\n\n' + citation,
                     'run: Code review complete.\n' + citation,
                     '| 类别 | 文件数 | 符号数 |\n|---|---|---|\n| production | 1 | 3 |\n\n' + citation,
                     'run：覆盖 83.3%。\n' + citation,
                     '| 名称 | 文件 | 符号 |\n|---|---|---|\n| production | 1 | 3 |\n\n' + citation,
                     '| ID | 文件数 | 符号数 |\n|---|---|---|\n| src | 1 | 3 |\n\n' + citation,
                     'run\n--\n    run 返回输入加一。\n\n' + citation,
                     '<span hidden>返回输入值加一。</span>\n' + citation,
                     '&nbsp; &#160; &#xA0; &ZeroWidthSpace;\n' + citation,
                     'run：目前只看过几个文件，其他部分后续再补。\n' + citation,
                     '`' + prose + '`\n' + citation, '| 行为 | 证据 |\n|---|---|\n|  | ' + ref + ' |'):
            with self.subTest(body=body):
                doc.write_text(original.replace(claim['statement'], body) + definition)
                recaptured = evidence.capture(case.root, captured, reports)
                self.assert_blocked(helper, case, mapping, preview, recaptured, 'claim confirmation')
        body = '| 行为 | 证据 |\n|---|---|\n| ' + prose + ' | ' + ref + ' |'
        doc.write_text(original.replace(claim['statement'], body) + definition)
        artifacts.write_json(case.root / '.agentsmd/drafts/evidence.draft.json', evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success']))
        self.assertEqual(helper.cli(case, 'draft.py', '--promote').returncode, 0)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_empty_features_and_claims_fail_before_any_final_write(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        original = doc.read_text()
        for body in ('- run 仅完成抽样审阅，未完成整个模块的深入分析。',
                     '- run 详见下方的功能说明。', '- run(value)', '- **run(value: int, limit: int)**',
                     '- **run**(value)', '- run(value: int) -> int',
                     '| 功能 | 说明 |\n|---|---|\n| run | 无 |',
                     '| 功能 | 说明 |\n|---|---|\n| run | 暂无 |',
                     '| ID | 功能 | 说明 |\n|---|---|---|\n| run | Run task | 已审阅 2/15 个文件。 |',
                     '| 功能 | 说明 | ID |\n|---|---|---|\n| Run task | | `run` |',
                     '- run\n  > ## 业务概览', '- run\n  - ### 输入说明',
                     '- run\n  > 业务概览\n  > ---'):
            with self.subTest(body=body):
                doc.write_text(original.replace(FEATURE_TABLE, body)
                               .replace(claim['statement'].splitlines()[0], body + '\n'))
                current = evidence.capture(case.root, captured, reports)
                self.assertTrue(any('behavior' in e for e in
                                    modules.check(case.root, preview, reports, require_reviewed=True)[0]))
                self.assert_blocked(helper, case, mapping, preview, current, 'claim confirmation')

    def test_feature_cell_with_inline_name_and_behavior_passes_both_publication_checks(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        prose = claim['statement'].splitlines()[0]
        table = '| 功能 | 审阅状态 |\n|---|---|\n| `run` 校验输入。 | 已审阅 |'
        original = doc.read_text()
        for content in (table, table.replace('。', ''), table.replace('`run`', '[run](#单项入口)'),
                        '| ID | 功能 |\n|---|---|\n| run | `run` 校验输入并返回结果。 |',
                        '| ID | 功能 | 说明 |\n|---|---|---|\n| run | Single item | 校验输入并返回结果。 |',
                        '| ID | 功能 | 说明 |\n|---|---|---|\n| run | Run task | 校验输入并返回结果。 |',
                        '| ID | 功能 | 说明 |\n|---|---|---|\n| | run 校验输入并返回结果。 | |',
                        '- run(value) 输入为负数时抛出异常。', '- run 无有效输入时返回空数组。',
                        '- run(value: int) -> int 校验参数后返回输入加一。', '- run(负值抛出异常)',
                        '- run 仅完成抽样审阅，未完成整个模块的深入分析。返回原值加一。',
                        '- run\n  > ## 业务概览\n  > 逐项计算并返回结果。',
                        '- run\n  - ### 输入说明\n    校验输入后返回结果。',
                        '- run\n  > 业务概览\n  > ---\n  > 校验输入后返回结果。',
                        '| 名称 | 说明 | 依赖 |\n|---|---|---|\n| run | 校验输入并返回原值加一。 | 无 |',
                        '| 名称 | 用途 | 依赖 |\n|---|---|---|\n| run | 校验输入并返回原值加一。 | 无 |',
                        '| 功能 | 依赖 |\n|---|---|\n| run | 先调用检查器验证参数，再返回结果。 |',
                        '| 功能 | 依赖 |\n|---|---|\n| run | 调用 `validate()`。 |',
                        '| 功能 | 说明 |\n|---|---|\n| Single item（`run`） | 校验输入并返回结果。 |',
                        '| 功能 | 说明 |\n|---|---|\n| **Single item** (run) | 校验输入并返回结果。 |',
                        table + '\n---', table.replace('|---|---|', '|:-|-:|') + '\n---',
                        table.replace('`run` ', '[`run`](#单项入口)'),
                        '| 功能 | 输入 | 输出 | 业务规则 |\n|---|---|---|---|\n| run | 2 | 3 | 校验输入，结果为原值加一 |',
                        '| Feature | Input | Output | Rule |\n|---|---|---|---|\n| run | 2 | 3 | Increments input |'):
            with self.subTest(content=content):
                doc.write_text(original.replace('<!-- agentsmd:claim run-success -->',
                                                '## 单项入口\n<!-- agentsmd:claim run-success -->')
                               .replace(prose, content + '\n')
                               .replace(FEATURE_TABLE, content))
                captured = evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success'])
                self.assertEqual(legacy_errors(doc.read_text()), [])
                self.assertEqual(evidence.check(case.root, captured, preview, reports)[0], [])
        doc.write_text(with_feature_table(doc.read_text()))
        directory = case.root / preview['preview']['directory']
        artifacts.write_json(directory / 'evidence.draft.json', captured)
        result = helper.cli(case, 'verify.py', '--modules', str(directory / 'modules.draft.json'),
                            '--delivery', 'complete', '--strict')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        promotion.promote(case.root, preview, captured, reports)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_confirmed_claim_requires_rendered_links_outside_raw_html(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        original = doc.read_text()
        citation = claim['statement'].splitlines()[-1]
        label, target = citation.split('](')
        use, definition = label + '][src]', '[src]: ' + target[:-1]
        for invalid in (use + '\n' + definition, '> ' + use + '\n> ' + definition,
                        label + '][ ]\n\n' + label + ']: ' + target[:-1],
                        '<https://example.org/' + citation + '>',
                        '\n<![CDATA[\n' + citation + '\n]]>', '\n<?custom\n' + citation + '\n?>',
                        '\n| 名称 | 证据 |\n|---|---|\n| run | ' + label + '][a\\|b] |\n\n[a\\|b]: ' + target[:-1],
                        '\n- ' + use + '\n' + definition, '\n> ' + use + '\n' + definition,
                        '<!-- 源码 --> ' + citation, '<!--\n源码\n--> ' + citation,
                        '2. 例如\n\n    ' + citation,
                        '\n-\n\n    ' + citation,
                        citation[:-1] + ' "说明\n- 示例")',
                        citation[:-1] + ' <!-- 说明 -->)',
                        citation[:-1] + ' (定位 (run))',
                        use + '\n\n' + definition + ' (A (B\nC)',
                        use + '\n\n' + definition + ' "说明\n功能 | 行为\n---|---\nrun | 校验输入"',
                        '\n| 说明 | 来源 |\n|---|---|\n| run | ' + citation[:-1] + ' "说明 |\n| 后续 | 结尾") |',
                        '` ' + citation[:-1] + ' "`")',
                        label + '][src[run]]\n\n[src[run]]: ' + target[:-1],
                        '\n[说明]: #notes\n<span>\n' + citation + '\n</span>',
                        '- ' + use + '\n  ' + definition, '<pre>\n' + citation + '\n</pre>',
                        '<div>\n' + citation + '\n</div>'):
            with self.subTest(invalid=invalid):
                doc.write_text(original.replace(citation, invalid, 1))
                self.assert_blocked(helper, case, mapping, preview, evidence.capture(case.root, captured, reports),
                                    'evidence missing visible citation')
        for key, other in (('a&b', 'a&amp;b'), ('a-b', r'a\-b')):
            with self.subTest(key=key):
                body = (label + '][' + key + ']\n\n[' + other + ']: ' + target[:-1] +
                        '\n[' + key + ']: ../../src/service.py#L999')
                doc.write_text(original.replace(citation, body, 1))
                self.assert_blocked(helper, case, mapping, preview, evidence.capture(case.root, captured, reports),
                                    'anchor')
        doc.write_text(original.replace(citation, '> ' + use + '\n>\n> ' + definition, 1))
        current = evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success'])
        publish_capture(case, preview, current, reports)
        self.assertIn('[src]: src/service.py#L1-L3', (case.root / ledger['claims'][0]['document']).read_text())
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_quoted_destinations_and_links_after_html_attributes_survive_promotion(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        original = doc.read_text()
        citation = claim['statement'].splitlines()[-1]
        quoted = '> ' + citation.replace('](', '](\n>   ')
        extras = ('<span title="`">字面量</span> {} `run`',
                  '![示例 <span hidden>](https://example.org/image.png)\n\n{}',
                  '[说明][table-note]\n\n[table-note]: #说明\n"看表格\nA | B\n---|---\n1 | {}"',
                  '若 x <limit 且 {} > 0，则停止。', '说明 <span\n\n{}\n\n>',
                  '| 功能 | 证据 |\n|---|---|\n| run | ` |\n| next | {} ` |',
                  '<span title="<!--">说明</span> {} <!-- note -->',
                  '[![图标](https://example.org/badge.svg "示例 <span hidden>")](#notes) {}',
                  '示例片段 ` [x](a.md "`") {} `run`', '> {}')
        for extra in extras:
            with self.subTest(extra=extra):
                link = '[错误分支](../../src/service.py#L999)'
                if extra.startswith('>'):
                    link = link.replace('](', '](\n>   ')
                doc.write_text(original + '\n\n' + extra.format(link))
                self.assert_blocked(helper, case, mapping, preview, captured, '超出源码行数')
        suffix = '\n\n'.join(extra.format('[src/service.py:L2](../../src/service.py#L2)') for extra in extras[:-1])
        doc.write_text(original.replace(citation, quoted, 1) + '\n\n' + suffix)
        updated = evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success'])
        self.assertEqual(evidence.check(case.root, updated, preview, reports)[0], [])
        publish_capture(case, preview, updated, reports)
        final = (case.root / ledger['claims'][0]['document']).read_text()
        self.assertIn(quoted.replace('../../src/', 'src/'), final)
        self.assertIn(suffix.replace('../../src/', 'src/'), final)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_promotion_keeps_line_endings_and_normalizes_claim_hash(self):
        for newline in ('\r\n', '\r', '\n'):
            with self.subTest(newline=newline):
                self.check_promoted_line_endings(newline)

    def check_promoted_line_endings(self, newline):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        doc = case.root / captured['claims'][0]['document']
        raw = doc.read_text().replace('\n', newline).encode('utf-8')
        doc.write_bytes(raw)
        directory = case.root / preview['preview']['directory']
        flags = ('--delivery', 'complete', '--strict')
        result = helper.cli(case, 'verify.py', '--modules', str(directory / 'modules.draft.json'), *flags)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = helper.cli(case, 'draft.py', '--promote')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        final = (case.root / ledger['claims'][0]['document']).read_bytes()
        self.assertEqual(final, raw.replace(b'../../src/', b'src/').replace(b'../../AGENTS.md', b'AGENTS.md'))
        published = artifacts.read_json(case.root / '.agentsmd/evidence.json')
        self.assertEqual(published['claims'], evidence.capture(case.root, published, reports)['claims'])
        result = helper.cli(case, 'verify.py', *flags)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_html_in_link_title_cannot_hide_following_links_from_check_or_relocation(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        doc = case.root / captured['claims'][0]['document']
        prefix = '\n[示例](#说明 "使用 <span hidden> 隐藏元素")。\n\n'
        original = doc.read_text() + prefix
        doc.write_text(original + '[错误分支](../../src/service.py#L999)\n')
        self.assert_blocked(helper, case, mapping, preview, captured, '超出源码行数')
        doc.write_text(original + '[src/service.py:L2](../../src/service.py#L2)\n')
        promotion.promote(case.root, preview, captured, reports)
        final = (case.root / ledger['claims'][0]['document']).read_text()
        self.assertIn(prefix + '[src/service.py:L2](src/service.py#L2)', final)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_multiline_html_comment_does_not_hide_source_links_at_publication(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        doc = case.root / captured['claims'][0]['document']
        comment = '\n<!--\n<pre>\n[示例](missing.md)\n-->\n\n'
        original = doc.read_text() + comment
        doc.write_text(original + '[错误分支](../../src/service.py#L999)\n')
        self.assert_blocked(helper, case, mapping, preview, captured, '超出源码行数')
        doc.write_text(original + '[src/service.py:L2](../../src/service.py#L2)\n')
        promotion.promote(case.root, preview, captured, reports)
        self.assertIn(comment + '[src/service.py:L2](src/service.py#L2)',
                      (case.root / ledger['claims'][0]['document']).read_text())
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_preserve_underscores_in_registered_identifiers_and_strip_paired_emphasis(self):
        caps = [{'id': name} for name in ('run', '_run', '__init__')]
        def missing(entry):
            errors = completeness.section_errors('## 主要功能\n' + entry, capabilities=caps)
            return {e.split()[-1] for e in errors if 'for capability' in e}
        for name in ('_run', '`_run`', '**_run**', '**`_run`**'):
            with self.subTest(name=name):
                self.assertEqual(missing('- ' + name + ' 校验输入。'), {'run', '__init__'})
        self.assertEqual(missing('- `__init__` 完成初始化。'), {'run', '_run'})
        self.assertEqual(missing('- _run_ 返回结果。'), {'_run', '__init__'})
        self.assertFalse(missing('- __run__ 返回结果。\n- _run 校验输入。\n- `__init__` 完成初始化。'))

    def test_source_checks_and_relocation_follow_rendered_markdown(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        original = doc.read_text()
        prefixes = ('说明 \\<span hidden> 表示隐藏元素。', '本节用 ` 表示行内代码。',
                    '<div>\n`\n</div>', '开头 <!-- ` -->')
        for prefix in prefixes:
            with self.subTest(prefix=prefix):
                doc.write_text(original + '\n\n' + prefix + '\n\n[错误分支](../../src/service.py#L999) `run`\n')
                self.assert_blocked(helper, case, mapping, preview, captured, '超出源码行数')

        citation = claim['statement'].splitlines()[-1]
        use = '[src/service.py:L1-L3][s]'
        first = '\n\n<div hidden>\n\n[s]: ../../src/service.py#L999\n\n</div>\n\n'
        second = '[s]: ../../src/service.py#L1-L3'
        text = original.replace(citation, use + first + second, 1)
        doc.write_text(text)
        updated = evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success'])
        self.assert_blocked(helper, case, mapping, preview, updated, 'anchor')
        valid = text.replace('#L999', '#L1-L3').replace('\n\n</div>\n\n' + second,
                                                        '\n\n</div>\n\n[s]: unused.md')
        extra = '\n\n'.join(p + '\n\n[src/service.py:L2](../../src/service.py#L2) `run`' for p in prefixes)
        doc.write_text(valid + '\n\n' + extra + '\n')
        current = evidence.capture(case.root, updated, reports, mapping=preview, confirm=['run-success'])
        publish_capture(case, preview, current, reports)
        final = (case.root / ledger['claims'][0]['document']).read_text()
        self.assertIn('[s]: src/service.py#L1-L3', final)
        self.assertIn('[s]: unused.md', final)
        self.assertIn(extra.replace('../../src/', 'src/'), final)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_business_objects_are_preserved_without_turning_code_examples_into_prose(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        original = doc.read_text()
        for action in ('覆盖 `config.yaml` 文件。', '查看 `job_id` 的状态。', '检查 `config.yaml` 文件。',
                       '查看 `job_id`。', '查看 `config.yaml` 和 `user.yaml`。',
                       '点击提交后保存订单并返回编号。', '返回原值加一。请点击[详情](#主要功能)。',
                       '点击这里提交订单并返回编号。', '按地区计算订单占比并返回统计结果。',
                       'Only 2 out of 15 files were reviewed. Returns the sum of valid inputs.',
                       '已审阅 2/15 个文件，剩下的 13 个文件未审阅。校验输入并返回计算结果。',
                       '已审阅其中 2/15 个文件。输入为负数时抛出异常。', '已审阅 2/15 个文件，返回输入加一。',
                       'Only 2 of 15 files reviewed. Returns the sum.', '详见 __https://example.org/guide__，返回原值加一。',
                       '仅检查 `配置.yaml` 文件。', '只覆盖 `output.json` 和 `results.json` 文件。',
                       '仅检查 `配置.yaml` 与 `user.yaml` 文件。', '仅查看 `服务编号` 的状态。',
                       '仅检查 `配置.yaml`、`user.yaml` 及 `src/参数.yaml` 文件。',
                       '返回原值加一，详见 https://example.org/guide。',
                       '详见https://example.org/help，返回输入加一。',
                       '详见 https://example.org/help,返回输入加一。',
                       '仅检查 `config.yaml` 文件。', '只覆盖 `output.json`。', '仅查看 `job_id` 的状态。',
                       '仅完成抽样审阅，未完成整个模块的功能分析，返回输入加一。',
                       '详见入口、测试与验证，返回原值加一。',
                       '调用入口。详见测试。',
                       '抽样审阅订单并保存结果。', '对请求进行抽样并上报命中记录。',
                       '仅抽样复核了主流程，未完成整个模块。输入为负数时抛出异常。',
                       '请查看订单状态，返回尚未支付的订单。', '检查前 2 个文件。',
                       '审阅进度 2/15，校验输入并返回结果。', '详见入口和测试，返回原值加一。',
                       '覆盖文件。', '查看状态。', '检查文件。', '检查源文件。', '查看当前状态。',
                       '分析源代码。', '查看当前 `job_id` 的状态。', '检查 2 个文件。', '覆盖 1 个文件。'):
            with self.subTest(action=action):
                text = original.replace(FEATURE_DESCRIPTION, action)
                doc.write_text(text.replace(claim['statement'].splitlines()[0], '`run` ' + action))
                current = evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success'])
                preview = confirm_sections(case.root, preview, reports, 'src', ['behavior'], ledger=current)
                self.assertEqual(modules.check(case.root, preview, reports, require_reviewed=True, ledger=current)[0], [])
                self.assertEqual(evidence.check(case.root, current, preview, reports)[0], [])
        artifacts.write_json(case.root / preview['preview']['directory'] / 'modules.draft.json', preview)
        publish_capture(case, preview, current, reports)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_table_identities_and_counts_alone_do_not_explain_a_section(self):
        for table in ('| 名称 | 文件 | 符号 |\n|---|---|---|\n| production | 1 | 3 |',
                      '| 类别 | 文件数 | 符号数 |\n|---|---|---|\n| production | 1 | 3 |',
                      '| 文件 | 类别 | 符号 |\n|---|---|---|\n| 1 | production | 3 |',
                      '| 语言 | 文件数 | 符号数 |\n|---|---|---|\n| Python | 1 | 3 |',
                      '| 模块 | 文件数 | 符号数 |\n|---|---|---|\n| service | 1 | 3 |',
                      '| 类型 | 文件数 | 符号数 |\n|---|---|---|\n| generated | 1 | 3 |',
                      '| Files | Platform | Symbols |\n|---|---|---|\n| 1 | linux | 3 |',
                      '| Platform | Files | Symbols |\n|---|---|---|\n| Windows Server | 1 | 3 |',
                      '| 目录 | 文件数 | 符号数 |\n|---|---|---|\n| 核心模块 | 1 | 3 |',
                      '| 业务域 | 文件数 | 符号数 |\n|---|---|---|\n| 支付 | **1** | _3_ |',
                      '| 源码分组 | 文件 | 符号 |\n|---|---|---|\n| 生产代码 | 1 | 3 |',
                      '| 功能 | 业务域 | 文件 | 符号 |\n|---|---|---|---|\n| run | 支付 | 1 | 3 |',
                      '| Files | Name | Symbols |\n|---|---|---|\n| 1 | service | 4 |',
                      '| ID | 文件数 | 符号数 |\n|---|---|---|\n| src | 1 | 3 |',
                      '| 功能 | 代码行数 | 测试数量 |\n|---|---|---|\n| run | 30 行 | 5 个 |'):
            with self.subTest(table=table):
                self.assertFalse(completeness.has_explanation(table))
                self.assertFalse(completeness.has_explanation(table, completeness.CapabilityNames([{'id': 'run'}])))
                self.assertTrue(any('responsibility' in e for e in
                                    completeness.section_errors('## 职责与目录\n' + table)))
        for table in ('| 语言 | 文件数 | 职责 |\n|---|---|---|\n| Python | 1 | 校验输入并返回结果 |',
                      '| Platform | Files | Description |\n|---|---|---|\n| Windows Server | 1 | Returns input |',
                      '| 序号 | 具体操作 |\n|---|---|\n| 1 | 校验输入并返回结果 |',
                      '| 功能 | 文件数 | 状态 |\n|---|---|---|\n| run | 1 | 校验成功后切换到运行态 |',
                      '| 职责 | 文件数 | 符号数 |\n|---|---|---|\n| 校验输入并返回结果 | 1 | 3 |'):
            self.assertTrue(completeness.has_explanation(table))

    def test_capability_aliases_cannot_supply_each_others_name_or_explanation(self):
        caps = [{'id': 'run', 'title': '计算'}, {'id': 'batch-run', 'title': '批量计算'}]
        def missing(body):
            errors = completeness.section_errors('## 主要功能\n' + body, capabilities=caps)
            return {e.split()[-1] for e in errors if 'for capability' in e}
        for body in ('batch-run 对输入列表批量计算并返回结果列表。', '批量计算返回一组结果。',
                     '### batch-run\n逐项汇总。\n#### 依赖 [run](#单项入口)\n按批次展开输入列表。',
                     '### batch-run\n#### 依赖 `run`\n汇总每个输入的结果。',
                     '### batch-run\n#### 调用 run\n汇总每个输入的结果。',
                     '| 功能 | 说明 |\n|---|---|\n| batch-run | 逐项处理。 |\n| 其他：调用 run | 输出列表。 |',
                     '| 功能 | 说明 |\n|---|---|\n| batch-run | 逐项处理。 |\n| 其他（调用 run） | 输出列表。 |',
                     '| 功能 | 说明 |\n|---|---|\n| batch-run | 逐项处理。 |\n| 其他：调用（run） | 输出列表。 |',
                     '| 功能 | 说明 |\n|---|---|\n| batch-run | 逐项处理。 |\n| `other` 调用 `run` | 返回列表。 |',
                     '| ID | 功能 | 说明 |\n|---|---|---|\n| batch-run | 批量计算 | 汇总。 |\n| other | 依赖 run | 校验。 |',
                     '### batch-run\n接收输入列表并返回结果。', 'batch-run 逐项调用 run 并汇总。',
                     'batch-run 对列表中的每项调用\nrun 并将所有结果汇总为数组。',
                     'batch-run 对列表中的每项调用\n`run` 并将所有结果汇总为数组。',
                     '- batch-run 对列表进行批处理。\n  - 每项调用 run，汇总返回值。',
                     '- batch-run 对列表进行批处理。\n\n  每项调用 run，汇总返回值。',
                     '- batch-run 对列表进行批处理。\n\n    每项调用 `run`，汇总返回值。',
                     '- batch-run 对列表进行批处理。\n  > 每项调用 run，汇总返回值。',
                     '- `batch-run`\n\n  每项调用 `run`，汇总返回值。',
                     '1. batch-run 处理列表。\n   - 处理输入。\n\n     每项调用 run，汇总结果。',
                     '- batch-run\n  - 每项调用 `run`，汇总返回值。',
                     '1. batch-run 处理列表。\n\n   1. 依赖 run 计算单项。\n   2. 返回数组。',
                     '| 功能 | 说明 |\n|---|---|\n| batch-run | 批量处理。 |\n| | 每项调用 run，汇总返回值。 |',
                     '| 功能 | 说明 |\n|---|---|\n| batch-run | 批量处理。 |\n| 其他 | 依赖 run 处理列表。 |',
                     '`batch-run` 返回一组结果。'):
            with self.subTest(body=body):
                self.assertEqual(missing(body), {'run'})
        for body in ('run、batch-run', 'run 和 batch-run', '- **run**\n- `batch-run`', 'other.run 返回结果。',
                     'other:run 返回结果。', 'other::run 返回结果。', 'other-run 返回结果。', 'run_extra 返回结果。'):
            with self.subTest(body=body):
                self.assertEqual(missing(body), {'run', 'batch-run'})
        self.assertFalse(missing('- **run**\n  返回一项结果。\n- 批量计算返回一组结果。'))
        self.assertFalse(missing('### batch-run\n逐项汇总。\n#### [run](#单项入口)\n返回单项结果。'))
        self.assertFalse(missing('| 功能 | 说明 |\n|---|---|\n| 批量计算：逐项调用 run | |\n| run 返回单项结果 | |'))
        self.assertFalse(missing('batch-run 返回结果数组。\nrun 返回单项结果。'))
        self.assertFalse(missing('| 说明 | 功能 |\n|---|---|\n| 调用 run 后返回数组。 | batch-run |\n| 返回单项结果。 | run |'))
        self.assertFalse(missing('| Behavior | Feature |\n|---|---|\n| Calls run. | `batch-run` |\n| Returns one value. | run |'))
        self.assertFalse(missing('| 功能 | 说明 |\n|---|---|\n| 单项（`run`） | 返回单项结果。 |\n| 多项 (batch-run) | 返回数组。 |'))
        self.assertFalse(missing('- 计算入口如下\n  - run 返回单项结果。\n  - batch-run 返回数组。'))
        self.assertFalse(missing('- batch-run\n  - 每项调用 run，汇总返回值。\n- run 返回单项结果。'))
        self.assertFalse(missing('- batch-run\n\n  每项调用 run，汇总结果。\n\nrun 返回单项结果。'))
        caps[1]['title'] = '计算'
        self.assertEqual(missing('计算返回单个结果。'), {'run', 'batch-run'})
        self.assertFalse(missing('- run 返回一项结果。\n- batch-run 返回多项结果。'))
        self.assertFalse(missing('| 功能 | ID | 核心行为与输出 |\n|---|---|---|\n'
                                 '| 计算 | `run` | 返回单个结果。 |\n| 计算 | batch-run | 逐项调用 run 并返回数组。 |'))
        self.assertFalse(missing('- 计算（run）返回一项结果。\n- 计算（batch-run）返回多项结果。'))

    def test_claim_and_section_link_cannot_also_document_a_dependency(self):
        caps = [{'id': 'run', 'title': '计算', 'claims': ['single']},
                {'id': 'batch-run', 'title': '批量计算', 'claims': ['batch']}]
        block = '<!-- agentsmd:claim batch -->\n逐项调用 run，返回结果数组。\n<!-- agentsmd:endclaim -->'
        for entry in (block, '- [批量计算](#批量入口) 逐项调用 run，返回结果数组。',
                      '- [批量计算][detail]\n  逐项调用 `run` 并汇总。\n\n[detail]: #批量入口',
                      '| 功能 | 行为 |\n|---|---|\n| [批量计算](#批量入口) | 调用 run 并汇总。 |'):
            with self.subTest(entry=entry):
                detail = '' if entry == block else '\n## 批量入口\n### 成功返回\n' + block
                def missing(other):
                    text = '## 主要功能\n' + other + entry + detail
                    errors = completeness.section_errors(text, capabilities=caps, confirmed_ids={'batch'})
                    return {e.split()[-1] for e in errors if 'for capability' in e}
                self.assertEqual(missing(''), {'run'})
                self.assertFalse(missing('- run 返回输入加一。\n\n'))

    def test_feature_links_resolve_only_their_own_capability(self):
        caps = [{'id': 'run', 'title': '计算', 'claims': ['single']},
                {'id': 'batch-run', 'title': '批量计算', 'claims': ['batch']}]
        details = ('\n\n## 入口详情\n### 单项入口\n'
                   '<!-- agentsmd:claim single -->\n返回输入加一。\n<!-- agentsmd:endclaim -->\n'
                   '### 批量入口\n#### 成功返回\n'
                   '<!-- agentsmd:claim batch -->\n逐项调用 run，返回数组。\n<!-- agentsmd:endclaim -->\n')
        def missing(body):
            errors = completeness.section_errors('## 功能点清单\n' + body + details,
                                                 capabilities=caps, confirmed_ids={'single', 'batch'})
            return {e.split()[-1] for e in errors if 'for capability' in e}
        for entry in ('- run：[详情](#入口详情)', '- [run](#入口详情)', '### run\n[详情](#入口详情)',
                      '| ID | 功能 |\n|---|---|\n| run | Single item [详情](#单项入口) |',
                      '- run：见[单项](#单项入口)、[批量](#批量入口)',
                      '- run 对输入加一。\n- batch-run：见[单项依赖](#单项入口)',
                      '### run\n校验输入，返回原值加一。详见[测试与验证](#测试与验证)。',
                      '### run\n#### 输入\n校验输入，返回原值加一。详见[测试与验证](#测试与验证)。',
                      '| 功能 | 说明 |\n|---|---|\n| run | [详情](#入口详情) |'):
            with self.subTest(entry=entry):
                self.assertEqual(missing(entry), {'batch-run'})
        for entry in ('- run：[详情](#批量入口)\n- batch-run：[详情](#单项入口)',
                      '| ID | 功能 |\n|---|---|\n| run | Single item [详情](#批量入口) |',
                      '- **run：详见[详情](#批量入口)**\n- **batch-run：详见[详情](#单项入口)**',
                      '- __run：详见[详情](#批量入口)__\n- __batch-run：详见[详情](#单项入口)__',
                      '- **`run`：详见[详情](#批量入口)**\n- **`batch-run`：详见[详情](#单项入口)**',
                      '- **run：详见\n  [详情](#批量入口)**\n- **batch-run：详见\n  [详情](#单项入口)**',
                      '- **[run](\n  #批量入口)：**\n- **[batch-run](\n  #单项入口)：**',
                      '- **[run](\n  #批量入口\n  "详情")：**\n- **[batch-run](\n  #单项入口\n  )：**',
                      '- **[run](#批量入口)\n  ：** 详见[测试](#测试与验证)\n- **[batch-run](#单项入口)：**',
                      '> **[run](#批量入口)**\n>\n> **[batch-run](#单项入口)**',
                      '- run：详见[入口](#批量入口)、测试与验证。\n- batch-run：详见：入口和测试。',
                      '- **[run](#批量入口)：** 详见[测试](#测试与验证)\n- **[batch-run](#单项入口)：** 详见[测试](#测试与验证)',
                      '- __[run](#批量入口):__\n- *[batch-run](#单项入口)：*',
                      '- ~~**[run](#批量入口)**~~\n- **[batch-run](#单项入口) 详见[测试](#测试与验证)**',
                      '- run：详见入口和测试。\n- batch-run：详见下文。',
                      '- run：详见「[批量计算](#批量入口)」。\n- batch-run：详情请见[计算](#单项入口)',
                      '说明 | 功能\n---|---\n需要 [run](#单项入口) 提供校验。',
                      '- **[run](#批量入口)**\n- **[batch-run](#单项入口)**',
                      '- __[run](#批量入口)__\n- *[批量计算][s]*\n\n[s]: #单项入口',
                      '| 功能 | 说明 |\n|---|---|\n| **[run](#批量入口)** | |\n| **[batch-run](#单项入口)** | |',
                      '- [详情](#单项入口)、[详情](#批量入口)',
                      '- [单项详情](#单项入口)\n\n  [批量详情](#批量入口)',
                      '- [单项详情](#单项入口)\n  > [批量详情](#批量入口)',
                      '1. [单项详情](#单项入口)\n\n   参见[批量详情](#批量入口)',
                      '### run\n#### 测试与验证\n本地执行通过。',
                      '### run\n### 其他说明\n检查输入并返回结果。',
                      '- run：[详情](#批量入口)（已确认）\n- batch-run：[详情](#单项入口)（已确认）',
                      '- run：[批量入口](#批量入口)（测试与验证）。\n- batch-run：[单项入口](#单项入口)（测试与验证）。',
                      '- run：[详情](#批量入口)（入口）\n- batch-run：[详情](#单项入口)（入口）',
                      '- run：[详情](#批量入口)（入口链接）\n- batch-run：[详情](#单项入口)（入口链接）',
                      '- run：See [details](#批量入口) for more information.\n- batch-run：见[详情](#单项入口)',
                      '- [计算](#批量入口)\n- [批量计算](#单项入口)', '[详情](#入口详情)',
                      '| 功能 | 说明 |\n|---|---|\n| run | [详情](#批量入口) |\n| batch-run | [详情](#单项入口) |'):
            with self.subTest(entry=entry):
                self.assertEqual(missing(entry), {'run', 'batch-run'})
        for hint in ('请见', '请参见', '请参考', '详情见', '详情请见', '参见下文', 'please see', 'see',
                     '请查看', '查看', '请点击查看', '请查看下方说明', '请查看详情', '点击', '请点击', '请点击下方链接', 'click',
                     '请点击这里查看', '点击此处查看', '更多信息请见', '请跳转到', '请阅读', 'Click here for '):
            with self.subTest(hint=hint):
                swapped = f'- run：{hint}[详情](#批量入口)\n- batch-run：{hint}[详情](#单项入口)'
                self.assertEqual(missing(swapped), {'run', 'batch-run'})
                correct = f'- run：{hint}[详情](#单项入口)\n- batch-run：{hint}[详情](#批量入口)'
                self.assertFalse(missing(correct))
        for hint, connector in (('详见', '和'), ('请见', '及'), ('详见', '以及'), ('please see ', ' and '),
                                ('参见', ' / '), ('详见', '／'), ('please see ', '/'), ('请见', ' & '),
                                ('详见', '及其'), ('参见', ' → ')):
            with self.subTest(hint=hint, connector=connector):
                entry = f'{hint}[详情](#{{}}){connector}[测试](#测试与验证)。'
                swapped = '- run：' + entry.format('批量入口') + '\n- batch-run：' + entry.format('单项入口')
                self.assertEqual(missing(swapped), {'run', 'batch-run'})
        for entry in ('- batch-run 计算列表。\n  - 每项调用 [run](#单项入口)，汇总结果。',
                      '- batch-run 逐项处理输入。\n  - [依赖 run](#单项入口) 校验单个元素。',
                      '### batch-run\n逐项调用 run，返回数组。详见[单项入口](#单项入口)。'):
            self.assertEqual(missing(entry), {'run'})
        for name in ('', '其他', '未知能力'):
            with self.subTest(name=name):
                for heading in ('功能', '`功能`', '`ID`'):
                    row = f'| {heading} | 说明 |\n|---|---|\n| batch-run | 批量变换。 |\n'
                    self.assertEqual(missing(row + f'| {name} | 需要 [run](#单项入口) 提供校验。 |'), {'run'})
                self.assertEqual(missing('| 说明 | ID |\n|---|---|\n| [详情](#单项入口) | ' + name + ' |'),
                                 {'run', 'batch-run'})
        for entry in ('- run：[详情](#单项入口)\n- batch-run：[详情](#批量入口)',
                      '- run：请点击[详情](#单项入口)\n- batch-run：点击[详情](#批量入口)',
                      '- **run：详见[详情](#单项入口)**\n- __batch-run：详见[详情](#批量入口)__',
                      '- **run：详见[详情](#入口详情)**\n- **batch-run：详见[详情](#入口详情)**',
                      '- **[run](\n  #单项入口)：**\n- **[batch-run](\n  #批量入口)：**',
                      '- **[run](\n  #单项入口\n  "详情")：**\n- **[batch-run](\n  #批量入口\n  )：**',
                      '- __[run](#单项入口)\n  ：__ 详见[测试](#测试与验证)\n- **[batch-run](#批量入口)：**',
                      '- run 对输入加一。\n  - **[批量计算](#批量入口)：** 处理输入集合。',
                      '- **[run](#单项入口)：**\n- __[batch-run](#批量入口):__',
                      '| 说明 | 功能 |\n|---|---|\n| 逐项处理 | batch-run |\n> run 返回单个结果。',
                      '| 说明 | 功能 |\n|---|---|\n| 逐项处理 | batch-run |\n> [计算](#单项入口)',
                      '- run 对输入加一。\n  - **[批量计算](#批量入口)**',
                      '- run 对输入加一。\n  - [x] __[批量计算](#批量入口)__',
                      '功能 | 说明\n---|---\n**[run](#单项入口)**\n**[batch-run](#批量入口)**',
                      '| 功能 | 说明 |\n|---|---|\n| **[run](#单项入口)** | |\n| _[batch-run](#批量入口)_ | |',
                      '- run：参见[计算](#单项入口) / [测试](#测试与验证)\n- batch-run 返回数组。',
                      '- run 对输入加一。\n- batch-run：见[单项依赖](#单项入口)、[批量处理](#批量入口)',
                      '- run 对输入加一。\n- batch-run：见[批量处理](#批量入口)、[单项依赖](#单项入口)',
                      '- run 对输入加一。\n  - [批量计算](#批量入口)',
                      '- run 对输入加一。\n  - [x] [批量计算](#批量入口)',
                      '- [单项详情](#单项入口)\n\n- [批量详情](#批量入口)',
                      '- [单项详情](#单项入口)\n\n  - [批量详情](#批量入口)',
                      '- run：见[测试](#测试与验证)\n\n  [详情](#单项入口)\n- batch-run 返回数组。',
                      '- [单项详情](#单项入口)\n\n  [再次说明](#单项入口)\n- batch-run 返回数组。',
                      '| 功能 | 状态 |\n|---|---|\n| run | 返回输入加一。 |\n| batch-run | [详情](#批量入口) |',
                      '| 功能 | 说明 |\n|---|---|\n| run | 返回单项结果。 |\n'
                      '| [批量计算](#单项入口) | 另见[详情](#批量入口) |',
                      '- run：[详情](#入口详情)\n- batch-run：[详情](#入口详情)',
                      '- [详情](#单项入口)\n- [详情](#批量入口)',
                      '- [计算](#单项入口)\n- [批量计算][many]\n\n[many]: #批量入口'):
            with self.subTest(entry=entry):
                self.assertFalse(missing(entry))

    def test_dependency_tables_cannot_bind_a_separate_feature(self):
        caps = [{'id': 'run', 'claims': ['single']}, {'id': 'batch-run'}]
        details = '\n\n## 单项入口\n<!-- agentsmd:claim single -->\n返回一个值。\n<!-- agentsmd:endclaim -->'
        for owner in ('### batch-run\n逐项汇总。\n\n', '- batch-run 逐项汇总。\n\n', 'batch-run 逐项汇总。\n\n'):
            for name in ('run', '`run`', '[run](#单项入口)'):
                with self.subTest(owner=owner, name=name):
                    body = '## 功能点清单\n' + owner + f'| 依赖 | 用途 |\n|---|---|\n| {name} | 获取单项结果。 |'
                    errors = completeness.section_errors(body + details, capabilities=caps, confirmed_ids={'single'})
                    self.assertEqual([e.split()[-1] for e in errors if 'for capability' in e], ['run'])
        body = '## 功能点清单\n### batch-run\n| 依赖 | 用途 |\n|---|---|\n| run | 逐项汇总结果。 |'
        errors = completeness.section_errors(body, capabilities=caps)
        self.assertEqual([e.split()[-1] for e in errors if 'for capability' in e], ['run'])

    def test_dependency_headings_scope_generic_table_columns(self):
        caps = [{'id': 'run'}, {'id': 'batch-run'}]
        base = '## 功能点清单\n### batch-run\n逐项汇总。\n'
        for heading in ('#### 依赖清单', '#### 依赖关系列表\n##### 内部调用', '#### Dependencies'):
            for column in ('名称', 'ID', 'Name'):
                with self.subTest(heading=heading, column=column):
                    table = f'\n| {column} | 用途 |\n|---|---|\n| run | 获取单项结果。 |'
                    errors = completeness.section_errors(base + heading + table, capabilities=caps)
                    self.assertEqual([e.split()[-1] for e in errors if 'for capability' in e], ['run'])
                    text = base + heading + table + '\n### 其他功能' + table
                    self.assertFalse(any('behavior' in e for e in completeness.section_errors(text, capabilities=caps)))
        text = base + '| 名称 | 依赖关系 |\n|---|---|\n| run | 校验列表元素。 |'
        self.assertTrue(any('for capability run' in e for e in completeness.section_errors(text, capabilities=caps)))
        for operation in ('调用检查器验证参数。', '从 Redis 获取订单详情。', 'Calls a validator to check the input.',
                          '先调用检查器验证参数，再返回结果。', '委托校验器校验输入，失败时抛出异常。',
                          '从 `Redis` 获取订单详情。', '校验输入并调用服务。', '读取 Redis 中的记录并返回。',
                          '先调用 `validate()`，再写入缓存。', 'First calls the validator, then returns the result.'):
            text = base + f'| 功能 | 依赖 |\n|---|---|\n| run | {operation} |'
            self.assertFalse(any('behavior' in e for e in completeness.section_errors(text, capabilities=caps)))
        for label in ('输入校验器', '身份验证服务', 'Redis、验证服务', '请求服务', 'Write Cache',
                      '访问控制服务', '调用链服务', '调用链', '访问控制', '调用方', '访问控制服务。'):
            text = base + f'| 功能 | 依赖 |\n|---|---|\n| run | {label} |'
            self.assertTrue(any('for capability run' in e for e in completeness.section_errors(text, capabilities=caps)))
        for label in ('依赖名称', '依赖组件', '依赖方', '依赖库', '依赖（可选）', '依赖说明', 'External Dependencies',
                      '依赖描述', '依赖信息', '依赖链', '外部依赖详情', '依赖服务名称', 'Dependency Description'):
            with self.subTest(label=label):
                text = base + f'| 功能 | 说明 | {label} |\n|---|---|---|\n| run | 仅抽样审阅。 | Redis |'
                self.assertTrue(any('for capability run' in e for e in completeness.section_errors(text, capabilities=caps)))
        for columns in ('名称 | 行为 | 依赖', 'ID | 核心行为与输出 | 依赖模块', 'Name | Behavior | Dependencies',
                        '名称 | 说明 | 依赖', '名称 | 描述 | 依赖', 'ID | 处理 | 依赖', '名称 | 核心逻辑 | 依赖',
                        'Name | Description | Dependencies', '名称 | 用途 | 依赖', 'Name | Purpose | Dependencies'):
            with self.subTest(columns=columns):
                table = f'| {columns} |\n|---|---|---|\n| run | 对合法输入加一并返回结果。 | 无 |'
                self.assertFalse(any('behavior' in e for e in completeness.section_errors(base + table, capabilities=caps)))
                child = base + '#### 依赖清单\n' + table
                self.assertTrue(any('for capability run' in e for e in completeness.section_errors(child, capabilities=caps)))
                empty = base + table.replace('对合法输入加一并返回结果。', '')
                self.assertTrue(any('for capability run' in e for e in completeness.section_errors(empty, capabilities=caps)))

    def test_dependency_names_and_display_titles_cannot_explain_features_or_claims(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        original = doc.read_text()
        for table in ('| 功能 | 说明 | 依赖 |\n|---|---|---|\n| run | 仅抽样审阅，未完成整个模块。 | 无 |',
                      '| 功能 | 说明 | 依赖描述 |\n|---|---|---|\n| run | 仅抽样审阅，未完成整个模块。 | Redis |',
                      '| 功能 | 依赖 |\n|---|---|\n| run | 访问控制服务 |',
                      '| 功能 | 依赖 |\n|---|---|\n| run | 调用链服务 |',
                      '| 功能 | 说明 |\n|---|---|\n| Single item（`run`） | 已审阅 2/15 个文件。 |',
                      '| 功能 | 说明 |\n|---|---|\n| **Single item** (run) | 仅抽样审阅。 |',
                      '| 功能 | 描述 | 依赖 |\n|---|---|---|\n| run | [详情](#测试与验证) | Redis |',
                      '| 功能 | 依赖 |\n|---|---|\n| run | Redis |',
                      '| 功能 | 依赖 |\n|---|---|\n| run | 无 |',
                      '| ID | 功能 |\n|---|---|\n| run | Single item |',
                      '| ID | 功能 |\n|---|---|\n| run | 单项 计算 |',
                      '| ID | 功能 | 说明 |\n|---|---|---|\n| run | Single item（`run`） | 已审阅 2/15 个文件。 |'):
            with self.subTest(table=table):
                doc.write_text(original.replace(claim['statement'].splitlines()[0], table + '\n')
                               .replace(FEATURE_TABLE, table))
                current = evidence.capture(case.root, captured, reports)
                self.assertTrue(any('behavior' in e for e in
                                    modules.check(case.root, preview, reports, require_reviewed=True)[0]))
                self.assert_blocked(helper, case, mapping, preview, current, 'claim confirmation')

    def test_qualified_display_name_takes_priority_over_a_different_title_prefix(self):
        caps = [{'id': 'run', 'title': '计算'}, {'id': 'batch-run', 'title': '批量计算'}]
        def missing(body):
            errors = completeness.section_errors('## 主要功能\n' + body, capabilities=caps)
            return {e.split()[-1] for e in errors if 'for capability' in e}
        for title in ('计算列表（`batch-run`）', 'Run batch (batch-run)', '**计算列表**（batch-run）',
                      '[计算列表](#入口)（`batch-run`）'):
            with self.subTest(title=title):
                row = f'| 功能 | 说明 |\n|---|---|\n| {title} | 遍历输入并返回列表。 |'
                self.assertEqual(missing(row + '\n| batch-run | 批量处理。 |'), {'run'})
                self.assertFalse(missing(row + '\n| run | 返回单项结果。 |'))
                for value, expected in (('run', {'batch-run'}), ('', {'run'}), ('other', {'run', 'batch-run'})):
                    self.assertEqual(missing(f'功能 | ID | 说明\n---|---|---\n{title} | {value} | 处理输入。'), expected)

    def test_explicit_table_id_takes_priority_over_the_feature_title(self):
        caps = [{'id': 'run', 'title': '计算'}]
        for value in ('other', '`other`', '[other](https://example.org)', '[other](#入口)', '**`other`**',
                      '<https://example.org/other>', '<other@example.org>', '**<other@example.org>**',
                      'run', '`run`', '[run](#入口)', '**`run`**', ''):
            with self.subTest(value=value):
                text = f'## 主要功能\n功能 | ID | 说明\n---|---|---\n计算 | {value} | 返回一个值。'
                errors = completeness.section_errors(text, capabilities=caps)
                self.assertEqual(any('for capability run' in e for e in errors), 'other' in value)

    def test_table_binding_keeps_original_columns_when_inline_content_is_masked(self):
        caps = [{'id': 'run', 'claims': ['single']}, {'id': 'batch-run'}]
        details = ('\n\n## 单项入口\n<!-- agentsmd:claim single -->\n返回一个值。\n<!-- agentsmd:endclaim -->')
        for header in ('**`功能`**', '[功能](#主要功能)', '[**`ID`**][column]', '<b>功能</b>',
                       '功`能`', '功[能](#主要功能)', '功<!-- 说明 -->能', r'功能\|ID', '功能 / ID'):
            with self.subTest(header=header):
                body = (f'## 主要功能\n| {header} | 说明 |\n|---|---|\n| batch-run | 批量处理。 |\n'
                        '| 其他 | [run](#单项入口) 提供校验。 |' + details + '\n[column]: #主要功能\n')
                errors = completeness.section_errors(body, capabilities=caps, confirmed_ids={'single'})
                self.assertEqual([e.split()[-1] for e in errors if 'for capability' in e], ['run'])
                self.assertFalse(any('behavior' in e for e in completeness.section_errors(
                    body.replace('| 其他 |', '| run |'), capabilities=caps, confirmed_ids={'single'})))
        for other in ('`other`', '[其他](https://example.org)', '<span hidden>其他</span>', '![其他](icon.svg)',
                      '`other` run', '`other` [run](#单项入口)', '[其他](https://example.org) [run](#单项入口)'):
            for description in ('调用 run 并汇总。', '[run](#单项入口) 提供校验。'):
                with self.subTest(other=other, description=description):
                    body = ('## 功能点清单\n功能 | 说明\n---|---\nbatch-run | 批量处理。\n'
                            + other + ' | ' + description + details)
                    errors = completeness.section_errors(body, capabilities=caps, confirmed_ids={'single'})
                    self.assertEqual([e.split()[-1] for e in errors if 'for capability' in e], ['run'])
        body = ('## 功能点清单\n说明 | 功能\n---|---\n`example` | **[run](#单项入口)：**\n'
                '逐项处理 | batch-run' + details)
        self.assertFalse(any('behavior' in e for e in completeness.section_errors(
            body, capabilities=caps, confirmed_ids={'single'})))

    def test_nested_list_fence_does_not_hide_subsequent_source_links(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        doc = case.root / captured['claims'][0]['document']
        example = '\n- 父项\n  - ```md\n    [示例](missing.py)\n    ```\n\n'
        original = doc.read_text() + example
        doc.write_text(original + '[错误分支](../../src/service.py#L999)\n')
        self.assert_blocked(helper, case, mapping, preview, captured, '超出源码行数')
        doc.write_text(original + '[src/service.py:L2](../../src/service.py#L2)\n')
        promotion.promote(case.root, preview, captured, reports)
        final = (case.root / ledger['claims'][0]['document']).read_text()
        self.assertIn(example + '[src/service.py:L2](src/service.py#L2)', final)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_indented_paragraph_links_relocate_but_code_after_breaks_stays_literal(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        doc = case.root / captured['claims'][0]['document']
        examples = '\n* * *\n\n    [示例](missing.py)\n\n- - -\n\n    [示例](../../src/service.py)\n\n'
        original = doc.read_text() + examples
        real = '[src/service.py:L2](../../src/service.py#L2)'
        paragraphs = ('负数分支请见\n    ', '- 负数分支请见\n      ')
        for paragraph in paragraphs:
            with self.subTest(paragraph=paragraph):
                doc.write_text(original + paragraph + '[错误分支](../../src/service.py#L999)\n')
                self.assert_blocked(helper, case, mapping, preview, captured, '超出源码行数')
        visible = '\n\n'.join(prefix + real + ' 。' for prefix in paragraphs)
        doc.write_text(original + visible)
        promotion.promote(case.root, preview, captured, reports)
        final = (case.root / ledger['claims'][0]['document']).read_text()
        self.assertIn(examples + visible.replace('../../src/', 'src/'), final)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_review_notes_and_separators_do_not_explain_features(self):
        names = completeness.CapabilityNames([{'id': 'run'}])
        for status in ('尚未审阅', '审阅中', '未审阅', '暂未阅读', '已完成', '待完善', '仅完成了抽样审阅。',
                       '仅完成抽样审阅，未完成整个模块的功能梳理和说明。', '详见下方功能介绍。',
                       '仅做了抽样审阅，尚未完成整个模块的深度分析。', '暂无说明', '无', '不适用',
                       '仅抽样阅读了部分代码，尚未完成整个模块的梳理。',
                       '已审阅入口文件，其它文件尚未审阅。', '只检查了部分源码，剩余内容未审阅。',
                       '已完成抽样审阅，详见审阅状态与源码统计。',
                       '目前只审阅了少部分源文件，尚未完成整个模块的审阅。', '已审阅其中 2/15 个文件。',
                       '已完成约 13% 的审阅。', '已审阅约 2/15 个文件。', '仅抽样审阅，完整覆盖率为 13%。',
                       '已完成抽样审阅，未完成全部实现的验证。', '仅完成抽样审阅，后续待补齐。',
                       '已审阅 2/15 个文件，另有 13 个文件未审阅。', '已完成部分审阅，其余待确认。',
                       'Partial review only. Full review pending.', 'Only 2 of 15 files reviewed.',
                       '已审阅 2/15 个文件，剩下的未审阅。', '已审阅2/15个文件，约占13.3%。',
                       '已审阅 2 个文件（占总数的 13.33%）。', '已审阅 2 个文件（占全部文件的 13.33%）。',
                       'Only 2 of the 15 files were reviewed.', 'Reviewed 2 of 15 files (13% coverage).',
                       'Only 2 files reviewed out of 15.', 'Reviewed 2/15 files so far.', 'Reviewed two of fifteen files.',
                       'Reviewed 2 of 15 source files. 13 files remaining.', 'Sampled review; full module review not completed.',
                       '只审阅了前 2 个文件。', '仅审阅了这一个文件。', '已检查两个文件。',
                       '仅抽样审阅入口文件，未完成整个模块的功能点清单。',
                       '当前只完成了部分源码的阅读，功能点尚未梳理。',
                       '未完成整个模块的功能分析。', '只完成抽样审阅，未完成对整个模块的详细分析。',
                       '详见入口、测试与验证。', '详见：入口和测试。', '参见入口，测试与验证。',
                       '已审阅，详见入口、测试与验证。', '详见入口、测试与验证。已审阅。',
                       '仅抽样审阅，尚未完成对整个模块的分析。', '全部文件审阅通过。',
                       '本模块只进行了抽样审阅，尚未完成整体分析。', '目前仅对该模块进行了抽样复核。',
                       '这次只对模块做了抽样审阅，尚未完成对整个模块的检查。',
                       '对当前模块仅做了抽样审阅，尚未完成全面分析。', '仅部分审阅，仍有文件待复核。',
                       '只抽样分析了几个核心文件，尚未逐个审阅所有源码。', '请见下面的入口与测试。',
                       '详见入口和测试。', '详情请见下文。', '请见相关章节。',
                       '已完成全量审阅', '已阅读全部源代码', '已完成全部代码审阅', '已完成 100% 的代码审阅',
                       '已审阅 2 个文件，剩余 13 个文件', '已审阅 2 / 15 个文件，共 15 个文件',
                       '已审阅 **2/15** 个文件', '审阅进度 *2/15*', '已审阅 __2/15__ 个文件',
                       '审阅范围为整个模块', '**已审阅** 2 个文件，**剩余** 13 个文件',
                       '**抽样**审阅，未完成整个模块', '_抽样_审阅，未完成整个模块',
                       '已审阅 ~~2/15~~ 个文件',
                       '仅抽样审阅了 2 个文件，还需审阅 13 个文件', '当前审阅进度 2/15，余下 13 个文件待阅读',
                       '已审阅 2 个文件 / 共 15 个文件', '已审阅 2/15 个源文件，还剩 13 个待审阅',
                       '仅审阅 2/15，后续继续。', '已审阅 2/15 个文件，尚有 13 个待审阅',
                       '完成度 2/15', 'Partial review, 2 of 15 files.',
                       '审阅范围：全部源代码', '审阅进度：当前 2 / 15 个文件，剩余 13 个文件',
                       '全部 5 个文件均已审阅', '已完成全模块审阅', '已完成全部源码的审阅工作',
                       '已完成整个模块的代码审查', '审阅进度：2/15，剩余 13 个文件',
                       'Code review complete.', 'All files reviewed.',
                       '覆盖 100%', '覆盖率 83.3％', '审阅进度 83.3%',
                       '抽样审阅，尚未完成整个模块的分析', '已检查 2 / 15 个文件', '已查看入口文件',
                       '审阅未完成', '已阅读全部源码', '已抽样，尚未完成', '审阅尚未完成', '已复核全部源文件',
                       '已阅读 12 / 15 个文件，审阅进度 80%', '已抽样检查 2 个文件，其余待阅读',
                       '仅作抽样检查，尚未阅读整个模块。', '仅完成了 抽样审阅，其余待复核。',
                       'Pending review', 'Review in progress', 'Pending'):
            with self.subTest(status=status):
                self.assertFalse(completeness.has_explanation('run：' + status, names))
                self.assertFalse(completeness.has_explanation('| 功能 | 状态 |\n|---|---|\n| run | ' + status + ' |', names))
        for divider in ('***', '---', '_ _ _', '* * *', '- - -', '  *\t* *'):
            with self.subTest(divider=divider):
                errors = completeness.section_errors('## 主要功能\n- run\n' + divider + '\n下游模块说明。',
                                                     capabilities=[{'id': 'run'}])
                self.assertTrue(any('for capability run' in e for e in errors))

    def test_dividers_end_feature_continuations_inside_containers(self):
        caps = [{'id': 'run', 'claims': ['single']}]
        details = '\n\n## 入口\n<!-- agentsmd:claim single -->\n校验输入后返回结果。\n<!-- agentsmd:endclaim -->'
        def missing(body):
            errors = completeness.section_errors('## 主要功能\n' + body + details, capabilities=caps)
            return any('for capability run' in e for e in errors)
        for prefix in ('- run\n  ***\n  ', '- run\n\n  ---\n  ', '1. run\n   _ _ _\n   ',
                       '- run\n  > ***\n  > ', '- run\n  - 详见\n    ***\n    '):
            with self.subTest(prefix=prefix):
                self.assertTrue(missing(prefix + '这里列出其他注意事项。'))
                self.assertTrue(missing(prefix + '[详情](#入口)'))
                self.assertFalse(missing(prefix + '备注。\n- run 校验输入并返回结果。'))
        self.assertFalse(missing('- run\n\n  校验输入并返回结果。'))
        self.assertFalse(missing('- run\n\n  `***`\n\n  校验输入并返回结果。'))
        self.assertFalse(missing('- run 校验输入并返回结果。\n  ***\n  备注。'))
        self.assertTrue(missing('### run\n***\n#### 其他事项\n此处描述其他事项。'))
        self.assertFalse(missing('### run\n***\n#### run\n校验输入并返回结果。'))

    def test_blank_entities_and_list_code_examples_are_not_authored_content(self):
        text = ('## 项目定位\n&nbsp;\n## 架构与数据流\n&#160; &#xA0;\n'
                '## 构建/运行/测试\n- [x] &ZeroWidthSpace;\u200b\n')
        self.assertEqual(len(completeness.section_errors(text, root=True)), 3)
        self.assertFalse(completeness.has_explanation('| 能力 | 审阅状态 |\n|---|---|\n| run | 已抽查 2 / 15 个源文件 |'))
        for body in ('- `run`\n\n      example code', '- `run`\n    ```\n    example\n    ```'):
            errors = completeness.section_errors('## 主要功能\n' + body, capabilities=[{'id': 'run'}])
            self.assertTrue(any('for capability run' in e for e in errors))

    def test_whole_claim_can_span_subheadings_but_not_the_target_boundary(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        original = '## 单项入口\n' + doc.read_text()
        desc = FEATURE_TABLE
        original = original.replace(desc, '- run：请点击这里查看[详情](#单项入口)。')
        for heading in ('### 计算规则', '#### 计算规则'):
            with self.subTest(heading=heading):
                body = heading + '\n' + claim['statement'] + '\n### 失败处理\n负值触发异常。'
                text = original.replace(claim['statement'], body)
                doc.write_text(text)
                current = evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success'])
                self.assertEqual(legacy_errors(doc.read_text()), [])
                self.assertEqual(evidence.check(case.root, current, preview, reports, require_modules=True)[0], [])
                doc.write_text(text.replace('### 失败处理', '## 失败处理'))
                self.assertTrue(any('behavior' in e for e in legacy_errors(doc.read_text())))
                self.assert_blocked(helper, case, mapping, preview, evidence.capture(case.root, captured, reports),
                                    'for capability run')
        doc.write_text(text)
        self.assertEqual(legacy_errors(doc.read_text()), [])
        doc.write_text(with_feature_table(doc.read_text()))
        publish_capture(case, preview, current, reports)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_cross_heading_claim_cannot_also_describe_a_dependency(self):
        caps = [{'id': 'run'}, {'id': 'batch-run', 'claims': ['batch']}]
        block = ('<!-- agentsmd:claim batch -->\n### 计算规则\nrun 校验单项参数，批量处理后返回数组。\n'
                 '### 失败处理\n遇到负数时停止。\n<!-- agentsmd:endclaim -->')
        for text in ('## 主要功能\n' + block, '## 主要功能\n- batch-run：见[详情](#入口)\n## 入口\n' + block):
            for confirmed, missing in (({'batch'}, {'run'}), (set(), {'run', 'batch-run'})):
                with self.subTest(text=text, confirmed=confirmed):
                    errors = completeness.section_errors(text, capabilities=caps, confirmed_ids=confirmed)
                    self.assertEqual({e.split()[-1] for e in errors if 'for capability' in e}, missing)

    def test_linked_claim_in_descendant_stops_at_sibling_and_respects_duplicate_titles(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        doc = case.root / captured['claims'][0]['document']
        text = doc.read_text().replace('<!-- agentsmd:claim run-success -->',
            '## 参数计算\n仅说明输入类型。\n## 参数计算\n### 成功返回\n<!-- agentsmd:claim run-success -->')
        desc = FEATURE_TABLE
        doc.write_text(text.replace(desc, '[参数计算](#参数计算)'))
        self.assert_blocked(helper, case, mapping, preview, captured, 'behavior')
        doc.write_text(text.replace(desc, '[参数计算](#参数计算-1)'))
        self.assertEqual(legacy_errors(doc.read_text()), [])
        doc.write_text(with_feature_table(doc.read_text()))
        promotion.promote(case.root, preview, captured, reports)
        result = helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_section_anchors_keep_only_authored_spaces(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        doc = case.root / captured['claims'][0]['document']
        original = doc.read_text().replace('[Parent]', '## run 入口\n这里只记录环境。\n\n[Parent]')
        desc = FEATURE_TABLE
        for title in ('## `run`入口', '`run`入口\n---', '## run[入口](#主要功能 "详细 说明")',
                      '## run<!-- 说明 -->入口', '## run<span title="提示">入口</span>'):
            with self.subTest(title=title):
                text = title + '\n' + original
                doc.write_text(text.replace(desc, '- [run](#run-入口)'))
                self.assertTrue(any('behavior' in e for e in legacy_errors(doc.read_text())))
                self.assert_blocked(helper, case, mapping, preview, captured, 'for capability run')
                doc.write_text(text.replace(desc, '- [run](#run入口)'))
                self.assertEqual(legacy_errors(doc.read_text()), [])
        doc.write_text('## `run` 入口\n' + original.replace(desc, '- [run](#run-入口)'))
        self.assertEqual(legacy_errors(doc.read_text()), [])
        doc.write_text(with_feature_table(doc.read_text()))
        promotion.promote(case.root, preview, captured, reports)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_structural_emphasis_preserves_literal_code_and_anchor_numbering(self):
        text = ('## __run__ 入口\n## _run_ 入口\n## `__init__`\n## ` run `入口\n'
                '## pre_run_post\n## __`_run`__ 入口\n## `run&copy;`入口\n')
        self.assertEqual([title for _, title in completeness.document_prose(text).headings],
                         ['run 入口', 'run 入口', '__init__', 'run入口', 'pre_run_post', '_run 入口', 'run&copy;入口'])
        caps = [{'id': 'run', 'claims': ['single']}]
        for title in ('__run__ 入口', '_run_ 入口', '[__run__](#其他) 入口'):
            text = ('## 主要功能\n- [run](#run-入口-1)\n\n## run 入口\n其他内容。\n## ' + title +
                    '\n<!-- agentsmd:claim single -->\n返回一个值。\n<!-- agentsmd:endclaim -->')
            for anchor in ('run-入口-1', 'run-入口', '__run__-入口', '_run_-入口'):
                with self.subTest(title=title, anchor=anchor):
                    errors = completeness.section_errors(text.replace('run-入口-1', anchor), capabilities=caps)
                    self.assertEqual(any('for capability run' in e for e in errors), anchor != 'run-入口-1')

    def test_hidden_claim_and_shadowed_definition_cannot_be_promoted(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        original = doc.read_text()
        citation = claim['statement'].splitlines()[-1]
        for wrapper in ('<div>\n<!-- ignore\n\n{}\n\n<div> -->\n</div>\n', '示例 <textarea>{}</textarea>',
                        '> <div\n> hidden>\n>\n> {}\n>\n> </div>\n',
                        '说明 <button hidden>隐藏\n\n{}\n\n</button>\n',
                        '<!-- note --> <div hidden>\n\n{}\n\n</div>\n',
                        '<pre>示例</pre><div hidden>\n\n{}\n\n</div>\n',
                        '说明 <span hidden />{}</span>', '说明 <template/>{}</template>',
                        '| 说明 | 状态 |\n|---|---|\n| 备注 | <textarea> |\n\n{}\n\n</textarea>',
                        '| 说明 | 状态 |\n|---|---|\n| 备注 | <script> |\n\n{}\n\n</script>',
                        '<div>\n<!-- ignore\n\n-->\n\n{}\n\n<!-- -->\n</div>\n',
                        '<div>\n<!-- ignore\n\n`-->`\n\n{}\n\n<div> -->\n</div>\n',
                        '<div>\n<!-- ignore\n\n```\n-->\n```\n\n{}\n\n<div> -->\n</div>\n'):
            with self.subTest(wrapper=wrapper):
                doc.write_text(original.replace(citation, wrapper.format(citation), 1))
                current = evidence.capture(case.root, captured, reports)
                self.assert_blocked(helper, case, mapping, preview, current, 'evidence missing visible citation')
        label = '[src/service.py:L1-L3]'
        text = original.replace(citation, label + label, 1) + f'\n\n- {label}:\n../../src/service.py#L999\n\n{label}: ../../src/service.py#L1-L3\n'
        doc.write_text(text)
        current = evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success'])
        self.assert_blocked(helper, case, mapping, preview, current, 'anchor')
        doc.write_text(text.replace('L999', 'L1-L3'))
        self.assert_blocked(helper, case, mapping, preview, current, 'claim confirmation')
        current = evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success'])
        publish_capture(case, preview, current, reports)
        final = (case.root / ledger['claims'][0]['document']).read_text()
        self.assertIn(f'- {label}:\nsrc/service.py#L1-L3\n\n{label}: ../../src/service.py#L1-L3', final)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_image_alt_cannot_hide_checks_or_leave_preview_paths_in_final(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        doc = case.root / captured['claims'][0]['document']
        text = doc.read_text() + '\n\n![示例 <textarea>](https://example.org/x.svg)\n\n'
        doc.write_text(text + '[越界](../../src/service.py#L999)\n')
        self.assert_blocked(helper, case, mapping, preview, captured, '超出源码行数')
        doc.write_text(text + '[src/service.py:L2](../../src/service.py#L2)\n')
        promotion.promote(case.root, preview, captured, reports)
        final = (case.root / ledger['claims'][0]['document']).read_text()
        self.assertIn('[src/service.py:L2](src/service.py#L2)', final)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_visible_links_after_hidden_content_are_checked_and_relocated(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        doc = case.root / captured['claims'][0]['document']
        original = doc.read_text()
        link = '[src/service.py:L999](../../src/service.py#L999)'
        examples = ('<table><tr><td hidden>隐藏</tr></table>\n\n{}',
                    '<table hidden><tr><th>隐藏</table>\n\n{}',
                    '<div hidden>\n\n<!-- note --> </div>\n\n{}',
                    '<p hidden>隐藏说明\n\n{}\n\n</p>', '正文 <p hidden>隐藏说明\n\n{}\n\n</p>',
                    '> <div hidden>说明\n\n{}\n\n</div>', '- <span hidden>\n\n{}\n\n</span>',
                    '> <!-- 注释 --> <div hidden>\n\n{}\n\n</div>',
                    '> <div\n> title="<span hidden>">\n>\n> {}\n>\n> </div>',
                    '> <div\n> title="<!-- agentsmd:endclaim -->">\n>\n> {}\n>\n> </div>',
                    '> <div\n> title="<!-- agentsmd:placeholder tests -->">\n>\n> {}\n>\n> </div>',
                    '<div hidden>\n\n<style></style> </div>\n\n{}', '正文 <span hidden>说明\n\n{}\n\n</span>')
        for example in examples:
            with self.subTest(example=example):
                doc.write_text(original + '\n\n' + example.format(link))
                self.assert_blocked(helper, case, mapping, preview, captured, '超出有效范围')
        doc.write_text(original + ''.join('\n\n' + example.format(link.replace('999', '2')) for example in examples))
        promotion.promote(case.root, preview, captured, reports)
        final = (case.root / ledger['claims'][0]['document']).read_text()
        self.assertEqual(final.count('[src/service.py:L2](src/service.py#L2)'), len(examples))
        self.assertNotIn('../../src/', final)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_nested_html_cannot_hide_source_checks_or_relocation(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        doc = case.root / captured['claims'][0]['document']
        original = doc.read_text()
        for literal in ('<![CDATA[<span hidden>]]>', '<?custom <template> ?>',
                        '<textarea><span hidden></textarea>', '<!--\n\n<span hidden>\n-->'):
            with self.subTest(literal=literal):
                text = original + '\n<div>\n' + literal + '\n</div>\n\n'
                doc.write_text(text + '[错误分支](../../src/service.py#L999)\n')
                self.assert_blocked(helper, case, mapping, preview, captured, '超出源码行数')
        doc.write_text(text + '[src/service.py:L2](../../src/service.py#L2)\n')
        promotion.promote(case.root, preview, captured, reports)
        self.assertIn('[src/service.py:L2](src/service.py#L2)', (case.root / ledger['claims'][0]['document']).read_text())
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_setext_and_atx_share_section_boundaries_and_anchor_numbers(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        doc = case.root / captured['claims'][0]['document']
        original = doc.read_text().replace('## 主要功能', '\n主要功能\n---')
        self.assertTrue(completeness.has_section(original, 'behavior'))
        desc = FEATURE_TABLE
        for sibling in ('参数计算\n---', '参数计算\n===', '  ## 参数计算'):
            with self.subTest(sibling=sibling):
                text = '## 其他信息\n仅记录环境。\n\n' + sibling + '\n' + original
                doc.write_text(text.replace(desc, '- [run](#其他信息)'))
                self.assertTrue(any('behavior' in e for e in legacy_errors(doc.read_text())))
                self.assert_blocked(helper, case, mapping, preview, captured, 'for capability run')
                doc.write_text(text.replace(desc, '- [run](#参数计算)'))
                self.assertEqual(legacy_errors(doc.read_text()), [])
        text = '## 参数计算\n环境。\n\n参数计算\n---\n### 成功返回\n' + original
        doc.write_text(text.replace(desc, '- [run](#参数计算-1)'))
        self.assertEqual(legacy_errors(doc.read_text()), [])
        doc.write_text(with_feature_table(doc.read_text()))
        promotion.promote(case.root, preview, captured, reports)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_reference_id_and_table_pipe_preserve_visible_source_checks_and_relocation(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        original = doc.read_text()
        suffix = '\n\n[说明][<span hidden>]\n\n{}\n\n[<span hidden>]: #主要功能\n'
        doc.write_text(original + suffix.format('[错误分支](../../src/service.py#L999)'))
        self.assert_blocked(helper, case, mapping, preview, captured, 'path and line')
        citation = claim['statement'].splitlines()[-1]
        table = '\n| 名称 | 证据 |\n|---|---|\n| run | [src/service.py:L1-L3][a\\|b] |'
        doc.write_text(original.replace(citation, table, 1) + '\n\n[a|b]: ../../src/service.py#L1-L3\n'
                       + suffix.format('[src/service.py:L2](../../src/service.py#L2)'))
        current = evidence.capture(case.root, captured, reports, mapping=preview, confirm=['run-success'])
        publish_capture(case, preview, current, reports)
        published = (case.root / ledger['claims'][0]['document']).read_text()
        self.assertIn('[a|b]: src/service.py#L1-L3', published)
        self.assertIn('[src/service.py:L2](src/service.py#L2)', published)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_excluded_implementation_is_not_confirmed_evidence_even_with_reviewed_entry(self):
        helper = self.helper()
        case = helper.case()
        case.write('src/cli.py', 'from .service import run\nrun(1)\n')
        reports, mapping, module, ledger = case.fixture()
        case.complete(mapping, module, strict=True)
        module['review'].update(reviewed_files=['src/cli.py'], entrypoint=['src/cli.py'], implementation=['src/cli.py'],
                                exclusions=[{'path': 'src/service.py', 'reason': 'Outside this reading.'}])
        claim = ledger['claims'][0]
        doc = case.root / claim['document']
        doc.write_text(doc.read_text().replace(claim['statement'], claim['statement'] + '\n[src/cli.py:L2](src/cli.py#L2)'))
        claim['evidence'].append({'role': 'entrypoint', 'path': 'src/cli.py', 'line': 2})
        ledger = evidence.capture(case.root, ledger, reports)
        helper.save(case, reports, mapping, ledger)
        preview, claims = draft.generate(case.root, mapping, reports, ledger)
        captured = evidence.capture(case.root, {'claims': claims}, reports)
        self.assert_blocked(helper, case, mapping, preview, captured, 'reviewed_files')

    def test_source_links_outside_claims_need_visible_lines_except_file_navigation(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        doc = case.root / captured['claims'][0]['document']
        original = doc.read_text()
        for link, message in [('[异常分支](../../src/service.py)', 'path and line'),
                              ('[源码][source]\n\n[source]: ../../src/service.py#L2', 'path and line'),
                              ('[src/service.py:L2](../../src/service.py)', '锚点'),
                              ('[src/service.py:L2](#L2)', 'must link to a file'),
                              ('[src/service.py:L1-L3]', 'clickable target')]:
            with self.subTest(link=link):
                doc.write_text(original + '\n负数请见' + link + '\n')
                self.assert_blocked(helper, case, mapping, preview, captured, message)
        doc.write_text(original + '\n[service.py](../../src/service.py) [src/service.py](../../src/service.py)\n'
                       '[`service.py`](../../src/service.py)\n'
                       '[目录](../../src/) [外部](https://example.com/source.py) ![示例](../../src/service.py)\n'
                       '`[示例](../../src/service.py)`\n负数请见 [src/service.py:L2][branch]。\n\n'
                       '[branch]: ../../src/service.py#L2\n')
        promotion.promote(case.root, preview, captured, reports)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_registered_entrypoints_need_evidence_from_a_listed_capability_or_a_supporting_reason(self):
        helper = self.helper()
        case = helper.case()
        entry = 'src/cancel_order.py'
        case.write(entry, 'from .service import run\n\ndef cancel_order(order):\n'
                   '    order["status"] = "cancelled"\n    return run(order["version"])\n')
        wrapper = 'src/cli.py'
        case.write(wrapper, 'from .service import run\n\ndef main(value):\n    return run(value)\n')
        reports, mapping, module, ledger = case.fixture()
        case.complete(mapping, module, strict=True)
        helper.save(case, reports, mapping, ledger)
        preview, claims = draft.generate(case.root, mapping, reports, ledger)
        captured = evidence.capture(case.root, {'claims': claims}, reports)
        self.assert_blocked(helper, case, mapping, preview, captured, 'entrypoint ' + entry)
        pm = next(m for m in preview['modules'] if m['files'])
        review = pm['review']
        review['supporting_entrypoints'] = {entry: '  '}
        self.assertTrue(any('supporting_entrypoints' in e for e in evidence.check(case.root, captured, preview, reports)[0]))
        review['supporting_entrypoints'] = {'src/typo.py': 'Only a forwarding wrapper.'}
        self.assertTrue(any('not a registered entrypoint' in e for e in modules.check(case.root, preview, reports)[0]))
        review['supporting_entrypoints'] = {wrapper: 'Only forwards the CLI value to the run capability.'}
        errors, _ = evidence.check(case.root, captured, preview, reports, True)
        self.assertTrue(any('entrypoint ' + entry in e for e in errors))
        self.assertFalse(any(wrapper in e for e in errors))
        doc = case.root / pm['document']
        run = claims[0]
        doc.write_text(doc.read_text().replace('run 对合法输入返回输入加一。', 'run 对合法输入返回输入加一。'
                       '调用方传入订单版本。[src/cancel_order.py:L5](../../src/cancel_order.py#L5)'))
        run['evidence'].append({'role': 'caller', 'path': entry, 'line': 5})
        captured = evidence.capture(case.root, {'claims': claims}, reports, mapping=preview, confirm=['run-success'])
        artifacts.write_json(case.root / '.agentsmd/drafts/modules.draft.json', preview)
        self.assert_blocked(helper, case, mapping, preview, captured, 'entrypoint ' + entry)

        doc.write_text(doc.read_text() + '\n<!-- agentsmd:claim cancel -->\n取消订单时写入 cancelled 状态。\n'
                       '[src/cancel_order.py:L3-L4](../../src/cancel_order.py#L3-L4)\n<!-- agentsmd:endclaim -->\n')
        claim = dict(claims[0], id='cancel', capability='cancel-order',
                     evidence=[{'role': 'implementation', 'path': entry, 'line': 3, 'end_line': 4}])
        captured = evidence.capture(case.root, {'claims': claims + [claim]}, reports, mapping=preview, confirm=['run-success', 'cancel'])
        # An orphan claim in the same document cannot stand in for a listed capability.
        self.assertTrue(any('entrypoint ' + entry in e for e in evidence.check(case.root, captured, preview, reports, True)[0]))
        capability = copy.deepcopy(review['capabilities'][0])
        capability.update(id='cancel-order', title='取消订单', claims=['cancel'])
        capability['aspects']['success']['claims'] = ['cancel']
        review['capabilities'].append(capability)
        artifacts.write_json(case.root / '.agentsmd/drafts/modules.draft.json', preview)
        self.assert_blocked(helper, case, mapping, preview, captured, 'cancel-order')
        doc.write_text(doc.read_text().replace(FEATURE_TABLE, FEATURE_TABLE +
                       '\n| cancel-order | 取消订单 | 取消订单会将订单标记为 cancelled。 | '
                       '[src/cancel_order.py:L3-L4](../../src/cancel_order.py#L3-L4) |'))
        artifacts.write_json(case.root / '.agentsmd/drafts/evidence.draft.json', captured)
        preview = confirm_sections(case.root, preview, reports, 'src', ['behavior'], ledger=captured)
        artifacts.write_json(case.root / '.agentsmd/drafts/modules.draft.json', preview)
        self.assertEqual(helper.cli(case, 'draft.py', '--promote').returncode, 0)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

        # A second entrypoint can instead be bound to run using the existing claim.
        final = artifacts.read_json(case.root / '.agentsmd/modules.json')
        final_review = next(m['review'] for m in final['modules'] if m['files'])
        del final_review['supporting_entrypoints']
        ledger = artifacts.read_json(case.root / '.agentsmd/evidence.json')
        run = next(claim for claim in ledger['claims'] if claim['id'] == 'run-success')
        doc = case.root / run['document']
        doc.write_text(doc.read_text().replace(run['statement'], run['statement'] +
                       '\nCLI 入口将参数交给 run。[src/cli.py:L3-L4](src/cli.py#L3-L4)'))
        run['evidence'].append({'role': 'entrypoint', 'path': wrapper, 'line': 3, 'end_line': 4})
        helper.save(case, reports, final, evidence.capture(case.root, ledger, reports, mapping=final, confirm=['run-success']))
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)


if __name__ == '__main__': unittest.main()
