"""파이썬 표기 → 기존 노드(2026-12-23 언어 개정, 사용자 승인).

정본 설계 = docs/IBL_PYTHON_EXPRESSION_DESIGN_2026_12_23.md. 여기서 새 노드 종류를 만들지 않는다 —
검사기·실행기·영수증·재개는 새 표기를 모른다. 못 받는 것은 대신 쓸 꼴을 말하며 거절한다.
노드의 정체는 종류와 자리(kind:start:end)이므로, 만들어 넣는 같은 종류의 노드는 자리를 겹치지 않는다.
"""
from dataclasses import dataclass, field, replace
import re

from common import expression_modules
from common.expression_ir import Fault, Node
from common.expression_methods import valid_spec
from common.expression_modules import MODULES
from common.expression_ops import KINDS, KIND_NAMES, kinds_text

COMPARISONS = frozenset({'==', '!=', '<', '>', '<=', '>=', 'in', 'not in', 'is', 'is not'})
AUGMENTED = frozenset({'+', '-', '*', '/', '//', '%', '**'})
CONSTANTS = {'True': True, 'False': False, 'None': None, 'true': True, 'false': False, 'null': None}

# 이름 붙인 인자의 자리. 빈 이름은 위치로만 받는 자리다.
KEYWORDS = {'sorted': ('', 'key', 'reverse'), 'enumerate': ('', 'start'), 'sum': ('', 'start'),
            'round': ('', 'ndigits'), '.split': ('', 'sep', 'maxsplit'), '.rsplit': ('', 'sep', 'maxsplit'), 'min': ('', 'key'), 'max': ('', 'key')}
KEYWORDS.update(expression_modules.KEYWORDS)

STATEMENTS = {
    'break': '`break`는 없습니다. 멈출 조건을 while 조건에 넣거나 [repeat:until:조건]{…}을 쓰세요.',
    'continue': '`continue`는 없습니다. 건너뛸 항목은 for의 목록을 [x for x in $목록 if 조건]으로 거르거나 if로 감싸세요.',
    'pass': '`pass`는 없습니다. 빈 블록은 {}로 둡니다.',
    'import': '`import`는 없습니다. 계산은 내장 함수로, 그 밖의 파이썬은 [self:script]로 부르세요.',
    'from': '`import`는 없습니다. 계산은 내장 함수로, 그 밖의 파이썬은 [self:script]로 부르세요.',
    'def': '함수는 [def:이름]($인자) { return … }로 정의하고 [fn:이름]{인자:값}으로 부릅니다.',
    'class': '`class`는 없습니다. 값은 레코드 {이름:값}, 동작은 [def:이름]으로 둡니다.',
    'try': '실패 처리는 [try]{…}[catch]{…}입니다.', 'raise': '멈추려면 assert 조건, "이유"를 쓰세요.',
    'with': '`with`는 없습니다. 파일은 [self:read]·[self:write]가 맡습니다.',
    'print': '`print`는 없습니다. 보일 값은 return으로 돌려주세요.', 'del': '값은 바뀌지 않습니다. 필요한 것만 새 이름에 담으세요.',
    'global': '바깥 이름은 함수의 인자로 받으세요.', 'yield': '여러 값은 목록으로 돌려주세요.',
    'async': '나란히 실행은 A & B 또는 [table:each]{parallel:n}입니다.',
    'await': '나란히 실행은 A & B 또는 [table:each]{parallel:n}입니다.',
}


@dataclass(frozen=True)
class Step:
    """이름 바꾸기 한 번 — 어떤 이름을 무엇으로 읽는가."""
    refs: dict = field(default_factory=dict)      # `$x` 를 읽는 자리에 놓을 노드
    bare: dict = field(default_factory=dict)      # `$` 없는 x
    plain: frozenset = frozenset()                # `$` 를 붙이지 않고 만든 이름
    index: str | None = None                      # 바깥 `$i` 를 이 이름으로(반복이 만드는 $i 와 가른다)

    def under(self, params):
        """이 이름들을 새로 만드는 안쪽에서 남는 일."""
        return Step({k: v for k, v in self.refs.items() if k not in params},
                    {k: v for k, v in self.bare.items() if k not in params},
                    self.plain - set(params), None if 'i' in params else self.index)

    def __bool__(self):
        return bool(self.refs or self.bare or self.index)


def at(node, kind, data):
    return Node(kind, node.start, node.end, data)


def ref(name):
    return lambda node: at(node, 'ref', {'name': name})


def builtin_call(name, start, end, *args):
    return Node('pure_call', start, end, {'fn': Node('builtin', start, end, {'name': name}), 'args': list(args)})


def rewrite(value, step, parser):
    if not step:
        return value
    if isinstance(value, dict):
        return {k: rewrite(v, step, parser) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(rewrite(v, step, parser) for v in value)
    if not isinstance(value, Node):
        return value
    kind, data = value.kind, value.data
    if kind == 'ref':
        name = data['name']
        return step.refs[name](value) if name in step.refs else \
            at(value, 'ref', {'name': step.index}) if name == 'i' and step.index else value
    if kind == 'builtin':
        return step.bare[data['name']](value) if data['name'] in step.bare else value
    if kind == 'lambda':
        return at(value, kind, {**data, 'body': rewrite(data['body'], step.under(data['params']), parser)})
    if kind == 'format' and value.id in parser.formats:
        # `$` 없이 만든 이름은 문자열을 읽은 뒤에야 알려진다 — 그 이름을 쓴 {x} 를 그때 보간으로 다시 읽는다.
        entry = parser.formats[value.id]
        entry['steps'].append(step)
        names = set().union(*(s.bare for s in entry['steps']))
        if names != entry['names'] and any(re.search(rf'\b{re.escape(n)}\b', entry['token'].text) for n in names):
            entry['names'] = names
            value = parser.format_text(entry['token'], names)
            pending = entry['steps']
        else:
            pending = [step]
        parts = value.data['parts']
        for one in list(pending):       # 보간 안에서는 `$` 없는 이름도 ref 다.
            parts = rewrite(parts, replace(one, refs={**one.bare, **one.refs}), parser)
        return at(value, kind, {'parts': parts})
    if kind == 'record':
        # 파이썬에서 {k: 1} 의 k 는 값이고 여기서는 글자다. 그 자리에 k 라는 이름이 있으면 어느 쪽인지 되묻는다.
        for name in step.plain & parser.bare_keys.get(value.id, set()):
            raise Fault('SYNTAX', f'레코드 키 {name}가 글자인지 값인지 알 수 없습니다. '
                        f'글자면 "{name}": …, {name}의 값이면 ${name}: … 로 쓰세요.', value, kind='compile')
    if step.index:
        outside = step.under({'i'})
        if kind == 'bind' and data['name'] == 'i':
            return at(value, kind, {'name': step.index, 'value': rewrite(data['value'], step, parser)})
        if kind == 'def':
            step = outside
        elif kind == 'repeat':
            return at(value, kind, {**data, 'body': rewrite(data['body'], outside, parser), 'value': rewrite(
                data['value'], step if data['mode'] == 'count' else outside, parser)})
        elif kind == 'call' and data.get('body') is not None:
            return at(value, kind, {**data, 'params': rewrite(data['params'], step, parser),
                                    'body': rewrite(data['body'], outside, parser)})
    data = rewrite(data, step, parser)
    if kind == 'record' and 'entries' in data:
        data['fields'] = {k: v for k, v in data['entries'] if k is not None}
    return at(value, kind, data)


def touches_index(value, write=False):
    """이 범위가 자기 바깥의 `$i` 를 읽는가(write 면 다시 넣는가)."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        return any(touches_index(v, write) for v in value)
    if not isinstance(value, Node):
        return False
    kind, data = value.kind, value.data
    if kind == 'ref':
        return data['name'] == 'i' and not write
    if kind == 'bind' and data['name'] == 'i':
        return True
    if kind == 'def' or kind == 'lambda' and 'i' in data['params']:
        return False
    if kind == 'repeat':
        return data['mode'] == 'count' and touches_index(data['value'], write)
    if kind == 'call' and data.get('body') is not None:
        return touches_index(data['params'], write)
    return touches_index(data, write)


# ── 반복 변수·목록 표기 ─────────────────────────────────────────────

def targets(parser):
    """`for` 와 `in` 사이의 이름들 → [(이름, `$` 를 붙였나, 노드 자리)]."""
    wrapped, out = parser.accept('('), []
    while True:
        start, marked = parser.t.start, parser.accept('$')
        if parser.t.text in ('*', '(', '['):
            parser.fail('반복 변수는 이름만 씁니다. 겹친 값은 이름 하나로 받아 [0]처럼 고르세요.')
        name = plain_name(parser, marked)
        if name in [n for n, _, _ in out]:
            parser.fail(f'반복 변수 이름이 겹칩니다: {name}')
        out.append((name, bool(marked), Node('token', start, parser.tokens[parser.i - 1].end)))
        if not parser.accept(','):
            break
    if wrapped:
        parser.pop(')')
    return out


def plain_name(parser, marked):
    """`$` 없이 만드는 이름 — 계산 모음의 이름이면 어느 쪽인지 갈리지 않으므로 받지 않는다."""
    if not marked and parser.t.text in MODULES:
        parser.fail(f'{parser.t.text}은(는) 계산 모음의 이름입니다. 다른 이름을 쓰세요.')
    return parser.name()


def in_module(parser):
    """`math.floor` 가 시작되는 자리인가. 보간 안의 `${re.name}` 은 $re 의 필드일 수 있어 부르는 꼴만 읽는다."""
    tokens, i = parser.tokens, parser.i
    if tokens[i].text not in MODULES or tokens[i + 1].text != '.':
        return False
    if not parser.interpolation or parser.modular:
        return True
    name = f'{tokens[i].text}.{tokens[i + 2].text}'
    return expression_modules.known(name) and (tokens[i + 3].text in ('(', '.') or name in expression_modules.CONSTANTS)


def naming(names, reader):
    """이름마다 읽는 법을 정한 Step. `$` 를 붙여 만든 이름도 내장 함수와 겹치지 않으면 `$` 없이 읽힌다."""
    from common.expression_ops import BUILTINS
    readers = {name: reader(k, name) for k, (name, _, _) in enumerate(names)}
    return (readers, {n: readers[n] for n, marked, _ in names if not marked or n not in BUILTINS and n not in MODULES},
            frozenset(n for n, marked, _ in names if not marked))


def rows_of(source, names, token):
    rows = builtin_call('list', token.start, source.end, source)
    if len(names) > 1:
        first, last = names[0][2], names[-1][2]
        rows = builtin_call('.rows', first.start, source.end, rows,
                            Node('literal', first.start, last.end, {'value': len(names)}))
    return rows


def comprehension(parser, start, body, close):
    """첫 식을 읽고 `for` 앞에 선 자리에서 닫는 괄호까지. `for`·`if` 는 여러 번 쓸 수 있다."""
    clauses = []
    while parser.t.text == 'for':
        head = parser.pop()
        names = targets(parser)
        token = parser.pop('in')
        parser.nl()
        source, tests = parser.expr(parser.OPERAND), []
        parser.nl()
        while parser.t.text == 'if':
            parser.pop()
            parser.nl()
            tests.append(parser.expr(parser.OPERAND))
            parser.nl()
        clauses.append((head, names, token, source, tests))
    end = parser.pop(close).end
    result = body
    for depth, (head, names, token, source, tests) in reversed(list(enumerate(clauses))):
        single = len(names) == 1
        row = names[0][0] if single else f'__row{head.start}'
        if single:
            step = Step({}, *naming(names, lambda k, name: ref(name))[1:])
        else:
            def element(k, name, row=row):
                return lambda node: at(node, 'index', {'base': at(node, 'ref', {'name': row}),
                                                       'key': at(node, 'literal', {'value': k})})
            step = Step(*naming(names, element))
        rows = rows_of(source, names, token)
        for test in tests:
            call = Node('lambda', test.start, test.end, {'params': [row], 'body': rewrite(test, step, parser)})
            rows = builtin_call('filter', head.start, test.end, rows, call)
        inner = rewrite(result, step, parser)
        call = Node('lambda', inner.start, inner.end, {'params': [row], 'body': inner})
        first = start if depth == 0 else head.start
        if depth == len(clauses) - 1:
            result = builtin_call('map', first, end, rows, call)
        else:
            result = builtin_call('.flat', first, end, builtin_call('map', first, token.end, rows, call))
    return result


def record_comprehension(parser):
    """`{` 다음이 `키식: 값식 for …` 인가 — 짝 괄호 안 같은 깊이에 `for` 낱말이 있는지만 본다."""
    depth, tokens, i = 0, parser.tokens, parser.i
    while True:
        text = tokens[i].text
        if text in ('{', '[', '('):
            depth += 1
        elif text in ('}', ']', ')'):
            depth -= 1
            if not depth:
                return False
        elif text == '<eof>':
            return False
        elif text == 'for' and depth == 1 and tokens[i].kind == 'name' \
                and tokens[i + 1].text != ':' and tokens[i - 1].text not in ('{', ',', '.', '$'):
            return True
        i += 1


def computed_key(parser):
    """`{**$b, $k: 값}` 처럼 값으로 정한 키 — `$`·f 문자열, 또는 `$` 없는 이름 뒤에 `:` 아닌 것이 온다."""
    token, after = parser.t, parser.tokens[min(parser.i + 1, len(parser.tokens) - 1)].text
    return (token.text == '$' or token.kind == 'string' and token.text[0] == 'f'
            or token.kind == 'name' and after in ('.', '[', '('))


def computed_field(parser):
    """계산한 키 한 쌍을 한 칸짜리 레코드의 펼침으로 만든다. 같은 키는 파이썬처럼 뒤가 이긴다."""
    key = parser.expr()
    if parser.t.text != ':':
        parser.fail('집합은 없습니다. 레코드는 {이름:$값}, 겹치지 않는 목록은 unique([…])로 쓰세요.')
    parser.pop()
    parser.nl()
    value = parser.expr()
    pair = Node('list', key.start, value.end, {'values': [key, value]})
    rows = Node('list', key.start, parser.t.end, {'values': [pair]})
    return builtin_call('from_entries', key.start, value.end, rows)


def record_from(parser):
    start = parser.pop('{').start
    parser.nl()
    key = parser.expr()
    parser.nl()
    if parser.t.text != ':':
        parser.fail('집합은 없습니다. 겹치지 않는 목록은 unique([식 for x in 목록])으로 만드세요.')
    parser.pop()
    parser.nl()
    value = parser.expr()
    parser.nl()
    pair = Node('list', key.start, value.end, {'values': [key, value]})
    rows = comprehension(parser, start, pair, '}')
    return builtin_call('from_entries', key.start, rows.end, rows)


def lambda_expression(parser):
    start = parser.pop('lambda').start
    names = []
    while parser.t.text != ':':
        marked = parser.accept('$')
        begin = parser.t.start
        names.append((plain_name(parser, marked), bool(marked), Node('token', begin, begin)))
        if parser.t.text == '=':
            parser.fail('lambda 인자에는 기본값을 둘 수 없습니다.')
        if not parser.accept(','):
            break
    parser.pop(':')
    parser.nl()
    body = rewrite(parser.expr(), Step({}, *naming(names, lambda k, name: ref(name))[1:]), parser)
    return parser.node('lambda', start, params=[n for n, _, _ in names], body=body)


# ── 식 ─────────────────────────────────────────────────────────────

def comparison_at(parser):
    """지금 자리의 비교 연산자(두 낱말짜리 포함) 또는 None. 읽기만 한다."""
    text, after = parser.t.text, parser.tokens[min(parser.i + 1, len(parser.tokens) - 1)].text
    if text == 'not':
        return 'not in' if after == 'in' else None
    if text == 'is':
        return 'is not' if after == 'not' else 'is'
    return text if text in COMPARISONS else None


def comparisons(parser, left, priority):
    """`a < b < c` 를 `a < b and b < c` 로. 괄호를 친 비교는 여기 들어오지 않아 사슬이 끊긴다."""
    operands, operators = [left], []
    while (op := comparison_at(parser)) is not None:
        parser.pop()
        if ' ' in op:
            parser.pop()
        parser.nl()
        right = parser.expr(priority)
        if op in ('is', 'is not') and not (right.kind == 'literal' and (
                right.data['value'] is None or isinstance(right.data['value'], bool))):
            parser.fail('`is`는 None·True·False에만 씁니다. 값이 같은지는 ==로 비교하세요.')
        operands.append(right)
        operators.append(op)
        parser.joining()

    def compare(op, a, b):
        same = {'is': '==', 'is not': '!=', 'not in': 'in'}.get(op, op)
        node = Node('binary', a.start, b.end, {'op': same, 'left': a, 'right': b})
        return Node('unary', a.start, b.end, {'op': 'not', 'value': node}) if op == 'not in' else node

    def chain(k, a):
        b = operands[k + 1]
        if k + 2 == len(operands):
            return compare(operators[k], a, b)
        simple = b.kind in ('ref', 'literal')
        held = b if simple else at(b, 'ref', {'name': f'__mid{b.start}'})
        body = Node('binary', a.start, operands[-1].end, {
            'op': 'and', 'left': compare(operators[k], a, held), 'right': chain(k + 1, held)})
        if simple:
            return body
        # 가운데 값은 한 번만 계산한다.
        call = Node('lambda', a.start, operands[-1].end, {'params': [held.data['name']], 'body': body})
        return Node('pure_call', a.start, operands[-1].end, {'fn': call, 'args': [b]})
    return chain(0, left)


def choice(parser, yes, minimum):
    """`참값 if 조건 else 거짓값`."""
    parser.pop('if')
    parser.nl()
    condition = parser.expr(parser.OPERAND)
    parser.nl()
    if parser.t.text != 'else':
        parser.fail('`값 if 조건 else 다른값`에는 else가 필요합니다. 문장을 가르려면 if 조건 {…}로 쓰세요.')
    parser.pop()
    parser.nl()
    no = parser.expr(minimum)
    return parser.node('conditional', yes.start, condition=condition, yes=yes, no=no)


def is_repeatable(node):
    """`"-"*40`·`[0]*3` 의 되풀이 — 글자 그대로 적은 값만. 수집한 글은 숫자일 수 있어 곱셈으로 남긴다."""
    if node.kind == 'list':
        return True
    if node.kind != 'literal' or not isinstance(node.data['value'], str):
        return False
    from common.value_semantics import numeric_value
    return numeric_value(node.data['value']) is None


def kind_test(parser, left, args, end):
    """`isinstance(값, 종류)` 의 종류 이름을 IBL 의 종류 글자로 바꾼다 — 실행과 검사는 이 글자만 본다."""
    if len(args) != 2 or args[0].kind == 'kinds':
        parser.fail(KIND_NAMES)
    asked = args[1]
    names = (asked.data['names'] if asked.kind == 'kinds'
             else [asked.data['name']] if asked.kind == 'builtin' and asked.data['name'] in KINDS else None)
    try:
        kinds = kinds_text(names)
    except Fault as fault:
        parser.fail(str(fault))
    return Node('pure_call', left.start, end, {'fn': left, 'args': [args[0], Node('literal', asked.start, asked.end, {'value': kinds})]})


def applied(parser, left, args, named):
    """`f(…)` — 메서드, 이름 붙인 인자, 파이썬 순서의 map·filter 를 여기서 자리에 맞춘다."""
    from common.expression_methods import METHODS
    end = parser.tokens[parser.i - 1].end
    if left.kind == 'builtin' and left.data['name'] == 'isinstance' and not named:
        return kind_test(parser, left, args, end)
    if left.kind == 'field' and left.data['key'] in METHODS:
        name = '.' + left.data['key']
        args = [left.data['base'], *args]
        left = Node('builtin', left.start, left.end, {'name': name})
    name = left.data['name'] if left.kind == 'builtin' else None
    extra = None
    if named:
        slots = KEYWORDS.get(name)
        if slots is None:
            if name == 'dict':
                parser.fail('dict(a=1)은 레코드 표기로 쓰세요: {a: 1}')
            if left.kind == 'field' and left.data.get('key') == 'format':
                parser.fail('값.format(이름=…)은 받지 않습니다. 이렇게 쓰세요: f"{$값}"')
            what = f'{name}()은' if name else '이 호출은'
            parser.fail(f'{what} 이름 붙인 인자를 받지 않습니다. 위치로 넘기세요. 정의한 함수는 [fn:이름]{{인자:값}}입니다.')
        for key in named:
            if key == 'default' and name in ('min', 'max'):
                parser.fail(f'{name}의 default는 없습니다: len($목록) == 0 ? 기본값 : {name}($목록)')
            if key not in slots or slots.index(key) < len(args):
                parser.fail(f'{name.lstrip(".")}()에서 쓸 수 없는 인자입니다: {key}')
        if name in ('min', 'max'):
            rows = args[0] if len(args) == 1 else Node('list', left.end, end, {'values': args})
            ordered = builtin_call('sorted', left.start, end, rows, named['key'], *(
                [Node('literal', left.start, left.end, {'value': True})] if name == 'max' else []))
            return Node('index', left.start, end, {'base': ordered, 'key': Node('literal', left.start, left.end, {'value': 0})})
        # 첫 자리가 비었으면 파이프가 채운다: `$행 >> sorted(key=…)`.
        offset = 0 if args else 1
        last = max(slots.index(key) for key in named)
        filled = list(args)
        for slot in slots[len(args) + offset:last + 1]:
            filled.append(named.get(slot, Node('literal', left.start, left.end, {'value': None})))
        if name == 'sum':
            if not args:
                parser.fail('sum의 start는 목록과 함께 씁니다: sum($목록, start=10)')
            args, extra = args, named['start']
        else:
            args = filled
    elif name == 'sum' and len(args) == 2:
        args, extra = args[:1], args[1]
    if name == 'map' and len(args) > 2 and args[0].kind in ('lambda', 'builtin'):
        parser.fail('map은 목록 하나를 받습니다. 여러 목록은 짝지어 쓰세요: [a + b for a, b in zip($xs, $ys)]')
    if name == 'filter' and len(args) == 2 and args[0].kind == 'literal' and args[0].data['value'] is None:
        parser.fail('filter(None, …)은 빈 값을 거짓으로 봅니다. 조건을 쓰세요: [x for x in $목록 if x != null and x != ""]')
    if name in ('map', 'filter') and len(args) == 2 and args[0].kind in ('lambda', 'builtin'):
        args = [args[1], args[0]]       # 파이썬의 map(함수, 목록)
    node = Node('pure_call', left.start, end, {'fn': left, 'args': args})
    return node if extra is None else Node('binary', left.start, end, {'op': '+', 'left': extra, 'right': node})


# ── 문장 ────────────────────────────────────────────────────────────

def _pattern_end(parser):
    """`$a, $b =` 꼴이면 `=` 의 자리. 읽기만 한다."""
    tokens, i = parser.tokens, parser.i
    close = {'[': ']', '(': ')'}.get(tokens[i].text)
    i += close is not None
    count = 0
    while tokens[i].text == '$' and tokens[i + 1].kind == 'name':
        count, i = count + 1, i + 2
        if tokens[i].text != ',':
            break
        i += 1
    if close is not None:
        if tokens[i].text != close:
            return None
        i += 1
    return i if tokens[i].text == '=' and (count > 1 or count and close) else None


def unpacking(parser):
    equals = _pattern_end(parser)
    if equals is None:
        return None
    start, names = parser.t.start, []
    while parser.i < equals:
        token = parser.pop()
        if token.text == '$':
            names.append((parser.name(), Node('token', token.start, parser.tokens[parser.i - 1].end)))
    stop = parser.tokens[parser.i - 1].end
    parser.pop('=')
    parser.nl()
    value = parser.expr()
    if parser.t.text == ',':
        values = [value]
        while parser.accept(','):
            values.append(parser.expr())
        value = Node('list', value.start, values[-1].end, {'values': values})
    if value.kind == 'list' and len(value.data['values']) != len(names):
        parser.fail(f"왼쪽 이름은 {len(names)}개인데 값은 {len(value.data['values'])}개입니다.")
    held = f'__parts{start}'
    size = Node('literal', start, stop, {'value': len(names)})
    out = [Node('bind', start, value.end, {'name': held, 'value': builtin_call('.unpack', start, value.end, value, size)})]
    for k, (name, place) in enumerate(names):
        parser.binds(name)
        out.append(at(place, 'bind', {'name': name, 'value': at(place, 'index', {
            'base': at(place, 'ref', {'name': held}), 'key': at(place, 'literal', {'value': k})})}))
    return out


def assignment(parser):
    """`$a += 1` 과 받지 않는 대입 꼴. 해당 없으면 None."""
    tokens, i = parser.tokens, parser.i
    if parser.t.text == '$' and tokens[i + 1].kind == 'name' and tokens[i + 2].text in AUGMENTED \
            and tokens[i + 3].text == '=' and tokens[i + 2].end == tokens[i + 3].start:
        start = parser.pop().start
        name = parser.name()
        target = Node('ref', start, parser.tokens[parser.i - 1].end, {'name': name})
        op = parser.pop().text
        parser.pop('=')
        parser.nl()
        value = parser.expr()
        parser.binds(name)
        return parser.node('bind', start, name=name,
                           value=Node('binary', start, value.end, {'op': op, 'left': target, 'right': value}))
    if parser.t.kind == 'name' and (tokens[i + 1].text in ('=', ',') or tokens[i + 1].text in AUGMENTED
                                    and tokens[i + 2].text == '=' and tokens[i + 1].end == tokens[i + 2].start):
        parser.fail(f'변수에는 $를 붙입니다: ${parser.t.text} = … ($ 없는 이름은 목록 표기·lambda·for가 만든 것만 씁니다.)')
    return None


def branch(parser):
    """`if 조건 {…} elif … else {…}`."""
    start = parser.pop().start
    condition, body = parser.header(), parser.block()
    return parser.node('if', start, value=condition, body=body, otherwise=otherwise(parser), mode='count')


def otherwise(parser):
    saved = parser.i
    parser.nl()
    if parser.t.text == 'elif' or parser.t.text == 'else' and parser.tokens[parser.i + 1].text == 'if':
        if parser.t.text == 'else':
            parser.pop()
        node = branch(parser)
        return Node('sequence', node.start, node.end, {'statements': [node]})
    if parser.accept('else'):
        parser.nl()
        if parser.t.text == ':':
            parser.fail('블록은 중괄호로 묶습니다: else { … }')
        return parser.block()
    parser.i = saved
    return parser.attached('else')


def loop(parser):
    """`for 이름 in 목록 {…}`·`while 조건 {…}` → [repeat:].

    [repeat:] 는 본문에 `$i` 를 만든다. 이 표기의 사용자는 그것을 모르므로, 본문이 쓰는 `$i` 는 다른 이름으로
    옮겨 바깥 값을 그대로 읽고 쓰게 한다."""
    token = parser.pop()
    start, bound, known, out = token.start, parser.bound, parser.bound or parser.indexed, []
    names = targets(parser) if token.text == 'for' else []
    counter = f'__i{start}'
    prefix, step = [], Step(index=counter)
    own = 'i' in [n for n, _, _ in names]
    if names:
        if own and parser.indexed:
            parser.fail('이 블록의 $i는 반복 차례입니다. for의 이름을 다르게 지으세요.')
        word = parser.pop('in')
        source = parser.header()
        held = f'__for{start}'
        rows = rows_of(source, names, word)
        out.append(Node('bind', word.start, source.end, {'name': held, 'value': rows}))
        place = Node('token', names[0][2].start, names[-1][2].end)
        value = Node('index', word.start, word.end, {'base': Node('ref', word.start, word.end, {'name': held}),
                                                     'key': Node('ref', word.start, word.end, {'name': 'i'})})
        single = len(names) == 1
        if not single:
            prefix.append(at(place, 'bind', {'name': f'__row{start}', 'value': value}))
        for k, (name, _, spot) in enumerate(names):
            item = value if single else at(spot, 'index', {
                'base': at(spot, 'ref', {'name': f'__row{start}'}), 'key': at(spot, 'literal', {'value': k})})
            prefix.append(at(spot, 'bind', {'name': counter if name == 'i' else name, 'value': item}))
            parser.binds(name)
        count = builtin_call('len', word.start, word.end, Node('ref', word.start, word.end, {'name': held}))
        mode, condition = 'count', count
    else:
        mode, condition = 'while', parser.header()
    body = parser.block()
    if names:
        body = rewrite(body, Step({}, *naming(names, lambda k, name: ref(name))[1:]), parser)
    inside = [body, condition] if mode == 'while' else [body]
    if own or touches_index(inside):
        written = own or touches_index(inside, write=True)
        body = rewrite(body, step, parser)
        if mode == 'while':
            condition = rewrite(condition, step, parser)
        if known or not written:
            out.append(Node('bind', token.start, token.end, {
                'name': counter, 'value': Node('ref', token.start, token.end, {'name': 'i'})}))
    else:
        written = False
    end = parser.tokens[parser.i - 1]
    body = at(body, 'sequence', {'statements': [*prefix, *body.data['statements']]})
    out.append(Node('repeat', start, end.end, {'value': condition, 'body': body, 'otherwise': None, 'mode': mode}))
    if written and known:
        out.append(Node('bind', end.start, end.end, {
            'name': 'i', 'value': Node('ref', end.start, end.end, {'name': counter})}))
    parser.bound = bound        # 반복 안에서 처음 생긴 $i 는 밖에서 보이지 않는다.
    if parser.t.text == 'else' or parser.t.text == '\n' and parser.tokens[parser.i + 1].text == 'else':
        parser.fail('for·while에는 else가 없습니다.')
    return out


# ── f"{…}" ──────────────────────────────────────────────────────────

def braces(raw):
    """겹친 여는 중괄호를 뺀, 보간일 수 있는 `{` 의 자리들. `${` 는 원래 표기라 제외한다."""
    i = 0
    while i < len(raw):
        if raw[i] == '\\':
            i += 2
            continue
        if raw[i] == '{' and not (i and raw[i - 1] == '$'):
            stop = i
            while raw[stop:stop + 1] == '{':
                stop += 1
            if (stop - i) % 2:
                yield stop - 1
            i = stop
            continue
        i += 1


def reads(value, content, offset, names):
    """식이 `$이름` 이나 반복이 만든 이름을 실제로 읽는가."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        return any(reads(v, content, offset, names) for v in value)
    if not isinstance(value, Node):
        return False
    if value.kind == 'ref' and (value.data['name'] in names or content[value.start - offset] == '$'):
        return True
    return reads(value.data, content, offset, names)


_MODULE_START = re.compile(rf'\s*(?:{"|".join(MODULES)})\.\w')


def interpolation(parser, content, offset, names):
    """`{…}` 안의 글 → 노드, 보간이 아니면 None.

    `$` 나 `math.이름` 으로 시작하면 반드시 보간이다. `{len($x)}` 처럼 중간에 `$이름` 을 읽는 온전한 식도 보간이고,
    나머지(`{x}`·`{"a": 1}`·CSS·코드 조각)는 글자 그대로다."""
    certain = content.lstrip().startswith('$') or bool(_MODULE_START.match(content))
    if not certain and '$' not in content and not names:
        return None
    try:
        inner = type(parser)(content, offset, interpolation=True)
        inner.formats, inner.modular = parser.formats, True
        value = inner.expr()
    except (Fault, SyntaxError, ValueError):
        if certain:
            raise
        return None
    if not certain and not reads(value, content, offset, names):
        return None
    try:
        return spelled(inner, value, content, offset)
    except Fault:
        if certain:
            raise
        return None


def spelled(inner, value, content, offset):
    """보간 안의 식 뒤에는 끝이거나 `:서식` 이 온다. `inner` 는 그 자리에 서 있는 파서다."""
    rest = inner.t
    if rest.text == '<eof>':
        return value
    if rest.text != ':':
        inner.fail(f"보간 {{…}} 안에는 식 하나만 씁니다: '{rest.text}'")
    spec = content[rest.end - offset:]
    if not valid_spec(spec):
        inner.fail(f'서식을 읽을 수 없습니다: {spec!r}. 예: {{$n:,.0f}} · {{$n:.1%}} · {{$s:>10}}. '
                   '서식 안에 변수는 쓸 수 없습니다.')
    return Node('pure_call', offset, offset + len(content), {
        'fn': Node('builtin', rest.start, rest.end, {'name': '.format'}),
        'args': [value, Node('literal', rest.start, offset + len(content), {'value': spec})]})


def undouble(literal, parser):
    """파이썬 보간을 쓴 문자열에서 `{{`·`}}` 는 중괄호 한 글자다. 짝 없는 중괄호는 파이썬도 받지 않는다."""
    if re.search(r'[{}]', literal.replace('{{', '').replace('}}', '')):
        parser.fail('{{를 쓴 f 문자열에서는 중괄호 글자를 모두 {{ 와 }}로 씁니다.')
    return literal.replace('{{', '{').replace('}}', '}')
