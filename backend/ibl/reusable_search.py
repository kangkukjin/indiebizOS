"""소유자 시스템 AI가 명시적으로 요청한 현재 부품 검색. 정의와 실행 권한은 원장이 소유한다."""
import json
from time import monotonic

from reusable_catalog import explicit_matches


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


def _scripts(query, limit):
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
    for row, _ in explicit_matches(query, rows):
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


def _functions(query, allowed, limit):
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
    # 계약 확인 비용은 질의에 맞는 후보에만 든다. 허용 검사 전에는 한도를 적용하지 않는다.
    matches = explicit_matches(query, rows)
    if not matches:
        return []
    with function_store.using(view):
        inspect = describe_in_view(allowed)
        for row, _ in matches:
            name = row['name']
            source = sources[name]
            deps = words(source, sources)
            if allowed is not None and any(key.partition(':')[0] not in allowed for key in deps):
                continue
            if not code_is_own(source) or unavailable(deps):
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
    return {'kind': kind, 'name': row['name'], 'id': row['id'], 'revision': row['revision'],
            'matched_by': reason, 'inspect': inspect, 'effects': 'unknown',
            'description': '', 'description_omitted': bool(row.get('description'))}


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
    rows, errors = [], 0
    try:
        rows.extend(_scripts(query, limit))
    except Exception:
        errors += 1
    try:
        rows.extend(_functions(query, reader[1], limit))
    except Exception:
        errors += 1
    if reader != _reader():
        return denied
    if errors == 2:
        out = {'success': False, 'complete': False, 'error': '부품 원장을 조회하지 못했습니다.'}
    else:
        out = _bounded(explicit_matches(query, rows), limit, not errors)
    from reusable_usage import lookup
    lookup('combined', out, started)
    return out
