"""Validate a revision-local judgment graph in the question writer's transaction."""
import re

from research_evidence import validate_reference


def _record(value, path, required, optional=(), either=None):
    if not isinstance(value, dict):
        raise ValueError(f'{path}에는 객체가 필요합니다')
    errors = [f'{path}.{k} 필수 필드 누락' for k in required if k not in value]
    allowed = (*required, *optional, *(either or ()))
    errors.extend(f'{path}.{k} 허용되지 않은 필드' for k in value if k not in allowed)
    if either and sum(k in value for k in either) != 1:
        errors.append(f'{path}에는 {" 또는 ".join(either)} 중 하나만 지정하세요')
    if errors:
        raise ValueError(" / ".join(errors) + f' (허용 필드 {", ".join(allowed)})')


def check_question_changes(changes, *, unknown=object()):
    """DB 없이 확인 가능한 중첩 구조. 미확정 값은 호출 시점에 같은 검사로 확인한다."""
    if not isinstance(changes, list) or not 1 <= len(changes) <= 20:
        raise ValueError('questions는 변경할 질문 1~20개의 목록입니다')
    for i, question in enumerate(changes):
        if question is unknown:
            continue
        if not isinstance(question, dict):
            raise ValueError(f'questions[{i}] 질문 변경은 객체여야 합니다')
        change = question.get('change', unknown)
        if change is unknown:
            continue
        path = f'questions[{i}].change'
        _record(change, path, ('nodes', 'links'))
        for group, limit in (('nodes', 40), ('links', 60)):
            items = change[group]
            if items is unknown:
                continue
            for j, item in enumerate(_list(items, limit, f'{path}.{group}')):
                if item is unknown:
                    continue
                at = f'{path}.{group}[{j}]'
                if group == 'nodes':
                    _record(item, at, ('id', 'kind', 'subject'), ('actor', 'state', 'sources', 'role'),
                            either=('field', 'text'))
                    continue
                _record(item, at, ('from', 'to', 'verb', 'scope'), ('sources',))
                for name, maximum in (('verb', 120), ('scope', 1000)):
                    if item[name] is not unknown:
                        _label(item[name], name, maximum, at)
                for name in ('from', 'to'):
                    endpoint = item[name]
                    if endpoint is not unknown and not isinstance(endpoint, str):
                        _record(endpoint, f'{at}.{name}', ('question_id', 'revision', 'revision_digest'),
                                either=('node', 'field'))


def _label(value, name, limit=1000, path='change'):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'{path}.{name}: 비어 있지 않은 {limit}자 이내의 문자열이 필요합니다')
    return value.strip()


def _list(value, limit, path='change'):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f'{path} 목록은 최대 {limit}개입니다')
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
    """check_question_changes를 통과한 변경분의 실제 필드·판본·인용을 검증한다."""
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
    for item in raw['nodes']:
        node = dict(item)
        key = _label(node['id'], 'id', 80)
        if key != node['id'] or key in local:
            raise ValueError('change 칸 ID는 고유해야 합니다')
        local.add(key)
        if node['kind'] not in ('question', 'observation', 'judgment', 'attempt'):
            raise ValueError('change.kind는 question, observation, judgment, attempt 중 하나입니다')
        if 'role' in node and (node['role'] != 'goal' or node['kind'] != 'question' or
                               any(n.get('role') == 'goal' for n in nodes)):
            raise ValueError('한 변경분에 원래 목표를 담는 question 칸은 하나만 지정할 수 있습니다')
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
        if isinstance(value, str):
            if value not in local:
                raise ValueError(f'현재 변경분에 없는 칸 ID입니다: {value}')
            return value
        pin = dict(value)
        if (type(pin['revision']) is not int or pin['revision'] < 1 or
                not all(isinstance(pin[k], str) for k in ('question_id', 'revision_digest'))):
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
    for link in raw['links']:
        if not any(isinstance(link[k], str) for k in ('from', 'to')):
            raise ValueError('적어도 한 끝점은 현재 변경분의 칸이어야 합니다')
        links.append({'from': endpoint(link['from']), 'to': endpoint(link['to']),
                      'verb': link['verb'].strip(), 'scope': link['scope'].strip(),
                      'sources': sources(link.get('sources', []))})
    if not nodes:
        raise ValueError('판단 변화가 없으면 change를 생략하세요')
    return {'nodes': nodes, 'links': links}
