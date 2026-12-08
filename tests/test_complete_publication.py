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
import test_publication


class CompletePublication(unittest.TestCase):
    def helper(self):
        helper = test_publication.Publication()
        self.addCleanup(helper.doCleanups)
        return helper

    def sampled(self, helper):
        case = helper.case()
        case.write('src/other.py', 'def other(): return 2\n')
        reports, mapping, module, ledger = case.fixture()
        case.complete(mapping, module)
        mapping['delivery']['mode'] = 'sampled'
        module['review']['scope'] = 'sampled'
        module['review']['reviewed_files'] = ['src/service.py']
        module['review']['capabilities'][0]['status'] = 'pending'
        doc = case.root / module['document']
        doc.write_text(doc.read_text().replace('run 对合法输入返回输入加一。', '待核实：run 的结果尚未完成核对。'))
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

    def test_feature_list_needs_behavior_even_when_a_claim_exists_elsewhere(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        module = next(m for m in preview['modules'] if m['files'])
        doc = case.root / module['document']
        original = doc.read_text()
        desc = 'run 对合法输入计算结果，负值触发异常。'
        for body in ('抽样审阅，未完成整个模块。', '- **审阅状态**：仅完成抽样审阅。',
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
                self.assert_blocked(helper, case, mapping, preview, captured, 'behavior')
        # A feature may really perform sampling; a described claim can also be linked.
        for body in ('- [x] `run` 按采样率筛选事件并返回样本。',
                     '[运行结果][result]\n\n[result]: #运行-run'):
            text = original.replace('<!-- agentsmd:claim run-success -->', '## 运行 `run`\n<!-- agentsmd:claim run-success -->')
            doc.write_text(text.replace(desc, body))
            self.assertEqual(modules.check(case.root, preview, reports, require_reviewed=True)[0], [])
        self.assertEqual(helper.cli(case, 'draft.py', '--promote').returncode, 0)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_feature_list_can_bind_a_confirmed_claim_without_repeating_the_capability_name(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = captured['claims'][0]
        doc = case.root / claim['document']
        block = '<!-- agentsmd:claim run-success -->\n' + claim['statement'] + '\n<!-- agentsmd:endclaim -->'
        text = doc.read_text().replace(block, '').replace('run 对合法输入计算结果，负值触发异常。', block)
        doc.write_text(text.replace('run 对合法输入返回输入加一。', '合法输入会返回原值加一。'))
        captured = evidence.capture(case.root, captured, reports)
        artifacts.write_json(case.root / '.agentsmd/drafts/evidence.draft.json', captured)
        self.assertEqual(helper.cli(case, 'draft.py', '--promote').returncode, 0)
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)

    def test_feature_link_must_point_to_confirmed_claim_text(self):
        helper = self.helper()
        case, reports, mapping, ledger, preview, captured = helper.preview()
        claim = dict(captured['claims'][0], id='timeout', status='unknown', reason='Execution not observed.')
        doc = case.root / claim['document']
        text = doc.read_text().replace('run 对合法输入计算结果，负值触发异常。', '[超时行为](#超时行为)')
        citation = claim['statement'].splitlines()[-1]
        doc.write_text(text + '\n## 超时行为\n<!-- agentsmd:claim timeout -->\n待核实：超时时是否重试。\n' +
                       citation + '\n<!-- agentsmd:endclaim -->\n')
        captured = evidence.capture(case.root, {'claims': captured['claims'] + [claim]}, reports)
        self.assert_blocked(helper, case, mapping, preview, captured, 'behavior')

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
                     '`' + prose + '`\n' + citation, '| 行为 | 证据 |\n|---|---|\n|  | ' + ref + ' |'):
            with self.subTest(body=body):
                doc.write_text(original.replace(claim['statement'], body) + definition)
                recaptured = evidence.capture(case.root, captured, reports)
                self.assert_blocked(helper, case, mapping, preview, recaptured, 'confirmed claim needs a visible explanation')
        body = '| 行为 | 证据 |\n|---|---|\n| ' + prose + ' | ' + ref + ' |'
        doc.write_text(original.replace(claim['statement'], body) + definition)
        artifacts.write_json(case.root / '.agentsmd/drafts/evidence.draft.json', evidence.capture(case.root, captured, reports))
        self.assertEqual(helper.cli(case, 'draft.py', '--promote').returncode, 0)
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
        case.complete(mapping, module)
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
        captured = evidence.capture(case.root, {'claims': claims}, reports)
        artifacts.write_json(case.root / '.agentsmd/drafts/modules.draft.json', preview)
        self.assert_blocked(helper, case, mapping, preview, captured, 'entrypoint ' + entry)

        doc.write_text(doc.read_text() + '\n<!-- agentsmd:claim cancel -->\n取消订单时写入 cancelled 状态。\n'
                       '[src/cancel_order.py:L3-L4](../../src/cancel_order.py#L3-L4)\n<!-- agentsmd:endclaim -->\n')
        claim = dict(claims[0], id='cancel', capability='cancel-order',
                     evidence=[{'role': 'implementation', 'path': entry, 'line': 3, 'end_line': 4}])
        captured = evidence.capture(case.root, {'claims': claims + [claim]}, reports)
        # An orphan claim in the same document cannot stand in for a listed capability.
        self.assertTrue(any('entrypoint ' + entry in e for e in evidence.check(case.root, captured, preview, reports, True)[0]))
        capability = copy.deepcopy(review['capabilities'][0])
        capability.update(id='cancel-order', title='取消订单', claims=['cancel'])
        capability['aspects']['success']['claims'] = ['cancel']
        review['capabilities'].append(capability)
        artifacts.write_json(case.root / '.agentsmd/drafts/modules.draft.json', preview)
        self.assert_blocked(helper, case, mapping, preview, captured, 'cancel-order')
        doc.write_text(doc.read_text().replace('## 主要功能', '## 主要功能\n取消订单会将订单标记为 cancelled。'))
        artifacts.write_json(case.root / '.agentsmd/drafts/evidence.draft.json', captured)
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
        helper.save(case, reports, final, evidence.capture(case.root, ledger, reports))
        self.assertEqual(helper.cli(case, 'verify.py', '--delivery', 'complete', '--strict').returncode, 0)


if __name__ == '__main__': unittest.main()
