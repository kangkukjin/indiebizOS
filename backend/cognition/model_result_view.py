"""모델에는 최종 내용 한 벌과 단계 상태만. 원 계약은 턴 증거로 보존한다."""
import json

from result_read_contract import DEFAULT_LIMIT, MAX_LIMIT, MAX_PATH_DEPTH


def display_policy():
    from ibl_envelope import PREVIEW_DEFAULT
    from ibl_retyping import load_policy_block
    defaults = {**PREVIEW_DEFAULT, "metadata_chars": 3000, "step_rows": 40,
                "step_chars": 1000, "issues_chars": 2000}
    defaults.update(prose_window_divisor=20, prose_chars_max=MAX_LIMIT)
    configured = load_policy_block("envelope_preview", defaults)
    policy = {key: configured[key] if type(configured[key]) is int and configured[key] > 0 else value
              for key, value in defaults.items()}
    # 산문·목록 미리보기는 지금 도구를 부른 모델의 창에 맞춘다 — 창/divisor 를 쓰되 정책값 아래로는
    # 내려가지 않고 read_result 한 쪽(MAX_LIMIT) 위로는 오르지 않는다. CLI 모델의 MCP 경로는 요청이
    # 물려받은 모델 호출 문맥에서 창을 읽는다(2026-12-24). 창을 모르는 호출(앱 표면)은 정책값 그대로다.
    from model_context import active_window_tokens
    window = active_window_tokens()
    if window:
        scaled = window // policy["prose_window_divisor"]
        policy["prose_chars"] = max(policy["prose_chars"], min(scaled, policy["prose_chars_max"], MAX_LIMIT))
    return policy


def evidence_store():
    from supervision_store import current_evidence_store
    return current_evidence_store()


def repeat_observation(result):
    """반복 비교용 실제 반환 값. IBL 봉투의 실행 ID/계측은 업무 관측과 별개다.

    업무 값 내부는 걸러내지 않는다. 타임스탬프의 변화도 보존하되 진척이라고 추론하지 않는다.
    원 증거와 전체 실행 기록은 그대로 보존하며, 이 뷰는 동일 결과 횟수 표시에만 쓴다.
    """
    value = _decode_json(result)
    ref = value.get("result_ref") if isinstance(value, dict) else None
    if isinstance(ref, dict) and ref.get("id"):
        value = _decode_json(evidence_store().read_evidence(ref["id"], 0, None)["text"])
    if not isinstance(value, dict) or value.get("edition") != 2 or value.get("executed") is not True:
        return value
    fields = ("success", "executed", "source_complete", "error", "diagnostic",
              "status", "undecided", "assumed", "confirmed", "not_found", "left_out", "suspended", "waiting", "partial_wire", "run_status", "completion", "component_completion", "component_certificates", "repair")
    observed = {key: value[key] for key in fields if key in value}
    # typed wire는 값의 종류를, value는 생산자의 작업 상태 구조를 보존한다.
    for key in ("value_wire", "value"):
        if key in value:
            observed[key] = value[key]
    return observed


def read_result(request):
    offset, limit = int(request.get("offset", 0)), int(request.get("limit", DEFAULT_LIMIT))
    if offset < 0 or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"offset >= 0, limit 1~{MAX_LIMIT}이 필요합니다")
    if request.get("calls"):
        turns = evidence_store().call_history()
        result = {"turns": turns,
                  "hint": "input.id 를 read_result:{id, path:[\"code\"]}로 읽으면 그때 실행한 프로그램 원문입니다. "
                          "같은 일을 다른 자료로 반복할 때는 통과한 프로그램(is_error 없는 마지막 호출들)을 읽어 "
                          "경로·입력만 바꿔 다시 실행하세요. result.id 는 그 결과이며 $ref 입력으로 이어 쓸 수 있습니다."}
        if offset or len(json.dumps(result, ensure_ascii=False)) > limit:
            # 호출 목록도 기존 문자 페이지 계약을 쓴다. 후속 조회는 변하는 호출
            # 목록 대신 이 스냅샷을 가리키므로 페이지 사이 호출이 늘어도 누락되지 않는다.
            ref = evidence_store().evidence(result)
            return read_result({"id": ref["id"], "offset": offset, "limit": limit})
        return {**result, "_display": {"max_chars": limit}}
    if not request.get("id"):
        raise ValueError("read_result에는 id 또는 calls:true가 필요합니다")
    path = request.get("path")
    stored = None
    if path is None:
        page = evidence_store().read_evidence_across_turns(request.get("id"), offset, limit)
    else:
        if (not isinstance(path, list) or len(path) > MAX_PATH_DEPTH or
                any(type(p) not in (str, int) for p in path)):
            raise ValueError("path는 객체 키·0 이상 배열 인덱스의 배열입니다(최대 16단계)")
        page = evidence_store().read_evidence_across_turns(request.get("id"), 0, None)
        stored = json.loads(page["text"])
        value = (_walk_typed(stored, path, path) if isinstance(stored, dict) and stored.get("edition") == 2
                 else _walk(stored, path))
        # 문자열 값은 원문 글자로 페이지한다 — 미리보기의 total·offset과 같은 좌표(69회차 F69-2).
        text = value if isinstance(value, str) else page_json(value)
        page.update(source_chars=page["chars"], chars=len(text), path=path,
                    offset=offset, text=text[offset:offset + limit])
    all_masked = page.pop("masked_paths", [])
    shown = [p for p in all_masked if _overlaps(p, path or [])]
    if shown:
        page["masked_paths"] = shown[:20]
        page["masked_hint"] = ("이 범위의 ****는 저장 시 비밀 후보로 가린 자리이며 원래 값과 다릅니다(69회차 B69-5). "
                               "원래 값이 필요한 계산은 원천을 읽는 같은 프로그램 안에서 하세요.")
    # 입력 연결은 참조 해석기와 같은 규칙으로 판정한다 — 판본 2 업무 값은 wire 를 읽는다.
    input_blocked = _input_masked(stored, all_masked, path or [])
    partial_problem = _partial_input_problem(stored, path or [])
    page["next_offset"] = offset + len(page["text"]) if offset + len(page["text"]) < page["chars"] else None
    page["next_read"] = ({"id": request.get("id"), "offset": page["next_offset"],
                          "limit": limit, **({"path": path} if path is not None else {})}
                         if page["next_offset"] is not None else None)
    # 끝 페이지와 전체 읽기는 다르다. 현재 응답이 전달한 범위만 표시한다.
    complete = offset == 0 and page["next_offset"] is None
    page["read_scope"] = {"source_ref": request.get("id"), "revision": request.get("id"),
                          "observation": "stored", "unit": "unicode_chars",
                          "path": path if path is not None else [],
                          "start": offset, "end": offset + len(page["text"]),
                          "total_chars": page["chars"], "complete": complete,
                          # text = 선택한 문자열의 원문 글자, json = 선택 값의 JSON, stored = 저장본 그대로
                          "format": "stored" if path is None else "text" if isinstance(value, str) else "json"}
    if complete:
        page["read_hint"] = ("선택 경로 전체(하위 내용 포함)를 전달했습니다. 현재 문맥에 이 본문이 "
                             "남아 있으면 하위 경로를 다시 읽지 말고 사용하세요. 가공은 input_args로 연결하세요.")
    # 조회자가 고른 페이지를 MCP/프로바이더의 액션당 16K 한도로 다시 접지 않는다.
    # 문서와 같은 표시 계약을 사용해 JSON escaping·다음 조회 인자까지 함께 전달한다.
    page["_display"] = {"max_chars": limit}
    # 읽은 페이지를 재작성하지 않고 선택한 전체 값을 다음 프로그램에 연결한다.
    if input_blocked:
        page["input_unavailable"] = _MASKED_INPUT
    elif partial_problem:
        page["input_unavailable"] = partial_problem
    else:
        page["input_args"] = {"입력": {"$ref": request.get("id"), "path": path if path is not None else []}}
    from episode_logger import record_trajectory_event
    record_trajectory_event("context.result_read", {
        "evidence_id": request.get("id"), "offset": offset, "chars": len(page["text"]),
        "selected_path": path is not None, "has_more": page["next_offset"] is not None,
        "path": path if path is not None else [], "complete": complete,
    })
    return page


def page_json(value):
    """read_result 가 구조 값을 넘기는 글자 표기 — 목록은 행마다, 레코드는 필드마다 한 줄.

    들여쓰기 JSON 은 같은 내용을 1.3배로 불렸다(ep4214: 자막 480행 32K자 → 41K자). 줄 단위 페이지는
    지키되 키마다 붙던 들여쓰기·줄바꿈을 없앤다. 글자 수 좌표(_selection_chars)도 이 표기를 쓴다."""
    def one(item):
        return json.dumps(item, ensure_ascii=False, default=str)
    if isinstance(value, (list, tuple)) and value:
        return "[\n" + ",\n".join(one(item) for item in value) + "\n]"
    if isinstance(value, dict) and value:
        return "{\n" + ",\n".join(f"{one(str(key))}: {one(item)}" for key, item in value.items()) + "\n}"
    return one(value)


def _decode_json(value):
    if isinstance(value, str) and value.lstrip().startswith(("{", "[")):
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value


def _walk(value, path):
    """저장 결과 안의 실제 키/인덱스 경로 — read_result 와 inputs 참조가 같은 규칙으로 걷는다."""
    for part in path:
        value = _decode_json(value)
        if isinstance(value, dict) and isinstance(part, str) and part in value:
            value = value[part]
        elif isinstance(value, list) and type(part) is int and 0 <= part < len(value):
            value = value[part]
        else:
            raise ValueError(f"저장된 결과에 경로 {path!r}가 없습니다 (실패: {part!r})")
    return _decode_json(value)


def _overlaps(a, b):
    """두 경로 중 하나가 다른 하나의 접두인가 — 선택이 가린 자리를 품거나 그 안에 있다."""
    n = min(len(a), len(b))
    return list(a[:n]) == list(b[:n])


def _wire(stored, key):
    wire = stored.get(key) if isinstance(stored, dict) else None
    return wire if isinstance(wire, dict) and "data" in wire else None


def _partial_source(stored, selection):
    """Walk only runtime-owned diagnostic edges, never similarly named user data."""
    if not isinstance(stored, dict) or stored.get("edition") != 2:
        return None
    node, prefix = stored.get("diagnostic"), ["diagnostic"]
    while isinstance(node, dict):
        partial_path = prefix + ["partial"]
        if selection[:len(partial_path)] == partial_path:
            owner = stored if len(prefix) == 1 else node
            wire_path = ["partial_wire"] if len(prefix) == 1 else prefix + ["partial_wire"]
            return owner, wire_path, selection[len(partial_path):]
        edge = selection[len(prefix):len(prefix) + 3]
        if selection[:len(prefix)] != prefix or len(edge) != 3 or edge[:2] != ["details", "errors"]:
            break
        details = node.get("details")
        errors = details.get("errors") if isinstance(details, dict) else None
        if not isinstance(errors, dict) or not isinstance(edge[2], str) or edge[2] not in errors:
            break
        node, prefix = errors[edge[2]], prefix + edge
    return None


def _partial_input_problem(stored, selection):
    partial = _partial_source(stored, selection)
    if partial:
        owner, wire_path, _ = partial
        if owner.get("partial_wire_error"):
            return "부분 결과의 손실 없는 값 전송이 지원되지 않습니다. 원 실행의 진단과 프로토콜을 확인하세요."
        if len(wire_path) > 1 and not _wire(owner, "partial_wire"):
            return "이 실패 가지에는 손실 없는 부분 값이 없습니다. 원문 읽기는 가능하며 표시값을 실제 값으로 대체하지 마세요."
    return None


def _value_source(stored, selection):
    """참조가 실제로 읽는 저장본 자리. 판본 2의 업무 값·부분 결과는 손실 없는 wire 위를 걷는다."""
    if isinstance(stored, dict) and stored.get("edition") == 2:
        if selection[:1] == ["value"] and _wire(stored, "value_wire"):
            return ["value_wire"]
        partial = _partial_source(stored, selection)
        if partial and _wire(partial[0], "partial_wire"):
            return partial[1]
    return list(selection)


def _masked_selection(masked, source):
    """선택값 또는 경로 해석에 필요한 구조가 저장 시 가린 자리와 겹치는가."""
    return any(_overlaps(p, source) for p in masked)


def _selected_wire(stored, selection):
    """Map an explicit value path to wire bytes and the headers used to select it.

    A masked sibling must not taint an independent field. Container tags and
    record keys remain dependencies: masking those cannot authorize a selection.
    """
    source = _value_source(stored, selection)
    partial = _partial_source(stored, selection)
    if source == ["value_wire"]:
        tail = selection[1:]
    elif partial and _wire(partial[0], "partial_wire"):
        tail = partial[2]
    else:
        return None
    path = source + ["data"]
    value = _walk_typed(stored, path, selection)
    dependencies = [source + ["protocol"]]
    for part in tail:
        if not isinstance(value, list) or not value:
            raise ValueError(f"저장된 결과에 경로 {selection!r}가 없습니다")
        dependencies.append(path + [0])
        if (value[0] == "result" and len(value) == 4 and type(value[1]) is bool
                and part in ("ok", "value", "error")):
            dependencies.append(path + [1])
            index = {"ok": 1, "value": 2, "error": 3}[part]
            path += [index]
            value = ["scalar", value[index]] if part == "ok" else value[index]
            continue
        if value[0] == "thing" and len(value) == 4 and part in ("kind", "id", "label"):
            path += [{"kind": 1, "id": 2, "label": 3}[part]]
            value = ["scalar", value[path[-1]]]
            continue
        if value[0] == "noun" and len(value) == 4 and isinstance(value[1], dict):
            # 명사값은 봉투 Record 로 읽힌다 — 행은 items, 읽은 때·완전성은 머리, 그 밖의 칸은 덧칸이다.
            dependencies.append(path + [1])
            if part in ("as_of", "source_complete"):
                path += [1, part]
                value = ["scalar", value[1][part]]
                continue
            path += [2 if part == "items" else 3]
            value = value[path[-1]]
            if part == "items":
                continue
        if len(value) != 2:
            raise ValueError(f"저장된 결과에 경로 {selection!r}가 없습니다")
        tag, body = value
        if tag == "list" and isinstance(body, list) and type(part) is int and 0 <= part < len(body):
            path += [1, part]
            value = body[part]
        elif tag == "record" and isinstance(body, list) and isinstance(part, str):
            if any(not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str)
                   for pair in body) or len({pair[0] for pair in body}) != len(body):
                raise ValueError("저장된 레코드 wire가 올바르지 않습니다")
            dependencies.extend(path + [1, i, 0] for i in range(len(body)))
            index = next((i for i, pair in enumerate(body) if pair[0] == part), None)
            if index is None:
                raise ValueError(f"저장된 결과에 경로 {selection!r}가 없습니다")
            path += [1, index, 1]
            value = body[index][1]
        else:
            raise ValueError(f"저장된 결과에 경로 {selection!r}가 없습니다")
    return value, path, dependencies


def _input_masked(stored, masked, selection):
    selected = _selected_wire(stored, selection)
    paths = [selected[1], *selected[2]] if selected else [_value_source(stored, selection)]
    return any(_masked_selection(masked, path) for path in paths)


_MASKED_INPUT = ("저장 사본의 원형 보존을 확인할 수 없거나 비밀 후보로 가린 자리(****)가 이 값에 있습니다. 원래 값은 영속 저장하지 않으므로 "
                 "참조로 넘기면 가려진 문자열이 업무 값이 됩니다. 가리지 않은 필드·행만 path로 선택할 수 있습니다. "
                 "전체가 필요하면 원천을 읽고 가공하는 같은 프로그램을 쓰고, 이전 resume.run_id를 reuse:{run_id:…}로 넘겨 성공한 읽기를 재사용하세요.")


def _walk_typed(value, path, full_path):
    """wire 를 푼 타입 값 위의 경로. 문자열 값을 JSON 으로 다시 해석하지 않는다."""
    for part in path:
        if isinstance(value, dict) and isinstance(part, str) and part in value:
            value = value[part]
        elif isinstance(value, (list, tuple)) and type(part) is int and 0 <= part < len(value):
            value = value[part]
        else:
            raise ValueError(f"저장된 결과에 경로 {full_path!r}가 없습니다 (실패: {part!r})")
    return value


def _is_reference(value):
    return isinstance(value, dict) and isinstance(value.get("$ref"), str) and set(value) <= {"$ref", "path"}


def _resolve_reference(name, value, notes, at, store=None, legacy_fingerprints=False):
    """참조 하나를 업무 값으로 — 최상위·목록·레코드 안이 모두 이 한 규칙을 쓴다."""
    ref_id, path = value["$ref"], value.get("path")
    where = f"inputs.{name}" + "".join(f"[{p!r}]" for p in at)
    if path is not None and (not isinstance(path, list) or len(path) > MAX_PATH_DEPTH
                             or any(type(p) not in (str, int) for p in path)):
        raise ValueError(f"{where}: path는 객체 키·0 이상 배열 인덱스의 배열입니다(최대 {MAX_PATH_DEPTH}단계)")
    try:
        page = (store or evidence_store()).read_evidence_across_turns(ref_id, 0, None)
    except (ValueError, OSError, TypeError) as exc:
        raise ValueError(f"{where}: 저장된 결과 {ref_id!r}를 읽을 수 없습니다: {exc}") from exc
    stored = _decode_json(page["text"])
    v2 = isinstance(stored, dict) and stored.get("edition") == 2
    if path is None:
        if v2 and (_wire(stored, "value_wire") or (stored.get("success") is True and "value" in stored)):
            selection = ["value"]
        elif v2:
            # 실패 봉투 자체는 업무 값이 아니다(69회차 B69-4). 명시 경로는 그대로 허용한다.
            raise ValueError(f"{where}: 참조한 실행은 실패해 업무 값이 없습니다(success=false). 성공한 가지는 "
                             "result_ref.partial_reads[].input_args로, 진단이 필요하면 path를 [\"diagnostic\"]로 명시하세요.")
        else:
            selection = []
    else:
        selection = list(path)
    source = _value_source(stored, selection)
    if _input_masked(stored, page.get("masked_paths", []), selection):
        raise ValueError(f"{where}: {_MASKED_INPUT}")
    partial_problem = _partial_input_problem(stored, selection)
    if partial_problem:
        raise ValueError(f"{where}: {partial_problem}")
    selected_wire = _selected_wire(stored, selection)
    if selected_wire:
        from ibl_v2_ir import unpack
        resolved = unpack(selected_wire[0])
    else:
        resolved = _walk(stored, selection)
    notes.append({"name": name, **({"at": at} if at else {}), "id": ref_id,
                  "path": source if path is None and source == ["value_wire"] else selection,
                  "evidence": input_ref_evidence(
                      stored, certified_id=(page.get("id") if not legacy_fingerprints
                                            and page.get("integrity") == "verified" else None)),
                  # 앞 턴이 저장한 값이면 그 턴을 밝힌다 — 그때 조회한 값이지 지금 원천의 상태가 아니다.
                  **({"from_turn": page["from_turn"]} if page.get("from_turn") else {}),
                  "chars": len(json.dumps(resolved, ensure_ascii=False, default=str))})
    return resolved


def _resolve_nested(name, value, notes, at, store=None, legacy_fingerprints=False):
    """목록·레코드 안의 참조도 같은 규칙으로 푼다(69회차 B69-2). 참조 모양($ref·path만)이 아닌 $ref 객체는 데이터다."""
    if _is_reference(value):
        return _resolve_reference(name, value, notes, at, store, legacy_fingerprints)
    if isinstance(value, dict):
        return {k: _resolve_nested(name, v, notes, at + [k], store, legacy_fingerprints)
                for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_nested(name, v, notes, at + [i], store, legacy_fingerprints)
                for i, v in enumerate(value)]
    return value


def resolve_input_refs(inputs, *, store=None, legacy_fingerprints=False):
    """inputs 값 자리의 참조를 저장 결과의 실제 값으로 푼다 — 앞 실행의 결과를 *복사 없이* 다음 프로그램에 넘기는 통로.

    형태: {"$ref": result_ref.id, "path": [키·인덱스…]}. 이름의 값 자리뿐 아니라 그 안의 목록·레코드 원소에도 쓴다.
    판본 2 봉투의 업무 값(path 생략 또는 ["value", …])과 부분 결과(["diagnostic","partial", …])는 손실 없는 wire 를 풀어
    걷는다 — 저장 사본의 공개 투영은 표시용이다(69회차 B69-1). 실패 봉투의 기본 참조와 저장 시 가린 자리는 거절한다.
    실행 값이 아닌 저장 자료는 명시 경로 또는 저장 본문 전체. 전송 절단 봉투의 스필 참조({"ref": {"path"…}, "_spilled": true})도 푼다.
    값은 여전히 *명시 입력*이다 — 이전 턴 변수의 자동 주입이 아니라 모델이 이름·출처를 적은 것만 들어온다(2026-09-26).
    실패는 ValueError 로 — 호출자가 실행 전 거절 봉투로 돌려준다.
    legacy_fingerprints는 개정 전 실행 증거를 학습에서 대조할 때만 쓴다."""
    if not isinstance(inputs, dict):
        return inputs, []
    if "$ref" in inputs:
        example = {"inputs": {"입력": {k: inputs[k] for k in ("$ref", "path") if k in inputs}},
                   "code": "return $입력"}
        raise ValueError("$ref는 inputs 자체가 아니라 이름의 값 자리에 둡니다. "
                         "입력 이름은 코드에서 사용하는 변수에 맞추세요: " + json.dumps(example, ensure_ascii=False))
    from common.spill import is_ref, resolve_ref
    out, notes = {}, []
    for name, value in inputs.items():
        if isinstance(value, dict) and "$ref" in value:
            if set(value) - {"$ref", "path"}:
                raise ValueError(f"inputs.{name}: $ref 참조에는 path만 함께 씁니다")
            out[name] = _resolve_reference(name, value, notes, [], store, legacy_fingerprints)
        elif is_ref(value):
            resolved, err = resolve_ref(value)
            if err:
                raise ValueError(f"inputs.{name}: {err}")
            out[name] = resolved
            notes.append({"name": name, "ref": value["ref"].get("path"),
                          "evidence": input_ref_evidence(resolved),
                          "chars": len(json.dumps(resolved, ensure_ascii=False, default=str))})
        else:
            out[name] = _resolve_nested(name, value, notes, [], store, legacy_fingerprints)
    if notes:
        try:
            from episode_logger import record_trajectory_event
            record_trajectory_event("context.input_ref_resolved", {
                "inputs": sorted({n["name"] for n in notes}), "chars": sum(n["chars"] for n in notes)})
        except Exception:
            pass
    return out, notes


def input_evidence_by_name(notes):
    """실행기에 넘길 이름별 입력 근거. 한 이름 안의 여러 참조(목록·레코드 원소)는 불완전 여부를 합친다."""
    grouped = {}
    for note in notes:
        grouped.setdefault(note["name"], []).append(note)
    out = {}
    for name, group in grouped.items():
        if len(group) == 1 and not group[0].get("at"):
            out[name] = group[0]
        else:
            out[name] = {"name": name, "refs": group, "evidence": {
                "incomplete": any((n.get("evidence") or {}).get("incomplete") is True for n in group)}}
    return out


def input_ref_evidence(stored, *, certified_id=None):
    """Preserve source status at the reference boundary, never infer it from business values."""
    from ibl_v2_ir import digest
    # TurnStore has already hashed and verified the full immutable record,
    # including its masking facts. Repacking the entire trace here repeats that
    # work (L19-2: 93% of reference resolution). Keep certification and source
    # status intact; only reuse the certified content identity.
    if certified_id is not None:
        out = {"fingerprint": digest({"certified_evidence": certified_id}),
               "fingerprint_scheme": "certified-evidence/1"}
    else:
        out = {"fingerprint": digest(stored)}
    if not isinstance(stored, dict):
        return out
    if stored.get("edition") == 2:
        # Only the execution envelope owns these fields. A selected value's
        # `error` or `source_complete` key is ordinary data.
        out["incomplete"] = stored.get("source_complete") is False
        out["execution_success"] = stored.get("success")
        if stored.get("assumed"):
            out["assumed"] = stored["assumed"]      # 가정한 답은 다음 실행에서도 가정이다
        if isinstance(stored.get('completion'), dict):
            out['completion'] = stored['completion']
        if isinstance(stored.get('component_certificates'), dict):
            out['component_certificates'] = stored['component_certificates']
        out["run_id"] = (stored.get("resume") or {}).get("run_id")
    else:
        from ibl_honesty import completion_evidence, truncation_evidence
        incomplete = completion_evidence(stored)
        truncation = truncation_evidence(stored)
        out["incomplete"] = bool(incomplete or any(
            t.get("scope") != "selection" for t in truncation.get("truncations", [])))
    return out


def _selection_chars(item, *, typed=False):
    """read_result 가 그 경로에서 돌려줄 글자 수 — 문자열은 원문 글자, 구조는 JSON 페이지(F69-2와 같은 좌표)."""
    item = item if typed else _decode_json(item)
    return len(item) if isinstance(item, str) else len(page_json(item))


def _failed_partial_references(ref, result):
    """Bounded references to partial data inside failed parallel branches.

    These are not successful branches. Keep their failure and original envelope
    reachable even when the useful row list is selected for the default read.
    """
    pending = [(result.get("diagnostic"), ["diagnostic"], [])]
    reads, found, visited, limited = [], 0, 0, False
    while pending and visited < 64:
        fault, prefix, branches = pending.pop(0)
        visited += 1
        if not isinstance(fault, dict):
            continue
        details = fault.get("details")
        errors = details.get("errors") if isinstance(details, dict) else None
        if isinstance(errors, dict):
            for index, child in errors.items():
                if not isinstance(index, str) or not index.isascii() or not index.isdecimal():
                    continue
                if len(index) > 10 or str(int(index)) != index:
                    continue
                child_path = prefix + ["details", "errors", index]
                if len(child_path) + 2 > MAX_PATH_DEPTH or visited + len(pending) >= 64:
                    limited = True
                    continue
                pending.append((child, child_path, branches + [int(index)]))
        # Root partial success mappings already have partial_reads. This list
        # specifically exposes data hidden in the failed branches' diagnostics.
        if not branches or fault.get("has_partial") is not True:
            continue
        found += 1
        if len(reads) == 6:
            continue
        path = prefix + ["partial"]
        value = fault.get("partial")
        if isinstance(value, dict) and isinstance(value.get("items"), list):
            path += ["items"]
        def request(at):
            return {"id": ref["id"], "path": at, "offset": 0, "limit": DEFAULT_LIMIT}
        entry = {"branch_path": branches, "source_complete": False,
                 "code": fault.get("code"), "kind": fault.get("kind"),
                 "read_args": request(path), "diagnostic_read_args": request(prefix),
                 "partial_read_args": request(prefix + ["partial"])}
        problem = _partial_input_problem(result, path)
        if problem:
            entry["input_unavailable"] = problem
        elif _input_masked(result, ref.get("masked_paths") or [], path):
            entry["input_unavailable"] = _MASKED_INPUT
        else:
            entry["input_args"] = {"입력": {"$ref": ref["id"], "path": path}}
        reads.append(entry)
    if not reads and not limited:
        return {}
    return {"failed_partial_reads": reads, "failed_partial_reads_omitted": found - len(reads),
            "failed_partial_scan_incomplete": limited or bool(pending),
            "failed_partial_hint": "실패 가지에서 회수한 불완전 자료입니다. 오류 행·누락을 확인하고 필요한 부분만 읽거나 가공하세요. 진단 전문은 diagnostic_read_args로 조회합니다."}


def _read_reference(ref, result):
    """표시 사본이 아닌 원 봉투에서 조회 가능한 큰 필드를 찾는다(최대 6개)."""
    typed_value = result.get("edition") == 2 and "value" in result
    prefix = ["value"] if typed_value else []
    # Failure recovery opens the diagnostic, never megabytes of provenance by default.
    if not prefix and result.get('edition') == 2:
        prefix = next(([k] for k in ('diagnostic', 'issues', 'error') if result.get(k)), [])
    native = result.get('edition') == 2
    value = result[prefix[0]] if prefix else result
    value = value if native else _decode_json(value)
    paths = []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (str, list, dict)):
                chars = _selection_chars(item, typed=native)
                if chars >= 400:
                    paths.append({"path": prefix + [key], "chars": chars})
        paths.sort(key=lambda entry: entry["chars"], reverse=True)
    elif isinstance(value, list):
        # 병렬 조회/each 결과에도 실제 본문 경로를 제공한다. 전체 묶음을 읽거나
        # 표시 사본의 잘린 문자열 길이로 원문의 offset을 추측할 필요가 없다.
        for index, item in enumerate(value):
            item = item if native else _decode_json(item)
            candidates = []
            fields = item.items() if isinstance(item, dict) else [(None, item)]
            for key, field in fields:
                if isinstance(field, (str, list, dict)):
                    chars = _selection_chars(field, typed=native)
                    if chars >= 400:
                        candidates.append({"path": prefix + [index] + ([] if key is None else [key]),
                                           "chars": chars})
            candidates.sort(key=lambda entry: entry["chars"], reverse=True)
            if candidates:
                paths.append(candidates[0])
            if len(paths) == 6:
                break
    paths = paths[:6]
    read_path = (prefix if result.get('edition') == 2 or isinstance(value, list)
                 else paths[0]["path"] if paths else prefix)
    # Only the explicit stored-function envelope declares items as its final
    # return. Ordinary records retain their whole-value default and semantics.
    function_items = (isinstance(value, dict) and value.get("_fn_result") is True
                      and isinstance(value.get("items"), list))
    if function_items:
        read_path = prefix + ["items"]
    out = {
        **{k: ref[k] for k in ("id", "chars")},
        "max_limit": MAX_LIMIT,
        "paths": paths,
        "read_args": {"id": ref["id"], "offset": 0, "limit": DEFAULT_LIMIT,
                      "path": read_path},
        "read": 'execute_ibl(code="", read_result=result_ref.read_args); 일부만 필요하면 paths에서 path를 선택. 다음 페이지는 next_read 그대로. read_scope.complete=true인 본문이 문맥에 있으면 재독하지 마세요. 원래 code를 재실행하지 마세요',
    }
    if function_items:
        out["read_hint"] = ("read_args는 함수의 최종 items 본문을 직접 엽니다. "
                            "execution_ref는 중간 실행 진단용입니다. "
                            "계산용 input_args는 전체 반환 값을 유지합니다.")
    masked = ref.get("masked_paths") or []
    if typed_value and _input_masked(result, masked, ["value"]):
        out["input_unavailable"] = _MASKED_INPUT
        for entry in paths:
            if not _input_masked(result, masked, entry["path"]):
                entry["input_args"] = {"입력": {"$ref": ref["id"], "path": entry["path"]}}
    elif typed_value:
        # path 를 늘 적는다 — 풀이는 생략과 같지만(둘 다 손실 없는 wire 를 걷는다) 접수증의 모양이
        # "$입력 = 이 봉투의 value" 임을 보여 준다. 생략하던 때에는 모델이 봉투를 보고 $입력.value 를 붙였다
        # (2026-11-30 예행 6914~6916 세 번 모두. 같은 뜻의 문장은 접수증과 도구 설명 양쪽에 있어도 듣지 않았다).
        out["input_args"] = {"입력": {"$ref": ref["id"], "path": ["value"]}}
        out["input_hint"] = "다음 execute_ibl의 inputs에 input_args를 넣으면 $입력은 이미 업무 값입니다. 이름 변경·path 선택 가능. 가공은 참조로 하고 판단에 필요한 경로만 read_result로 읽으세요."
    diagnostic = result.get("diagnostic") or {}
    if result.get("edition") == 2 and isinstance(diagnostic, dict):
        out.update(_failed_partial_references(ref, result))
        partial = diagnostic.get("partial")
        details = diagnostic.get("details") or {}
        indices = details.get("successful_indices") if isinstance(details, dict) else None
        # 원래 가지 번호와 압축된 partial 위치는 다르다. 확인된 대응만 제공한다.
        if (isinstance(partial, list) and isinstance(indices, list)
                and len(indices) == len(partial)
                and all(type(i) is int and i >= 0 for i in indices)
                and len(set(indices)) == len(indices)):
            reads = []
            for position, (branch, value) in enumerate(zip(indices[:6], partial[:6])):
                path = ["diagnostic", "partial", position]
                read = {"id": ref["id"], "path": path, "offset": 0, "limit": DEFAULT_LIMIT}
                entry = {"branch_index": branch, "partial_index": position, "read_args": read,
                         "input_args": {"입력": {"$ref": ref["id"], "path": path}}}
                if result.get("partial_wire_error"):
                    entry.pop("input_args")
                    entry["input_unavailable"] = "원 실행의 partial_wire_error를 확인하세요. 표시 값을 실제 값으로 대체하지 마세요."
                elif _input_masked(result, masked, path):
                    entry.pop("input_args")
                    entry["input_unavailable"] = _MASKED_INPUT
                if isinstance(value, dict) and isinstance(value.get("text"), str):
                    entry["text_read_args"] = {**read, "path": path + ["text"]}
                reads.append(entry)
            out["partial_reads"] = reads
            out["partial_reads_omitted"] = len(partial) - len(reads)
            out["partial_mapping_read_args"] = {
                "id": ref["id"], "path": ["diagnostic", "details"],
                "offset": 0, "limit": DEFAULT_LIMIT}
    return out


def _compact_currency(value, metadata_chars):
    """items와 함께 온 큰 보조 원자료는 표시 사본에서만 참조로 접는다."""
    from ibl_honesty import HONESTY_KEYS
    if not isinstance(value, dict) or not isinstance(value.get("items"), list):
        return value
    out = dict(value)
    preserve = set(HONESTY_KEYS) | {"items", "rows", "text", "content", "_preview", "_display",
                                  "error", "warning", "reason", "traceback"}
    omitted = {}
    for key, item in value.items():
        if key in preserve or not isinstance(item, (dict, list, str)):
            continue
        size = len(json.dumps(item, ensure_ascii=False, default=str))
        if size > metadata_chars:
            omitted[key] = {"chars": size, "type": type(item).__name__}
            if isinstance(item, list):
                omitted[key]["count"] = len(item)
            out.pop(key)
    if omitted:
        out["_model_omitted"] = omitted
    return out


def _project_currency(value, metadata_chars, depth=0):
    """모델 사본에서만 병렬 봉투 직렬화를 풀고 동일 필드를 한 벌로 보인다."""
    if depth > 8:
        return value
    if isinstance(value, list):
        decoded = [_decode_json(v) for v in value]
        # 일반 텍스트 행을 임의로 JSON으로 해석하지 않는다. 통화 봉투 묶음만 푼다.
        if decoded and all(isinstance(v, (dict, list)) for v in decoded):
            return [_project_currency(v, metadata_chars, depth + 1) for v in decoded]
        return value
    if not isinstance(value, dict):
        return value
    out = dict(value)
    items = value.get("items")
    data = value.get("data")
    if isinstance(items, list) and len(items) == 1 and isinstance(items[0], dict) and isinstance(data, dict):
        from ibl_honesty import HONESTY_KEYS
        from common.value_semantics import structural_equal
        protected = set(HONESTY_KEYS) | {"source", "warning", "error", "traceback"}
        shared = [k for k, v in data.items() if k in items[0] and k not in protected and
                  structural_equal(v, items[0][k], lambda a, b: type(a) is type(b) and a == b)]
        if shared:
            candidate = {**out, "data": {k: v for k, v in data.items() if k not in shared},
                         "_model_shared": {"data": {"same_as": "items[0]", "fields": shared}}}
            if len(json.dumps(candidate, ensure_ascii=False)) < len(json.dumps(out, ensure_ascii=False)):
                out = candidate
    return _compact_currency(out, metadata_chars)


def _bound(value, cap=1000):
    raw = json.dumps(value, ensure_ascii=False)
    if len(raw) <= cap:
        return value
    # step/type/error와 정직 표지의 키·스칼라를 문자열 excerpt 속에 묻지 않는다.
    # 구조 비용은 전송 경계가 다루며 여기서는 진단 문자열만 표시 사본에서 접는다.
    def clip(item):
        if isinstance(item, str) and len(item) > cap:
            return item[:cap] + f"…(전체 {len(item)}자, result_ref 참조)"
        if isinstance(item, list):
            return [clip(v) for v in item]
        if isinstance(item, dict):
            return {k: clip(v) for k, v in item.items()}
        return item
    return clip(value)


def retained_value_reference(value, *, complete=True, origin=None, assumed=()):
    """Reuse the existing typed, secret-masked evidence channel for repair values."""
    from ibl_v2_ir import pack, projection
    from common.foreign_ref import wire_protocol
    stored = {"edition": 2, "success": True, "source_complete": complete,
              "value": projection(value),
              "value_wire": {"protocol": wire_protocol(value), "data": pack(value)},
              **({"assumed": sorted(assumed)} if assumed else {})}
    if origin:
        stored["origin"] = origin
    ref = evidence_store().evidence(json.dumps(stored, ensure_ascii=False))
    return _read_reference(ref, stored)


def retain_failed_inputs(result, inputs, notes=()):
    """A rejected program can change code without retyping its large arguments."""
    if (not isinstance(result, dict) or result.get("success") is True
            or result.get("ok") is True or not isinstance(inputs, dict) or not inputs):
        return
    args, unavailable = {}, {}
    for name, value in inputs.items():
        if not isinstance(name, str) or not name.isidentifier() or name in {"it", "i", "error"}:
            continue
        origins = [n for n in notes if n.get("name") == name]
        from ibl_v2_ir import Fault
        try:
            ref = retained_value_reference(value, complete=not any(
                n.get("evidence", {}).get("incomplete") for n in origins), origin=origins,
                assumed={a for n in origins for a in n.get("evidence", {}).get("assumed", ())})
        except Fault:
            unavailable[name] = "입력값의 손실 없는 전송을 지원하지 않습니다. 원래 입력 오류를 먼저 수정하세요."
            continue
        if ref.get("input_args"):
            args[name] = ref["input_args"]["입력"]
        else:
            unavailable[name] = ref.get("input_unavailable", "원형 보존 미확인")
    result["request_inputs"] = {"input_args": args, "unavailable": unavailable,
        "hint": "수정 호출의 inputs로 input_args를 사용하세요. unavailable 이름은 원천에서 다시 공급해야 합니다. 입력 참조는 도구 재실행을 막지 않으므로 이전 실행은 continuation도 확인하세요."}


def completed_call_references(result, fatal=None):
    """Bound the display, not access to completed values and resolved failure inputs.

    fatal(dict)을 주면 끝난 호출 수와, 실행을 멈춘 호출(마지막 실패 기록)의 영수증·참조를 채운다 —
    앞머리 안내(recovery_lead)가 같은 참조를 다시 만들지 않게 한다."""
    from ibl_v2_ir import unpack
    completed = [r for r in result.get("recordings", []) if "value" in r and "error" not in r]
    events = {event['id']: event for event in result.get('evidence', [])}

    def incomplete(receipt, arguments=False):
        if arguments and 'argument_incomplete' in receipt:
            return bool(receipt['argument_incomplete'])
        pending = (list(receipt.get('argument_evidence', [])) if arguments else
                   [event['id'] for event in events.values()
                    if event.get('kind') == 'invoke' and event.get('request_hash') == receipt.get('request_hash')])
        seen = set()
        while pending:
            eid = pending.pop()
            if eid in seen:
                continue
            seen.add(eid)
            event = events.get(eid, {})
            if event.get('incomplete') or arguments and not event:
                return True
            pending.extend(event.get('parents', []))
        return not arguments and bool((receipt.get('evidence') or {}).get('incomplete'))

    def entry(index, receipt, arguments=False):
        evidence = receipt.get("evidence") or {}
        complete = not incomplete(receipt, arguments)
        ref = retained_value_reference(unpack(receipt['arguments' if arguments else 'value']),
            complete=complete,
            origin={"run_id": (result.get("resume") or {}).get("run_id"),
                    "request_hash": receipt.get("request_hash"), "evidence": evidence,
                    'kind': 'resolved_arguments' if arguments else 'completed_value'})
        return {"index": index, "action": receipt.get("action"), "source_complete": complete,
                **{k: ref[k] for k in ("read_args", "input_args", "input_unavailable") if k in ref}}

    entries = [entry(i, r) for i, r in enumerate(completed)]
    failed_receipts = [(i, r) for i, r in enumerate(result.get('recordings', []))
                       if 'error' in r and 'arguments' in r]
    failed = [entry(i, r, True) for i, r in failed_receipts]
    if fatal is not None:
        fatal['completed'] = len(entries)
        if failed:
            fatal.update(entry=failed[-1], receipt=failed_receipts[-1][1])
    out = {'completed_calls': entries[:6], 'completed_calls_omitted': max(0, len(entries) - 6),
           'failed_calls': failed[:6], 'failed_calls_omitted': max(0, len(failed) - 6)}
    if len(entries) > 6 or len(failed) > 6:
        index = evidence_store().evidence({'completed_calls': entries, 'failed_calls': failed})
        out['calls_read_args'] = {'id': index['id'], 'offset': 0, 'limit': DEFAULT_LIMIT}
    if failed:
        out['failed_calls_hint'] = ('실패 호출에 전달된 해석 완료 인자입니다. input_args로 회수한 $입력은 '
                                    '도구 인자 Record입니다. 실패 원인을 수정하고 필요한 호출만 새로 실행하세요. '
                                    '참조 회수는 재시도 승인이나 외부 효과의 취소를 뜻하지 않습니다.')
    return out if entries or failed else {}


#: 실패한 호출의 인자가 이보다 작으면 앞 단계의 값이 실린 것으로 보지 않는다(_read_reference 의 '큰 필드' 문턱과 같다).
_RECOVER_MIN_CHARS = 400


def _shape(value):
    """보존된 값의 필드가 무엇인지 — 값은 싣지 않고 종류와 크기만."""
    if value is None:
        return "Null"
    if isinstance(value, bool):
        return "Bool"
    if isinstance(value, (int, float)):
        return "Number"
    if isinstance(value, str):
        return f"Text({len(value):,}자)"
    if isinstance(value, list):
        return f"List({len(value)})"
    if isinstance(value, dict):
        return f"Record({len(value)})"
    return type(value).__name__


def recovery_lead(result, ref, fatal):
    """끝 단계가 실패한 실행의 봉투 앞머리 — 앞에서 받은 값이 남아 있다는 사실과 이어 쓰는 법.

    되읽는 수단(실패한 호출의 인자, 부분 결과, 끝난 호출의 값)은 result_ref 에 이미 있다. 그런데 봉투의
    끝에 있고 그 안에 무엇이 들었는지 말하지 않아, 실행자는 실패를 고친 뒤 앞 단계의 조회를 처음부터 다시
    돌렸다(에피소드 6756 쓰기 거절 36회, 6765 flatten 84회·links_limit 18회). 브라우저 조회는 navigate 가
    자원 미상 쓰기라 reuse 로도 되살지 않는다. 호스트 CLI 는 1만 자를 넘는 오류 결과의 가운데를 잘라
    앞뒤 5천 자만 남기므로 이 안내는 error 바로 뒤에 둔다. 값은 싣지 않고 참조와 필드 모양만 싣는다."""
    completed = (fatal or {}).get('completed', 0)
    if not completed:
        return None  # 앞에서 끝난 호출이 없으면 되살릴 것이 없다.
    from ibl_v2_ir import projection, unpack
    lead = {}
    entry, receipt = (fatal or {}).get('entry'), (fatal or {}).get('receipt')
    if entry and entry.get('input_args') and receipt is not None:
        args = projection(unpack(receipt['arguments']))
        if isinstance(args, dict) and args:
            sizes = {k: len(json.dumps(v, ensure_ascii=False, default=str)) for k, v in args.items()}
            if sum(sizes.values()) >= _RECOVER_MIN_CHARS:
                field = max(sizes, key=sizes.get)
                lead['failed_call'] = {
                    'action': entry.get('action'), 'inputs': entry['input_args'],
                    'fields': {k: _shape(args[k]) for k in list(args)[:8]},
                    'use': (f"실패한 호출이 받은 값 전체입니다. 다음 execute_ibl 에 이 inputs 를 그대로 넣고, 코드는 "
                            f"$입력.{field} 에서 시작해 실패한 단계부터만 고쳐 쓰세요. 그 앞의 조회 문장은 넣지 않습니다.")}
                if entry.get('source_complete') is False:
                    lead['failed_call']['source_complete'] = False
    diagnostic = result.get('diagnostic')
    partial = diagnostic.get('partial') if isinstance(diagnostic, dict) and diagnostic.get('has_partial') else None
    path = ['diagnostic', 'partial']
    if (isinstance(partial, (list, dict)) and partial and not _partial_input_problem(result, path)
            and not _input_masked(result, ref.get('masked_paths') or [], path)):
        lead['partial'] = {
            **({'rows': len(partial)} if isinstance(partial, list) else {}),
            'inputs': {'입력': {'$ref': ref['id'], 'path': path}},
            'use': ('실패 전까지 끝난 부분입니다. 다음 execute_ibl 에 이 inputs 를 그대로 넣으면 코드의 $입력 이 그 값입니다. '
                    '남은 대상만 새로 조회해 합치세요.')}
    if not lead and completed < 3:
        return None
    # 다시 돌리면 무엇을 다시 하게 되는지 — 건수·종류·걸린 시간. 실행자는 값이 남아 있다는 말만으로는
    # 고친 문장을 처음부터 다시 돌렸다(예행 5턴 중 3턴이 보존값을 읽고도 재조회).
    kinds = {}
    for record in result.get('recordings') or []:
        if 'value' in record and 'error' not in record and record.get('action'):
            kinds[record['action']] = kinds.get(record['action'], 0) + 1
    top = sorted(kinds.items(), key=lambda kv: -kv[1])[:3]
    detail = ', '.join(f'{name} {count}건' for name, count in top)
    usage = result.get('usage') if isinstance(result.get('usage'), dict) else {}
    elapsed = usage.get('elapsed_ms')
    if type(elapsed) in (int, float) and elapsed >= 1000:
        detail += f'{", " if detail else ""}{round(elapsed / 1000)}초'
    note = (f'앞에서 끝난 호출 {completed}건{f"({detail})" if detail else ""}의 값은 보존돼 있습니다. '
            '고친 문장을 처음부터 다시 실행하면 이 호출을 전부 다시 합니다.')
    continuation = result.get('continuation') if isinstance(result.get('continuation'), dict) else {}
    reusable = continuation.get('read_calls')
    if type(reusable) is int and reusable < completed:
        note += (f' reuse 로는 그중 {reusable}건만 되살아납니다.' if reusable else ' reuse 로는 되살아나지 않습니다.')
    if lead:
        note += ' 다시 실행하지 말고 아래 값에서 이어 쓰세요.'
    else:
        note += (' 다시 실행하기 전에 result_ref.completed_calls 의 input_args 로 필요한 값을 이어 쓰세요'
                 '(전체 목록은 result_ref.calls_read_args).')
    return {'note': note, **lead}


def _after_error(out, key, value):
    """표시 사본에서 error 바로 뒤에 한 항목을 끼운다(없으면 맨 앞)."""
    placed, done = {}, False
    for name, item in out.items():
        placed[name] = item
        if name == 'error' and not done:
            placed[key], done = value, True
    return placed if done else {key: value, **out}


#: 예산의 이 비율 이상을 쓴 실행에만 비싼 줄을 모델 사본에 싣는다.
_USAGE_DETAIL_SHARE = 0.2
#: 이보다 오래 걸린 실행에는 도구 시간이 든 줄을 싣는다 — 걸음 수는 도구 호출의 시간을 세지 않는다.
_USAGE_SLOW_MS = 10_000


def model_usage(usage):
    """모델 사본의 비용 표시 — 합계는 늘, 비싼 줄은 예산을 눈에 띄게 쓴 실행에만.

    노드별 걸음 수 목록이 업무 값보다 컸다(ep4213 실행 20회: 값 30%·usage 31%, 쓰기 한 번의 150자 결과에 1.2K자).
    전문은 저장본에 그대로 있고 read_result path ["usage"] 로 읽는다."""
    if not isinstance(usage, dict):
        return usage
    out = {k: usage[k] for k in ("steps", "rows", "elapsed_ms", "model") if k in usage}
    limits = usage.get("limits") if isinstance(usage.get("limits"), dict) else {}
    heavy = any(type(limits.get(k)) is int and limits[k] > 0 and type(usage.get(k)) is int
                and usage[k] >= limits[k] * _USAGE_DETAIL_SHARE for k in ("steps", "rows"))
    if heavy:
        lines = [row for row in usage.get("steps_by_line") or [] if isinstance(row, dict)][:3]
        sources = {row.get("source_hash") for row in lines}
        out["limits"] = limits
        out["steps_by_line"] = [{k: v for k, v in row.items() if k != "source_hash" or len(sources) > 1}
                                for row in lines]
        out["detail"] = 'read_result path ["usage"]'
    if type(usage.get("elapsed_ms")) is int and usage["elapsed_ms"] >= _USAGE_SLOW_MS:
        slow = [row for row in usage.get("tool_ms_by_line") or [] if isinstance(row, dict)][:3]
        if slow:
            sources = {row.get("source_hash") for row in slow}
            out["tool_ms_by_line"] = [{k: v for k, v in row.items() if k != "source_hash" or len(sources) > 1}
                                      for row in slow]
            out["detail"] = 'read_result path ["usage"]'
    return out


def _fold_twin_fields(value, where, notes, depth=0):
    """같은 큰 값을 두 이름으로 실은 형제 필드는 표시 사본에서 한 벌만 보인다(ep4214: 자막 segments·items).

    어휘 이름을 고르지 않는다 — 값이 같은지만 본다. 저장본·wire 는 그대로라 어느 이름으로도 읽고 참조한다."""
    import hashlib
    if depth > 3:
        return value
    if isinstance(value, list):
        return [_fold_twin_fields(item, where + [i], notes, depth + 1) if i < 20 else item
                for i, item in enumerate(value)]
    if not isinstance(value, dict):
        return value
    seen, out = {}, {}
    from common.value_relations import mirrored_text_relations
    mirrors = mirrored_text_relations(value)
    # The collection carries selected rows and their metadata. Never fold it
    # behind a prose field, even if that prose is a verified display duplicate.
    display = value.get('_display')
    entries = (sorted(value.items(), key=lambda pair: pair[0] not in ({'items'} | set(mirrors.values())))
               if isinstance(display, dict) and display.get('mirror_fields') else value.items())
    for key, item in entries:
        if key in mirrors:
            out[key] = {"$model_mirror_of": mirrors[key]}
            notes.append({"path": where + [key], "mirror_of": where + [mirrors[key]]})
            continue
        if isinstance(item, (list, dict)) and item:
            raw = json.dumps(item, ensure_ascii=False, sort_keys=True, default=str)
            if len(raw) >= 400:
                mark = (type(item).__name__, len(raw), hashlib.sha256(raw.encode("utf-8")).hexdigest())
                if mark in seen:
                    out[key] = {"$model_same_as": seen[mark]}
                    notes.append({"path": where + [key], "same_as": where + [seen[mark]]})
                    continue
                seen[mark] = key
        out[key] = _fold_twin_fields(item, where + [key], notes, depth + 1)
    return out


def _compact_compile_context(out, ref, policy):
    """Keep actionable diagnostics inline; retain declarations at exact read paths."""
    if out.get('executed') is not False or out.get('success') is not False:
        return
    sections = {}
    for key in ('functions', 'components', 'result_contract', 'dependencies', 'result_type',
                'preflight', 'warnings', 'guards'):
        if key not in out:
            continue
        value = out[key]
        size = len(json.dumps(value, ensure_ascii=False, default=str))
        if size <= policy['metadata_chars'] // 4:
            continue
        sections[key] = {'chars': size, 'read_args': {'id': ref['id'], 'path': [key]}}
        out.pop(key)
    if sections:
        out['compile_context'] = sections


def _compact_execution_metadata(out, ref):
    """Project diagnostics after body budgeting; the saved envelope stays lossless.

    Keep each warning and each capability outcome visible. Detail indices address
    the original lists, not the grouped display. Never merge across responses or
    across different function identities/revisions/outcomes.
    """
    details = {}

    def install(key, shown):
        original = out[key]
        read = {"read_args": {"id": ref["id"], "path": [key]}, "count": len(original)}
        # Small metadata already costs less than a summary plus its retrieval contract.
        candidate = {key: shown, "metadata_details": {**details, key: read}}
        before = {key: original, **({"metadata_details": details} if details else {})}
        if len(json.dumps(candidate, ensure_ascii=False)) < len(json.dumps(before, ensure_ascii=False)):
            out[key] = shown
            details[key] = read

    warnings = out.get("precheck_warnings")
    if isinstance(warnings, list) and warnings and all(isinstance(w, dict) for w in warnings):
        shown = []
        for index, warning in enumerate(warnings):
            row = {k: warning[k] for k in ("code", "severity", "message", "hint", "facts") if k in warning}
            location = warning.get("location") or warning.get("source_span") or {}
            if isinstance(location, dict):
                row["location"] = {k: location[k] for k in (
                    "source", "source_hash", "line", "column", "end_line", "end_column") if k in location}
            row["detail_index"] = index
            shown.append(row)
        install("precheck_warnings", shown)

    usage = out.get("capability_usage")
    if isinstance(usage, list) and usage and all(isinstance(u, dict) for u in usage):
        groups = {}
        for index, item in enumerate(usage):
            # Full identity, including any future fields, determines equivalence.
            identity = json.dumps(item, sort_keys=True, ensure_ascii=False)
            if identity not in groups:
                row = {k: item[k] for k in ("id", "success", "source_hash") if k in item}
                function = item.get("function_ref")
                if isinstance(function, dict):
                    row["function_revision"] = function.get("revision")
                groups[identity] = {**row, "count": 0, "detail_indices": []}
            groups[identity]["count"] += 1
            groups[identity]["detail_indices"].append(index)
        install("capability_usage", list(groups.values()))
    if details:
        out["metadata_details"] = details
    # Instructions are already in execute_ibl's schema/base grammar. Keep actual
    # read/input arguments, limits, masked-value warnings and partial-result refs.
    out["result_ref"] = {k: v for k, v in out["result_ref"].items() if k not in {"read", "input_hint"}}
    continuation = out.get('continuation')
    if isinstance(continuation, dict):
        # Only the producer's fixed teaching text; unknown/custom warnings survive.
        from ibl_v2_runtime import REUSE_HINT
        if continuation.get('hint') == REUSE_HINT:
            out['continuation'] = {k: v for k, v in continuation.items() if k != 'hint'}



def execution_evidence_summary(result):
    """One summary contract for raw IBL results and their model-facing projection."""
    summary = {"events": len(result.get("evidence", [])),
                               "source_complete": result.get("source_complete")}
    failures = [e for e in result.get('evidence', []) if e.get('kind') == 'tool_failure']
    summary.update(tool_failures=len(failures),
                                  source_failures=sum(e.get('incomplete') is True for e in failures))
    outcomes = {o['id']: o for e in result.get('evidence', []) if e.get('kind') == 'tool_evidence'
                for o in e.get('operation_outcomes', [])
                if isinstance(o, dict) and isinstance(o.get('id'), str)
                and o.get('status') in ('passed', 'failed')}
    if outcomes:
        summary['operation_outcomes'] = list(outcomes.values())
        summary['operation_failures'] = sum(o['status'] == 'failed' for o in outcomes.values())
    if failures:
        summary['failures'] = [
            {k: e[k] for k in ('id', 'action', 'code', 'failure_kind', 'incomplete') if k in e}
            for e in failures[:8]]
        summary['failures_omitted'] = max(0, len(failures) - 8)
    return summary


def _sources_first(out, result):
    """실패했거나 덜 받은 조회를 값보다 앞에 둔다 — 어느 조회인지(대상)와 대체값이 덮었는지를 함께.

    (2026-12-06, 12-01 매물찾기 18번째 호출: 결과는 `success:true`, `value.a:{items:[]}` 로 시작했고 실패
    표지는 4천 자 값 뒤에 낱말 이름만으로 왔다. 대체값이 만든 빈 목록과 원천이 준 빈 목록이 값의 자리에서
    구별되지 않았고, 실행자는 다시 부르지 않았다.) 필드를 더할 뿐 값과 뒤의 요약은 그대로다.
    """
    try:
        from observation_ledger import incomplete_sources
        failed, omitted = incomplete_sources(result)
    except Exception:
        return out
    if not failed:
        return out
    note = {"failed_or_partial_calls": failed, **({"omitted": omitted} if omitted else {})}
    continuation = out.get("continuation") or {}
    if (out.get("success") and continuation.get("read_calls") and continuation.get("reuse_args")
            and continuation.get("state_change_possible") is False):
        note["retry_hint"] = ("누락을 보충할 때 이전 시점의 성공한 읽기를 유지해도 되면 "
                              "재시도 요청에 continuation.reuse_args를 합치세요. 실패한 호출은 재사용되지 않습니다.")
    head = {k: out[k] for k in ("success", "error") if k in out}   # 실패한 실행은 error·recover 가 먼저다
    return {**head, "incomplete_sources": note, **{k: v for k, v in out.items() if k not in head}}


def model_result_json(shown):
    """모델 표시 사본의 직렬화와 크기 관측에만 사용한다."""
    # 채팅과 실행 로그의 실패 표지("success": false)는 키와 값 사이 공백까지 보존한다.
    return json.dumps(shown, ensure_ascii=False, separators=(",", ": "))


def _fold_partial_reply(out, issues_chars):
    """온전한 partial과 같은 생산자 응답에서 큰 목록만 한 번 표시한다.

    복구 관측은 details.tool_result의 필드 이름을 사용한다. 원문 경로,
    성공 여부와 오류 목록을 유지하고, 더 작고 온전히 들어갈 때만 접는다.
    """
    from ibl_honesty import HONESTY_KEYS

    diagnostic = out.get("diagnostic")
    if not isinstance(diagnostic, dict) or not diagnostic.get("has_partial") or "partial_preview" in out:
        return
    partial = diagnostic.get("partial")
    details = diagnostic.get("details")
    if not isinstance(partial, dict) or not isinstance(details, dict) or set(details) != {"tool_result"}:
        return
    if model_result_json(partial) != model_result_json(details["tool_result"]):
        return
    reply = dict(partial)
    for key, value in partial.items():
        if isinstance(value, list) and key not in HONESTY_KEYS and len(model_result_json(value)) >= 400:
            reply[key] = {"$model_same_as": ["diagnostic", "partial", key]}
    folded = {"tool_result": reply}
    if len(json.dumps(folded, ensure_ascii=False)) <= issues_chars and (
            len(model_result_json(folded)) < len(model_result_json(details))):
        out["diagnostic"] = {**diagnostic, "details": folded}


def project_v2_result(result):
    """Typed values keep their meaning; verbose execution evidence stays on disk."""
    raw = json.dumps(result, ensure_ascii=False, default=str)
    ref = evidence_store().evidence(raw)
    policy = display_policy()
    from logging_utils import mask_secret_data
    out = mask_secret_data({k: v for k, v in result.items()
                            if k not in {"evidence", "recordings", "source_map"}})
    _compact_compile_context(out, ref, policy)
    if "usage" in out:
        out["usage"] = model_usage(out["usage"])
    source_refs = list(dict.fromkeys(e['source_observation_ref'] for e in result.get('evidence', [])
                                    if e.get('kind') == 'tool_evidence' and e.get('source_observation_ref')))
    if source_refs:
        out['source_observation_refs'] = source_refs[:64]
        out['source_observations_omitted'] = max(0, len(source_refs) - 64)
    out["evidence_summary"] = execution_evidence_summary(result)
    out = _sources_first(out, result)
    from image_envelopes import harvest_images
    # Harvest before string/depth previews can destroy base64. The stored original
    # retains typed values; only this display copy loses duplicate wire bytes.
    image_view = {k: v for k, v in out.items() if k not in {"value_wire", "partial_wire"}}
    cleaned, images = harvest_images(json.dumps(image_view, ensure_ascii=False))
    if images:
        out = json.loads(cleaned)
    if len(json.dumps(out, ensure_ascii=False)) > policy["min_chars"]:
        out.pop("value_wire", None)
        out.pop("partial_wire", None)
        from model_value_preview import preview_value
        if "value" in out:
            twins = []
            out["value"] = _fold_twin_fields(out["value"], ["value"], twins)
            if twins:
                out["_model_shared"] = {"fields": twins[:8], "omitted": max(0, len(twins) - 8),
                                        "scope": "display_only; original paths preserved"}
            budget = policy["prose_chars"]
            display = out["value"].get("_display") if isinstance(out["value"], dict) else None
            requested = display.get("max_chars") if isinstance(display, dict) else None
            if type(requested) is int and requested > 0:
                budget = min(budget, requested)
            out["value"], preview = preview_value(out["value"], budget, ref["id"])
            if preview:
                out["_preview"] = preview
        diagnostic = out.get("diagnostic")
        if isinstance(diagnostic, dict) and diagnostic.get("has_partial"):
            shown, preview = preview_value(diagnostic.get("partial"), policy["prose_chars"],
                                          ref["id"], path=["diagnostic", "partial"])
            out["diagnostic"] = {**diagnostic, "partial": shown}
            if preview:
                out["partial_preview"] = preview
        if not images and not ref.get("masked_paths"):
            _fold_partial_reply(out, policy["issues_chars"])
        diagnostic = out.get("diagnostic")
        if isinstance(diagnostic, dict) and isinstance(diagnostic.get("details"), dict):
            shown, preview = preview_value(diagnostic["details"], policy["issues_chars"],
                                          ref["id"], path=["diagnostic", "details"])
            if preview:
                out["diagnostic"] = {**out["diagnostic"], "details": shown}
                out["diagnostic_details_preview"] = preview
    from operation_effects import summaries
    effects, omitted = summaries(result, {'id': ref['id']})
    if effects:
        out['operation_observations'] = effects
        out['operation_observations_omitted'] = omitted
        # 표시 사본에만 안내한다. 드라이버의 관측은 목표 판정이나 재실행 허가가 아니다.
        if omitted or any(row['status'] != 'confirmed' for row in effects):
            out['operation_guidance'] = (
                "원래 작업의 영수증과 현재 상태를 확인한다. 미확인·진행 중인 변경을 다시 보내지 않는다. "
                "대상이 바뀌거나 권한이 거절되면 멈춘다. 완료한 부분은 보존하고 실패가 확인된 부분만 기기 기록·과거 경험을 참고해 "
                "같은 대상·권한·효과 범위의 다른 방법으로 수행한다. 막힌 지점·대안·확인한 결과를 보고한다."
            )
    out["result_ref"] = _read_reference(ref, result)
    if result.get("success") is False:
        fatal = {}
        out["result_ref"].update(completed_call_references(result, fatal))
        lead = recovery_lead(result, ref, fatal)
        if lead:
            out = _after_error(out, "recover", lead)
    if 'value' in result:
        out['result_ref']['value_chars'] = len(json.dumps(result['value'], ensure_ascii=False, default=str))
    if images:
        out["images"] = [{**{k: v for k, v in image.items() if k != "b64"},
                          "base64": image["b64"]} for image in images]
        out["_hint"] = "이미지는 별도 이미지 블록으로 첨부됩니다. base64 원문을 되읽지 마세요."
    # 원문·복구 참조까지 붙인 표시 사본만 예산 안에 있을 때 전달 한도를 협상한다.
    if len(raw) > policy["min_chars"] and len(json.dumps(out, ensure_ascii=False)) <= 2 * policy["prose_chars"]:
        out["_display"] = {"max_chars": policy["prose_chars"]}
    # 원본 저장·참조 생성·기존 미리보기/전달 한도 판정 뒤에 표시 사본만 정리한다.
    # 먼저 빼면 6000자 경계가 달라져 본문 표시 정책까지 바뀐다.
    out.pop("value_wire", None)
    out.pop("partial_wire", None)
    _compact_execution_metadata(out, ref)
    from episode_logger import record_trajectory_event
    text_view = ({**out, "images": [{"media_type": item.get("media_type", "image/png")} for item in images]}
                 if images else out)
    from reusable_usage import projected
    projected(result, out)
    record_trajectory_event("context.result_projected", {
        "raw_chars": len(raw), "model_chars": len(model_result_json(text_view)),
        "image_count": len(images), "evidence_id": ref["id"]})
    from execution_situation import current, active_call_id
    situation = current()
    if situation:
        from logging_utils import mask_secret_data
        situation.retain_result(active_call_id(), mask_secret_data(result), {'id': ref['id']}, display=out)
    return out


def project_result(result, verbose=False):
    """실행은 현행 표시 계약 하나, 조회·검사 메타데이터는 원형 그대로."""
    if isinstance(result, dict) and result.get("edition") == 2:
        return project_v2_result(result)
    return result


def observed_returns_of_alias(alias):
    """관용구의 관측 반환 필드(returns_observed JSON) — describe 응답에만 전체를 싣는다."""
    try:
        from function_memory import lookup
        row = lookup(alias)
        raw = (row or {}).get("returns_observed") or ""
        obs = json.loads(raw) if raw else {}
        return obs if isinstance(obs, dict) and obs.get("keys") else {}
    except Exception:
        return {}


def observed_returns(name):
    """describe 에 싣는 관측 반환 모양 — 액션·op(#)·변이(@) 항목 전부. 카탈로그 줄이 아니라 조회 응답에만(토큰 예산)."""
    try:
        from ibl_access import return_shapes
        shapes = return_shapes() or {}
    except Exception:
        return {}
    return {k: {f: v[f] for f in ("kind", "keys", "more", "observed", "source") if f in v}
            for k, v in shapes.items()
            if isinstance(v, dict) and (k == name or k.startswith(name + "#") or k.startswith(name + "@"))}


def current_action_definition(spec, runtime_contract):
    """현재 작성 설명 한 벌 — describe·마법책·선택 힌트가 함께 소비한다."""
    contract = {k: v for k, v in runtime_contract.items()
                if k not in {"analysis", "implementation_fingerprint"}}
    return {**{k: spec[k] for k in ("description", "guides", "group", "runs_on", "authoring_examples") if k in spec},
            **({"target_description": spec["authoring_hint"]} if spec.get("authoring_hint") else {}),
            **({"target_description": spec["target_description"]}
               if contract.get("adapter", {}).get("protocol") in {"legacy-envelope", "document-value/1"}
               and spec.get("target_description_edition", 2) == 2
               and spec.get("target_description") else {}),
            **({"result_guidance": guides} if (guides := runtime_contract.get("analysis", {}).get("result_guidance")) else {}),
            "callable_contract": contract,
            "operations": (spec.get("ops") or {}).get("values", {})}


def _function_description(definition):
    """호출 계약·완료 조건은 그대로, 내부 분석 그래프는 같은 판본의 원문 참조로 연다."""
    fields = [key for key in ('components', 'guards', 'semantic_interface') if definition.get(key)]
    if not fields:
        return definition
    ref = evidence_store().evidence(json.dumps(definition, ensure_ascii=False))
    shown = {key: value for key, value in definition.items() if key not in fields}
    shown['detail_fields'] = fields
    shown['runtime_checks'] = definition.get('guards_total', len(definition.get('guards', [])))
    shown['result_ref'] = _read_reference(ref, {key: definition[key] for key in fields})
    return shown


def describe_actions(names, allowed_nodes, edition=None, program=None):
    from ibl_access import load_nodes_raw, resolve_allowed_nodes
    from ibl_registry import self_can_run
    if not isinstance(names, list) or not 1 <= len(names) <= 6:
        raise ValueError("describe는 node:action 또는 fn:이름 1~6개 배열입니다")
    if any(not isinstance(name, str) or name.count(":") != 1
           or any(not part.strip() for part in name.split(":")) for name in names):
        raise ValueError('describe는 ["node:action"], ["fn:함수이름"], ["noun:명사이름"] 형식입니다. 함수 이름 앞에 fn:, 명사 이름 앞에 noun:을 붙이세요.')
    from ibl_edition import require_current
    require_current(program or "", 2 if edition is None else edition)
    allowed = resolve_allowed_nodes(allowed_nodes)
    nodes = load_nodes_raw().get("nodes", {})
    answer = []
    runtime_registry = None
    local = None
    for name in dict.fromkeys(names):
        node, action = name.split(":", 1)
        if node in ("fn", "noun"):
            action = name if node == "noun" else action
            from ibl_v2_store import describe, program_functions
            if local is None:
                # 함께 온 코드의 지역 정의가 저장 함수보다 먼저 — 실행기의 이름 해소 순서와 같다.
                local = program_functions(program, allowed) if program else {}
            if action in local:
                answer.append({"action": name, "definition": _function_description(local[action])})
                continue
            definition = describe(action, allowed)
            if node == "noun" and not definition.get("error"):
                from noun_catalog import details
                definition = {**definition, **details(action[5:], allowed)}
            if definition.get("error"):
                from reusable_search import inspection_hint
                answer.append({"action": name, **inspection_hint(node, allowed), **definition})
                continue
            from reusable_usage import described
            described(name, definition, bool(program))
            observed = observed_returns_of_alias(action) if node == "fn" else None
            if observed:
                definition = {**definition, "observed_returns": observed,
                              "observed_note": "실행이 실제로 돌려준 최상위 필드(선언 아님). runs=관측 횟수."}
            answer.append({"action": name, "definition": _function_description(definition)})
            continue
        spec = nodes.get(node, {}).get("actions", {}).get(action)
        if not isinstance(spec, dict) or (allowed is not None and node not in allowed) or not self_can_run(node, action, spec):
            from reusable_search import inspection_hint
            hint = inspection_hint(node, allowed) if node == "script" else {}
            answer.append({"action": name, "error": "사용 가능한 액션이 아닙니다", **hint})
        else:
            from ibl_v2_adapters import load_registry
            if runtime_registry is None:
                runtime_registry = load_registry()
            adapter = runtime_registry.get(name)
            if adapter is None:
                answer.append({"action": name, "error": "현재 실행 계약이 없는 액션입니다"})
                continue
            # Inspection consumes the same schema-resolved contract as the
            # compiler. Never independently reconstruct legacy parameters.
            spec = current_action_definition(spec, adapter.contract)
            if adapter.contract["adapter"]["protocol"] == "ibl-script/2":
                import member_runtime
                if member_runtime.is_member():
                    from member_bridge import home_served
                    import principal
                    if home_served(principal.current().device_id):
                        from member_script import definition
                        answer.append({"action": name, "definition": definition(spec)})
                        continue
            observed = observed_returns(name)
            if observed:
                spec = {**spec, "observed_returns": observed,
                        "observed_note": "fixture·실사용에서 관측된 반환 필드(선언 아님). 관측 밖 이름 접근은 check 경고."}
            from noun_catalog import yielded_by
            if nouns := yielded_by(name, allowed):
                spec = {**spec, "result_nouns": nouns}     # 결과 뒤에 `.이름`으로 바로 읽는 명사(op별)
            answer.append({"action": name, "definition": spec})
    result = {"actions": answer, "executed": False}
    from guide_registry import callable_control_briefs
    # 지역 함수가 같은 이름을 가리면 등록 드라이버의 교재를 섞지 않는다.
    known = [row["action"] for row in answer if "definition" in row
             and not (row["action"].startswith("fn:") and row["action"][3:] in (local or {}))]
    if briefs := callable_control_briefs(known):
        result["control_briefs"] = briefs
    # 여러 계약의 명시 조회도 원문 페이지와 같은 전송 계약을 쓴다.
    # 여전히 큰 묶음은 파일 경로 대신 기존 read_result로 각 계약을 선택한다.
    chars = len(json.dumps(result, ensure_ascii=False))
    if not program and runtime_registry is not None and chars < MAX_LIMIT:
        from reusable_lessons import related
        cards = related(known, allowed, runtime_registry)
        if cards:
            extended = {**result, 'related_idioms': cards}
            size = len(json.dumps(extended, ensure_ascii=False))
            if size <= MAX_LIMIT:
                result, chars = extended, size
    if chars <= MAX_LIMIT:
        result['_display'] = {'max_chars': chars}
    else:
        ref = evidence_store().evidence(json.dumps(result, ensure_ascii=False))
        paths = [{'action': row['action'], 'path': ['actions', index],
                  'chars': len(page_json(row))} for index, row in enumerate(answer)]
        result['result_ref'] = {**_read_reference(ref, result), 'scope': 'tool_result', 'paths': paths}
        result['result_ref']['read_args']['path'] = ['actions', 0]
    return result
