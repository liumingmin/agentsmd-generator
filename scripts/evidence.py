#!/usr/bin/env python3
"""Bind important Markdown claims to versioned source ranges and symbol identities."""
import argparse
from bisect import bisect_left
import copy
from dataclasses import dataclass
import re
from pathlib import Path
from artifacts import read_json, write_json, safe_path, file_map, load_reports, ledger_path as paired_ledger
from scanpolicy import digest
from citations import validate_visible_citations
from completeness import capability_claims, unfinished
from feature_entries import CapabilityNames, document_prose
from markdownlinks import Link, TableRow, active_mask, normalize_newlines, visible_status, visible_text
from modules import is_source

CLAIM_OPEN = re.compile(r'<!--\s*agentsmd:claim\s+')
CLAIM_MARKER = re.compile(CLAIM_OPEN.pattern + r'([A-Za-z0-9_.:-]+)\s*-->')
BLOCK = re.compile(CLAIM_MARKER.pattern + r'(.*?)<!--\s*agentsmd:endclaim\s*-->', re.S)
ROLES = {'entrypoint', 'implementation', 'caller', 'callee', 'configuration', 'interface', 'test'}
KINDS = {'behavior', 'flow', 'configuration', 'interface', 'test'}
# Caller and configuration references establish context, not the behavior of the entrypoint.
ENTRYPOINT_ROLES = {'entrypoint', 'implementation', 'callee', 'interface', 'test'}


def confirmed_ids(ledger):
    return {claim['id'] for claim in ledger['claims'] if claim['status'] == 'confirmed'}


def capability_names(mapping):
    return {module['id']: CapabilityNames(caps) for module in mapping['modules']
            if (caps := module.get('review', {}).get('capabilities'))}


def blocks(root, document):
    return parse_blocks(safe_path(root, document).read_text(encoding='utf-8'), document)


def parse_blocks(text, document, *, markers=None):
    # Locate markers outside examples, then capture the original block. Code
    # cannot prove a claim, but editing it must invalidate the statement hash.
    text = normalize_newlines(text)
    if markers is None:
        markers = active_mask(text, keep_comments=True)
    found = {}
    for match in BLOCK.finditer(markers):
        cid = match[1]
        if cid in found or CLAIM_OPEN.search(match[2]):
            raise ValueError(f'{document}: duplicate/nested claim block {cid}')
        statement = text[match.start(2):match.end(2)].strip('\n')
        found[cid] = statement if statement.strip() else ''
    if (len(found) != len(CLAIM_OPEN.findall(markers)) or
            len(found) != len(re.findall(r'<!--\s*agentsmd:endclaim\s*-->', markers))):
        raise ValueError(f'{document}: unbalanced claim markers')
    return found


def claim_views(text, names=None):
    """Slice the document's rendered content, retaining outer HTML and definition context."""
    return visible_claims(document_prose(text, names))


@dataclass(frozen=True)
class ClaimView:
    links: list[Link]
    prose: str
    tables: dict[int, TableRow]
    declarations: list[tuple[int, str]]


def visible_claims(document):
    """Preserve the original three-value views for standalone script callers."""
    return {cid: (view.links, view.prose, view.tables) for cid, view in claim_sections(document).items()}


def claim_sections(document):
    links, prose = document.links, document.named
    starts = [link.start for link in links]
    rows = sorted(document.tables)
    views = {}
    for match in BLOCK.finditer(document.active):
        start, end = match.span(2)
        local = links[bisect_left(starts, start):bisect_left(starts, end)]
        tables = {pos - start: document.tables[pos] for pos in rows[bisect_left(rows, start):bisect_left(rows, end)]}
        views[match[1]] = ClaimView([link for link in local if link.end <= end], prose[start:end], tables,
                                    document.declarations_in(start, end))
    return views


def resolve_ref(root, ref, files):
    path = ref['path']
    raw = safe_path(root, path).read_bytes()
    lines = raw.splitlines(keepends=True)
    start, end = ref['line'], ref.get('end_line', ref['line'])
    if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(lines):
        raise ValueError(f'{path}: invalid evidence range {start}..{end}')
    result = {'file_hash': digest(raw), 'snippet_hash': digest(b''.join(lines[start - 1:end]))}
    if files.get(path, {}).get('content_hash') and files[path]['content_hash'] != digest(raw):
        raise ValueError(f'{path}: index stale; reanalyze before capture/check')
    if ref.get('symbol_id'):
        hits = [s for s in files.get(path, {}).get('symbols') or [] if s.get('id') == ref['symbol_id']]
        if len(hits) != 1:
            raise ValueError(f"{path}: unknown/ambiguous symbol {ref['symbol_id']}")
        symbol = hits[0]
        if not symbol['line'] <= start <= end <= symbol['end_line']:
            raise ValueError(f'{path}: evidence range is outside symbol')
        if not symbol.get('content_hash'):
            raise ValueError(f'{path}: symbol has no syntax fingerprint; use a source range')
        result['symbol_hash'] = symbol['content_hash']
    return result


def capture(root, ledger, reports):
    from schemas import ledger_errors, require
    require(ledger_errors(ledger, draft=True))
    captured = copy.deepcopy(ledger)
    files = file_map(reports)
    cache = {}
    for claim in captured.get('claims', []):
        document = claim['document']
        if document not in cache: cache[document] = blocks(root, document)
        if claim['id'] not in cache[document]:
            raise ValueError(f"{document}: missing claim block {claim['id']}")
        claim['statement'] = cache[document][claim['id']]
        claim['statement_hash'] = digest(claim['statement'])
        for ref in claim.get('evidence', []):
            ref.update(resolve_ref(root, ref, files))
    captured['schema_version'] = 1
    captured['root'] = str(Path(root).resolve())
    return captured


def capability_evidence_errors(module, by_claim, *, complete):
    """Check confirmed references in both deliveries. Only complete reviews require coverage."""
    mid, review = module['id'], module.get('review', {})
    errors, linked_paths = [], set()
    for cap in review.get('capabilities', []):
        cap_id, aspects = cap['id'], cap.get('aspects', {})
        if complete:
            for aspect, item in aspects.items():
                if item.get('status') == 'covered':
                    for cid in item.get('claims', []):
                        if by_claim.get(cid, {}).get('aspect') != aspect:
                            errors.append(f'{mid}/{cap_id}: {cid} does not prove aspect {aspect}')
            executable = any(by_claim.get(cid, {}).get('kind') in ('behavior', 'flow', 'test')
                             for cid in cap.get('claims', []))
            if executable and aspects.get('success', {}).get('status') != 'covered':
                errors.append(f'{mid}/{cap_id}: executable capability requires a covered success result')
        for cid in sorted(capability_claims(cap)):
            claim = by_claim.get(cid, {})
            if not complete and claim.get('status') != 'confirmed':
                continue
            if claim.get('module') != mid or claim.get('capability') != cap_id or claim.get('status') != 'confirmed':
                errors.append(f'{mid}/{cap_id}: missing/unconfirmed capability claim {cid}')
            elif complete:
                linked_paths.update(ref['path'] for ref in claim['evidence'] if ref['role'] in ENTRYPOINT_ROLES)
            if claim.get('aspect') == 'configuration' and claim.get('kind') != 'configuration':
                errors.append(f'{cid}: configuration aspect needs configuration source and implementation evidence')
    if complete:
        supporting = review.get('supporting_entrypoints', {})
        for path in sorted(set(review.get('entrypoint', [])) - linked_paths - supporting.keys()):
            errors.append(f'{mid}: entrypoint {path} needs confirmed capability evidence or a supporting_entrypoints reason')
    return errors


def check(root, ledger, mapping, reports, require_modules=False):
    from schemas import mapping_errors, ledger_errors
    errors, warnings, cache = mapping_errors(mapping) + ledger_errors(ledger), [], {}
    if errors: return errors, warnings
    root = Path(root).resolve()
    if Path(ledger.get('root', '')).resolve() != root:
        errors.append('evidence ledger root mismatch')
    modules = {m['id']: m for m in mapping['modules']}
    files = file_map(reports)
    # Cross-module callers, tests and other supporting sources follow their own
    # module's reading record. A frozen hash also exists for excluded files.
    owners, names = {}, capability_names(mapping)
    for owner in mapping['modules']:
        review = owner.get('review', {})
        read = set(review.get('reviewed_files', [])) - {e['path'] for e in review.get('exclusions', [])}
        for path in owner.get('files', []):
            owners.setdefault(path, []).append((owner['id'], path in read))
    delivery = require_modules or mapping.get('delivery', {}).get('mode') in ('complete', 'sampled')
    from strict_features import needs_features, strict_map
    strict_format = strict_map(mapping)
    bindings = {}
    if strict_format:
        for m in modules.values():
            for cap in m.get('review', {}).get('capabilities', []):
                for aspect, item in cap.get('aspects', {}).items():
                    if item.get('status') == 'covered':
                        for cid in item.get('claims', []):
                            bindings.setdefault(cid, set()).add((m['id'], cap['id'], aspect))
    documents, statuses, views = {}, {}, {}
    module_names = {m['document']: names.get(m['id']) for m in mapping['modules']}
    def document_blocks(document):
        if document not in cache:
            text = safe_path(root, document).read_text(encoding='utf-8')
            view = documents[document] = document_prose(text, module_names.get(document))
            cache[document] = parse_blocks(text, document, markers=view.active)
            views[document] = claim_sections(view)
        return cache[document]
    seen, covered, claim_documents = set(), set(), {}
    for claim in ledger.get('claims', []):
        cid = claim.get('id', '')
        if not re.fullmatch(r'[A-Za-z0-9_.:-]+', cid) or cid in seen:
            errors.append(f'{cid}: invalid/duplicate claim id')
        seen.add(cid)
        claim_documents[cid] = claim.get('document')
        module = modules.get(claim.get('module'))
        if not module or claim.get('document') != module['document']:
            errors.append(f'{cid}: module/document mismatch')
        kind, status = claim.get('kind'), claim.get('status')
        if kind not in KINDS or status not in ('confirmed', 'inferred', 'unknown'):
            errors.append(f'{cid}: invalid kind/status')
        if status in ('inferred', 'unknown') and not claim.get('reason'):
            errors.append(f'{cid}: inference/uncertainty needs a reason')
        try:
            document = claim['document']
            statement = document_blocks(document).get(cid)
            if statement and status == 'confirmed':
                errors.extend(f'{cid}: {message}' for message in unfinished(statement))
            if statement:
                section = views[document][cid]
                errors.extend(f'{cid}: {error}' for error in validate_visible_citations(
                    root, document, section.links, section.prose, claim.get('evidence', []),
                    confirmed=status == 'confirmed', names=names.get(claim['module']), tables=section.tables,
                    declarations=section.declarations,
                    expected_capability=claim.get('capability')))
            if not statement or claim.get('statement') != statement or claim.get('statement_hash') != digest(statement):
                errors.append(f'{cid}: missing or changed Markdown claim; review then recapture')
            if status in ('inferred', 'unknown') and statement:
                if document not in statuses:
                    view = documents[document]
                    mask = visible_status(view.links, view.visible)
                    statuses[document] = {m[1]: visible_text(mask[m.start(2):m.end(2)])
                                          for m in BLOCK.finditer(view.active)}
                pattern = r'推断|推测|\binferred\b' if status == 'inferred' else r'待核实|未确认|\b(?:unknown|unconfirmed)\b'
                if not re.search(pattern, statuses[document].get(cid, ''), re.I):
                    errors.append(f'{cid}: {status} status must be visible in prose')
        except (OSError, ValueError, KeyError) as exc:
            errors.append(f'{cid}: {exc}')
        refs = claim.get('evidence', [])
        roles = {ref.get('role') for ref in refs}
        if not roles <= ROLES:
            errors.append(f'{cid}: invalid evidence role')
        required = {'behavior': {'implementation'}, 'flow': {'caller', 'callee'},
                    'configuration': {'configuration', 'implementation'},
                    'interface': {'interface'}, 'test': {'test'}}.get(kind, set())
        if status == 'confirmed' and not required <= roles:
            errors.append(f"{cid}: confirmed {kind} needs roles {', '.join(sorted(required))}")
        if status == 'confirmed' and module:
            if strict_format and (delivery or module.get('review', {}).get('scope') == 'complete'):
                expected = (module['id'], claim.get('capability'), claim.get('aspect'))
                if bindings.get(cid) != {expected}:
                    errors.append(f'{cid}: confirmed claim needs exactly one matching covered capability aspect')
            owned = set(module.get('files', []))
            primary_roles = {'behavior': {'implementation'}, 'flow': {'callee'}, 'interface': {'interface'}}.get(kind, set())
            # Declaration-only and test-only modules should not invent a runtime workflow.
            if kind == 'test' and owned and all(files.get(p, {}).get('is_test') for p in owned):
                primary_roles = {'test'}
            if primary_roles:
                if not any(r.get('path') in owned and r.get('role') in primary_roles for r in refs):
                    errors.append(f'{cid}: primary evidence must be owned by module')
                else:
                    covered.add(claim.get('module'))
        for ref in refs:
            path = ref['path']
            if status == 'confirmed' and is_source(path, files.get(path, {})):
                records = owners.get(path, [])
                strict = delivery or (module and module.get('review', {}).get('scope') == 'complete')
                issues = errors if strict else warnings
                if len(records) != 1 or path not in files:
                    issues.append(f'{cid}: confirmed source {path} needs one owner in the analysis scope')
                elif not records[0][1]:
                    issues.append(f'{cid}: confirmed source {path} must be in {records[0][0]} reviewed_files and not excluded')
            try:
                current = resolve_ref(root, ref, files)
                # Unrelated edits outside this range are allowed; whole-file hash is retained for audit.
                for key in ('snippet_hash', 'symbol_hash'):
                    if key in current and current[key] != ref.get(key):
                        errors.append(f"{cid}: stale {key}: {ref['path']}; review evidence")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                errors.append(f'{cid}: {exc}')
    by_claim = {c.get('id'): c for c in ledger.get('claims', [])}
    for module in modules.values():
        review = module.get('review', {})
        complete = require_modules or review.get('scope') == 'complete'
        if complete:
            from reviewstate import freshness
            errors.extend(freshness(root, module, files))
            from modules import check_capabilities
            if needs_features(module, strict=strict_format):
                errors.extend(check_capabilities(module['id'], review.get('capabilities', [])))
        if complete or (strict_format and delivery):
            errors.extend(capability_evidence_errors(module, by_claim, complete=complete))
        document = module['document']
        try:
            for cid in document_blocks(document):
                if claim_documents.get(cid) != document: errors.append(f'{document}: claim {cid} missing from ledger or duplicated across documents')
        except (OSError, ValueError) as exc:
            errors.append(str(exc))
        if module.get('files') and module['id'] not in covered:
            (errors if require_modules else warnings).append(f"{module['id']}: no confirmed primary behavior/interface/test claim")
    return list(dict.fromkeys(errors)), list(dict.fromkeys(warnings))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('command', choices=['capture', 'check'])
    ap.add_argument('--root', default='.')
    ap.add_argument('--ledger', help='default .agentsmd/evidence.json')
    ap.add_argument('--map', dest='mapping', help='default .agentsmd/modules.json')
    ap.add_argument('--draft', help='capture input; default existing ledger')
    ap.add_argument('--report', action='append')
    ap.add_argument('--require-modules', action='store_true')
    from diagnostics import add_arguments
    add_arguments(ap)
    args = ap.parse_args()
    root = Path(args.root).resolve()
    map_path = Path(args.mapping) if args.mapping else root / '.agentsmd/modules.json'
    try:
        reports = load_reports(root, args.report)
        mapping = read_json(map_path)
        from schemas import mapping_errors, require
        require(mapping_errors(mapping))
        ledger_path = paired_ledger(root, mapping, args.ledger)
        ledger = read_json(args.draft or ledger_path)
        if args.command == 'capture':
            ledger = capture(root, ledger, reports)
        errors, warnings = check(root, ledger, mapping, reports, args.require_modules)
        from diagnostics import render
        render(errors, warnings, mapping, ledger, args)
        if errors: raise SystemExit(1)
        if args.command == 'capture': write_json(ledger_path, ledger)
    except (OSError, ValueError, KeyError) as exc:
        from diagnostics import render
        render(getattr(exc, 'errors', [str(exc)]), [], options=args)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
