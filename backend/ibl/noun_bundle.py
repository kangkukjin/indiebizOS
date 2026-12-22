"""정의를 다른 몸으로 — 기대는 것까지 함께, 의존 순서대로 (설계서 §8).

내보내기는 `[self:workflow]{op:"detail"}.bundle`, 받기는 `[self:workflow]{op:"save", bundle:[…]}` 다. 나르는 일은
이미 있는 공유 동사가 한다. 가는 것은 낱말뿐이다: 관측·같음의 기록은 이 몸의 자료라 따라가지 않는다.
"""
from ibl_v2_ir import Fault


def leans_on(key, library):
    """이 정의가 부르는 저장 정의의 원장 열쇠."""
    from ibl_v2_methods import methods
    from ibl_v2_parser import parse
    from ibl_v2_repair_graph import walk
    from noun_library import calls
    from noun_scope import find, project_of
    source, names = library[key], set()
    for name in calls(source):
        names.add(find(library, name, project_of(key)))
    for node in walk(parse(source)):
        if node.kind == 'call' and node.data.get('node') == 'fn':
            name = getattr(library, 'aliases', {}).get(node.data['action'], node.data['action'])
            names.update(methods(library, name).values() if methods(library, name) else [name])
    return sorted(n for n in names if n != key and library.get(n))


def pack(key, library, descriptions=None):
    """[{name, code, description}] — 앞의 것이 뒤의 것보다 먼저 저장되면 된다."""
    from noun_scope import base
    order, seen = [], set()

    def visit(name):
        if name in seen:
            return
        seen.add(name)
        for needed in leans_on(name, library):
            visit(needed)
        order.append(name)
    visit(key)
    names = [base(n) for n in order]
    if len(set(names)) != len(names):
        return []           # 같은 이름의 개인·프로젝트 명사를 함께 쓰는 정의는 한 이름공간으로 옮길 수 없다.
    return [{'name': base(n), 'code': library[n], 'description': (descriptions or {}).get(n, '')} for n in order]


def unpack(bundle, project_path, params):
    """묶음을 받는다. 하나라도 이 몸의 낱말과 충돌하거나 여기서 성립하지 않으면 아무것도 저장하지 않는다."""
    import copy
    import noun_library
    import noun_scope
    from function_library import register
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    from ibl_v2_store import definition_name, library
    if not isinstance(bundle, list) or not bundle or any(not isinstance(b, dict) or not isinstance(b.get('code'), str) for b in bundle):
        raise Fault('NOUN_BUNDLE', 'bundle은 detail이 준 [{name, code, description}] 목록입니다.', kind='compile')
    here, asked = noun_scope.current(project_path), params.get('scope')
    if asked not in (None, 'project', 'personal') or asked == 'project' and not here:
        raise Fault('NOUN_SCOPE', 'scope는 "personal" 또는 "project"입니다. project는 프로젝트 안에서만 씁니다.', kind='compile')
    registry, known = load_registry(project_path), library()
    after, fresh, kept, taken = copy.deepcopy(known), [], [], []
    for item in bundle:
        name = definition_name(item['code'])
        if asked == 'project' and name.startswith('noun:'):
            name = noun_scope.ledger_key(name, here)
        if known.get(name) or name in known.conflicts:
            (kept if known.get(name) == item['code'] else taken).append(name)
            continue
        after[name] = item['code']
        fresh.append((name, item))
    if taken:
        raise Fault('NOUN_BUNDLE', f"이 몸에 같은 이름의 다른 정의가 있습니다: {', '.join(taken)}. 뜻을 비교해 여기의 것을 고치거나, "
                                   "받는 정의의 이름을 바꾸세요. 아무것도 저장하지 않았습니다.", kind='compile')
    after.interfaces.clear()
    for name, item in fresh:
        plan = compile_program(item['code'], registry, definitions=noun_library._at(after, name))
        if plan.issues:
            raise Fault(plan.issues[0]['code'], f"[{name}] 이 몸에서 성립하지 않습니다: {plan.issues[0]['message']} "
                                                "아무것도 저장하지 않았습니다.", kind='compile')
    noun_library.verify({name for name, _ in fresh}, after, registry)
    report = {'success': True, 'edition': 2, 'already_here': kept}
    if params.get('dry_run') is True:
        return {**report, 'dry_run': True, 'would_save': [name for name, _ in fresh]}
    saved = []
    for name, item in fresh:
        try:
            register(name, item['code'], str(item.get('description') or ''), edition=2, workflow_id=name)
        except (Fault, ValueError) as exc:
            return {'success': False, 'edition': 2, 'saved': saved, 'error': f'[{name}] {exc}'}
        saved.append(name)
    return {**report, 'saved': saved}
