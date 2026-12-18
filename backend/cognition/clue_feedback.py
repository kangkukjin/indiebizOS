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
                "선택에 실제로 적용하거나 피한 경우에만 reframe(kind=chart)의 chart.judgment에 해당 use_ref와 "
                "적용·회피한 이유를 함께 적는다. 확인한 전후 결과는 각 시점의 evidence에 적는다.")


def choices(binding):
    """선별용 구간 순번과 별개로 원래 걸음 번호와 판단·관측 칸을 유지한다."""
    with binding.chart_lock:
        reads = tuple(getattr(binding, "clue_reads", {}).values())
        chart = getattr(binding.chart, "chart", None)
        if not reads or not chart:
            return (), ()
        with chart.lock:
            steps = tuple(Step(r["n"], redact(r["judgment"]), redact(r["evidence"][:1500]))
                          for r in chart.records if r["kind"] == "step")
    matches = tuple((read, step) for step in steps for read in reads
                    if step.number > read.after and read.ref in step.judgment)
    if not matches:
        return (), ()
    # 긴 턴은 보이는 실제 관측만 비교한다. 잘린 구간을 추정하지 않는다.
    choices = matches[:6]
    # 선택에 가까운 관측부터 전달하고 실제 순서를 보존한다.
    numbers = [step.number for _, step in choices]
    closest = sorted(steps, key=lambda s: min(abs(s.number - n) for n in numbers))[:12]
    return choices, tuple(sorted(closest, key=lambda s: s.number))


REVIEW = """
category가 clue_use이면 별도로 판단한다. answer는 당시 선택이다. claim의 경험을 구체적으로 적용·회피하거나
검토 후 유지한 이유가 명확해야 한다. 전후 근거의 실제 결과가 같은 대상과 기준으로 요약과 일치하는지 확인한다.
단순 열람·계획·호출 성공·가정·전체 업무 성패로 효과를 추측하거나 다른 원인으로 생긴 결과를 귀속하면 거절한다.
after가 null이면 미확인(inconclusive)만, before가 null이면 전후 개선을 주장하지 않는 경우만 승인한다.
"""


def strip_refs(text):
    return re.sub(r"\[use-[a-f0-9]{12}\]", "", text)


PROMPT = """
추가로 uses 배열에 choices에서 명시적으로 연결한 선택만 검토한다. 없으면 빈 배열이다.
choice는 choices의 번호다. claim과 judgment를 대조해 실제 적용 applied, 그 경험 때문에 다른 길을 선택 avoided,
확인했지만 방침 유지 no_change를 구분한다. 단순 언급·계획·무관한 이유는 제외한다.
after는 선택보다 나중인 observations의 n과 그 evidence에 적힌 실제 결과의 연속 원문 quote(10~120자),
outcome(pass 또는 fail)이다. 도구 호출 성공, 전체 업무의 완료, 기대·추정은 결과가 아니다.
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
    payload["observations"] = [dict(n=s.number, evidence=s.evidence) for s in steps]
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
    return dict(value, context=text[max(0, start-120):start+len(quote)+120])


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
            support = strip_refs(choice.judgment) + " ".join(x["context"] for x in (before, after) if x)
            require(set(re.findall(r"\d+", raw)) <= set(re.findall(r"\d+", support)))
            require(not any(x and len(x["quote"]) >= 40 and x["quote"] in raw for x in (before, after)))
            require(not before or item["decision"] != "no_change")
            proof = digest(encode([job.turn, read.key, choice.number, choice.judgment, evidence]).encode())
            entry = dict(summary, kind="observe", decision=item["decision"], evidence=proof,
                         observed_at=job.observed_at, outcome=after["outcome"] if after else "inconclusive")
            validate(entry)
            candidate = dict(summary, decision=entry["decision"], outcome=entry["outcome"],
                             baseline=before["outcome"] if before else None)
            review = dict(category="clue_use", answer=strip_refs(choice.judgment), evidence=evidence, candidate=candidate)
            out.append((read, choice.number, entry, before, after, review))
            seen.add(i)
        except (Refused, UnicodeError, KeyError, TypeError, ValueError):
            rejected["invalid_use"] += 1
    return out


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
