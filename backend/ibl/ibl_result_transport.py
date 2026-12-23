"""모델/MCP 전송 상한. 표시 투영과 별개이며 원문 참조 없이 JSON을 절단하지 않는다."""
import json
from itertools import chain

from ibl_envelope import display_delivery_budget, summarize_result
from ibl_honesty import HONESTY_KEYS, completion_evidence

PER_ACTION_CHARS = 16_000


def tool_result_is_error(raw: str) -> bool:
    """실행 상태를 운반한다. 업무 값·부분 자료의 진단을 실패로 재판정하지 않는다.

    구조화 결과는 최상위 bool success가 정본이다. success 없는 옛 오류 봉투는
    최상위 error만 읽고, 키워드 호환 판정은 JSON이 아닌 평문에만 적용한다.
    """
    try:
        result = json.loads(raw)
    except (ValueError, TypeError):
        text = str(raw or "").strip()
        return not text or text == "None" or any(
            word in text.lower() for word in ("error:", "exception:", "failed:", "traceback"))  # vj-ok: 평문 오류 호환 표지, IBL 업무 값 비교가 아님
    if isinstance(result, dict):
        from ibl_honesty import completion_status
        if completion_status(result) in ('unsatisfied', 'undetermined'):
            return True
        success = result.get("success")
        if type(success) is bool:
            return not success
        return bool(result.get("error"))
    return False


def _parse(raw):
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def provider_tool_result(raw: str, per_action: int = PER_ACTION_CHARS) -> str:
    """공급자별 공통 규칙. 액션 수는 본문 정규식이 아닌 실행 봉투에서 읽는다."""
    parsed = _parse(raw)
    actions = parsed.get("_action_count", 1) if isinstance(parsed, dict) else 1
    actions = max(1, actions) if type(actions) is int else 1
    budget = display_delivery_budget(raw, per_action * actions)
    return fit_tool_result(raw, budget)


def with_model_result(event: dict, model_result: str) -> dict:
    """도구 결과 이벤트에 모델이 받은 결과를 함께 싣는다 — 화면용 result 와 다를 때만.

    API 공급자의 result 는 화면 미리보기(3000자 절단·details)라 JSON 이 닫히지 않을 수 있다.
    기록층(agent_pipeline._collect)이 그 미리보기를 적으면 결과를 읽는 소비자(경험 증류·절단 증거)가
    조용히 놓친다(2026-11-14 실측: deepseek 실행 결과 44건 중 33건). 기록층이 이 키를 떼어 쓴다."""
    if event.get("result") != model_result:
        event["model_result"] = model_result
    return event


def _condense_items(obj, cap):
    if isinstance(obj, str):
        parsed = _parse(obj) if obj.lstrip().startswith(("{", "[")) else None
        return json.dumps(_condense_items(parsed, cap), ensure_ascii=False) if parsed is not None else obj
    if isinstance(obj, list):
        return [_condense_items(item, cap) for item in obj]
    if not isinstance(obj, dict):
        return obj
    out = {key: _condense_items(value, cap) for key, value in obj.items() if key != "items"}
    if "items" in obj:
        out["items"] = _condense_items(obj["items"][:cap], cap) if isinstance(obj["items"], list) else obj["items"]
    if isinstance(obj.get("items"), list) and len(obj["items"]) > cap:
        out["_omitted_items"] = len(obj["items"]) - cap
    return out


def _diagnostic(value):
    """전송용 작은 진단. 상세 생략은 ref와 _transport_omitted에서 명시한다."""
    if isinstance(value, str):
        return value if len(value) <= 200 else value[:200] + f"…(전체 {len(value)}자, ref 참조)"
    if isinstance(value, list):
        return [_diagnostic(item) for item in value[:2]]
    if isinstance(value, dict):
        return {key: _diagnostic(item) for key, item in list(value.items())[:20]}
    return value


def fit_tool_result(raw: str, budget: int) -> str:
    """한도 이내는 바이트 보존. 초과는 원문 저장→단계 요약→행 축소→참조 봉투.

    result_ref는 최초 실행 원문을 가리킨다. 전송 사본의 spill ref가 이를 덮지 않는다.
    산문도 저장하므로 재실행 없이 회수할 수 있다. 앱·IBL 변수는 이 함수를 거치지 않는다.
    """
    if len(raw) <= budget:
        return raw
    parsed = _parse(raw)
    ref = parsed.get("result_ref", {}) if isinstance(parsed, dict) else {}
    if (isinstance(ref, dict) and ref.get("scope") == "tool_result"
            and isinstance(ref.get("read_args"), dict) and ref.get("id")
            and ref["read_args"].get("id") == ref["id"]):
        saved = {"result_ref": ref, "ref": ref,
                 "_trimmed": "전달 한도로 본문 표시를 생략했습니다. execute_ibl의 read_result에 result_ref.read_args를 전달하세요(재실행 불필요)."}
    else:
        from common.spill import spill_write
        saved = spill_write(raw, tag="model_result")
        saved["_trimmed"] = ("전달 한도로 본문 표시를 생략했습니다(재실행 불필요). 원문은 ref.path에 있습니다. "
                             "[self:read]{path:ref.path}가 값(data)과 글자(text)로 열고, 같은 프로그램에서 필요한 부분만 골라 받습니다.")
    dumps = lambda value: json.dumps(value, ensure_ascii=False)

    if isinstance(parsed, dict):
        slim = parsed
        # 기존 참조를 원형 그대로 남기기 위해 전송 참조는 별도 이름을 쓴다.
        for candidate in chain([slim], (_condense_items(slim, cap) for cap in (10, 5, 3, 1))):
            candidate = {**candidate, "transport_ref": saved["ref"], "_trimmed": saved["_trimmed"]}
            text = dumps(candidate)
            if len(text) <= budget:
                return text

        omitted = {}
        # 실패/부분 성공의 의미와 재개·원문 참조를 먼저 보존한다. 거대 오류도 실패로 보인다.
        issues = completion_evidence(parsed)
        if issues:
            parsed = {**parsed, "completion_issues": issues}
        keys = ("success", "source_complete", "error", "already_executed", "not_executed",
                "supervisor_instruction", "warning", "reason", "edition", "executed", "diagnostic", "status", "undecided", "assumed", "confirmed", "not_found", "left_out",
                "completion_issues", "completion",
                "resume", "continuation", "suspended", "waiting", "task_ref", "verification", "capability_usage", "result_ref", "source_ref", *HONESTY_KEYS)
        for key in dict.fromkeys(keys):
            if key not in parsed:
                continue
            value = parsed[key]
            preview = value if key in {"resume", "continuation", "result_ref", "source_ref"} else _diagnostic(value)
            if key == "supervisor_instruction" and isinstance(value, dict):
                # The original tool result_ref predates the review. Keep its advice
                # and recheck conditions together, with their own ref if necessary.
                preview = value
                if len(dumps(preview)) > budget // 3:
                    from common.spill import spill_write
                    preview = {"ref": spill_write(dumps(value), tag="review_instruction")["ref"],
                               "instruction": "다음 행동 전에 ref.path의 교정 원문을 읽으세요."}
            if preview != value and key != "supervisor_instruction":
                omitted[key] = {"chars": len(dumps(value)), "in_ref": True}
            if len(dumps({**saved, key: preview, "_transport_omitted": omitted})) <= budget - 1500:
                saved[key] = preview
            else:
                omitted[key] = {"chars": len(dumps(value)), "in_ref": True}
        if "value" in parsed:
            summary = summarize_result(parsed["value"])
            if len(dumps({**saved, "value_summary": summary})) <= budget - 800:
                saved["value_summary"] = summary
        if omitted:
            saved["_transport_omitted"] = omitted
    else:
        saved["preview"] = raw[:min(1000, max(0, budget - len(dumps(saved)) - 100))]
    text = dumps(saved)
    if len(text) > budget:
        raise ValueError(f"전송 한도 {budget}자로는 상태·원문 참조를 전달할 수 없습니다. 호스트 한도를 늘리세요.")
    return text


def compact_recordings(result, threshold=64_000):
    """Keep bulky replay receipts off the wire, with lossless existing spill retrieval.

    Runtime/journal values remain intact. This applies to app and model envelopes;
    recordings_ref points to the complete list for replay, including image bytes.
    """
    records = result.get("recordings")
    if not isinstance(records, list) or not records:
        return result
    raw = json.dumps(records, ensure_ascii=False)
    if len(raw) <= threshold:
        return result
    from common.spill import spill_write
    reference = spill_write(raw, tag="recordings")
    return {**result, "recordings": [], "recordings_ref": reference,
            "recordings_count": len(records),
            "recordings_note": "실행 영수증 원문은 recordings_ref에 보존했습니다. 재생 시 원문 목록을 읽으세요."}
