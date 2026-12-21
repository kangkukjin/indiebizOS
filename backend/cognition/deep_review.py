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


CONTEXT = """심층실행 {depth}단계 · 판단 번호 {round}. 진행 중인 작업을 검산한다.
[다시 생각한 것 — 검증 전 가설]
{r1}
[사용자 요청 원문]
{message}
{reading}
[실행 기록 — 도구 호출 {k}회, 그중 실패 {errors}회{source_failures}]
{actions}
[실행자의 다음 계획]
{stated}
[대조 직전의 실행과 변화]
{changes}
"""

FORMAT = """
가설을 그대로 따르지 말고 사용자 요청의 각 조건을 직접 검산해 실행자가 보고한 메모와 대조한다. 요청 범위를 넓히지 않는다.
현재 길을 유지하면 KEEP, 다른 길을 검토하면 SWITCH, 탐색을 종료하면 WRAP이다.
기각·종료에는 이번 대조에서 supervision으로 읽은 필수 원문 ID를 CLOSE 배열에 적는다. 마감 뒤에는 읽지 않는다. 근거가 없으면 길을 열어 둔다.
실행자가 아직 할 수 있는 선택을 바꿀 구체적 반례나 새 검증이 있으면 SEND에 choice(남은 선택), evidence(검산 근거), action(바꿀 행동) 세 문자열의 JSON 객체를 쓴다. 이미 한 일·계획·추측은 제외한다.
아래 다섯 줄만 작성한다. 꺾쇠는 실제 내용으로 바꾼다. 마지막 줄에는 반드시 판정과 이유를 모두 쓴다.
검산: <직접 확인한 사실, 대안의 비용과 한계>
CLOSE: []
SEND: null
NEXT: <다시 판단할 관측 또는 없음>
VERDICT: <판정 한 단어> — <이유 한 문장>
"""

_CONTROL = re.compile(r"^[ \t]*(?:\d+[.)]\s*)?\**(CLOSE|SEND|NEXT|VERDICT)\**[ \t]*[:：]\**[ \t]*(.*)$")
_VERDICT = re.compile(r"\**(KEEP|SWITCH|WRAP)\**\s*[—–\-:：;；]\s*(\S.*)")


def normalize(text):
    """제어 줄만 정규화한다. 본문 속 언급이나 지문을 되풀이한 답을 판정으로 읽지 않는다."""
    rows = []
    verdicts = []
    for line in text.strip().splitlines():
        match = _CONTROL.fullmatch(line)
        if not match:
            rows.append(line)
            continue
        label, value = match.groups()
        if label == "NEXT" and value.strip() == "<다시 판단할 관측 또는 없음>":
            value = ""
        if label == "VERDICT":
            verdicts.append(_VERDICT.fullmatch(value))
            if verdicts[-1]:
                kind, reason = verdicts[-1].groups()
                value = f"{kind} — {reason}"
        rows.append(f"{label}: {value}")
    if len(verdicts) != 1 or not verdicts[0] or not rows[-1].startswith("VERDICT:"):
        raise ValueError("명확한 최종 판정과 이유가 한 줄 필요함")
    return "\n".join(rows)


def parse(text, budget, verdict, *, closing=False):
    """판정 성립 여부와 선택 조언 유무는 별개다."""
    close_lines = re.findall(r"^CLOSE:[ \t]*(.*)$", text, re.M)
    requires_evidence = verdict == "WRAP" or closing
    if not close_lines and not requires_evidence:
        # 기각·종료가 없는 유효 판정은 기록하되 발송 지시로 해석하지 않는다.
        return "", "missing_close"
    if len(close_lines) != 1:
        raise ValueError("기각·종료 근거 목록 누락 또는 중복")
    try:
        ids = json.loads(close_lines[0])
    except ValueError as exc:
        raise ValueError("CLOSE 목록 형식 오류") from exc
    if not isinstance(ids, list):
        raise ValueError("CLOSE 목록 형식 오류")
    if any(not isinstance(k, str) or k not in budget.read_ids for k in ids):
        raise ValueError("기각 근거 원문 미확인")
    if requires_evidence and not ids:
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
