"""작업 수명의 심층 방향 판단. 일반 감독의 호출 수·도구 예산과 분리한다."""
import hashlib
import json
import re
import threading
import deep_pair
import uuid

from deep_pair import V1 as POLICY, UNIT, PairAccounting, allocation
import deep_review
CHANGE = re.compile(r"(?:^|[.!?\n]\s*)(?:심층\s*실행\s*(?:레벨|단계)?\s*)?(?:레벨\s*)?(\d+)\s*(?:단계|레벨)?\s*(?:로|으로)\s*(?:낮춰|올려|변경해|바꿔|조정해|설정해|진행해)(?:줘|주세요)?[.!?]?\s*$")


def scope(level):
    parts = ["목표와 첫 실질 결과를 독립적으로 대조하고 놓친 대안을 확인한다."]
    if level >= 2:
        parts.append("경쟁 대안을 같은 기준으로 비교한다. 결정적인 원문과 선택이 바뀔 조건을 명시한다.")
    if level >= 3:
        parts.append("공유 가정을 다른 표현과 독립 근거로 반증해 본다. 가장 강한 반례와 불확실성을 구분한다.")
    if level >= 4:
        parts.append("영향이 큰 미해결 쟁점부터 출처와 의존 관계를 더 깊이 추적한다. 같은 원문을 반복하지 않는다.")
    return f"심층실행 {level}단계. " + " ".join(parts)


class Budget(PairAccounting):
    def __init__(self, plan):
        self.lock = threading.RLock()
        self.init_pair(plan)
        self.level = plan["depth"]
        self.ordered = plan["ordered"]
        self.used = dict.fromkeys(UNIT, 0)
        self.reserved = dict.fromkeys(UNIT, 0)
        self.cursor = 0
        self.unknown = self.active = False
        self.reason = ""
        self.results = {}
        self.number = 0
        self.store = None

    def attach(self, store, task):
        self.store, self.task = store, task
        prior = store.deep_balance(task)
        if prior:
            self.recover(prior)

    def persist(self):
        if self.store:
            self.store.record("deep.balance", dict(task_id=self.task, number=self.number,
                                                   attempted=sorted(self.attempted), **self.snapshot()))

    def snapshot(self):
        with self.lock:
            allocated = allocation(self.level, self.variant)
            return dict(**self.pair_fields(), policy=self.policy, level=self.level, ordered=self.ordered, allocated=allocated,
                        used=self.used.copy(), reserved=self.reserved.copy(), unknown=self.unknown,
                        remaining={k: max(0, n - self.used[k] - self.reserved[k]) for k, n in allocated.items()},
                        reason=self.reason)

    def update(self, c, state):
        with self.lock:
            run = c.input_run
            if run:
                for item in run.users[self.cursor:]:
                    self.cursor += 1
                    text = item["instruction"]
                    change = CHANGE.search(text)
                    if change and re.search("심층|레벨|단계", change[0]):
                        self.level, self.ordered = int(change[1]), True
                        self.reason = ""
                        self.persist()
                        c.log("deep.level", role="harness", input_id=item["id"], **self.snapshot())
            for target in (state, c._deep_plan):
                target.update(depth=self.level, ordered=self.ordered, policy=self.policy, variant=self.variant,
                              allocation=allocation(self.level, self.variant))

    def start(self, c, provider, prompt, reads):
        self.begin(c, provider, prompt, reads)

    def allowed(self, c):
        with self.lock:
            if self.unknown or c.finalizing or not self.level:
                return False
            if not self.active:
                return bool(self.pending["seconds"]) or all(
                    self.snapshot()["remaining"][k] > 0 for k in ("input", "output", "seconds"))
            for k in ("input", "output"):
                n = max(getattr(c.call_metrics, f"total_{k}_tokens", 0), c.call_usage.get(k, 0))
                if n >= self.limit[k]:
                    return False
            return deep_pair.time.monotonic() - self.started < self.limit["seconds"]


def bind(c, plan):
    run = c.input_run
    if run and run.budget:
        budget = run.budget
    else:
        budget = Budget(plan)
        if run:
            if run.budget_store:
                try:
                    budget.attach(run.budget_store, c.task)
                except Exception as exc:
                    budget.unknown, budget.reason = True, "recovery_failed"
                    c.log("deep.deferred", role="harness", detail=str(exc))
            run.budget = budget
    c.deep_budget = budget
    budget.update(c, plan)
    if run:
        run.policy = budget.policy
    if budget.store and not budget.unknown and not budget.call_id:
        try:
            budget.persist()
        except Exception:
            budget.unknown, budget.reason = True, "initial_balance_failed"


def valid(c, state):
    conditions = state["conditions"]
    if not (c.finalizing or c.cancelled()) and c.conditions_valid(conditions):
        return True
    raise ValueError("목표·근거·사용자 지시 변경 또는 종료로 무효")


def request(c, state, payload):
    import deep_execution as de
    from reframe import chart_step
    b = c.deep_budget
    b.update(c, state)
    note = str(payload.get("evidence") or "").strip()
    if not state["depth"] or not note or c.cancelled() or c.finalizing:
        return dict(checkpoint=False, status="held", reason="비활성·종료 또는 관측 누락")
    if payload.get("closing"):
        if not state.get("end"):
            return dict(checkpoint=False, status="held", reason="유효한 판단 없음")
        state["end"].update(returned=True, note=note, stated=payload.get("progress", ""))
        de._write_ending(c, state, closed=False)
        return dict(checkpoint=True, status="closed")
    wait = payload.get("wait", True) is not False
    with c.lock:
        step = None
        if payload.get("chart") is not None:
            step, _ = chart_step(c._framing_channel, payload, controller=c, riding=True)
        elif not de.research_turn(c) and not payload.get("unchanged_reason"):
            # kind=chart 직후 그 근거로 점검하면 감시자와 같은 판본에 합류한다.
            chart = c._framing_channel.chart
            with chart.lock:
                matches = [row for _, row, _ in chart.review_steps.values() if row["evidence"] == note]
                if len(matches) == 1:
                    step = matches[0]
        revision, pins = de._decision_records(c, state)
        recorded = bool(pins) if de.research_turn(c) else step or revision > state["chart_revision"]
        if not (recorded or payload.get("unchanged_reason")):
            return dict(checkpoint=False, status="held", reason=de.checkpoint_chart_instruction(de.research_turn(c)))
        basis = None if payload.get("unchanged_reason") else revision
        job = _job(c, basis, step, note, payload.get("progress", ""), pins)
        if not wait:
            state["queued"][job["issue"]] = job
            c.wake.set()
            return dict(checkpoint=True, status="accepted")
    try:
        with c.review_lock:
            return decide(c, state, sync=True, requested=job)
    finally:
        if state["queued"]:
            c.wake.set()


def _job(c, revision, step, note, stated, pins=()):
    cond = c.review_conditions("deep")
    # 선별 판본은 근거의 의존 관계를 따로 대조한다. 그 밖에는 어느 기록을 보고 한 판단인지만 적는다(*_basis).
    # 실행자가 다음 걸음을 적은 것은 판단을 버릴 까닭이 아니다. 달라진 것은 progress_since 가 판단과 함께 알린다.
    kind = "revision" if c.deep_budget.selective else "basis"
    cond["question_" + kind] = len((c.context.get("research") or {}).get("checkpoint_decisions", []))
    if step:
        cond["chart_branch"] = step["branch"]
        cond["chart_" + kind] = step["n"]
        issue = ("branch", step["branch"])
    else:
        if revision is not None:
            cond["chart_" + kind] = revision
        issue = ("note", note)
    if c.deep_budget.selective:
        deep_review.capture(c, cond, step, pins)
        if pins and not step:
            issue = ("questions", tuple(sorted(cond.get("questions", {}))) or note)
    return dict(note=note, stated=stated, step=step, conditions=cond, issue=issue)


def chart_mark(c):
    """지금까지 쌓인 차트 기록의 끝. 뒤에 progress_since 로 그 다음 것만 읽는다."""
    from problem_chart import sync_research
    channel = c._framing_channel
    sync_research(channel.chart, getattr(channel, "research_context", None))
    with channel.chart.lock:
        return len(channel.chart.records)


def _since(c, mark, end=None):
    end = chart_mark(c) if end is None else end
    chart = c._framing_channel.chart
    with chart.lock:
        return [r for r in chart.records[mark:end] if r["kind"] in ("step", "receipt")]


def _lines(rows, title, limit, whole=False):
    if not rows:
        return ""
    cut = (None, None, None) if whole else (300, 200, 200)
    # 통째로 놓는 걸음에는 길을 닫았는지도 싣는다. 닫는 걸음의 근거는 대조가 원문으로 확인할 대상이다.
    closed = lambda r: (" / 길을 닫음" + (f"(다시 열 조건: {r['reopen']})" if r.get("reopen") else "")
                        if whole and r.get("state") == "closed" else "")
    lines = [f"- 걸음 {r['n']} · 길{r['branch']} · 본 것: {r['evidence'][:cut[0]]} / 판단: {r['judgment'][:cut[1]]} / 다음: {r['next'][:cut[2]]}{closed(r)}"
             if r["kind"] == "step" else f"- 연구 질문 판단 저장: {str(r.get('answer_excerpt') or '')[:300]}"
             for r in rows[-limit:]]
    if len(rows) > limit:
        lines.insert(0, f"- (앞선 {len(rows) - limit}건은 줄임)")
    return f"\n\n[{title}]\n" + "\n".join(lines)


def progress_since(c, mark, title, limit=6):
    """mark 뒤에 실행자가 적은 걸음과 저장한 연구 판단. 없으면 빈 문자열이다."""
    return _lines(_since(c, mark), title, limit)


def hand_over(c, state, limit=6):
    """다시 생각하는 동안 실행자가 적은 걸음을 대조에 줄이지 않고 놓는다. 놓은 걸음의 번호는 state["handing"]에 남는다.

    판단이 성립하면 decide 가 그 번호를 state["handed"]로 옮기고, _observe 는 그 걸음만으로 판단을 다시 열지 않는다.
    (2026-12-24, 에피소드 8000: 두 번째 판단이 도는 4초 뒤 실행자가 길1을 닫는 걸음을 적었다. 그 걸음은 이 구획으로
    대조에 놓여 "절반만 닫는다"는 판정까지 받았는데, 판단이 끝나자 곧바로 같은 걸음이 제 몫의 판단을 한 번 더 열었다.
    그 판단은 같은 쟁점을 되풀이하며 직전 판단이 읽은 원문 둘을 다시 읽었고, 남은 입력 8.6만 가운데 7.1만을 썼다.
    뒤에 실행자가 추천할 거래를 들고 낸 점검 둘은 "예산 보류"로 시작하지 못했다.)
    """
    state["compared_at"] = chart_mark(c)
    rows = _since(c, state["before_review"], state["compared_at"])
    state["handing"] = [r["n"] for r in rows[-limit:] if r["kind"] == "step"]
    return _lines(rows, "다시 생각하는 동안 실행자가 적은 걸음", limit, whole=True)


def _observe(c, state, chart):
    """깨우기가 합쳐져도 새 근거가 있는 각 길을 한 번씩 맡긴다. 점검에 붙인 걸음은 요청이 소유한다."""
    with chart.lock:
        if chart.steps == state["observed"]:
            return
        fresh = sorted((r, step) for r, step, riding in chart.review_steps.values()
                       if r > state["observed"] and not riding)
        state["observed"] = chart.steps
    # 성립한 판단의 대조에 이미 통째로 놓였던 걸음은 그 판단이 본 것이다. 같은 길에 새 근거가 적히면 그때 다시 맡긴다.
    handed = state.get("handed", ())
    changes = [(r, step) for r, step in fresh if step["n"] not in handed]
    for _, step in fresh:
        if step["n"] in handed:
            c.log("deep.merged", role="harness", step=step["n"], branch=step["branch"])
    for revision, step in changes:
        job = _job(c, revision, step, step["evidence"], step["next"])
        state["queued"][job["issue"]] = job


def decide(c, state, *, sync=False, requested=None):
    import deep_execution as de
    b = c.deep_budget
    b.update(c, state)
    if not state["depth"] or c.finalizing or c.cancelled():
        return dict(checkpoint=False, status="held")
    chart = c._framing_channel.chart
    with c.lock:
        _observe(c, state, chart)
        queue = state["queued"]
        # 대기 중 다른 점검이 연구 기록을 소비했다면 그 구간을 두 번 넘기지 않는다.
        records = de._decision_records(c, state)
        revision, pins = records
        if requested:
            job = requested
            prior = queue.get(job["issue"])
            if prior and prior["conditions"] == job["conditions"]:
                queue.pop(job["issue"])
        elif queue:
            job = queue.pop(next(iter(queue)))
        elif pins:
            job = _job(c, revision, None, json.dumps(pins, ensure_ascii=False), "", pins)
        else:
            return dict(checkpoint=False, status="unchanged")
    cond = state["conditions"] = job["conditions"]
    note = job["note"]
    key = hashlib.sha256(json.dumps([cond["goal"], cond["user_sequence"], job["issue"],
                                    cond.get("chart_revision", cond.get("chart_basis")),
                                    cond.get("questions", cond.get("question_revision", cond.get("question_basis"))),
                                    cond.get("sources"), cond.get("authority"), cond.get("unscoped"), note],
                                   sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if key in b.results:
        if c.cancelled() or c.finalizing or not c.conditions_valid(cond) or not c.conditions_valid(b.results[key][1]):
            return dict(checkpoint=False, status="invalid", reason="판정의 전제 또는 실행 상태 변경")
        if sync:
            with c.lock:
                from advice_delivery import join
                if not join(c, key):
                    return dict(checkpoint=True, status="already_dispatched", round=b.results[key][0]["round"])
                return b.results[key][0]
        return dict(checkpoint=False, status="unchanged")
    if key in b.recovered or not b.allowed(c):
        status = "held" if key in b.recovered else "exhausted"
        reason = "이전 호출의 자동 반복 차단" if status == "held" else b.reason or "잔여 예산 부족"
        if key not in state.setdefault("deferred", set()):
            state["deferred"].add(key)
            c.log("deep.deferred", role="harness", issue=key, status=status, detail=reason)
        return dict(checkpoint=False, status=status, reason=reason, budget=b.snapshot())
    state.setdefault("deferred", set()).discard(key)
    state.pop("handing", None)
    try:
        valid(c, state)
        b.number += 1
        state["done"] = b.number - 1
        chart.mark_round(job["step"], b.number)
        state["issue"] = key
        state["in_progress"] = True
        b.causes = []
        with de._turn_context(c):
            row = de._round(c, state, note=note, by="executor" if sync else "watcher",
                            stated=job["stated"], records=records)
        valid(c, state)
        content = row["judgment"] + "\n" + row["reason"] + "\n" + row["next"]
        result = dict(checkpoint=True, status="decided", level=b.level, round=row["round"],
                      verdict=row["verdict"], content=content)
        send = row.get("send", "") if b.selective else (
            content if row["verdict"] != "KEEP" or de._has_points(row["judgment"]) else "")
        if not sync and send:
            with c.lock:
                valid(c, state)
                item = dict(id=uuid.uuid4().hex, conditions=cond, text=send, issue=key)
                item["topic"] = job["issue"]
                if not b.selective:
                    # 전달되는 순간까지 늘어난 걸음을 그때 읽어 붙인다. 이미 한 일을 다시 시키지 않게 한다.
                    item["changes"] = lambda mark=state["compared_at"]: progress_since(
                        c, mark, "이 판단 뒤에 적힌 걸음 — 이미 반영했다면 그대로 진행한다")
                from advice_delivery import enqueue
                enqueue(c, key, item)
                c.log("deep.advice", issue=key, instruction_id=item["id"])
                if c.input_run:
                    from execution_signals import publish
                    publish(c.input_run.signal)
    except Exception as exc:
        status = "invalid" if not c.conditions_valid(cond) else "exhausted" if b.reason else "held"
        result = dict(checkpoint=False, status=status, reason=str(exc))
        c.log("deep.deferred", role="harness", issue=key, status=status, detail=str(exc))
    finally:
        state["in_progress"] = False
        c.phase = "execute"
        b.release_comparison()
    if result.get("status") == "decided":
        with c.lock:
            if c.cancelled() or c.finalizing or not c.conditions_valid(cond):
                c._language_advice.pop(key, None)
                return dict(checkpoint=False, status="invalid", reason="판정 후 전달 조건 변경")
            b.results[key] = (result, cond)
            state.setdefault("handed", set()).update(state.pop("handing", ()))
    return result
