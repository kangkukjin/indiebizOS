"""앱 행의 '할 수 있는 일' — describe 가 보여 주는 것과 같은 표에서 만든다(설계서 §7.3).

앱은 행이 어떤 사물인지만 적는다: `thing: {kind: 웹문서, id: url, label: title}`. 버튼은 어휘의 `thing_args` 에
`menu` 를 적은 동사와 저장된 종류별 방법(`[def:켜기]($기기:"티비")`)에서 나온다. 앱마다 손으로 적지 않는다.
"""
import logging

logger = logging.getLogger(__name__)
READS = {'pure', 'read_external', 'model'}


def _name(field):
    return '$item.' + field


def buttons(thing):
    """[{label, action, view?|confirm?}] — 그 사물 하나만 있으면 부를 수 있는 것."""
    from common.expression_parser import called_as
    from ibl_access import action_visible, load_nodes_raw
    from ibl_v2_methods import split
    from ibl_v2_store import library
    kind = thing['kind']
    source = f'thing("{kind}",{_name(thing["id"])}' + (f',{_name(thing["label"])}' if thing.get('label') else '') + ')'
    found = []
    for node, spec in load_nodes_raw().get('nodes', {}).items():
        for action, config in spec.get('actions', {}).items():
            table = config.get('thing_args') if isinstance(config, dict) else None
            if not table or not action_visible(node, action, config):
                continue
            for arg, given in table.items():
                kinds = given['kind'] if isinstance(given['kind'], list) else [given['kind']]
                if given.get('menu') and kind in kinds:
                    found.append({**given['menu'], 'action': f'[{node}:{action}]{{{arg}:{source}}}'})
    known = library()
    for key in known:
        verb, kinds = split(key)
        if kind in kinds and known[key]:
            from noun_library import definition_params
            params = definition_params(known[key])
            if all(default is not None for default in list(params.values())[1:]):
                found.append({'label': verb, 'action': f'[{called_as(key)}]{{{next(iter(params))}:{source}}}'})
    return [made for one in found if (made := _checked(one, thing))]


def _checked(button, thing):
    """실행기가 거절할 버튼은 내놓지 않고, 읽기가 아닌 일은 누르기 전에 묻는다."""
    from function_library import compile_current
    from ibl_v2_types import TEXT, Type
    plan = compile_current('return ' + button['action'], inputs={}, input_types={
        'item': Type('Record', tuple((thing[k], TEXT) for k in ('id', 'label') if thing.get(k)))})
    if plan.issues:
        logger.info('항목 메뉴에서 뺌 %s: %s', button['action'], plan.issues[0]['message'])
        return None
    if set(plan.effects) - READS and not button.get('confirm'):
        button = {**button, 'confirm': f"{button['label']} — 실행할까요?"}
    return button


def expand(view, made=None):
    """뷰 선언의 `thing` 을 `menu` 로 바꾼 새 선언."""
    made = {} if made is None else made
    if isinstance(view, list):
        return [expand(item, made) for item in view]
    if not isinstance(view, dict):
        return view
    out = {k: expand(v, made) if isinstance(v, (dict, list)) else v for k, v in view.items()}
    thing = view.get('thing')
    if view.get('type') == 'card_list' and isinstance(thing, dict):
        key = tuple(sorted(thing.items()))
        if key not in made:
            try:
                made[key] = buttons(thing)
            except Exception:       # 메뉴 하나가 앱 전체를 막지 않는다.
                logger.warning('항목 메뉴를 만들지 못했습니다: %s', thing, exc_info=True)
                made[key] = []
        out.pop('thing')
        if made[key]:
            out['menu'] = made[key]
    return out


def has_things(value):
    if isinstance(value, dict):
        return value.get('type') == 'card_list' and isinstance(value.get('thing'), dict) or any(map(has_things, value.values()))
    return isinstance(value, list) and any(map(has_things, value))
