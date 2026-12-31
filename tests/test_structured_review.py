"""strict-v3 eligibility depends on explicit records and parsed ranges, never wording."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import stat
import sys
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import artifacts
import draft
import evidence
import guidewrites
import modules
import promotion
import snapshots
from reviewblocks import ReviewDocument
import test_strict_features as fixtures


class StructuredReview(unittest.TestCase):
    def setUp(self):
        self.c = fixtures.Migration()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()

    def test_current_generation_capture_confirmation_and_publication_need_no_legacy_reader(self):
        c = self.c
        with patch.dict(sys.modules, dict.fromkeys(('explanation', 'feature_entries', 'completeness'))):
            import draft
            import evidence
            import review
            mapping, claims = draft.generate(c.root, c.mapping, c.reports, c.ledger)
            captured = evidence.capture(c.root, {'claims': claims}, c.reports,
                                        mapping=mapping, confirm=['run-success'])
            artifacts.write_json(c.ep, captured)
            updated = review.confirm_sections(c.root, mapping, c.reports, 'src', ['behavior'], ledger=captured)
            final, ledger = promotion.promote(c.root, updated, captured, c.reports)
            self.assertEqual(modules.check(c.root, final, c.reports, ledger=ledger)[0], [])

    def test_blank_or_hidden_content_cannot_be_confirmed(self):
        c = self.c
        text = c.preview()
        for value in ('', '   ', '&nbsp; &#160; &ZeroWidthSpace;', '<span hidden>文字</span>'):
            with self.subTest(value=value):
                c.doc.write_text(text.replace('src/service.py 负责参数检查和结果计算。', value))
                c.confirm('responsibility', failure='missing or empty')

    def test_only_visible_body_text_can_confirm_a_section_or_behavior(self):
        c = self.c
        text = c.preview()
        before = c.mp.read_bytes()
        for body in ('- <span hidden>隐藏正文</span>', '> <span hidden>隐藏正文</span>',
                     '> 1. [x] ' + fixtures.CITATION, '![图](AGENTS.md)', '[上级](AGENTS.md)',
                     '| 项目 | 证据 |\n| --- | --- |\n| | ' + fixtures.CITATION + ' |'):
            with self.subTest(body=body):
                c.doc.write_text(text.replace('src/service.py 负责参数检查和结果计算。', body))
                c.confirm('responsibility', failure='missing or empty')
                self.assertEqual(c.mp.read_bytes(), before)
        for value in (fixtures.CITATION, '[入口](AGENTS.md)', '![说明](AGENTS.md)'):
            with self.subTest(cell=value):
                c.doc.write_text(text.replace(fixtures.FEATURE_DESCRIPTION, value))
                c.confirm('behavior', failure='visible description')
                self.assertEqual(c.mp.read_bytes(), before)
        c.doc.write_text(text.replace('src/service.py 负责参数检查和结果计算。', '> 1. [x] 校验输入。')
                         .replace(fixtures.FEATURE_DESCRIPTION, '`run` 返回结果，参见 [上级](AGENTS.md)。'))
        c.confirm('responsibility', 'behavior')
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_list_or_table_with_only_citations_cannot_qualify_a_sampled_claim(self):
        c = self.c
        text, ledger = c.sampled_scaffold()
        claim, = ledger['claims']
        claim.update(status='confirmed', evidence=[dict(path='src/service.py', line=1, end_line=3, role='implementation')])
        claim.pop('reason')
        artifacts.write_json(c.ep, ledger)
        before = c.ep.read_bytes()
        link = fixtures.CITATION
        for body in ('- ' + link, '1. ' + link, '> ' + link, '> - [x] ' + link, '-\t> 1. ' + link,
                     '- **' + link + '**', '| 说明 | 证据 |\n| --- | --- |\n| | ' + link + ' |'):
            with self.subTest(body=body):
                c.doc.write_text(text.replace(claim['statement'], body))
                c.cli('evidence.py', 'capture', '--map', str(c.mp), '--confirm-claim', 'run-success',
                      failure='visible explanation')
                self.assertEqual(c.ep.read_bytes(), before)
        # Even a matching proof cannot turn a structurally blank claim into evidence.
        captured = evidence.capture(c.root, ledger, c.reports, mapping=artifacts.read_json(c.mp), confirm=['run-success'])
        artifacts.write_json(c.ep, captured)
        c.assert_sampled_rejected('visible explanation')
        c.doc.write_text(text.replace(claim['statement'], '| 说明 | 证据 |\n| --- | --- |\n| 对输入加一。 | ' + link + ' |'))
        c.accept_claim()
        c.cli('draft.py', '--promote', '--delivery', 'sampled')
        c.cli('verify.py', '--delivery', 'sampled')

    def test_sampled_delivery_enforces_reading_records_for_complete_modules(self):
        c = self.c
        c.preview()
        mapping = artifacts.read_json(c.mp)
        mapping['delivery']['mode'] = 'sampled'
        review = mapping['modules'][1]['review']
        for field, empty, issue in (('entrypoint', [], 'entrypoint'), ('implementation', [], 'implementation'),
                                    ('test', {'status': 'not_reviewed'}, 'test disposition')):
            with self.subTest(field=field):
                original = review[field]
                review[field] = empty
                artifacts.write_json(c.mp, mapping)
                if field == 'test':
                    c.confirm('tests')
                c.assert_sampled_rejected('unreviewed ' + issue)
                review[field] = original
        artifacts.write_json(c.mp, mapping)
        c.cli('draft.py', '--promote', '--delivery', 'sampled')
        c.cli('verify.py', '--delivery', 'sampled')

    def test_complete_module_in_sampled_delivery_needs_primary_evidence(self):
        c = self.c
        c.preview()
        mapping, ledger = artifacts.read_json(c.mp), artifacts.read_json(c.ep)
        mapping['delivery']['mode'] = 'sampled'
        claim, = ledger['claims']
        claim['kind'] = 'configuration'
        claim['evidence'].append(dict(claim['evidence'][0], role='configuration'))
        captured = evidence.capture(c.root, ledger, c.reports, mapping=mapping, confirm=[claim['id']])
        artifacts.write_json(c.mp, mapping)
        artifacts.write_json(c.ep, captured)
        c.assert_sampled_rejected('no confirmed primary')
        mapping['modules'][1]['review']['scope'] = 'sampled'
        errors, warnings = evidence.check(c.root, captured, mapping, c.reports)
        self.assertEqual(errors, [])
        self.assertIn('no confirmed primary', ' '.join(warnings))

    def test_complete_delivery_rejects_explicitly_sampled_overview(self):
        c = self.c
        c.preview()
        mapping = artifacts.read_json(c.mp)
        root = mapping['modules'][0]
        self.assertFalse(root['files'])
        root['review']['scope'] = 'sampled'
        artifacts.write_json(c.mp, mapping)
        c.cli('draft.py', '--map', str(c.mp))
        self.assertIn('抽样审阅', (c.directory / 'AGENTS.md').read_text())
        issue = '.: review scope is sampled'
        c.cli('modules.py', 'check', '--map', str(c.mp), '--require-reviewed', failure=issue)
        c.rejected(issue)
        # An overview without its own sources still needs no reading record.
        root['review'].pop('scope')
        artifacts.write_json(c.mp, mapping)
        c.cli('draft.py', '--map', str(c.mp))
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)
        path = c.root / '.agentsmd/modules.json'
        final = artifacts.read_json(path)
        final['modules'][0]['review']['scope'] = 'sampled'
        artifacts.write_json(path, final)
        before = c.before()
        c.cli('draft.py', '--write', failure=issue)
        self.assertEqual(c.before(), before)
        c.cli('verify.py', *fixtures.FLAGS, failure=issue)

    def test_claim_only_sampled_delivery_cannot_skip_reading_snapshot_by_changing_scope(self):
        c = self.c
        text, ledger = c.sampled_scaffold()
        claim, = ledger['claims']
        c.doc.write_text(text.replace(claim['statement'], '对合法输入加一。\n' + fixtures.CITATION))
        claim.update(status='confirmed', evidence=[dict(path='src/service.py', line=1, end_line=3, role='implementation')])
        claim.pop('reason')
        artifacts.write_json(c.ep, ledger)
        source = c.root / 'src/service.py'
        source.write_text(source.read_text() + '\ndef batch(values): return [run(v) for v in values]\n')
        for name, report in zip(('context', 'index'), c.case.reports()):
            artifacts.write_json(c.root / f'.agentsmd/{name}.json', report)
        c.accept_claim()
        mapping = artifacts.read_json(c.mp)
        review = mapping['modules'][1]['review']
        self.assertTrue(all(item['status'] == 'pending' for item in review['sections'].values()))
        for scope in ('sampled', 'unreviewed'):
            with self.subTest(scope=scope):
                review['scope'] = scope
                artifacts.write_json(c.mp, mapping)
                c.cli('draft.py', '--map', str(c.mp))
                c.assert_sampled_rejected('review stale source: src/service.py')
        review.pop('source_hashes')
        artifacts.write_json(c.mp, mapping)
        c.assert_sampled_rejected('review snapshot missing')
        review['scope'] = 'sampled'
        artifacts.write_json(c.mp, mapping)
        c.cli('modules.py', 'record-review', '--module', 'src', '--map', str(c.mp))
        c.cli('draft.py', '--map', str(c.mp))
        c.cli('draft.py', '--promote', '--delivery', 'sampled')
        c.cli('verify.py', '--delivery', 'sampled')

    def test_losing_last_owned_file_expires_old_overview_decisions(self):
        c = self.c
        c.preview()
        mapping = artifacts.read_json(c.mp)
        parent, child = mapping['modules']
        parent['files'], child['files'] = child['files'], []
        parent['review'].update(scope='complete', reviewed_files=parent['files'])
        artifacts.write_json(c.mp, mapping)
        c.cli('modules.py', 'record-review', '--map', str(c.mp), '--module', '.')
        c.confirm('purpose', 'architecture', 'commands', module='.')
        mapping = artifacts.read_json(c.mp)
        parent, child = mapping['modules']
        child['files'], parent['files'] = parent['files'], []
        parent['review']['reviewed_files'] = []
        self.assertTrue(parent['review']['source_hashes'])
        issue = 'review snapshot missing or ownership changed'
        for mode in ('sampled', 'complete'):
            mapping['delivery']['mode'] = mode
            parent['review']['scope'] = mode
            artifacts.write_json(c.mp, mapping)
            c.cli('draft.py', '--map', str(c.mp))
            with self.subTest(mode=mode):
                if mode == 'sampled':
                    c.assert_sampled_rejected(issue)
                else:
                    c.rejected(issue)
        before = c.mp.read_bytes()
        c.confirm('purpose', module='.', failure=issue)
        self.assertEqual(before, c.mp.read_bytes())
        c.cli('modules.py', 'record-review', '--map', str(c.mp), '--module', '.')
        self.assertEqual(artifacts.read_json(c.mp)['modules'][0]['review']['source_hashes'], {})
        c.rejected('section purpose: review stale')
        c.confirm('purpose', 'architecture', 'commands', module='.')
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_new_preview_checks_final_ledger_before_relocating_claims(self):
        c = self.c
        before = c.before()
        other = c.root / '.agentsmd/alternate.json'
        claim, = c.ledger['claims']
        for name, value in (
                ('missing', None), ('rootless', {'claims': [claim]}),
                ('foreign', dict(c.ledger, root=str(c.root.parent))),
                ('module', dict(c.ledger, claims=[dict(claim, module='.')])),
                ('document', dict(c.ledger, claims=[dict(claim, document='.agentsmd/drafts/' + claim['document'])]))):
            if value is not None:
                artifacts.write_json(other, value)
            for flags in ((), ('--new-preview',)):
                with self.subTest(name=name, flags=flags):
                    c.cli('draft.py', *flags, '--ledger', str(other), failure='evidence')
                    self.assertFalse(c.directory.exists())
                    self.assertEqual(before, c.before())
        artifacts.write_json(other, c.ledger)
        c.cli('draft.py', '--new-preview', '--ledger', str(other))
        c.cli('evidence.py', 'capture', '--map', str(c.mp))
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_legacy_capture_requires_migration_before_refreshing_evidence(self):
        c = self.c
        c.cli('evidence.py', 'capture')
        original = c.final.read_text()
        alternate = c.root / 'export.json'
        for version in (None, 'strict-v1', 'strict-v2'):
            with self.subTest(version=version):
                c.final.write_text(original)
                text = c.legacy(version)
                c.cli('evidence.py', 'check')
                c.final.write_text(text.replace('run 对合法输入返回输入加一。', 'run 校验输入后返回新结果。'))
                c.cli('evidence.py', 'check', failure='changed Markdown claim')
                before = c.before()
                c.cli('evidence.py', 'capture', failure='strict-v3 preview')
                c.cli('evidence.py', 'capture', '--draft', str(c.root / '.agentsmd/evidence.json'),
                      '--ledger', str(alternate), failure='strict-v3 preview')
                self.assertFalse(alternate.exists())
                self.assertEqual(c.before(), before)
                c.cli('verify.py', *fixtures.FLAGS, failure='changed Markdown claim')

    def test_capture_refuses_foreign_input_and_existing_foreign_output(self):
        c = self.c
        c.preview()
        other = fixtures.Migration()
        self.addCleanup(other.doCleanups)
        other.setUp()
        other.preview()
        before = c.before(), c.ep.read_bytes(), other.ep.read_bytes()
        for args in (('--ledger', other.ep), ('--draft', other.ep),
                     ('--draft', c.ep, '--ledger', other.ep)):
            with self.subTest(args=args):
                c.cli('evidence.py', 'capture', '--map', str(c.mp), *map(str, args), failure='evidence')
                self.assertEqual((c.before(), c.ep.read_bytes(), other.ep.read_bytes()), before)
        with self.assertRaisesRegex(ValueError, 'root mismatch'):
            evidence.capture(c.root, artifacts.read_json(other.ep), c.reports, mapping=artifacts.read_json(c.mp))
        # These custom filenames are not reserved. Check their contents before
        # accepting an independent draft input from the correct session.
        occupied = c.directory / 'existing.json'
        for source, issue in ((other.ep, 'root mismatch'), (c.root / '.agentsmd/evidence.json', 'module/document mismatch')):
            occupied.write_bytes(source.read_bytes())
            c.cli('evidence.py', 'capture', '--map', str(c.mp), '--draft', str(c.ep),
                  '--ledger', str(occupied), failure=issue)
            self.assertEqual(occupied.read_bytes(), source.read_bytes())
        manual = c.directory / 'unpublished.json'
        artifacts.write_json(manual, {'claims': artifacts.read_json(c.ep)['claims']})
        alternate = c.directory / 'manual.json'
        c.cli('evidence.py', 'capture', '--map', str(c.mp), '--draft', str(manual), '--ledger', str(alternate))
        c.cli('evidence.py', 'capture', '--map', str(c.mp), '--ledger', str(alternate))
        self.assertEqual(artifacts.read_json(alternate), artifacts.read_json(c.ep))
        self.assertEqual((c.before(), c.ep.read_bytes(), other.ep.read_bytes()), before)

    def test_map_copy_cannot_refresh_a_legacy_projects_managed_ledger(self):
        c = self.c
        owner = c.root / '.agentsmd/modules.json'
        backup = owner.with_name('backup-map.json')
        backup.write_bytes(owner.read_bytes())
        c.cli('evidence.py', 'capture', '--map', str(backup))
        text = c.legacy()
        c.final.write_text(text.replace('run 对合法输入返回输入加一。', 'run 校验输入后返回新结果。'))
        before = c.before()
        c.cli('evidence.py', 'capture', '--map', str(backup), '--confirm-claim', 'run-success',
              failure='current strict-v3 map')
        self.assertEqual(c.before(), before)
        c.cli('verify.py', *fixtures.FLAGS, failure='changed Markdown claim')

    def test_withdrawn_section_cannot_be_restored_by_a_stale_map_copy(self):
        c = self.c
        c.preview()
        backup = c.directory / 'previous.json'
        backup.write_bytes(c.mp.read_bytes())
        current = artifacts.read_json(c.mp)
        current['modules'][1]['review']['sections']['behavior'] = {'status': 'pending'}
        artifacts.write_json(c.mp, current)
        before = c.before(), c.mp.read_bytes(), c.ep.read_bytes(), c.doc.read_bytes()
        c.cli('draft.py', '--promote', failure='section missing or empty: behavior')
        for flags in (('--promote',), ()):
            with self.subTest(flags=flags):
                c.cli('draft.py', '--map', str(backup), *flags, failure='current preview map')
                self.assertEqual((c.before(), c.mp.read_bytes(), c.ep.read_bytes(), c.doc.read_bytes()), before)
        with self.assertRaisesRegex(ValueError, 'current preview map'):
            promotion.promote(c.root, artifacts.read_json(backup), artifacts.read_json(c.ep), c.reports)
        c.confirm('behavior')
        backup.write_text(json.dumps(artifacts.read_json(c.mp), sort_keys=True))
        c.cli('draft.py', '--promote', '--map', str(backup))
        c.cli('verify.py', *fixtures.FLAGS)

    def test_promotion_pins_the_current_session_when_using_an_identical_copy(self):
        c = self.c
        c.preview()
        backup = c.directory / 'copy.json'
        backup.write_bytes(c.mp.read_bytes())
        before = c.before()
        apply = promotion.apply

        def withdraw(*args, **kwargs):
            current = artifacts.read_json(c.mp)
            current['modules'][1]['review']['sections']['behavior'] = {'status': 'pending'}
            artifacts.write_json(c.mp, current)
            return apply(*args, **kwargs)

        with patch.object(promotion, 'apply', withdraw), self.assertRaisesRegex(ValueError, 'changed'):
            promotion.promote(c.root, artifacts.read_json(backup), artifacts.read_json(c.ep), c.reports,
                              inputs={backup: backup.read_bytes(), c.ep: c.ep.read_bytes()})
        self.assertEqual(c.before(), before)

    def test_promotion_cannot_restore_a_withdrawn_claim_from_an_old_ledger(self):
        c = self.c
        c.preview()
        backup = c.directory / 'previous-evidence.json'
        backup.write_bytes(c.ep.read_bytes())
        current = artifacts.read_json(c.ep)
        claim, = current['claims']
        claim.update(status='unknown', reason='重新审阅中')
        claim.pop('review_hash')
        artifacts.write_json(c.ep, current)
        before = c.before(), c.mp.read_bytes(), c.ep.read_bytes()
        c.cli('draft.py', '--promote', failure='unconfirmed capability claim')
        c.cli('draft.py', '--promote', '--ledger', str(backup), failure='current preview evidence')
        with self.assertRaisesRegex(ValueError, 'current preview evidence'):
            promotion.promote(c.root, artifacts.read_json(c.mp), artifacts.read_json(backup), c.reports)
        self.assertEqual((c.before(), c.mp.read_bytes(), c.ep.read_bytes()), before)
        claim.update(status='confirmed')
        claim.pop('reason')
        artifacts.write_json(c.ep, current)
        c.accept_claim()
        backup.write_text(json.dumps(artifacts.read_json(c.ep), sort_keys=True))
        c.cli('draft.py', '--promote', '--ledger', str(backup))
        c.cli('verify.py', *fixtures.FLAGS)

    def test_stale_final_copy_cannot_change_the_published_review_scope(self):
        c = self.c
        owner = c.root / '.agentsmd/modules.json'
        backup = owner.with_name('backup.json')
        backup.write_bytes(owner.read_bytes())
        current = artifacts.read_json(owner)
        current['delivery']['mode'] = current['modules'][1]['review']['scope'] = 'sampled'
        artifacts.write_json(owner, current)
        c.cli('draft.py', '--write')
        before = c.before()
        c.cli('draft.py', '--write', '--map', str(backup), failure='current final map')
        self.assertEqual(c.before(), before)
        self.assertIn('审阅状态：抽样审阅', c.final.read_text())
        backup.write_text(json.dumps(current, sort_keys=True))
        c.cli('draft.py', '--write', '--map', str(backup))
        c.cli('verify.py', '--delivery', 'sampled')

    def test_stale_final_copy_cannot_skip_legacy_regeneration(self):
        c = self.c
        owner = c.root / '.agentsmd/modules.json'
        backup = owner.with_name('backup.json')
        backup.write_bytes(owner.read_bytes())
        c.legacy('strict-v2')
        c.final.write_text(c.final.read_text() + '\n只在旧版中保留的备注。\n')
        before = c.before()
        for flags in ((), ('--new-preview',), ('--write',)):
            with self.subTest(flags=flags):
                c.cli('draft.py', '--map', str(backup), *flags, failure='current final map')
                self.assertFalse(c.directory.exists())
                self.assertEqual(c.before(), before)
        c.cli('draft.py', '--new-preview')
        self.assertNotIn('只在旧版中保留的备注', c.doc.read_text())
        self.assertEqual(artifacts.read_json(c.ep)['claims'][0]['status'], 'unknown')
        self.assertEqual(c.before(), before)

    def test_first_preview_accepts_a_candidate_map_without_a_final_map(self):
        c = self.c
        owner = c.root / '.agentsmd/modules.json'
        candidate = owner.with_name('candidate.json')
        owner.rename(candidate)
        artifacts.write_json(candidate, modules.plan(c.root, c.reports))
        c.cli('draft.py', '--map', str(candidate))
        self.assertFalse(owner.exists())
        self.assertTrue(c.mp.exists())
        self.assertTrue(all(item['status'] == 'unknown' for item in artifacts.read_json(c.ep)['claims']))

    def test_capture_rechecks_documents_and_sources_at_commit(self):
        c = self.c
        text = c.preview()
        c.doc.write_text(text.replace('run 对合法输入返回输入加一。', '对非负数加一。'))
        source = c.root / 'src/service.py'
        original = c.ep.read_bytes()
        custom = c.directory / 'export.json'
        args = ['evidence.py', 'capture', '--root', str(c.root), '--map', str(c.mp),
                '--confirm-claim', 'run-success']
        write_capture = evidence.write_capture
        for path in (c.doc, source):
            for destination in (c.ep, custom):
                with self.subTest(path=path, destination=destination):
                    data = path.read_bytes()
                    def edit(*a, **kw):
                        path.write_bytes(data.replace('对非负数加一。'.encode(), b'Changed') + b'\n# edited\n')
                        return write_capture(*a, **kw)
                    extra = [] if destination == c.ep else ['--draft', str(c.ep), '--ledger', str(custom)]
                    with patch.object(sys, 'argv', args + extra), patch.object(evidence, 'write_capture', edit), \
                            patch('diagnostics.render') as render, self.assertRaises(SystemExit) as failure:
                        evidence.main()
                    self.assertEqual(failure.exception.code, 1)
                    self.assertIn('changed', str(render.call_args))
                    self.assertEqual(c.ep.read_bytes(), original)
                    self.assertFalse(custom.exists())
                    self.assertNotEqual(path.read_bytes(), data)
                    path.write_bytes(data)
        c.accept_claim()
        c.cli('evidence.py', 'check', '--map', str(c.mp))

    def test_promotion_rechecks_source_fingerprints_during_staging(self):
        c = self.c
        c.preview()
        before = c.before()
        source = c.root / 'src/service.py'
        original = source.read_bytes()
        replace = guidewrites.replace_bytes

        def edit(path, *args):
            replace(path, *args)
            if path.name == '0.after':
                source.write_bytes(original + b'\n# edited\n')

        with patch.object(guidewrites, 'replace_bytes', edit), self.assertRaisesRegex(ValueError, 'changed'):
            promotion.promote(c.root, artifacts.read_json(c.mp), artifacts.read_json(c.ep), c.reports)
        self.assertEqual(c.before(), before)
        self.assertFalse(guidewrites.pending(c.root))
        self.assertNotEqual(source.read_bytes(), original)
        source.write_bytes(original)
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_promotion_rechecks_newly_selected_sources_before_publication(self):
        c = self.c
        c.preview()
        before = c.before()
        apply = promotion.apply

        def add_source(*args, **kwargs):
            c.case.write('src/new.py', 'def new(): return 1\n')
            return apply(*args, **kwargs)

        with patch.object(promotion, 'apply', add_source), self.assertRaisesRegex(ValueError, 'selection is stale'):
            promotion.promote(c.root, artifacts.read_json(c.mp), artifacts.read_json(c.ep), c.reports)
        self.assertEqual(c.before(), before)
        self.assertFalse(guidewrites.pending(c.root))

    def test_preview_capture_pins_the_owner_map_until_the_write(self):
        c = self.c
        c.preview()
        mapping = artifacts.read_json(c.mp)
        copy_path = c.directory / 'other-map.json'
        artifacts.write_json(copy_path, dict(mapping, revision=2))
        original = c.ep.read_bytes()
        c.cli('evidence.py', 'capture', '--map', str(copy_path), failure='current strict-v3 map')
        alias = c.directory / '..' / c.directory.name / c.ep.name
        with self.assertRaisesRegex(ValueError, 'current strict-v3 map'):
            evidence.write_capture(c.root, artifacts.read_json(copy_path), alias, original, artifacts.read_json(c.ep))
        exported = c.directory / 'export.json'
        c.cli('evidence.py', 'capture', '--map', str(copy_path), '--draft', str(c.ep), '--ledger', str(exported))
        self.assertEqual(artifacts.read_json(exported), artifacts.read_json(c.ep))
        apply = guidewrites.apply

        def edit_owner_before_lock(*args, **kwargs):
            artifacts.write_json(c.mp, dict(mapping, guide_format='strict-v2'))
            return apply(*args, **kwargs)

        with patch.object(guidewrites, 'apply', edit_owner_before_lock), self.assertRaisesRegex(ValueError, 'changed'):
            evidence.write_capture(c.root, mapping, c.ep, original, dict(artifacts.read_json(c.ep), note='edited'))
        self.assertEqual(c.ep.read_bytes(), original)

    @unittest.skipUnless(os.name == 'posix', 'requires POSIX mode bits')
    def test_custom_capture_preserves_existing_mode(self):
        c = self.c
        c.preview()
        custom = c.directory / 'shared.json'
        c.cli('evidence.py', 'capture', '--map', str(c.mp), '--draft', str(c.ep), '--ledger', str(custom))
        self.assertEqual(stat.S_IMODE(custom.stat().st_mode) & 0o077, 0)
        custom.chmod(0o640)
        artifacts.write_json(custom, dict(artifacts.read_json(custom), note='previous revision'))
        c.cli('evidence.py', 'capture', '--map', str(c.mp), '--draft', str(c.ep), '--ledger', str(custom))
        self.assertEqual(artifacts.read_json(custom), artifacts.read_json(c.ep))
        self.assertEqual(stat.S_IMODE(custom.stat().st_mode), 0o640)

    def test_capture_cannot_write_another_sessions_or_final_ledger(self):
        c = self.c
        c.preview()
        c.cli('draft.py', '--new-preview', '--out-dir', '.agentsmd/drafts/next')
        other = c.directory / 'next/evidence.draft.json'
        final = c.root / '.agentsmd/evidence.json'
        missing = c.directory / 'unused/evidence.draft.json'
        alias = c.directory / 'alias.json'
        alias.symlink_to(final)
        before = c.before(), c.ep.read_bytes(), other.read_bytes()
        for mp, source, target in ((c.mp, c.ep, final), (c.mp, c.ep, alias), (c.mp, c.ep, other),
                                   (c.mp, c.ep, missing), (final.with_name('modules.json'), final, c.ep)):
            with self.subTest(target=target):
                c.cli('evidence.py', 'capture', '--map', str(mp), '--draft', str(source),
                      '--ledger', str(target), failure='evidence')
                self.assertEqual((c.before(), c.ep.read_bytes(), other.read_bytes()), before)
                self.assertFalse(missing.exists())
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_capture_preserves_concurrent_edits_to_managed_and_custom_ledgers(self):
        c = self.c
        c.preview()
        mapping = artifacts.read_json(c.mp)
        custom = c.directory / 'custom.json'
        custom.write_bytes(c.ep.read_bytes())
        for path in (c.ep, custom):
            with self.subTest(path=path):
                ledger, target, original = evidence.capture_input(c.root, mapping, path, None)
                edited = dict(ledger, note='manual revision')
                artifacts.write_json(path, edited)
                with self.assertRaisesRegex(ValueError, 'changed'):
                    evidence.write_capture(c.root, mapping, target, original, ledger)
                self.assertEqual(artifacts.read_json(path), edited)

    def test_overlapping_captures_to_a_custom_ledger_report_a_conflict(self):
        c = self.c
        c.preview()
        mapping = artifacts.read_json(c.mp)
        first = dict(artifacts.read_json(c.ep), editor='first')
        second_input = c.directory / 'second-input.json'
        artifacts.write_json(second_input, dict(first, editor='second'))
        atomic_json = snapshots.atomic_json
        for exists in (False, True):
            with self.subTest(exists=exists):
                custom = c.directory / f'custom-{exists}.json'
                if exists:
                    custom.write_bytes(c.ep.read_bytes())
                _, target, original = evidence.capture_input(c.root, mapping, custom, c.ep)
                writing, release = Event(), Event()

                def pause_before_replace(path, ledger, **kwargs):
                    writing.set()
                    if not release.wait(10):
                        raise TimeoutError('capture did not finish')
                    atomic_json(path, ledger, **kwargs)

                with patch.object(snapshots, 'atomic_json', pause_before_replace), ThreadPoolExecutor(1) as pool:
                    task = pool.submit(evidence.write_capture, c.root, mapping, target, original, first)
                    try:
                        self.assertTrue(writing.wait(5))
                        c.cli('evidence.py', 'capture', '--map', str(c.mp), '--draft', str(second_input),
                              '--ledger', str(custom), failure='another capture')
                        self.assertEqual(custom.read_bytes() if custom.exists() else None, original)
                    finally:
                        release.set()
                    task.result()
                self.assertEqual(artifacts.read_json(custom), first)
                c.cli('evidence.py', 'capture', '--map', str(c.mp), '--ledger', str(custom))

    def test_nested_preview_documents_must_match_the_declared_session(self):
        c = self.c
        c.preview()
        c.cli('draft.py', '--new-preview', '--out-dir', '.agentsmd/drafts/other')
        second_map = c.directory / 'other/modules.draft.json'
        second_ledger = second_map.with_name('evidence.draft.json')
        c.cli('evidence.py', 'capture', '--map', str(second_map))
        mapping = artifacts.read_json(c.mp)
        mapping['modules'] = artifacts.read_json(second_map)['modules']
        artifacts.write_json(c.mp, mapping)
        before = c.before(), c.mp.read_bytes(), c.ep.read_bytes(), second_ledger.read_bytes()
        issue = 'does not match the session layout'
        args = ('--map', str(c.mp), '--ledger', str(second_ledger))
        for command in (('draft.py', *args), ('evidence.py', 'capture', *args), ('evidence.py', 'check', *args),
                        ('modules.py', 'check', '--map', str(c.mp)),
                        ('verify.py', '--modules', str(c.mp), '--evidence', str(second_ledger), *fixtures.FLAGS),
                        ('draft.py', '--promote', *args)):
            with self.subTest(command=command):
                c.cli(*command, failure=issue)
                self.assertEqual((c.before(), c.mp.read_bytes(), c.ep.read_bytes(), second_ledger.read_bytes()), before)
        c.cli('draft.py', '--promote', '--map', str(second_map))
        c.cli('verify.py', *fixtures.FLAGS)

    def test_default_resume_uses_session_evidence_and_preserves_publication_baseline(self):
        c = self.c
        c.preview()
        final = c.root / '.agentsmd/evidence.json'
        original = final.read_bytes()
        preview = [path.read_bytes() for path in (c.mp, c.ep, c.doc)]
        c.cli('draft.py', '--ledger', str(c.ep), failure='existing preview owns its ledger')
        for raw in (b'{"claims":[]}', b'{invalid'):
            with self.subTest(raw=raw):
                final.write_bytes(raw)
                c.cli('draft.py')
                self.assertEqual([path.read_bytes() for path in (c.mp, c.ep, c.doc)], preview)
                c.cli('draft.py', '--promote', failure='changed since preview')
                self.assertEqual(final.read_bytes(), raw)
        final.write_bytes(original)
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_concurrent_preview_creation_preserves_the_winners_confirmed_claim(self):
        c = self.c
        prepare = draft.prepare
        winner = {}

        def finish_other_session(*args):
            prepared = prepare(*args)
            c.cli('draft.py', '--new-preview')
            c.doc.write_text(c.doc.read_text().replace('run 对合法输入返回输入加一。', '对非负整数返回加一后的结果。'))
            c.accept_claim()
            for path in (c.mp, c.ep, c.doc):
                winner[path] = path.read_bytes()
            return prepared

        with patch.object(draft, 'prepare', finish_other_session), self.assertRaisesRegex(ValueError, 'changed|exists'):
            draft.generate(c.root, c.mapping, c.reports, c.ledger, new_preview=True)
        for path, original in winner.items():
            self.assertEqual(path.read_bytes(), original)
        c.cli('evidence.py', 'check', '--map', str(c.mp))

    def test_first_preview_refuses_new_metadata_even_before_any_guide_exists(self):
        c = self.c
        prepare = draft.prepare
        for name, new_preview in (('modules.draft.json', False), ('evidence.draft.json', True)):
            with self.subTest(name=name):
                directory = c.directory / name.split('.')[0]
                target = directory / name
                data = (c.root / '.agentsmd' / name.replace('.draft', '')).read_bytes()

                def save_metadata_after_preflight(*args):
                    prepared = prepare(*args)
                    directory.mkdir(parents=True)
                    target.write_bytes(data)
                    return prepared

                with patch.object(draft, 'prepare', save_metadata_after_preflight), self.assertRaisesRegex(ValueError, 'changed'):
                    draft.generate(c.root, c.mapping, c.reports, c.ledger, new_preview=new_preview,
                                   out_dir=directory.relative_to(c.root).as_posix())
                self.assertEqual(list(directory.iterdir()), [target])
                self.assertEqual(target.read_bytes(), data)

    def test_resumed_preview_refuses_foreign_ledger_before_rewriting_any_file(self):
        c = self.c
        text = c.preview()
        c.doc.write_text(text.replace('run 对合法输入返回输入加一。', '对非负数加一，负数触发异常。'))
        c.accept_claim()
        ledger = artifacts.read_json(c.ep)
        claim, = ledger['claims']
        paths = (c.mp, c.ep, c.directory / 'AGENTS.md', c.doc)
        before = c.before(), [path.read_bytes() for path in paths]
        other = c.directory / 'alternative.json'

        def reject(path, mp=c.mp):
            c.cli('draft.py', '--map', str(mp), '--ledger', str(path), failure='preview evidence')
            self.assertEqual((c.before(), [p.read_bytes() for p in paths]), before)

        reject(c.root / '.agentsmd/evidence.json')
        reject(other)
        for case, replacement in (
                ('null', None),
                ('rootless', {'claims': [claim]}),
                ('project', dict(ledger, root=str(c.root.parent))),
                ('module', dict(ledger, claims=[dict(claim, module='missing')])),
                ('reassigned', dict(ledger, claims=[dict(claim, module='.', document='.agentsmd/drafts/AGENTS.md')])),
                ('document', dict(ledger, claims=[dict(claim, document='.agentsmd/drafts/another/AGENTS.md')])),
                ('incomplete', dict(ledger, claims=[]))):
            with self.subTest(case=case):
                artifacts.write_json(other, replacement)
                reject(other)
        # A map copy pointing back at the final guide cannot authorize its ledger.
        mapping = artifacts.read_json(c.mp)
        module = mapping['modules'][1]
        module['document'] = module['final_document']
        other_map = c.directory / 'alternative-map.json'
        artifacts.write_json(other_map, mapping)
        reject(c.root / '.agentsmd/evidence.json', other_map)
        # An explicitly supplied copy of this session's evidence is supported.
        artifacts.write_json(other, dict(ledger, note='reviewed'))
        c.cli('draft.py', '--map', str(c.mp), '--ledger', str(other))
        self.assertEqual(artifacts.read_json(c.ep), dict(ledger, note='reviewed'))
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_claim_boundaries_cannot_split_markdown_tables(self):
        c = self.c
        text = c.preview()
        opening, closing = '<!-- agentsmd:claim run-success -->', '<!-- agentsmd:endclaim -->'
        tail = text.split(closing, 1)[1]
        header = '| 说明 | 证据 |\n| --- | --- |\n'
        row = f'| 对合法输入加一。 | {fixtures.CITATION} |'
        before = c.ep.read_bytes()
        for block in (header + f'| {opening} 对合法输入加一。 | {fixtures.CITATION} {closing} |',
                      header.replace('说明', opening + ' 说明') + row + '\n' + closing,
                      opening + '\n' + header + row[:-1] + closing + ' |'):
            with self.subTest(block=block):
                c.doc.write_text(block + tail)
                c.cli('evidence.py', 'capture', '--map', str(c.mp), '--confirm-claim', 'run-success',
                      failure='marker inside Markdown table')
                self.assertEqual(c.ep.read_bytes(), before)
                c.rejected('marker inside Markdown table')
        c.doc.write_text(opening + '\n' + header + row + '\n' + closing + tail)
        c.accept_claim()
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_sampled_delivery_requires_confirmed_boundaries_before_publication(self):
        c = self.c
        c.preview()
        mapping = artifacts.read_json(c.mp)
        delivery = mapping['delivery']
        delivery['mode'] = 'sampled'
        for value in (False, None):
            with self.subTest(scope_confirmed=value):
                if value is None:
                    delivery.pop('scope_confirmed')
                else:
                    delivery['scope_confirmed'] = value
                artifacts.write_json(c.mp, mapping)
                c.assert_sampled_rejected('confirm module boundaries')
        delivery['scope_confirmed'] = True
        artifacts.write_json(c.mp, mapping)
        c.cli('draft.py', '--promote', '--delivery', 'sampled')
        final_map = c.root / '.agentsmd/modules.json'
        final = artifacts.read_json(final_map)
        final['delivery']['scope_confirmed'] = False
        artifacts.write_json(final_map, final)
        c.cli('verify.py', '--delivery', 'sampled', failure='confirm module boundaries')

    def test_visibility_change_outside_section_or_claim_invalidates_confirmation(self):
        c = self.c
        text = c.preview()
        for marker, body, issue in (
                ('content responsibility', 'src/service.py 负责参数检查和结果计算。', 'section responsibility: review stale'),
                ('claim run-success', 'run 对合法输入返回输入加一。', 'stale claim confirmation')):
            with self.subTest(marker=marker):
                opening = '<!-- agentsmd:' + marker + ' -->'
                changed = text.replace(opening, '<div>\n\n' + opening).replace(
                    body, '负数抛出异常。\n\n</div>\n\n其他输入返回加一。')
                c.doc.write_text(changed)
                c.accept_claim()
                c.confirm('responsibility')
                c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
                c.doc.write_text(changed.replace('<div>', '<div hidden>'))
                c.rejected(issue)

    def test_relocation_normalizes_definitions_used_only_outside_their_section(self):
        c = self.c
        text = c.preview()
        body = 'src/service.py 负责参数检查和结果计算。'
        c.doc.write_text(text.replace(body, body + '\n\n[p]: ../../AGENTS.md#entry')
                         .replace('不调用外部服务，', '参见 [上级][p] 和 [说明][p]。不调用外部服务，'))
        c.confirm('responsibility', 'collaboration')
        before = artifacts.read_json(c.mp)['modules'][1]['review']['sections']
        c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)
        self.assertEqual(before, artifacts.read_json(c.root / '.agentsmd/modules.json')['modules'][1]['review']['sections'])
        final = c.final.read_text()
        self.assertIn('[p]: AGENTS.md#entry', final)
        c.final.write_text(final.replace('[p]: AGENTS.md#entry', '[p]: AGENTS.md#other'))
        for key in ('responsibility', 'collaboration'):
            c.cli('verify.py', *fixtures.FLAGS, failure=f'section {key}: review stale')

    def test_free_and_pending_blocks_never_qualify_by_their_wording(self):
        c = self.c
        original, ledger = c.sampled_scaffold()
        mapping = artifacts.read_json(c.mp)
        cases = ('待核实：\n- 是否校验负数？\n- 失败时是否返回异常？',
                 '### 待核实\n\n1. 失败时回滚。\n   - 记录原因。',
                 'Unknown:\n\n> 返回输入加一。', 'run：待核实：输入合法时返回原值加一。',
                 '模块 | 说明\n---|---\n计算 | 对合法输入加一。',
                 'The function validates input and returns a value.')
        for body in cases:
            for block in (body, '<!-- agentsmd:pending -->\n' + body + '\n<!-- agentsmd:endpending -->'):
                with self.subTest(block=block):
                    c.doc.write_text(original + '\n' + block + '\n')
                    errors, _ = modules.check(c.root, mapping, c.reports, ledger=ledger)
                    self.assertIn('src: sampled guide needs reviewed content', ' '.join(errors))
        c.assert_sampled_rejected('sampled guide needs reviewed content')
        c.fill(c.doc, 'responsibility', '对非负整数加一。')
        c.assert_sampled_rejected('sampled guide needs reviewed content')
        c.confirm('responsibility')
        c.cli('draft.py', '--promote', '--delivery', 'sampled')
        c.cli('verify.py', '--delivery', 'sampled', '--json')
        self.assertIn('agentsmd:pending', c.final.read_text())

    def test_structure_rejects_ambiguous_ownership_and_preserves_examples(self):
        content = '<!-- agentsmd:content tests -->\n正文\n<!-- agentsmd:endcontent -->'
        pending = '<!-- agentsmd:pending -->\n' + content + '\n<!-- agentsmd:endpending -->'
        for bad in (content + '\n' + content, pending, '<!-- agentsmd:endpending -->',
                    '<!-- agentsmd:content tests -->', '<!-- agentsmd:content invalid -->',
                    '<!-- agentsmd:pending -->\n<!-- agentsmd:claim c -->\n<!-- agentsmd:endclaim -->\n<!-- agentsmd:endpending -->',
                    '<!-- agentsmd:content tests -->\n<!-- agentsmd:pending -->\n<!-- agentsmd:endcontent -->'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ReviewDocument(bad)
        view = ReviewDocument('~~~md\n' + pending + '\n~~~\n' + content)
        self.assertEqual(set(view.contents), {'tests'})
        self.assertFalse(view.pending)

    def test_explicit_confirmation_is_atomic_and_does_not_infer_a_language(self):
        c = self.c
        c.sampled_scaffold()
        c.fill(c.doc, 'responsibility', 'Review status: sampled. run(value: int) -> int')
        before = c.mp.read_bytes()
        c.confirm('responsibility', 'tests', failure='placeholder')
        self.assertEqual(c.mp.read_bytes(), before)
        c.confirm('responsibility', failure='verified local confirmed claims', claims=['run-success'])
        self.assertEqual(c.mp.read_bytes(), before)
        c.confirm('responsibility')
        mapping = artifacts.read_json(c.mp)
        with patch.dict(sys.modules, dict.fromkeys(('explanation', 'feature_entries', 'completeness'))):
            self.assertEqual(modules.check(c.root, mapping, c.reports)[0], [])
        c.doc.write_text(c.doc.read_text().replace('int) -> int', 'int) -> str'))
        c.cli('draft.py', '--map', str(c.mp))
        c.cli('evidence.py', 'capture', '--map', str(c.mp))
        self.assertEqual(artifacts.read_json(c.mp)['modules'][1]['review']['sections'],
                         mapping['modules'][1]['review']['sections'])
        c.assert_sampled_rejected('section responsibility: review stale')

    def test_claim_change_requires_explicit_reconfirmation_of_its_dependents(self):
        c = self.c
        text = c.preview()
        c.confirm('responsibility', claims=['run-success'])
        c.doc.write_text(text.replace('run 对合法输入返回输入加一。', 'run 对合法输入返回加一后的值。'))
        original = c.ep.read_bytes()
        c.cli('evidence.py', 'capture', '--map', str(c.mp), failure='claim confirmation')
        c.cli('evidence.py', 'capture', '--map', str(c.mp), '--confirm-claim', 'missing', failure='unknown claim')
        self.assertEqual(c.ep.read_bytes(), original)
        c.accept_claim()
        c.rejected('section responsibility: review stale')
        c.confirm('responsibility', claims=['run-success'])
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_reconfirmation_retains_each_dependency_and_rechecks_its_proof(self):
        c = self.c
        text = c.preview()
        c.confirm('responsibility', claims=['run-success'])
        original = c.mp.read_bytes()
        c.confirm('responsibility', 'tests')
        self.assertEqual(c.mp.read_bytes(), original)
        c.confirm('responsibility')
        self.assertEqual(c.mp.read_bytes(), original)
        c.doc.write_text(text.replace('run 对合法输入返回输入加一。', 'run 返回输入加一的结果。'))
        c.confirm('tests', 'responsibility', failure='claim confirmation')
        self.assertEqual(c.mp.read_bytes(), original)
        c.accept_claim()
        c.rejected('section responsibility: review stale')
        c.confirm('tests', 'responsibility')
        sections = artifacts.read_json(c.mp)['modules'][1]['review']['sections']
        self.assertEqual(sections['responsibility']['claims'], ['run-success'])
        self.assertEqual(sections['tests']['claims'], [])
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_batch_refresh_cannot_make_not_applicable_sections_eligible(self):
        c = self.c
        c.sampled_scaffold()
        args = ('review.py', 'confirm-section', '--module', 'src')
        for key, reason in (('tests', '没有可运行的测试。'), ('collaboration', '独立声明，没有其他依赖。')):
            c.fill(c.doc, key, reason)
            c.cli(*args, '--section', key, '--not-applicable', reason)
        original = c.mp.read_bytes()
        c.confirm('collaboration', 'tests')
        c.confirm('tests')
        self.assertEqual(c.mp.read_bytes(), original)
        c.assert_sampled_rejected('sampled guide needs reviewed content')
        c.doc.write_text(c.doc.read_text().replace('没有可运行的测试。', '已核对测试目录及断言范围。'))
        c.cli(*args, '--section', 'tests', '--applicable')
        sections = artifacts.read_json(c.mp)['modules'][1]['review']['sections']
        self.assertEqual(sections['tests']['status'], 'confirmed')
        self.assertNotIn('reason', sections['tests'])
        self.assertEqual(sections['collaboration']['status'], 'not_applicable')
        c.cli('draft.py', '--promote', '--delivery', 'sampled')
        c.cli('verify.py', '--delivery', 'sampled')

    def test_changing_section_options_is_explicit_and_atomic(self):
        c = self.c
        c.preview()
        args = ('review.py', 'confirm-section', '--module', 'src', '--section', 'tests')
        c.confirm('tests', claims=['run-success'])
        before = c.mp.read_bytes()
        c.confirm('tests', claims=['run-success'])
        for flags, error in ((('--section', 'collaboration', '--clear-claims'), 'one section'),
                             (('--section', 'collaboration', '--applicable'), 'one section'),
                             (('--not-applicable', '无测试'), '--clear-claims'),
                             (('--clear-claims', '--claim', 'absent'), 'verified local confirmed claims')):
            with self.subTest(flags=flags):
                c.cli(*args, *flags, failure=error)
                self.assertEqual(c.mp.read_bytes(), before)
        c.cli(*args, '--clear-claims', '--not-applicable', '无测试')
        before = c.mp.read_bytes()
        c.confirm('tests', claims=['run-success'], failure='--applicable')
        self.assertEqual(c.mp.read_bytes(), before)
        c.cli(*args, '--applicable', '--claim', 'run-success')
        c.cli(*args, '--clear-claims')
        self.assertEqual(artifacts.read_json(c.mp)['modules'][1]['review']['sections']['tests']['claims'], [])

    def test_citation_checks_include_headings_and_table_headers_but_exclude_inline_examples(self):
        c = self.c
        text = c.preview()
        statement = 'run 对合法输入返回输入加一。'
        example = '[src/service.py:L1-L3]'
        for value in ('### ' + example, '| 说明 | ' + example + ' |\n| --- | --- |\n| 输入 | 加一 |'):
            with self.subTest(value=value):
                c.doc.write_text(text.replace(statement, value + '\n\n' + statement))
                before = c.ep.read_bytes()
                c.cli('evidence.py', 'capture', '--map', str(c.mp), '--confirm-claim', 'run-success',
                      failure='requires a clickable target')
                self.assertEqual(c.ep.read_bytes(), before)
                captured = evidence.capture(c.root, artifacts.read_json(c.ep), c.reports,
                                            mapping=artifacts.read_json(c.mp), confirm=['run-success'])
                artifacts.write_json(c.ep, captured)
                c.cli('modules.py', 'check', '--map', str(c.mp), failure='requires a clickable target')
                c.rejected('requires a clickable target')
        c.doc.write_text(text.replace(statement, statement + ' 格式示例 `' + example + '`。'))
        c.accept_claim()
        c.cli('modules.py', 'check', '--map', str(c.mp))
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_removing_last_pending_link_does_not_change_definition_proof(self):
        c = self.c
        text = c.preview()
        body = 'src/service.py 负责参数检查和结果计算。'
        section = text.replace(body, body + '\n\n[p]: <../../AGENTS.md?view=full#entry> "上级"')
        pending = '\n<!-- agentsmd:pending -->\n[上级][p]\n<!-- agentsmd:endpending -->\n'
        c.doc.write_text(section + pending)
        c.confirm('responsibility')
        before = artifacts.read_json(c.mp)['modules'][1]['review']['sections']
        c.doc.write_text(section)
        c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
        c.cli('draft.py', '--promote')
        self.assertEqual(before, artifacts.read_json(c.root / '.agentsmd/modules.json')['modules'][1]['review']['sections'])
        final = c.final.read_text()
        self.assertIn('[p]: <AGENTS.md?view=full#entry> "上级"', final)
        for suffix in ('', pending, ''):
            c.final.write_text(final + suffix)
            c.cli('verify.py', *fixtures.FLAGS)
        c.final.write_text(final.replace('#entry', '#changed'))
        c.cli('verify.py', *fixtures.FLAGS, failure='section responsibility: review stale')

    def test_unused_claim_definition_survives_promotion_and_next_preview(self):
        c = self.c
        text = c.preview()
        end = '<!-- agentsmd:endclaim -->'
        c.doc.write_text(text.replace(end, '\n[p]: ../../AGENTS.md\n' + end) + '\n[unused]: untouched.md\n')
        c.accept_claim()
        before = artifacts.read_json(c.ep)['claims'][0]['review_hash']
        c.doc.write_text(c.doc.read_text() + '\n[导航][p]\n')
        c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
        c.doc.write_text(c.doc.read_text().replace('[导航][p]', ''))
        c.cli('draft.py', '--promote')
        self.assertIn('[p]: AGENTS.md', c.final.read_text())
        self.assertIn('[unused]: untouched.md', c.final.read_text())
        c.cli('verify.py', *fixtures.FLAGS)
        directory = c.directory / 'next'
        c.cli('draft.py', '--new-preview', '--out-dir', '.agentsmd/drafts/next')
        self.assertIn('[p]: ../../../AGENTS.md', (directory / c.final.name).read_text())
        c.cli('evidence.py', 'capture', '--map', str(directory / 'modules.draft.json'))
        self.assertEqual(artifacts.read_json(directory / 'evidence.draft.json')['claims'][0]['review_hash'], before)
        c.cli('verify.py', '--modules', str(directory / 'modules.draft.json'), *fixtures.FLAGS)

    def test_internal_symlink_targets_match_relocation_and_external_links_are_rejected(self):
        c = self.c
        text = c.preview()
        folder = c.root / '.links'
        folder.mkdir()
        alias = folder / 'latest.md'
        alias.symlink_to('../AGENTS.md')
        body = 'src/service.py 负责参数检查和结果计算。'
        c.doc.write_text(text.replace(body, body + ' [导览](../../.links/latest.md?mode=full#intro) [说明][p]' +
                                      '\n\n[p]: ../../.links/latest.md#more'))
        c.confirm('responsibility')
        c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
        alias.unlink()
        alias.symlink_to('../' + c.final.name)
        c.rejected('section responsibility: review stale')
        alias.unlink()
        alias.symlink_to('../../outside.md')
        c.confirm('responsibility', failure='link outside project')
        c.rejected('link outside project')
        alias.unlink()
        alias.symlink_to('../AGENTS.md')
        c.cli('draft.py', '--promote')
        self.assertIn('[导览](AGENTS.md?mode=full#intro)', c.final.read_text())
        self.assertIn('[p]: AGENTS.md#more', c.final.read_text())
        c.cli('verify.py', *fixtures.FLAGS)

    def test_not_applicable_is_explicit_bound_and_does_not_replace_authored_content(self):
        c = self.c
        c.sampled_scaffold()
        c.fill(c.doc, 'tests', '纯声明模块没有可运行测试。')
        cmd = ('review.py', 'confirm-section', '--module', 'src', '--section', 'tests', '--not-applicable')
        c.cli(*cmd, '   ', failure='needs a reason')
        c.cli(*cmd, '纯声明模块')
        c.assert_sampled_rejected('sampled guide needs reviewed content')
        mapping = artifacts.read_json(c.mp)
        mapping['modules'][1]['review']['sections']['tests']['status'] = 'confirmed'
        artifacts.write_json(c.mp, mapping)
        c.assert_sampled_rejected('section tests: review stale')

    def test_complete_sections_ignore_pending_and_bind_external_link_definitions(self):
        c = self.c
        text = c.preview()
        body = 'src/service.py 负责参数检查和结果计算。'
        extra = '\n<!-- agentsmd:pending -->\n- 是否重试？\n<!-- agentsmd:endpending -->\n'
        c.doc.write_text(text.replace(body, '') + extra)
        c.rejected('missing or empty: responsibility')
        c.confirm('responsibility', failure='missing or empty')
        c.doc.write_text(text.replace(body, body + ' [上级][p]') + extra + '\n[p]: AGENTS.md\n')
        c.confirm('responsibility')
        before = artifacts.read_json(c.mp)['modules'][1]['review']['sections']
        c.doc.write_text(c.doc.read_text().replace('是否重试？', '是否回滚？'))
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)
        self.assertEqual(before, artifacts.read_json(c.root / '.agentsmd/modules.json')['modules'][1]['review']['sections'])
        c.final.write_text(c.final.read_text().replace('[p]: AGENTS.md', '[p]: AGENTS.md#other'))
        c.cli('verify.py', *fixtures.FLAGS, failure='section responsibility: review stale')

    def test_version_two_rebuild_cannot_reuse_decisions_or_claims(self):
        c = self.c
        c.mapping['guide_format'] = 'strict-v2'
        c.helper.save(c.case, c.reports, c.mapping, c.ledger)
        before = c.before()
        c.cli('draft.py')
        mapping = artifacts.read_json(c.mp)
        self.assertEqual(mapping['guide_format'], 'strict-v3')
        for module in mapping['modules']:
            self.assertTrue(all(r == {'status': 'pending'} for r in module['review']['sections'].values()))
        self.assertNotIn('review_hash', artifacts.read_json(c.ep)['claims'][0])
        self.assertEqual(c.before(), before)

    def test_source_snapshot_refresh_does_not_refresh_sections(self):
        c = self.c
        c.preview()
        mapping = artifacts.read_json(c.mp)
        doc = c.root / 'src/service.py'
        doc.write_text(doc.read_text() + '\n# reviewed change\n')
        refreshed = c.case.reports()
        from reviewstate import record
        updated = record(c.root, mapping, refreshed, ['src'])
        errors, _ = modules.check(c.root, updated, refreshed)
        self.assertIn('section responsibility: review stale', ' '.join(errors))
        self.assertIn('stale file_hash', ' '.join(errors))

    def test_relocated_text_is_checked_before_transaction(self):
        c = self.c
        c.preview()
        mapping, ledger = artifacts.read_json(c.mp), artifacts.read_json(c.ep)
        before = c.before()
        original = promotion.relocate_links
        def alter(*args):
            return original(*args).replace('src/service.py 负责参数检查和结果计算。', '替换后的内容。')
        with patch.object(promotion, 'relocate_links', side_effect=alter):
            with self.assertRaisesRegex(ValueError, 'section responsibility: review stale'):
                promotion.promote(c.root, mapping, ledger, c.reports)
        self.assertEqual(c.before(), before)

    def test_navigation_whitespace_preserves_identity_across_scope_refresh(self):
        c = self.c
        c.preview()
        mapping = artifacts.read_json(c.mp)

        def refresh(scope):
            mapping['delivery']['mode'] = mapping['modules'][1]['review']['scope'] = scope
            artifacts.write_json(c.mp, mapping)
            c.cli('draft.py', '--map', str(c.mp))

        refresh('sampled')
        compact = c.doc.read_text().replace(fixtures.NAV_START, '<!--agentsmd:draft-navigation-->').replace(
            fixtures.NAV_END, '<!--  agentsmd:enddraft-navigation\t-->')
        c.doc.write_text(compact)
        c.cli('verify.py', '--modules', str(c.mp), '--delivery', 'sampled')
        refresh('complete')
        self.assertEqual(c.doc.read_text().count('审阅状态：'), 1)
        self.assertNotIn('抽样审阅', c.doc.read_text())
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)
        self.assertEqual(c.final.read_text().count('审阅状态：'), 1)

    def test_mixed_navigation_markers_cannot_duplicate_or_split_a_table(self):
        c = self.c
        original = c.preview()
        extra = '<!--agentsmd:draft-navigation-->\n旧导航\n<!--agentsmd:enddraft-navigation-->'
        duplicate = original + '\n' + extra
        c.doc.write_text(duplicate)
        c.rejected('duplicate managed draft-navigation')
        c.cli('draft.py', '--map', str(c.mp), failure='duplicate managed draft-navigation')
        self.assertEqual(c.doc.read_text(), duplicate)
        with self.assertRaisesRegex(ValueError, 'marker inside Markdown table'):
            ReviewDocument('<!--agentsmd:draft-navigation-->\n\nA | B\n---|---\nx | <!--agentsmd:enddraft-navigation-->')

    def test_numbered_links_use_planned_guide_lines_before_publication(self):
        c = self.c
        root = c.root / 'AGENTS.md'
        extra = '\n旧说明\n' * 20
        root.write_text(root.read_text() + extra)
        before = c.before()
        text = c.preview()
        new_root = c.directory / 'AGENTS.md'
        new_root.write_text(new_root.read_text().replace(extra, ''))
        last = len(root.read_bytes().splitlines())
        self.assertGreater(last, len(new_root.read_bytes().splitlines()))
        c.doc.write_text(text + f'\n[AGENTS.md:L{last}](../../AGENTS.md#L{last})\n')
        c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
        c.cli('draft.py', '--promote', failure='超出有效范围')
        self.assertEqual(c.before(), before)
        c.doc.write_text(text + '\n[AGENTS.md:L1](../../AGENTS.md#L1)\n')
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_evidence_checks_proposed_bytes_including_crlf_and_artifacts(self):
        c = self.c
        c.preview()
        # Establish a baseline with generated navigation and unchanged guide bytes.
        c.cli('draft.py', '--promote')
        before = c.before()
        directory = c.directory / 'next'
        c.cli('draft.py', '--new-preview', '--out-dir', '.agentsmd/drafts/next')
        c.mp, c.ep = directory / 'modules.draft.json', directory / 'evidence.draft.json'
        doc, root = directory / c.final.name, directory / 'AGENTS.md'
        original = doc.read_text()
        new_root = root.read_bytes()
        for path in ('.agentsmd/modules.json', '.agentsmd/evidence.json', 'AGENTS.md'):
            with self.subTest(path=path):
                ledger = artifacts.read_json(c.ep)
                claim, = ledger['claims']
                claim['evidence'] = [claim['evidence'][0], dict(path=path, line=1, role='configuration')]
                artifacts.write_json(c.ep, ledger)
                doc.write_text(original.replace('run 对合法输入返回输入加一。',
                                                f'对输入加一。 [{path}:L1](../../../{path}#L1)'))
                c.accept_claim()
                c.confirm('responsibility', claims=['run-success'])
                if path == 'AGENTS.md':
                    root.write_bytes(new_root.replace(b'\n', b'\r\n'))
                c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
                c.cli('draft.py', '--map', str(c.mp), '--promote', failure='stale file_hash: ' + path)
                self.assertEqual(c.before(), before)
                root.write_bytes(new_root)
        # With the original LF bytes restored the guide is a valid reference.
        c.cli('draft.py', '--map', str(c.mp), '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_numbered_links_can_target_a_new_in_memory_guide(self):
        import verify
        c = self.c
        new = 'AGENTS.new.md'
        self.assertFalse((c.root / new).exists())
        texts = {'AGENTS.md': f'[{new}:L2]({new}#L2)', new: b'first\r\nsecond\r\n'}
        errors, _, _ = verify.validate(c.root, {}, list(texts), texts=texts, check_sections=False)
        self.assertEqual(errors, [])

    def test_batch_paths_follow_filesystem_identity_for_case_and_unicode(self):
        import draft
        root = self.c.root
        for name, alias in (('AGENTS.md', 'agents.md'), ('AGENTS.é.md', 'AGENTS.e\u0301.md')):
            with self.subTest(alias=alias):
                path, other = root / name, root / alias
                path.write_bytes(b'old')
                if not other.exists():
                    other.write_bytes(b'distinct')
                shared = path.samefile(other)
                self.assertEqual(artifacts.project_bytes(root, other, {name: b'new'}),
                                 b'new' if shared else b'distinct')
                link = draft.relocate_links(root, f'[guide]({alias})', 'a.md', 'b.md', {name: 'AGENTS.final.md'})
                from urllib.parse import unquote
                self.assertEqual(unquote(link), '[guide](AGENTS.final.md)' if shared else f'[guide]({alias})')

    def test_alias_line_and_hash_checks_precede_publication(self):
        c = self.c
        root = c.root / 'AGENTS.md'
        if not (c.root / 'agents.md').exists():
            self.skipTest('case-sensitive filesystem')
        extra = '\n旧说明\n' * 20
        root.write_text(root.read_text() + extra)
        before = c.before()
        text = c.preview()
        new_root = c.directory / 'AGENTS.md'
        new_root.write_text(new_root.read_text().replace(extra, ''))
        last = len(root.read_bytes().splitlines())
        self.assertGreater(last, len(new_root.read_bytes().splitlines()))
        c.doc.write_text(text + f'\n[agents.md:L{last}](../../agents.md#L{last})\n')
        c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
        c.cli('draft.py', '--promote', failure='超出有效范围')
        self.assertEqual(c.before(), before)
        ledger = artifacts.read_json(c.ep)
        ledger['claims'][0]['evidence'].append(dict(path='agents.md', line=1, role='configuration'))
        artifacts.write_json(c.ep, ledger)
        body = 'run 对合法输入返回输入加一。'
        c.doc.write_text(text.replace(body, body + ' [agents.md:L1](../../agents.md#L1)'))
        c.accept_claim()
        c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
        c.cli('draft.py', '--promote', failure='stale file_hash: agents.md')
        self.assertEqual(c.before(), before)

    def test_preview_alias_relocates_to_reviewed_final_document(self):
        c = self.c
        text = c.preview()
        if not (c.directory / 'agents.md').exists():
            self.skipTest('case-sensitive filesystem')
        body = 'src/service.py 负责参数检查和结果计算。'
        c.doc.write_text(text.replace(body, body + ' 参见 [总览](agents.md#overview)。'))
        c.confirm('responsibility')
        c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
        c.cli('draft.py', '--promote')
        self.assertIn('[总览](AGENTS.md#overview)', c.final.read_text())
        c.cli('verify.py', *fixtures.FLAGS)

    def test_claim_marker_spacing_cannot_hide_unregistered_or_invalid_claims(self):
        c = self.c
        text = c.preview()
        ledger = c.ep.read_bytes()
        for cid, error in (('extra', 'claim extra missing from ledger'), ('bad/id', 'invalid claim marker'),
                           ('run-success', 'duplicate/nested claim block')):
            with self.subTest(cid=cid):
                c.doc.write_text(text + f'\n<!-- agentsmd: claim {cid} -->\n附加说明。\n<!-- agentsmd:\tendclaim -->\n')
                c.cli('evidence.py', 'capture', '--map', str(c.mp), failure=error)
                self.assertEqual(c.ep.read_bytes(), ledger)
                c.rejected(error)
        c.doc.write_text(text.replace('agentsmd:claim ', 'agentsmd:\tclaim ').replace(
            'agentsmd:endclaim', 'agentsmd: endclaim') + '\n```\n<!-- agentsmd: claim example -->\n```\n')
        c.cli('evidence.py', 'capture', '--map', str(c.mp))
        c.accept_claim()
        c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)
        self.assertEqual(set(evidence.blocks(c.root, c.final.name)), {'run-success'})

    def test_external_reference_rebinding_invalidates_claim_and_section(self):
        c = self.c
        text = c.preview()
        claim, section = 'run 对合法输入返回输入加一。', 'src/service.py 负责参数检查和结果计算。'
        text = text.replace(claim, claim + ' 参阅 [部署] 与 [回滚]。')
        text = text.replace(section, section + ' 参阅 [说明][部署] 与 [说明][回滚]。')
        c.doc.write_text(text + '\n[部署]: ../../AGENTS.md#ops\n')
        c.accept_claim()
        c.confirm('responsibility')
        c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
        c.doc.write_text(text + '\n[回滚]: ../../AGENTS.md#ops\n')
        c.rejected('stale claim confirmation')
        c.accept_claim()
        c.rejected('section responsibility: review stale')
        c.confirm('responsibility')
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_reference_offsets_survive_relocated_definitions_and_linked_images(self):
        c = self.c
        body = 'src/service.py 负责参数检查和结果计算。'
        refs = ('\n\n[ops]: ../../AGENTS.md#ops\n\n'
                '[总览](../../AGENTS.md) [![图](../../AGENTS.md)][ops] ![示例][ops] [操作][ops]')
        c.doc.write_text(c.preview().replace(body, body + refs))
        c.confirm('responsibility')
        c.cli('draft.py', '--promote')
        self.assertIn('[![图](AGENTS.md)][ops]', c.final.read_text())
        c.cli('verify.py', *fixtures.FLAGS)

    def test_root_commands_are_bound_to_test_execution(self):
        c = self.c
        c.preview()
        root = c.directory / 'AGENTS.md'
        args = ('teststate.py', '--map', str(c.mp), '--module', '.', '--', sys.executable, '-c')
        c.cli(*args, 'from src.service import run; assert run(1) == 2')
        root.write_text(root.read_text().replace('本样例测试未运行。', '本次验证通过。'))
        c.confirm('commands', module='.')
        c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
        c.cli(*args, 'from src.service import run; raise SystemExit(run(1) != 3)', failure='Test result recorded')
        self.assertEqual(artifacts.read_json(c.mp)['modules'][0]['review']['test']['status'], 'failed')
        c.rejected('section commands: review stale')
        root.write_text(root.read_text().replace('本次验证通过。', '本次验证失败。'))
        c.confirm('commands', module='.')
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)

    def test_link_relocation_preserves_raw_query_and_fragment_in_both_directions(self):
        c = self.c
        text = c.preview()
        suffix = r'?view=a\)b&amp;filter=x\|y#part\)one'
        fragment = r'#foo\)bar'
        body = 'src/service.py 负责参数检查和结果计算。'
        text = text.replace(body, body + f' [详细说明](../../AGENTS.md{fragment} "说明")')
        text = text.replace(fixtures.FEATURE_DESCRIPTION, fixtures.FEATURE_DESCRIPTION + f' [导航](../../AGENTS.md{suffix})')
        text = text.replace('<!-- agentsmd:endclaim -->',
                            f'\n[参见][p]\n\n[p]: ../../AGENTS.md{suffix} "标题"\n<!-- agentsmd:endclaim -->')
        c.doc.write_text(text)
        c.accept_claim()
        c.confirm('responsibility', 'behavior')
        c.cli('verify.py', '--modules', str(c.mp), *fixtures.FLAGS)
        c.cli('draft.py', '--promote')
        c.cli('verify.py', *fixtures.FLAGS)
        c.cli('draft.py', '--new-preview', '--out-dir', '.agentsmd/drafts/next')
        for path, prefix in ((c.final, ''), (c.directory / 'next' / c.final.name, '../../../')):
            renamed = path.read_text()
            self.assertIn(f'[详细说明]({prefix}AGENTS.md{fragment} "说明")', renamed)
            self.assertIn(f'[导航]({prefix}AGENTS.md{suffix})', renamed)
            self.assertIn(f'[p]: {prefix}AGENTS.md{suffix} "标题"', renamed)
        next_map = str(c.directory / 'next' / 'modules.draft.json')
        c.cli('evidence.py', 'capture', '--map', next_map)
        c.cli('verify.py', '--modules', next_map, *fixtures.FLAGS)

    def test_path_boundary_handles_encoded_delimiters_and_entities(self):
        import draft
        for suffix in (r'\#a\)b', r'&#35;a\)b', r'&quest;q=a\)b#c', r'?#', r'?x=&#41;#a\)b'):
            with self.subTest(suffix=suffix):
                source = f'[导览](AGENTS&#46;md{suffix})'
                result = draft.relocate_links(self.c.root, source, 'AGENTS.md', 'docs/AGENTS.md')
                self.assertEqual(result, f'[导览](../AGENTS.md{suffix})')
