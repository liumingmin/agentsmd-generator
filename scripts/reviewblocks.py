"""strict-v3 uses Markdown boundaries and explicit decisions, never prose classifiers."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
import html
import json
import unicodedata

from claimids import CLAIM_ID
from guidepaths import GuideLinks
from markdownlinks import (body_mask, document_destinations, document_links, marker_parts,
                           normalize_newlines, parse_document, prose_mask)
from scanpolicy import digest

ROOT = ('purpose', 'architecture', 'commands')
MODULE = ('responsibility', 'behavior', 'collaboration', 'tests')
KEYS = ROOT + MODULE
OPTIONAL = {'commands', 'collaboration', 'tests'}


def nonempty(text):
    """Check only for nonblank characters after rendering Markdown entities."""
    return any(not ch.isspace() and unicodedata.category(ch) != 'Cf' for ch in html.unescape(text))


def has_body_text(prose):
    """Require a Unicode letter or number, ignoring punctuation around masked links."""
    return any(ch.isalnum() for ch in html.unescape(prose))


def required_keys(module, root_id):
    from strict_features import needs_features
    if module['id'] == root_id:
        return ROOT + (('behavior',) if needs_features(module) else ())
    return MODULE


def fingerprint(value):
    return digest(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')))


@dataclass(frozen=True)
class Span:
    start: int
    end: int


class ReviewDocument:
    """All offsets refer to the same normalized document, including hidden text."""

    def __init__(self, text):
        self.text = normalize_newlines(text)
        self.tables, self.list_items, code = {}, {}, {}
        body = []
        parsed = parse_document(self.text, tables=self.tables, list_items=self.list_items,
                                code_spans=code, body_spans=body)
        self.links = document_links(self.text, parsed)
        self.starts = [link.start for link in self.links]
        # A definition may be shared by many links, all outside its own block.
        self.destinations = document_destinations(parsed, self.links)
        self.destination_starts = sorted(self.destinations)
        self.active = parsed.with_markers(parsed.visible)
        self.navigation = parsed.managed_span('draft-navigation')
        self.navigation_body = None
        self.contents, self.claims, self.pending = {}, {}, []
        self.placeholders, self.drafts = set(), set()
        self._regions(parsed.markers)
        # Match verify's citation scan, including headings and headers, before
        # restoring inline literals for labels and section text.
        self.citation_text = prose_mask(self.links, parsed.visible)
        # Preserve visible inline literals, including IDs in backticks. An
        # example inside a fenced block never supplies a management marker.
        visible = list(parsed.visible)
        for a, b in code.values():
            visible[a:b] = self.text[a:b]
        self.visible = ''.join(visible)
        self.prose = body_mask(self.links, self.visible, body)
        for pos, row in self.tables.items():
            cells = tuple(self.visible[pos + a:pos + b].strip() for a, b in row.cells)
            self.tables[pos] = replace(row, cell_text=cells)

    def _regions(self, markers):
        opened = placeholder = None
        previous, line = 0, 1
        for pos, marker in markers:
            parts = marker_parts(marker)
            if not parts:
                continue
            tag, *args = parts
            end = pos + len(marker)
            line += self.text.count('\n', previous, pos)
            previous = pos
            if tag == 'draft-claim':
                if not opened or opened[0] != 'claim' or args:
                    raise ValueError(f'line {line}: misplaced draft-claim marker')
                self.drafts.add(opened[1])
                continue
            if tag in ('placeholder', 'endplaceholder'):
                if tag == 'placeholder' and len(args) == 1 and not placeholder and (
                        not opened or opened[:2] == ('content', args[0])):
                    placeholder = args[0]
                    self.placeholders.add(placeholder)
                elif tag == 'endplaceholder' and placeholder and not args:
                    placeholder = None
                else:
                    raise ValueError(f'line {line}: unbalanced or misplaced placeholder')
                continue
            if tag.removeprefix('end') not in ('content', 'pending', 'claim', 'draft-navigation'):
                continue
            left = self.text.rfind('\n', 0, pos) + 1
            if tag in ('content', 'endcontent', 'pending', 'endpending'):
                right = self.text.find('\n', end)
                if (self.text[left:pos].strip() or self.text[end:right if right >= 0 else None].strip()
                        or left in self.list_items or left in self.tables):
                    raise ValueError(f'line {line}: {tag} must be a standalone document marker')
            if placeholder:
                raise ValueError(f'line {line}: unbalanced placeholder')
            if opened and not tag.startswith('end'):
                raise ValueError(f'line {line}: {opened[0]} overlaps {tag}')
            if tag in ('claim', 'endclaim') and left in self.tables:
                raise ValueError(f'line {line}: {tag} marker inside Markdown table')
            if tag.startswith('end'):
                if args or not opened or opened[0] != tag[3:]:
                    raise ValueError(f'line {line}: unbalanced {tag[3:]} markers')
                kind, key, start = opened
                opened = None
                span = Span(start, pos)
                if kind == 'pending':
                    self.pending.append(span)
                elif kind == 'draft-navigation':
                    self.navigation_body = span
                else:
                    target = self.contents if kind == 'content' else self.claims
                    if key in target:
                        raise ValueError(f'line {line}: duplicate/nested {kind} block {key}')
                    target[key] = span
                continue
            if (len(args) != int(tag in ('claim', 'content'))
                    or (tag == 'content' and args[0] not in KEYS)
                    or (tag == 'claim' and not CLAIM_ID.fullmatch(args[0]))):
                raise ValueError(f'line {line}: invalid {tag} marker')
            opened = (tag, args[0] if args else '', end)
        if opened or placeholder:
            raise ValueError('unbalanced ' + (opened[0] if opened else 'placeholder') + ' markers')

    def claim_statements(self):
        """Capture original bodies using exactly the spans checked for visibility and proof."""
        statements = {}
        for cid, span in self.claims.items():
            body = self.text[span.start:span.end].strip('\n')
            statements[cid] = body if body.strip() else ''
        return statements

    def navigation_errors(self, module, content):
        from reviewstate import navigation_note, ROOT_HEADING, MODULE_HEADING
        if not self.navigation_body:
            prefix = 'sampled review must be visible; ' if module.get('review', {}).get('scope') == 'sampled' else ''
            return [prefix + 'missing managed draft-navigation; rerun draft.py with the current module map']
        a, b = self.navigation_body.start, self.navigation_body.end
        lines = [line.strip() for line in self.visible[a:b].splitlines() if line.strip()]
        scope = module.get('review', {}).get('scope', 'unreviewed')
        expected = navigation_note(scope, bool(module['files'])).split('\n\n')
        managed = '\n' + content.strip() + '\n'
        if (self.text[a:b] != managed or not lines or lines[0] not in (ROOT_HEADING, MODULE_HEADING)
                or lines[1:1 + len(expected)] != expected):
            return ['generated review status is stale; rerun draft.py with the current module map']
        return []

    def links_in(self, span):
        first = bisect_left(self.starts, span.start)
        stop = bisect_left(self.starts, span.end, first)
        return [link for link in self.links[first:stop] if link.end <= span.end]

    def content_hash(self, span, module, targets):
        """Bind raw and visible content, normalizing only relocatable destinations."""
        resolved = {}

        def final_target(target):
            if target not in resolved:
                resolved[target] = targets.resolve(module['document'], target)
            return resolved[target]

        # A change outside the span can hide part of its text or redirect a
        # reference. Bind both effects without hashing unrelated outer markup.
        def segment(start, end):
            return self.text[start:end], self.visible[start:end]

        first = bisect_left(self.destination_starts, span.start)
        stop = bisect_left(self.destination_starts, span.end, first)
        parts, cursor = [], span.start
        segment_starts = [cursor]
        for start in self.destination_starts[first:stop]:
            end, raw = self.destinations[start]
            target = final_target(raw)
            if end <= span.end and target is not None:
                parts.extend((segment(cursor, start), target))
                cursor = end
                segment_starts.append(cursor)
        parts.append(segment(cursor, span.end))

        def position(offset):
            # Offsets within text segments survive changes in URL length.
            index = bisect_right(segment_starts, offset) - 1
            return index, offset - segment_starts[index]

        targets_used = []
        for link in self.links_in(span):
            target = final_target(link.target) or link.target
            if not link.start <= link.destination_start < link.end:
                # A definition outside the block can activate a different
                # reference with the same URL. Bind its exact label and ID
                # by range in parts, including any nested relocated image.
                target = ('reference', position(link.start), position(link.end), link.image, target)
            targets_used.append(target)
        return fingerprint([parts, targets_used])


def final_targets(mapping, root=None):
    # Fingerprints use the same final spelling for links to either the
    # preview or the existing final file, even through filesystem aliases.
    names = {m['document']: m.get('final_document', m['document']) for m in mapping['modules']}
    names.update({final: final for final in names.values()})
    return GuideLinks(root if root is not None else mapping['root'], names)


def claim_proof(view, module, claim, targets):
    body = view.content_hash(view.claims[claim['id']], module, targets)
    fields = {key: claim.get(key) for key in ('id', 'module', 'capability', 'aspect', 'kind', 'status', 'evidence')}
    return fingerprint([body, fields])


def decision(view, module, key, claims, verified, targets, *, ids=(), reason=None):
    """The same projection is used when confirming, verifying and publishing."""
    span = view.contents.get(key)
    if not span or not has_body_text(view.prose[span.start:span.end]):
        raise ValueError(f'document section missing or empty: {key}')
    if key in view.placeholders:
        raise ValueError(f'unfinished draft placeholder in document section {key}')
    if reason is not None and (key not in OPTIONAL or not reason.strip() or ids):
        raise ValueError(f'{key}: not_applicable needs a reason and an optional section without claims')
    ids = sorted(ids)
    if len(set(ids)) != len(ids) or not set(ids) <= verified:
        raise ValueError(f'{key}: section claims must be unique verified local confirmed claims')
    record = {'status': 'not_applicable' if reason is not None else 'confirmed',
              'content_hash': view.content_hash(span, module, targets), 'claims': ids}
    if reason is not None:
        record['reason'] = reason
    review = module.get('review', {})
    # A refreshed source snapshot or a recaptured dependency must not silently
    # revalidate an older section. Do not include timestamps or preview paths.
    proofs = [claims[cid]['review_hash'] for cid in ids]
    # The root guide reports test execution in commands, other modules in tests.
    test_record = review.get('test') if key in ('commands', 'tests') else None
    record['review_hash'] = fingerprint([module['id'], key, record, proofs, review.get('source_hashes', {}),
                                         test_record])
    return record


def check_table(view, root, module, claims, verified, partial):
    from strict_features import review_table, sources
    ids = {cap['id'] for cap in module.get('review', {}).get('capabilities', [])}
    allowed = sources(module, {cid: claims[cid] for cid in verified})
    return review_table(view.text, view, ids, root, module['document'], allowed,
                        partial=partial, structured=True)


def section_errors(root, root_id, module, view, claims, verified, targets, *, partial, complete):
    """Free prose, pending areas and generated prompts never earn credit."""
    from strict_features import needs_features
    required = required_keys(module, root_id)
    records = module.get('review', {}).get('sections', {})
    errors, confirmed = [], set()
    table = None
    if needs_features(module):
        table = check_table(view, root, module, claims, verified, partial)
        errors.extend(table.errors)
    if complete and (view.placeholders or view.drafts):
        errors.append('unfinished draft placeholder; replace generated scaffolding')
    for key, record in records.items():
        if record['status'] == 'pending':
            continue
        try:
            if key not in required:
                raise ValueError(f'unexpected document section: {key}')
            if key == 'behavior' and table and not table.descriptions:
                raise ValueError('behavior: confirmed feature table needs at least one filled behavior')
            reason = record.get('reason') if record['status'] == 'not_applicable' else None
            current = decision(view, module, key, claims, verified, targets,
                               ids=record.get('claims', ()), reason=reason)
            if current != record:
                raise ValueError(f'document section {key}: review stale; rerun review.py confirm-section after review')
            if reason is None or complete:
                confirmed.add(key)
        except ValueError as exc:
            errors.append(str(exc))
    if partial:
        if not (confirmed or verified):
            errors.append('sampled guide needs reviewed content: explicitly confirm a section, behavior or local claim')
    else:
        for key in required:
            if key not in confirmed:
                errors.append(f'document section missing or empty: {key}; review and run review.py confirm-section')
    return errors
