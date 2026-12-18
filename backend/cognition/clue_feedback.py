"""한 턴의 상세 열람과 이후 선택·관측을 잇는다. 실행자는 단서 원장을 쓰지 않는다."""
from dataclasses import dataclass
import logging
import re

import execution_turn
from clue_events import Refused, digest, effective, encode, fields, require, string, uid, validate
from clue_reading import GAP, redact, safe

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Read:
    node: str
    key: str
    revision: str
    ref: str
    claim: str
    after: int


@dataclass(frozen=True)
class Step:
    number: int
    judgment: str
    evidence: str
    source: str = "step"


def offer(answer, origin):
    """도구로 실제 반환하는 쪽만 묶는다. 같은 판본을 다시 읽어도 첫 참조를 유지한다."""
    binding = execution_turn.current()
    if not binding or origin.work_kind:
        return
    with binding.chart_lock:
        chart = getattr(binding.chart, "chart", None)
        after = 0
        if chart:
            with chart.lock:
                after = len(chart.records)
        if not hasattr(binding, "clue_reads"):
            binding.clue_reads = {}
        reads = binding.clue_reads
        for item in answer["items"]:
            entry = effective(item)
            if item["state"] != "active" or entry["kind"] not in ("capture", "claim"):
                continue
            key = (answer["id"], item["key"], answer["revision"])
            if key not in reads:
                if len(reads) >= 32:
                    continue
                claim = redact(" · ".join(entry[k] for k in (
                    "scope", "method", "text", "reason", "check") if k in entry))
                if not claim or claim == GAP:
                    continue
                reads[key] = Read(*key, "[use-" + uid()[:12] + "]", claim, after)
            item["use_ref"] = reads[key].ref
        if any("use_ref" in item for item in answer["items"]):
            answer["use_guide"] = (
                "판단에 실제로 반영한 경우에만 reframe(kind=chart)의 chart.judgment에 해당 use_ref와 "
                "적용·회피·유지한 이유를 함께 적는다. 확인한 결과는 이후 걸음이나 점검의 evidence에 적는다.")


def _observations(records):
    """원래 차트 번호를 유지한다. 함께 제출한 걸음·점검은 관측 한 번이다."""
    shared = {r["round"] for r in records if r["kind"] == "step" and r.get("round")}
    seen = set()
    for record in records:
        kind = record["kind"]
        judgment = ""
        if kind == "step":
            judgment = redact(record["judgment"])
            text = record["evidence"]
        elif kind == "map":
            row = record["row"]
            if row.get("by") != "executor" or row.get("failed") or row.get("round") in shared:
                continue
            text = (row.get("learned") or "").partition("\n판단을 유지한 이유:")[0]
        elif kind == "ending" and record.get("returned"):
            text = record.get("note") or ""
        else:
            continue
        # 닫는 점검도 같은 호출의 걸음과 관측문을 공유할 수 있다.
        text = strip_refs(redact(text[:1500])).strip()
        if kind != "step" and (not text or text == GAP or text in seen):
            continue
        seen.add(text)
        yield Step(record["n"], judgment, text, kind)


def choices(binding):
    """선별용 구간 순번과 별개로 원래 걸음 번호와 판단·관측 칸을 유지한다."""
    with binding.chart_lock:
        reads = tuple(getattr(binding, "clue_reads", {}).values())
        chart = getattr(binding.chart, "chart", None)
        if not reads or not chart:
            return (), ()
        with chart.lock:
            steps = tuple(_observations(chart.records))
    matches = tuple((read, step) for step in steps for read in reads
                    if step.number > read.after and read.ref in step.judgment and strip_refs(step.judgment).strip())
    if not matches:
        return (), ()
    # 긴 턴은 보이는 실제 관측만 비교한다. 잘린 구간을 추정하지 않는다.
    choices = matches[:6]
    # 선택에 가까운 관측부터 전달하고 실제 순서를 보존한다.
    numbers = [step.number for _, step in choices]
    closest = sorted(steps, key=lambda s: min(abs(s.number - n) for n in numbers))[:12]
    return choices, tuple(sorted(closest, key=lambda s: s.number))


REVIEW = """
category가 clue_use인 항목은 다음 기준만 쓴다. choice는 선택 시점의 판단이며 결과를 미리 적는 칸이 아니다.
claim과 choice를 대조해 어떤 방법을 적용·회피·유지했는지 판단한다. 선택 자체가 확인되면 후속 효과는 따로 본다.
결과는 after의 실제 관측에서만 확인한다. before가 있으면 같은 대상과 같은 검사 기준인지 대조한다.
선택한 방법이 실제로 쓰였는지와 최종 과제의 성과를 구별한다. 단순 계획·도구 호출 성공·전체 업무 성패는 후속 검사가 아니다.
요약이 인과를 단정하거나 before 없이 개선을 주장하면 full을 주지 마라.
검사 결과가 없다는 이유로 확인된 선택까지 버리지 마라. 선택 근거 없이 기호만 붙인 경우는 거절한다.
각 clue_use의 id마다 한 개의 verdict와 reason을 고른다.
- full / supported: 선택, 후속 검사 결과, 요약과 제안된 비교가 모두 근거에 맞는다. after가 필수다.
- decision_only / missing_result 또는 different_test 또는 unsupported_result: 선택은 확인했으나
  후속 관측이 없거나, 대상·기준이 달라졌거나, 결과 요약에 근거가 부족하다. 판단은 인정하고 결과는 미확인으로 남긴다.
- reject / unrelated 또는 plan_only 또는 wrong_decision 또는 insufficient_context: 선택 자체가 무관하거나
  단순 계획·열람이거나 적용 방향이 틀렸거나 연결 근거가 부족하다.
accepted에는 일반 판단 승인 번호만, uses에는 모든 clue_use 판정을 적는다. 각 id는 입력의 정수 번호다.
다른 글 없이 JSON 하나만 출력한다. 일반 판단이 없으면 accepted는 빈 배열이다.
{"accepted":[1],"uses":[{"id":2,"verdict":"decision_only","reason":"missing_result"}]}"""

_REASONS = {
    "full": {"supported"},
    "decision_only": {"missing_result", "different_test", "unsupported_result"},
    "reject": {"unrelated", "plan_only", "wrong_decision", "insufficient_context"},
}


def strip_refs(text):
    return re.sub(r"\[use-[a-f0-9]{12}\]", "", text)


PROMPT = """
추가로 uses 배열에 choices에서 명시적으로 연결한 선택만 검토한다. 없으면 빈 배열이다.
choice는 choices의 번호다. claim과 judgment를 대조해 실제 적용 applied, 그 경험 때문에 다른 길을 선택 avoided,
확인했지만 방침 유지 no_change를 구분한다. 단순 언급·계획·무관한 이유는 제외한다.
after는 선택보다 나중인 observations의 n과 그 evidence에 적힌 실제 결과의 연속 원문 quote(10~120자),
outcome(pass 또는 fail)이다. n은 원래 차트 번호다. steps의 배열 순번을 쓰지 마라.
step은 걸음, map은 실행자가 되돌아보며 확인한 사실, ending은 닫는 점검이다.
도구 호출 성공, 전체 업무의 완료, 기대·추정은 결과가 아니다. 선택은 확인되지만 결과가 없을 때도 uses에 남긴다.
확인하지 못했으면 after는 null이다. before는 같은 대상·같은 기준으로 선택 당시 또는 앞서 확인한
기존 방법의 결과가 있을 때만 같은 형식으로 적는다. 비교 불가·가상의 대안·no_change이면 null이다.
scope와 text는 적용 조건과 선택·검사 결과의 짧은 요약이다. 고유명·주소·개인정보·참조번호·인용은 빼고 인과를 단정하지 마라.
예: "uses":[{"choice":1,"decision":"applied","before":null,"after":{"n":3,"quote":"…","outcome":"pass"},
"scope":"…","text":"…"}]"""


def extend(payload, matches, steps):
    if not matches:
        return ""
    payload["choices"] = [dict(choice=i, n=s.number, claim=r.claim, judgment=strip_refs(s.judgment))
                          for i, (r, s) in enumerate(matches, 1)]
    payload["observations"] = [dict(n=s.number, source=s.source, evidence=s.evidence) for s in steps]
    return PROMPT


def _observation(value, steps, choice, later):
    if value is None:
        return None
    fields(value, "n quote outcome")
    n = value["n"]
    require(type(n) is int and n in steps and (n > choice.number) == later)
    require(value["outcome"] in ("pass", "fail"))
    quote = string(value["quote"], 120)
    text = steps[n].evidence
    require(len(quote.strip()) >= 10 and GAP not in quote and quote in text)
    start = text.index(quote)
    return dict(value, source=steps[n].source, context=text[max(0, start-120):start+len(quote)+120])


def proposals(items, job, rejected):
    if not job.matches or not isinstance(items, list):
        return []
    steps = {s.number: s for s in job.steps}
    out = []
    seen = set()
    for item in items[:6]:
        try:
            fields(item, "choice decision before after scope text")
            i = item["choice"]
            require(type(i) is int and 1 <= i <= len(job.matches) and i not in seen)
            read, choice = job.matches[i-1]
            after = _observation(item["after"], steps, choice, True)
            before = _observation(item["before"], steps, choice, False)
            require(not before or (after and before["quote"] != after["quote"]))
            summary = {k: string(item[k], 240) for k in ("scope", "text")}
            raw = encode(summary)
            require(safe(raw) and GAP not in raw and not re.search(r"https?://|\[use-|[\w-]{48,}", raw))
            evidence = dict(claim=read.claim, before=before, after=after)
            selected = dict(n=choice.number, judgment=strip_refs(choice.judgment), evidence=choice.evidence)
            support = " ".join([selected["judgment"], choice.evidence,
                                *(x["context"] for x in (before, after) if x)])
            require(set(re.findall(r"\d+", raw)) <= set(re.findall(r"\d+", support)))
            require(not any(x and len(x["quote"]) >= 40 and x["quote"] in raw for x in (before, after)))
            require(not before or item["decision"] != "no_change")
            proof = digest(encode([job.turn, read.key, choice.number, choice.judgment, evidence]).encode())
            entry = dict(summary, kind="observe", decision=item["decision"], evidence=proof,
                         observed_at=job.observed_at, outcome=after["outcome"] if after else "inconclusive")
            validate(entry)
            candidate = dict(summary, decision=entry["decision"], outcome=entry["outcome"],
                             baseline=before["outcome"] if before else None)
            review = dict(category="clue_use", choice=selected, **evidence, candidate=candidate)
            out.append((read, choice.number, entry, before, after, review))
            seen.add(i)
        except (Refused, UnicodeError, KeyError, TypeError, ValueError):
            rejected["invalid_use"] += 1
    return out


def _verdict(rows, ident, has_result):
    """원문·자유서술은 궤적에 싣지 않는다. 다른 후보의 번호나 누락을 승인으로 해석하지 않는다."""
    if rows is None:
        return "reject", "review_unavailable"
    if not isinstance(rows, list):
        return "reject", "invalid_review"
    hits = [r for r in rows if isinstance(r, dict) and type(r.get("id")) is int and r["id"] == ident]
    if not hits:
        return "reject", "missing_review"
    if len(hits) != 1 or set(hits[0]) != {"id", "verdict", "reason"}:
        return "reject", "invalid_review"
    verdict, reason = hits[0]["verdict"], hits[0]["reason"]
    if (not isinstance(verdict, str) or not isinstance(reason, str)
            or reason not in _REASONS.get(verdict, ()) or (verdict == "full" and not has_result)):
        return "reject", "invalid_review"
    return verdict, reason


def reviewed(uses, offset, rows):
    from episode_logger import record_trajectory_event
    accepted = []
    for ident, use in enumerate(uses, offset + 1):
        read, step, entry, before, after, proof = use
        verdict, reason = _verdict(rows, ident, after is not None)
        record_trajectory_event("clue.feedback.reviewed", {
            "id": ident, "step": step, "verdict": verdict, "reason": reason,
            "before_step": before and before["n"], "after_step": after and after["n"],
            "after_source": after and after["source"]})
        if verdict == "full":
            accepted.append(use)
        elif verdict == "decision_only":
            # 검토자가 승인하지 않은 요약·비교·결과는 저장하지 않는다.
            decision = {"applied": "적용", "avoided": "회피", "no_change": "방침 유지"}[entry["decision"]]
            source = digest(encode([entry["evidence"], "decision_only", decision]).encode())
            limited = dict(entry, outcome="inconclusive", scope="선택 근거만 확인", evidence=source,
                           text=f"단서 검토 후 {decision}. 같은 기준의 결과는 미확인.")
            accepted.append((read, step, limited, None, None, proof))
    return accepted


def save(graph, job, accepted, allowed):
    from episode_logger import record_trajectory_event
    for read, step, entry, before, after, _ in accepted:
        if not allowed():
            return
        try:
            receipt = graph.learn_feedback(
                read.node, read.key, read.revision, origin=job.origin, turn=job.turn, step=step,
                entry=entry, before=before, after=after, episode_id=job.episode_id,
                answer_hash=job.answer_hash, allowed=allowed)
            if receipt:
                record_trajectory_event("clue.feedback.saved", receipt)
        except Refused as exc:
            record_trajectory_event("clue.feedback.skipped", {"reason": exc.status})
        except Exception as exc:
            log.warning("단서 적용 결과 저장 생략 (%s)", type(exc).__name__)
            record_trajectory_event("clue.feedback.skipped", {"reason": "storage"})
