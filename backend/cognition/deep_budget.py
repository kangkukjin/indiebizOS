"""작업 수명의 심층 방향 판단. 일반 감독의 호출 수·도구 예산과 분리한다."""
import hashlib
import json
import re
import threading
import time
import uuid

POLICY = "budget_v1"
UNIT = {"input": 70000, "output": 1000, "seconds": 30, "reads": 3}
CHANGE = re.compile(r"(?:^|[.!?\n]\s*)(?:심층\s*실행\s*(?:레벨|단계)?\s*)?(?:레벨\s*)?(\d+)\s*(?:단계|레벨)?\s*(?:로|으로)\s*(?:낮춰|올려|변경해|바꿔|조정해|설정해|진행해)(?:줘|주세요)?[.!?]?\s*$")


def allocation(level):
    return {k: v * (level + 2) if level else 0 for k, v in UNIT.items()}


def scope(level):
    parts = ["목표와 첫 실질 결과를 독립적으로 대조하고 놓친 대안을 확인한다."]
    if level >= 2:
        parts.append("경쟁 대안을 같은 기준으로 비교한다. 결정적인 원문과 선택이 바뀔 조건을 명시한다.")
    if level >= 3:
        parts.append("공유 가정을 다른 표현과 독립 근거로 반증해 본다. 가장 강한 반례와 불확실성을 구분한다.")
    if level >= 4:
        parts.append("영향이 큰 미해결 쟁점부터 출처와 의존 관계를 더 깊이 추적한다. 같은 원문을 반복하지 않는다.")
    return f"심층실행 {level}단계. " + " ".join(parts)


class Budget:
    def __init__(self, plan):
        self.lock = threading.RLock()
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
        if prior and prior.get("policy") == POLICY:
            self.level, self.ordered = prior["level"], prior["ordered"]
            self.used, self.reserved = prior["used"], prior["reserved"]
            self.number = prior["number"]
            self.unknown = prior["unknown"] or any(self.reserved.values())
            if self.unknown:
                self.reason = "usage_unknown"

    def persist(self):
        if self.store:
            self.store.record("deep.balance", dict(task_id=self.task, number=self.number, **self.snapshot()))

    def snapshot(self):
        with self.lock:
            allocated = allocation(self.level)
            return dict(policy=POLICY, level=self.level, ordered=self.ordered, allocated=allocated,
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
                target.update(depth=self.level, ordered=self.ordered, allocation=allocation(self.level))

    def start(self, c, provider, prompt, reads):
        from model_request_budget import serialized, check, payload_text
        from providers.base import remaining_turn_tokens, turn_limit_reason, _turn_token_ledger
        import task_tree_budget
        body = serialized(provider, prompt) + payload_text(getattr(provider, 'tools', []) or [])
        size = check(provider, body)["estimated_tokens"]
        # 처음에는 대조 호출까지 함께 확보한다. 대조 직전 실제 입력으로 다시 검사한다.
        need = {"input": size if reads else size * 2 + 2048,
                "output": 400 if reads else 800, "seconds": 1 if reads else 2, "reads": 0}
        with self.lock:
            left = self.snapshot()["remaining"]
            if c.config["budget_mode"] == "hard":
                for k, value in c.model_budget_remaining().items():
                    protect = max(0, c.config[f"review_{k}_reserve"] - c.phase_usage.get("review", {}).get(k, 0))
                    left[k] = min(left[k], max(0, value - protect))
            total = need["input"] + need["output"]
            tree = task_tree_budget.current()
            quota = remaining_turn_tokens()
            reason = next((k for k in need if need[k] > left[k]), "")
            if turn_limit_reason() or (quota is not None and total > quota):
                reason = "turn"
            if tree and (tree.reason() or (tree.limit and tree.used + tree.reserved + total > tree.limit)):
                reason = "tree"
            deadline = (_turn_token_ledger.get() or {}).get("deadline")
            if deadline:
                left["seconds"] = min(left["seconds"], deadline - time.monotonic())
                if left["seconds"] < need["seconds"]:
                    reason = "deadline"
            if tree and tree.deadline:
                left["seconds"] = min(left["seconds"], tree.deadline - time.time())
                if left["seconds"] < need["seconds"]:
                    reason = "deadline"
            if self.unknown or self.active or reason:
                self.reason = reason or "unsettled"
                raise ValueError("심층 판단 예산 보류 · " + self.reason)
            self.reason = ""
            c.log("deep.reserved", role="harness", effective=left,
                  **{**self.snapshot(), "reserved": need.copy()})
            self.active, self.reserved, self.limit = True, need, left
            self.started = time.monotonic()
            c.call_deadline = min(c.call_deadline, self.started + left["seconds"])
            try:
                self.persist()
            except Exception:
                self.active = False
                self.reserved = dict.fromkeys(UNIT, 0)
                raise

    def allowed(self, c):
        with self.lock:
            if self.unknown or c.finalizing or not self.level:
                return False
            if not self.active:
                return all(self.snapshot()["remaining"][k] > 0 for k in ("input", "output", "seconds"))
            for k in ("input", "output"):
                n = max(getattr(c.call_metrics, f"total_{k}_tokens", 0), c.call_usage.get(k, 0))
                if n >= self.limit[k]:
                    return False
            return time.monotonic() - self.started < self.limit["seconds"]

    def read(self, c, length):
        with self.lock:
            actual = max(getattr(c.call_metrics, "total_input_tokens", 0), c.call_usage.get("input", 0))
            if (not 0 < length <= 24000 or not self.active or self.used["reads"] >= allocation(self.level)["reads"]
                    or actual + self.reserved["input"] + length > self.limit["input"]):
                raise ValueError("심층 원문 읽기 또는 다음 입력 예산 소진")
            self.used["reads"] += 1
            self.reserved["input"] += length
            self.persist()

    def finish(self, c, metrics):
        with self.lock:
            self.used["seconds"] = round(self.used["seconds"] + time.monotonic() - self.started, 4)
            self.active = False
            self.unknown = metrics is not None and not metrics.total_input_tokens
            if self.unknown:
                self.reason = "usage_unknown"
            else:
                self.reserved = dict.fromkeys(UNIT, 0)
            if metrics:
                for k in ("input", "output"):
                    self.used[k] += getattr(metrics, f"total_{k}_tokens")
            try:
                self.persist()
            except Exception:
                self.unknown, self.reason = True, "settlement_failed"
            c.log("deep.settled", role="harness", **self.snapshot())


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
        job = _job(c, basis, step, note, payload.get("progress", ""))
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


def _job(c, revision, step, note, stated):
    cond = c.review_conditions("deep")
    cond["question_revision"] = len((c.context.get("research") or {}).get("checkpoint_decisions", []))
    if step:
        cond["chart_branch"] = step["branch"]
        cond["chart_revision"] = step["n"]
        issue = ("branch", step["branch"])
    else:
        if revision is not None:
            cond["chart_revision"] = revision
        issue = ("note", note)
    return dict(note=note, stated=stated, step=step, conditions=cond, issue=issue)


def _observe(c, state, chart):
    """깨우기가 합쳐져도 새 근거가 있는 각 길을 한 번씩 맡긴다. 점검에 붙인 걸음은 요청이 소유한다."""
    with chart.lock:
        if chart.steps == state["observed"]:
            return
        changes = sorted((r, step) for r, step, riding in chart.review_steps.values()
                         if r > state["observed"] and not riding)
        state["observed"] = chart.steps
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
            job = _job(c, revision, None, json.dumps(pins, ensure_ascii=False), "")
        else:
            return dict(checkpoint=False, status="unchanged")
    cond = state["conditions"] = job["conditions"]
    note = job["note"]
    key = hashlib.sha256(json.dumps([cond["goal"], cond["user_sequence"], job["issue"],
                                    cond.get("chart_revision"), cond["question_revision"], note],
                                   ensure_ascii=False).encode()).hexdigest()
    if key in b.results:
        if not c.conditions_valid(cond):
            return dict(checkpoint=False, status="invalid")
        if sync:
            with c.lock:
                c._language_advice.pop(key, None)
            return b.results[key]
        return dict(checkpoint=False, status="unchanged")
    if not b.allowed(c):
        return dict(checkpoint=False, status="exhausted", budget=b.snapshot())
    try:
        valid(c, state)
        b.number += 1
        state["done"] = b.number - 1
        chart.mark_round(job["step"], b.number)
        state["issue"] = key
        with de._turn_context(c):
            row = de._round(c, state, note=note, by="executor" if sync else "watcher",
                            stated=job["stated"], records=records)
        valid(c, state)
        content = row["judgment"] + "\n" + row["reason"] + "\n" + row["next"]
        result = dict(checkpoint=True, status="decided", level=b.level, round=row["round"],
                      verdict=row["verdict"], content=content)
        if not sync and (row["verdict"] != "KEEP" or de._has_points(row["judgment"])):
            with c.lock:
                valid(c, state)
                item = dict(id=uuid.uuid4().hex, conditions=cond, text=content, issue=key)
                c._language_advice[key] = item
                c.log("deep.advice", issue=key, instruction_id=item["id"])
                if c.input_run:
                    from execution_signals import publish
                    publish(c.input_run.signal)
    except Exception as exc:
        status = "invalid" if not c.conditions_valid(cond) else "exhausted" if b.reason else "held"
        result = dict(checkpoint=False, status=status, reason=str(exc))
        c.log("deep.deferred", role="harness", issue=key, status=status, detail=str(exc))
    finally:
        c.phase = "execute"
    b.results[key] = result
    return result
