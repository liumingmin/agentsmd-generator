"""Regenerate outdated guides in previews and exercise the strict publication contract."""
import copy
import re
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import artifacts
import claimids
import completeness
import draft
import evidence
import modules
import promotion
import schemas
import test_publication
from test_quality import FEATURE_DESCRIPTION, FEATURE_TABLE

LEGACY = 'run ' + FEATURE_DESCRIPTION
FINAL_TABLE = FEATURE_TABLE.replace('../../src/', 'src/')
ROW = FEATURE_TABLE.splitlines()[-1]
CITATION = '[src/service.py:L1-L3](../../src/service.py#L1-L3)'
FLAGS = ('--delivery', 'complete', '--strict', '--json')
NAV_START = '<!-- agentsmd:draft-navigation -->'
NAV_END = '<!-- agentsmd:enddraft-navigation -->'


class Migration(unittest.TestCase):
    def setUp(self):
        self.helper = test_publication.Publication()
        self.addCleanup(self.helper.doCleanups)
        self.case = self.helper.case()
        self.root = self.case.root
        self.reports, self.mapping, self.module, self.ledger = self.case.fixture()
        self.case.complete(self.mapping, self.module, strict=True)
        self.helper.save(self.case, self.reports, self.mapping, self.ledger)
        self.final = self.root / self.module['document']
        self.directory = self.root / '.agentsmd/drafts'
        self.doc = self.directory / self.module['document']
        self.mp = self.directory / 'modules.draft.json'
        self.ep = self.directory / 'evidence.draft.json'

    def cli(self, script, *args, failure=None):
        result = self.helper.cli(self.case, script, *args)
        output = result.stdout + result.stderr
        if failure:
            self.assertNotEqual(result.returncode, 0, output)
            self.assertIn(failure, output)
        else:
            self.assertEqual(result.returncode, 0, output)
        self.assertNotIn('Traceback', output)

    def confirm(self, *keys, module='src', claims=(), failure=None):
        args = [arg for key in keys for arg in ('--section', key)]
        args.extend(arg for cid in claims for arg in ('--claim', cid))
        self.cli('review.py', 'confirm-section', '--module', module, '--map', str(self.mp), *args, failure=failure)

    def fill(self, path, key, body):
        pattern = r'<!-- agentsmd:placeholder ' + key + r' -->.*?<!-- agentsmd:endplaceholder -->'
        text, count = re.subn(pattern, lambda _: body, path.read_text(), flags=re.S)
        self.assertEqual(count, 1)
        path.write_text(text)

    def accept_claim(self, *ids):
        args = [arg for cid in ids or ('run-success',) for arg in ('--confirm-claim', cid)]
        self.cli('evidence.py', 'capture', '--map', str(self.mp), *args)

    def before(self):
        return self.helper.final_bytes(self.case, self.mapping)

    def preview(self):
        self.cli('draft.py')
        self.cli('evidence.py', 'capture', '--map', str(self.mp))
        return self.doc.read_text()

    def rejected(self, message):
        before = self.before()
        self.cli('verify.py', '--modules', str(self.mp), *FLAGS, failure=message)
        self.cli('draft.py', '--promote', failure=message)
        self.assertEqual(self.before(), before)

    def legacy(self, version=None):
        for module in self.mapping['modules']:
            module['review'].pop('sections', None)
        if version:
            self.mapping['guide_format'] = version
        else:
            self.mapping.pop('guide_format')
            self.final.write_text(self.final.read_text().replace(FINAL_TABLE, LEGACY))
        self.helper.save(self.case, self.reports, self.mapping, self.ledger)
        return self.final.read_text()

    def test_legacy_read_rebuild_resume_and_publish(self):
        self.legacy()
        self.cli('verify.py', *FLAGS)
        self.final.write_text(self.final.read_text() + '\n- 阅读范围：抽样审阅，未完成整个模块。\n')
        before = self.before()
        self.cli('draft.py', '--write', failure='requires a preview')
        self.cli('draft.py')
        text = self.doc.read_text()
        self.assertIn('| `run` | Run |  |  |', text)
        self.assertNotIn(LEGACY, text)
        self.assertNotIn('抽样审阅', text)
        self.assertNotIn('run 对合法输入返回输入加一。', text)
        self.assertEqual(self.before(), before)
        saved = artifacts.read_json(self.mp)
        self.assertEqual(saved['guide_format'], 'strict-v3')
        review = saved['modules'][1]['review'].copy()
        self.assertTrue(all(item == {'status': 'pending'} for item in review.pop('sections').values()))
        self.assertEqual(review, self.module['review'])
        self.assertEqual(saved['delivery'], self.mapping['delivery'])
        ledger = artifacts.read_json(self.ep)
        claim, = ledger['claims']
        self.assertEqual((claim['id'], claim['status']), ('run-success', 'unknown'))
        self.assertNotIn('statement_hash', claim)
        self.assertNotIn('statement', claim)
        self.rejected('description for capability run')
        self.cli('evidence.py', 'capture', '--map', str(self.mp), failure='unconfirmed capability claim')
        # Author the replacement in the new preview, keeping the generated navigation.
        prose = dict(purpose='独立参数计算示例。', architecture='入口调用计算函数，先检查参数再求和。',
                     commands='无构建步骤，本次没有运行测试。', responsibility='处理单个整数。',
                     collaboration='使用 Python 内置算术。', tests='只核对了实现，未运行目标测试。')
        for module in saved['modules']:
            path = self.root / module['document']
            body = re.sub(r'<!-- agentsmd:placeholder (\w+) -->.*?<!-- agentsmd:endplaceholder -->',
                          lambda match: prose[match[1]], path.read_text(), flags=re.S)
            path.write_text(body)
        reviewed = '对合法输入加一，遇到负数抛出异常。'
        body = self.doc.read_text().replace('| `run` | Run |  |  |', ROW.replace(FEATURE_DESCRIPTION, reviewed))
        self.doc.write_text(re.sub(r'<!-- agentsmd:draft-claim -->.*?(?=<!-- agentsmd:endclaim -->)',
                                   reviewed + '\n' + CITATION + '\n', body, flags=re.S))
        claim.update(status='confirmed', evidence=[dict(path='src/service.py', line=1, end_line=3, role='implementation')])
        del claim['reason']
        artifacts.write_json(self.ep, ledger)
        edited = self.doc.read_bytes()
        self.cli('draft.py')
        self.assertEqual(self.doc.read_bytes(), edited)
        self.assertEqual(artifacts.read_json(self.mp), saved)
        self.assertEqual(artifacts.read_json(self.ep), ledger)
        self.accept_claim()
        self.confirm('purpose', 'architecture', 'commands', module='.')
        self.confirm('responsibility', 'behavior', 'collaboration', 'tests')
        self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        self.assertEqual(self.before(), before)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)
        self.assertIn(reviewed, self.final.read_text())
        self.assertNotIn('../../src/', self.final.read_text())
        self.assertEqual(artifacts.read_json(self.root / '.agentsmd/modules.json')['guide_format'], 'strict-v3')
        published, = artifacts.read_json(self.root / '.agentsmd/evidence.json')['claims']
        self.assertIn(reviewed, published['statement'])
        self.assertEqual(published['evidence'], self.ledger['claims'][0]['evidence'])
        self.final.write_text(self.final.read_text().replace('能力 ID', 'ID'))
        self.cli('verify.py', *FLAGS, failure='strict-v3')

    def test_sampled_rebuild_requires_authored_content_in_each_guide(self):
        self.mapping['delivery']['mode'] = 'sampled'
        self.module['review']['scope'] = 'sampled'
        artifacts.write_json(self.root / '.agentsmd/modules.json', self.mapping)
        draft.generate(self.root, self.mapping, self.reports, self.ledger, write=True)
        self.legacy('strict-v1')
        flags = ('--delivery', 'sampled', '--json')
        self.cli('verify.py', *flags)
        before = self.before()
        generated = self.preview()
        root_doc = self.directory / 'AGENTS.md'
        root_text = root_doc.read_text()
        self.assertIn('agentsmd:draft-claim', generated)
        self.assertIn('agentsmd:placeholder', root_text)

        def blocked(mid):
            issue = mid + ': sampled guide needs reviewed content'
            self.cli('verify.py', '--modules', str(self.mp), *flags, failure=issue)
            self.cli('draft.py', '--promote', '--delivery', 'sampled', failure=issue)
            self.assertEqual(self.before(), before)

        blocked(self.mapping['root_module'])
        root_doc.write_text(completeness.MARKER.sub('', root_text))
        blocked(self.mapping['root_module'])
        root_doc.write_text(root_text)
        self.fill(root_doc, 'purpose', '本项目提供整数计算示例。')
        self.confirm('purpose', module='.')
        # Deleting only the delimiters leaves the generated status and reason.
        self.doc.write_text(generated.replace('<!-- agentsmd:placeholder tests -->', '')
                            .replace('Fixture not executed\n<!-- agentsmd:endplaceholder -->', 'Fixture not executed\n'))
        blocked(self.module['id'])
        self.doc.write_text(generated + '\n<span hidden>返回原值加一。</span>\n\n`返回原值加一。`\n')
        blocked(self.module['id'])
        # A partial description can stand on its own while the claim is still unknown.
        self.doc.write_text(generated.replace('| Run |  |  |', '| Run | 对输入加一。 |  |'))
        blocked(self.module['id'])
        self.confirm('behavior')
        self.cli('verify.py', '--modules', str(self.mp), *flags)
        self.cli('draft.py', '--promote', '--delivery', 'sampled')
        self.cli('verify.py', *flags)
        self.assertIn('对输入加一。', self.final.read_text())
        self.final.write_text(self.final.read_text().replace('对输入加一。', ''))
        self.cli('verify.py', *flags, failure='sampled guide needs reviewed content')

    def test_generated_test_status_cannot_publish_an_unwritten_module(self):
        self.mapping['delivery']['mode'] = 'sampled'
        self.module['review'].update(scope='sampled', test=dict(status='not_reviewed', reason=''))
        self.legacy('strict-v1')
        before = self.before()
        generated = self.preview()
        root = self.directory / 'AGENTS.md'
        self.fill(root, 'purpose', '本项目用于整数计算。')
        self.confirm('purpose', module='.')
        unmarked = completeness.MARKER.sub('', generated)
        self.assertIn('not_reviewed；', unmarked)
        self.doc.write_text(unmarked)
        self.cli('evidence.py', 'capture', '--map', str(self.mp))
        issue = 'sampled guide needs reviewed content'
        self.cli('verify.py', '--modules', str(self.mp), '--delivery', 'sampled', '--json', failure=issue)
        self.cli('draft.py', '--promote', '--delivery', 'sampled', failure=issue)
        self.assertEqual(self.before(), before)
        self.doc.write_text(generated)
        self.cli('evidence.py', 'capture', '--map', str(self.mp))
        self.fill(self.doc, 'responsibility', '此模块负责校验整数并计算结果。')
        self.confirm('responsibility')
        self.cli('draft.py', '--promote', '--delivery', 'sampled')
        self.cli('verify.py', '--delivery', 'sampled', '--json')

    def test_sampled_scaffold_masks_multiline_test_reason_and_old_status(self):
        record = dict(status='not_run', reason='缺少 `node`。\r\n请先安装 [依赖](setup.md)。')
        for prompt in ('not_run；缺少 `node`。\n请先安装 [依赖](setup.md)。', 'not_reviewed；尚未审阅', 'passed'):
            with self.subTest(prompt=prompt):
                text = '## 测试与验证\n\n' + prompt
                errors = completeness.section_errors(text, sampled=True, test_record=record)
                self.assertIn('sampled guide needs reviewed content', ' '.join(errors))
                self.assertEqual(completeness.section_errors(text + '\n\n对输入加一。', sampled=True, test_record=record), [])

    def test_sampled_claim_masks_ignore_wording_format_and_quantity(self):
        issue = 'sampled guide needs reviewed content'
        for body in ('未确认。', '待核实具体行为。', '校验输入，失败后回滚。',
                     '### 校验\n\n- 输入合法时加一。\n- 负数抛出异常。',
                     '| 环节 | 说明 |\n| --- | --- |\n| 校验 | 拒绝负数。 |'):
            text = f'<!-- agentsmd:claim c -->\n{body}\n<!-- agentsmd:endclaim -->'
            for ids in (None, set(), {'other'}):
                with self.subTest(body=body, ids=ids):
                    errors = completeness.section_errors(text, sampled=True, confirmed_ids=ids)
                    self.assertIn(issue, ' '.join(errors))
                    self.assertEqual(completeness.section_errors(text + '\n\n独立校验输入。', sampled=True,
                                                                 confirmed_ids=ids), [])
        many = '\n\n'.join(f'<!-- agentsmd:claim id{i} -->\n推断：校验输入。\n<!-- agentsmd:endclaim -->'
                            for i in range(100))
        self.assertIn(issue, ' '.join(completeness.section_errors(many, sampled=True, confirmed_ids=set())))

    def sampled_scaffold(self):
        self.mapping['delivery']['mode'] = 'sampled'
        self.module['review']['scope'] = 'sampled'
        self.legacy('strict-v1')
        text = self.preview()
        root = self.directory / 'AGENTS.md'
        self.fill(root, 'purpose', '本项目用于整数计算。')
        self.confirm('purpose', module='.')
        ledger = artifacts.read_json(self.ep)
        return text, ledger

    def assert_sampled_rejected(self, issue):
        before = self.before()
        self.cli('modules.py', 'check', '--map', str(self.mp), '--json', failure=issue)
        self.cli('verify.py', '--modules', str(self.mp), '--delivery', 'sampled', '--json', failure=issue)
        self.cli('draft.py', '--promote', '--delivery', 'sampled', failure=issue)
        self.assertEqual(self.before(), before)

    def test_complete_overview_needs_independent_sections_in_both_deliveries(self):
        self.preview()
        mapping, ledger = artifacts.read_json(self.mp), artifacts.read_json(self.ep)
        parent = mapping['modules'][0]
        parent['review']['scope'] = 'complete'
        path = self.root / parent['document']
        original = path.read_text()
        body = original
        for key, status, label, prose in (
                ('purpose', 'unknown', '待核实', '用于演示参数计算的独立样例。'),
                ('architecture', 'inferred', '推断', '入口检查参数后返回计算结果。'),
                ('commands', 'unknown', '未确认', '无需构建或服务；本样例测试未运行。')):
            ledger['claims'].append(dict(id=key, kind='behavior', module=parent['id'], document=parent['document'],
                                         status=status, reason='尚未复核', evidence=[]))
            block = f'<!-- agentsmd:claim {key} -->\n{label}。\n\n- {prose}\n<!-- agentsmd:endclaim -->'
            body = body.replace(prose, '') + '\n' + block
        path.write_text(body)
        artifacts.write_json(self.ep, evidence.capture(self.root, ledger, self.reports))
        for mode in ('sampled', 'complete'):
            with self.subTest(mode=mode):
                mapping['delivery']['mode'] = mode
                artifacts.write_json(self.mp, mapping)
                errors, _ = modules.check(self.root, mapping, self.reports, require_reviewed=mode == 'complete')
                for key in ('purpose', 'architecture', 'commands'):
                    self.assertIn(f'.: document section missing or empty: {key}', ' '.join(errors))
                if mode == 'sampled':
                    self.assert_sampled_rejected('missing or empty: purpose')
                else:
                    self.rejected('missing or empty: purpose')
        # Additional uncertainty may stay alongside independently authored sections.
        path.write_text(original + '\n## 待核实事项\n' + '\n'.join(m[0] for m in evidence.BLOCK.finditer(body)))
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_unregistered_root_feature_cannot_use_an_unconfirmed_claim(self):
        self.preview()
        mapping, ledger = artifacts.read_json(self.mp), artifacts.read_json(self.ep)
        parent = mapping['modules'][0]
        path = self.root / parent['document']
        ledger['claims'].append(dict(id='overview', kind='behavior', module=parent['id'], document=parent['document'],
                                     status='inferred', reason='尚未核对', evidence=[]))
        body = (path.read_text() + '\n## 功能点清单\n\n<!-- agentsmd:claim overview -->\n'
                '推断：校验输入并返回结果。\n<!-- agentsmd:endclaim -->\n')
        path.write_text(body)
        artifacts.write_json(self.ep, evidence.capture(self.root, ledger, self.reports))
        # A free heading cannot declare a section or count toward a required one.
        missing = body.replace('用于演示参数计算的独立样例。', '')
        path.write_text(missing)
        issue = 'missing or empty: purpose'
        errors, _ = modules.check(self.root, mapping, self.reports, require_reviewed=True, confirmed_ids={'overview'})
        self.assertIn(issue, ' '.join(errors))
        self.rejected(issue)
        path.write_text(body)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_complete_module_only_accepts_a_verified_claim_in_its_own_section(self):
        text = self.preview()
        ledger = artifacts.read_json(self.ep)
        self.confirm('responsibility', claims=['run-success'])
        self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        bad = copy.deepcopy(ledger)
        bad['claims'][0]['statement_hash'] = '0' * 64
        artifacts.write_json(self.ep, bad)
        self.rejected('section claims must be unique verified local confirmed claims')
        artifacts.write_json(self.ep, ledger)
        self.confirm('purpose', module='.', claims=['run-success'], failure='verified local confirmed claims')
        block = evidence.BLOCK.search(text)[0]
        self.doc.write_text(text.replace(block, '').replace('src/service.py 负责参数检查和结果计算。', block))
        self.rejected('content overlaps claim')
        self.doc.write_text(text)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_status_only_upgrade_cannot_confirm_explicitly_uncertain_text(self):
        text, ledger = self.sampled_scaffold()
        claim, = ledger['claims']
        claim.update(evidence=[dict(path='src/service.py', line=1, end_line=3, role='implementation')])
        body = text.replace(claim['statement'], '待核实：输入合法时返回原值加一。\n' + CITATION)
        self.doc.write_text(body)
        captured = evidence.capture(self.root, ledger, self.reports)
        mapping = artifacts.read_json(self.mp)
        self.assertEqual(evidence.check(self.root, captured, mapping, self.reports)[0], [])
        captured['claims'][0]['status'] = 'confirmed'
        artifacts.write_json(self.ep, captured)
        issue = 'missing or stale claim confirmation'
        self.assert_sampled_rejected(issue)
        self.doc.write_text(body + '\n负责检查整数并计算结果。\n')
        self.cli('evidence.py', 'capture', '--map', str(self.mp), failure=issue)
        self.assert_sampled_rejected(issue)
        for label in ('**未确认：**', '- 推断: ', '> 推测：', '_Unknown_:', '[Inferred](#note)：', 'Unconfirmed:',
                      '环节 | 说明\n---|---\n成功 | **推断**：'):
            with self.subTest(label=label):
                self.doc.write_text(body.replace('待核实：', label))
                checked = {}
                current = evidence.capture(self.root, captured, self.reports)
                errors, _ = evidence.check(self.root, current, mapping, self.reports, eligibility=checked)
                self.assertIn(issue, ' '.join(errors))
                self.assertEqual(checked[claim['module'], claim['document']].invalid, {claim['id']})
        self.doc.write_text(body.replace('待核实：', ''))
        self.accept_claim()
        self.cli('draft.py', '--promote', '--delivery', 'sampled')
        self.cli('verify.py', '--delivery', 'sampled', '--json')

    def test_uncertainty_labels_in_behavior_and_free_prose_are_not_verified(self):
        text, _ = self.sampled_scaffold()
        for label in ('待核实：', '推断:', '**未确认**：', '[Unknown](#note): '):
            with self.subTest(label=label):
                statement = label + '输入合法时返回原值加一。'
                self.doc.write_text(text.replace('| Run |  |  |', f'| Run | {statement} |  |'))
                self.assert_sampled_rejected('sampled guide needs reviewed content')
                self.doc.write_text(text + '\n' + statement + '\n')
                self.assert_sampled_rejected('sampled guide needs reviewed content')
        self.doc.write_text(text + '\n<!-- agentsmd:pending -->\n待核实：是否支持重试。\n<!-- agentsmd:endpending -->\n')
        self.fill(self.doc, 'responsibility', '未确认的请求会被拒绝。')
        self.confirm('responsibility')
        self.cli('draft.py', '--promote', '--delivery', 'sampled')
        self.cli('verify.py', '--delivery', 'sampled', '--json')

    def test_complete_status_checks_ignore_examples_and_business_uses(self):
        text = self.preview()
        ledger = artifacts.read_json(self.ep)
        line = ledger['claims'][0]['statement'].splitlines()[0]
        self.doc.write_text(text.replace(FEATURE_DESCRIPTION, '推断：对合法输入加一。'))
        self.rejected('section behavior: review stale')
        self.doc.write_text(text.replace(line, '未确认：输入合法时返回原值加一。'))
        artifacts.write_json(self.ep, evidence.capture(self.root, ledger, self.reports))
        self.rejected('missing or stale claim confirmation')
        valid = text.replace(line, '未确认的请求直接返回错误。\n\n`待核实：示例`\n<span hidden>推断：示例</span>')
        self.doc.write_text(valid.replace(FEATURE_DESCRIPTION, '推断输入类型并返回结果。'))
        self.accept_claim()
        self.confirm('behavior')
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_claim_outline_and_status_fields_cannot_supply_other_sections(self):
        base = '## 项目定位\n本项目计算整数。\n## 架构与数据流\n输入由校验器检查。\n'
        for title in ('## 构建/运行/测试', '<!-- agentsmd:section commands -->', '`构建/运行/测试`\n---'):
            with self.subTest(title=title):
                block = f'<!-- agentsmd:claim c -->\n待核实。\n\n{title}\n<!-- agentsmd:endclaim -->\n'
                issues = completeness.section_errors(base + block + '对输入加一。', root=True, strict_v2=True)
                self.assertIn('missing or empty: commands', ' '.join(issues))
        for note in ('待核实：是否支持构建。', '运行 | 说明\n---|---\n测试 | 推断：执行单元测试。'):
            with self.subTest(note=note):
                text = base + '## 构建/运行/测试\n' + note
                errors = completeness.section_errors(text, root=True, strict_v2=True)
                self.assertIn('missing or empty: commands', ' '.join(errors))
                self.assertEqual(completeness.section_errors(text + '\n\n无需构建。', root=True, strict_v2=True), [])
        for content in ('无需构建。\n待核实：是否支持容器部署。', '未确认的请求会被拒绝。'):
            self.assertEqual(completeness.section_errors(content, sampled=True), [])
        self.assertTrue(completeness.section_errors('待核实：\n是否支持容器部署。', sampled=True))

    def test_sampled_unknown_and_inferred_claims_do_not_replace_authored_content(self):
        text, ledger = self.sampled_scaffold()
        mapping = artifacts.read_json(self.mp)
        aspects = mapping['modules'][1]['review']['capabilities'][0]['aspects']
        aspects['success']['status'] = 'pending'
        artifacts.write_json(self.mp, mapping)
        claim, = ledger['claims']
        for status, body in [('unknown', '未确认。'), ('inferred', '推断：校验输入并返回结果。'),
                             ('unknown', '待核实。\n\n| 环节 | 说明 |\n| --- | --- |\n| 校验 | 拒绝负数。 |')]:
            with self.subTest(status=status, body=body):
                claim.update(status=status, evidence=[], reason='尚未审阅')
                pending = text.replace(claim['statement'], body)
                self.doc.write_text(pending)
                artifacts.write_json(self.ep, ledger)
                self.cli('evidence.py', 'capture', '--map', str(self.mp))
                self.assert_sampled_rejected(self.module['id'] + ': sampled guide needs reviewed content')
        self.fill(self.doc, 'responsibility', '该模块负责校验整数。')
        self.confirm('responsibility')
        self.cli('modules.py', 'check', '--map', str(self.mp), '--json')
        self.cli('draft.py', '--promote', '--delivery', 'sampled')
        self.cli('verify.py', '--delivery', 'sampled', '--json')
        self.assertIn(body, self.final.read_text())
        self.final.write_text(self.final.read_text().replace('该模块负责校验整数。', ''))
        self.cli('verify.py', '--delivery', 'sampled', '--json', failure='sampled guide needs reviewed content')

    def test_sampled_confirmed_claim_alone_requires_valid_local_evidence(self):
        text, ledger = self.sampled_scaffold()
        claim, = ledger['claims']
        claim.update(status='confirmed', evidence=[dict(path='src/service.py', line=1, end_line=3, role='implementation')])
        claim.pop('reason')
        for body in ('未确认。', '待核实具体行为。'):
            with self.subTest(body=body):
                self.doc.write_text(text.replace(claim['statement'], body + '\n' + CITATION))
                artifacts.write_json(self.ep, evidence.capture(self.root, ledger, self.reports))
                self.assert_sampled_rejected('claim confirmation')
        valid = text.replace(claim['statement'], '校验输入并返回原值加一。\n' + CITATION)
        self.doc.write_text(valid)
        captured = evidence.capture(self.root, ledger, self.reports, mapping=artifacts.read_json(self.mp), confirm=['run-success'])
        for field, value, issue in [('module', '.', 'module/document mismatch'),
                                    ('aspect', 'input', 'matching covered capability aspect'),
                                    ('statement_hash', '0' * 64, 'changed Markdown claim')]:
            with self.subTest(field=field):
                bad = copy.deepcopy(captured)
                bad['claims'][0][field] = value
                artifacts.write_json(self.ep, bad)
                self.assert_sampled_rejected(issue)
        # Unrelated prose must not cancel an invalid evidence record.
        bad = copy.deepcopy(captured)
        bad['claims'][0]['evidence'][0]['snippet_hash'] = '0' * 64
        artifacts.write_json(self.ep, bad)
        self.doc.write_text(valid + '\n此模块处理整数。\n')
        self.assert_sampled_rejected('stale snippet_hash')
        self.doc.write_text(valid)
        artifacts.write_json(self.ep, captured)
        self.cli('modules.py', 'check', '--map', str(self.mp), '--json')
        self.cli('verify.py', '--modules', str(self.mp), '--delivery', 'sampled', '--json')
        self.cli('draft.py', '--promote', '--delivery', 'sampled')
        self.cli('verify.py', '--delivery', 'sampled', '--json')
        final = self.root / '.agentsmd/evidence.json'
        published = artifacts.read_json(final)
        self.assertEqual(published['claims'][0]['evidence'], captured['claims'][0]['evidence'])
        self.assertIn(CITATION.replace('../../src/', 'src/'), self.final.read_text())
        published['claims'][0].update(status='unknown', reason='需要复核')
        self.final.write_text(self.final.read_text().replace('校验输入并返回原值加一。', '待核实：校验输入并返回原值加一。'))
        artifacts.write_json(final, evidence.capture(self.root, published, self.reports))
        self.cli('verify.py', '--delivery', 'sampled', '--json', failure='sampled guide needs reviewed content')

    def test_sampled_mixed_claim_eligibility_is_local_and_rechecked_after_relocation(self):
        text, ledger = self.sampled_scaffold()
        mapping = artifacts.read_json(self.mp)
        child = mapping['modules'][1]
        aspects = child['review']['capabilities'][0]['aspects']
        claim, = ledger['claims']
        text = text.replace(claim['statement'], '校验输入后返回加一的结果。\n' + CITATION)
        claim.update(status='confirmed', evidence=[dict(path='src/service.py', line=1, end_line=3, role='implementation')])
        claim.pop('reason')
        for aspect, status, note in [('input', 'unknown', '待核实：输入必须为整数。'),
                                     ('failure', 'inferred', '推断：输入为负数时抛出异常。')]:
            cid = 'run-' + aspect
            aspects[aspect] = dict(status='pending', claims=[cid])
            ledger['claims'].append(dict(claim, id=cid, status=status, reason='尚未复核', aspect=aspect, evidence=[]))
            text += f'\n<!-- agentsmd:claim {cid} -->\n{note}\n<!-- agentsmd:endclaim -->\n'
        self.doc.write_text(text)
        artifacts.write_json(self.mp, mapping)
        captured = evidence.capture(self.root, ledger, self.reports, mapping=artifacts.read_json(self.mp), confirm=['run-success'])
        artifacts.write_json(self.ep, captured)
        checked = {}
        self.assertEqual(evidence.check(self.root, captured, mapping, self.reports, eligibility=checked)[0], [])
        scope = child['id'], child['document']
        self.assertEqual(checked[scope].confirmed, {'run-success'})
        self.assertEqual(checked[scope].unknown, {'run-input'})
        self.assertEqual(checked[scope].inferred, {'run-failure'})
        self.assertFalse(checked[('.', mapping['modules'][0]['document'])].confirmed)
        bad = copy.deepcopy(captured)
        bad['claims'][0]['evidence'][0]['snippet_hash'] = '0' * 64
        self.assertTrue(evidence.check(self.root, bad, mapping, self.reports, eligibility=checked)[0])
        self.assertEqual(checked[scope].invalid, {'run-success'})
        self.assertFalse(checked[scope].confirmed)
        # Passing a global status list cannot re-qualify an invalid claim.
        issues, _ = modules.check(self.root, mapping, self.reports, confirmed_ids={'run-success'}, ledger=bad)
        self.assertIn('sampled guide needs reviewed content', ' '.join(issues))
        before = self.before()
        def break_citation(*args):
            return draft.relocate_links(*args).replace('src/service.py#L1-L3', 'src/service.py#L3')
        with patch.object(promotion, 'relocate_links', side_effect=break_citation):
            with self.assertRaisesRegex(ValueError, 'citation line anchor'):
                promotion.promote(self.root, mapping, captured, self.reports, delivery='sampled')
        self.assertEqual(self.before(), before)
        _, published = promotion.promote(self.root, mapping, captured, self.reports, delivery='sampled')
        self.assertEqual([c['status'] for c in published['claims']], ['confirmed', 'unknown', 'inferred'])
        self.cli('verify.py', '--delivery', 'sampled', '--json')

    def test_sampled_claims_cannot_leak_between_root_and_child_or_through_bad_markers(self):
        text, ledger = self.sampled_scaffold()
        root = self.directory / 'AGENTS.md'
        original = root.read_text()
        root.write_text(original.replace('本项目用于整数计算。', ''))
        claim, = ledger['claims']
        valid = text.replace(claim['statement'], '返回加一的结果。\n' + CITATION)
        self.doc.write_text(valid)
        claim.update(status='confirmed', evidence=[dict(path='src/service.py', line=1, end_line=3, role='implementation')])
        claim.pop('reason')
        artifacts.write_json(self.ep, evidence.capture(self.root, ledger, self.reports))
        self.accept_claim()
        self.assert_sampled_rejected('.: sampled guide needs reviewed content')
        root.write_text(original)
        for suffix, error in [('<!-- agentsmd:claim missing -->\n有效说明。\n<!-- agentsmd:endclaim -->', 'missing from ledger'),
                              ('<!-- agentsmd:claim broken -->\n有效说明。', 'unbalanced claim'),
                              ('<!-- agentsmd:claim run-success -->\n重复。\n<!-- agentsmd:endclaim -->', 'duplicate/nested claim')]:
            with self.subTest(error=error):
                self.doc.write_text(valid + '\n' + suffix)
                self.assert_sampled_rejected(error)

    def test_legacy_session_preserved_and_rebuilt_in_a_new_directory(self):
        self.preview()
        self.legacy('strict-v1')
        saved = artifacts.read_json(self.mp)
        self.doc.write_text('手写的旧版预览内容。')
        for version in (None, 'strict-v1', 'strict-v2'):
            if version:
                saved['guide_format'] = version
            else:
                saved.pop('guide_format')
            artifacts.write_json(self.mp, saved)
            self.rejected('legacy preview')
            for args in ((), ('--map', str(self.mp))):
                self.cli('draft.py', *args, failure='--new-preview')
            self.assertEqual(artifacts.read_json(self.mp), saved)
        self.cli('draft.py', '--new-preview', '--out-dir', '.agentsmd/drafts/next')
        self.assertEqual(self.doc.read_text(), '手写的旧版预览内容。')
        self.assertNotIn(FEATURE_DESCRIPTION, (self.directory / 'next' / self.final.name).read_text())
        self.assertEqual(artifacts.read_json(self.directory / 'next/modules.draft.json')['guide_format'], 'strict-v3')

    def test_strict_v1_is_readable_but_rebuilt_without_old_evidence_or_markup(self):
        original = self.legacy('strict-v1')
        self.cli('verify.py', *FLAGS)
        self.final.write_text(original + '\n[坏链接](../../../obsolete)\n<!-- agentsmd:draft-navigation -->\n')
        # Neither old ledger ranges nor embedded suggestions may override current candidates.
        item = self.module['review']['capabilities'][0]['aspects']['success']
        item['evidence'] = [dict(path='src/service.py', line=777, role='implementation')]
        self.ledger['claims'][0]['evidence'][0]['line'] = 777
        self.helper.save(self.case, self.reports, self.mapping, self.ledger)
        before = self.before()
        self.cli('draft.py', '--write', failure='requires a preview')
        self.cli('draft.py')
        text = self.doc.read_text()
        self.assertNotIn('坏链接', text)
        self.assertNotIn(FEATURE_DESCRIPTION, text)
        self.assertIn('| `run` | Run |  |  |', text)
        self.assertNotIn('777', text)
        claim, = artifacts.read_json(self.ep)['claims']
        self.assertEqual(claim['status'], 'unknown')
        self.assertEqual(claim['evidence'][0]['line'], 3)
        cap = artifacts.read_json(self.mp)['modules'][1]['review']['capabilities'][0]
        self.assertNotIn('evidence', cap['aspects']['success'])
        self.rejected('unfinished draft')
        self.assertEqual(self.before(), before)

    def test_obsolete_ledger_cannot_block_or_supply_rebuilt_claims(self):
        self.legacy()
        self.case.write('.agentsmd/evidence.json', '{"old_records": ["retired"]}')
        before = self.before()
        self.cli('draft.py')
        self.assertEqual(self.before(), before)
        self.assertEqual(artifacts.read_json(self.ep)['claims'][0]['status'], 'unknown')
        self.assertNotIn('old_records', artifacts.read_json(self.ep))
        self.cli('draft.py')
        self.assertEqual(self.before(), before)
        self.rejected('description for capability run')

    def test_unpublished_plan_keeps_explicit_candidate_ranges_without_confirming_them(self):
        self.final.unlink()
        (self.root / 'AGENTS.md').unlink()
        (self.root / '.agentsmd/evidence.json').unlink()
        mapping = modules.plan(self.root, self.reports)
        ref = dict(path='src/service.py', line=1, end_line=2, role='implementation')
        cap = dict(id='run', title='Run', aspects=dict(input=dict(status='pending', evidence=[ref])))
        mapping['modules'][1]['review']['capabilities'] = [cap]
        out, claims = draft.generate(self.root, mapping, self.reports)
        self.assertEqual(out['guide_format'], 'strict-v3')
        self.assertEqual(next(c for c in claims if c['aspect'] == 'input')['evidence'], [ref])
        self.assertTrue(all(c['status'] == 'unknown' for c in claims))

    def test_rebuild_requires_current_analysis_and_ownership(self):
        self.legacy('strict-v1')
        before = self.before()
        self.case.write('src/service.py', 'def run(value): return value - 1\n')
        self.cli('draft.py', failure='source index stale')
        self.case.write('src/other.py', 'pass\n')
        self.cli('draft.py', failure='selection is stale')
        with self.assertRaisesRegex(ValueError, 'map scope is stale'):
            draft.generate(self.root, self.mapping, self.case.reports(), self.ledger)
        self.assertFalse(self.mp.exists())
        self.assertEqual(self.before(), before)

    def test_commands_and_signatures_are_not_discarded_as_id_prefixes(self):
        original = self.legacy()
        self.final.write_text(original.replace(LEGACY, '- `run --dry-run` 只校验参数，不写入数据库。'))
        self.cli('draft.py')
        self.rejected('description for capability run')
        for i, label in enumerate(('`run --dry-run`', '`run(value: number): number`', '`run --limit=3`')):
            with self.subTest(label=label):
                body = '- ' + label + ' 只校验参数，不写入数据库。'
                self.final.write_text(original.replace(LEGACY, body))
                out, _ = draft.generate(self.root, self.mapping, self.reports, self.ledger,
                                        out_dir=f'.agentsmd/drafts/command-{i}')
                text = (self.root / out['modules'][1]['document']).read_text()
                self.assertNotIn(body, text)
                self.assertIn('| `run` | Run |  |', text)

    def test_rebuild_does_not_convert_compact_signatures_to_features(self):
        original = self.legacy()
        for i, label in enumerate(('run(value: number): number', 'run(value): number',
                                   'run(callback: (value: number) => void): Promise<void>', 'run(value: number',
                                   '`run(value: number): number`', '[run](https://example.org)',
                                   '[Run: task](#入口)', 'https://example.org', '`run --dry-run` 只校验参数。')):
            with self.subTest(label=label):
                body = 'ID | 功能\n---|---\nrun | ' + label
                self.final.write_text(original.replace(LEGACY, body))
                out, claims = draft.generate(self.root, self.mapping, self.reports, self.ledger,
                                             out_dir=f'.agentsmd/drafts/colon-{i}')
                text = (self.root / out['modules'][1]['document']).read_text()
                self.assertNotIn(body, text)
                self.assertIn('| `run` | Run |  |', text)
                with self.assertRaisesRegex(ValueError, 'description for capability run'):
                    promotion.promote(self.root, out, evidence.capture(self.root, {'claims': claims}, self.reports),
                                      self.reports)

    def test_rebuild_uses_registered_title_instead_of_formatted_legacy_label(self):
        original = self.legacy()
        for i, name in enumerate(('[Run: task](https://example.org)', '`run --mode:check`',
                                   '获取（RPC）', '读取(API: v1)', '单项')):
            with self.subTest(name=name):
                body = 'ID | 功能\n---|---\nrun | ' + name + '：校验输入并返回结果。'
                self.final.write_text(original.replace(LEGACY, body))
                out, _ = draft.generate(self.root, self.mapping, self.reports, self.ledger,
                                        out_dir=f'.agentsmd/drafts/display-{i}')
                text = (self.root / out['modules'][1]['document']).read_text()
                self.assertNotIn(body, text)
                self.assertIn('| `run` | Run |  |  |', text)

    def test_write_rejects_legacy_subheadings_and_missing_tables_or_rows_before_any_write(self):
        original = self.final.read_text()
        self.final.write_text(original.replace(FINAL_TABLE, '### `run`\n对合法输入返回输入加一。'))
        before = self.before()
        self.cli('draft.py', '--write', failure='requires a preview')
        self.assertEqual(self.before(), before)
        self.final.write_text(original)
        self.preview()
        self.cli('draft.py', '--promote')
        original = self.final.read_text()
        table = original[original.index('| 能力 ID |'):].split('\n<!-- agentsmd:endcontent', 1)[0]
        self.assertEqual(len(table.splitlines()), 3)
        for text, message in (
                (original.replace(table, ''), 'creating a strict feature table'),
                (original.replace(table.splitlines()[-1], ''), 'adding feature rows'),
                (None, 'creating a guide')):
            with self.subTest(message=message):
                if text is None:
                    self.final.unlink()
                else:
                    self.final.write_text(text)
                before = self.before()
                self.cli('draft.py', '--write', failure=message)
                self.assertEqual(self.before(), before)

    def test_write_touches_only_navigation_in_existing_strict_guides(self):
        self.preview()
        self.cli('draft.py', '--promote')
        before = self.before()
        root = self.root / 'AGENTS.md'
        root.write_bytes(b'Existing notes.  \r\n')
        text = self.final.read_text().split('<!-- agentsmd:claim run-success -->')[1].split('<!-- agentsmd:endclaim -->')[1]
        self.final.write_bytes(text.replace('\n', '\r\n').encode())
        self.cli('draft.py', '--write')
        self.assertTrue(root.read_bytes().startswith(b'Existing notes.  \r\n'))
        self.assertNotIn('placeholder', root.read_text())
        self.assertIn('agentsmd:draft-navigation', root.read_text())
        self.assertEqual(self.final.read_bytes(), text.replace('\n', '\r\n').encode())
        for name in ('modules', 'evidence'):
            path = '.agentsmd/' + name + '.json'
            self.assertEqual((self.root / path).read_bytes(), before[path])
            self.assertFalse((self.root / '.agentsmd' / (name + '.draft.json')).exists())

    def test_write_preserves_navigation_examples_and_replaces_only_the_real_block(self):
        self.preview()
        self.cli('draft.py', '--promote')
        original = self.final.read_text().split(NAV_START)[0]
        example = f'```markdown\n{NAV_START}\n请勿删除人工配置示例。\n{NAV_END}\n```\n'
        before = (original + example).replace('\n', '\r\n').encode()
        self.final.write_bytes(before)
        self.cli('draft.py', '--write')
        current = self.final.read_bytes()
        self.assertTrue(current.startswith(before))
        self.assertEqual(current.count(NAV_START.encode()), 2)
        self.assertNotIn(b'\n', current.replace(b'\r\n', b''))
        self.cli('draft.py', '--write')
        self.assertEqual(current, self.final.read_bytes())
        self.cli('verify.py', *FLAGS)

    def test_navigation_mask_and_replacement_ignore_markers_in_examples(self):
        for wrapper in ('`{}`', '    {}', '<pre>\n{}\n</pre>', '<span title="{}">例子</span>', '```\n{}\n```',
                        '> <pre\n> title="</pre>">\n> {}\n> </pre>', '- <pre>\n  <!-- </pre> -->\n  {}\n  </pre>',
                        '> <pre>\n> <span title="</pre>\n> text">\n> {}\n> </span></pre>',
                        '- <pre>first</pre>\n  text\nlazy\n  <pre>\n  <!-- </pre> -->\n  {}\n  </pre>',
                        '<details>\n<pre><code>\n{}\n</code></pre>\n</details>',
                        '<div><PRE class="sample">\n{}\n</PRE></div>', '示例 <pre>{}</pre>'):
            with self.subTest(wrapper=wrapper):
                raw = wrapper.format(NAV_START) + '\n\n## 主要功能\n' + LEGACY + '\n\n' + wrapper.format(NAV_END)
                self.assertEqual(completeness.without_navigation(raw), raw)
                expected = raw + f'\n\n{NAV_START}\n新导航\n{NAV_END}\n'
                self.assertEqual(draft.replace_managed(raw, 'draft-navigation', '新导航'), expected)
                self.assertEqual(completeness.without_navigation(expected)[:len(raw)], raw)

    def test_nested_pre_protects_navigation_and_claim_examples_during_write(self):
        self.preview()
        self.cli('draft.py', '--promote')
        example = ('<details>\n<summary>示例</summary>\n<pre><code>\n' + NAV_START +
                   '\n保留人工配置。\n<!-- agentsmd:claim run-success -->示例<!-- agentsmd:endclaim -->\n' +
                   NAV_END + '\n</code></pre>\n</details>\n')
        original = self.final.read_text().split(NAV_START)[0] + example
        self.final.write_text(original)
        self.cli('draft.py', '--write')
        updated = self.final.read_text()
        self.assertTrue(updated.startswith(original))
        self.assertEqual(updated.count(NAV_START), 2)
        self.cli('draft.py', '--write')
        self.assertEqual(self.final.read_text(), updated)
        self.cli('verify.py', *FLAGS)

    def test_pre_closes_only_at_a_real_end_tag_before_navigation_writes(self):
        self.preview()
        self.cli('draft.py', '--promote')
        original = self.final.read_text().split(NAV_START)[0]
        example = f'{NAV_START}\n保留人工示例。\n{NAV_END}\n'
        for opening in ('<pre>\n<!-- literal </pre> -->', '<pre title="</pre>">',
                        '<pre>\n<span title="</pre>">示例</span>', '<pre>\n<pre>nested</pre>',
                        '<details>\n\n<PRE>\n<!--\n</pre>\n-->'):
            with self.subTest(opening=opening):
                end = '</pre>\n' + ('\n</details>\n' if opening.startswith('<details>') else '')
                before = (original + opening + '\n' + example + end).replace('\n', '\r\n').encode()
                self.final.write_bytes(before)
                self.cli('draft.py', '--write')
                updated = self.final.read_bytes()
                self.assertTrue(updated.startswith(before))
                self.assertEqual(updated.count(NAV_START.encode()), 2)
                self.cli('draft.py', '--write')
                self.assertEqual(self.final.read_bytes(), updated)
                self.cli('verify.py', *FLAGS)

    def test_navigation_cannot_split_or_contain_a_claim_during_publication_or_write(self):
        text = self.preview()
        opening, closing = '<!-- agentsmd:claim run-success -->', '<!-- agentsmd:endclaim -->'
        base = text.split(closing, 1)[1].split(NAV_START)[0] + '\n[父模块](AGENTS.md)\n'
        row = ROW.replace(FEATURE_DESCRIPTION, opening + FEATURE_DESCRIPTION)
        crossed = base.replace(ROW, row + '\n' + NAV_START + '\n' + closing + '\n' + NAV_END)
        error = 'draft-navigation overlaps claim'
        self.doc.write_text(crossed)
        ledger = self.ep.read_bytes()
        self.cli('evidence.py', 'capture', '--map', str(self.mp), failure=error)
        self.assertEqual(self.ep.read_bytes(), ledger)
        self.rejected(error)
        self.cli('draft.py', '--map', str(self.mp), failure=error)
        self.assertEqual(self.doc.read_text(), crossed)
        self.doc.write_text(text)
        self.cli('draft.py', '--promote')
        original = self.final.read_text()
        for left, right in ((opening + NAV_START, closing + NAV_END), (NAV_START + opening, NAV_END + closing),
                            (opening + NAV_START, NAV_END + closing), (NAV_START + opening, closing + NAV_END)):
            with self.subTest(left=left, right=right):
                body = original.split(closing, 1)[1].split(NAV_START)[0]
                self.final.write_text(body + left + '\n正文\n' + right + '\n')
                before = self.before()
                self.cli('draft.py', '--write', failure=error)
                self.assertEqual(self.before(), before)
                self.cli('verify.py', *FLAGS, failure=error)

    def test_unclosed_examples_cannot_swallow_appended_navigation(self):
        self.preview()
        self.cli('draft.py', '--promote')
        root = self.root / 'AGENTS.md'
        root.write_text(root.read_text().split(NAV_START)[0])
        original = self.final.read_text().split(NAV_START)[0]
        for opening in ('```markdown', '~~~', '<pre>', '<details>\n<pre>'):
            with self.subTest(opening=opening):
                self.final.write_text(original + opening + '\n未闭合的示例。\n')
                before = self.before()
                self.cli('draft.py', '--write', failure='cannot place managed draft-navigation')
                self.assertEqual(before, self.before())
        self.final.write_text(original + '```md\n示例。\n```\n')
        self.cli('draft.py', '--write')
        self.assertEqual(self.final.read_text().count(NAV_START), 1)

    def test_navigation_boundaries_cannot_split_markdown_tables(self):
        text = self.preview()
        base = text.split(NAV_START)[0] + '\n[父模块](AGENTS.md)\n'
        inline = NAV_START + '导航' + NAV_END
        bad = base.replace(FEATURE_DESCRIPTION, FEATURE_DESCRIPTION + inline)
        error = 'draft-navigation marker inside Markdown table'
        self.doc.write_text(bad)
        ledger = self.ep.read_bytes()
        self.rejected(error)
        self.cli('evidence.py', 'capture', '--map', str(self.mp), failure=error)
        self.assertEqual(ledger, self.ep.read_bytes())
        self.cli('draft.py', '--map', str(self.mp), failure=error)
        self.assertEqual(self.doc.read_text(), bad)
        # Literal markers and a complete statistics table inside navigation are safe.
        self.doc.write_text(text.replace(FEATURE_DESCRIPTION, FEATURE_DESCRIPTION + '`' + inline + '`'))
        self.confirm('behavior')
        self.cli('draft.py', '--promote')
        self.cli('draft.py', '--write')
        self.cli('verify.py', *FLAGS)
        original = self.final.read_text().rsplit(NAV_START, 1)[0]
        table = '列一 | 列二\n---|---\n内容 | '
        for body in (table + inline, table + NAV_START + '\n' + NAV_END,
                     NAV_START + '\n' + table + NAV_END, '列一' + inline + ' | 列二\n---|---\n内容 | 备注'):
            with self.subTest(body=body):
                self.final.write_text(original + '\n' + body + '\n')
                before = self.before()
                self.cli('draft.py', '--write', failure=error)
                self.assertEqual(before, self.before())

    def test_example_claim_marker_does_not_suppress_the_real_draft(self):
        example = '```md\n<!-- agentsmd:claim run-success -->\n示例\n<!-- agentsmd:endclaim -->\n```\n'
        self.final.write_text(example + self.final.read_text().split('<!-- agentsmd:endclaim -->')[1])
        out, claims = draft.generate(self.root, self.mapping, self.reports)
        doc = out['modules'][1]['document']
        self.assertIn(example, (self.root / doc).read_text())
        self.assertIn('待核实', evidence.blocks(self.root, doc)['run-success'])
        self.assertEqual(claims[0]['status'], 'unknown')

    def test_bad_navigation_pair_blocks_the_entire_batch(self):
        self.preview()
        self.cli('draft.py', '--promote')
        root = self.root / 'AGENTS.md'
        root.write_text(root.read_text().split(NAV_START)[0])
        original = self.final.read_text().split(NAV_START)[0]
        for suffix in (NAV_END + '\n' + NAV_START, NAV_START, NAV_END, (NAV_START + '\n' + NAV_END + '\n') * 2):
            with self.subTest(suffix=suffix):
                self.final.write_text(original + suffix)
                before = self.before()
                self.cli('draft.py', '--write', failure='unbalanced/duplicate managed')
                self.assertEqual(self.before(), before)

    def test_old_compact_tables_and_notes_remain_only_in_the_original(self):
        original = self.legacy()
        for i, body in enumerate(('- `run` 校验输入并返回结果。', '计算（`run`）校验输入并返回结果。',
                                  '- [run](#入口) 校验输入并返回结果。',
                                  '### `run`\n校验输入并返回结果。',
                                  '功能 | 说明\n---|---\nRun | 校验输入并返回结果。',
                                  'ID | 功能 | 审阅状态\n---|---|---\nrun | 单项：校验输入并返回结果。 | 已审阅',
                                  'ID | 功能 | 说明\n---|---|---\nrun | 单项 | 接收 int \\| float，校验输入并返回结果。')):
            with self.subTest(body=body):
                self.final.write_text(original.replace(LEGACY, body) + '\n人工备注。\n')
                directory = f'.agentsmd/drafts/legacy-{i}'
                out, claims = draft.generate(self.root, self.mapping, self.reports, self.ledger, out_dir=directory)
                text = (self.root / out['modules'][1]['document']).read_text()
                self.assertNotIn('校验输入并返回结果。', text)
                self.assertNotIn('人工备注。', text)
                self.assertNotIn('已审阅', text)
                self.assertIn('人工备注。', self.final.read_text())
                self.assertIn('| `run` | Run |  |  |', text)
                self.assertTrue(all(c['status'] == 'unknown' for c in claims))

    def test_ambiguous_or_incomplete_entries_never_create_behavior(self):
        original = self.legacy()
        for i, body in enumerate(('- run 校验输入。\n- run 逐项汇总。', '- run 仅抽样审阅，功能点清单不完整。',
                                  'ID | 功能 | 说明\n---|---|---\nmissing | Run | 逐项计算。',
                                  'ID | 功能 | 说明 | 测试文件\n---|---|---|---\nrun | Run | | service_test.go',
                                  '调用计算（run）返回结果。', '详见[运行](#运行)。',
                                  '### 依赖清单\nID | 用途\n---|---\nrun | 调用依赖并写入缓存。',
                                  '分类 | ID | 文件数 | 说明\n---|---|---|---\n接口 | run | 1 | 提供参数检查。',
                                  '```md\nrun 校验输入并返回结果。\n```')):
            with self.subTest(body=body):
                self.final.write_text(original.replace(LEGACY, body))
                before = self.before()
                out, claims = draft.generate(self.root, self.mapping, self.reports, self.ledger,
                                             out_dir=f'.agentsmd/drafts/case-{i}')
                text = (self.root / out['modules'][1]['document']).read_text()
                self.assertNotIn(body, text)
                self.assertIn('| `run` | Run |  |', text)
                captured = evidence.capture(self.root, {'claims': claims}, self.reports)
                with self.assertRaisesRegex(ValueError, 'description for capability run'):
                    promotion.promote(self.root, out, captured, self.reports)
                self.assertEqual(self.before(), before)

    def test_strict_table_rejects_legacy_fallback_duplicates_and_unbound_evidence(self):
        text = self.preview()
        for replacement, error in (
                (LEGACY, 'strict-v3'), (FEATURE_TABLE + '\n' + ROW, 'duplicate capability'),
                (FEATURE_TABLE.replace('`run`', ''), 'empty capability'),
                (FEATURE_TABLE.replace('`run`', 'bad'), 'unknown or empty capability'),
                (FEATURE_TABLE.replace('Run |', ' |'), 'empty feature name'),
                (FEATURE_TABLE.replace('Run | ' + FEATURE_DESCRIPTION, 'Single item | Single item'),
                 'section behavior: review stale'),
                (FEATURE_TABLE.replace(FEATURE_DESCRIPTION, '仅抽样审阅，待进一步分析。'), 'section behavior: review stale'),
                (FEATURE_TABLE.replace(FEATURE_DESCRIPTION, 'run({id}: Params = {}): Result'), 'section behavior: review stale'),
                (FEATURE_TABLE.replace(CITATION, ''), 'missing visible citation'),
                (FEATURE_TABLE.replace(CITATION, '<span hidden>' + CITATION + '</span>'), 'missing visible citation'),
                (FEATURE_TABLE.replace('L1-L3', 'L2'), 'not in confirmed capability evidence'),
                (FEATURE_TABLE.replace('#L1-L3', '#L1'), 'anchor'),
                ('```md\n' + FEATURE_TABLE + '\n```', 'strict-v3')):
            with self.subTest(replacement=replacement):
                self.doc.write_text(text.replace(FEATURE_TABLE, replacement))
                self.rejected(error)

    def add_batch(self, mapping, ledger):
        caps = mapping['modules'][1]['review']['capabilities']
        second = copy.deepcopy(caps[0])
        second.update(id='batch', title='批量计算', claims=['batch-success'])
        second['aspects']['success']['claims'] = ['batch-success']
        caps.append(second)
        ledger['claims'].append(dict(ledger['claims'][0], id='batch-success', capability='batch',
                                    evidence=[dict(path='src/service.py', line=3, role='implementation')]))
        prefix = '../../' if 'preview' in mapping else ''
        return ('\n<!-- agentsmd:claim batch-success -->\n逐项计算并返回结果。\n'
                f'[src/service.py:L3]({prefix}src/service.py#L3)\n<!-- agentsmd:endclaim -->\n')

    def test_rebuild_does_not_bind_dependencies_on_continuation_lines(self):
        original = self.legacy()
        block = self.add_batch(self.mapping, self.ledger)
        for i, body in enumerate(('- batch 逐项校验输入后调用\nrun 并合并返回结果。',
                                  'batch 逐项校验输入后调用\nrun 并合并返回结果。',
                                  '- batch 逐项校验输入。\nrun 处理校验通过的输入。',
                                  '- batch 逐项校验输入。\n  - run 处理校验通过的输入。',
                                  '> batch 调用依赖\nrun 并返回结果。')):
            with self.subTest(body=body):
                self.final.write_text(original.replace(LEGACY, body) + block)
                ledger = evidence.capture(self.root, self.ledger, self.reports)
                self.helper.save(self.case, self.reports, self.mapping, ledger)
                if i == 0:
                    self.cli('draft.py')
                    text = self.doc.read_text()
                    self.rejected('description for capability run')
                else:
                    out, _ = draft.generate(self.root, self.mapping, self.reports, ledger,
                                            out_dir=f'.agentsmd/drafts/wrap-{i}')
                    text = (self.root / out['modules'][1]['document']).read_text()
                self.assertIn('| `run` | Run |  |', text)
                self.assertNotIn(body, text)
                self.assertIn('| `batch` | 批量计算 |  |  |', text)

    def test_rebuild_does_not_infer_sibling_items_from_old_wrapped_prose(self):
        original = self.legacy()
        block = self.add_batch(self.mapping, self.ledger)
        for i, body in enumerate(('- batch 逐项校验输入后调用\n  run 并合并返回结果。\n- run 校验输入。',
                                  'batch 逐项校验输入。\nrun 校验输入。',
                                  'batch 逐项校验输入\n\nrun 校验输入。')):
            with self.subTest(body=body):
                self.final.write_text(original.replace(LEGACY, body) + block)
                ledger = evidence.capture(self.root, self.ledger, self.reports)
                out, claims = draft.generate(self.root, self.mapping, self.reports, ledger,
                                             out_dir=f'.agentsmd/drafts/valid-{i}')
                text = (self.root / out['modules'][1]['document']).read_text()
                self.assertIn('| `run` | Run |  |  |', text)
                self.assertIn('| `batch` | 批量计算 |  |  |', text)
                self.assertNotIn('逐项校验输入', text)
                self.assertEqual({(c['capability'], c['status']) for c in claims},
                                 {('run', 'unknown'), ('batch', 'unknown')})

    def test_new_capabilities_need_their_own_rows_and_evidence(self):
        text = self.preview()
        mapping, ledger = artifacts.read_json(self.mp), artifacts.read_json(self.ep)
        block = self.add_batch(mapping, ledger)
        self.doc.write_text(text.replace(FEATURE_DESCRIPTION, '批量计算复用[单项计算](#入口)（run）并汇总。') + block)
        artifacts.write_json(self.mp, mapping)
        artifacts.write_json(self.ep, evidence.capture(self.root, ledger, self.reports))
        self.rejected('for capability batch')
        self.cli('draft.py')
        self.assertIn('| `batch` | 批量计算 |  | [src/service.py:L3]', self.doc.read_text())
        current = self.doc.read_text().replace('批量计算 |  |', '批量计算 | 逐项计算。 |')
        self.doc.write_text(current.replace('L3](../../src/service.py#L3)', 'L1-L3](../../src/service.py#L1-L3)', 1))
        self.rejected('not in confirmed capability evidence')
        self.doc.write_text(current)
        self.accept_claim('batch-success')
        self.confirm('behavior')
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_fresh_root_with_sources_starts_with_a_strict_table_and_no_invented_coverage(self):
        self.case.write('entry.py', 'def execute(): return 1\n')
        reports = self.case.reports()
        mapping = modules.plan(self.root, reports)
        out, claims = draft.generate(self.root, mapping, reports)
        self.assertEqual(out['guide_format'], 'strict-v3')
        root = out['modules'][0]
        original = (self.root / root['document']).read_text()
        self.assertIn('## 功能点清单\n\n<!-- agentsmd:content behavior -->\n| 能力 ID | 功能名称 | 行为说明 | 源码证据 |', original)
        self.assertNotIn('| `unclassified` |', original)
        self.assertTrue(all(c['status'] == 'unknown' for c in claims))
        self.assertEqual(root['review']['scope'], 'unreviewed')
        root['review']['capabilities'] = [dict(id='execute', title='执行', aspects={})]
        artifacts.write_json(self.mp, out)
        draft.generate(self.root, out, reports, {'claims': claims})
        text = (self.root / root['document']).read_text()
        self.assertEqual(text.count('| 能力 ID |'), 1)
        self.assertIn('| `execute` | 执行 |  |  |', text)

    def test_claim_identity_and_visible_evidence_are_independent_of_the_table(self):
        text = self.preview()
        claim = artifacts.read_json(self.ep)['claims'][0]
        for body, error in [('This is a partial review.\n' + CITATION, 'claim confirmation'),
                            ('仅抽样审阅，待进一步分析。\n' + CITATION, 'claim confirmation'),
                            ('返回结果。\n说明 <span hidden>内容</div>' + CITATION + '</span>', 'missing visible citation'),
                            ('返回结果。\n说明 <span hidden><button>点击\n\n' + CITATION +
                             '\n\n</button></span>', 'missing visible citation')]:
            with self.subTest(body=body):
                self.doc.write_text(text.replace(claim['statement'], body))
                artifacts.write_json(self.ep, evidence.capture(self.root, {'claims': [claim]}, self.reports))
                self.rejected(error)
        self.doc.write_text(text)
        artifacts.write_json(self.ep, {'root': str(self.root), 'claims': [dict(claim, aspect='input')]})
        self.rejected('matching covered capability aspect')

    def test_pre_in_table_cell_keeps_hidden_evidence_hidden_and_relocates_visible_links(self):
        text = self.preview()
        claim = artifacts.read_json(self.ep)['claims'][0]
        table = '对合法输入加一。\n\n| 分支 | 实现 |\n|---|---|\n'
        for tag in ('div', 'span'):
            with self.subTest(tag=tag):
                hidden = table + f'| 正常 | <{tag} hidden><pre>示例</pre> {CITATION}</{tag}> |'
                self.doc.write_text(text.replace(claim['statement'], hidden))
                artifacts.write_json(self.ep, evidence.capture(self.root, {'claims': [claim]}, self.reports))
                self.rejected('missing visible citation')
        visible = table + f'| <pre>示例 | {CITATION} |'
        self.doc.write_text(text.replace(claim['statement'], visible) + '\n## 补充\n\n' + CITATION + '\n')
        self.accept_claim()
        self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)
        published = self.final.read_text()
        self.assertNotIn('../../src/', published)
        self.assertEqual(published.count(CITATION.replace('../../src/', 'src/')), 3)

    def test_excluded_markdown_lists_cannot_supply_a_confirmed_claim(self):
        text = self.preview()
        claim = artifacts.read_json(self.ep)['claims'][0]
        for scope in ('已抽样审阅，未覆盖以下内容：\n1. 校验请求\n2. 失败后回滚。',
                      '未覆盖的分支：\n\n- 失败时拒绝请求。\n- 事务回滚。'):
            with self.subTest(scope=scope):
                self.doc.write_text(text.replace(claim['statement'], scope + '\n\n' + CITATION))
                artifacts.write_json(self.ep, evidence.capture(self.root, {'claims': [claim]}, self.reports))
                self.rejected('claim confirmation')
        body = scope + '\n\n对合法输入加一。\n' + CITATION
        self.doc.write_text(text.replace(claim['statement'], body))
        self.accept_claim()
        self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_review_scope_disclaimers_cannot_prove_a_feature_or_claim(self):
        text = self.preview()
        ledger = artifacts.read_json(self.ep)
        statement = ledger['claims'][0]['statement'].splitlines()[0]
        for note in ('已抽样审阅，未覆盖所有业务逻辑。', '本模块仅做了抽样审阅，功能清单可能不完整。',
                     '已抽样审阅，仅检查 2/15 的源文件。', '已抽样审阅，仅检查 `2/15` 的源文件。',
                     '已抽样审阅，仅检查 `src/service.py`。',
                     '已抽样审阅，未覆盖的分支：失败时拒绝请求。',
                     '已抽样审阅，未覆盖以下内容：1. 请求校验，2. 失败后回滚。',
                     '已抽样审阅，未覆盖以下内容：请求校验，失败后回滚。',
                     '已抽样审阅，未覆盖以下内容：失败时拒绝请求。',
                     '已抽样审阅，未覆盖以下内容：请求校验、失败后回滚。',
                     '已抽样审阅，未覆盖校验失败时返回错误的分支。',
                     '已抽样审阅，未覆盖所有业务逻辑及异常处理（包括事务回滚）。',
                     '抽样审阅，未覆盖以下内容：异常处理、缓存失效、事务回滚。',
                     '已抽样审阅，未覆盖所有业务逻辑及异常处理。',
                     '已抽样审阅，未覆盖全部核心业务逻辑。', '抽样审阅了部分入口和测试。'):
            for target, error in ((FEATURE_DESCRIPTION, 'section behavior: review stale'),
                                  (statement, 'claim confirmation')):
                with self.subTest(note=note, target=target):
                    self.doc.write_text(text.replace(target, note))
                    artifacts.write_json(self.ep, evidence.capture(self.root, ledger, self.reports))
                    self.rejected(error)
        detail = '已抽样审阅，未覆盖所有业务逻辑。对合法输入返回输入加一。'
        self.doc.write_text(text.replace(FEATURE_DESCRIPTION, detail).replace(statement, detail))
        self.accept_claim()
        self.confirm('behavior')
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_sampling_operations_can_explain_a_feature_and_a_confirmed_claim(self):
        text = self.preview()
        statement = artifacts.read_json(self.ep)['claims'][0]['statement'].splitlines()[0]
        for operation in ('按比例抽样检查上传文件的完整性。', '每分钟抽样检查上传文件的校验和。', '仅验证配置文件。',
                          '已抽样审阅，未覆盖缓存逻辑，按用户 ID 去重。',
                          '未覆盖的配置项沿用上级配置。', '未覆盖配置时使用默认值。',
                          '已抽样审阅，未覆盖的分支：1. 失败后回滚。对合法输入加一。',
                          '已抽样审阅，仅检查 `src/service.py`，校验输入后返回结果。',
                          '每分钟抽样检查 `10%` 的上传文件。',
                          '已抽样审阅，未覆盖配置文件，路径无效时重试。',
                          '每分钟抽样检查 10% 的上传文件。', '每分钟抽样检查 1/10 的上传文件。'):
            with self.subTest(operation=operation):
                self.doc.write_text(text.replace(FEATURE_DESCRIPTION, operation).replace(statement, operation))
                self.accept_claim()
                self.confirm('behavior')
                self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_navigation_status_uses_visible_fields_and_ignores_examples(self):
        text = self.preview()
        complete = '已登记完整审阅范围；仍须运行交付校验。'
        for note in ('**抽样审阅**，未完成整个模块。', '审阅范围：抽样（2/15 个文件）。',
                     'Partial review: 2 of 15 files.', '审阅状态：未审阅。',
                     '| 审阅状态 | 范围 |\n|---|---|\n| **抽样** | src |'):
            with self.subTest(note=note):
                self.doc.write_text(text.replace(complete, note))
                self.rejected('generated review status is stale')
        safe = complete + '\n\n<span hidden>抽样审阅</span>\n\n`抽样审阅`\n\n按比例抽样检查上传文件的完整性。'
        self.doc.write_text(text + '\n' + safe)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)
        self.final.write_text(self.final.read_text().replace(complete, '审阅范围：**抽样**。'))
        self.cli('verify.py', *FLAGS, failure='generated review status is stale')

    def test_generated_status_is_bound_to_its_slot_and_migrates_on_refresh(self):
        text = self.preview()
        note = '已登记完整审阅范围；仍须运行交付校验。'
        field = '审阅状态：' + note
        self.assertIn(field, text)
        for replacement in ('审阅进度：已审阅 2/15 个文件，剩余 13 个文件未审。', '审阅范围：部分（2/15 个文件）。',
                            '本模块仅完成了部分代码审阅。', '', '<span hidden>' + field + '</span>',
                            field + '\n\n审阅进度：已审阅 2/15 个文件，剩余 13 个文件未审。',
                            field + '\n\n剩余 13 个文件未审。',
                            field + '\n\n审阅进度：0/15 个文件。',
                            field + '\n\n审阅进度：已审阅 `0/15` 个文件。',
                            field + '\n\n已审阅 `2/15` 个文件。',
                            field + '\n\n已审阅 `0` 个文件。',
                            field + '\n\n已审阅 `12.5%` 个文件。',
                            field + '\n\n' + field,
                            field + '\n\n本次只审阅了 2 个文件，其他文件尚未审阅。',
                            field + '\n\n| 审阅状态 | 范围 |\n|---|---|\n| 抽样 | src |'):
            with self.subTest(replacement=replacement):
                self.doc.write_text(text.replace(field, replacement))
                self.rejected('generated review status is stale')
        # A previous generator wrote just the note. Refresh only the managed region.
        legacy = text.replace(field, note)
        self.doc.write_text(legacy)
        before = self.before()
        self.cli('draft.py', '--map', str(self.mp))
        self.assertEqual(self.before(), before)
        self.assertEqual(self.doc.read_text(), text)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)
        original = self.final.read_text()
        self.final.write_text(original.replace(field, note))
        self.cli('verify.py', *FLAGS, failure='generated review status is stale')
        self.cli('draft.py', '--new-preview', '--out-dir', '.agentsmd/drafts/next')
        self.assertEqual(self.final.read_text(), original.replace(field, note))
        self.assertIn(field, (self.directory / 'next' / self.final.name).read_text())

    def test_free_status_wording_has_no_effect_on_managed_navigation(self):
        text = self.preview()
        before = self.before()
        for field in ('- 阅读范围：抽样审阅，未完成整个模块。', '## 阅读范围\n审阅状态：抽样。',
                      '**审阅状态**：完整。', 'Review status: sampled.', 'Partial review: 2 of 15 files.', '抽样审阅：`2/15` 个文件。',
                      '| 审阅进度 | 模块 |\n|---|---|\n| `0/15` | src |'):
            with self.subTest(field=field):
                self.doc.write_text(text + '\n' + field + '\n')
                self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        safe = ('\n之前的审阅状态：抽样，现在改用新流程。\n\n`阅读范围：抽样。`\n'
                '\n<span hidden>审阅状态：抽样。</span>\n\n订单状态：未完成。\n')
        self.doc.write_text(text.replace('| Run |', '| 审阅状态 |') + safe)
        self.confirm('behavior')
        self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        self.assertEqual(before, self.before())
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)
        self.final.write_text(self.final.read_text() + '\n- 阅读范围：抽样审阅，未完成整个模块。\n')
        before = self.before()
        self.cli('verify.py', *FLAGS)
        self.cli('draft.py', '--write')
        self.assertEqual(before, self.before())

    def test_status_fields_in_tasks_and_business_tables(self):
        text = self.preview()
        for field in ('- [x] 审阅状态：抽样审阅，未完成整个模块。', '* [ ] **阅读范围**：抽样。',
                      '1. [X] Review status: sampled.',
                      '| 模块 | 审阅状态 |\n|---|---|\n| src | 抽样 |'):
            with self.subTest(field=field):
                self.doc.write_text(text + '\n' + field + '\n')
                self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        self.doc.write_text(text + '\n## 审核结果\n\n| 角色 | 审阅状态 |\n|---|---|\n| 管理员 | 已通过 |\n')
        self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_sampled_to_complete_refresh_preserves_authored_v3_prose(self):
        text = self.preview()
        mapping = artifacts.read_json(self.mp)
        for scope in ('sampled', 'complete'):
            mapping['delivery']['mode'] = scope
            mapping['modules'][1]['review']['scope'] = scope
            artifacts.write_json(self.mp, mapping)
            self.cli('draft.py', '--map', str(self.mp))
            current = self.doc.read_text()
            self.assertEqual(current.count('审阅状态：'), 1)
            self.assertEqual('抽样审阅' in current, scope == 'sampled')
            self.assertEqual(text.split(NAV_START)[0], current.split(NAV_START)[0])
            self.cli('verify.py', '--modules', str(self.mp), '--delivery', scope, '--json')
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_sampled_overview_requires_a_visible_generated_notice(self):
        self.preview()
        mapping = artifacts.read_json(self.mp)
        mapping['delivery']['mode'] = 'sampled'
        parent = mapping['modules'][0]
        self.assertFalse(parent['files'])
        parent['review']['scope'] = 'sampled'
        artifacts.write_json(self.mp, mapping)
        self.cli('draft.py', '--map', str(self.mp))
        self.cli('draft.py', '--promote', '--delivery', 'sampled')
        final = self.root / parent['final_document']
        label = '审阅状态：抽样审阅，未完成整个模块。\n\n'
        self.assertIn(label, final.read_text())
        old = final.read_text().replace(label, '')
        flags = ('--delivery', 'sampled', '--json')
        for suffix in ('', '\n<span hidden>抽样审阅：1/2 个文件。</span>\n'):
            final.write_text(old + suffix)
            self.cli('verify.py', *flags, failure='generated review status is stale')
        original = old + '\n抽样审阅：1/2 个文件。\n'
        final.write_text(original)
        self.cli('verify.py', *flags, failure='generated review status is stale')
        final.write_text(old)
        self.cli('draft.py', '--new-preview', '--out-dir', '.agentsmd/drafts/next')
        self.assertEqual(final.read_text(), old)
        next_doc = self.directory / 'next' / final.name
        self.assertIn(label, next_doc.read_text())
        next_map = str(next_doc.parent / 'modules.draft.json')
        self.cli('evidence.py', 'capture', '--map', next_map)
        self.cli('verify.py', '--modules', next_map, *flags)
        next_doc.write_text(original)
        self.cli('draft.py', '--map', next_map, '--promote', '--delivery', 'sampled',
                 failure='generated review status is stale')
        self.assertEqual(final.read_text(), old)

    def test_navigation_target_names_never_declare_review_scope(self):
        self.module['id'] = 'sampled'
        self.mapping['modules'][0]['children'] = ['sampled']
        self.ledger['claims'][0]['module'] = 'sampled'
        self.helper.save(self.case, self.reports, self.mapping, self.ledger)
        self.cli('draft.py')
        self.accept_claim()
        self.confirm('responsibility', 'behavior', 'collaboration', 'tests', module='sampled')
        self.assertIn('- [sampled](', (self.directory / 'AGENTS.md').read_text())
        self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)
        self.cli('draft.py', '--write')
        self.cli('verify.py', *FLAGS)

    def test_strict_feature_rows_cannot_overlap_claims(self):
        text = self.preview()
        ledger = artifacts.read_json(self.ep)
        opening, closing = '<!-- agentsmd:claim run-success -->', '<!-- agentsmd:endclaim -->'
        no_claim = text.split(closing, 1)[1]
        for row in (ROW.replace(FEATURE_DESCRIPTION, opening + FEATURE_DESCRIPTION) + '\n' + closing,
                    ROW.replace(FEATURE_DESCRIPTION, opening + FEATURE_DESCRIPTION + CITATION + closing)):
            with self.subTest(row=row):
                self.doc.write_text(no_claim.replace(ROW, row))
                artifacts.write_json(self.ep, evidence.capture(self.root, ledger, self.reports))
                self.rejected('content overlaps claim')
        # A literal marker is an example, and a separate claim may use its own supporting table.
        self.doc.write_text(text.replace(FEATURE_DESCRIPTION, FEATURE_DESCRIPTION + '`' + opening + '`')
                            .replace(opening + '\n', opening + '\n\n输入 | 输出\n---|---\n合法值 | 加一\n\n'))
        self.accept_claim()
        self.confirm('behavior')
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_registered_parent_capability_requires_review_and_a_matching_covered_aspect(self):
        self.preview()
        mapping, ledger = artifacts.read_json(self.mp), artifacts.read_json(self.ep)
        parent = mapping['modules'][0]
        self.assertFalse(parent['files'])
        capability = dict(id='config', title='配置加载', status='pending', claims=['load-config'], aspects={})
        parent['review'].update(scope='complete', capabilities=[capability])
        doc = self.root / parent['document']
        table = FEATURE_TABLE.replace('`run` | Run', '`config` | 配置加载').replace(FEATURE_DESCRIPTION, '加载默认配置。')
        doc.write_text(doc.read_text() + '\n## 功能点清单\n\n<!-- agentsmd:content behavior -->\n' + table +
                       '\n<!-- agentsmd:endcontent -->\n\n<!-- agentsmd:claim load-config -->\n加载默认配置。\n' + CITATION +
                       '\n<!-- agentsmd:endclaim -->\n')
        ref = ledger['claims'][0]['evidence'][0]
        ledger['claims'].append(dict(id='load-config', module=parent['id'], document=parent['document'],
                                     kind='configuration', status='confirmed', capability='config',
                                     aspect='configuration', evidence=[dict(ref, role='configuration'), ref]))
        captured = evidence.capture(self.root, ledger, self.reports)
        artifacts.write_json(self.ep, captured)
        artifacts.write_json(self.mp, mapping)
        self.rejected('capability is pending')
        self.assertTrue(any('matching covered capability aspect' in error
                            for error in evidence.check(self.root, captured, mapping, self.reports, True)[0]))
        capability.update(status='reviewed', aspects={a: dict(status='not_applicable', reason='仅配置')
                                                       for a in modules.ASPECTS})
        artifacts.write_json(self.mp, mapping)
        self.rejected('matching covered capability aspect')
        capability['aspects']['configuration'] = dict(status='covered', claims=['load-config'])
        with_table = doc.read_text()
        parent['review']['capabilities'] = []
        doc.write_text(with_table.replace('## 功能点清单\n\n' + table, ''))
        artifacts.write_json(self.mp, mapping)
        self.rejected('matching covered capability aspect')
        parent['review']['capabilities'] = [capability]
        doc.write_text(with_table)
        artifacts.write_json(self.mp, mapping)
        self.accept_claim('load-config')
        self.confirm('behavior', module='.')
        self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_sampled_confirmed_claims_still_need_consistent_ownership(self):
        self.mapping['delivery']['mode'] = 'sampled'
        self.module['review']['scope'] = 'sampled'
        self.helper.save(self.case, self.reports, self.mapping, self.ledger)
        text = self.preview()
        mapping, ledger = artifacts.read_json(self.mp), artifacts.read_json(self.ep)
        flags = ('--delivery', 'sampled', '--json')
        before = self.before()
        for case, error in (('aspect', 'matching covered capability aspect'),
                            ('configuration', 'configuration aspect needs configuration'),
                            ('primary', 'capability claim run-success'),
                            ('missing-primary', 'capability claim ghost'),
                            ('missing-covered', 'capability claim ghost'),
                            ('duplicate', 'capability IDs must be valid and unique')):
            with self.subTest(case=case):
                current, claims = copy.deepcopy(mapping), copy.deepcopy(ledger)
                caps = current['modules'][1]['review']['capabilities']
                self.doc.write_text(text)
                if case == 'aspect':
                    claims['claims'][0]['aspect'] = 'failure'
                elif case == 'configuration':
                    claims['claims'][0]['aspect'] = 'configuration'
                    aspects = caps[0]['aspects']
                    aspects['configuration'] = aspects.pop('success')
                elif case == 'primary':
                    caps.append(dict(id='other', title='其他', claims=['run-success']))
                    self.doc.write_text(text.replace(ROW, ROW + '\n| `other` | 其他 |  |  |'))
                elif case == 'missing-primary':
                    caps[0]['claims'] = ['ghost']
                elif case == 'missing-covered':
                    caps[0]['aspects']['failure'] = dict(status='covered', claims=['ghost'])
                else:
                    caps.append(dict(caps[0], title='另外一项'))
                artifacts.write_json(self.mp, current)
                artifacts.write_json(self.ep, claims)
                self.cli('verify.py', '--modules', str(self.mp), *flags, failure=error)
                self.cli('draft.py', '--promote', '--delivery', 'sampled', failure=error)
                self.assertEqual(before, self.before())
        artifacts.write_json(self.mp, mapping)
        artifacts.write_json(self.ep, ledger)
        self.doc.write_text(text)
        self.cli('draft.py', '--promote', '--delivery', 'sampled')
        self.cli('verify.py', *flags)
        self.ledger['claims'][0]['aspect'] = 'failure'
        artifacts.write_json(self.root / '.agentsmd/evidence.json', self.ledger)
        self.cli('verify.py', *flags, failure='matching covered capability aspect')

    def test_sampled_review_status_is_independent_of_business_sampling(self):
        text = self.preview().replace(FEATURE_DESCRIPTION, '按抽样率筛选请求并上报命中记录。')
        mapping = artifacts.read_json(self.mp)
        mapping['delivery']['mode'] = 'sampled'
        mapping['modules'][1]['review']['scope'] = 'sampled'
        artifacts.write_json(self.mp, mapping)
        flags = ('--delivery', 'sampled', '--json')
        before = self.before()
        without = text.split(NAV_START)[0] + '\n[父模块](AGENTS.md)\n'
        for body, error in ((text, 'generated review status is stale'),
                            (text.replace('已登记完整审阅范围', '**已登记完整审阅范围**') + '\n抽样审阅。',
                             'generated review status is stale'),
                            (without + '\n按比例抽样检查上传文件的完整性。', 'sampled review must be visible'),
                            (without + '\n每分钟抽样检查上传文件的校验和。', 'sampled review must be visible'),
                            (without + '\n每分钟抽样检查 1/10 的上传文件。', 'sampled review must be visible'),
                            (without + '\n- [sampled](AGENTS.md)', 'sampled review must be visible'),
                            (text + '\n抽样审阅。', 'generated review status is stale'),
                            (without, 'sampled review must be visible'),
                            (without + '\n未完成订单会进入重试队列。', 'sampled review must be visible'),
                            (without + '\n未完成的文件继续上传。', 'sampled review must be visible'),
                            (without + '\n订单状态：未完成。', 'sampled review must be visible'),
                            (without + '\nResult: partial.', 'sampled review must be visible'),
                            (without + '\n返回状态：未完成，则重试。', 'sampled review must be visible'),
                            (without + '\nSampled files are cached.', 'sampled review must be visible'),
                            (without + '\nReturns partial results for sampled requests.', 'sampled review must be visible')):
            with self.subTest(body=body):
                self.doc.write_text(body)
                self.cli('verify.py', '--modules', str(self.mp), *flags, failure=error)
                self.cli('draft.py', '--promote', '--delivery', 'sampled', failure=error)
                self.assertEqual(self.before(), before)
        for note in ('[sampled](AGENTS.md)', '审阅范围：抽样。', '审阅状态：[抽样](AGENTS.md)。', '本模块仅抽样审阅了两个文件。', 'Partial review only.', 'Review is incomplete.',
                     '抽样审阅：2/15 个文件。', 'Partial review: 2 of 15 files.',
                     '审阅范围：抽样（2/15 个文件）。', 'Review status: sampled (2/15 files).', '抽样审阅了部分入口和测试。',
                     '| 审阅状态 | 范围 |\n|---|---|\n| 抽样 | src |'):
            self.doc.write_text(without + '\n' + note + '\n')
            self.cli('verify.py', '--modules', str(self.mp), *flags, failure='missing managed draft-navigation')
        self.doc.write_text(text)
        self.cli('draft.py', '--map', str(self.mp))
        self.confirm('behavior')
        self.cli('draft.py', '--promote', '--delivery', 'sampled')
        self.cli('verify.py', *flags)
        self.assertIn('按抽样率筛选请求', self.final.read_text())
        self.final.write_text(self.final.read_text().split(NAV_START)[0])
        self.cli('verify.py', *flags, failure='sampled review must be visible')

    def test_duplicate_claim_in_one_aspect_fails_before_publication(self):
        self.preview()
        mapping = artifacts.read_json(self.mp)
        aspect = mapping['modules'][1]['review']['capabilities'][0]['aspects']['success']
        aspect['claims'].append('run-success')
        for mode in ('draft', 'sampled', 'complete'):
            with self.subTest(mode=mode):
                mapping['delivery']['mode'] = mode
                self.assertTrue(any('aspects.success.claims[1]' in issue and 'duplicate' in issue
                                    for issue in schemas.mapping_errors(mapping)))
        artifacts.write_json(self.mp, mapping)
        self.rejected('duplicate claim ID')
        self.cli('draft.py', '--map', str(self.mp), failure='duplicate claim ID')
        # A primary claim may still be listed once in its own covered aspect.
        aspect['claims'].pop()
        artifacts.write_json(self.mp, mapping)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)
        self.cli('draft.py', '--new-preview', '--out-dir', '.agentsmd/drafts/next')

    def test_pending_claims_reserve_generated_ids_only_for_active_aspects(self):
        cap = self.module['review']['capabilities'][0]
        aspects = cap['aspects']
        aspects['input'] = dict(status='pending')
        cid, = claimids.aspect_ids(self.module['id'], cap, 'input')
        aspects['failure'] = dict(status='pending', claims=[cid])
        errors = schemas.mapping_errors(self.mapping)
        self.assertTrue(any('duplicate claim ID' in e and cid in e for e in errors), errors)
        aspects['input'] = dict(status='not_applicable', reason='无输入')
        self.assertEqual(schemas.mapping_errors(self.mapping), [])
        aspects['input'] = dict(status='pending')
        aspects['failure'] = dict(status='pending', claims=['other'])
        record = dict(self.ledger['claims'][0], id=cid, aspect='failure')
        errors = evidence.capability_evidence_errors(self.module, {cid: record}, complete=False)
        self.assertTrue(any('claim ownership mismatch' in e and cid in e for e in errors), errors)

    def test_implicit_candidate_can_bind_a_primary_only_for_a_registered_aspect(self):
        cap = self.module['review']['capabilities'][0]
        del cap['aspects']['success']
        cid, = claimids.aspect_ids(self.module['id'], cap, 'success')
        cap['claims'] = [cid]
        record = dict(self.ledger['claims'][0], id=cid, status='unknown')
        errors = evidence.capability_evidence_errors(self.module, {cid: record}, complete=False)
        self.assertTrue(any('claim ownership mismatch' in e and cid in e for e in errors), errors)
        cap['aspects']['success'] = dict(status='pending')
        self.assertEqual(evidence.capability_evidence_errors(self.module, {cid: record}, complete=False), [])

    def test_ledger_rejects_invalid_or_repeated_claim_ids_before_capture(self):
        for cid, message in [('bad id', 'invalid claim ID'), ('run-success', 'duplicate claim ID')]:
            with self.subTest(cid=cid):
                ledger = copy.deepcopy(self.ledger)
                ledger['claims'].append(dict(ledger['claims'][0], id=cid))
                with self.assertRaisesRegex(schemas.SchemaError, message):
                    evidence.capture(self.root, ledger, self.reports)

    def test_all_map_modes_require_valid_capability_ids_unique_within_each_module(self):
        self.mapping['modules'][0]['review']['capabilities'] = [{'id': 'run'}]
        caps = self.module['review']['capabilities']
        for mode in ('draft', 'sampled', 'complete'):
            self.mapping['delivery']['mode'] = mode
            for value in ('run', 'bad id', '`run`', 'run/', 7, [], None):
                with self.subTest(mode=mode, value=value):
                    caps.append({'id': value})
                    errors = schemas.mapping_errors(self.mapping)
                    caps.pop()
                    self.assertTrue(any('$.modules[1].review.capabilities[1].id' in e for e in errors), errors)
            caps.append({'id': 'Run.v2_test:task-1'})
            self.assertEqual(schemas.mapping_errors(self.mapping), [])
            caps.pop()

    def test_sampled_verification_cannot_drop_the_ledger_to_bypass_evidence_checks(self):
        text = self.preview()
        mapping = artifacts.read_json(self.mp)
        mapping['delivery']['mode'] = 'sampled'
        artifacts.write_json(self.mp, mapping)
        self.doc.write_text(text.replace(FEATURE_TABLE, FEATURE_TABLE.replace('L1-L3', 'L2')))
        flags = ('--delivery', 'sampled', '--strict', '--json')
        self.cli('verify.py', '--modules', str(self.mp), *flags, failure='not in confirmed capability evidence')
        self.cli('modules.py', 'check', '--map', str(self.mp), '--json', failure='not in confirmed capability evidence')
        before = self.before()
        ledger = self.ep.read_bytes()
        self.ep.unlink()
        self.cli('verify.py', '--modules', str(self.mp), *flags, failure='required evidence ledger missing')
        self.cli('modules.py', 'check', '--map', str(self.mp), '--json', failure='required evidence ledger missing')
        self.cli('draft.py', '--promote', '--delivery', 'sampled', failure='required evidence ledger missing')
        self.assertEqual(before, self.before())
        self.ep.write_bytes(ledger)
        self.doc.write_text(text)
        self.cli('verify.py', '--modules', str(self.mp), *flags)
        self.cli('draft.py', '--promote', '--delivery', 'sampled')
        self.cli('verify.py', *flags)
        (self.root / '.agentsmd/evidence.json').unlink()
        self.cli('verify.py', *flags, failure='required evidence ledger missing')

    def test_claim_headings_end_feature_scope_without_becoming_insertion_points(self):
        text = self.preview()
        claim, tail = text.split('<!-- agentsmd:endclaim -->')
        ledger = artifacts.read_json(self.ep)
        for heading in ('## 其他章节', '# 其他章节', '其他章节\n---', '`Other`\n---', '### 依赖与协作'):
            with self.subTest(heading=heading):
                block = claim.replace('run 对合法', heading + '\nrun 对合法') + '<!-- agentsmd:endclaim -->'
                self.doc.write_text(tail.replace(FEATURE_TABLE, block + '\n\n' + FEATURE_TABLE))
                artifacts.write_json(self.ep, evidence.capture(self.root, ledger, self.reports))
                self.rejected('content overlaps claim')
        block = claim.replace('run 对合法', '### 结果\nrun 对合法') + '<!-- agentsmd:endclaim -->'
        self.doc.write_text(block + tail)
        self.accept_claim()
        self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_feature_heading_in_a_claim_never_receives_a_generated_table(self):
        original = re.sub(r'## 主要功能.*?<!-- agentsmd:endcontent -->', '', self.final.read_text(), flags=re.S)
        original = original.replace('run 对合法', '## 主要功能\nrun 对合法')
        self.final.write_text(original)
        self.cli('draft.py')
        self.accept_claim()
        text = self.doc.read_text()
        self.assertNotIn('能力 ID', text.split('<!-- agentsmd:endclaim -->')[0])
        self.assertIn('## 功能点清单', text.split('<!-- agentsmd:endclaim -->')[1])
        self.rejected('description for capability run')

    def test_unknown_versions_and_raw_html_visibility(self):
        self.assertTrue(schemas.mapping_errors(dict(self.mapping, guide_format='strict-v99')))
        text = self.preview()
        for tag in ('<hr>', '<p>', '<pre>test</pre>'):
            self.doc.write_text(text + '\n说明 <span hidden>信息' + tag + ' [src/service.py:L999](../../src/service.py#L999)\n')
            self.rejected('超出有效范围')
        self.doc.write_text(text.replace(FEATURE_DESCRIPTION, '根据用户权限筛选已审阅文件。') +
                            '\n说明 <span hidden>信息<hr> ' + CITATION + '\n')
        self.confirm('behavior')
        self.cli('draft.py', '--promote')
        self.assertNotIn('../../src/', self.final.read_text())
        self.cli('verify.py', *FLAGS)


if __name__ == '__main__':
    unittest.main()
