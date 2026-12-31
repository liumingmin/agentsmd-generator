"""Claim identities shared by map validation, draft generation and publication."""
import re
from scanpolicy import digest


CLAIM_ID = re.compile(r'[A-Za-z0-9_.:-]+')
ASPECTS = ('input', 'success', 'failure', 'configuration')


def draft_capabilities(module):
    """A source module without a registry still reserves its candidate IDs."""
    caps = module.get('review', {}).get('capabilities', [])
    if not caps and module['files']:
        return [{'id': 'unclassified', 'title': '尚未登记的主要能力', 'aspects': {}}]
    return caps


def aspect_ids(mid, capability, aspect):
    """Resolve exactly the IDs a future preview would use, including implicit ones."""
    item = capability.get('aspects', {}).get(aspect, {})
    if item.get('status') == 'not_applicable':
        return ()
    return item.get('claims') or ('draft-' + digest(mid + ':' + capability['id'] + ':' + aspect)[:20],)


def assignment_errors(mapping):
    """Each generated claim has one owner. Primary references do not reserve another ID."""
    errors, owners = [], {}
    for i, module in enumerate(mapping['modules']):
        for j, cap in enumerate(draft_capabilities(module)):
            path = f'modules.$.modules[{i}].review.capabilities[{j}].aspects'
            for aspect in ASPECTS:
                explicit = cap.get('aspects', {}).get(aspect, {}).get('claims')
                # Explicit registrations must stay unique even while an
                # aspect is inactive. Only active aspects get fallback IDs.
                for k, cid in enumerate(explicit or aspect_ids(module['id'], cap, aspect)):
                    field = f'{path}.{aspect}' + (f'.claims[{k}]' if explicit else ' (generated)')
                    if cid in owners:
                        errors.append(f'{field}: duplicate claim ID {cid!r}, already assigned at {owners[cid]}')
                    else:
                        owners[cid] = field
    return errors


def capability_claims(capability):
    ids = set(capability.get('claims', []))
    for aspect in capability.get('aspects', {}).values():
        if aspect.get('status') == 'covered':
            ids.update(aspect.get('claims', []))
    return ids
