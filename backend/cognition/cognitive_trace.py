"""
cognitive_trace.py - 도구 호출 trace 직렬화 + 호출 분류·IBL 호출 경제
IndieBiz OS Core

agent_cognitive.py 에서 분리(2026-07-17, 1500줄 규칙 모듈화). 평가자 입력용
도구 호출 시퀀스 직렬화(serialize_tool_trace)·검증용 액션 원장(build_action_ledger)·
호출 읽기/쓰기 분류(_classify_call)·IBL 호출 경제(ibl_call_cost)와 그 헬퍼들.
실행 에이전트 자기반성 턴(should_self_reflect·build_reflection_message)은 2026-09-12 호출이
빠진 뒤(43e4c5c89) 남아 있던 것을 2026-12-10 지웠다.
전부 모듈 레벨 순수 함수라 mixin 과 독립 — 기존 import 경로(agent_cognitive)는
재수출로 유지된다.
"""

import json
import re
from typing import Any, Dict, List, Union


# ============================================================
# 도구 호출 trace 직렬화 (평가자 입력용)
# ============================================================

# 파일 경로 인풋 키 — Write/Edit/MultiEdit 류와 IBL self:write 등에서 파일 경로를 담는 흔한 키들.
# tool_calls에서 input을 스캔할 때 이 키 중 하나가 있으면 생성/수정된 파일 후보로 본다.
_FILE_PATH_INPUT_KEYS = ("file_path", "path", "filepath", "target", "output", "output_path", "filename")
# 파일 변경(생성/수정) 의미를 갖는 도구 이름 — 정규화된 이름 기준.
_FILE_WRITE_TOOL_NAMES = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


def _brief_input(tool_input: Any, max_len: int = 160) -> str:
    """tool input dict를 한 줄로 요약. 키=값 일부만 보여서 시퀀스 트레이스를 짧게 유지."""
    if not isinstance(tool_input, dict) or not tool_input:
        if tool_input in (None, "", {}):
            return ""
        s = str(tool_input)
        return s if len(s) <= max_len else s[:max_len] + "…"
    parts = []
    # 우선 순위: 식별성 높은 키 먼저 (execute_ibl/IBL/Write/Edit/Bash 등의 핵심 인자)
    priority_keys = (
        "node", "action", "op", "command", "query", "name",
        "file_path", "path", "filepath", "output_path",
        "subagent_type", "url", "id",
    )
    seen = set()
    for k in priority_keys:
        if k in tool_input and k not in seen:
            v = tool_input[k]
            sv = str(v) if not isinstance(v, (dict, list)) else json.dumps(v, ensure_ascii=False)
            if len(sv) > 60:
                sv = sv[:60] + "…"
            parts.append(f"{k}={sv}")
            seen.add(k)
    # 남은 키는 이름만 (값 너무 클 수 있음)
    remaining = [k for k in tool_input.keys() if k not in seen]
    if remaining:
        parts.append("+" + ",".join(remaining[:5]))
    joined = " ".join(parts)
    return joined if len(joined) <= max_len else joined[:max_len] + "…"


def _normalize_tool_entry(entry: Union[str, Dict[str, Any]]) -> Dict[str, Any]:
    """문자열(legacy) 또는 dict(신규 구조)를 표준 dict로 변환."""
    if isinstance(entry, dict):
        return {
            "name": entry.get("name") or entry.get("tool_name") or "",
            "input": entry.get("input") or {},
            "result": entry.get("result", ""),
            "is_error": bool(entry.get("is_error", False)),
            # 실행 증거에서 읽은 실제 호출(액션·대상). 없으면 None — 원장이 코드 글자로 물러난다.
            "runtime_calls": entry.get("runtime_calls"),
        }
    # 문자열 — name·input 불명, 결과만 보존 (backward-compat)
    return {"name": "", "input": {}, "result": str(entry), "is_error": False}


def _merge_keywords(existing: str, new: str) -> str:
    """두 키워드 문자열을 합집합으로 병합 (순서 보존, 중복 제거).

    심층메모리 UPDATE/REPLACE 시 키워드가 무한 누적되지 않도록."""
    seen, out = set(), []
    for kw in (existing or "").split(",") + (new or "").split(","):
        k = kw.strip()
        if k and k.lower() not in seen:  # vj-ok: 내부 트레이스 키 dedup
            seen.add(k.lower())
            out.append(k)
    return ",".join(out)


def _unwrap_payload(obj: Any, depth: int = 0) -> Any:
    """전송 JSON만 해독한다. 실행 상태와 업무 객체의 필드는 원형으로 둔다."""
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except (ValueError, TypeError):
            return obj
    return obj


def _result_evidence(result: Any) -> str:
    """평가자에게 보여줄 결과 발췌의 원문 — envelope 대신 실제 내용(검색 결과 등).

    발췌가 `{"success": true, "steps_completed"...}` 포장에서 끝나면 평가자가
    증거 없이 자기 파라미터 지식으로 사실성을 판정하는 사고가 난다
    (2026-07-03 fable5 오판: 실제 검색 증거를 못 보고 실존 모델을 허구로 판정)."""
    try:
        unwrapped = _unwrap_payload(result)
    except Exception:
        return str(result)
    if isinstance(unwrapped, str):
        return unwrapped
    if isinstance(unwrapped, dict) and unwrapped.get("edition") == 2 and "value" in unwrapped:
        # 실행 봉투의 전송 사본·재개 안내가 업무 값 중간의 검증을 밀어내지 않게 한다.
        # 성공/실패·원천 완전성·진단은 보존한다. 원본은 result_ref로 계속 회수 가능하다.
        unwrapped = {k: v for k, v in unwrapped.items() if k not in {
            "value_wire", "continuation", "inputs_resolved", "_hint", "_display"}}
        if "evidence_summary" in unwrapped:
            unwrapped.pop("evidence", None)
        ref = unwrapped.get("result_ref")
        if isinstance(ref, dict):
            unwrapped["result_ref"] = {k: ref[k] for k in ("id", "chars", "value_chars") if k in ref}
    try:
        return json.dumps(unwrapped, ensure_ascii=False)
    except Exception:
        return str(result)


def _bounded_result_evidence(body: str, limit: int) -> str:
    """작은 업무 필드는 온전히 남기고 큰 필드만 경로·크기로 생략 표시한다.

    검증 이름/업무 도메인을 추측하지 않는다. 거짓·null·오류도 원값 그대로다.
    여전히 큰 결과나 비구조 결과는 앞뒤 발췌와 명시적 생략 고지로 물러난다.
    """
    try:
        record = json.loads(body)
    except (ValueError, TypeError):
        record = None
    if isinstance(record, dict) and record.get("edition") == 2 and isinstance(record.get("value"), dict):
        value = record["value"]
        fields = sorted(value, key=lambda k: len(json.dumps(value[k], ensure_ascii=False)), reverse=True)
        for key in fields:
            old = json.dumps(value[key], ensure_ascii=False)
            omitted = {"_evaluation_omitted": True, "path": ["value", key], "chars": len(old)}
            if len(json.dumps(omitted, ensure_ascii=False)) >= len(old):
                continue
            value[key] = omitted
            body = json.dumps(record, ensure_ascii=False)
            if len(body) <= limit:
                return body
    marker = " …[본문 일부 생략]… "
    if limit <= len(marker) + 1:
        return "…"
    size = limit - len(marker)
    return body[:(size + 1) // 2] + marker + body[-(size // 2):]


def serialize_tool_trace(
    items: List[Union[str, Dict[str, Any]]],
    total_budget: int = 8000,
    head_keep: int = 8,
    tail_keep: int = 8,
    per_result_chars: int = 1600,
) -> str:
    """도구 호출 시퀀스를 평가자가 읽을 수 있는 한 문자열로 직렬화.

    핵심 원칙: **호출 이름·순서는 어떤 경우에도 보존**한다. 결과 본문만 잘라낸다. 헤더 자체가 예산보다 크면 그 크기가 하한이다.
    호출 수가 많아 total_budget을 넘으면, 앞 head_keep + 뒤 tail_keep 개 호출만 상세히 보여주고
    가운데는 "[헤더만 — 결과 생략]" 모드로 압축하여 시퀀스 자체는 끝까지 노출한다.

    Args:
        items: dict(`{name,input,result,is_error}`) 또는 str(legacy) 리스트
        total_budget: 직렬화 결과 전체 길이 한계 (대략치)
        head_keep: 앞쪽에서 결과까지 상세히 보여줄 호출 수
        tail_keep: 뒤쪽에서 결과까지 상세히 보여줄 호출 수
        per_result_chars: 호출당 결과 본문 최대 길이

    Returns:
        직렬화된 트레이스 문자열 (items 비어있으면 "").
    """
    if not items:
        return ""

    normalized = [_normalize_tool_entry(it) for it in items if it is not None]
    if not normalized:
        return ""

    total = len(normalized)
    # 모든 호출의 헤더(이름+input brief)는 무조건 살린다.
    # detail 마스크: True면 결과까지 노출, False면 헤더만.
    if total <= head_keep + tail_keep:
        detail_mask = [True] * total
    else:
        detail_mask = (
            [True] * head_keep
            + [False] * (total - head_keep - tail_keep)
            + [True] * tail_keep
        )

    title = f"# 도구 호출 시퀀스 (총 {total}회)"
    headers, bodies = [], []
    for idx, (entry, detailed) in enumerate(zip(normalized, detail_mask), start=1):
        name = entry["name"] or "(이름미상)"
        brief = _brief_input(entry["input"])
        err_tag = " [ERROR]" if entry["is_error"] else ""
        header = f"[{idx}] {name}({brief}){err_tag}" if brief else f"[{idx}] {name}{err_tag}"
        from ibl_honesty import truncation_evidence
        cuts = truncation_evidence(entry["result"]).get("truncations") or []
        if cuts:
            scopes = ",".join(sorted({str(c.get("scope", "unknown")) for c in cuts}))
            header += f" [절단 증거 {len(cuts)}건: {scopes}; 전량 확인으로 간주하지 말 것]"
        headers.append(header)
        result = _result_evidence(entry["result"]) if entry["result"] else ""
        bodies.append(result.strip().replace("\n", " ") if detailed else "")

    # 헤더와 생략 고지를 먼저 예약한다. 짧은 결과는 전부 싣고 남은 예산을
    # 긴 결과에 균등 배분하여 앞쪽 대량 자료가 마지막 검증을 밀어내지 않는다.
    notice = "  (일부 결과 본문 생략됨 — 발췌만으로 전량 확인을 단정하지 말 것)"
    base = len("\n".join([title] + headers))
    available = max(0, total_budget - base - len(notice) - 1)
    limits = [0] * total
    active = [i for i, body in enumerate(bodies) if body]
    caps = {i: min(len(bodies[i]), max(0, per_result_chars)) + 7 for i in active}
    while active and available >= 8 * len(active):
        share = available // len(active)
        small = [i for i in active if caps[i] <= share]
        if not small:
            for i in active:
                limits[i] = share - 7  # 줄바꿈 + 결과 접두사
            break
        for i in small:
            limits[i] = caps[i] - 7
            available -= caps[i]
        active = [i for i in active if i not in small]

    lines = [title]
    omitted = False
    for entry, header, body, limit in zip(normalized, headers, bodies, limits):
        lines.append(header)
        if body and limit:
            if len(body) > limit:
                body = _bounded_result_evidence(body, limit)
                omitted = True
            lines.append("    → " + body)
        elif entry["result"]:
            omitted = True
    if omitted:
        lines.append(notice)
    # 헤더만으로 예산을 넘는 경우에도 호출 순서·실패·원천 절단은 숨기지 않는다.
    serialized = "\n".join(lines)

    return serialized


# 검증용 액션 원장 — execute_ibl의 code에서 [node:action]을 추출해 '실제 실행된 액션 전수'를
# 정규화 리스트로 만든다. serialize_tool_trace는 모든 execute_ibl을 'execute_ibl(+code)'로만
# 보여줘(브리프에 code 미노출) 평가자가 어떤 IBL 액션이 실제 호출됐는지 — 예: 특정 파일을
# 읽었는지, grep을 돌렸는지 — 를 볼 수 없었다. 이 원장은 그 '부재'를 검증 가능하게 노출한다.
_IBL_ACTION_RE = re.compile(r'\[([a-z_]+):([a-z_]+)\]')
_IBL_TARGET_RE = re.compile(
    r'(?:path|file_path|image_path|source|destination|url|site_id|workflow_id|query|pattern)'
    r'\s*:\s*"([^"]+)"'
)


def build_action_ledger(items: List[Union[str, Dict[str, Any]]]) -> str:
    """실제 호출된 액션을 검증용으로 정규화한 원장 문자열.

    execute_ibl 호출은 input.code에서 모든 `[node:action]`과 대상(path/url/query 등)을 추출한다.
    비-IBL 도구(Bash 등)는 이름 + 핵심 인자로 집계한다. 액션별 호출 횟수와 distinct 대상을 모은다.
    legacy str 항목(이름·input 없음)은 원장에 기여하지 못하므로 건너뛴다 (그 경우 빈 문자열 반환).
    """
    if not items:
        return ""
    from collections import OrderedDict
    ledger: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()

    def _slot(key: str) -> Dict[str, Any]:
        return ledger.setdefault(key, {"count": 0, "targets": []})

    def _add_target(slot: Dict[str, Any], t: str):
        if isinstance(t, str) and t:
            tv = t if len(t) <= 90 else "…" + t[-89:]
            if tv not in slot["targets"]:
                slot["targets"].append(tv)

    had_structured = False
    for it in items:
        ent = _normalize_tool_entry(it)
        name = ent["name"]
        if not name:
            continue  # legacy str — 이름 없음, 원장 기여 불가
        had_structured = True
        inp = ent["input"] if isinstance(ent["input"], dict) else {}
        code = inp.get("code")
        if "execute_ibl" in name and isinstance(code, str):
            if not code and (inp.get("describe") is not None or inp.get("read_result") is not None):
                _slot("execute_ibl(메타데이터 조회)")["count"] += 1
                continue
            runtime = ent.get("runtime_calls")
            if inp.get("check") or runtime == []:
                # 검사만 했거나 실행 전에 거절된 호출의 액션은 '실행된 액션'이 아니다
                # (ep4211: 검사 호출까지 세어 table:each ×69 가 됐다).
                _slot("execute_ibl(검사만·실행 전 거절 — 액션 실행 없음)")["count"] += 1
                continue
            if runtime:
                # 실행 증거가 있으면 그것이 원장이다 — 코드 글자가 아니라 실제로 넘어간 인자를 적는다.
                fallback = _IBL_TARGET_RE.findall(code) if not any(c.get("targets") for c in runtime) else []
                for call in runtime:
                    slot = _slot(call["action"])
                    slot["count"] += 1
                    for value in (call.get("targets") or {}).values():
                        _add_target(slot, value)
                    for t in fallback:
                        _add_target(slot, t)
                continue
            acts = _IBL_ACTION_RE.findall(code)
            targets = _IBL_TARGET_RE.findall(code)
            if not acts:
                _slot("execute_ibl(파싱불가)")["count"] += 1
                continue
            for node, action in acts:
                slot = _slot(f"{node}:{action}")
                slot["count"] += 1
                for t in targets:
                    _add_target(slot, t)
        else:
            slot = _slot(name)
            slot["count"] += 1
            for tk in ("file_path", "path", "command", "url", "query"):
                v = inp.get(tk)
                if isinstance(v, str) and v:
                    _add_target(slot, v)
                    break

    if not had_structured:
        return ""

    lines: List[str] = []
    for key, slot in ledger.items():
        tgt = ""
        if slot["targets"]:
            # 앞과 뒤를 함께 보인다 — 마지막 검증 대상이 앞쪽 수집 대상에 밀려 사라지지 않게.
            all_targets = slot["targets"]
            if len(all_targets) > 12:
                shown = all_targets[:6] + [f"…(가운데 {len(all_targets) - 12}개 생략)…"] + all_targets[-6:]
            else:
                shown = all_targets
            tgt = "  → " + " | ".join(shown)
        lines.append(f"- {key} (×{slot['count']}){tgt}")
    return "\n".join(lines)


# ============================================================
# 호출 읽기/쓰기 분류 — 안전지도(ibl_safety) 기반 (의식 감독이 쓴다)
# ============================================================
_IBL_ACTION_RE = re.compile(r'\[(\w+):(\w+)\]')
_SAFETY_MAP_CACHE: dict = {}


def _ibl_safety_map() -> dict:
    """{(node, action): safe} — ibl_safety(returns: 파생, side_effect 오버라이드)에서 렌트."""
    if not _SAFETY_MAP_CACHE:
        try:
            from ibl_safety import load_safety_map
            _SAFETY_MAP_CACHE.update(load_safety_map())
        except Exception:
            pass
    return _SAFETY_MAP_CACHE


_OP_SAFETY_MAP_CACHE: dict = {}


def _ibl_op_safety_map() -> dict:
    """{(node, action, op): safe} — op 축(2026-08-05). 액션 롤업만 보면 `[self:memory]{op:"recall"}` 같은 읽기 op 가
    쓰기 액션 안에 갇혀 반성 턴을 헛돌린다(2026-09-05 실측: 2주 usage 494건에서 '부작용 액션' 사유 58회 중
    memory·script·forage·body·notebook 의 읽기 op 가 다수, 반성 라운드 중앙값 46초). 조종실 검수기와 같은 단일 소스."""
    if not _OP_SAFETY_MAP_CACHE:
        try:
            from ibl_safety import load_op_safety_map
            _OP_SAFETY_MAP_CACHE.update(load_op_safety_map())
        except Exception:
            pass
    return _OP_SAFETY_MAP_CACHE


def _ibl_steps(code: str):
    """Inspect every current call site, including nested expressions."""
    try:
        from ibl_v2_learning import call_sites, call_parameters
        return [(call.data['node'], call.data['action'], call_parameters(call)) for call in call_sites(code)]
    except Exception:
        return None


def _action_safe(node: str, action: str, params: dict, safety: dict, op_safety: dict) -> bool:
    """이 호출이 읽기인가 — **op 축 우선**: 실제 실행될 op 가 op 안전지도에 있으면 그 판정, 없으면 액션 롤업(미등록=쓰기 취급)."""
    if op_safety:
        op = None
        try:
            from ibl_access import load_nodes_raw
            from ibl_ops import resolve_op
            ad = ((load_nodes_raw() or {}).get("nodes", {}).get(node, {}).get("actions", {}).get(action)) or {}
            op = resolve_op(ad, params or {})
        except Exception:
            op = None
        if op is not None and (node, action, op) in op_safety:
            return bool(op_safety[(node, action, op)])
    return bool(safety.get((node, action), False))


# 셸(run_command) 읽기 전용 인식 — 보수적 화이트리스트. 여기 없는 동사·리다이렉트·-i·-delete·xargs 는
# "분류 불가"(읽기가 아님)로 두어 복잡도 규칙이 잡게 한다. 누락의 방향은 항상 "반성 한 번 더"(안전).
_SHELL_READ_VERBS = {
    "ls", "cat", "head", "tail", "grep", "egrep", "fgrep", "rg", "find", "wc", "awk", "echo", "printf",
    "pwd", "which", "stat", "file", "du", "df", "ps", "whoami", "date", "uname", "sort", "uniq", "cut",
    "tr", "jq", "tree", "true", "cd", "type", "env", "printenv", "basename", "dirname", "realpath",
    "md5", "shasum", "diff", "cmp", "column", "nl", "od", "xxd", "strings", "sqlite3",
}
_GIT_READ_SUBCMDS = {"status", "log", "diff", "show", "branch", "rev-parse", "ls-files", "remote",
                     "describe", "blame", "shortlog", "tag", "config", "reflog", "cat-file", "grep",
                     "rev-list", "name-rev", "check-ignore", "count-objects", "ls-tree", "whatchanged"}
_SHELL_SPLIT_RE = re.compile(r'\|\||&&|;|\|')
_SHELL_NOT_READ_RE = re.compile(r'(^|[^>])>(?!&2)|\bxargs\b|\s-i\b|\s-delete\b|\s-exec\b|\s-ok\b|`|\$\(')


def shell_command_is_read_only(command: str) -> bool:
    """셸 명령이 *알려진 읽기 동사만으로* 이뤄졌는가. 불확실하면 False(분류 불가).

    파이프 각 단계·&&/;/|| 각 구간의 첫 동사(환경변수 대입 건너뜀)가 읽기 동사여야 한다.
    git 은 읽기 하위명령만. 리다이렉트(>)·xargs·sed/find 의 -i/-delete/-exec·명령 치환은 False.
    sqlite3 는 SELECT/.schema/.tables 류만 읽기 — 안에 insert/update/delete/drop/create 가 있으면 False."""
    cmd = (command or "").strip()
    if not cmd:
        return False
    if _SHELL_NOT_READ_RE.search(cmd):
        return False
    for seg in _SHELL_SPLIT_RE.split(cmd):
        toks = seg.strip().split()
        while toks and re.match(r'^[A-Za-z_][A-Za-z0-9_]*=', toks[0]):
            toks = toks[1:]
        if not toks:
            return False
        verb = toks[0].rsplit("/", 1)[-1]
        if verb == "git":
            sub = next((t for t in toks[1:] if not t.startswith("-")), "")
            if sub not in _GIT_READ_SUBCMDS:
                return False
            continue
        if verb == "sed":
            if "-n" not in toks[1:]:
                return False
            continue
        if verb == "sqlite3":
            low = seg.lower()
            if re.search(r'\b(insert|update|delete|drop|create|alter|replace|vacuum|pragma\s+\w+\s*=)\b', low):
                return False
            continue
        if verb not in _SHELL_READ_VERBS:
            return False
    return True


def _classify_call(tc: dict, safety: dict, op_safety: dict = None):
    """도구 호출 1건 → ("read"|"write"|"unknown", 사유). 실패 판정은 호출자가 먼저 한다.
    IBL 은 op 축으로 판정한다(2026-09-05) — 파싱해 (node, action, params) 를 얻고 실제 op 의 안전을 본다; 파싱 못 하는
    코드는 정규식으로 액션만 뽑아 액션 롤업(보수)으로 떨어진다."""
    if op_safety is None:
        op_safety = _ibl_op_safety_map()
    name = str(tc.get("name", ""))
    base_name = name.rsplit("__", 1)[-1]  # mcp__indiebizos__execute_ibl → execute_ibl
    inp = tc.get("input") if isinstance(tc.get("input"), dict) else {}
    if base_name in _FILE_WRITE_TOOL_NAMES:
        return "write", f"파일 변경 ({base_name})"
    if base_name == "execute_ibl":
        code = str(inp.get("code", ""))
        if not code and (inp.get("describe") is not None or inp.get("read_result") is not None):
            return "read", "IBL 계약·기존 결과 조회"
        actions = _IBL_ACTION_RE.findall(code)
        if not actions:
            return "unknown", f"IBL 액션 없음 ({name})"
        steps = _ibl_steps(code)
        judged = set()
        for node, action, params in (steps or []):
            judged.add((node, action))
            if not _action_safe(node, action, params, safety, op_safety):
                op = (params or {}).get("op")
                return "write", f"부작용 액션 ([{node}:{action}]" + (f'{{op: "{op}"}}' if isinstance(op, str) else "") + ")"
        for node, action in actions:
            if (node, action) in judged:
                continue
            # 파서가 못 편 자리(do 문자열 안 등)는 액션 롤업 — 안전지도에 없거나 safe=False → 부작용 취급 (보수적)
            if not safety.get((node, action), False):
                return "write", f"부작용 액션 ([{node}:{action}])"
        return "read", ""
    if base_name == "run_command":
        cmd = str(inp.get("command", ""))
        if shell_command_is_read_only(cmd):
            return "read", ""
        return "unknown", f"셸 분류 불가 ({cmd[:40]!r})"
    if base_name in _READ_ONLY_TOOL_NAMES:
        return "read", ""
    return "unknown", f"미분류 도구 ({base_name})"


# 읽기만 하는 하네스 도구(파일·검색·스키마 로더) — 궤적 분류용.
_READ_ONLY_TOOL_NAMES = {"Read", "Grep", "Glob", "LS", "ToolSearch", "WebSearch", "WebFetch",
                         "read_file", "search_files", "list_directory", "get_current_time"}


# ============================================================
# 이번 주행의 IBL 호출 경제 (증류·지표용)
# ============================================================
_IBL_HEAD_RE = re.compile(r"\[([a-z_]+):")


def ibl_call_cost(tool_calls: list) -> Dict[str, int]:
    """이번 주행의 IBL 호출 경제 — 손에 있는 tool_calls 만으로 센다(궤적 DB 를 다시 읽지 않는다).

    두 궤적 모양을 다 받는다: 평가/반성용 `{name, input, result, is_error}` 와 증류용
    `{tool_name, input, success}`. 머리는 문자열·주석을 제외한 작성 구문으로 센다.
    fn_calls는 호환 키이며 실행 횟수가 아니다(분기·반복·지연 본문은 실행 원장 소관).
    반환: calls(execute_ibl 호출 수)·single(액션 1개 호출)·failed·typed_chars(code 자수 합).
    """
    calls = single = failed = typed = 0
    retyped = retyped_warns = pointed = fn_calls = 0
    metadata_calls = 0
    other_calls = other_typed = 0          # IBL 밖 도구(셸 등) — 우회 통로도 모델이 친 글자다(2026-09-06 반성 4)
    for tc in tool_calls or []:
        if not isinstance(tc, dict):
            continue
        name = tc.get("tool_name") or tc.get("name") or ""
        if name != "execute_ibl":
            other_calls += 1
            _oi = tc.get("input")
            if isinstance(_oi, dict):
                other_typed += sum(len(v) for v in _oi.values() if isinstance(v, str))
            continue
        inp = tc.get("input")
        code = inp.get("code", "") if isinstance(inp, dict) else ""
        code = code if isinstance(code, str) else str(code or "")
        if not code and isinstance(inp, dict) and (inp.get("describe") is not None or inp.get("read_result") is not None):
            metadata_calls += 1
            continue
        calls += 1
        typed += len(code)
        if isinstance(inp, dict):
            for _f in (inp.get("files") or []):          # files 첨부도 모델이 친 글자다
                typed += len(_f) if isinstance(_f, str) else 0
        from ibl_scanner import source_heads
        heads = source_heads(code)
        if len(heads) <= 1:
            single += 1
        fn_calls += sum(node == "fn" for node, _ in heads)
        ok = tc.get("success") if "success" in tc else (not tc.get("is_error", False))
        if ok is False:
            failed += 1
        # 되받아쓰기·가리킴(2026-09-06 [출력해부]) — 궤적 항목의 수치 메타 또는 결과 봉투에서
        _rc, _pt = tc.get("retyped_chars"), tc.get("pointed")
        if _rc is None or _pt is None:
            _res = tc.get("result")
            if isinstance(_res, str) and ('"retyped"' in _res or '"turn_vars"' in _res):
                try:
                    _o = json.loads(_res)
                    if _rc is None:
                        _rc = ((_o.get("retyped") or {}).get("verbatim_chars")) or 0
                    if _pt is None:
                        _pt = len(((_o.get("turn_vars") or {}).get("injected")) or [])
                except Exception:
                    pass
        if _rc:
            retyped += int(_rc)
            retyped_warns += 1
        pointed += int(_pt or 0)
    return {"calls": calls, "single": single, "failed": failed, "typed_chars": typed,
            "retyped_chars": retyped, "retyped_warns": retyped_warns, "pointed": pointed, "fn_calls": fn_calls,
            "other_calls": other_calls, "other_typed_chars": other_typed, "metadata_calls": metadata_calls}
