"""surface_reach.py — 표면이 남에게 여는 문장이 **무엇에 닿는가** (2026-12-17).

설계 정본: docs/PUBLIC_PAGE_GENERAL_PATH_DESIGN_2026_12_17.md §3.3 (0단계).

남(포털 회원·손님, 뒤에는 공개 면의 방문자)에게 여는 것은 주인이 선언한 문장의 원문이다. 그 문장을 열어도 되는지는
글자가 아니라 문장이 닿는 잎 낱말과 자원으로 정한다 — `[fn:이름]` 한 줄 뒤에 어떤 낱말이 있는지는 글자에 없다
(실측: 포털 관문의 `self` 글자 금지는 관용구 본문을 보지 않아, 장부에 쓰는 관용구 호출이 그대로 통과했다).

새로 분석하지 않는다. 실행기가 병렬 입장 판정에 쓰는 컴파일 결과의 접근 요약(`plan.accesses` — 관용구를 본문까지
풀어 낱말의 자원 선언과 글자로 정해진 인자에서 `(방식, 영역, 대상)` 을 낸다)을 그대로 읽는다.

  reach(code)                  문장이 닿는 것 — 효과와 잎 접근 목록. 컴파일하지 못하면 ok=False.
  judge(code, closed_nodes=…)  열어도 되는가 — (허용, 까닭). 닫힌 노드의 잎은 `grant` 가 덮는 것만 연다.

낱말 이름은 이 파일에 없다. 무엇이 닫힌 노드이고 무엇을 열어 줬는지는 부르는 쪽(관문)의 데이터다.
"""
import os
import re
import threading

_REF = re.compile(r"\$\{?([A-Za-z_가-힣]\w*)")
_HEAD = re.compile(r"\[(\w+):(\w+)\]")
_CACHE: dict = {}
_LOCK = threading.Lock()
_CACHE_MAX = 2048


def _stamp() -> tuple:
    """낱말 등록부와 관용구 원장의 판 — 둘 중 하나가 바뀌면 같은 문장도 다른 곳에 닿을 수 있다."""
    marks = []
    try:
        from ibl_access import _get_nodes_path
        marks.append(os.stat(_get_nodes_path()).st_mtime_ns)
    except Exception:
        marks.append(None)
    try:
        import function_store
        catalog = function_store.storage_root() / "catalog.json"
        marks.append((str(catalog), os.stat(catalog).st_mtime_ns))
    except Exception:
        marks.append(None)
    return tuple(marks)


def reach(code: str, project_path: str = ".") -> dict:
    """문장이 닿는 것. 입력(`$이름`)은 값 모름으로 둔다 — 입력이 자원 인자 자리에 오면 그 접근은 '미정'이 된다.

    반환: {ok, error, effects:[…], leaves:[{action, mode, declared, resources:[(영역, 대상)]|None}]}
      · resources None = 어느 것을 건드릴지 글자로 정해지지 않았다(선언이 없거나 값이 입력에 달렸다).
      · 효과가 'unknown' 인 호출이 끼면 action '<input-dependent>' 쓰기 잎이 하나 더 온다(실행기와 같은 보수 처리).
    """
    text = (code or "").strip()
    key = (text, str(project_path), _stamp())
    with _LOCK:
        hit = _CACHE.get(key)
    if hit is not None:
        return hit
    try:
        from function_library import compile_current
        from ibl_v2_types import UNKNOWN
        from ibl_v2_access import with_unknown
        types = {name: UNKNOWN for name in set(_REF.findall(text))}
        plan = compile_current(text, project_path=project_path, input_types=types)
        if plan.issues:
            first = plan.issues[0]
            result = {"ok": False, "error": str(first.get("code") or first.get("message") or "invalid"),
                      "effects": sorted(plan.effects), "leaves": []}
        else:
            leaves = [{"action": a.action, "mode": a.mode, "declared": bool(a.declared),
                       "resources": None if a.resources is None else [(r[0], r[1]) for r in a.resources]}
                      for a in with_unknown(plan.accesses, plan.effects)]
            leaves.sort(key=lambda row: (row["action"], row["mode"], str(row["resources"])))
            result = {"ok": True, "error": None, "effects": sorted(plan.effects), "leaves": leaves}
    except Exception as exc:  # 판정할 수 없는 문장은 여는 쪽에서 닫는다 — 여기서는 까닭만 남긴다
        result = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:160]}", "effects": [], "leaves": []}
    with _LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        _CACHE[key] = result
    return result


def reached_actions(code: str, project_path: str = ".") -> set:
    """닿는 잎 낱말의 (노드, 액션) 집합 — 진열 가능 여부처럼 '어느 노드에 닿나'만 볼 때."""
    return {tuple(leaf["action"].split(":", 1)) for leaf in reach(code, project_path)["leaves"]
            if ":" in leaf["action"]}


def _covered(leaf: dict, grant: dict) -> bool:
    """이 접근을 열어 줬는가 — 선언이 있고, 대상이 글자로 정해졌고, 그 대상 전부가 준 목록 안일 때만.
    쓰기를 열어 준 대상은 읽기도 연 것이다(쓰는 문장은 읽는다)."""
    if not leaf["declared"] or leaf["resources"] is None:
        return False
    allowed = {tuple(x) for x in (grant.get("write") or ())}
    if leaf["mode"] == "read":
        allowed |= {tuple(x) for x in (grant.get("read") or ())}
    return all(tuple(resource) in allowed for resource in leaf["resources"])


def judge(code: str, *, closed_nodes, grant=None, project_path: str = ".") -> tuple:
    """남에게 열어도 되는 문장인가 → (허용, 까닭).

    closed_nodes : 기본으로 닫힌 노드 이름들(부르는 쪽의 데이터). 이 노드의 잎은 grant 가 덮을 때만 열린다.
    grant        : {"read": [(영역, 대상)…], "write": [(영역, 대상)…]} — 주인이 이 문장에 열어 준 자원.
    닫힌 쪽으로 실패한다: 컴파일하지 못한 문장, 모델을 부르는 문장, 닫힌 노드에 닿는데 덮이지 않은 접근.
    """
    found = reach(code, project_path)
    if not found["ok"]:
        return False, "판정할 수 없는 동작입니다"
    if "model" in found["effects"]:
        return False, "허용되지 않는 동작입니다 (AI 호출 동작은 제공되지 않습니다)"
    closed = set(closed_nodes or ())
    grant = grant or {}
    seen = set()
    for leaf in found["leaves"]:
        seen.add(leaf["action"])
        node = leaf["action"].split(":", 1)[0]
        if node in closed and not _covered(leaf, grant):
            return False, "허용되지 않는 동작입니다"
    # 접근 요약에는 바깥을 읽거나 쓰는 호출만 온다. 문장에 글자로 적힌 닫힌 노드의 낱말이 요약에 없으면
    # 무엇에 닿는지 확인할 길이 없으니 닫는다(글자 금지 시절의 거절을 그대로 지킨다).
    for node, action in set(_HEAD.findall(code or "")):
        if node in closed and f"{node}:{action}" not in seen:
            return False, "허용되지 않는 동작입니다"
    return True, ""


def grant_of(code: str, *, closed_nodes, project_path: str = "."):
    """이 문장을 열려면 주인이 열어 줘야 하는 자원 — 승인 화면이 보여 줄 목록.

    닫힌 노드의 잎이 건드리는 자원만 센다(열린 노드의 낱말은 승인 없이 지나간다).
    반환 {"read": [(영역, 대상)…], "write": […]}. 열 수 없는 문장이면 None —
    판정할 수 없거나, 모델을 부르거나, 닫힌 노드의 접근이 글자로 정해지지 않을 때."""
    found = reach(code, project_path)
    if not found["ok"] or "model" in found["effects"]:
        return None
    closed = set(closed_nodes or ())
    out = {"read": set(), "write": set()}
    for leaf in found["leaves"]:
        if leaf["action"].split(":", 1)[0] not in closed:
            continue
        if not leaf["declared"] or leaf["resources"] is None:
            return None
        out[leaf["mode"]].update(tuple(r) for r in leaf["resources"])
    grant = {mode: sorted(values) for mode, values in out.items()}
    return grant if judge(code, closed_nodes=closed, grant=grant, project_path=project_path)[0] else None


# ── 표면 요청의 관문 — 포털 계기와 공개 면이 같이 쓴다 ─────────────────────────────

VALUE_MAX = 400      # 입력 값 하나의 글자 상한
ITEM_MAX = 4000      # 행 입력(item) 전체의 글자 상한


def templates_of(manifest) -> list:
    """앱 선언에 적힌 동작 문장 전부(재귀) — `action` 자리의 문자열. 여러 줄 문장·`#!ibl` 머리도 그대로 원문이다."""
    out = []

    def walk(o):
        if isinstance(o, dict):
            for key, value in o.items():
                if key == "action" and isinstance(value, str) and value.strip():
                    out.append(value.strip())
                else:
                    walk(value)
        elif isinstance(o, list):
            for value in o:
                walk(value)

    walk(manifest)
    return out


def _scalar(v) -> bool:
    return isinstance(v, (str, int, float, bool)) and (not isinstance(v, str) or len(v) <= VALUE_MAX)


_AI = {}


def ai_actions() -> set:
    """모델을 부르는 낱말((노드, 액션)) — 낱말 등록부의 `ai_call` 선언에서."""
    stamp = _stamp()
    if _AI.get("stamp") != stamp:
        acts = set()
        from ibl_access import load_nodes_raw
        for node, cfg in ((load_nodes_raw() or {}).get("nodes", {}) or {}).items():
            for action, decl in ((cfg or {}).get("actions") or {}).items():
                if isinstance(decl, dict) and decl.get("ai_call"):
                    acts.add((node, action))
        _AI.update(stamp=stamp, acts=acts)
    return _AI["acts"]


def request_allowed(code: str, inputs, declared, templates, *, closed_nodes, grant=None,
                    project_path: str = ".") -> tuple:
    """남이 보낸 실행 요청을 받아도 되는가 → (허용, 까닭).

    code 는 선언된 문장의 **원문과 글자 그대로** 같아야 한다(치환 없음 — 고정 인자는 원문에 묶인다).
    inputs·declared 는 그 문장이 참조하는 `$이름` 안이어야 하고 값은 짧은 스칼라(행 입력 item 만 얕은 레코드)다.
    그 뒤 문장이 닿는 낱말로 판정한다(judge). 모델을 부르는 낱말은 열지 않는다."""
    text = (code or "").strip()
    if text not in {t.strip() for t in templates}:
        return False, "선언되지 않은 동작입니다"
    if not isinstance(inputs, dict) or not isinstance(declared, list):
        return False, "허용되지 않는 형식입니다"
    names = set(_REF.findall(text))
    if (set(declared) | set(inputs)) - names:
        return False, "선언되지 않은 입력입니다"
    import json
    for key, value in inputs.items():
        if key == "item":
            if not isinstance(value, dict) or len(json.dumps(value, ensure_ascii=False)) > ITEM_MAX \
                    or not all(_scalar(x) or (isinstance(x, dict) and all(_scalar(y) for y in x.values()))
                               for x in value.values()):
                return False, "허용되지 않는 행 입력 형식입니다"
        elif not _scalar(value):
            return False, "입력이 너무 길거나 허용되지 않는 형식입니다"
    ok, why = judge(text, closed_nodes=closed_nodes, grant=grant, project_path=project_path)
    if not ok:
        return False, why
    try:
        ai = ai_actions()
    except Exception:
        return False, "판정할 수 없는 동작입니다"
    if (set(_HEAD.findall(text)) | reached_actions(text, project_path)) & ai:
        return False, "허용되지 않는 동작입니다 (AI 호출 동작은 제공되지 않습니다)"
    return True, ""
