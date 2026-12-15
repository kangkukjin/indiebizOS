"""공개 교재와 현재 정의가 일치할 때만 호출 예문의 용도를 발견에 쓴다."""
import json
import logging


def _lessons():
    """소개할 연산과 예문은 교재에서 지정한다. 원장의 개인 설명·사용 이력은 쓰지 않는다."""
    from runtime_utils import get_base_path

    path = get_base_path() / 'data/idioms/legacy_port_seeds.json'
    try:
        rows = json.loads(path.read_text(encoding='utf-8'))
        seeds = {r['alias']: r for r in rows if r.get('alias') and r.get('edition') == 2}
        lessons = {}
        for row in rows:
            link = row.get('discovery')
            if not link or row.get('edition') != 2 or row.get('alias'):
                continue
            name = link['function']
            seed = seeds[name]
            if (not isinstance(link['actions'], list) or not all(isinstance(a, str) for a in link['actions'])
                    or not row['ibl_code'].startswith(f'#!ibl edition=2\n[fn:{name}]')
                    or not all(isinstance(s, str) and s.strip()
                               for s in (seed['ibl_code'], seed['intent'], row['intent']))):
                continue
            lessons[name] = (seed, row)
        return lessons
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def add_examples(rows, sources):
    """허용된 후보에만 검색용 예문을 붙인다. 실제 응답에는 원장의 현재 계약만 쓴다."""
    lessons = _lessons()
    for row in rows:
        name = row['name']
        if name in lessons:
            seed, example = lessons[name]
            if sources[name].strip() == seed['ibl_code'].strip():
                row['example_intent'] = example['intent']


def direct_scope():
    import principal
    import execution_turn
    import thread_context
    from clue_experience import current_origin

    turn = execution_turn.current()
    if (not turn or not principal.is_owner()
            or turn.context.get('task_origin') != 'user' or turn.context.get('surface')
            or thread_context.get_current_surface() or not current_origin()):
        return None
    current = thread_context.get_allowed_nodes()
    initial = turn.context.get('allowed_nodes')
    limits = [frozenset(nodes) for nodes in (initial, current) if nodes is not None]
    allowed = frozenset.intersection(*limits) if limits else None
    return id(turn), allowed, turn.agent


def related(names, allowed, registry):
    """현재 사용자 턴에서 성공한 어휘 조회에만, 검증된 순수 조합을 요청 전체 두 개까지."""
    from part_references import words
    import function_store
    from ibl_v2_compile import compile_program

    try:
        candidates = []
        for name, (seed, example) in _lessons().items():
            via = [key for key in names if key in example['discovery']['actions']]
            if via and 'fn:' + name not in names:
                candidates.append((name, seed, example, via))
        # 먼저 요청한 어휘와 여러 단계가 함께 맞는 조합을 우선한다.
        candidates.sort(key=lambda item: (-len(item[3]), names.index(item[3][0])))
        if not candidates:
            return []
        reader = direct_scope()
        if not reader:
            return []
        view = function_store.snapshot()
        cards = []
        for name, seed, example, via in candidates:
            try:
                current = function_store.resolve(name, view=view)
            except ValueError:
                continue
            source = seed['ibl_code']
            if (not current or current['name'] != name or current['edition'] != 2
                    or current['source'].strip() != source.strip()):
                continue
            deps = words(source, {})
            if not set(via) <= deps or not deps <= registry.keys():
                continue
            nodes = {key.partition(':')[0] for key in deps}
            if any(limit is not None and not nodes <= limit for limit in (allowed, reader[1])):
                continue
            permitted = {key: registry[key] for key in deps}
            # 해당 정의만 컴파일한다. 다른 개인 함수의 본문을 펼치거나 예문을 실행하지 않는다.
            plan = compile_program(example['ibl_code'], permitted, definitions={name: source})
            if plan.issues or plan.effects != {'pure'}:
                continue
            card = {'via': via, 'when': seed['intent'], 'inspect': {'describe': ['fn:' + name]}}
            if len(json.dumps(cards + [card], ensure_ascii=False)) <= 420:
                cards.append(card)
            if len(cards) == 2:
                break
        return cards if reader == direct_scope() else []
    except Exception:
        logging.getLogger(__name__).debug('관용구 교재를 생략합니다', exc_info=True)
        return []
