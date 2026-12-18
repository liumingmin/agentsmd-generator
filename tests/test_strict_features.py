"""Upgrade legacy guides in previews and exercise the strict publication contract."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import artifacts
import completeness
import draft
import evidence
import modules
import promotion
import schemas
import test_publication
from test_quality import FEATURE_DESCRIPTION, FEATURE_TABLE

LEGACY = 'run ' + FEATURE_DESCRIPTION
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
        self.case.complete(self.mapping, self.module)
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

    def test_legacy_read_migrate_resume_and_publish(self):
        before = self.before()
        self.cli('verify.py', *FLAGS)
        self.cli('draft.py', '--write', failure='requires a preview')
        self.assertEqual(before, self.before())
        text = self.preview()
        self.assertIn(FEATURE_TABLE, text)
        self.assertNotIn(LEGACY, text)
        self.assertEqual(self.before(), before)
        saved = artifacts.read_json(self.mp)
        self.assertEqual(saved['guide_format'], 'strict-v1')
        self.assertEqual(saved['modules'][1]['review'], self.module['review'])
        self.doc.write_text(text.replace(FEATURE_DESCRIPTION, '对合法输入加一，遇到负数抛出异常。'))
        edited = self.doc.read_bytes()
        self.cli('draft.py')
        self.assertEqual(self.doc.read_bytes(), edited)
        self.assertEqual(artifacts.read_json(self.mp), saved)
        self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)
        self.assertIn('对合法输入加一，遇到负数抛出异常。', self.final.read_text())
        self.assertNotIn('../../src/', self.final.read_text())
        self.assertEqual(artifacts.read_json(self.root / '.agentsmd/modules.json')['guide_format'], 'strict-v1')
        self.assertEqual(artifacts.read_json(self.root / '.agentsmd/evidence.json'), self.ledger)
        self.final.write_text(self.final.read_text().replace('能力 ID', 'ID'))
        self.cli('verify.py', *FLAGS, failure='strict-v1')

    def test_legacy_session_keeps_baseline_and_uses_edited_preview(self):
        text = self.preview()
        saved = artifacts.read_json(self.mp)
        del saved['guide_format']
        artifacts.write_json(self.mp, saved)
        body = 'ID | 功能 | 说明\n---|---|---\nrun | 单项 | 核对参数后计算并返回结果。'
        self.doc.write_text(text.replace(FEATURE_TABLE, body))
        self.rejected('legacy preview')
        self.final.write_text(self.final.read_text() + '\n外部编辑。\n')
        self.cli('draft.py', '--map', str(self.mp))
        self.assertIn('| `run` | 单项 | 核对参数后计算并返回结果。 |', self.doc.read_text())
        self.assertNotIn(body, self.doc.read_text())
        self.assertEqual(artifacts.read_json(self.mp)['preview'], saved['preview'])
        self.cli('draft.py', '--promote', failure='changed since preview')
        self.assertIn('外部编辑。', self.final.read_text())

    def test_commands_and_signatures_are_not_discarded_as_id_prefixes(self):
        original = self.final.read_text()
        self.final.write_text(original.replace(LEGACY, '- `run --dry-run` 只校验参数，不写入数据库。'))
        self.preview()
        self.rejected('description for capability run')
        for i, label in enumerate(('`run --dry-run`', '`run(value: number): number`', '`run --limit=3`')):
            with self.subTest(label=label):
                body = '- ' + label + ' 只校验参数，不写入数据库。'
                self.final.write_text(original.replace(LEGACY, body))
                out, _ = draft.generate(self.root, self.mapping, self.reports, self.ledger,
                                        out_dir=f'.agentsmd/drafts/command-{i}')
                text = (self.root / out['modules'][1]['document']).read_text()
                self.assertIn(body, text)
                self.assertIn('| `run` | Run |  |', text)

    def test_compact_table_requires_an_unambiguous_separator(self):
        original = self.final.read_text()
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
                self.assertIn(body, text)
                self.assertIn('| `run` | Run |  |', text)
                with self.assertRaisesRegex(ValueError, 'description for capability run'):
                    promotion.promote(self.root, out, evidence.capture(self.root, {'claims': claims}, self.reports),
                                      self.reports)

    def test_compact_table_preserves_formatted_names_before_a_real_separator(self):
        original = self.final.read_text()
        for i, name in enumerate(('[Run: task](https://example.org)', '`run --mode:check`',
                                   '获取（RPC）', '读取(API: v1)', '单项')):
            with self.subTest(name=name):
                body = 'ID | 功能\n---|---\nrun | ' + name + '：校验输入并返回结果。'
                self.final.write_text(original.replace(LEGACY, body))
                out, _ = draft.generate(self.root, self.mapping, self.reports, self.ledger,
                                        out_dir=f'.agentsmd/drafts/display-{i}')
                text = (self.root / out['modules'][1]['document']).read_text()
                self.assertIn('| `run` | ' + name + ' | 校验输入并返回结果。 |', text)

    def test_write_rejects_legacy_subheadings_and_missing_tables_or_rows_before_any_write(self):
        original = self.final.read_text()
        self.final.write_text(original.replace(LEGACY, '### `run`\n对合法输入返回输入加一。'))
        before = self.before()
        self.cli('draft.py', '--write', failure='requires a preview')
        self.assertEqual(self.before(), before)
        self.preview()
        self.cli('draft.py', '--promote')
        original = self.final.read_text()
        table = original[original.index('| 能力 ID |'):].split('\n\n', 1)[0]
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
        for wrapper in ('`{}`', '    {}', '<pre>\n{}\n</pre>', '<span title="{}">例子</span>', '```\n{}\n```'):
            with self.subTest(wrapper=wrapper):
                raw = wrapper.format(NAV_START) + '\n\n## 主要功能\n' + LEGACY + '\n\n' + wrapper.format(NAV_END)
                self.assertEqual(completeness.without_navigation(raw), raw)
                expected = raw + f'\n\n{NAV_START}\n新导航\n{NAV_END}\n'
                self.assertEqual(draft.replace_managed(raw, 'draft-navigation', '新导航'), expected)
                self.assertEqual(completeness.without_navigation(expected)[:len(raw)], raw)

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

    def test_old_compact_tables_and_lists_migrate_without_erasing_notes(self):
        original = self.final.read_text()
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
                self.assertIn('校验输入并返回结果。 | [src/service.py:L1-L3]', text)
                self.assertIn('人工备注。', text)
                if '已审阅' in body:
                    self.assertIn('已审阅', text)
                    self.assertIn('## 补充记录', text)
                    self.assertEqual(text.count('校验输入并返回结果。'), 1)
                self.assertEqual(modules.check(self.root, out, self.reports, require_reviewed=True,
                                               ledger={'claims': claims})[0], [])

    def test_ambiguous_or_incomplete_entries_never_create_behavior(self):
        original = self.final.read_text()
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
                self.assertIn(body, text)
                self.assertIn('| `run` | Run |  |', text)
                captured = evidence.capture(self.root, {'claims': claims}, self.reports)
                with self.assertRaisesRegex(ValueError, 'description for capability run'):
                    promotion.promote(self.root, out, captured, self.reports)
                self.assertEqual(self.before(), before)

    def test_strict_table_rejects_legacy_fallback_duplicates_and_unbound_evidence(self):
        text = self.preview()
        for replacement, error in (
                (LEGACY, 'strict-v1'), (FEATURE_TABLE + '\n' + ROW, 'duplicate capability'),
                (FEATURE_TABLE.replace('`run`', ''), 'empty capability'),
                (FEATURE_TABLE.replace('`run`', 'bad'), 'unknown or empty capability'),
                (FEATURE_TABLE.replace('Run |', ' |'), 'empty feature name'),
                (FEATURE_TABLE.replace('Run | ' + FEATURE_DESCRIPTION, 'Single item | Single item'),
                 'description for capability'),
                (FEATURE_TABLE.replace(FEATURE_DESCRIPTION, '仅抽样审阅，待进一步分析。'), 'description for capability'),
                (FEATURE_TABLE.replace(FEATURE_DESCRIPTION, 'run({id}: Params = {}): Result'), 'description for capability'),
                (FEATURE_TABLE.replace(CITATION, ''), 'missing visible citation'),
                (FEATURE_TABLE.replace(CITATION, '<span hidden>' + CITATION + '</span>'), 'missing visible citation'),
                (FEATURE_TABLE.replace('L1-L3', 'L2'), 'not in confirmed capability evidence'),
                (FEATURE_TABLE.replace('#L1-L3', '#L1'), 'anchor'),
                ('```md\n' + FEATURE_TABLE + '\n```', 'strict-v1')):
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

    def test_migration_never_binds_dependencies_on_continuation_lines(self):
        original = self.final.read_text()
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
                    text = self.preview()
                    self.rejected('description for capability run')
                else:
                    out, _ = draft.generate(self.root, self.mapping, self.reports, ledger,
                                            out_dir=f'.agentsmd/drafts/wrap-{i}')
                    text = (self.root / out['modules'][1]['document']).read_text()
                self.assertIn('| `run` | Run |  |', text)
                self.assertIn(body, text)
                if i < 3:
                    detail = body.split('batch ', 1)[1].replace('\n', ' ')
                    self.assertIn('| `batch` | 批量计算 | ' + detail + ' |', text)

    def test_migration_distinguishes_sibling_items_and_preserves_wrapped_prose(self):
        original = self.final.read_text()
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
                self.assertIn('| `run` | Run | 校验输入。 |', text)
                self.assertIn('| `batch` | 批量计算 | 逐项校验输入', text)
                if not i:
                    self.assertIn('调用 run 并合并返回结果。 |', text)
                self.assertEqual(modules.check(self.root, out, self.reports, require_reviewed=True,
                                               ledger={'claims': claims})[0], [])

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
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_fresh_root_with_sources_starts_with_a_strict_table_and_no_invented_coverage(self):
        self.case.write('entry.py', 'def execute(): return 1\n')
        reports = self.case.reports()
        mapping = modules.plan(self.root, reports)
        out, claims = draft.generate(self.root, mapping, reports)
        self.assertEqual(out['guide_format'], 'strict-v1')
        root = out['modules'][0]
        original = (self.root / root['document']).read_text()
        self.assertIn('## 功能点清单\n\n| 能力 ID | 功能名称 | 行为说明 | 源码证据 |', original)
        self.assertNotIn('| `unclassified` |', original)
        self.assertTrue(all(c['status'] == 'unknown' for c in claims))
        self.assertEqual(root['review']['scope'], 'unreviewed')
        root['review']['capabilities'] = [dict(id='execute', title='执行', aspects={})]
        draft.generate(self.root, out, reports, {'claims': claims})
        text = (self.root / root['document']).read_text()
        self.assertEqual(text.count('| 能力 ID |'), 1)
        self.assertIn('| `execute` | 执行 |  |  |', text)

    def test_claim_identity_and_visible_evidence_are_independent_of_the_table(self):
        text = self.preview()
        claim = artifacts.read_json(self.ep)['claims'][0]
        for body, error in [('This is a partial review.\n' + CITATION, 'visible explanation'),
                            ('仅抽样审阅，待进一步分析。\n' + CITATION, 'visible explanation'),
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

    def test_registered_parent_capability_requires_review_and_a_matching_covered_aspect(self):
        self.preview()
        mapping, ledger = artifacts.read_json(self.mp), artifacts.read_json(self.ep)
        parent = mapping['modules'][0]
        self.assertFalse(parent['files'])
        capability = dict(id='config', title='配置加载', status='pending', claims=['load-config'], aspects={})
        parent['review'].update(scope='complete', capabilities=[capability])
        doc = self.root / parent['document']
        table = FEATURE_TABLE.replace('`run` | Run', '`config` | 配置加载').replace(FEATURE_DESCRIPTION, '加载默认配置。')
        doc.write_text(doc.read_text() + '\n## 功能点清单\n\n' + table +
                       '\n\n<!-- agentsmd:claim load-config -->\n加载默认配置。\n' + CITATION +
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
                self.rejected('exactly one strict-v1 table')
        block = claim.replace('run 对合法', '### 结果\nrun 对合法') + '<!-- agentsmd:endclaim -->'
        self.doc.write_text(tail.replace(FEATURE_TABLE, block + '\n\n' + FEATURE_TABLE))
        artifacts.write_json(self.ep, evidence.capture(self.root, ledger, self.reports))
        self.cli('verify.py', '--modules', str(self.mp), *FLAGS)
        self.cli('draft.py', '--promote')
        self.cli('verify.py', *FLAGS)

    def test_feature_heading_in_a_claim_never_receives_a_generated_table(self):
        original = self.final.read_text().replace('## 主要功能\n' + LEGACY, '')
        original = original.replace('run 对合法', '## 主要功能\nrun 对合法')
        self.final.write_text(original)
        text = self.preview()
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
        self.cli('draft.py', '--promote')
        self.assertNotIn('../../src/', self.final.read_text())
        self.cli('verify.py', *FLAGS)


if __name__ == '__main__':
    unittest.main()
