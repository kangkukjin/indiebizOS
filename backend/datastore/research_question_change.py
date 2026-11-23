"""Validate a revision-local judgment graph in the question writer's transaction."""
import re

from research_evidence import validate_reference


def _record(value, allowed, required):
    if not isinstance(value, dict) or set(value) - set(allowed) or not set(required) <= value.keys():
        raise ValueError(f'change 객체 필드를 확인하세요. 필수: {", ".join(required)}')
    return dict(value)


def _label(value, name, limit=1000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'change.{name}: 비어 있지 않은 {limit}자 이내의 문자열이 필요합니다')
    return value.strip()


def _list(value, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f'change 목록은 최대 {limit}개입니다')
    return value


def _field(body, path):
    if isinstance(path, str):
        if path in ('text', 'provisional_answer') and body[path]:
            return
        match = re.fullmatch(r'(gaps|next_probes)\[([0-9]{1,2})\]', path)
        if match and int(match[2]) < len(body[match[1]]):
            return
    raise ValueError('해당 질문 판본에 값이 있는 필드 위치를 지정하세요')


def validate_change(questions, db, raw, body, run, committed_through):
    raw = _record(raw, ('nodes', 'links'), ('nodes', 'links'))
    verified = {r['evidence_id']: r for k in ('supporting', 'contradicting') for r in body[k]}
    local = set()
    prior = {}

    def sources(values):
        result = []
        for source in _list(values, 12):
            if isinstance(source, str) and source in verified:
                result.append(verified[source])
            else:
                ref = validate_reference(questions.store, db, questions.tid, source, run=run, retained=verified)
                if 'evidence_id' in source and source['evidence_id'] != ref['evidence_id']:
                    raise ValueError('인용 지문이 일치하지 않습니다')
                verified[ref['evidence_id']] = ref
                result.append(ref)
        return result

    nodes = []
    for item in _list(raw['nodes'], 40):
        node = _record(item, ('id', 'kind', 'subject', 'actor', 'state', 'field', 'text', 'sources', 'role'),
                       ('id', 'kind', 'subject'))
        key = _label(node['id'], 'id', 80)
        if key != node['id'] or key in local:
            raise ValueError('change 칸 ID는 고유해야 합니다')
        local.add(key)
        if node['kind'] not in ('question', 'observation', 'judgment', 'attempt'):
            raise ValueError('change.kind는 question, observation, judgment, attempt 중 하나입니다')
        if 'role' in node and (node['role'] != 'goal' or node['kind'] != 'question' or
                               any(n.get('role') == 'goal' for n in nodes)):
            raise ValueError('한 변경분에 원래 목표를 담는 question 칸은 하나만 지정할 수 있습니다')
        if ('field' in node) == ('text' in node):
            raise ValueError('칸마다 field 또는 text 하나를 지정하세요')
        if 'field' in node:
            _field(body, node['field'])
        for k in ('text', 'subject', 'actor', 'state'):
            if k in node:
                node[k] = _label(node[k], k)
        node['sources'] = sources(node.get('sources', []))
        if 'state' in node and node['state'] not in (
                'proposed', 'started', 'observed', 'failed', 'unknown', 'interpretation', 'retrospective'):
            raise ValueError('change.state는 proposed/started/observed/failed/unknown/interpretation/retrospective입니다')
        if node.get('state') in ('started', 'observed', 'failed') and not node['sources']:
            raise ValueError('시도의 착수·결과·실패에는 해당 기록의 인용이 필요합니다')
        nodes.append(node)

    def endpoint(value):
        if isinstance(value, str) and value in local:
            return value
        pin = _record(value, ('question_id', 'revision', 'revision_digest', 'node', 'field'),
                      ('question_id', 'revision', 'revision_digest'))
        if (type(pin['revision']) is not int or pin['revision'] < 1 or
                not all(isinstance(pin[k], str) for k in ('question_id', 'revision_digest')) or
                ('node' in pin) == ('field' in pin)):
            raise ValueError('이전 끝점에는 질문·판본·해시와 node 또는 field가 필요합니다')
        key = (pin['question_id'], pin['revision'], pin['revision_digest'])
        if key not in prior:
            row = db.execute('SELECT * FROM research_questions WHERE thread_id=? AND question_id=? '
                             'AND revision=? AND revision_digest=? AND event_sequence<=?',
                             (questions.tid, *key, committed_through)).fetchone()
            if not row:
                raise ValueError('같은 대화에 이미 저장된 이전 판본과 해시를 확인하세요')
            prior[key] = questions._decode(row, db)
        old = prior[key]
        if 'field' in pin:
            _field(old, pin['field'])
        elif not any(n['id'] == pin['node'] for n in old.get('change', {}).get('nodes', [])):
            raise ValueError('이전 판본에 지정한 칸이 없습니다')
        return pin

    links = []
    for item in _list(raw['links'], 60):
        link = _record(item, ('from', 'to', 'verb', 'scope', 'sources'), ('from', 'to', 'verb', 'scope'))
        if not any(isinstance(link[k], str) for k in ('from', 'to')):
            raise ValueError('적어도 한 끝점은 현재 변경분의 칸이어야 합니다')
        links.append({'from': endpoint(link['from']), 'to': endpoint(link['to']),
                      'verb': _label(link['verb'], 'verb', 120), 'scope': _label(link['scope'], 'scope'),
                      'sources': sources(link.get('sources', []))})
    if not nodes:
        raise ValueError('판단 변화가 없으면 change를 생략하세요')
    return {'nodes': nodes, 'links': links}
