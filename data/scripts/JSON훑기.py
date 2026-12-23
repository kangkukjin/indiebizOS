"""JSON훑기 — 큰 JSON 을 깊이까지 훑어 구조·잎·찾은 자리를 행으로 준다.

args(JSON stdin):
  path: JSON 파일(.jsonl 이면 줄마다 한 값인 목록)  |  value: 값 — 둘 중 하나
  op: shape(기본) 자리의 꼴마다 {path, type, count, length, sample, more}. 목록의 원소는 path 의 [] 로 모은다.
                  {id: 기록}처럼 키가 이름이 아니라 자료인 객체는 .* 로 모은다(키 60개 초과, 또는 5개 이상이
                  모두 비슷한 모양의 객체). sample 은 처음 본 값, 객체는 앞쪽 키 이름들이다.
                  length 는 글자 수·원소 수·키 수(자리마다 다르면 "최소~최대"), more:true 는 depth 아래가 더 있다는 뜻.
                  얕은 자리부터 나온다
      leaves      모든 잎을 {path, value} 로. 빈 {} 와 [] 도 잎이다
      find        키 이름 또는 잎 값이 pattern(정규식, 대소문자 안 가림)에 맞는 자리 {path, key, value, hit}
                  key 는 그 자리를 담은 가장 가까운 키, hit 는 "key" 또는 "value"
  prefix: 이 자리 아래만(예: "documents[0].blocks"). 모든 op
  depth: shape 가 내려갈 깊이(기본 6) · on: find 의 대상 key|value|any(기본 any)
  limit: 행 수(기본 200). total 은 전체 개수, more 는 남은 것이 있는지
  max_chars: 값 하나의 글자 상한(기본 300, 0=제한 없음). 자른 행은 cut:true 와 원래 글자 수 length 를 가진다
path 는 IBL 에서 값 뒤에 그대로 붙여 읽을 수 있는 표기다: a.b[0]["띄어 쓴 키"]
"""
import json
import re
import sys
from collections import deque

from script_text_input import InputError, resolve, run

MANY_KEYS = 60
SAME_SHAPE = 5


def _step(path: str, key) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    if re.fullmatch(r"[^\W\d]\w*", key):
        return f"{path}.{key}" if path else key
    return f"{path}[{json.dumps(key, ensure_ascii=False)}]"


def _load(args):
    if ("path" in args) == ("value" in args):
        raise InputError("path(JSON 파일)와 value(값) 중 하나를 주세요.")
    if "value" in args:
        return args["value"]
    path = resolve(args["path"])
    text = path.read_text(encoding="utf-8-sig")
    try:
        if path.suffix.lower() in (".jsonl", ".ndjson"):
            return [json.loads(line) for line in text.split("\n") if line.strip()]
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise InputError(f"path: JSON 이 아닙니다({e.lineno}줄 {e.colno}칸: {e.msg}): {path}") from None


def _children(value):
    if isinstance(value, dict):
        return list(value.items())
    return list(enumerate(value))


def walk(root):
    """(path, 가장 가까운 키, 자기 키인가, 값)을 문서 순서로. 깊은 자료에서 멈추지 않게 재귀를 쓰지 않는다."""
    stack = [("", None, False, root)]
    while stack:
        path, key, own, value = stack.pop()
        yield path, key, own, value
        if isinstance(value, (dict, list)):
            named = isinstance(value, dict)
            stack.extend((_step(path, k), k if named else key, named, v) for k, v in reversed(_children(value)))


def _narrow(root, prefix):
    """prefix 자리의 값. 자리 표기를 풀어 따라간다."""
    value, rest = root, prefix
    token = re.compile(r'\.?([^\W\d]\w*)|\[(\d+)\]|\[("(?:[^"\\]|\\.)*")\]')
    while rest:
        m = token.match(rest)
        if not m:
            raise InputError(f'prefix 를 읽을 수 없습니다: {rest!r}. 예: a.b[0]["띄어 쓴 키"]')
        key = int(m[2]) if m[2] else json.loads(m[3]) if m[3] else m[1]
        try:
            if isinstance(key, int) != isinstance(value, list):
                raise KeyError(key)
            value = value[key]
        except (KeyError, IndexError, TypeError):
            raise InputError(f"prefix 자리가 없습니다: {prefix} ({m[0]} 에서 멈춤)") from None
        rest = rest[m.end():]
    return value


def _type(value) -> str:
    return {dict: "object", list: "list", str: "text", bool: "bool", type(None): "null"}.get(type(value), "number")


def _shown(value, top) -> dict:
    """행에 실을 값. 상한을 넘으면 자른 글과 원래 길이."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if top and len(text) > top:
        return {"value": text[:top], "cut": True, "length": len(text)}
    return {"value": value, "cut": False, "length": len(text)}


def _keys_are_data(value) -> bool:
    if len(value) > MANY_KEYS:
        return True
    if len(value) < SAME_SHAPE or not all(isinstance(v, dict) and v for v in value.values()):
        return False
    keys = [set(v) for v in value.values()]
    return 2 * len(set.intersection(*keys)) >= len(set.union(*keys))


def shape(root, base, depth):
    rows = {}
    queue = deque([(base, 0, root)])
    while queue:
        path, level, value = queue.popleft()
        row = rows.setdefault((path, _type(value)), {"count": 0, "sizes": [], "sample": None, "more": False})
        row["count"] += 1
        if isinstance(value, (dict, list, str)):
            row["sizes"].append(len(value))
        if not isinstance(value, (dict, list)):
            if row["sample"] is None and value is not None:
                row["sample"] = value[:60] if isinstance(value, str) else value
            continue
        if isinstance(value, dict) and value and row["sample"] is None:
            row["sample"] = ", ".join(value)[:100]
        if value and level >= depth:
            row["more"] = True
            continue
        if isinstance(value, list):
            below = [(path + "[]", v) for v in value]
        elif _keys_are_data(value):
            below = [(path + ".*", v) for v in value.values()]
        else:
            below = [(_step(path, k), v) for k, v in value.items()]
        queue.extend((p, level + 1, v) for p, v in below)
    out = []
    for (path, kind), row in rows.items():
        sizes = row["sizes"]
        length = None if not sizes else (str(sizes[0]) if min(sizes) == max(sizes) else f"{min(sizes)}~{max(sizes)}")
        out.append({"path": path, "type": kind, "count": row["count"], "length": length,
                    "sample": row["sample"], "more": row["more"]})
    return out


def work(args):
    op = args.get("op", "shape")
    if op not in ("shape", "leaves", "find"):
        raise InputError("op 는 shape·leaves·find 입니다.")
    if op == "find" and not args.get("pattern"):
        raise InputError("find 에는 pattern(정규식)이 필요합니다.")
    base = args.get("prefix", "")
    root = _narrow(_load(args), base)
    limit, top, on = args.get("limit", 200), args.get("max_chars", 300), args.get("on", "any")
    if op == "shape":
        rows = shape(root, base, args.get("depth", 6))
        return {"items": rows[:limit], "total": len(rows), "more": len(rows) > limit}
    if op == "find":
        try:
            rx = re.compile(args["pattern"], re.I)
        except re.error as e:
            raise InputError(f"pattern: 정규식을 읽을 수 없습니다: {e}") from None
    items, total = [], 0
    for path, key, own, value in walk(root):
        full = path if not base else base + (path if path.startswith("[") or not path else "." + path)
        leaf = not isinstance(value, (dict, list)) or not value
        if op == "leaves":
            row = {"path": full} if leaf else None
        else:
            hit = None
            if on != "value" and own and rx.search(key):
                hit = "key"
            elif on != "key" and leaf and rx.search(value if isinstance(value, str) else json.dumps(value)):
                hit = "value"
            row = {"path": full, "key": key, "hit": hit} if hit else None
        if row is not None:
            total += 1
            if len(items) < limit:
                items.append({**row, **_shown(value, top)})
    return {"items": items, "total": total, "more": total > len(items)}


if __name__ == "__main__":
    sys.exit(run(work))
