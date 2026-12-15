"""소유자 시스템 AI가 명시적으로 요청한 현재 부품 검색. 정의와 실행 권한은 원장이 소유한다."""
import json
from time import monotonic

from reusable_purpose import Purpose


def _reader():
    import principal
    import execution_turn
    import thread_context
    from clue_experience import current_origin

    turn = execution_turn.current()
    if (not turn or turn.agent != 'system_ai' or not principal.is_owner()
            or turn.context.get('task_origin') != 'user' or turn.context.get('surface')
            or thread_context.get_current_surface() or not current_origin()):
        return None
    current = thread_context.get_allowed_nodes()
    initial = turn.context.get('allowed_nodes')
    limits = [frozenset(nodes) for nodes in (initial, current) if nodes is not None]
    allowed = frozenset.intersection(*limits) if limits else None
    if allowed is not None and 'self' not in allowed:
        return None
    return id(turn), allowed


def inspection_hint(kind, allowed):
    """실패한 describe에만 제안한다. 사용자 입력을 코드로 만들거나 등록 여부를 노출하지 않는다."""
    if (allowed is not None and 'self' not in allowed) or _reader() is None:
        return {}
    hint = ('이름이 불확실하면 [self:workflow]{op:"search",query:"목적과 필요한 결과"}로 '
            '후보를 찾고 inspect로 계약을 확인하세요.')
    if kind == 'script':
        hint = ('등록 스크립트는 [self:script]의 op:"list"와 id로 확인하세요. '
                'id에는 script: 뒤의 이름만 씁니다. ' + hint)
    return {'hint': hint}


def _summary(contract):
    """검증할 수 있는 최상위 조건만 전달한다. 전체 계약이나 본문을 검색 카드에 복제하지 않는다."""
    if not isinstance(contract, dict):
        return {}
    short = {}
    params = contract.get('params')
    if isinstance(params, dict) and not contract.get('open_params'):
        short['inputs'] = list(params)
    result = contract.get('result')
    if isinstance(result, str):
        short['result_type'] = result
    elif isinstance(result, dict):
        short['result_fields'] = list(result)
    effects = contract.get('effects')
    if (isinstance(effects, list) and effects and not contract.get('variants')
            and all(e in ('pure', 'read_external', 'write_external', 'model') for e in effects)):
        short['effects'] = effects
    return short


def _scripts(purpose, limit):
    from common.pkg_utils import load_singleton
    from ibl_registry import load_nodes_installed
    from tool_loader import load_tool_handler

    config = load_nodes_installed()['nodes']['self']['actions'].get('script')
    if not config:
        return []
    handler = load_tool_handler(config['tool'])
    ops = load_singleton(handler.__file__, 'script_ops')
    entries = ops._read_registry()
    rows = [{'id': 'script:' + name, 'name': name, 'description': entry.get('description') or ''}
            for name, entry in entries.items() if not entry.get('phone_app')]
    visible = []
    if purpose.model is not None:
        rows = [r for r in rows if ops._script_path(entries[r['name']]).is_file()
                and ops._entry_item(r['name'], entries[r['name']], {})['runnable']]
    for row, _ in purpose.matches(rows):
        name = row['name']
        entry = entries[name]
        if not ops._script_path(entry).is_file():
            continue
        info = ops._entry_item(name, entry, {})
        if info['runnable']:
            visible.append({**row, 'revision': info['revision'],
                            'summary': _summary(info.get('callable_contract'))})
            if len(visible) > limit:
                break
    return visible


def _functions(purpose, allowed, limit):
    import function_store
    from ibl_registry import code_is_own
    from ibl_v2_store import describe_in_view
    from part_references import words, unavailable

    view = function_store.snapshot()
    definitions = {r['name']: r for r in view['records'].values()
                   if r.get('state') == 'active' and not r.get('problem')}
    sources = {name: row['source'] for name, row in definitions.items()}
    rows = [{'id': 'fn:' + name, 'name': name, 'revision': row['revision'],
             'description': row.get('description') or ''} for name, row in definitions.items()]
    visible = []

    def eligible(row):
        source = sources[row['name']]
        deps = words(source, sources)
        return ((allowed is None or all(key.partition(':')[0] in allowed for key in deps))
                and code_is_own(source) and not unavailable(deps))

    # 의미 비교 전에 의존 어휘까지 거른다. 컴파일 검사는 후보에 한정하고 통과한 뒤에만 센다.
    if purpose.model is not None:
        from vocabulary_state import inventory_scope
        with inventory_scope(pinned=True):
            rows = [row for row in rows if eligible(row)]
    matches = purpose.matches(rows)
    if not matches:
        return []
    with function_store.using(view):
        inspect = describe_in_view(allowed)
        for row, _ in matches:
            name = row['name']
            if not eligible(row):
                continue
            definition = inspect(name)
            if not definition.get('error'):
                visible.append({**row, 'summary': _summary(definition.get('callable_contract'))})
                if len(visible) > limit:
                    break
    return visible


def _card(row, reason):
    kind = row['id'].partition(':')[0]
    inspect = ({'describe': [row['id']]} if kind == 'fn' else
               {'code': '[self:script]' + json.dumps({'op': 'list', 'id': row['name']}, ensure_ascii=False)})
    return {'id': row['id'], 'description': '', 'kind': kind, 'name': row['name'],
            'revision': row['revision'], 'matched_by': reason, 'inspect': inspect,
            'effects': 'unknown', 'description_omitted': bool(row.get('description'))}


def _bounded(matches, limit, complete, budget=5000):
    items = []
    out = {'items': items, 'count': 0, 'complete': complete, 'more_available': bool(matches)}
    if not complete:
        out['reason'] = '일부 원장을 조회하지 못했습니다.'
        out['warning'] = out['reason']  # 정상 조회한 쪽의 행은 다음 연산에서 쓸 수 있다.

    def fits():
        # 실행기가 덧붙이는 성공 표시를 포함해 예산을 잰다.
        return len(json.dumps({'success': True, **out}, ensure_ascii=False)) <= budget

    for row, reason in matches[:limit]:
        items.append(_card(row, reason))
        out.update(count=len(items), more_available=len(matches) > len(items))
        if not fits():
            items.pop()
            out.update(count=len(items), more_available=True)
            break
    if matches and not items:
        return {'success': False, 'error': '검색 결과의 식별자가 응답 한도를 넘었습니다.'}
    for card, (row, _) in zip(items, matches):
        if card['description_omitted']:
            card.update(description=row['description'], description_omitted=False)
            if not fits():
                card.update(description='', description_omitted=True)
    for card, (row, _) in zip(items, matches):
        summary = row.get('summary')
        if summary:
            card.update(summary)
            if not fits():
                for key in summary:
                    card.pop(key)
                card['effects'] = 'unknown'
    # 안내가 실제 후보나 계약을 밀어내지 않도록 맨 마지막에 넣는다.
    if items:
        out['hint'] = 'id는 상세 조회 후보이다. 작업 대상과 결과가 맞는 후보의 inspect로 계약을 확인한 뒤 필요한 단계만 조합한다.'
    elif complete:
        out['hint'] = '일치하는 후보가 없다. 필요하면 대상과 원하는 결과를 두 어절 이상으로 적거나 직접 조합한다.'
    if not fits():
        out.pop('hint', None)
    return out


def search(params):
    reader = _reader()
    denied = {'success': False, 'denied': True, 'error': '본체 주인의 시스템 AI 직접 대화에서만 검색할 수 있습니다.'}
    if reader is None:
        return denied
    query, limit = params.get('query'), params.get('limit', 3)
    if (not isinstance(query, str) or not query.strip() or type(limit) is not int or not 1 <= limit <= 10
            or set(params) - {'op', 'query', 'limit', '_depth', '_wf_stack'}):
        return {'success': False, 'error': 'search에는 비어 있지 않은 query와 선택적 정수 limit(1~10)만 씁니다.'}
    started = monotonic()
    purpose = Purpose(query)
    rows, errors = [], 0
    try:
        rows.extend(_scripts(purpose, limit))
    except Exception:
        errors += 1
    if reader != _reader():
        return denied
    try:
        rows.extend(_functions(purpose, reader[1], limit))
    except Exception:
        errors += 1
    if reader != _reader():
        return denied
    if errors == 2:
        out = {'success': False, 'complete': False, 'error': '부품 원장을 조회하지 못했습니다.'}
    else:
        out = _bounded(purpose.matches(rows, merge=True), limit, not errors)
    from reusable_usage import lookup
    lookup('combined', out, started, purpose_status=purpose.status)
    return out
