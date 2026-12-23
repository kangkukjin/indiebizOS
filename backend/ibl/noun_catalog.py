"""항상 보이는 명사 사전(docs/IBL_NOUN_LANGUAGE_DESIGN_2026_12_22.md §5·§7.3·§20).

늘 보이는 이름은 매 턴 세금을 문다. 그래서 어느 일에서나 쓰는 것으로 고른 명사(function_exposure)와 지금 프로젝트의
명사만 싣고, 특정 업무의 명사는 그 업무의 가이드가 이름을 댄다. 실린 명사의 이름은 자리가 모자라도 빼지 않는다 —
설명, 보통 인자 순으로 줄이고 줄였다고 말한다. 이름의 선정 말고는 모두 정의와 어휘 선언에서 계산한다.
"""
import logging
import time

from ibl_noun_open import MARK

BUDGET = 8000
_cache = {'t': 0.0, 'key': None, 'text': ''}
HEAD = ('<ibl_nouns note="[noun:이름]{역할:값}=그 관계의 행, 뒤의 .다른역할=그 쪽의 사물들. 역할에는 사물·다른 명사의 .역할·한정'
        '(every/atleast/none/through)을 넣는다. 괄호=(역할:종류; 보통 인자). 열=행의 다른 칸. '
        '열에 날짜가 있으면 괄호에 없어도 부터(그날 넣음)·까지(그날 뺌)로 거른다. '
        '정의·예·쓰는 곳은 describe:[&quot;noun:이름&quot;]. 여기에는 어느 일에서나 쓰는 명사만 있다. 특정 업무의 명사는 '
        '그 업무의 가이드에 이름이 있고 같은 꼴로 부른다.">')
UNLISTED = ('상시 사전에는 실리지 않습니다. 다음에도 쓰려면 이 명사를 쓰는 업무의 가이드나 기억 지도에 '
            '이름과 언제 쓰는지를 한 줄 적으세요.')


TELLING = ('같다·다르다는 말을 들으면 적는다(답에만 말하면 다음에 잊는다). 둘이 하나: [self:workflow]{op:"same",things:[둘],basis:"근거"}. '
           '동명이인처럼 한 번호를 다른 이가 함께 씀: things:[그것],apart:[다른 쪽이 나온 사물]. 되돌리기: undo:true.')


def _may_tell(allowed):
    from ibl_access import action_visible, load_nodes_raw
    config = (load_nodes_raw().get('nodes', {}).get('self', {}).get('actions') or {}).get('workflow')
    return bool(config) and (allowed is None or 'self' in allowed) and _own_ledger() and action_visible('self', 'workflow', config)


def _own_ledger():
    """이 주체가 읽어도 되는 정의 원장이 있는가 — 회원은 자기 폴더의 것뿐이다."""
    from boot_paths import member_folder
    from member_runtime import is_member
    return not is_member() or member_folder() is not None


def _short(source, limit=24):
    return source if len(source) <= limit else '…'


def _columns(contract):
    try:
        item = contract['result_contract']['fields']['items']['item']
    except (KeyError, TypeError):
        return []
    return [k for k in item.get('fields', {}) if k not in contract['noun']['gives']] if item.get('type') == 'Record' else []


def entries(allowed=None, sources=None):
    """[{name, roles, gives, needs, params, columns, note}] — 이 몸과 허용 범위에서 부를 수 있는 활성 명사."""
    import function_store
    from ibl_registry import code_is_own
    from ibl_v2_store import describe_in_view, library
    from part_references import source_availability
    from ibl_access import action_visible, load_nodes_raw
    from member_runtime import is_member
    known = library() if sources is None else sources
    notes = {r['name']: r.get('description') or '' for r in function_store.snapshot()['records'].values()
             if r.get('state') == 'active'} if _own_ledger() else {}
    usable = lambda _actions: True
    if is_member():
        from function_library import opened
        notes = {**{k: r.get('description') or '' for k, r in opened().items()}, **notes}
        nodes_raw = load_nodes_raw().get('nodes', {})
        usable = lambda actions: all(action_visible(n, a, (nodes_raw.get(n, {}).get('actions') or {}).get(a) or {'prompt_hidden': True})
                                     for n, _, a in (x.partition(':') for x in actions) if n not in ('fn', 'noun'))
    inspect, out = None, []
    from noun_library import description_of
    from noun_scope import project_of, visible
    for name, key in sorted(visible(known, getattr(known, 'project', None)).items()):
        source = known[key]
        if not source:
            continue
        if not code_is_own(source) or source_availability(source)[1]:
            continue
        inspect = inspect or describe_in_view(None)
        contract = inspect(name).get('callable_contract')
        if not contract or 'noun' not in contract:
            continue
        nodes = {a.split(':')[0] for a in contract['actions']} - {'fn', 'noun'}
        if allowed is not None and not nodes <= set(allowed) or not usable(contract['actions']):
            continue
        noun, defaults = contract['noun'], contract['default_expressions']
        plain = [k if k not in defaults or defaults[k] == 'null' else f'{k}={_short(defaults[k])}'
                 for k in contract['params'] if k not in noun['roles']]
        needs = list(noun['needs']) or [k for k in contract['required']]
        note = notes.get(key, '') or description_of(source, '', '')     # 설명이 없으면 정의에 적은 뜻
        if project_of(key):
            note = ('이 프로젝트의 명사' + (', 같은 이름의 개인 명사를 가림' if name in known else '') + (' — ' + note if note else ''))
        out.append({'name': name[5:], 'roles': noun['roles'], 'gives': noun['gives'], 'needs': needs, 'either': bool(noun['needs']),
                    'params': plain, 'columns': _columns(contract), 'note': note, 'key': key,
                    **({'undecided': noun['undecided']} if 'undecided' in noun else {})})
    _waiting(out, known)
    return out


def _waiting(rows, known):
    """정해지지 않은 명사에 기대는 명사 — 부르면 어디서 막히는지 부르기 전에 보인다."""
    from noun_library import used_by
    for row in [r for r in rows if 'undecided' in r]:
        leaning = set(used_by(row['key'], known))
        for other in rows:
            if other['key'] in leaning and 'undecided' not in other:
                other.setdefault('waits', []).append(row['name'])


def _line(row, note=True, plain=True):
    roles = ', '.join(f"{k}:{'|'.join(v)}" for k, v in row['roles'].items())
    inside = roles + ('; ' + ', '.join(row['params']) if plain and row['params'] else '')
    text = f"{row['name']}({inside})"
    if row['gives'] and row['gives'] != row['roles']:
        text += '→' + ', '.join(row['gives'])
    if row['needs']:
        text += ' ' + '·'.join(row['needs']) + (' 중 하나 필요' if row['either'] and len(row['needs']) > 1 else ' 필요')
    if plain and row['columns']:
        text += ' 열 ' + '·'.join(row['columns'])
    if 'undecided' in row:
        text += f' [{MARK}]'
        if note:
            own = row['undecided']
            meaning = row['note'] if own['뜻'] in row['note'] else own['뜻'] + (' — ' + row['note'] if row['note'] else '')
            return f"{text} — {meaning} · 미정: {' / '.join(own['미정'])}"
    if row.get('waits'):
        text += f" [{'·'.join(row['waits'])}이(가) 정해져야 답함]"
    return text + (' — ' + row['note'] if note and row['note'] else '')


def abilities(allowed=None):
    """{종류: [그 종류의 사물을 받는 동사]} — 어휘의 thing_args 와 저장된 종류별 방법을 뒤집은 표."""
    from ibl_access import action_visible, load_nodes_raw
    from ibl_v2_methods import split
    from ibl_v2_store import library
    out = {}
    for node, spec in load_nodes_raw().get('nodes', {}).items():
        if allowed is not None and node not in allowed:
            continue
        for action, config in spec.get('actions', {}).items():
            if not isinstance(config, dict) or not config.get('thing_args') or not action_visible(node, action, config):
                continue
            for arg, given in config['thing_args'].items():
                kinds = given['kind'] if isinstance(given['kind'], list) else [given['kind']]
                for kind in kinds:
                    out.setdefault(kind, []).append(f'{node}:{action}{{{arg}}}')
    for key in library():
        verb, kinds = split(key)
        for kind in kinds:
            out.setdefault(kind, []).append(f'fn:{verb}')
    return {kind: list(dict.fromkeys(out[kind])) for kind in sorted(out)}


def _scripts(node, action, ident):
    from pathlib import Path
    from capability_changes import read_registry
    from member_runtime import is_member
    from runtime_utils import get_base_path
    if is_member():
        return {}
    return {f'{node}:{action}{{{ident}:"{sid}"}}': [r['noun'] for r in entry['yields']]
            for sid, entry in read_registry(Path(get_base_path())).items() if entry.get('yields')}


def given_by(allowed=None):
    """{동사: [그 결과에 붙는 명사]} — 어휘의 yields 선언."""
    from ibl_access import action_visible, load_nodes_raw
    out = {}
    for node, spec in load_nodes_raw().get('nodes', {}).items():
        if allowed is not None and node not in allowed:
            continue
        for action, config in spec.get('actions', {}).items():
            if isinstance(config, dict) and config.get('yields') and action_visible(node, action, config):
                declared = config['yields']
                for op, rows in (declared.items() if isinstance(declared, dict) else (('', declared),)):
                    if isinstance(rows, dict):
                        out.update(_scripts(node, action, rows['registered']))
                        continue
                    out[f'{node}:{action}' + (f'.{op}' if op else '')] = [r['noun'] for r in rows]
    return out


def _defined():
    from ibl_v2_store import library
    from noun_scope import base
    return {base(key)[5:] for key in library() if base(key).startswith('noun:')}


def columns(given):
    """{사물 칸: [그 칸을 내는 동사]} — 명사가 아니라 사물 하나씩을 내는 선언(이름이 어느 명사도 아닌 것)."""
    out, known = {}, _defined()
    for verb, nouns in given.items():
        for noun in nouns:
            if noun not in known:
                out.setdefault(noun, []).append(verb)
    return out


def _columns_line(given):
    said = ' / '.join(f".{name}({len(verbs)}개 동사)" for name, verbs in sorted(columns(given).items()))
    return f'주소나 경로를 내는 동사의 결과에는 역할에 바로 넣는 사물 칸이 있다: {said}. 동사마다의 칸은 describe의 result_nouns.' if said else ''


def render(rows, able, given, budget=BUDGET, telling=False, things=''):
    if not rows and not able and not telling:
        return ''
    tail = [things] if things and rows else []
    if given:
        tail.append('동사 결과에 붙는 명사: ' + ' / '.join(f"{verb} → {'·'.join('.' + n for n in nouns)}" for verb, nouns in given.items()))
    if able:
        tail.append('종류별로 그 사물을 바로 받는 동사: ' + ' / '.join(f"{kind} → {', '.join(verbs)}" for kind, verbs in able.items()))
    if telling:
        tail.append(TELLING)
    fixed = len(HEAD) + sum(len(x) + 1 for x in tail) + 200
    noted = [bool(r['note'] or 'undecided' in r) for r in rows]
    plain = True

    def lines():
        return [_line(r, n, plain) for r, n in zip(rows, noted)]
    # 뒤에서부터 설명을 줄이고, 그래도 넘치면 보통 인자를 뺀다. 이름과 역할은 남는다.
    cut = 0
    for index in reversed(range(len(rows))):
        if fixed + sum(len(x) + 1 for x in lines()) <= budget:
            break
        if noted[index]:
            noted[index], cut = False, cut + 1
    if fixed + sum(len(x) + 1 for x in lines()) > budget:
        plain = False
    body = lines()
    if cut or not plain:
        body.append(f"(자리가 모자라 설명 {cut}개{'' if plain else '와 보통 인자'}를 줄였다. 실린 이름은 그대로다. 전체는 describe.)")
    if any('undecided' in r for r in rows):
        body.append(f'({MARK}=이름과 뜻만 있는 명사. 다른 명사에서 쓸 수 있고, 부르면 미정인 점을 돌려준다.)')
    return '\n'.join([HEAD, *body, *tail, '</ibl_nouns>'])


def listed(key):
    """이 원장 열쇠의 명사가 상시 사전에 서는가 — 고른 이름이거나, 보이는 범위가 이미 그 프로젝트로 좁은 것."""
    from function_exposure import noun_names
    from noun_scope import project_of
    return bool(project_of(key)) or key[5:] in noun_names()


def yielded_by(name, allowed=None):
    """describe 에 더하는 것 — 이 동사의 결과에 붙는 명사 {op 또는 '': [이름]}. 스크립트의 것은 스크립트마다 달라 뺀다."""
    return {verb[len(name) + 1:]: nouns for verb, nouns in given_by(allowed).items()
            if verb == name or verb.startswith(name + '.')}


def nouns_map(allowed=None, project_path=None):
    """`<ibl_nouns>` 구획. 정의·어휘·선정이 바뀌면 바로 새로 만든다."""
    import function_exposure
    import function_store
    from ibl_v2_ir import digest
    from ibl_v2_store import library
    from vocabulary_state import revision
    from noun_scope import scoped
    known = scoped(library(), project_path)
    key = (tuple(sorted(allowed)) if allowed is not None else None, known.project, revision(), function_exposure.noun_names(),
           digest({k: known[k] for k in sorted(known)}),
           (lambda c: (c['scope_id'], c['generation']))(function_store.catalog()) if _own_ledger() else None)
    if _cache['key'] == key and time.time() - _cache['t'] < 300:
        return _cache['text']
    try:
        rows = [r for r in entries(allowed, known) if listed(r['key'])]
        shown, kinds = {r['name'] for r in rows}, {k for r in rows for given in r['roles'].values() for k in given}
        # 실리지 않은 명사와 그 종류의 이야기는 describe 와 업무 가이드에 있다.
        able = {kind: verbs for kind, verbs in abilities(allowed).items() if kind in kinds}
        every = given_by(allowed)
        given = {verb: nouns for verb, nouns in every.items() if set(nouns) & shown}
        text = render(rows, able, given, telling=_may_tell(allowed), things=_columns_line(every))
    except Exception:
        # 사전 하나가 막혀 대화가 멈추면 안 된다. 다만 조용히 비우지 않는다.
        logging.getLogger(__name__).warning('명사 사전을 만들지 못했습니다', exc_info=True)
        return ''
    _cache.update(t=time.time(), key=key, text=text)
    return text


def details(name, allowed=None):
    """describe:["noun:이름"] 에 더하는 것 — 예, 이 명사를 쓰는 정의, 이 종류로 할 수 있는 일."""
    from ibl_v2_store import library
    from noun_library import confirmed, examples, used_by
    from noun_scope import base, find, project_of
    known = library()
    key = find(known, 'noun:' + name, known.project)
    if key not in known or not known[key]:
        return {}
    from ibl_v2_nouns import noun_roles
    from noun_library import _node
    from ibl_noun_open import ANSWERING, is_open, terms
    able, own = abilities(allowed), terms(_node(known[key]))
    kinds = {k for kinds in noun_roles(_node(known[key])).values() for k in kinds}
    return {'source': known[key], **own, **({'state': MARK, 'answering': ANSWERING} if is_open(_node(known[key])) else {}), 'examples': len(examples(known[key])), 'used_by': used_by(key, known),
            'can_do': {kind: able[kind] for kind in sorted(kinds) if kind in able}, **confirmed(kinds),
            **({'renamed_to': base(key)[5:]} if base(key) != 'noun:' + name else {}),
            **({'project': project_of(key), 'shadows_personal': base(key) in known} if project_of(key) else {})}
