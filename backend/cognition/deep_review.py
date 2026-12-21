"""심층 점검의 근거 판본과 실행자에게 보낼 선택지. 판정 전문은 차트에만 둔다."""
import json
import re

from supervision_store import digest


def authority(c):
    import principal
    values = [c.context.get(k) for k in (
        principal.SNAPSHOT_KEY, "allowed_nodes", "allowed_tools", "execution_profile", "project_path")]
    return digest(json.dumps(values, ensure_ascii=False, sort_keys=True, default=str))


def questions(c):
    from research_context import question_decisions_since
    return {p["question_id"]: [p["revision"], p["revision_digest"]]
            for p in question_decisions_since(c.context.get("research"), 0)
            if all(k in p for k in ("question_id", "revision", "revision_digest"))}


def capture(c, cond, step, pins):
    chart = c._framing_channel.chart
    with chart.lock:
        cond["authority"] = authority(c)
        if step and step.get("review"):
            cond["sources"] = dict(step.get("sources") or {})
            cond["unscoped"] = chart.unscoped
        else:
            # 의존 판본이 없는 과거 기록은 어느 길이든 바뀌면 보류한다.
            cond["chart_revision"] = chart.steps
            cond.pop("chart_branch", None)
        if pins and all(p.get("question_id") and p.get("revision_digest") and "revision" in p for p in pins):
            cond["questions"] = {p["question_id"]: [p["revision"], p["revision_digest"]] for p in pins}
            cond.pop("question_revision", None)


def valid(c, cond):
    if cond["authority"] != authority(c):
        return False
    if "questions" in cond:
        current = questions(c)
        if any(current.get(k) != v for k, v in cond["questions"].items()):
            return False
    chart = c._framing_channel.chart
    with chart.lock:
        if "unscoped" in cond and chart.unscoped != cond["unscoped"]:
            return False
        if any(chart.source_versions.get(k) != v for k, v in cond.get("sources", {}).items()):
            return False
        if "dispatch_revision" in cond and cond["dispatch_revision"] != c.action_revision:
            return False
    return True


def action_context(c, state, *, capture=False):
    chart = c._framing_channel.chart
    with c.lock, chart.lock:
        if capture:
            state["conditions"]["dispatch_revision"] = c.action_revision
        active = [{"name": value["name"], "input": value["input"].get("excerpt", "")[:240]}
                  for value in c.active.values()]
        recent = [r for r in chart.records if r["kind"] == "step" and r["n"] > state["before_review"]]
        updates = [{"branch": r["branch"], "review": r.get("review"), "state": r["state"],
                    "evidence": r["evidence"][:450], "plan": r["next"][:240]} for r in recent[-8:]]
        count = len(recent)
    return json.dumps(dict(active=active, changes=count, latest=updates), ensure_ascii=False)


FORMAT = """
[대조 직전의 실행과 변화]
{changes}
이미 시작했거나 해결한 행동과 계획에 포함된 조언은 제외한다. 언어 이름을 반복하지 않는다.
같은 언어 안에서도 선택을 바꿀 새 검증은 남긴다. 필수 원문부터 확인한다. 열람 마감 뒤에는 다시 읽지 않는다.
원문 근거가 없는 기각·종료는 보류한다. 첫 결론에 필요한 확인을 마치면 즉시 판정한다.
NEXT 직전에 아래 두 줄을 쓴다. 닫을 길이 없으면 CLOSE: []로 적는다.
CLOSE: ["실제로 확인한 필수 원문 ID"]
SEND: {{"choice":"남은 선택","evidence":"선택을 바꿀 관측","action":"바꿀 행동"}}
바꿀 것이 없거나 현재 전제가 불분명하면 SEND: null. 실행자에게 보낼 내용은 한두 문장 이내다.
"""


def parse(text, budget, verdict, *, closing=False):
    """판정 성립 여부와 선택 조언 유무는 별개다."""
    close_lines = re.findall(r"^CLOSE:[ \t]*(.*)$", text, re.M)
    ids = json.loads(close_lines[0]) if len(close_lines) == 1 else None
    if not isinstance(ids, list) or any(
            not isinstance(k, str) or k not in budget.read_ids for k in ids):
        raise ValueError("기각 근거 원문 미확인")
    if (verdict == "WRAP" or closing) and not ids:
        raise ValueError("종료 근거 원문 미확인")
    lines = re.findall(r"^SEND:[ \t]*(.*)$", text, re.M)
    if len(lines) != 1:
        return "", "missing_send"
    try:
        data = json.loads(lines[0])
    except ValueError:
        return "", "invalid_send"
    if data is None:
        return "", "no_change"
    if not isinstance(data, dict) or set(data) != {"choice", "evidence", "action"} or any(
            not isinstance(v, str) or not v.strip() or len(v) > 240 or "\n" in v for v in data.values()):
        return "", "invalid_send"
    return f"{data['choice']} · {data['evidence']} → {data['action']}", "actionable"


def summary(state):
    success = sum("verdict" in row for row in state["memo"])
    unfinished = sum("failed" in row for row in state["memo"]) + len(state.get("queued", {}))
    unfinished += len(state.get("deferred", ()))
    if state.get("in_progress"):
        unfinished += 1
    outcome = "미완료 판단 있음" if unfinished else "판단 완료" if success else "첫 실질 결과 미확인"
    return dict(judgments=success, incomplete=unfinished, outcome=outcome)
