"""되풀이된 명사 결합 — 이름을 붙일 만한 개념의 후보를 실행 기록에서 센다(설계서 §6·§18).

세기만 한다. 이름을 붙일지는 되돌아보기가 판단해 제안하고, 저장은 실행자가 평소 권한으로 한다. 사물의 번호·날짜
같은 값은 부를 때마다 다르므로 꼴에서 뺀다: 어느 명사의 어느 역할에 무엇이 들어갔는가만 견준다.
"""
import re

from ibl_v2_ir import Node
from ibl_v2_parser import parse

LEAST = 3                       # 서로 다른 일 이만큼에서 나와야 되풀이다
QUANTIFIERS = {'every', 'atleast', 'none', 'through'}
SETS = {'union', 'intersection', 'difference'}
_NOUN = re.compile(r'\[noun:([^\]]+)\]')


def combined(shape):
    return len(_NOUN.findall(shape)) > 1 or any(f'{q}(' in shape for q in QUANTIFIERS)


class _Reader:
    """한 프로그램의 명사 결합들. 변수는 묶인 식으로 풀어 읽는다."""

    def __init__(self):
        self.shapes, self.named = set(), {}

    def value(self, node, env):
        if not isinstance(node, Node):
            return None
        kind, data = node.kind, node.data
        if kind == 'ref':
            return env.get(data['name'])
        if kind == 'field':
            base = self.value(data['base'], env)
            return base if base is None or data['key'] == 'items' else f"{base}.{data['key']}"
        if kind == 'call' and data['node'] == 'noun':
            params = data.get('params')
            fields = params.data.get('fields', {}) if isinstance(params, Node) and params.kind == 'record' else {}
            inner = {k: self.value(v, env) for k, v in fields.items()}
            roles = ', '.join(f'{k}:{v}' for k, v in sorted(inner.items()) if v)
            return f"[noun:{data['action']}]" + (f'{{{roles}}}' if roles else '')
        if kind == 'pure_call' and isinstance(data.get('fn'), Node) and data['fn'].kind == 'builtin':
            name, args = data['fn'].data['name'], [self.value(a, env) for a in data.get('args', ())]
            if name in QUANTIFIERS and args:
                return f"{name}({'n, ' if name == 'atleast' else ''}{args[-1] or '…'})"
            if name in SETS and any(args):
                return f"{name}({', '.join(a or '…' for a in args)})"
        return None

    def walk(self, node, env):
        if isinstance(node, dict):
            node = list(node.values())
        if isinstance(node, (list, tuple)):
            for one in node:
                self.walk(one, env)
            return None
        if not isinstance(node, Node):
            return None
        data = node.data
        if node.kind == 'sequence':
            env, last = dict(env), None
            for one in data['statements']:
                last = self.walk(one, env)
                if one.kind == 'bind':
                    env[one.data['name']] = self.value(one.data['value'], env)
            return last
        if node.kind == 'def':
            inner = _Reader()
            result = inner.walk(data['body'], {})
            if data.get('noun'):
                self.named[data['name']] = (result, inner.shapes)
            return None
        if node.kind == 'lambda':
            own = {p if isinstance(p, str) else getattr(p, 'data', {}).get('name') for p in data.get('params', ())}
            self.walk(data['body'], {k: v for k, v in env.items() if k not in own})
            return None
        if node.kind in ('call', 'pure_call'):
            shape = self.value(node, env)
            if shape and combined(shape) and shape.partition('(')[0] not in QUANTIFIERS:
                self.shapes.add(shape)
        self.walk(data, env)
        return self.value(data.get('value'), env) if node.kind == 'return' else None


def read(code):
    """(결합의 꼴들, {이 글이 정의한 명사: (돌려주는 꼴, 본문의 결합들)})."""
    reader = _Reader()
    reader.walk(parse(code), {})
    return reader.shapes, reader.named


def _readable(code):
    try:
        return read(code)
    except Exception:           # 옛 문법으로 쓴 글 하나가 세기를 멈추지 않는다
        return set(), {}


def _origin():
    """실사용은 실사용끼리 센다. 예행에서 되풀이한 것은 주인의 개념이 아니다(예행 턴 안에서는 둘 다 본다)."""
    from episode_logger import _episode_source
    source = _episode_source()
    return None if source == 'training' else source


def recurring(task, *, definitions=None):
    """이 일에서 쓴 명사 결합 가운데 여러 일에서 되풀이됐고 아직 이름이 없는 것.

    [{shape, tasks, inside, example}] — inside = 본문에서 이 결합을 쓰는 저장된 명사들. 큰 결합이 똑같이
    되풀이됐으면 그 안의 작은 결합은 따로 말하지 않는다.
    """
    from ibl_code_corpus import naming_offers, noun_programs
    from member_runtime import is_member
    if not task or is_member():     # 회원의 프로그램은 원장에 적지 않는다
        return []
    source = _origin()
    here = set().union(*(_readable(r['code'])[0] for r in noun_programs(task=task, source=source)), set())
    if not here:
        return []
    found, example = {s: set() for s in here}, {}
    for name in {_NOUN.search(s)[1] for s in here}:
        for row in noun_programs(name, source=source):
            for shape in here & _readable(row['code'])[0]:
                found[shape] |= row['tasks']
                example.setdefault(shape, row['code'])
    offered = naming_offers()
    enough = {s: len(t) for s, t in found.items() if len(t) >= LEAST and len(t) >= 2 * offered.get(s, 0)}
    if not enough:
        return []
    if definitions is None:
        from ibl_v2_store import definitions as current
        definitions = current()
    saved = {k: v for key, code in definitions.items() if key.startswith('noun:') and code
             for k, v in _readable(code)[1].items()}
    bare = lambda shape: shape and re.sub(r'(?<=[\]})])\.[^.{}()\[\]]+$', '', shape)
    named = {bare(result) for result, _ in saved.values()}
    return [{'shape': s, 'tasks': n, 'example': example.get(s, ''),
             'inside': sorted(k for k, (_, shapes) in saved.items() if s in shapes)}
            for s, n in sorted(enough.items(), key=lambda x: (-x[1], x[0]))
            if s not in named and not any(s != t and s in t and m >= n for t, m in enough.items())]


def offered(rows, task):
    """판단까지 간 것만 적는다. 두 배로 되풀이될 때까지 같은 것을 다시 묻지 않는다."""
    from ibl_code_corpus import record_naming_offer
    for r in rows:
        record_naming_offer(r['shape'], r['tasks'], task)


def telling(rows):
    """되돌아보기의 입력에 놓는 구획. 셀 것이 없으면 빈 글."""
    if not rows:
        return ''
    lines = []
    for r in rows:
        lines.append(f"- {r['shape']} — 이 턴까지 서로 다른 일 {r['tasks']}건"
                     + (f". 저장된 명사 {', '.join(r['inside'])}의 본문에도 있다" if r['inside'] else ''))
    return ("\n[이름 없이 되풀이된 명사 결합 — 하네스가 실행 기록에서 셈]\n" + "\n".join(lines) + "\n"
            "사용자의 말로 부를 만한 한 개념이면 2번에 이름과 뜻 한 줄을 제안한다. 저장할지는 실행자가 정한다. "
            "모양만 같고 한 개념이 아니면 적지 않는다. 이것으로 판정을 바꾸지 않는다.\n")
