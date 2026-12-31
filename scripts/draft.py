#!/usr/bin/env python3
"""Generate navigation, measured statistics and explicitly unconfirmed claim drafts."""
import argparse
import copy
import json
import os
from pathlib import Path
import re
from urllib.parse import quote
from artifacts import load_reports, file_map, pin_map, require_current_analysis, safe_path, ledger_path as paired_ledger
from citations import citation
from markdownlinks import normalize_newlines, parse_document
from claimids import ASPECTS, aspect_ids, draft_capabilities
from reviewstate import complete_scope_error, navigation_content, test_prompt
from reviewblocks import ReviewDocument, required_keys
from guidepaths import GuideLinks, validate_targets, preview_directory, contained_path, guide_path
from schemas import mapping_errors, ledger_errors, require
from candidates import candidate_refs
from previewstate import PAIRED_LEDGER, generation_ledger, prepare, set_targets
from strict_features import FORMAT, ensure_table, needs_features

ASPECT_TITLES = {'input': '输入与校验', 'success': '成功结果与副作用',
                 'failure': '失败与边界分支', 'configuration': '配置来源与生效条件'}


def replace_managed(text, name, content):
    start, end = f'<!-- agentsmd:{name} -->', f'<!-- agentsmd:end{name} -->'
    span = parse_document(text).managed_span(name)
    newline = re.search(r'\r\n?|\n', text)
    eol = newline[0] if newline else '\n'
    block = (start + '\n' + content.strip() + '\n' + end).replace('\n', eol)
    if span is None:
        gap = '' if not text or text.endswith(eol * 2) else eol if text.endswith(eol) else eol * 2
        prefix, suffix = text + gap, eol
    else:
        prefix, suffix = text[:span[0]], text[span[1]:]
    updated = prefix + block + suffix
    # An unterminated example can consume an appended block. Verify its exact
    # position before the batch is allowed to touch any file.
    if parse_document(updated).managed_span(name) != (len(prefix), len(prefix) + len(block)):
        raise ValueError(f'cannot place managed {name} block; check for an unclosed code fence or HTML example')
    return updated


def relocate_links(root, text, source_doc, destination_doc, documents=None):
    from markdownlinks import rewrite
    resolver = GuideLinks(root, documents)
    destination = safe_path(root, destination_doc).parent

    def replace(target):
        resolved = resolver.resolve(source_doc, target)
        if resolved is None:
            return None
        path, _, _ = resolved
        relative = os.path.relpath(resolver.root / path, destination).replace(os.sep, '/')
        return quote(relative, safe='/')

    return rewrite(text, replace, path_only=True)


def generate(root, mapping, reports, ledger=None, write=False, out_dir=None, new_preview=False, inputs=None):
    require(mapping_errors(mapping))
    root = Path(root).resolve()
    from guidewrites import check_pending, read_bytes
    check_pending(root)
    dependencies = dict(inputs or {})
    if not write:
        out_dir = out_dir if out_dir is not None else mapping.get('preview', {}).get('directory', '.agentsmd/drafts')
        out_dir = Path(out_dir).as_posix()
        mapping, ledger, session_inputs = prepare(root, mapping, ledger, out_dir, new_preview)
        if any(path in dependencies and dependencies[path] != raw for path, raw in session_inputs.items()):
            raise ValueError('preview input changed before generation; rerun')
        dependencies.update(session_inputs)
    else:
        if 'preview' not in mapping and mapping.get('guide_format') == FORMAT:
            pin_map(root, mapping, dependencies, allow_missing=inputs is None)
        ledger = generation_ledger(root, mapping, ledger, dependencies)
    if Path(mapping['root']).resolve() != root: raise ValueError('module map root mismatch')
    ids = [m['id'] for m in mapping['modules']]
    if len(set(ids)) != len(ids): raise ValueError('duplicate module id')
    validate_targets(root, [m['document'] for m in mapping['modules']])
    if not write: preview_directory(root, out_dir)
    if write and mapping.get('delivery', {}).get('scope_confirmed') is not True:
        raise ValueError('confirm module boundaries before writing final guide paths')
    # Resolve a saved session first: a current draft may already contain edits even
    # though its final map still describes the previous version.
    rebuild = mapping.get('guide_format') != FORMAT
    if rebuild and write:
        raise ValueError(f'upgrading to {FORMAT} requires a preview; run draft.py without --write')
    output = copy.deepcopy(mapping)
    if rebuild:
        require_current_analysis(root, reports, 'guide regeneration')
        if mapping.get('scope') != reports[0].get('scope'):
            raise ValueError('module map scope is stale; reconcile source ownership before guide regeneration')
        ledger = None
    elif write and ledger is not None:
        require(ledger_errors(ledger, draft=True))
    original_docs = {m['id']: m['document'] for m in mapping['modules']}
    creating_preview = not write and 'preview' not in mapping
    if not write:
        set_targets(root, output, out_dir)
    elif 'preview' in output or any(Path(m['document']).parts[0] == '.agentsmd' for m in output['modules']):
        raise ValueError('preview map requires --promote; --write does not finalize preview paths')
    elif output['delivery'].get('mode') == 'complete':
        require([issue for module in output['modules'] if (issue := complete_scope_error(module))])
    validate_targets(root, [m['document'] for m in output['modules']])
    if not write:
        destination = preview_directory(root, out_dir)
        for name in ('modules.draft.json', 'evidence.draft.json'):
            contained_path(root, (destination / name).relative_to(root).as_posix())
    by_id = {m['id']: m for m in output['modules']}
    for module in output['modules']:
        neighbors = module.get('children', []) + ([module['parent']] if module.get('parent') else [])
        if any(mid not in by_id for mid in neighbors): raise ValueError(f'{module["id"]}: unknown parent/child')
    files = file_map(reports)
    claims = copy.deepcopy((ledger or {}).get('claims', []))
    # Existing evidence is carried forward; generation never promotes unknown claims.
    for claim in claims:
        if claim['module'] in by_id:
            claim['document'] = by_id[claim['module']]['document']
    known = {c['id']: c for c in claims}
    writes, originals, candidate_cache = {}, {}, {}
    for module in output['modules']:
        mid, document = module['id'], module['document']
        path = guide_path(root, document)
        originals[path] = None if creating_preview else read_bytes(path)
        old_doc = original_docs[mid]
        if write:
            if originals[path] is None:
                raise ValueError(f'{mid}: creating a guide requires a preview; run draft.py without --write')
            # Preserve all bytes outside the navigation block, including CRLF.
            text = originals[path].decode('utf-8')
        elif originals[path] is not None:
            text = normalize_newlines(originals[path].decode('utf-8'))
        elif not rebuild and safe_path(root, old_doc).is_file():
            text = relocate_links(root, safe_path(root, old_doc).read_text(encoding='utf-8'), old_doc, document)
        else:
            text = f'# {mid} 项目导览\n'
        review = module.setdefault('review', {})
        content = navigation_content(root, module, by_id, output['root_module'], files)
        try:
            # Never replace a malformed region containing a decision boundary.
            ReviewDocument(text)
            text = replace_managed(text, 'draft-navigation', content)
        except ValueError as exc:
            raise ValueError(f'{document}: {exc}') from exc
        if write:
            # Preflight every guide before committing the navigation-only batch.
            normalized = normalize_newlines(text)
            view = ReviewDocument(normalized)
            ensure_table(root, module, normalized, known, write=True)
            require(view.navigation_errors(module, content))
            writes[path] = text
            continue
        sections = {'purpose': ('项目定位', '根据项目入口说明用途与使用者。'),
                    'architecture': ('架构与数据流', '根据关键实现补充流程。'),
                    'commands': ('构建/运行/测试', '记录命令来源、前提及真实执行状态。'),
                    'responsibility': ('职责与目录', '根据归属实现说明职责与边界。'),
                    'behavior': ('功能点清单', '根据具体能力说明触发、处理和结果。'),
                    'collaboration': ('依赖与协作', '阅读双方调用位置后补充。'),
                    'tests': ('测试与验证', test_prompt(review.get('test', {})))}
        existing = ReviewDocument(text)
        records = review.setdefault('sections', {})
        for key in required_keys(module, output['root_module']):
            records.setdefault(key, {'status': 'pending'})
            if key in existing.contents:
                continue
            title, prompt = sections[key]
            text += f'\n## {title}\n\n<!-- agentsmd:content {key} -->\n'
            if key != 'behavior' or not needs_features(module):
                text += f'<!-- agentsmd:placeholder {key} -->\n{prompt}\n<!-- agentsmd:endplaceholder -->\n'
            text += '<!-- agentsmd:endcontent -->\n'
        text = ensure_table(root, module, text, known)
        authored = existing.claims
        for capability in draft_capabilities(module):
            aspects = capability.get('aspects', {})
            for aspect in ASPECTS:
                item = aspects.get(aspect, {})
                for cid in aspect_ids(mid, capability, aspect):
                    claim = known.get(cid)
                    if claim and (claim['module'] != mid or claim.get('capability') != capability['id'] or claim.get('aspect') != aspect):
                        raise ValueError(f'claim ownership mismatch: {cid}')
                    if not claim:
                        refs = copy.deepcopy(item['evidence'] if 'evidence' in item else candidate_refs(root, module, files, aspect, capability, candidate_cache))
                        claim = {'id': cid, 'module': mid, 'document': document,
                                 'capability': capability['id'], 'aspect': aspect,
                                 'kind': 'configuration' if aspect == 'configuration' else 'behavior',
                                 'status': 'unknown', 'reason': '自动草稿仅提供候选位置，尚未确认行为与证据的对应关系',
                                 'evidence': refs}
                        claims.append(claim)
                        known[cid] = claim
                    # Preserve any authored claim block verbatim, even when its hash is stale.
                    if cid in authored:
                        continue
                    # Allow an unfinished registry to be repaired in a preview.
                    title = capability.get('title') or capability['id']
                    body = f'待核实：{title}的{ASPECT_TITLES[aspect]}。以下仅为阅读候选，不表示已确认。'
                    if claim['evidence']:
                        body += '\n\n候选位置：' + '、'.join(citation(root, document, ref) for ref in claim['evidence'])
                    else:
                        body += '\n\n未找到该方面候选证据，需人工定位；这不表示该方面不适用。'
                    text += f'\n<!-- agentsmd:claim {cid} -->\n<!-- agentsmd:draft-claim -->\n{body}\n<!-- agentsmd:endclaim -->\n'
        rendered = ReviewDocument(text)
        if not set(required_keys(module, output['root_module'])) <= rendered.contents.keys():
            raise ValueError(f'{mid}: cannot place content blocks; check Markdown examples')
        writes[path] = text
    # Recheck all targets before the first write; reject concurrent user edits.
    validate_targets(root, [m['document'] for m in output['modules']])
    for path, original in originals.items():
        if (path.read_bytes() if path.exists() else None) != original:
            raise ValueError(f'guide changed during generation: {path}; rerun')
    from guidewrites import apply, json_bytes
    batch = {path.relative_to(root).as_posix(): text.encode('utf-8') for path, text in writes.items()}
    before = {path.relative_to(root).as_posix(): value for path, value in originals.items()}
    if not write:
        draft_ledger = {'schema_version': 2, **(ledger or {}), 'root': str(root), 'claims': claims}
        for name, value in [('modules.draft.json', output), ('evidence.draft.json', draft_ledger)]:
            relative = (destination / name).relative_to(root).as_posix()
            path = contained_path(root, relative)
            before[relative] = dependencies[path]
            batch[relative] = json_bytes(value)
    apply(root, batch, before, dependencies=dependencies)
    return output, claims


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--root', required=True)
    ap.add_argument('--map', dest='mapping')
    ap.add_argument('--ledger')
    ap.add_argument('--report', action='append')
    ap.add_argument('--out-dir', help='preview session directory; default from preview map or .agentsmd/drafts')
    ap.add_argument('--delivery', choices=['complete', 'sampled'],
                    help='promotion delivery mode (default complete); sampled requires an explicit partial-delivery request')
    action = ap.add_mutually_exclusive_group()
    action.add_argument('--write', action='store_true', help='update managed blocks at final module document paths')
    action.add_argument('--recover', action='store_true', help='roll back an interrupted guide batch; never overwrite conflicting user edits')
    action.add_argument('--promote', action='store_true', help='publish reviewed preview documents and their map/ledger to final targets')
    action.add_argument('--new-preview', action='store_true', help='create a new session from the final map in an empty --out-dir')
    args = ap.parse_args()
    if args.delivery and not args.promote:
        ap.error('--delivery applies only to --promote; draft generation does not change review scope')
    root = Path(args.root).resolve()
    try:
        if args.recover:
            from guidewrites import recover
            print('Guide batch recovered' if recover(root) else 'No pending guide batch')
            return
        default_map = '.agentsmd/drafts/modules.draft.json' if args.promote else '.agentsmd/modules.json'
        map_path = Path(args.mapping) if args.mapping else root / default_map
        inputs = {map_path: map_path.read_bytes()}
        mapping = json.loads(inputs[map_path])
        require(mapping_errors(mapping))
        if args.promote:
            from promotion import promote
            ledger_path = paired_ledger(root, mapping, args.ledger)
            if not ledger_path.exists():
                raise ValueError(f'required evidence ledger missing: {ledger_path}')
            inputs[ledger_path] = ledger_path.read_bytes()
            final, ledger = promote(root, mapping, json.loads(inputs[ledger_path]), load_reports(root, args.report), inputs,
                                    delivery=args.delivery or 'complete')
            print(f'Promoted {len(final["modules"])} guides and {len(ledger["claims"])} evidence records; review/test/claim statuses unchanged')
            return
        out_dir = args.out_dir or mapping.get('preview', {}).get('directory', '.agentsmd/drafts')
        ledger = Path(args.ledger) if args.ledger is not None else PAIRED_LEDGER
        generated, claims = generate(root, mapping, load_reports(root, args.report), ledger, args.write, out_dir, args.new_preview, inputs)
        if args.write:
            print(f'Updated navigation and statistics in {len(generated["modules"])} guides')
        else:
            print(f'{len(generated["modules"])} guide drafts, {len(claims)} evidence records; {FORMAT} in {out_dir}. '
                  'Review candidates, capture evidence with --confirm-claim and use review.py confirm-section.')
    except (OSError, ValueError, KeyError) as exc:
        ap.error(str(exc))


if __name__ == '__main__':
    main()
