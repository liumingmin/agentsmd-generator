#!/usr/bin/env python3
"""Bind important Markdown claims to versioned source ranges and symbol identities."""
import argparse
from bisect import bisect_left
import copy
from dataclasses import dataclass
import json
import re
import stat
from pathlib import Path
from artifacts import (CheckedFiles, capture_destination, check_ledger_owner, document_text, file_map,
                       ledger_path as paired_ledger, load_reports, pin_map, project_bytes, read_json, safe_path)
from scanpolicy import digest
from citations import validate_visible_citations
from claimids import ASPECTS, CLAIM_ID, aspect_ids, assignment_errors, capability_claims, draft_capabilities
from guidepaths import batch_paths
from markdownlinks import Link, TableRow, managed_region, normalize_newlines, parse_document, visible_text
from modules import is_source
from reviewblocks import ReviewDocument, claim_proof, final_targets

# Compatibility reader for legacy guides and standalone callers without a map.
CLAIM_OPEN = re.compile(r'<!--\s*agentsmd:\s*claim\s+')
CLAIM_MARKER = re.compile(CLAIM_OPEN.pattern + rf'({CLAIM_ID.pattern})\s*-->')
CLAIM_CLOSE = re.compile(r'<!--\s*agentsmd:\s*endclaim\s*-->')
BLOCK = re.compile(CLAIM_MARKER.pattern + r'(.*?)' + CLAIM_CLOSE.pattern, re.S)
ROLES = {'entrypoint', 'implementation', 'caller', 'callee', 'configuration', 'interface', 'test'}
KINDS = {'behavior', 'flow', 'configuration', 'interface', 'test'}
# Caller and configuration references establish context, not the behavior of the entrypoint.
ENTRYPOINT_ROLES = {'entrypoint', 'implementation', 'callee', 'interface', 'test'}


def confirmed_ids(ledger):
    return {claim['id'] for claim in ledger['claims'] if claim['status'] == 'confirmed'}


@dataclass(frozen=True)
class ClaimEligibility:
    """Result of checking one module's claims against one rendered document."""
    confirmed: frozenset[str]
    inferred: frozenset[str]
    unknown: frozenset[str]
    invalid: frozenset[str]

    @classmethod
    def classify(cls, ids, checked):
        def matching(status):
            return frozenset(cid for cid in ids if checked.get(cid) == status)
        return cls(matching('confirmed'), matching('inferred'), matching('unknown'),
                   frozenset(cid for cid in ids if cid not in checked))


def capability_names(mapping):
    from feature_entries import CapabilityNames
    return {module['id']: CapabilityNames(caps) for module in mapping['modules']
            if (caps := module.get('review', {}).get('capabilities'))}


def blocks(root, document):
    return parse_blocks(safe_path(root, document).read_text(encoding='utf-8'), document)


def parse_blocks(text, document, *, markers=None, tables=None):
    # Locate markers outside examples, then capture the original block. Code
    # cannot prove a claim, but editing it must invalidate the statement hash.
    text = normalize_newlines(text)
    if markers is None or (tables is None and 'draft-navigation' in markers):
        tables = {}
        parsed = parse_document(text, tables=tables)
        if markers is None:
            markers = parsed.with_markers(parsed.visible)
    if 'draft-navigation' in markers:
        # The aligned mask restores only real management comments, including
        # those inside a claim. Reject overlaps before capturing any statement.
        comments = re.finditer(r'<!--\s*agentsmd:.*?-->', markers, re.S)
        try:
            cells = ((pos + a, pos + b) for pos, row in tables.items() for a, b in row.cells)
            managed_region(((m.start(), m[0]) for m in comments), 'draft-navigation', table_cells=cells)
        except ValueError as exc:
            raise ValueError(f'{document}: {exc}') from exc
    found = {}
    for match in BLOCK.finditer(markers):
        cid = match[1]
        if cid in found or CLAIM_OPEN.search(match[2]):
            raise ValueError(f'{document}: duplicate/nested claim block {cid}')
        statement = text[match.start(2):match.end(2)].strip('\n')
        found[cid] = statement if statement.strip() else ''
    if len(found) != len(CLAIM_OPEN.findall(markers)) or len(found) != len(CLAIM_CLOSE.findall(markers)):
        raise ValueError(f'{document}: unbalanced claim markers')
    return found


def claim_views(text, names=None):
    """Slice the document's rendered content, retaining outer HTML and definition context."""
    from feature_entries import document_prose
    return visible_claims(document_prose(text, names))


@dataclass(frozen=True)
class ClaimView:
    links: list[Link]
    prose: str
    tables: dict[int, TableRow]
    declarations: list[tuple[int, str]]
    status: str
    citation_text: str | None = None

    def uncertain_label(self):
        from explanation import uncertainty_label
        if label := uncertainty_label(self.status):
            return label
        for pos, row in self.tables.items():
            if row.kind == 'body':
                for a, b in row.cells:
                    if label := uncertainty_label(self.status[pos + a:pos + b]):
                        return label
        return None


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
                                    document.declarations_in(start, end), document.status[start:end])
    return views


def resolve_ref(root, ref, files, *, texts=None):
    path = ref['path']
    raw = project_bytes(root, safe_path(root, path), texts)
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


def capture(root, ledger, reports, *, mapping=None, confirm=(), texts=None):
    from schemas import ledger_errors, mapping_errors, require
    from strict_features import FORMAT
    require(ledger_errors(ledger, draft=True))
    if mapping is not None:
        require(mapping_errors(mapping))
        if mapping.get('guide_format') != FORMAT:
            raise ValueError(f'legacy evidence is read-only. Generate a {FORMAT} preview from the final map '
                             'with draft.py and capture against its modules.draft.json')
    check_ledger_owner(root, mapping, ledger)
    captured = copy.deepcopy(ledger)
    files = file_map(reports)
    cache, views = {}, {}
    requested = set(confirm)
    structured = mapping is not None
    if requested:
        if not structured:
            raise ValueError('--confirm-claim requires a strict-v3 map')
        modules = {m['id']: m for m in mapping['modules']}
        targets = final_targets(mapping, root)
    for claim in captured.get('claims', []):
        document = claim['document']
        if document not in cache:
            text = document_text(root, document, texts)
            if structured:
                view = views[document] = ReviewDocument(text)
                cache[document] = view.claim_statements()
            else:
                cache[document] = parse_blocks(text, document)
        if claim['id'] not in cache[document]:
            raise ValueError(f"{document}: missing claim block {claim['id']}")
        claim['statement'] = cache[document][claim['id']]
        claim['statement_hash'] = digest(claim['statement'])
        for ref in claim.get('evidence', []):
            ref.update(resolve_ref(root, ref, files, texts=texts))
        if claim['status'] != 'confirmed':
            claim.pop('review_hash', None)
        if claim['id'] in requested:
            cid = claim['id']
            if claim['status'] != 'confirmed':
                raise ValueError(f'{cid}: explicitly set status=confirmed after review before --confirm-claim')
            module = modules[claim['module']]
            claim['review_hash'] = claim_proof(views[document], module, claim, targets)
            requested.remove(cid)
    if requested:
        raise ValueError(f'unknown claim IDs: {sorted(requested)}')
    captured['schema_version'] = 1
    captured['root'] = str(Path(root).resolve())
    return captured


def capability_evidence_errors(module, by_claim, *, complete):
    """Check ownership in both deliveries. Only complete reviews require confirmation."""
    mid, review = module['id'], module.get('review', {})
    errors, linked_paths = [], set()
    for cap in draft_capabilities(module):
        cap_id, aspects = cap['id'], cap.get('aspects', {})
        referenced = capability_claims(cap)
        unassigned = set(cap.get('claims', []))
        for aspect in ASPECTS:
            for cid in aspect_ids(mid, cap, aspect):
                # Draft generation also reuses records for unfinished aspects.
                # Once present, they must belong to that exact aspect.
                if cid in by_claim:
                    # A fallback ID for a missing aspect reserves a draft
                    # candidate, but cannot bind a published primary claim.
                    if aspect in aspects:
                        unassigned.discard(cid)
                    referenced.add(cid)
                    if by_claim[cid].get('aspect') != aspect:
                        errors.append(f'{mid}/{cap_id}: claim ownership mismatch: {cid} does not prove aspect {aspect}')
        if complete:
            executable = any(by_claim.get(cid, {}).get('kind') in ('behavior', 'flow', 'test')
                             for cid in cap.get('claims', []))
            if executable and aspects.get('success', {}).get('status') != 'covered':
                errors.append(f'{mid}/{cap_id}: executable capability requires a covered success result')
        for cid in sorted(referenced):
            claim = by_claim.get(cid, {})
            if claim and (claim.get('module') != mid or claim.get('capability') != cap_id):
                errors.append(f'{mid}/{cap_id}: claim ownership mismatch for capability claim {cid}')
                continue
            if not complete and claim.get('status') in ('unknown', 'inferred'):
                if cid in unassigned:
                    errors.append(f'{mid}/{cap_id}: claim ownership mismatch: {cid} has no active capability aspect')
                continue
            if claim.get('status') != 'confirmed':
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


def check(root, ledger, mapping, reports, require_modules=False, *, eligibility=None, texts=None, review_documents=None):
    """Optionally return document-scoped eligibility from this same evidence pass."""
    from schemas import mapping_structure_errors, ledger_errors
    if eligibility is not None:
        eligibility.clear()
    errors, warnings, cache = mapping_structure_errors(mapping) + ledger_errors(ledger), [], {}
    if errors: return errors, warnings
    errors.extend(assignment_errors(mapping))
    root = Path(root).resolve()
    if texts is not None:
        texts = batch_paths(root, texts)
    if Path(mapping['root']).resolve() != root:
        errors.append('module map root mismatch')
    if Path(ledger.get('root', '')).resolve() != root:
        errors.append('evidence ledger root mismatch')
    modules = {m['id']: m for m in mapping['modules']}
    files = file_map(reports)
    # Cross-module callers, tests and other supporting sources follow their own
    # module's reading record. A frozen hash also exists for excluded files.
    from strict_features import FORMAT, PREVIOUS_FORMAT, needs_features, strict_map
    structured = mapping.get('guide_format') == FORMAT
    owners, names = {}, {} if structured else capability_names(mapping)
    targets = final_targets(mapping, root)
    if not structured:
        from completeness import unfinished
        from feature_entries import document_prose
    documents = {} if review_documents is None else review_documents
    for owner in mapping['modules']:
        review = owner.get('review', {})
        read = set(review.get('reviewed_files', [])) - {e['path'] for e in review.get('exclusions', [])}
        for path in owner.get('files', []):
            owners.setdefault(path, []).append((owner['id'], path in read))
    delivery = require_modules or mapping.get('delivery', {}).get('mode') in ('complete', 'sampled')
    strict_format = strict_map(mapping)
    check_labels = mapping.get('guide_format') == PREVIOUS_FORMAT
    bindings = {}
    if strict_format:
        for m in modules.values():
            for cap in m.get('review', {}).get('capabilities', []):
                for aspect, item in cap.get('aspects', {}).items():
                    if item.get('status') == 'covered':
                        for cid in item.get('claims', []):
                            bindings.setdefault(cid, set()).add((m['id'], cap['id'], aspect))
    views = {}
    checked = {}
    trusted_registry = not errors and strict_format
    module_names = {m['document']: names.get(m['id']) for m in mapping['modules']}
    def document_blocks(document):
        if document not in cache:
            text = document_text(root, document, texts)
            view = ReviewDocument(text) if structured else document_prose(text, module_names.get(document))
            if structured:
                cache[document] = view.claim_statements()
                documents[document] = view
                views[document] = {
                    cid: ClaimView(view.links_in(span), view.prose[span.start:span.end], {}, [], '',
                                   view.citation_text[span.start:span.end])
                    for cid, span in view.claims.items()
                }
            else:
                cache[document] = parse_blocks(text, document, markers=view.active, tables=view.tables)
                views[document] = claim_sections(view)
        return cache[document]
    covered, claim_documents = set(), {}
    for claim in ledger.get('claims', []):
        before = len(errors)
        cid = claim['id']
        claim_documents[cid] = claim.get('document')
        module = modules.get(claim.get('module'))
        if not module or claim.get('document') != module['document']:
            errors.append(f'{cid}: module/document mismatch')
        enforce_ownership = structured or delivery or (module is not None and module.get('review', {}).get('scope') == 'complete')
        kind, status = claim.get('kind'), claim.get('status')
        if kind not in KINDS or status not in ('confirmed', 'inferred', 'unknown'):
            errors.append(f'{cid}: invalid kind/status')
        if status in ('inferred', 'unknown') and not claim.get('reason'):
            errors.append(f'{cid}: inference/uncertainty needs a reason')
        try:
            document = claim['document']
            statement = document_blocks(document).get(cid)
            if structured and statement and status == 'confirmed' and module:
                view = documents[document]
                if cid in view.drafts:
                    errors.append(f'{cid}: unfinished draft placeholder; replace the draft-claim block')
                if claim.get('review_hash') != claim_proof(view, module, claim, targets):
                    errors.append(f'{cid}: missing or stale claim confirmation; review and capture --confirm-claim {cid}')
            elif not structured and statement and status == 'confirmed':
                errors.extend(f'{cid}: {message}' for message in unfinished(statement))
            if statement:
                section = views[document][cid]
                if check_labels and status == 'confirmed' and (label := section.uncertain_label()):
                    errors.append(f'{cid}: confirmed claim conflicts with visible status {label!r}')
                errors.extend(f'{cid}: {error}' for error in validate_visible_citations(
                    root, document, section.links, section.prose, claim.get('evidence', []),
                    confirmed=status == 'confirmed', names=names.get(claim['module']), tables=section.tables,
                    declarations=section.declarations,
                    expected_capability=claim.get('capability'), structured=structured,
                    citation_text=section.citation_text))
            if not statement or claim.get('statement') != statement or claim.get('statement_hash') != digest(statement):
                action = 'review then recapture' if structured else f'rebuild a {FORMAT} preview from the final map'
                errors.append(f'{cid}: missing or changed Markdown claim. Please {action}')
            if not structured and status in ('inferred', 'unknown') and statement:
                pattern = r'推断|推测|\binferred\b' if status == 'inferred' else r'待核实|未确认|\b(?:unknown|unconfirmed)\b'
                if not re.search(pattern, visible_text(section.status), re.I):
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
            if strict_format and enforce_ownership:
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
                issues = errors if enforce_ownership else warnings
                if len(records) != 1 or path not in files:
                    issues.append(f'{cid}: confirmed source {path} needs one owner in the analysis scope')
                elif not records[0][1]:
                    issues.append(f'{cid}: confirmed source {path} must be in {records[0][0]} reviewed_files and not excluded')
            try:
                current = resolve_ref(root, ref, files, texts=texts)
                # v3 confirmations bind the entire referenced file as well as the selected range.
                keys = ('snippet_hash', 'symbol_hash')
                if structured and status == 'confirmed':
                    keys += ('file_hash',)
                for key in keys:
                    if key in current and current[key] != ref.get(key):
                        errors.append(f"{cid}: stale {key}: {ref['path']}; review evidence")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                errors.append(f'{cid}: {exc}')
        # Status alone is never sufficient. The statement, binding, visible
        # citations, source ownership and fingerprints must all have passed.
        if trusted_registry and enforce_ownership and len(errors) == before:
            checked[cid] = status
    by_claim = {c.get('id'): c for c in ledger.get('claims', [])}
    for module in modules.values():
        before = len(errors)
        review = module.get('review', {})
        complete = require_modules or review.get('scope') == 'complete'
        if complete:
            from reviewstate import freshness
            errors.extend(freshness(root, module, files, texts=texts))
        if complete or (strict_format and delivery):
            from modules import check_capabilities
            if needs_features(module, strict=strict_format):
                errors.extend(check_capabilities(module['id'], review.get('capabilities', []), partial=not complete))
            errors.extend(capability_evidence_errors(module, by_claim, complete=complete))
        if module.get('files') and module['id'] not in covered:
            (errors if complete else warnings).append(f"{module['id']}: no confirmed primary behavior/interface/test claim")
        document = module['document']
        try:
            ids = document_blocks(document)
            for cid in ids:
                if claim_documents.get(cid) != document: errors.append(f'{document}: claim {cid} missing from ledger or duplicated across documents')
            if eligibility is not None:
                key = module['id'], document
                eligibility[key] = ClaimEligibility.classify(ids, checked if len(errors) == before else {})
        except (OSError, ValueError, KeyError) as exc:
            errors.append(str(exc))
    return list(dict.fromkeys(errors)), list(dict.fromkeys(warnings))


def capture_input(root, mapping, destination, draft, *, checked=None):
    """Snapshot the output separately so --draft cannot bypass its ownership checks."""
    from guidewrites import check_pending, read_bytes
    from schemas import ledger_errors, require
    check_pending(root)
    destination = capture_destination(root, mapping, destination)
    original = read_bytes(destination)
    if original is not None:
        existing = json.loads(original)
        require(ledger_errors(existing))
        if draft is None:
            return existing, destination, original
        check_ledger_owner(root, mapping, existing)
    if draft is None:
        raise ValueError(f'required evidence ledger missing: {destination}')
    incoming = json.loads(checked.read_bytes(Path(draft))) if checked else read_json(draft)
    return incoming, destination, original


def write_capture(root, mapping, destination, original, ledger, *, before_replace=None):
    """Commit checked evidence against its current destination and owning map."""
    from guidewrites import apply, json_bytes, read_bytes
    root = Path(root).resolve()
    destination = capture_destination(root, mapping, destination)
    if destination == paired_ledger(root, mapping):
        from strict_features import FORMAT
        dependencies = {}
        pin_map(root, mapping, dependencies, required_format=FORMAT)
        target = destination.relative_to(root).as_posix()
        apply(root, {target: json_bytes(ledger)}, {target: original}, dependencies=dependencies,
              before_replace=before_replace)
    else:
        # Lock beside the target so captures from different roots share the lock.
        from snapshots import atomic_json, writer_lock
        with writer_lock(destination.parent, name=f'.{destination.name}.capture.lock',
                         busy=f'another capture is writing {destination}. Reload the ledger and retry'):
            def recheck():
                if before_replace:
                    before_replace()
                if read_bytes(destination) != original:
                    raise ValueError('evidence output changed during capture; rerun')

            mode = stat.S_IMODE(destination.stat().st_mode) if original is not None else None
            atomic_json(destination, ledger, mode=mode, before_replace=recheck)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('command', choices=['capture', 'check'])
    ap.add_argument('--root', default='.')
    ap.add_argument('--ledger', help='default .agentsmd/evidence.json')
    ap.add_argument('--map', dest='mapping', help='default .agentsmd/modules.json')
    ap.add_argument('--draft', help='capture input; default existing ledger')
    ap.add_argument('--report', action='append')
    ap.add_argument('--confirm-claim', action='append', default=[], metavar='ID',
                    help='explicitly confirm the reviewed statement and evidence at capture, repeatable')
    ap.add_argument('--require-modules', action='store_true')
    from diagnostics import add_arguments
    add_arguments(ap)
    args = ap.parse_args()
    root = Path(args.root).resolve()
    map_path = Path(args.mapping) if args.mapping else root / '.agentsmd/modules.json'
    try:
        reports = load_reports(root, args.report)
        checked = CheckedFiles(root) if args.command == 'capture' else None
        texts = checked.batch({}) if checked else None
        mapping = json.loads(checked.read_bytes(map_path)) if checked else read_json(map_path)
        from schemas import mapping_errors, require
        require(mapping_errors(mapping))
        ledger_path = paired_ledger(root, mapping, args.ledger)
        if args.command == 'capture':
            ledger, ledger_path, original = capture_input(root, mapping, ledger_path, args.draft, checked=checked)
            ledger = capture(root, ledger, reports, mapping=mapping, confirm=args.confirm_claim, texts=texts)
        elif args.confirm_claim:
            raise ValueError('--confirm-claim applies only to capture')
        else:
            ledger = read_json(args.draft or ledger_path)
        errors, warnings = check(root, ledger, mapping, reports, args.require_modules, texts=texts)
        if args.command == 'capture' and not errors:
            write_capture(root, mapping, ledger_path, original, ledger, before_replace=checked.recheck)
        from diagnostics import render
        render(errors, warnings, mapping, ledger, args)
        if errors: raise SystemExit(1)
    except (OSError, ValueError, KeyError) as exc:
        from diagnostics import render
        render(getattr(exc, 'errors', [str(exc)]), [], options=args)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
