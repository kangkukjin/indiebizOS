"""본문 없는 명사 — 아직 재는 법이 정해지지 않은 개념(docs/IBL_OPEN_NOUN_DESIGN_2026_12_22.md).

이름·역할·뜻·미정인 점만 가진 정의다. 부르면 지어낸 값이나 0건 대신 무엇이 정해지지 않았는지 말하고,
`suppose` 로 행을 넣은 세계에서만 계산한다. 그 답은 가정이라는 표시를 지니며 실제 쓰기의 근거가 되지 못한다.
"""
from ibl_v2_ir import Fault

KIND = 'undecided'
MARK = '아직 정해지지 않음'
# 명사를 부르지 않고 둘러 계산해 답하는 턴도 이 문장은 읽는다(2026-12-22 예행: 미정인 줄 알면서 답에서 뺐다).
ANSWERING = ('이 이름으로 답하려면, 부르지 않고 직접 계산했더라도 이번에 임시로 고른 기준과 그것이 아직 정해지지 않았다는 점을 '
             '답에 적고, 무엇으로 정할지 사용자에게 묻습니다.')


def is_open(definition):
    return bool(definition is not None and definition.data.get('open'))


def declared(node, value):
    """계약의 뜻·미정 → 선언에 더할 칸. 본문이 있다 = 정해졌다 가 언제나 참이게 지킨다."""
    def wrong(message):
        return Fault('COMPONENT_CONTRACT', f"{node.data['name']}: {message}", kind='compile')
    meaning, undecided = value.get('뜻'), value.get('미정')
    if '뜻' in value and (not isinstance(meaning, str) or not meaning.strip()):
        raise wrong('뜻은 이 개념이 무엇을 묻는지 적은 글자입니다.')
    if '미정' in value and (not isinstance(undecided, list) or not undecided
                          or any(not isinstance(p, str) or not p.strip() for p in undecided)):
        raise wrong('미정은 아직 정하지 못한 점을 적은 글자 목록입니다. 예: 미정:["금액으로 재나, 날수로 재나"].')
    if node.data.get('open'):
        from ibl_v2_nouns import noun_roles
        if not meaning or not undecided:
            raise wrong('본문이 없는 명사에는 뜻과 미정을 모두 적습니다. 예: :{뜻:"…",미정:["…"]}. '
                        '정할 것이 남지 않았으면 본문 {…}을 쓰세요.')
        if not noun_roles(node):
            raise wrong('본문이 없는 명사에는 역할이 하나 이상 필요합니다. 예: ($회사:"회사"=null).')
    elif undecided:
        raise wrong('본문이 있으면 정해진 명사입니다. 미정인 점이 남았으면 본문을 빼고, 정했으면 미정을 지우고 뜻에 적으세요.')
    return {**({'뜻': meaning.strip()} if meaning else {}), **({'미정': [p.strip() for p in undecided]} if undecided else {})}


def terms(definition):
    """{뜻, 미정} — 계약이 잘못됐으면 빈 것(잘못은 검사가 따로 말한다)."""
    from ibl_v2_component import declaration
    try:
        found = declaration(definition)
    except Fault:
        found = {}
    return {k: found[k] for k in ('뜻', '미정') if k in found}


def text(definition):
    own = terms(definition)
    return f"뜻: {own.get('뜻', '')} / 미정: {' · '.join(own.get('미정', ()))}"


# ── 검사 ─────────────────────────────────────────────────────────────────────
def warn_call(compiler, node, noun, definition, sid):
    if is_open(definition) and sid not in getattr(compiler, 'supposed_rows', ()):
        compiler.warn(node, 'UNDECIDED_NOUN', f"{noun}: {MARK}. 부르면 여기서 멈춥니다. {text(definition)}",
                      noun=noun, **terms(definition))


def warn_shadow(compiler, node):
    """저장된 미정 명사를 이 프로그램 안의 본문으로 덮는 정의."""
    from common.expression_parser import definition_key
    if not node.data.get('noun') or node.data.get('open'):
        return
    from noun_scope import find
    key = find(compiler.definitions, definition_key(node), getattr(compiler.definitions, 'project', None))
    stored = (compiler.definitions or {}).get(key)
    if not isinstance(stored, str) or '미정' not in stored:
        return
    from noun_library import _node
    if is_open(kept := _node(stored)):
        compiler.warn(node, 'UNDECIDED_SHADOW', f"{node.data['name']}은(는) {MARK} 명사인데 이 프로그램이 본문을 정했습니다. "
                      f"{text(kept)}", noun=node.data['name'], **terms(kept))


# ── 실행 ─────────────────────────────────────────────────────────────────────
def blocked(noun, definition, node):
    from ibl_v2_nouns import noun_roles
    details = {'noun': noun, **terms(definition), 'roles': {k: list(v) for k, v in noun_roles(definition).items()}, 'path': [noun]}
    return Fault('UNDECIDED_NOUN', _message(details), node, kind=KIND, details=details)


def _message(details):
    return (f"{' → '.join(details['path'])}: 아직 정해지지 않은 명사입니다. 뜻: {details.get('뜻', '')}. "
            f"미정: {' / '.join(details.get('미정', ()))}")


def through(fault, noun):
    """막은 명사까지 거쳐 온 길을 바깥 명사가 하나씩 적는다."""
    if fault.kind == KIND and fault.details['path'][0] != noun:
        fault.details['path'].insert(0, noun)
        fault.args = (_message(fault.details),)


def filled(noun, definition, changes, node):
    """가정이 행을 넣었는가. 아니면 여기서 멈춘다 — 빈 묶음을 물어도 0건이 되지 않는다."""
    from common.expression_nouns import list_view
    if not any(c.get('rows') is not None or list_view(c.get('add')) for c in changes):
        raise blocked(noun, definition, node)
    return True


def assume(runtime, node, noun, evidence):
    """가정으로 채운 답의 근거. 뒤의 계산이 무엇이든 이 사건이 조상으로 남는다."""
    eid = runtime.event(node, 'assumed', evidence, noun=noun)
    runtime.nouns.assumed[eid] = (noun,)
    return frozenset({eid})


def names(runtime, roots):
    """이 근거의 조상에 있는 가정된 명사들."""
    marks = runtime.nouns.assumed
    if not marks:
        return []
    pending, seen, found = list(roots), set(), set()
    with runtime.lock:
        while pending:
            eid = pending.pop()
            if eid in seen:
                continue
            seen.add(eid)
            found.update(marks.get(eid, ()))
            pending.extend(runtime.trace[eid - 1]['parents'])
    return sorted(found)


def before_write(runtime, node, roots, key):
    if found := names(runtime, roots):
        raise Fault('ASSUMED_EFFECT', f"[{key}]은(는) 가정한 답({', '.join(found)})에서 나온 값으로 실제 일을 하려 해서 멈췄습니다. "
                    '뜻을 정해 본문을 채운 뒤 하거나, 가정과 무관한 값으로 하세요.', node, kind='protocol', details={'assumed': found})


def report(runtime, result):
    """실행 결과에 붙는 표시."""
    found = names(runtime, result.evidence) if result is not None else []
    out = {'assumed': found} if found else {}
    if lost := list(runtime.nouns.missing.values()):
        out['not_found'] = {'note': '물은 대상을 원천이 알아보지 못했습니다(found:false=원천에 그런 번호가 없음, null=있는지 확인하지 못함). '
                                    '이 대상의 0건은 "관계가 없다"는 뜻이 아닙니다. 답에 그렇게 밝히고, 다른 번호나 이름으로 찾아보세요.',
                            'count': len(lost), 'items': lost[:20]}
    if left := list(runtime.nouns.left.values()):
        out['left_out'] = {'note': '종류가 섞였거나 날짜를 몰라 일부를 빼고 물은 자리입니다. 찾은 것은 맞지만 전부가 아닙니다 — 무엇을 몇 개 뺐는지 답에 밝히세요.',
                           'items': left[:20]}
    if records := list(runtime.nouns.told.values()):
        from noun_library import told
        out['confirmed'] = {'note': '읽은 원천 행에 사람이 확인한 것이 걸려 있습니다. 원천의 칸에는 이 확인이 들어 있지 않습니다 — 명사(예: [noun:저작], .저작)로 읽거나 '
                                    '직접 반영하고, 확인을 뒤집는 답을 말없이 하지 마세요.', 'items': [told(r) for r in records[:8]],
                            **({'more': len(records) - 8} if len(records) > 8 else {})}
    return out


# ── 개정 ─────────────────────────────────────────────────────────────────────
def settle(before, after, params):
    """개정이 정해 버리는 것을 드러낸다. 까닭을 적지 않은 저장은 거절한다(미리보기는 보여 주기만)."""
    was, now = terms(before).get('미정', []), terms(after).get('미정', [])
    gone, reopened = [p for p in was if p not in now], is_open(after) and not is_open(before)
    if not gone and not reopened:
        return {}
    reason, name = str(params.get('reason') or '').strip(), after.data['name']
    if not reason and params.get('dry_run') is not True:
        if reopened:
            raise Fault('UNDECIDED_NOUN', f"{name}의 본문을 빼면 이 명사에 기대는 것들이 답하지 못합니다. 까닭을 reason에 적으세요.", kind='compile')
        raise Fault('UNDECIDED_NOUN', f"이 개정은 {name}의 미정인 점을 정합니다: {' / '.join(gone)}. 뜻을 정하는 선택이면 저장하기 전에 "
                    '사용자에게 선택지를 보여 주고 답을 받으세요. 그다음 누가 무엇으로 정했는지 reason에 적어 저장합니다.', kind='compile',
                    details={'미정': gone})
    if reopened:
        return {'reopened': now, 'reason': reason}
    return {'decided': {'미정': gone, 'reason': reason, 'note': '무엇을 어떻게 정했는지 사용자에게 보이는 답에 적으세요.'}}
