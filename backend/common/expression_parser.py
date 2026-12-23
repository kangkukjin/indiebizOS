"""One token/Expr grammar for edition 2; no JSON/text substitution passes."""
import ast
from dataclasses import dataclass
from decimal import Decimal
from difflib import get_close_matches
import re
import unicodedata
from common.expression_ir import Fault, Node, parallel_branches
from common import expression_python as python
from common.expression_methods import METHODS
from common.expression_modules import member, namespace
from common.expression_things import NOUN_FIELDS


@dataclass(frozen=True)
class Token:
    text: str
    start: int
    end: int
    kind: str = "symbol"


TOKEN = re.compile(
    r"""(?P<space>[^\S\n]+)|(?P<comment>\#[^\n]*)|(?P<newline>\n)"""
    r"""|(?P<string>[fr]?\"\"\"(?:\\[\s\S]|(?!\"\"\")[^\\])*\"\"\"|[fr]?'''(?:\\[\s\S]|(?!''')[^\\])*'''"""
    r"""|[fr]?"(?:\\.|[^"\\])*"|[fr]?'(?:\\.|[^'\\])*')"""
    r"""|(?P<number>0[xX][0-9a-fA-F]+|\d+(?:_\d+)*(?:\.\d+(?:_\d+)*)?(?:[eE][+-]?\d+)?)"""
    r"""|(?P<name>[^\W\d]\w*)|(?P<op>=>|>>|\?\?|==|!=|<=|>=|&&|\|\||\*\*|//|[^\s])""", re.UNICODE)
PRECEDENCE = {"??": 1, ">>": 2, "&": 3, "or": 4.5, "||": 4.5,
              "and": 5, "&&": 5, "==": 6, "!=": 6, "<": 6, ">": 6,
              "<=": 6, ">=": 6, "in": 6, "+": 7, "-": 7,
              "*": 8, "/": 8, "//": 8, "%": 8, "**": 9}


def _starts_string(source, i):
    """i 가 문자열 리터럴의 첫 글자인가 — 따옴표, 또는 이름의 꼬리가 아닌 f 접두."""
    char = source[i:i + 1]
    if char in ('"', "'"):
        return True
    return (char == "f" and source[i + 1:i + 2] in ('"', "'")
            and not (i and (source[i - 1].isalnum() or source[i - 1] == "_")))


def _string_end(source, start):
    """문자열 리터럴이 끝난 바로 뒤 위치(짝이 없으면 None).

    f 문자열의 `${…}` 안은 식이다 — 그 안의 따옴표는 안쪽 문자열을 열고 닫을 뿐 바깥 문자열을 닫지 않는다
    (2026-12-05 언어 개정, 사용자 승인). 정규식 하나로 끊던 때에는 `f"… ${get($it,"k","?")} …"` 의 첫 안쪽
    따옴표에서 바깥이 닫혀 거절됐다(실행 기록 18건). 렉서와 format_text 가 이 한 스캐너를 같이 쓴다."""
    formatted = source[start] == "f"
    i = start + formatted
    delimiter = source[i:i + 3] if source[i:i + 3] in ('"""', "'''") else source[i:i + 1]
    if delimiter not in ('"', "'", '"""', "'''"):
        return None
    i += len(delimiter)
    while i < len(source):
        if source.startswith(delimiter, i):
            return i + len(delimiter)
        if source[i] == "\\":
            i += 2
        elif formatted and source.startswith("${", i):
            i = _interpolation_end(source, i + 2)
            if i is None:
                return None
        elif formatted and source.startswith("{$", i):
            # `f"{$r["이름"]}"` — 파이썬 보간 안의 따옴표도 바깥을 닫지 않는다. 짝이 없으면 글자 그대로다.
            i = _interpolation_end(source, i + 1) or i + 1
        else:
            i += 1
    return None


def _interpolation_end(source, i):
    """`${` 바로 다음 위치에서 시작해 짝이 맞는 `}` 의 바로 뒤 위치(없으면 None). 안쪽 문자열은 통째로 건너뛴다."""
    depth = 1
    while i < len(source):
        char = source[i]
        if char == "\\":
            i += 2
            continue
        if _starts_string(source, i):
            i = _string_end(source, i)
            if i is None:
                return None
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if not depth:
                return i + 1
        i += 1
    return None


def _lex(source):
    """(종류, 시작, 끝) — TOKEN 과 같되 f 문자열의 끝만 보간 짝을 세어 정한다. 짝이 안 맞으면 옛 경계 그대로."""
    position = 0
    while position < len(source):
        match = TOKEN.match(source, position)
        end = match.end()
        if match.lastgroup == "string" and match[0].startswith("f"):
            end = _string_end(source, match.start()) or end
        yield match.lastgroup, match.start(), end
        position = end


def edition_of(source, requested=None):
    from ibl_edition import source_edition
    try:
        return source_edition(source, requested)
    except ValueError as exc:
        code, message = str(exc).split(": ", 1)
        raise Fault(code, message, kind="compile") from exc


# 조건 값 `조건 ? 값1 : 값2`(언어 개정 2026-09-29, 사용자 판정 — 상상훈련 73회차 G73-1). `or`(4)와 같은
# 층에서 오른쪽으로 묶는다: `a or b ? x : y` = `(a or b) ? x : y`, `c1 ? "A" : c2 ? "B" : "C"` 는 가지 사슬.
# `>>`·`&`·`??` 보다 강하게 묶어 `c ? $a : $b >> [t:x]` 는 고른 값을 파이프로 넘긴다.
TERNARY = 4
# 파이썬의 `x if c else y` 를 읽지 않는 자리(목록 표기의 원천과 조건) — `or` 까지만.
OPERAND = PRECEDENCE["or"]

# 줄 머리에 오면 앞 식의 계속으로 읽는 연산자(언어 개정 2026-09-26, 사용자 판정). 4083 실측: 여러 줄 병렬
# `A\n& B\n& C` 가 SYNTAX 로 거절됐다 — 문장을 시작할 수 없는 연산자이므로 줄바꿈이 분리자일 수 없다.
# `?` 도 문장을 시작할 수 없다(조건 값의 여러 줄 표기, 2026-09-29).
CONTINUATION = {"&", ">>", "??", "?"}
# 레코드 값 안에서 줄 머리에 오면 앞 식의 계속인 것(파이썬: 괄호 안의 줄바꿈은 뜻이 없다).
JOINING = set(PRECEDENCE) | {"?", ".", "not", "is", "if"}
# 끝이 `}`로 닫히는 제어 블록 문장 — 뒤에 구분자 없이 다음 문장이 올 수 있다.
BLOCK_STATEMENTS = {"if", "case", "repeat", "def", "try", "suppose"}


_TYPES = ("Unknown", "Unit", "Bool", "Number", "Text", "Null", "List", "Record", "Callable", "Result", "ForeignRef")


def annotated_kinds(node):
    """인자 주석이 사물의 종류면 그 목록, 값의 형이면 None."""
    text = node.data.get("value") if node is not None and node.kind == "literal" else None
    if not isinstance(text, str):
        return None
    parts = [unicodedata.normalize("NFC", p.strip()) for p in text.split("|")]
    for part in parts:
        plain = part.rstrip("?")
        if not plain or plain in _TYPES or "<" in plain or (
                plain.isascii() and get_close_matches(plain, _TYPES, 1, 0.75)):
            return None     # 형이거나 형의 오타 — 기존 형 해석기가 판정한다.
    return tuple(dict.fromkeys(parts))


def definition_key(node):
    """정의의 이름공간 열쇠. 명사와 함수는 이름이 같아도 다른 것이고, 첫 인자가 종류인 함수는
    한 동사의 방법 하나다(`켜기@티비`) — 종류가 다르면 이름이 같아도 겹치지 않는다."""
    name = node.data["name"]
    if node.data.get("noun"):
        return "noun:" + name
    first = next(iter(node.data["params"]), None)
    kinds = annotated_kinds(node.data.get("annotations", {}).get(first))
    return name + "@" + "|".join(sorted(kinds)) if kinds else name


def called_as(key):
    """이름공간 열쇠 → 프로그램과 상세 조회에서 부르는 이름."""
    return ("" if key.startswith("noun:") else "fn:") + key.partition("@")[0]


def _noun_call(node):
    """바로 뒤의 `.역할` 이 고르는 명사 호출."""
    if node.kind == "pipe":
        node = node.data["right"]
    return node if node.kind == "call" and node.data["node"] == "noun" else None


_PLAIN_KINDS = {"literal", "ref", "unary", "binary", "list", "record", "field", "index", "slice", "conditional", "lambda"}


SPREAD_DOTS = "펼침은 `...`이 아니라 별표입니다: 목록 [*$a, 값], 레코드 {**$r, 키:값}."
VALUE_PARALLEL = ("`&`는 가지를 나란히 돌려 그 결과의 목록을 만듭니다. 수와 참거짓 식에는 쓰지 않습니다 — "
                  "파이썬의 a & b(둘 다 참, 비트 연산)와 달리 두 값의 목록이 되기 때문입니다. "
                  "둘 다 참인지는 and, 두 값의 목록은 [a, b]입니다. 비트 연산은 없습니다.")


def plain_value(node):
    """호출이 하나도 없는 식인가 — 내장 함수 호출까지는 값으로 본다. 모르는 꼴은 값이 아니라고 본다.

    구문은 꼴로 드러난 수·참거짓만 막는다(_number_or_truth). 변수에 든 수·참거짓은 실행 전 검사가
    형으로 막는다(ibl_v2_semantic.parallel_type) — 둘이 같은 문장으로 거절한다."""
    if node.kind == "pure_call":
        if node.data["fn"].kind != "builtin":
            return False
    elif node.kind not in _PLAIN_KINDS:
        return False

    def inside(value):
        if isinstance(value, Node):
            return value.kind == "builtin" or plain_value(value)
        if isinstance(value, (list, tuple)):
            return all(inside(item) for item in value)
        if isinstance(value, dict):
            return all(inside(item) for item in value.values())
        return True
    return inside(node.data)


_TRUTH_OPS = {"==", "!=", "<", "<=", ">", ">=", "in", "not in", "is", "is not", "and", "or", "&&", "||"}
_NUMBER_OPS = {"-", "*", "/", "//", "%", "**"}


def _number_or_truth(node):
    """수나 참거짓임이 꼴로 드러난 식인가 — 파이썬의 `a & b`가 값을 내는 자리(둘 다 참, 비트 연산).

    변수·목록·레코드는 아니다: `$a & $b >> [table:join]{…}`처럼 값 둘을 묶는 꼴은 이 언어의 말이고
    파이썬에는 그 자리의 값이 없다(목록 & 목록은 오류)."""
    if node.kind == "literal":
        return isinstance(node.data["value"], (bool, int, float, Decimal))
    if node.kind == "unary":
        return node.data["op"] in ("not", "!") or _number_or_truth(node.data["value"])
    if node.kind == "binary":
        op = node.data["op"]
        return op in _TRUTH_OPS or op in _NUMBER_OPS or (
            op == "+" and (_number_or_truth(node.data["left"]) or _number_or_truth(node.data["right"])))
    return False


class Parser:
    OPERAND = OPERAND

    def __init__(self, source, offset=0, *, interpolation=False):
        self.interpolation, self.modular = interpolation, False
        self.bare_keys = {}     # 레코드 노드 → 따옴표 없이 쓴 키
        self.formats = {}       # f 문자열 노드 → 원문. `$` 없는 반복 변수가 나중에 알려질 때 다시 읽는다.
        self.heading = False    # `for … in 식 {` 의 식 — 뒤의 `{` 는 인자가 아니라 본문이다.
        self.kinds = False      # isinstance(…) 의 인자 안 — 종류 이름의 묶음 (int, float)을 받는다.
        self.joined = False     # 레코드 값 안 — 줄바꿈이 문장을 끝내지 않는다.
        self.indexed = 0        # 바깥 블록이 `$i` 를 만들었는가
        self.bound = False      # 이 자리 앞에서 `$i` 에 넣은 적이 있는가
        self.source = source
        raw = [Token(source[begin:end], begin + offset, end + offset, kind)
               for kind, begin, end in _lex(source) if kind not in ("space", "comment")]
        for token in raw:
            if (token.kind == "string" and not token.text.startswith("f")
                    and not token.text.lstrip("r").startswith((chr(34) * 3, chr(39) * 3))
                    and ("\n" in token.text or "\r" in token.text)):
                raise Fault("STRING_LITERAL", "일반 문자열의 줄바꿈은 \\n 이스케이프 또는 삼중 따옴표를 사용하세요.",
                            Node("token", token.start, token.end), kind="compile")
        self.tokens, open_brackets = [], []
        for idx, tok in enumerate(raw):
            if tok.text in ("(", "[", "{"):
                open_brackets.append(tok.text)
            elif tok.text in (")", "]", "}") and open_brackets:
                open_brackets.pop()
            if tok.text == "\n":
                if open_brackets and open_brackets[-1] != "{":
                    continue        # ( ) 와 [ ] 안의 줄바꿈은 뜻이 없다(파이썬과 같다).
                j = idx + 1
                while j < len(raw) and raw[j].text == "\n":
                    j += 1
                if j < len(raw) and raw[j].kind == "op" and raw[j].text in CONTINUATION:
                    continue
            self.tokens.append(tok)
        # 몇 낱말 앞을 미리 보는 자리가 끝을 넘지 않게 끝 표지를 넉넉히 둔다.
        self.tokens += [Token("<eof>", len(source) + offset, len(source) + offset)] * 4
        self.i = 0

    @property
    def t(self):
        return self.tokens[self.i]

    def fail(self, message):
        raise Fault("SYNTAX", message, Node("token", self.t.start, self.t.end), kind="compile")

    def pop(self, text=None):
        token = self.t
        if text is not None and token.text != text:
            if token.text in ("|", "^"):
                self.fail(f"`{token.text}` 연산은 없습니다. 레코드 합치기는 {{**$a, **$b}}, 목록은 union($a, $b)·"
                          "intersection·difference, 참거짓은 and·or입니다. 비트 연산은 없습니다.")
            self.fail(f"'{text}'가 필요합니다: {token.text}")
        self.i += 1
        return token

    def accept(self, text):
        if self.t.text == text:
            return self.pop()
        return None

    def nl(self):
        while self.t.text == "\n":
            self.pop()

    def joining(self):
        """레코드 값 안에서 다음 줄이 연산자로 시작하면 이어 읽는다."""
        if self.joined and self.t.text == "\n":
            j = self.i
            while self.tokens[j].text == "\n":
                j += 1
            if self.tokens[j].text in JOINING:
                self.i = j

    def within(self, read, *args, joined=False, heading=False):
        """괄호 안은 바깥 자리의 읽기 규칙을 물려받지 않는다."""
        saved = self.heading, self.joined
        self.heading, self.joined = heading, joined
        try:
            return read(*args)
        finally:
            self.heading, self.joined = saved

    def header(self):
        """`if`·`while`·`for … in` 의 식. 뒤에 본문 `{` 가 와야 한다."""
        value = self.within(self.expr, heading=True)
        if self.t.text == ":":
            self.fail("블록은 들여쓰기가 아니라 중괄호로 묶습니다: if 조건 { … }, for $x in $목록 { … }")
        self.nl()
        return value

    def binds(self, name):
        self.bound = self.bound or name == "i"

    def node(self, kind, start, **data):
        return Node(kind, start, self.tokens[self.i - 1].end, data)

    def program(self, close="<eof>"):
        start, statements = self.t.start, []
        self.nl()
        while self.t.text != close:
            if self.t.text == "<eof>":
                self.fail(f"닫는 {close}가 없습니다.")
            # A signed value on a new statement used to be silently discarded
            # after a binding, although it looked like a continued sum.
            if (statements and self.t.text in {"+", "-", "*", "/", "//", "%", "**"}
                    and self.tokens[self.i - 1].text == "\n"):
                self.fail("줄 첫 산술 연산자는 앞 식의 계속이 아닙니다. "
                          "연산자를 앞줄 끝에 두세요($합 = 1 +\\n  2). "
                          "독립된 부호 값은 return -2 또는 ; -2처럼 명시하세요.")
            found = self.statement()
            blocked = isinstance(found, tuple)      # for·while·if 는 여러 문장으로 풀린다.
            statements.extend(found if isinstance(found, (list, tuple)) else [found])
            statement = statements[-1]
            if self.t.text in ("else", "elif", "catch", "finally"):
                # 다른 언어의 맨 낱말 가지는 예측 가능한 실수다 — 고치는 형태를 말한다 (71회차 T13).
                fix = "[else] { [if:조건] {...} }" if self.t.text == "elif" else f"[{self.t.text}] {{ ... }}"
                self.fail(f"'{self.t.text}' 가지는 대괄호 표지로 씁니다: {fix}")
            # 제어 블록은 `}`에서 끝난다 — 같은 줄의 다음 문장과 헷갈릴 것이 없다(긴문장 9·10회차 SYNTAX 3회).
            block_end = blocked or statement.kind in BLOCK_STATEMENTS and self.tokens[self.i - 1].text == "}"
            if self.t.text not in ("\n", ";", close) and not block_end:
                if self.t.text == "=":
                    self.fail("값의 일부만 바꾸는 대입은 없습니다. 레코드는 $r = {**$r, 키:값}(값으로 정한 키는 $키:값), 목록은 새 목록을 만들어 넣으세요.")
                if self.t.kind == "string" and self.tokens[self.i - 1].kind == "string":
                    self.fail("나란히 쓴 문자열은 이어지지 않습니다. +로 잇거나 쉼표를 확인하세요.")
                if self.t.text in ("|", "^"):
                    self.pop("\n")      # 같은 안내로 거절한다
                self.fail("문장 사이에는 줄바꿈 또는 ;이 필요합니다.")
            while self.t.text in ("\n", ";"):
                self.pop()
        return self.node("sequence", start, statements=statements)

    def block(self):
        if self.t.text == ":":
            self.fail("블록은 들여쓰기가 아니라 중괄호로 묶습니다: { … }")
        self.pop("{")
        body = self.within(self.program, "}")
        self.pop("}")
        return body

    def statement(self):
        start = self.t.start
        if self.t.text == "assert":
            self.pop()
            condition = self.expr()
            message = self.expr() if self.accept(",") else None
            details = self.expr() if self.accept(",") else None
            return self.node("assert", start, condition=condition, message=message, details=details)
        if self.t.text == "return":
            self.pop()
            value = None if self.t.text in ("\n", ";", "}", "<eof>") else self.expr()
            return self.node("return", start, value=value)
        if self.t.text == "$" and self.tokens[self.i + 2].text == "=":
            self.pop()
            name = self.name()
            self.pop("=")
            self.nl()
            value = self.expr()
            self.binds(name)
            return self.node("bind", start, name=name, value=value)
        if self.t.kind == "name":
            if self.t.text in ("for", "while"):
                return tuple(python.loop(self))
            if self.t.text == "if":
                return (python.branch(self),)
            if self.t.text in python.STATEMENTS:
                self.fail(python.STATEMENTS[self.t.text])
        found = python.assignment(self)
        return found or python.unpacking(self) or self.expr()

    def name(self):
        if self.t.kind != "name":
            if self.t.text == "." and self.tokens[self.i + 1].text == ".":
                self.fail(SPREAD_DOTS)
            self.fail("이름이 필요합니다.")
        return self.pop().text

    def expr(self, minimum=0):
        left = self.primary()
        while True:
            self.joining()
            op = self.t.text
            if op in (".", "[", "if", "not", "is") and left.kind in BLOCK_STATEMENTS:
                break  # 제어 블록 뒤의 `[`는 그 값의 인덱싱이 아니라 다음 문장이다.
            if op in (".", "["):
                if op == ".":
                    self.pop()
                    if left.kind == "builtin" and namespace(left.data["name"]) and self.t.kind == "name":
                        try:
                            kind, value = member(left.data["name"], self.pop().text)
                        except Fault as exc:
                            self.fail(str(exc))
                        left = self.node(kind, left.start, **{"value" if kind == "literal" else "name": value})
                        continue
                    if self.t.kind != "name":
                        # `$x.9월` — 숫자로 시작하거나 기호가 든 필드 이름은 점 접근의 이름이 아니다(76회차 T04·F72-2).
                        self.fail(f"필드 이름이 필요합니다: '{self.t.text}'. 목록 위치는 $값[0], 숫자로 시작하거나 "
                                  f"기호가 든 필드는 get($값, \"필드\", null) 또는 $값[\"필드\"]로 읽으세요.")
                    key, noun = self.name(), _noun_call(left)
                    method = key in METHODS and self.t.text == "("
                    if noun is not None and key not in NOUN_FIELDS and not method:
                        noun.data["project"] = key      # 한정이 무엇을 세는지 — 호출이 알아야 한다.
                    left = self.node("field", left.start, base=left, key=key)
                else:
                    self.pop()
                    key = None if self.t.text == ":" else self.within(self.expr)
                    if self.accept(":"):
                        stop = None if self.t.text in (":", "]") else self.within(self.expr)
                        step = None
                        if self.accept(":"):
                            step = None if self.t.text == "]" else self.within(self.expr)
                        self.pop("]")
                        left = self.node("slice", left.start, base=left, lower=key, upper=stop, stride=step)
                    else:
                        self.pop("]")
                        left = self.node("index", left.start, base=left, key=key)
                continue
            if op == "{" and self.heading:
                break
            if op == "{" and left.kind not in BLOCK_STATEMENTS:
                if left.kind == "callable_ref" and self.tokens[self.i - 1].text != ")":
                    self.fail("참조 뒤의 즉시 적용은 괄호로 분리하세요: (&[node:action]){...}")
                params = self.record()
                left = self.node("named_call", left.start, fn=left, params=params)
                continue
            if op == "(" and left.kind not in BLOCK_STATEMENTS:
                self.pop()
                named = {}
                # isinstance 의 둘째 인자만 종류 이름의 묶음 (int, float)을 받는다 — 튜플은 여전히 없다.
                outer, self.kinds = self.kinds, left.kind == "builtin" and left.data["name"] == "isinstance"
                try:
                    args = self.arguments(")", named)
                finally:
                    self.kinds = outer
                left = python.applied(self, left, args, named)
                continue
            if op == "if" and minimum <= TERNARY:
                left = python.choice(self, left, TERNARY)
                continue
            if op == "?" and minimum <= TERNARY:
                self.pop()
                self.nl()
                yes = self.expr(TERNARY)
                self.nl()
                if self.t.text != ":":
                    if self.t.text in (">>", "&", "??"):
                        raise Fault("PURE_EXPRESSION", "조건 값의 가지에는 순수 식만 씁니다. "
                                    "순수 파이프 가지는 괄호로 묶으세요: 조건 ? (값 >> abs()) : 다른값. "
                                    "효과 있는 호출은 앞 문장이나 [if:] 블록에 둡니다.",
                                    Node("token", self.t.start, self.t.end), kind="compile")
                    self.fail("조건 값은 `조건 ? 참일 때 값 : 거짓일 때 값` 형태입니다. ':'가 필요합니다.")
                self.pop()
                self.nl()
                no = self.expr(TERNARY)
                left = self.node("conditional", left.start, condition=left, yes=yes, no=no)
                continue
            compared = python.comparison_at(self) is not None
            priority = PRECEDENCE["=="] if compared else PRECEDENCE.get(op, -1)
            if priority < minimum:
                break
            if compared:
                left = python.comparisons(self, left, priority + 0.1)
                continue
            self.pop()
            self.nl()
            right = self.expr(priority if op == "**" else priority + 0.1)
            if op == "*" and (python.is_repeatable(left) or python.is_repeatable(right)):
                items, count = (left, right) if python.is_repeatable(left) else (right, left)
                left = python.builtin_call(".repeat", left.start, right.end, items, count)
                continue
            kind = {">>": "pipe", "&": "parallel", "??": "fallback"}.get(op, "binary")
            if kind == "parallel":
                branches = [*parallel_branches(left), *parallel_branches(right)]
                if all(map(plain_value, branches)) and any(map(_number_or_truth, branches)):
                    raise Fault("SYNTAX", VALUE_PARALLEL, Node("token", left.start, right.end), kind="compile")
            left = self.combine(kind, op, left, right)
        return left

    def combine(self, kind, op, left, right):
        """`값 >> [noun:이름]{…}.역할` 의 역할은 파이프를 받은 명사에서 고른다."""
        chain, base = [], right
        while kind == "pipe" and base.kind in ("field", "index", "slice"):
            chain.append(base)
            base = base.data["base"]
        if kind == "pipe" and right.kind == "pure_call" and right.data["fn"].data.get("name", "").startswith("."):
            self.fail("파이프 오른쪽에는 메서드 대신 함수를 씁니다: 값 >> split(\",\")")
        if not chain or _noun_call(base) is None or base.kind == "pipe":
            return self.node(kind, left.start, op=op, left=left, right=right)
        out = Node(kind, left.start, base.end, {"op": op, "left": left, "right": base})
        for part in reversed(chain):
            out = Node(part.kind, left.start, part.end, {**part.data, "base": out})
        return out

    def definition(self, start, fn, **extra):
        self.pop("(")
        params, annotations = {}, {}
        self.nl()
        while self.t.text != ")":
            self.pop("$")
            p = self.name()
            if p in params:
                self.fail("중복 함수 인자입니다.")
            if self.accept(":"):
                annotations[p] = self.expr()
            params[p] = self.expr() if self.accept("=") else None
            if not self.accept(","):
                break
            self.nl()
        self.pop(")")
        self.nl()
        contract = self.record() if self.accept(":") else None
        end = self.i
        self.nl()
        if extra.get("noun") and self.t.text != "{":
            if contract is None:
                self.fail("명사 정의에는 행을 돌려주는 본문 {…}이 필요합니다. 재는 법이 아직 정해지지 않았으면 "
                          '본문 대신 :{뜻:"…",미정:["…"]}를 적으세요.')
            self.i = end        # 본문 없는 명사 — 뒤의 줄바꿈은 다음 문장의 것이다.
            body, extra = Node("sequence", contract.end, contract.end, {"statements": []}), {**extra, "open": True}
        else:
            outer, self.indexed, self.bound = (self.indexed, self.bound), 0, False
            body = self.block()
            self.indexed, self.bound = outer
        return self.node("def", start, name=fn, params=params, body=body, **extra,
                         **({"annotations": annotations} if annotations else {}),
                         **({"contract": contract} if contract is not None else {}))

    def arguments(self, close, named=None):
        return self.within(self._arguments, close, named)

    def _arguments(self, close, named):
        """`]` 까지의 목록 원소 또는 `)` 까지의 인자. `for` 가 오면 목록 표기 하나다."""
        self.nl()
        out, start = [], self.t.start
        while self.t.text != close:
            if named is not None and self.t.kind == "name" and self.tokens[self.i + 1].text == "=":
                key = self.name()
                self.pop("=")
                if key in named:
                    self.fail(f"같은 인자가 두 번 있습니다: {key}")
                named[key] = self.expr()
            elif named:
                self.fail("이름 붙인 인자 뒤에는 위치 인자를 둘 수 없습니다.")
            else:
                out.append(self.expr())
            self.nl()
            if self.t.text == "for" and len(out) == 1 and not named:
                return [python.comprehension(self, start, out[0], close)]
            if not self.accept(","):
                break
            self.nl()
        if self.t.kind == "string" and self.tokens[self.i - 1].kind == "string":
            self.fail("나란히 쓴 문자열은 이어지지 않습니다. 쉼표를 빠뜨렸으면 넣고, 이으려면 +를 쓰세요.")
        self.pop(close)
        return out

    def listing(self):
        """`[…]` — 목록, 펼침, 목록 표기."""
        start = self.pop("[").start
        parts, plain = [], []
        self.nl()
        while self.t.text != "]":
            begin = self.t.start
            if self.accept("*"):
                if plain:
                    parts.append(Node("list", plain[0].start, plain[-1].end, {"values": plain}))
                    plain = []
                value = self.expr()
                parts.append(python.builtin_call("list", begin, value.end, value))
            else:
                plain.append(self.expr())
            self.nl()
            if self.t.text == "for" and len(plain) == 1 and not parts:
                return python.comprehension(self, start, plain[0], "]")
            if not self.accept(","):
                break
            self.nl()
        if self.t.kind == "string" and self.tokens[self.i - 1].kind == "string":
            self.fail("나란히 쓴 문자열은 이어지지 않습니다. 쉼표를 빠뜨렸으면 넣고, 이으려면 +를 쓰세요.")
        self.pop("]")
        if not parts:
            return self.node("list", start, values=plain)
        if plain:
            parts.append(Node("list", plain[0].start, plain[-1].end, {"values": plain}))
        out = parts[0]
        for part in parts[1:]:
            out = Node("binary", start, part.end, {"op": "+", "left": out, "right": part})
        return out

    def record(self):
        return self.within(self._record, joined=True)

    def _record(self):
        start = self.pop("{").start
        fields, entries, has_spread, bare = {}, [], False, set()
        self.nl()
        while self.t.text != "}":
            if self.accept("**"):
                entries.append((None, self.expr()))
                has_spread = True
            elif python.computed_key(self):
                entries.append((None, python.computed_field(self)))
                has_spread = True
            else:
                if self.t.kind == "number":
                    # 1면·3월처럼 숫자로 시작하는 업무 키는 흔하다 — 고치는 법을 오류가 말한다(70회차 F70-3).
                    after = self.tokens[self.i + 1]
                    text = self.t.text + (after.text if after.kind == "name" and after.start == self.t.end else "")
                    self.fail(f'레코드 키는 이름이나 따옴표 문자열입니다. 숫자로 시작하는 키는 따옴표로 쓰세요: {{"{text}": …}}')
                if self.t.text == "[":
                    # {[$k]: 값} — 값으로 정한 키는 문법에 없다(긴문장 33회차 L33-1). 고치는 법을 오류가 말한다.
                    self.fail("레코드 키는 이름이나 따옴표 문자열입니다. 값으로 정한 키는 {$k: 값}으로 쓰거나 "
                              "from_entries([[$k, 값]])로 만드세요. "
                              "레코드는 keys/values/entries 로 읽으세요.")
                if self.t.kind == "name":
                    bare.add(self.t.text)
                key = ast.literal_eval(self.pop().text) if self.t.kind == "string" else self.name()
                if not isinstance(key, str) or key in fields:
                    self.fail("레코드 키는 중복 없는 문자열이어야 합니다.")
                self.pop(":")
                self.nl()
                fields[key] = self.expr()
                entries.append((key, fields[key]))
            self.nl()
            if not self.accept(","):
                break
            self.nl()
        self.pop("}")
        node = self.node("record", start, fields=fields, **({"entries": entries} if has_spread else {}))
        self.bare_keys[node.id] = bare
        return node

    def primary(self):
        token = self.t
        start, text = token.start, token.text
        if text in ("-", "+", "!"):
            self.pop()
            return self.node("unary", start, op=text, value=self.expr(9))
        if text == "not":
            self.pop()      # 비교보다 느슨하다: `not $a == $b` 는 `not ($a == $b)`.
            return self.node("unary", start, op=text, value=self.expr(PRECEDENCE["=="]))
        if text == "lambda":
            return python.lambda_expression(self)
        if text == "&":
            self.pop()
            self.pop("[")
            owner = self.name()
            self.pop(":")
            action = self.name()
            self.pop("]")
            return self.node("callable_ref", start, node=owner, action=action)
        if text == "$":
            self.pop()
            return self.node("ref", start, name=self.name())
        if token.kind == "number":
            self.pop()
            plain = text.replace("_", "")
            value = (int(plain, 16) if plain[:2] in ("0x", "0X")
                     else Decimal(plain) if any(c in plain for c in ".eE") else int(plain))
            return self.node("literal", start, value=value)
        if token.kind == "string":
            self.pop()
            if text.startswith("f"):
                return self.format_text(token)
            return self.node("literal", start, value=ast.literal_eval(text))
        if token.kind == "name" and text in python.CONSTANTS:
            self.pop()
            return self.node("literal", start, value=python.CONSTANTS[text])
        if text == "{":
            if python.record_comprehension(self):
                return self.within(python.record_from, self, joined=True)
            return self.record()
        if text == "[":
            head, following = self.tokens[self.i + 1:self.i + 3]
            # Only try is a standalone colon-free control head here.
            # A singleton literal/builtin is still a list, just like [1].
            if head.kind == "name" and (following.text == ":" or
                                         (head.text == "try" and following.text == "]")):
                return self.within(self.call_or_control, self.heading)
            return self.within(self.listing)
        if text == "(":
            saved = self.i
            self.pop()
            params = []
            while self.accept("$"):
                params.append(self.name())
                if not self.accept(","):
                    break
            if self.accept(")") and self.accept("=>"):
                self.nl()
                return self.node("lambda", start, params=params, body=self.expr())
            self.i = saved + 1
            self.nl()
            value = self.within(self.expr)
            self.nl()
            if self.t.text == "for":
                return self.within(python.comprehension, self, start, value, ")")
            if self.t.text == "," and self.kinds and value.kind == "builtin" and value.data["name"] in python.KINDS:
                names = [value.data["name"]]
                while self.accept(","):
                    self.nl()
                    if self.t.text == ")":
                        break
                    if self.t.kind != "name" or self.t.text not in python.KINDS:
                        self.fail(python.KIND_NAMES)
                    names.append(self.pop().text)
                    self.nl()
                self.pop(")")
                return self.node("kinds", start, names=names)
            if self.t.text == ",":
                self.fail("튜플은 없습니다. 값 묶음은 목록 [a, b]로 쓰세요.")
            self.pop(")")
            return value
        if token.kind == "name":
            module = python.in_module(self)
            self.pop()
            return self.node("ref" if self.interpolation and self.t.text != "(" and not module else "builtin", start, name=text)
        if text in ("**", "*"):
            self.fail(f"식을 읽을 수 없습니다: {text}. 펼침은 목록 [*$a, 값]과 레코드 {{**$r, 키:값}} 안에서만 씁니다. "
                      "zip(*$행들)처럼 행과 열을 바꾸려면 [[행[i] for 행 in $행들] for i in range(len($행들[0]))].")
        if text in ("~", "<"):
            self.fail(f"식을 읽을 수 없습니다: {text}. 비트 연산(~, <<)은 없습니다.")
        if text == "." and self.tokens[self.i + 1].text == ".":
            self.fail(SPREAD_DOTS)
        self.fail(f"식을 읽을 수 없습니다: {text}")

    def format_text(self, token, names=frozenset()):
        # Scan balanced interpolation delimiters; never run a second substitution.
        quoted = token.text[1:]
        delimiter = quoted[:3] if quoted.startswith((chr(34) * 3, chr(39) * 3)) else quoted[:1]
        prefix = 1 + len(delimiter)
        raw = quoted[len(delimiter):-len(delimiter)]
        parts, cursor, literal = [], 0, ""
        openings, pythonic = set(python.braces(raw)), False
        while cursor < len(raw):
            if cursor in openings:
                end = _interpolation_end(raw, cursor + 1)
                value = end and python.interpolation(
                    self, raw[cursor + 1:end - 1], token.start + prefix + cursor + 1, names)
                if value:
                    if literal:
                        parts.append(literal)
                        literal = ""
                    parts.append(value)
                    cursor, pythonic = end, True
                    continue
            if raw[cursor:cursor + 2] != "${":
                if raw[cursor] == "\\" and cursor + 1 < len(raw):
                    literal += raw[cursor:cursor + 2]
                    cursor += 2
                else:
                    literal += raw[cursor]
                    cursor += 1
                continue
            if literal:
                parts.append(literal)
                literal = ""
            begin, cursor, depth = cursor + 2, cursor + 2, 1
            while cursor < len(raw) and depth:
                char = raw[cursor]
                if char == "\\" and cursor + 1 < len(raw) and raw[cursor + 1] in "\"'":
                    self.fail("보간식 안에서는 따옴표를 이스케이프하지 않습니다. ${…} 안의 문자열은 따옴표를 그대로 쓰세요(바깥과 같은 따옴표도 됩니다).")
                if _starts_string(raw, cursor):
                    closed = _string_end(raw, cursor)
                    if closed is None:
                        break
                    cursor = closed
                    continue
                if char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                cursor += 1
            if depth:
                self.fail("보간의 닫는 }가 없습니다. ${ 와 } 의 짝, ${…} 안 문자열의 따옴표 짝을 확인하세요.")
            source = raw[begin:cursor - 1]
            parser = Parser(source, token.start + prefix + begin, interpolation=True)
            parser.formats = self.formats
            parts.append(python.spelled(parser, parser.expr(), source, token.start + prefix + begin))
        if literal:
            parts.append(literal)
        texts = [p for p in parts if isinstance(p, str)]
        # 파이썬 보간을 쓴 문자열에서만 `{{` 가 중괄호 한 글자다. 쓰지 않은 문자열의 뜻은 그대로다.
        escape = pythonic and any("{{" in p for p in texts)
        parts = [p if not isinstance(p, str) else
                 self._format_literal(python.undouble(p, self) if escape else p, delimiter) for p in parts]
        node = Node("format", token.start, token.end, {"parts": parts})
        self.formats.setdefault(node.id, {"token": token, "names": set(), "steps": []})
        return node

    def _format_literal(self, literal, delimiter):
        """f 문자열의 리터럴 조각을 해석한다. 조각이 바깥 따옴표로 끝나거나 삼중 따옴표를 품으면
        delimiter 로 다시 감싼 원문이 Python 구문 오류가 되므로(73회차 L73-1), 이스케이프되지 않은
        큰따옴표·줄바꿈만 이스케이프해 한 줄 큰따옴표 리터럴로 해석한다. 그래도 실패하면 IBL 위치가 있는 SYNTAX."""
        try:
            return ast.literal_eval(delimiter + literal + delimiter)
        except SyntaxError:
            pass
        escaped = re.sub(r'(?<!\\)((?:\\\\)*)"', r'\1\\"', literal)
        escaped = escaped.replace("\n", "\\n").replace("\r", "\\r")
        try:
            return ast.literal_eval('"' + escaped + '"')
        except SyntaxError:
            self.fail("f 문자열의 리터럴 조각을 해석할 수 없습니다. 이스케이프(\\)와 따옴표 짝을 확인하세요.")

    def call_or_control(self, heading=False):
        start = self.pop("[").start
        name = self.name()
        if name == "def":
            self.pop(":")
            fn = self.name()
            self.pop("]")
            return self.definition(start, fn)
        if name == "suppose":
            self.pop(":")
            value = self.expr()
            self.pop("]")
            self.nl()
            return self.node("suppose", start, value=value, body=self.block())
        if name in ("if", "case", "repeat"):
            self.pop(":")
            mode = self.pop().text if name == "repeat" and self.t.text in ("while", "until") else "count"
            self.accept(":") if mode != "count" else None
            value = self.expr()
            self.pop("]")
            self.nl()
            if name == "case":
                self.pop("{")
                self.nl()
                branches, otherwise = [], None
                while self.t.text != "}":
                    self.pop("[")
                    label = self.name()
                    if label == "when":
                        self.pop(":")
                        condition = self.expr()
                        self.pop("]")
                        self.nl()
                        branches.append((condition, self.block()))
                    elif label == "else" and otherwise is None:
                        self.pop("]")
                        self.nl()
                        otherwise = self.block()
                    else:
                        self.fail("case에는 [when:식]과 하나의 [else]를 씁니다.")
                    self.nl()
                self.pop("}")
                return self.node("case", start, value=value, branches=branches, otherwise=otherwise)
            self.indexed += name == "repeat"
            body = self.block()
            self.indexed -= name == "repeat"
            otherwise = python.otherwise(self) if name == "if" else None
            return self.node(name, start, value=value, body=body, otherwise=otherwise, mode=mode)
        if name == "try":
            self.pop("]")
            self.nl()
            body = self.block()
            catch, final = self.attached("catch"), self.attached("finally")
            if catch is None and final is None:
                self.fail("try에는 catch 또는 finally가 필요합니다.")
            return self.node("try", start, body=body, catch=catch, final=final)
        self.pop(":")
        action = self.name()
        self.pop("]")
        if name == "noun" and self.t.text == "(":
            return self.definition(start, action, noun=True)
        has_record = self.t.text == "{"
        if has_record and name == "table" and action == "each":
            j = self.i + 1
            while self.tokens[j].text == "\n":
                j += 1
            if self.tokens[j].text == "}":
                after = j + 1
                while self.tokens[after].text == "\n":
                    after += 1
                has_record = self.tokens[after].text == "{"
            else:
                has_record = self.tokens[j + 1].text == ":"
        elif has_record and heading:
            # `for $x in [noun:이웃] {` 의 `{` 는 본문이다 — `이름:` 으로 시작할 때만 인자다.
            j = self.i + 1
            while self.tokens[j].text == "\n":
                j += 1
            has_record = self.tokens[j].text in ("}", "**") or self.tokens[j + 1].text == ":"
        params = self.record() if has_record else Node("record", start, self.tokens[self.i - 1].end, {"fields": {}})
        body = None
        if name == "table" and action == "each":
            self.nl()
            self.indexed += 1
            body = self.block()
            self.indexed -= 1
        # 노드 지정 `[node:action]{…}@별칭`(판본 1 문법의 이월, 2026-10-05 표면 바인딩 ① 잔여): 이 호출을 어느 몸에서
        # 실행할지(@hub=주 컴퓨트 노드, @폰2 …). 값 자리의 @(이메일 등)와 충돌하지 않는다 — 인자 블록 밖, 호출 직후만.
        target = None
        if self.t.text == "@" and self.tokens[self.i + 1].kind == "name":
            self.pop()
            target = self.name()
        return self.node("call", start, node=name, action=action, params=params, body=body,
                         **({"target": target} if target else {}))

    def attached(self, name):
        saved = self.i
        self.nl()
        if self.t.text == "[" and self.tokens[self.i + 1].text == name:
            self.pop("[")
            self.pop(name)
            self.pop("]")
            self.nl()
            return self.block()
        self.i = saved
        return None


def parse(source):
    try:
        return Parser(source).program()
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise Fault("SYNTAX", str(exc), kind="compile") from exc
