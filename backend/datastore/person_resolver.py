"""같은 사람·연락처임이 확인된 경우에만 수신 대상을 확정한다."""
import hashlib

from common.contact_addresses import e164, masked, normalized
from common.value_semantics import values_equal, text_match


def resolve_person(book, target, contact_type=None, *, address=False):
    target = str(target).strip()
    people = book.get_neighbors()
    match = 'address' if address else 'exact_name'
    choice = None
    if target.startswith('choice:'):
        parts = target.split(':')
        if len(parts) == 3 and parts[1].isdigit():
            target, choice = 'id:' + parts[1], parts[2]
    if not address:
        if target.startswith('id:') and target[3:].isdigit():
            match = 'id'
            people = [p for p in people if str(p['id']) == target[3:]]
        else:
            exact = [p for p in people if values_equal(p['name'], target)]
            if not exact:
                match = 'partial_name'
            people = exact or [p for p in people if target and text_match('contains', p['name'], target)]
    candidates = []
    matched = 0
    for person in people:
        contacts = book.get_contacts(person['id']) or []
        options = []
        for c in contacts:
            if not contact_type or c.get('contact_type') != contact_type or not c.get('contact_value'):
                continue
            value = c['contact_value']
            if contact_type == 'phone':
                try:
                    value = e164(value)
                except ValueError:
                    continue
            if address and normalized(contact_type, value) != normalized(contact_type, target):
                continue
            options.append((c.get('id'), value))
        if address and not options:
            continue
        matched += 1
        hints = {'info_level': person.get('info_level'), 'favorite': bool(person.get('favorite')),
                 'contact_types': sorted({c['contact_type'] for c in contacts})}
        for cid, value in options or [(None, None)]:
            fingerprint = hashlib.sha256(repr((person['id'], cid, value)).encode()).hexdigest()
            candidates.append({'option': len(candidates), 'neighbor_id': person['id'], 'name': person['name'],
                               'contact_id': cid, 'contact_type': contact_type, 'value': value,
                               'display': masked(value) if value else None, 'hints': hints, 'fingerprint': fingerprint})
    if choice and contact_type:
        candidates = [row for row in candidates if row['fingerprint'] == choice and row['value']]
        matched = int(bool(candidates))
    status = 'ambiguous'
    if not matched:
        status = 'not_found'
    elif matched == 1 and len(candidates) == 1 and match != 'partial_name':
        status = 'resolved' if not contact_type or candidates[0]['value'] else 'no_contact'
    return {'status': status, 'match': match, 'people_matched': matched, 'candidates': candidates,
            'resolved': candidates[0] if status == 'resolved' else None}


def public_candidates(result):
    return [{**{k: v for k, v in row.items() if k != 'value'},
             'to': f"choice:{row['neighbor_id']}:{row['fingerprint']}" if row['value'] else f"id:{row['neighbor_id']}"}
            for row in result['candidates']]
