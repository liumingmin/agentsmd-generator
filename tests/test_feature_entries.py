"""Feature and claim checks must agree before and after relocation."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import artifacts
import completeness
import evidence
import explanation
import markdownlinks
import reviewstate
import test_publication
from test_quality import FEATURE_TABLE as FEATURE, FEATURE_DESCRIPTION


PROGRESS = (
    '已抽样审阅，未覆盖缓存超时和并发重试。', '抽样审阅，未覆盖业务规则及超时重试。',
    '已抽样检查 2 个文件。', '仅抽样检查了两个目录。', '仅抽样检查过两个文件。', 'Review scope: unreviewed.',
    '只检查 2 个文件。', '仅检查部分文件。',
    '已抽样审阅，未覆盖所有业务逻辑及异常处理。', '抽样审阅，尚未覆盖限流策略及事务回滚。',
    '仅做抽样审阅。仍未覆盖缓存失效和并发重试。', '抽样审阅：2/15 个文件。', 'Partial review: 2 of 15 files.',
    '已抽样审阅，未覆盖全部核心业务逻辑。', '已抽样审阅，未覆盖所有业务逻辑及异常分支。',
    '抽样审阅了部分入口和测试。', '仅做了抽样审阅，功能清单可能存在遗漏。',
    '抽样审阅了部分入口、测试和配置，未覆盖全部业务规则。',
    '审阅范围：抽样（2/15 个文件）。', 'Review status: sampled (2/15 files).',
    '已抽样审阅，未覆盖所有业务逻辑。', '本模块仅做了抽样审阅，功能清单可能不完整。',
    '仅抽样复核，尚未覆盖全部业务分支。', '抽样审阅。功能点清单可能仍不完整。',
    '仅抽样审阅，功能点清单不完整。', '抽样审阅，待进一步分析。', '仅完成抽样审阅，功能细节待进一步核实。',
    '抽样审阅 2/15；待补充具体行为。', 'This is a partial review.',
    '已审阅 2/15 个文件，剩余 13 个文件未审。',
    '仅完成抽样审阅，未完成整个模块的细节分析。',
    '仅完成抽样审阅，未完成对整个模块的逐文件核查。',
    '仅完成抽样审阅，尚未完成所有文件的通读。',
    '已审阅 2/15 个文件，其余 13 个未纳入本次审阅。',
    '已抽样审阅 2/15 个文件，剩余 13 个文件将在下一轮审阅。',
    '已审阅 2/15 个文件，13 个文件未审。',
    '已审阅 2/15 个文件，还有 13 个文件未审。',
    '已审阅 2/15 个文件，另有 13 个文件未审。',
    '仅完成抽样审阅，未完成全部细节分析。',
    '未完成全部细节分析。',
    '已审 2/15 个文件，其余未审。',
    '2/15 文件已审，其余未审。',
    '只完成了抽样检查，后续逐步完善。',
    '共 15 个文件，已审 2 个，未审 13 个。',
    '仅审阅 2 个文件，13 个文件待核查。',
    '已审阅 2/15 个文件，还有 13 个文件未检查。',
    '抽样审阅 2/15 个文件，完整审阅尚未开始。',
    '仅做抽样核查，未完成整个模块。',
    '2/15 files reviewed, 13 unreviewed.',
    'Reviewed 2 of 15 files, 13 files remain unreviewed.',
    'Only 2 / 15 files have been reviewed; the rest are pending.',
    'Sampling review only.',
    'Only a sample of the module has been checked.',
    'Sampling only; review incomplete.',
    '仅抽样审阅，完整性待确认。',
    '抽样审阅，后续再补充详情。',
    '已审阅 2/15 个文件，仍缺 13 个文件。',
    '已审阅 2/15 个文件，13 个文件还未读完。',
    '抽样审阅（2/15），未进行全面审核。',
    'Review is partially complete.',
    'We have only reviewed a sample.',
    '已完成初步的抽样式审阅。',
    '仅完成抽样审阅，尚未深入分析整个模块的返回值。',
    'This module has only been partially reviewed.',
    'This was only partially reviewed.',
    'Only 2 of 15 files have been reviewed. The remaining 13 files are pending review.',
)
SIGNATURES = (
    'run(ctx context.Context, value int) (int, error)', 'run(ctx, value) error',
    'run(value: number): number', 'run(String value)', 'run(value) -> tuple[int, int]',
    'run(value?: number)', 'run(value: number | undefined)', 'run(value = "a,b")',
    'run(items: list[tuple[int, str]], value: int = 1) -> dict[str, list[int]]',
    'run(Map<String, List<Integer>> items)', 'run(input: Array<number>): Promise<number[]>',
    'run(ctx context.Context, ids []int) (*Result, error)',
    'run(ctx context.Context, items map[string][]*Order) (result []int, err error)',
    'run(callback: (value: number) => void): Promise<void>', 'run(...values: number[]): number[]',
    'run(String... args)', 'run(final String ... args)', 'run(ch chan int) error',
    'run(ctx context.Context, ch <-chan int) error', 'run(ch chan<- []byte) <-chan *Result',
    'run[T any](v T) T', 'run[K comparable, V any](m map[K]V) (V, bool)',
    'run[T ~int | ~string](v T) T',
    'run(callback func(int) error) error', 'run(f func(a int, b string) (string, error)) error',
    'run(ctx context.Context, fn func([]byte) (int, error)) (int, error)',
    'run(value: "User") -> "User"', "run(value: 'User') -> 'User'",
    'run({input})', 'run({ input }: Params): Result', 'run({ input, callback }: Params): Promise<Result>',
    'run({x, y = 1}: Params): Result', 'run({input: value}: Params): Result',
    'run(String... args) throws IOException',
    'run({ id }: Params = {}): Result', 'run({user: {id}}: Props): string', 'run<T extends { id: number }>(x: T): T',
)
BATCH_ROW = '| batch-run | 批量计算 | 逐项处理列表。 | [src/service.py:L1-L3](../../src/service.py#L1-L3) |'
ACTION = '校验输入并返回结果。'
METADATA = 'ID | 功能 | 输入/触发 | 说明 | 关键实现\n---|---|---|---|---\nrun | Single item | | | Service.Run'


def compact(label):
    return '| ID | 功能 | 审阅状态 |\n|---|---|---|\n| run | ' + label + ' | 已审阅 2/15 个文件。 |'


class FeatureEntries(unittest.TestCase):
    caps = [{'id': 'run', 'title': 'Run'}]

    def missing(self, body, caps=None):
        errors = completeness.section_errors('## 主要功能\n' + body, capabilities=caps or self.caps)
        return {e.split()[-1] for e in errors if 'for capability' in e}

    def assert_content(self, body, valid):
        self.assertEqual(self.missing(body), set() if valid else {'run'})
        self.assertEqual(completeness.has_explanation(body, completeness.CapabilityNames(self.caps)), valid)

    def test_progress_requires_an_independent_business_clause(self):
        for status in PROGRESS:
            with self.subTest(status=status):
                self.assert_content('- run ' + status, False)
                self.assert_content('功能 | 状态\n---|---\nrun | ' + status, False)
                self.assert_content('- run ' + status + ' ' + ACTION, True)
        for action in ('已审阅 2/15 个文件，校验输入并返回结果。', '按采样率筛选请求并上报命中记录。',
                       '抽样审阅了部分入口和测试，校验参数并返回结果。', '抽样审阅订单并保存结果。',
                       '已抽样审阅，未覆盖全部核心业务逻辑时拒绝发布。',
                       '已抽样审阅，未覆盖所有业务逻辑时提示用户。', '抽样审阅，功能清单不完整时拒绝发布。',
                       '按抽样率筛选请求并上报命中记录。', '抽样审阅，未覆盖所有业务逻辑，校验输入。',
                       '审阅订单并保存结果。', 'Only 2 files reviewed. Returns the sum.',
                       '检查 2 个文件。', '审阅完成后，发送通知。', '抽样审阅文件并输出差异。',
                       '清理剩余文件。', '为未完成的模块分配 ID。', '筛选待核查的文件。',
                       '返回 13 个未审订单。', 'Lists all unreviewed orders.', '过滤未审核订单。',
                       '根据用户权限筛选已审阅文件。', '统计已审阅的文件数量。', 'Lists reviewed files.',
                       '采样结果按时间分组。', '标记待核查的订单。'):
            with self.subTest(action=action):
                self.assert_content('- run ' + action, True)

    def test_sampled_labels_retain_their_field_context(self):
        for note in ('审阅范围：抽样（2/15 个文件）。', 'Review status: sampled (2/15 files).',
                     '抽样审阅：2/15 个文件。', 'Partial review: 2 of 15 files.', '**Sampled review**: 2 of 15 files.',
                     '已抽样检查 2 个文件。', '仅抽样检查了两个目录。', '只抽样分析了几个核心文件。',
                     '## 审阅状态\n\n仅抽样检查了两个目录。', '抽样审阅了部分入口和测试。',
                     '## 审阅状态\n\n未完成。', 'Review scope:\n\nPartial.',
                     '**审阅范围**：**抽样**（约 13.3%）。', '抽样审阅，未完成整个模块。'):
            with self.subTest(note=note):
                self.assertTrue(explanation.has_sampled_status(note))
                self.assertFalse(explanation.explains_row(note))
        for business in ('订单状态：未完成。', '返回状态：未完成，则重试。', 'Result: partial.',
                         '任务状态，未完成。', '抽样审阅订单并保存结果。', '按抽样率筛选请求。',
                         '详见抽样审阅。', '请参阅抽样审阅。', '尚未完成实现阅读。',
                         '这批任务未完成审核。', '## 审阅状态\n\n订单状态：未完成。',
                         '| 审阅状态 | 订单状态 |\n|---|---|\n| 完整 | 未完成 |',
                         '| 订单状态 | 范围 |\n|---|---|\n| 未完成 | src |'):
            with self.subTest(business=business):
                self.assertFalse(explanation.has_sampled_status(business))

    def test_navigation_scopes_share_the_generated_status_vocabulary(self):
        for scope, notice in reviewstate.REVIEW_NOTES.items():
            with self.subTest(scope=scope):
                self.assertEqual(set(explanation.review_scopes('**' + notice + '**')), {scope})
        for notice in ('Review status: full.', '审阅范围：完整。', 'Review complete.', '已完成全量审阅。'):
            with self.subTest(notice=notice):
                self.assertEqual(set(explanation.review_scopes(notice)), {'complete'})
                self.assertFalse(explanation.explains_row(notice))
        self.assertEqual(set(explanation.review_scopes('审阅状态：抽样。Review complete.')), {'sampled', 'complete'})

    def test_outstanding_file_counts_are_review_progress(self):
        for note in ('剩余 13 个文件未审。', '审阅进度：还有 2 个文件未审阅。', '13 files unreviewed.'):
            with self.subTest(note=note):
                self.assertTrue(explanation.has_sampled_status(note))
                self.assertFalse(explanation.explains_row(note))
        for text in ('剩余 0 个文件未审。', '0 files unreviewed.', '剩余 13 个文件未上传。',
                     '返回 13 个未审订单。', '已审阅 13 个文件。', '列出未审阅的文件。'):
            with self.subTest(text=text):
                self.assertFalse(explanation.has_sampled_status(text))

    def test_review_details_inherit_their_parent_clause(self):
        for gap in ('未覆盖所有业务逻辑及异常处理（包括事务回滚）',
                    '未覆盖以下内容：写入、回滚和清理', '未覆盖：校验输入，缓存失效，事务回滚',
                    '未覆盖以下内容：异常处理、缓存失效、事务回滚',
                    '尚未覆盖：限流策略、并发重试（超时、缓存失效）',
                    '未覆盖以下内容: 缓存失效, 并发重试, 事务回滚',
                    '仍未覆盖事务处理（包括写入、回滚（超时，连接中断））'):
            with self.subTest(gap=gap):
                note = '已抽样审阅，' + gap
                self.assert_content('- run ' + note + '。', False)
                self.assert_content('- run ' + note + '。' + ACTION, True)
                for suffix in ('，' + ACTION, '，校验输入。', '时拒绝发布。'):
                    self.assert_content('- run ' + note + suffix, '：' not in gap and ':' not in gap)
        for note in ('抽样审阅（异常处理、缓存失效、事务回滚）。', '审阅范围：抽样（缓存失效和并发重试）。',
                     '已抽样审阅，未覆盖异常处理，缓存失效，事务回滚。'):
            self.assert_content('- run ' + note, False)
            self.assert_content('- run ' + note + ACTION, True)
        for action in ('未覆盖所有业务逻辑，校验输入。', '未覆盖配置（本地和远端）时提示用户。',
                       '已审阅 2/15 个文件，按以下规则处理：校验请求，返回结果。'):
            self.assert_content('- run 已抽样审阅，' + action, True)

    def test_sampling_fraction_and_percentage_have_the_same_role(self):
        for rate in ('10%', '10％', '1/10', '1 ／ 10', '1 of 10'):
            with self.subTest(rate=rate):
                action = f'每分钟抽样检查 {rate} 的上传文件。'
                self.assert_content('- run ' + action, True)
                self.assert_content('- run 已抽样审阅，' + action, True)
                self.assertFalse(explanation.has_sampled_status(action))
                report = f'已抽样检查 {rate} 的源文件。'
                self.assert_content('- run ' + report, False)
                self.assertTrue(explanation.has_sampled_status(report))

    def test_scoped_progress_and_independent_predicates(self):
        for note in ('已抽样审阅，仅检查 2/15 的源文件。', '仅抽样核查 10% 的源码。',
                     '仅抽样检查 2/15 的源文件。', '抽样审阅，检查 2 个文件。',
                     '未覆盖以下内容：请求校验、失败后回滚。', '未覆盖校验失败时返回错误的分支。',
                     '已抽样审阅，未覆盖校验失败时返回错误的分支。',
                     '已抽样审阅，未覆盖以下内容：请求校验、失败后回滚。',
                     '抽样审阅，未覆盖：校验输入、写入缓存并返回结果。',
                     '已抽样审阅，未覆盖失败后回滚事务的逻辑。'):
            with self.subTest(note=note):
                self.assert_content('- run ' + note, False)
                self.assert_content('- run ' + note + ACTION, True)
        self.assert_content('- run 已抽样审阅，未覆盖条件时返回用户的默认值。', True)
        self.assert_content('- run 未覆盖配置（本地和远端）时提示用户。', True)
        for action in ('按用户 ID 去重。', '按请求类型分组。', '路径无效时重试。', '根据租户隔离数据。',
                       '每分钟抽样检查 1/10 的上传文件。'):
            with self.subTest(action=action):
                self.assert_content('- run 已抽样审阅，未覆盖缓存逻辑，' + action, True)
                self.assert_content('- run 已抽样审阅，未覆盖以下内容：请求校验、失败后回滚，' + action, False)
                self.assert_content('- run 已抽样审阅，未覆盖以下内容：请求校验、失败后回滚。' + action, True)

    def test_review_literals_and_scoped_enumerations(self):
        for detail in ('已抽样审阅，仅检查 `2/15` 的源文件。', '仅抽样检查 `10%` 的源文件。',
                       '已抽样审阅，仅检查 `2` 个源文件。', '已抽样审阅，未覆盖以下内容：请求校验，失败后回滚。',
                       '已抽样审阅，未覆盖以下内容：失败时拒绝请求。', '未覆盖：请求校验, 失败后回滚。',
                       '未覆盖请求校验、失败后回滚。', '已抽样审阅，未覆盖以下内容：v1.2 接口，失败后回滚。',
                       '`2/15`', '`校验请求后返回结果`'):
            with self.subTest(detail=detail):
                self.assert_content('- run ' + detail, False)
                self.assert_content('- run ' + detail + '；' + ACTION, True)
        for operation in ('未覆盖的配置项沿用上级配置。', '未覆盖配置时使用默认值。',
                          '已抽样审阅。未覆盖的配置项沿用上级配置。', '已抽样审阅，未覆盖配置时使用默认值。',
                          '未覆盖全部配置时使用默认值。', '每分钟抽样检查 `10%` 的上传文件。',
                          '未覆盖缓存逻辑，按用户 ID 去重。'):
            with self.subTest(operation=operation):
                self.assert_content('- run ' + operation, True)

    def test_review_list_numbers_and_source_paths_do_not_supply_behavior(self):
        for note in ('已抽样审阅，未覆盖的分支：失败时拒绝请求。',
                     '未覆盖的场景：1. 校验请求，2. 失败时回滚。',
                     '未覆盖以下内容: 1. 校验请求, 2. 失败时回滚。',
                     '未覆盖以下内容：1.校验请求，2.失败时回滚。',
                     '未覆盖以下内容：1. 校验请求 2. 失败时回滚。',
                     '已抽样审阅，仅检查 `src/service.py`。',
                     '已抽样审阅，仅检查 `src/service.py:L1-L3`。',
                     '已抽样审阅，核对 `id.go` 和 `id_test.go`。'):
            with self.subTest(note=note):
                self.assert_content('- run ' + note, False)
                self.assert_content('- run ' + note + ACTION, True)
        for action in ('仅检查 `src/service.py`。', '已抽样审阅，仅查看 `job_id` 的状态。',
                       '已抽样审阅。检查 `src/service.py`。',
                       '已抽样审阅，仅检查 `src/service.py` 并返回检查结果。',
                       '已抽样审阅，未覆盖的配置项沿用上级配置。'):
            with self.subTest(action=action):
                self.assert_content('- run ' + action, True)

    def test_excluded_markdown_list_ends_with_its_own_group(self):
        for body in ('未覆盖以下内容：\n1. 校验输入。\n2. 返回结果。',
                     '未覆盖内容：\n---\n1. 校验请求。\n2. 拒绝非法输入。',
                     '### 未覆盖的分支：\n\n- 请求失败时回滚。',
                     '已抽样审阅，**未覆盖的分支：**\n\n- 失败时拒绝请求。\n\n- 写入缓存。',
                     '未覆盖：\n- 请求处理\n  - 校验参数。\n  - 返回结果。\n- 失败后回滚。',
                     '- 未覆盖以下内容：\n  1. 请求处理\n     失败时返回错误。\n  2. 提交事务。',
                     '> 未覆盖的分支：\n>\n> - 请求校验\n> - 回滚事务。'):
            with self.subTest(body=body):
                self.assertFalse(completeness.has_explanation(body))
                self.assertTrue(completeness.has_explanation(body + '\n\n' + ACTION))
        for body in ('- 未覆盖以下内容：\n  - 失败后回滚。\n- ' + ACTION,
                     '未覆盖的分支：\n- 失败后回滚。\n\n## 已确认\n\n- ' + ACTION,
                     '未覆盖：\n1. 失败后回滚。\n\n- ' + ACTION,
                     '未覆盖的配置项沿用上级配置。\n\n- ' + ACTION,
                     '校验输入并返回结果。未覆盖：\n- 失败后回滚。'):
            with self.subTest(body=body):
                self.assertTrue(completeness.has_explanation(body))

    def test_excluded_list_keeps_links_but_cannot_supply_claim_navigation(self):
        text = '未覆盖：\n- [未核实](#unknown) [实现](file.py#L1)\n\n[已核实](#known)'
        view = completeness.document_prose(text)
        self.assertEqual([link.target for link in view.links], ['#unknown', 'file.py#L1', '#known'])
        self.assertEqual([target for _, _, target, _ in view.anchors], ['known'])
        self.assertEqual(len(view.named), len(text))
        self.assertFalse(completeness.has_explanation(text))

    def test_review_measurements_have_three_distinct_states(self):
        for value, expected in [('0/15', 'unreviewed'), ('0%', 'unreviewed'), ('0.0％', 'unreviewed'),
                                ('2/15', 'sampled'), ('13.3%', 'sampled'), ('15/15', 'complete'),
                                ('100%', 'complete'), ('15 of 15', 'complete')]:
            for notice in (f'审阅进度：{value}。', f'已审阅 {value} 个文件。',
                           f'| 审阅进度 | 模块 |\n|---|---|\n| {value} | src |'):
                with self.subTest(notice=notice):
                    self.assertEqual(set(explanation.review_scopes(notice)), {expected})
            self.assertEqual(list(explanation.review_scopes(f'每分钟抽样检查 {value} 的上传文件。')), [])
        for note in ('本次只审阅了 2 个文件，其他文件尚未审阅。', '已审阅入口文件，其余文件未审。',
                     '仅审阅了两个文件。'):
            with self.subTest(note=note):
                self.assertEqual(set(explanation.review_scopes(note)), {'sampled'})
        for notice in ('尚未审阅整个模块。', '已审阅 0 个文件。'):
            self.assertEqual(set(explanation.review_scopes(notice)), {'unreviewed'})
        for action in ('上传进度：0%。', '剩余 0 个文件未审。', '列出尚未审阅的文件。', '剩余文件已审阅。'):
            self.assertFalse(explanation.has_sampled_status(action))

    def test_sampling_operations_are_behavior_even_next_to_a_review_notice(self):
        for operation in ('按比例抽样检查上传文件的完整性。', '每分钟抽样检查上传文件的校验和。',
                          '按作业类型抽样检查上传文件。', '任务完成后抽样检查上传文件。',
                          '抽样检查源文件的完整性。', '按比例抽样检查过期文件。',
                          '每分钟抽样检查上传的源文件。', '以固定比例抽样检查部分上传文件。',
                          '抽样检查上传文件的签名。', '仅验证配置文件。', '只检查目录。', '只验证业务规则。',
                          '抽样检查文件完整性。', '每隔 5 分钟抽样检查 10% 的文件。',
                          '未覆盖所有业务逻辑及异常处理时拒绝发布。', '未覆盖配置文件时提示用户。',
                          '未覆盖业务异常会拒绝放行。', '未覆盖业务异常后拒绝放行。'):
            with self.subTest(operation=operation):
                self.assertFalse(explanation.has_sampled_status(operation))
                self.assert_content('- run ' + operation, True)
                self.assert_content('- run 已抽样审阅，' + operation, True)
        self.assert_content('- run 已抽样审阅，未覆盖全部业务逻辑及异常处理，校验输入并返回结果。', True)

    def test_signatures_are_not_prose_and_leave_real_text_intact(self):
        for signature in SIGNATURES:
            with self.subTest(signature=signature):
                self.assert_content('- ' + signature, False)
                self.assert_content('- ' + signature + ' ' + ACTION, True)
        for text in ('run(负值抛出异常)', 'run (returns the final value)', 'run(input) returns the result.',
                     'run(value) 校验失败时抛出异常。', 'run(无法匹配的括号', 'run(value) (Throws Error)',
                     'run(value) [抛出异常]', 'run(value) (returns the result)', 'run(throws Exception)',
                     'run(value: number): number(负值抛出异常)', 'run(ctx context.Context) error(失败时保留输入)',
                     'run(value) throws IOException on failure', 'run({无法匹配的说明})'):
            self.assert_content('- ' + text, True)
        for declaration in ('func run(value int) error', 'def run(value: int) -> int:',
                            'function run(value) {}', 'public String run(String value)'):
            with self.subTest(declaration=declaration):
                self.assertFalse(completeness.has_explanation(declaration))
                self.assertTrue(completeness.has_explanation(declaration + ' ' + ACTION))

    def test_display_name_in_compact_table_needs_a_delimited_description(self):
        for label in ('Run task', 'Single item', '**Run task**', 'run task', 'Run task：暂无',
                      'Run task：已审阅 2/15 个文件。', 'Run task: run(value: number): number'):
            with self.subTest(label=label):
                self.assert_content(compact(label), False)
        for label in ('`run` ' + ACTION, 'Run task：' + ACTION, 'Single item: ' + ACTION,
                      'run: ' + ACTION, '[run](#入口) ' + ACTION):
            with self.subTest(label=label):
                self.assert_content(compact(label), True)
        self.assert_content(compact('Run task：' + ACTION).replace('审阅状态', '说明'), False)
        self.assert_content(compact('run ' + ACTION).replace('| run |', '| |'), True)
        self.assert_content(compact('Run task：' + ACTION).replace('功能', '功能名称'), True)

    def test_implementation_and_owners_do_not_supply_a_missing_description(self):
        for column, value in (('关键实现', 'Service.Run'), ('负责人', '小明'), ('测试负责人', '李明'),
                              ('入口', 'Run'), ('Owner', 'Alice'), ('Implementation', 'Service.Run'),
                              ('测试文件', 'service_test.go'), ('测试用例', 'TestRun'), ('测试状态', '已通过'),
                              ('输入类型', 'string'), ('返回值类型', 'int'), ('自定义列', '内部')):
            with self.subTest(column=column):
                table = METADATA.replace('关键实现', column).replace('Service.Run', value)
                self.assert_content(table, False)
                self.assert_content(table.replace('| | |', '| | ' + ACTION + ' |'), True)
        self.assert_content('ID | 功能 | 负责人\n---|---|---\nrun | Run task | 小明', False)

    def test_compact_tables_only_count_recognized_behavior_or_delimited_prose(self):
        for label, value in (('入口函数', 'Service.Run'), ('文件路径', 'src/service.py'),
                             ('函数名', 'Service.Run'), ('实现函数', 'Service.Run'), ('Custom', 'Internal')):
            with self.subTest(label=label):
                table = f'ID | 功能 | {label}\n---|---|---\nrun | Single item | {value}'
                self.assert_content(table, False)
                self.assert_content(table.replace('Single item', 'Single item：' + ACTION), True)
        self.assert_content('ID | 功能 | 具体操作\n---|---|---\nrun | 单项 | ' + ACTION, True)

    def test_dependency_in_parentheses_cannot_replace_an_entry_id(self):
        caps = [{'id': 'run', 'title': '计算'}, {'id': 'batch-run', 'title': '批量计算'}]
        for label in ('batch-run 调用计算（run）', '`batch-run` 逐项调用单项计算（`run`）',
                      '[batch-run](#入口) 用单项计算器（run）', '**batch-run** invokes Single item (run)',
                      'batch-run 通过单项处理器（run）', '批量计算调用单项计算（run）',
                      '批量计算复用[单项计算](#入口)（run）', '批量计算复用**单项计算**（run）',
                      '批量计算复用`单项计算`（run）', '批量计算复用单项计算器（run）',
                      '批量计算复用单项计算（run）', '批量计算交由单项计算（run）',
                      '批量计算逐项转给计算（run）', '批量计算经由单项计算（`run`）'):
            for body in ('- ' + label + '并合并结果。', '### ' + label + '\n合并结果。',
                         '功能 | 说明\n---|---\n' + label + ' | 合并结果。'):
                with self.subTest(body=body):
                    self.assertEqual(self.missing(body, caps), {'run'})
                    self.assertEqual(self.missing(body + '\n\n- batch-run 处理列表。', caps), {'run'})

    def test_claim_checks_every_declared_feature_including_linked_claims(self):
        caps = [{'id': 'run', 'claims': ['single']}, {'id': 'batch-run', 'claims': ['batch']}]
        for value in ('batch-run', '`other`', '[batch-run](#入口)', 'run'):
            with self.subTest(value=value):
                block = ('<!-- agentsmd:claim single -->\n校验参数。\n\nID | 功能 | 说明\n---|---|---\n'
                         'run | 单项 | 处理输入。\n' + value + ' | 结果 | 返回结果。\n<!-- agentsmd:endclaim -->')
                for prefix in ('', '- run 详见[详情](#入口)\n\n## 入口\n'):
                    missing = self.missing('- batch-run 批量校验。\n\n' + prefix + block, caps)
                    self.assertEqual(missing, set() if value == 'run' else {'run'})

    def test_claim_distinguishes_explicit_labels_from_references_in_prose(self):
        names = completeness.CapabilityNames([{'id': 'run', 'title': '计算'}, {'id': 'batch-run'}])
        for row in ('- batch-run 处理列表。', 'batch-run：处理列表。', '批量计算（`batch-run`）逐项校验。',
                    '**batch-run：** 逐项计算。', '__batch-run:__ 逐项计算。', '### batch-run\n逐项计算。',
                    '### [`batch-run`](#入口)\n逐项计算。', 'batch-run\n---\n逐项计算。',
                    '- [批量处理](#主要功能)（batch-run）逐项计算。', '- [batch-run：](#主要功能)逐项计算。',
                    '- ### batch-run\n  逐项计算。', '> ### batch-run\n> 逐项计算。',
                    '[批量计算（batch-run）](#入口) 逐项校验。', '### 批量计算（batch-run）\n逐项校验。',
                    '- [ ] [批量计算（batch-run）](#入口) 逐项校验。',
                    '- [批量计算（`batch-run`）](#入口) 逐项校验。', '- [**批量计算（batch-run）**](#入口) 逐项校验。',
                    '功能 | 说明\n---|---\n其他（unknown） | 返回列表。', '功能 | 说明\n---|---\n其他 | 返回列表。'):
            with self.subTest(row=row):
                self.assertFalse(completeness.has_explanation('参数必须非空。\n\n' + row, names,
                                                              expected_capability='run'))
        for row in ('计算（run）处理输入。', 'batch-run 的每个元素都由 run 校验。', '- run 调用批处理（batch-run）并保存结果。',
                    '调用[批量计算（batch-run）](#入口)校验数组。', '### 依赖 batch-run\n合并返回值。',
                    '名称 | 用途\n---|---\n校验器 | 检查输入。', 'ID | 文件数\n---|---\ninternal | 3'):
            with self.subTest(row=row):
                self.assertTrue(completeness.has_explanation('参数必须非空。\n\n' + row, names,
                                                             expected_capability='run'))
        for row in ('调用计算（run）并保存结果。', '使用单项计算（run）并保存结果。', '输入由计算（run）负责校验。'):
            with self.subTest(row=row):
                self.assertTrue(completeness.has_explanation(row, names, expected_capability='batch-run'))
                self.assertEqual(self.missing('- batch-run 汇总所有结果。\n- ' + row,
                                              [{'id': 'run', 'title': '计算'}, {'id': 'batch-run'}]), {'run'})

    def test_claim_tables_inherit_heading_and_statistics_scope(self):
        names = completeness.CapabilityNames([{'id': 'run'}, {'id': 'batch-run'}])
        dependency = 'ID | 用途\n---|---\nbatch-run | 校验数组。'
        statistics = '分类 | ID | 文件数 | 说明\n---|---|---|---\n接口 | api | 1 | 校验请求。'
        for table, valid in (('### 依赖清单\n' + dependency, True), ('### Dependencies\n#### 本地\n' + dependency, True),
                             ('### 依赖清单\n### 功能说明\n' + dependency, False), (statistics, True),
                             (statistics.replace('分类 | ID', '分类 | 功能 ID'), False),
                             ('ID | 文件 | 说明\n---|---|---\nbatch-run | batch.py | 处理列表。', False),
                             ('### 依赖清单\n' + dependency.replace('ID', '功能 ID'), False)):
            with self.subTest(table=table):
                self.assertEqual(completeness.has_explanation('校验输入。\n\n' + table, names,
                                                             expected_capability='run'), valid)

    def test_entries_keep_the_original_offsets_and_containers(self):
        text = ('<!-- agentsmd:draft-navigation -->\n## 功能点清单\nrun 自动统计\n'
                '<!-- agentsmd:enddraft-navigation -->\n## 主要功能\n'
                '- run 校验输入。详见[详情](#入口)\n  - 返回结果。\n\n'
                '功能 | ID | 说明\n---|---|---\nRun task | run | 校验输入。')
        entries = []
        extract = completeness.feature_entries

        def collect(*args):
            for entry in extract(*args):
                entries.append(entry)
                yield entry

        with patch.object(completeness, 'feature_entries', collect):
            completeness.section_errors(text, capabilities=self.caps)
        head, step, row = entries
        self.assertEqual(head.offset, text.index('- run'))
        self.assertEqual(head.links, {'入口'})
        self.assertEqual(step.containers, (head.offset, text.index('  - 返回')))
        self.assertEqual(row.offset, text.index('Run task'))
        self.assertEqual((row.capability_id, row.display_name, row.description.strip()), ('run', 'Run task', '校验输入。'))

    def test_qualified_prefix_preserves_its_id_and_only_counts_the_suffix(self):
        caps = [{'id': 'run', 'title': '计算'}, {'id': 'batch-run', 'title': '批量计算'}]
        for label in ('计算列表（batch-run）', '计算列表（`batch-run`）', '**计算列表** (batch-run)',
                      '[计算列表](#入口)（`batch-run`）', '**计算列表（`batch-run`）**'):
            for separator in ('', ' ', '：', ': '):
                with self.subTest(label=label, separator=separator):
                    base = '功能 | 进度\n---|---\n' + label + separator
                    row = base + ACTION + ' | 100%'
                    self.assertEqual(self.missing(row + '\nbatch-run 处理列表。 | 100%', caps), {'run'})
                    self.assertFalse(self.missing(row + '\nrun 处理单个元素。 | 100%', caps))
                    self.assertEqual(self.missing(base + '仅抽样审阅。 | 100%', caps), {'run', 'batch-run'})

    def test_list_heading_and_table_share_identity_precedence(self):
        caps = [{'id': 'run', 'title': '计算'}, {'id': 'batch-run', 'title': 'run batch'}]
        names = completeness.CapabilityNames(caps)
        for label in ('计算列表（batch-run）', '**计算列表**（`batch-run`）', '计算列表（**batch-run**）', '[计算列表](#入口)（batch-run）',
                      '[计算列表（batch-run）](#入口)', 'Run batch (batch-run)', '读取列表（batch-run）',
                      '访问控制（batch-run）', '查询记录（batch-run）'):
            for template in ('- {}', '功能 | 进度\n---|---\n{} | 已审阅'):
                with self.subTest(label=label, template=template):
                    for suffix, valid in (('仅抽样审阅。', False), ('逐条校验并返回列表。', True)):
                        body = template.format(label + suffix)
                        self.assertEqual(self.missing(body, caps), {'run'} if valid else {'run', 'batch-run'})
                        self.assertEqual(completeness.has_explanation(body, names), valid)
            self.assertEqual(self.missing('### ' + label + '\n逐条校验并返回列表。', caps), {'run'})
        for label in ('run 调用（batch-run）后返回。', 'run batch 校验输入并返回结果。'):
            self.assertEqual(self.missing('- ' + label, caps), {'batch-run'})
            self.assertEqual(self.missing('功能 | 进度\n---|---\n' + label + ' | 已审阅', caps), {'batch-run'})

    def test_tight_and_loose_lists_have_different_hidden_element_boundaries(self):
        for marker, indent in (('-', '  '), ('1.', '   ')):
            for block in ('### 实现\n[source](file.md)', '> [source](file.md)', '- [source](file.md)',
                          '***\n[source](file.md)'):
                with self.subTest(marker=marker, block=block):
                    first = marker + ' 证据 <ins hidden>\n' + indent + block.replace('\n', '\n' + indent)
                    sibling = ('-' if marker == '-' else '2.') + ' [next](next.md)'
                    tight = first + '\n' + sibling
                    loose = first + '\n\n' + sibling
                    self.assertEqual([l.target for l in markdownlinks.links(tight)], ['next.md'])
                    self.assertEqual([l.target for l in markdownlinks.links(loose)], ['file.md', 'next.md'])
                    self.assertEqual(markdownlinks.rewrite(tight, lambda p: '../' + p),
                                     tight.replace('(next.md)', '(../next.md)'))
        text = '- 证据 <ins hidden>\n  ### 说明\n  未完成 [隐藏](x.md)</ins> [可见](y.md)'
        self.assertNotIn('未完成', markdownlinks.status_mask(text))
        self.assertEqual([l.target for l in markdownlinks.links(text)], ['y.md'])

    def test_only_direct_blank_lines_loosen_the_whole_sibling_group(self):
        first = '- 证据 <span hidden>\n'
        for child in ('  >\n  > [隐藏](x.md)', '  > 内容\n  >\n  ### 实现\n  [隐藏](x.md)',
                      '  - 子项\n\n  - [隐藏](x.md)', '  ### 实现\n  [隐藏](x.md)'):
            with self.subTest(child=child):
                text = first + child + '\n\n* [其他列表](y.md)'
                self.assertEqual([l.target for l in markdownlinks.links(text)], ['y.md'])
                self.assertEqual([l.target for l in markdownlinks.links('- 前一项\n\n' + text)], ['x.md', 'y.md'])
        quoted = '> - 证据 <ins hidden>\n>   ### 实现\n>   [可见](x.md)\n>\n> - [后续](y.md)'
        self.assertEqual([l.target for l in markdownlinks.links(quoted)], ['x.md', 'y.md'])

    def test_formatting_survives_item_and_quote_boundaries_until_closed(self):
        for tag in ('strong', 'em', 'b', 'i', 'code'):
            for prefix in ('- 前文 <{0} hidden>说明\n- ', '- 前文 <{0} hidden>说明\n\n- ',
                           '> 前文 <{0} hidden>说明\n\n'):
                with self.subTest(tag=tag, prefix=prefix):
                    text = prefix.format(tag) + f'未完成 [隐藏](x.md)</{tag}> [可见](y.md)'
                    self.assertEqual([l.target for l in markdownlinks.links(text)], ['y.md'])
                    self.assertNotIn('未完成', markdownlinks.status_mask(text))
                    self.assertEqual(markdownlinks.rewrite(text, lambda p: '../' + p),
                                     text.replace('(y.md)', '(../y.md)'))
        for text in ('- <strong hidden>说明</strong>\n- [可见](y.md)',
                     '- 前文 <span hidden>说明\n- [可见](y.md)</span>',
                     '- 前文 <strong hidden><em hidden>说明\n- 后文</strong>[隐藏](x.md)</em>[可见](y.md)',
                     '- 前文 <strong hidden><span hidden>说明</strong>[可见](y.md)</span>',
                     '列一 | 列二\n---|---\n<strong hidden>[隐藏](x.md) | [可见](y.md)',
                     '<table><tr><td><em hidden>\n\n[隐藏](x.md)\n\n<td>\n\n[可见](y.md)\n\n</table>'):
            self.assertEqual([l.target for l in markdownlinks.links(text)], ['y.md'])

    def test_empty_item_and_blank_line_loosen_matching_siblings(self):
        for first, second, indent in (('-', '-', '  '), ('1.', '2.', '   '), ('*', '*', '  ')):
            item = second + ' 证据 <ins hidden>\n' + indent + '### 实现\n' + indent + '[源码](x.md)'
            with self.subTest(marker=first):
                for text in (first + '\n\n' + item, item + '\n' + first + '\n\n' + second + ' 尾项'):
                    self.assertEqual([l.target for l in markdownlinks.links(text)], ['x.md'])
                self.assertFalse(markdownlinks.links('+\n\n' + item))
                self.assertFalse(markdownlinks.links(first + '\n' + item))

    def test_nested_hidden_blocks_and_literal_iframe_share_visibility(self):
        for template in ('说明 <span hidden>外层 <div hidden>内层\n\n{}\n\n</div></span>',
                         '说明 <ins hidden>外层 <details hidden>内层\n\n{}\n\n</details></ins>',
                         '<iframe>\n\n{}\n\n</iframe>', '说明 <iframe src="test">{}</iframe>',
                         '<div hidden>\n\n{}\n\n> </div>', '<div hidden>\n\n> <div></div>\n\n{}\n\n</div>'):
            with self.subTest(template=template):
                text = template.format('未完成 [隐藏](x.md)') + '\n\n[可见](y.md)'
                self.assertEqual([link.target for link in markdownlinks.links(text)], ['y.md'])
                self.assertNotIn('未完成', markdownlinks.status_mask(text))
                self.assertEqual(markdownlinks.rewrite(text, lambda p: '../' + p), text.replace('(y.md)', '(../y.md)'))

    def test_hidden_div_in_heading_does_not_swallow_visible_following_paragraph(self):
        for title in ('### 入口 <div hidden>说明', '入口 <div hidden>说明\n---', '入口 <div hidden>说明\n==='):
            for prefix in ('', '- ', '> '):
                indent = '  ' if prefix == '- ' else prefix
                text = prefix + title.replace('\n', '\n' + indent) + '\n' + indent + '[可见](x.md)</div>'
                with self.subTest(text=text):
                    self.assertEqual([link.target for link in markdownlinks.links(text)], ['x.md'])


class PublicationChecks(unittest.TestCase):
    def setUp(self):
        self.helper = test_publication.Publication()
        self.addCleanup(self.helper.doCleanups)
        self.case, self.reports, self.mapping, ledger, self.preview, self.captured = self.helper.preview()
        self.claim = self.captured['claims'][0]
        self.doc = self.case.root / self.claim['document']
        self.final = self.case.root / ledger['claims'][0]['document']
        self.original = self.doc.read_text()

    def verify(self, text, failure=None):
        self.doc.write_text(text)
        directory = self.doc.parent
        before = self.helper.final_bytes(self.case, self.mapping)
        ids = [] if failure else [claim['id'] for claim in self.captured['claims']]
        ledger = evidence.capture(self.case.root, self.captured, self.reports, mapping=self.preview, confirm=ids)
        if not failure:
            from review import confirm_sections
            reviewed = confirm_sections(self.case.root, self.preview, self.reports, 'src', ['behavior'], ledger=ledger)
            artifacts.write_json(directory / 'modules.draft.json', reviewed)
        artifacts.write_json(directory / 'evidence.draft.json', ledger)
        args = ('--delivery', 'complete', '--strict', '--json')
        for script, flags in [('verify.py', ('--modules', str(directory / 'modules.draft.json'), *args)),
                              ('draft.py', ('--promote',))]:
            result = self.helper.cli(self.case, script, *flags)
            output = result.stdout + result.stderr
            if failure:
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn(failure, output)
                self.assertEqual(self.helper.final_bytes(self.case, self.mapping), before)
            else:
                self.assertEqual(result.returncode, 0, output)
        if not failure:
            result = self.helper.cli(self.case, 'verify.py', *args)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            final = artifacts.read_json(self.case.root / '.agentsmd/evidence.json')
            self.assertEqual(final['claims'][0]['evidence'], ledger['claims'][0]['evidence'])
            self.assertIn('[src/service.py:L1-L3](src/service.py#L1-L3)', self.final.read_text())

    def test_features_and_claims_are_checked_independently(self):
        for body in ('- run ' + PROGRESS[0], '- run ' + PROGRESS[1], '- run ' + PROGRESS[-2],
                     compact('Run task'), *('- ' + signature for signature in SIGNATURES[:6])):
            with self.subTest(body=body):
                self.verify(self.original.replace(FEATURE, body), 'for capability run')
                self.verify(self.original.replace(self.claim['statement'].splitlines()[0], body + '\n'),
                            'claim confirmation')
        self.verify(self.original.replace(FEATURE_DESCRIPTION, ACTION))

    def two_capabilities(self):
        caps = next(m for m in self.preview['modules'] if m['files'])['review']['capabilities']
        caps[0]['title'] = '计算'
        other = copy.deepcopy(caps[0])
        other.update(id='batch-run', title='批量计算', claims=['batch-success'])
        other['aspects']['success']['claims'] = ['batch-success']
        caps.append(other)
        self.captured['claims'].append(dict(self.claim, id='batch-success', capability='batch-run'))
        artifacts.write_json(self.doc.parent / 'modules.draft.json', self.preview)
        return ('<!-- agentsmd:claim batch-success -->\n逐项计算，返回列表。\n'
                '[src/service.py:L1-L3](../../src/service.py#L1-L3)\n<!-- agentsmd:endclaim -->\n\n'
                + self.original)

    def test_combined_label_cannot_cover_a_different_capability(self):
        text = self.two_capabilities()
        row = '功能 | 进度\n---|---\n计算列表（`batch-run`）逐项校验并返回列表。 | 已审阅\n'
        self.verify(text.replace(FEATURE, row + 'batch-run 处理列表。 | 已审阅'), 'for capability run')
        self.verify(text.replace(FEATURE, FEATURE + '\n' + BATCH_ROW + '\n\n' + row + 'run 返回单项结果。 | 已审阅'))

    def test_progress_metadata_and_compound_types_block_publication(self):
        for body in ('- run 已审阅 2/15 个文件，13 个文件未审。', '- run Review is partially complete.',
                     METADATA, '- run(String... args)', '- run(ctx context.Context, ch <-chan int) error',
                     '- run[T any](v T) T', '- run(callback func(int) error) error',
                     '- run 仅审阅 2 个文件，13 个文件待核查。', '- run 2/15 files reviewed, 13 unreviewed.',
                     'ID | 功能 | 入口函数\n---|---|---\nrun | Single item | Service.Run'):
            with self.subTest(body=body):
                self.verify(self.original.replace(FEATURE, body), 'for capability run')
                self.verify(self.original.replace(self.claim['statement'].splitlines()[0], body + '\n'),
                            'claim confirmation')
        self.verify(self.original.replace(FEATURE_DESCRIPTION, 'run[T any](v T) T ' + ACTION))

    def test_dependency_and_claim_identity_are_checked_before_writing(self):
        text = self.two_capabilities()
        other = '- batch-run 调用计算（run）并保存结果。\n'
        self.verify(text.replace(FEATURE, other + '- batch-run 处理列表。'), 'for capability run')
        text = text.replace(FEATURE, FEATURE + '\n' + BATCH_ROW + '\n\n' + other)
        for value in ('batch-run', 'unknown-id'):
            table = f'ID | 功能 | 说明\n---|---|---\n{value} | 列表 | 遍历并返回结果。\n'
            self.verify(text.replace(self.claim['statement'].splitlines()[0], table), 'claim confirmation')
        self.verify(text)

    def test_linked_claim_checks_structural_labels_and_supporting_tables(self):
        source = self.two_capabilities()
        self.verify(source.replace(FEATURE, '- batch-run 处理列表。\n- 批量计算复用单项计算（run）并汇总。'),
                    'for capability run')
        source = source.replace('<!-- agentsmd:claim run-success -->', '## 单项入口\n<!-- agentsmd:claim run-success -->')
        source = source.replace(FEATURE, FEATURE + '\n' + BATCH_ROW + '\n\n- run 详见[入口](#单项入口)。')
        for label in ('**batch-run：**', '### batch-run\n', '[批量计算（batch-run）](#单项入口)'):
            with self.subTest(label=label):
                self.verify(source.replace(self.claim['statement'].splitlines()[0], label + '逐项计算并返回列表。'),
                            'claim confirmation')
        body = ('**run：** 校验输入。\n\n### 依赖清单\n\nID | 用途\n---|---\nvalidator | 校验非负数。\n\n'
                '### 统计\n\n分类 | ID | 文件数 | 说明\n---|---|---|---\n接口 | api | 1 | 校验请求。\n')
        self.verify(source.replace(self.claim['statement'].splitlines()[0], body))

    def test_hidden_blocks_and_cross_container_closing_at_publication(self):
        ref = self.claim['statement'].splitlines()[-1]
        for hidden in ('证据 <span hidden>说明 <div hidden>内部\n\n{}\n\n</div></span>', '<iframe>\n\n{}\n\n</iframe>'):
            with self.subTest(hidden=hidden):
                self.verify(self.original.replace(ref, hidden.format(ref), 1), 'missing visible citation')
        suffix = '\n<div hidden>\n\n> </div>\n\n'
        self.verify(self.original + suffix + '[源码](../../src/service.py#L999)', '超出源码行数')
        self.verify(self.original + suffix + ref)
        self.assertNotIn('../../src/', self.final.read_text())

    def test_hidden_formatting_and_loose_empty_items_at_publication(self):
        ref = self.claim['statement'].splitlines()[-1]
        for tag in ('em', 'strong'):
            text = self.original.replace(ref, f'- 证据 <{tag} hidden>说明\n- {ref}</{tag}>', 1)
            self.verify(text, 'missing visible citation')
        loose = '\n\n-\n\n- 证据 <ins hidden>\n  ### 实现\n  '
        self.verify(self.original + loose + '[源码](../../src/service.py#L999)', '超出源码行数')
        self.verify(self.original + loose + ref)
        self.assertNotIn('../../src/', self.final.read_text())

    def test_hidden_claim_citation_cannot_survive_publication(self):
        ref = self.claim['statement'].splitlines()[-1]
        tight = self.original.replace(ref, '- 证据 <ins hidden>\n  ### 实现\n  ' + ref + '\n  </ins>', 1)
        self.verify(tight, 'missing visible citation')
        self.verify(tight.replace('<ins hidden>\n', '<ins hidden>\n\n'))
