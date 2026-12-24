"""심층 판단 한 쌍의 단계 예약과 정산. 작업 Budget의 잠금 안에서만 잔액을 바꾼다."""
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar

V1, V2 = "budget_v1", "budget_v2"
VARIANTS = ("current", "time", "pair", "paired", "paired_time", "paired_full")
_TRIAL = ContextVar("deep_trial", default=None)
TOKENS = ("input", "output")
# 단계 L의 배정 = 단위 × (L+2). 1단계가 판단 다섯 번쯤을 담는다. (2026-12-22: 끝난 판단 30번의 중앙값이 41초·출력
# 1,216이고, 1단계 24턴이 필요로 한 판단은 많아야 다섯 번이었다. 앞의 값은 턴마다 한 번만 되돌아보던 때의 사용량에서
# 정한 것이라 두 번이면 다 찼다. 그 30번은 모두 Codex 였다. 같은 날 Claude Opus 로 돈 두 턴은 판단 한 번에 출력 약 8,550·
# 열람 10회를 써서 한 번에 다 찼다. 출력과 열람은 이쪽에 맞춰 세 번을 담는다.)
# (2026-12-24: 입력만 140,000 → 175,000. 출력과 열람을 Opus 의 판단 세 번에 맞춘 뒤에도 입력은 Codex 때 값이라
# 열람 10회짜리 판단 두 번 반이면 다 찼다. 12-22~24 Opus 판단 가운데 열람 10회를 쓴 15번의 입력은 중앙값 136,000·
# 90백분위수 172,258·최대 212,127 이다 — 한 번에 12,000자씩 읽은 원문이 그 호출의 뒤 요청마다 다시 실린다.)
UNIT = {"input": 175000, "output": 9000, "seconds": 80, "reads": 10}
# 2026-12-21~22 의 배정. 그때 시작한 작업을 이어받고, 그때 값으로 한 증액 비교 조건을 재현할 때만 쓴다.
FORMER_UNIT = {"input": 70000, "output": 1000, "seconds": 30, "reads": 3}
# 이어받을 수 있는 앞선 배정 전부.
PRIOR_UNITS = (FORMER_UNIT, {"input": 140000, "output": 2700, "seconds": 80, "reads": 6},
               {"input": 140000, "output": 9000, "seconds": 80, "reads": 10})
# 시작한 판단을 끝낼 몫. 쌍을 미리 예약하지 않는 판본에서 호출마다 적어도 이만큼은 쓰게 한다. 새 판단을 시작할지는
# 남은 배정이 정하고, 넘겨 쓴 양은 그대로 적혀 다음 시작을 막는다. (2026-12-22: 26턴에서 끊긴 판단 가운데 9건이
# 배정 시간이 12~50초 남은 채 시작했다가 도중에 끊겼다. 끊긴 호출은 답도 사용량도 남기지 않아 그 뒤의 판단까지 닫았다.)
FINISH = {"input": 0, "output": 2000, "seconds": 60, "reads": 0}


@contextmanager
def trial(variant):
    """비교 실행의 문맥만 바꾼다. 운영 설정이나 이미 시작된 작업에 쓰지 않는다."""
    if variant not in VARIANTS:
        raise ValueError("알 수 없는 심층 비교 조건")
    token = _TRIAL.set(variant)
    try:
        yield
    finally:
        _TRIAL.reset(token)


def variant_for(policy):
    return _TRIAL.get() or ("paired" if policy == V2 else "current")


def scaled(level, unit):
    return {k: v * (level + 2) if level else 0 for k, v in unit.items()}


def allocation(level, variant="current"):
    raised = variant in ("time", "paired_time", "paired_full")
    result = scaled(level, FORMER_UNIT if raised else UNIT)
    if level and raised:
        result["seconds"] = 60 * (level + 1)
    if level == 3 and variant == "paired_full":
        result.update(input=450000, output=7000, reads=21)
    return result


def empty():
    return dict.fromkeys(UNIT, 0)


def measured(c, k):
    return max(getattr(c.call_metrics, f"total_{k}_tokens", 0), c.call_usage.get(k, 0))


def estimate(provider, prompt, tools, reserve=0):
    from model_request_budget import serialized, check, payload_text
    body = serialized(provider, prompt) + payload_text(tools)
    return check(provider, body, reserve=reserve)["estimated_tokens"]


def required(provider, prompt, reads, forecast, paired):
    size = estimate(provider, prompt, getattr(provider, "tools", []) or [])
    current = dict(input=size, output=400 if reads else 800, seconds=1 if reads else 25, reads=0)
    future = empty()
    if not reads:
        future["input"] = size + 2048
        if paired:
            from supervisor_runtime import TOOL_SCHEMA
            future.update(input=max(future["input"], estimate(provider, forecast, [TOOL_SCHEMA], 800) + 800),
                          output=400, seconds=15)
    elif paired:
        current["seconds"] = 15
    return current, future


def limits(c, left, need, *, paired):
    from providers.base import remaining_turn_tokens, turn_limit_reason, _turn_token_ledger
    import task_tree_budget
    if c.config["budget_mode"] == "hard":
        for k, value in c.model_budget_remaining().items():
            protect = max(0, c.config[f"review_{k}_reserve"] - c.phase_usage.get("review", {}).get(k, 0))
            left[k] = min(left[k], max(0, value - protect))
    tree = task_tree_budget.current()
    quota = remaining_turn_tokens()
    failures = []
    deadline = (_turn_token_ledger.get() or {}).get("deadline")
    if deadline:
        left["seconds"] = min(left["seconds"], deadline - time.monotonic())
    if tree:
        with tree.lock:
            if tree.deadline:
                left["seconds"] = min(left["seconds"], tree.deadline - time.time())
            if tree.reason() or (tree.limit and tree.used + tree.reserved + need["input"] + need["output"] > tree.limit):
                failures.append("tree")
            if tree.limit:
                tree_left = tree.limit - tree.used - tree.reserved
                quota = min(quota, tree_left) if quota is not None else tree_left
    if turn_limit_reason() or (quota is not None and need["input"] + need["output"] > quota):
        failures.append("turn")
    if paired and c.call_deadline - time.monotonic() < (15 if need["seconds"] == 15 else 25):
        failures.append("call_deadline")
    failures.extend(k for k in UNIT if need[k] > left[k])
    return quota, failures


class PairAccounting:
    """상위 턴·트리 관측량은 공급자가 소유한다. 여기에는 심층 몫만 한 번 적는다."""

    def init_pair(self, plan):
        self.variant = plan.get("variant", "paired" if plan.get("policy") == V2 else "current")
        self.pending = empty()
        self.forecast = ""
        self.reusing = False
        self.pair_id = self.call_id = None
        self.stage = self.settlement = "idle"
        self.causes = []
        self.lower = dict(input=0, output=0)
        self.hypotheses = {}
        self.attempted = set()
        self.recovered = set()
        self.read_ids = set()
        self.read_closed = ""

    @property
    def paired(self):
        return self.variant in VARIANTS[2:]

    @property
    def selective(self):
        return self.variant in VARIANTS[3:]

    @property
    def policy(self):
        return V2 if self.paired else V1

    def pair_fields(self):
        return dict(variant=self.variant, pair_id=self.pair_id, call_id=self.call_id, stage=self.stage,
                    settlement=self.settlement, causes=list(self.causes), lower=self.lower.copy(),
                    comparison_reserve=self.pending.copy())

    def recover(self, prior):
        variant = prior.get("variant", "current" if prior.get("policy") == V1 else "paired")
        if (variant not in VARIANTS or prior.get("policy") != (V2 if variant in VARIANTS[2:] else V1)
                or prior.get("allocated") not in (allocation(prior["level"], variant),
                                                  *(scaled(prior["level"], u) for u in PRIOR_UNITS))):
            raise ValueError("인식할 수 없는 심층 정책 또는 잔액")
        if (type(prior["level"]) is not int or prior["level"] < 0
                or any(not isinstance(prior[field][key], (int, float)) or prior[field][key] < 0
                       for field in ("used", "reserved") for key in UNIT)):
            raise ValueError("손상된 심층 잔액")
        self.variant = variant
        self.level, self.ordered = prior["level"], prior["ordered"]
        self.used, self.reserved = prior["used"].copy(), prior["reserved"].copy()
        self.number = prior["number"]
        self.reason = prior.get("reason", "")
        for k in ("call_id", "pair_id", "stage", "lower", "causes", "settlement"):
            if k in prior:
                setattr(self, k, prior[k])
        pending = prior.get("comparison_reserve", empty())
        # 아직 시작하지 않은 대조의 예약만 반납한다. 미확인 호출은 반복하지 않는다.
        if self.paired:
            if any(not 0 <= pending[k] <= self.reserved[k] for k in UNIT):
                raise ValueError("손상된 대조 예약")
            self.reserved = {k: self.reserved[k] - pending[k] for k in UNIT}
            self.attempted = set(prior.get("attempted", []))
            self.recovered = self.attempted.copy()
        self.unknown = prior["unknown"] or any(self.reserved.values())
        if self.unknown:
            self.settlement = "partial" if any(self.lower.values()) else "unknown"
            self.reason = self.reason or "usage_unknown"

    def stop_causes(self, c):
        from providers.base import turn_limit_reason
        reasons = []
        if c.cancelled():
            reasons.append("cancelled")
        if c.finalizing:
            reasons.append("finalizing")
        if limit := turn_limit_reason():
            reasons.append(limit["kind"])
        cond = (getattr(c, "_deep", None) or {}).get("conditions")
        if cond and not c.conditions_valid(cond):
            reasons.append("premise_changed")
        if self.active:
            now = time.monotonic()
            if now >= self.started + self.limit["seconds"]:
                reasons.append("seconds")
            if now >= self.original_deadline:
                reasons.append("call_deadline")
            for k in TOKENS:
                if measured(c, k) >= self.limit[k]:
                    reasons.append(k)
            if self.quota is not None and sum(measured(c, k) for k in TOKENS) >= self.quota:
                reasons.append("parent_tokens")
            if c.config["budget_mode"] == "hard" and not c.model_budget_available():
                reasons.append("hard")
        return reasons

    def begin(self, c, provider, prompt, reads):
        current, future = required(provider, prompt, reads, self.forecast, self.paired)
        need = {k: current[k] + future[k] for k in UNIT}
        with self.lock:
            if self.active or self.unknown or (not reads and any(self.pending.values())):
                raise ValueError("심층 판단 미정산")
            if self.paired and reads and not self.pending["seconds"] and not self.reusing:
                raise ValueError("대조 예약 없음")
            # 대조는 자기 예약을 잔여에 되돌려 실제 크기로 교체한다.
            left = {k: max(0, v - self.used[k]) for k, v in allocation(self.level, self.variant).items()}
            short = []
            if not self.paired:
                short = [] if reads else [k for k in UNIT if need[k] > left[k]]
                left = {k: max(v, FINISH[k]) for k, v in left.items()}
            # 턴·위임 트리·hard 한도는 여기서 다시 줄인다. 끝낼 몫이 상위 한도를 넘지 못한다.
            quota, failures = limits(c, left, need, paired=self.paired)
            failures = list(dict.fromkeys(short + failures))
            if failures:
                self.causes = failures
                self.reason = ",".join(failures)
                raise ValueError("심층 판단 예산 보류 · " + self.reason)
            if not reads:
                self.pair_id = uuid.uuid4().hex
            self.call_id = uuid.uuid4().hex
            self.stage = "comparison" if reads else "independent"
            self.settlement, self.reason, self.causes = "reserved", "", []
            self.lower = dict(input=0, output=0)
            self.read_closed = ""
            self.read_ids = set()
            self.active, self.reserved = True, need
            issue = (getattr(c, "_deep", None) or {}).get("issue")
            if self.paired and issue:
                self.attempted.add(issue)
            self.pending = future if self.paired else empty()
            self.limit = {k: left[k] - self.pending[k] for k in UNIT}
            self.quota = quota - sum(self.pending[k] for k in TOKENS) if quota is not None else None
            from model_context import input_budget
            self.context_limit = input_budget(provider)
            self.started, self.original_deadline = time.monotonic(), c.call_deadline
            c.call_deadline = min(c.call_deadline, self.started + self.limit["seconds"])
            try:
                self.persist()
                c.log("deep.reserved", role="harness", effective=left, **self.snapshot())
            except Exception:
                self.active, self.unknown = False, True
                self.reason = "reservation_failed"
                raise

    def read_limit(self, c, length=0):
        from providers.base import remaining_turn_tokens
        import task_tree_budget
        if self.paired and self.read_closed:
            return self.read_closed
        if not self.active or (self.paired and self.stage != "comparison"):
            return "inactive"
        if self.used["reads"] >= allocation(self.level, self.variant)["reads"]:
            return "reads"
        actual = measured(c, "input")
        if actual + self.reserved["input"] + length > self.limit["input"]:
            return "input"
        # 결론을 쓸 시간과 출력을 남기고 열람을 닫는다.
        if c.call_deadline - time.monotonic() < 30:
            return "conclusion_time"
        if self.limit["output"] - measured(c, "output") < 400:
            return "conclusion_output"
        if self.paired:
            if c.call_tools >= c.config["max_tools_per_call"]:
                return "call_reads"
            next_input = self.reserved["input"] + length + measured(c, "output")
            if next_input > self.context_limit:
                return "context"
            if actual + next_input > self.limit["input"]:
                return "input"
            follow = next_input + 400
            quota = remaining_turn_tokens()
            tree = task_tree_budget.current()
            if ((quota is not None and follow > quota) or
                    (tree and tree.limit and tree.used + tree.reserved + follow > tree.limit)):
                return "parent_tokens"
        return ""

    def read(self, c, length):
        with self.lock:
            reason = self.read_limit(c, length)
            if not 0 < length <= 24000 or reason:
                self.read_closed = reason or "length"
                raise ValueError(f"심층 열람 마감({self.read_closed}). 지금까지의 근거로 판정하고 미확인은 열어 둔다.")
            self.used["reads"] += 1
            self.reserved["input"] += length
            self.persist()

    def finish(self, c, metrics, *, status=None, complete=True, causes=()):
        with self.lock:
            if not self.active:
                return
            self.used["seconds"] = round(self.used["seconds"] + time.monotonic() - self.started, 4)
            self.active = False
            actual = {k: getattr(metrics, f"total_{k}_tokens", 0) for k in TOKENS}
            status = status or ("unsent" if metrics is None else "confirmed" if actual["input"] else "unknown")
            self.settlement = status
            self.causes = list(dict.fromkeys([*self.causes, *causes]))
            self.unknown = status in ("partial", "unknown")
            self.reason = ",".join(self.causes) or ("usage_unknown" if self.unknown else "")
            self.lower = actual
            for k in TOKENS:
                self.used[k] += actual[k]
            if self.unknown:
                self.reserved = {k: max(0, self.reserved[k] - self.pending[k] - actual.get(k, 0))
                                 for k in UNIT}
                self.reserved["seconds"] = 0
                self.pending = empty()
            else:
                if not complete or self.causes:
                    self.pending = empty()
                self.reserved = self.pending.copy()
            try:
                self.persist()
            except Exception:
                self.unknown, self.reason = True, "settlement_failed"
            c.log("deep.settled", role="harness", **self.snapshot())

    def confirm(self, call_id, *, input_tokens, output_tokens):
        """같은 호출의 최종 누적 영수증만 받는다. 캐시 포함 입력이다."""
        with self.lock:
            if (not call_id or call_id != self.call_id or not self.unknown or self.active
                    or self.settlement not in ("partial", "unknown")):
                return False
            totals = dict(input=input_tokens, output=output_tokens)
            if not input_tokens or any(type(v) is not int or v < self.lower[k] for k, v in totals.items()):
                raise ValueError("관측 하한보다 작은 사용량")
            delta = {k: v - self.lower[k] for k, v in totals.items()}
            for k in TOKENS:
                self.used[k] += delta[k]
            self.lower, self.unknown, self.reserved = totals, False, empty()
            self.settlement = "confirmed"
            self.reason = ",".join(self.causes)
            try:
                self.persist()
            except Exception:
                self.unknown, self.reason = True, "settlement_failed"
                raise
            return delta

    def await_receipt(self, c, metrics):
        """다른 스레드에서 도착해도 원래 호출의 상위 원장에만 차액을 기록한다."""
        from providers.base import _turn_token_ledger, _turn_ledger_lock
        import task_tree_budget
        ledger, tree = _turn_token_ledger.get(), task_tree_budget.current()
        original = self.call_id

        def confirm(ident, totals):
            with c.lock:
                if ident != original or totals["cache_read"] < metrics.total_cache_read_tokens:
                    return False
                delta = self.confirm(ident, input_tokens=totals["input"], output_tokens=totals["output"])
                if not delta:
                    return False
                cache = totals["cache_read"] - metrics.total_cache_read_tokens
                metrics.total_cache_read_tokens += cache
                metrics.total_input_tokens += delta["input"]
                metrics.total_output_tokens += delta["output"]
                for k in TOKENS:
                    c.usage[k] += delta[k]
                    c.phase_usage["reflect"][k] += delta[k]
                if ledger is not None:
                    with _turn_ledger_lock:
                        for k in TOKENS:
                            ledger[k] += delta[k]
                        ledger["cache_read"] = ledger.get("cache_read", 0) + cache
                if tree:
                    tree.observe(sum(delta.values()))
                c.log("deep.receipt", role="harness", call_id=ident, delta=delta, cache_read_delta=cache)
                return True

        metrics._confirm_usage = confirm

    def release_comparison(self):
        with self.lock:
            if not self.active and not self.unknown and any(self.pending.values()):
                self.pending, self.reserved = empty(), empty()
                self.persist()
