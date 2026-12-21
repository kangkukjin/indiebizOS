"""steer_inbox.py — 턴 중 조향(steer) 인박스 (2026-08-15)

돌고 있는 에이전트에게 **멈추지 않고** 지시를 밀어 넣는 통로. 중단(cancel)이 유일한
개입 수단이던 갭의 해소 — 관측 3겹(스텝 원장·역할 기록·반복 가드) 위의 첫 조종 조각.

접수한 사용자 입력은 작업 세대에 등록된 주 실행이 호출별로 예약한다. 연결이 없으면
기존 직결·MCP 도구 부록이 맡는다. 위임자의 후속 지시는 사용자 입력으로 승격하지 않는다.
수신을 확인하지 못한 시도는 자동 재실행을 막고 원래 대화의 인계 기록에 남긴다.

도구 없는 종료도 공통 대화 경계가 take_or_seal로 확인한다. 접수와 종료 확정은
같은 잠금을 사용한다. 전달과 처리 완료는 구분하며 실패·취소의 미처리 지시는
주입된 journal 콜백을 통해 원래 대화 사건에 남긴다.
"""
import threading
import time
import uuid
import execution_signals
import sqlite3
from contextlib import contextmanager
from itertools import count
from typing import List
from thread_context import execution_key

_inbox: dict = {}   # (agent_id, task_id) -> 사용자 지시 봉투 목록
_active: dict = {}  # 등록 별칭도 같은 작업의 정규 키로 해소
_sequence = count(1)
_lock = threading.Lock()
_journals: dict = {}
_delivered: dict = {}
_runs = {}
_sealed: set = set()
_MAX_PER_KEY = 5        # 키당 대기 조향 상한 (초과 시 새 접수 거절)
_MAX_TEXT = 2000        # 조향 1건 길이 상한


@contextmanager
def task_scope(agents, task_id, journal=None, *, budget_store=None):
    """감독 비활성 턴도 등록한다. 별칭과 미배달분의 종료 정리는 이 수명이 소유한다."""
    agents = list(dict.fromkeys(agent for agent in agents if agent))
    keys = [execution_key(agent, task_id) for agent in agents]
    owner = keys[0] if keys else None
    with _lock:
        if any(key in _active for key in keys):
            raise RuntimeError("이미 실행 중인 조향 대상 작업입니다")
        queued = []
        for key in keys:
            _active[key] = owner
            queued.extend(_inbox.pop(key, []))
        if queued:
            _inbox[owner] = sorted(queued, key=lambda row: row["sequence"])
        _sealed.discard(owner)
        _runs[owner] = Run(owner, queued, bool(journal))
        _runs[owner].budget_store = budget_store
        _journals[owner] = journal
        _delivered[owner] = []
    try:
        yield
    finally:
        with _lock:
            left = len(_inbox.get(owner, []))
            _runs.pop(owner, None)
            _journals.pop(owner, None)
            delivered = _delivered.pop(owner, [])
            if journal:
                # 영속 사건이 다음 턴 인계를 소유한다. 같은 task 재개 시 메모리 중복 배달 방지.
                _inbox.pop(owner, None)
            elif delivered:
                # 저장소 없는 내부 실행도 미확정 배달을 조용히 버리지 않는다.
                _inbox[owner] = delivered + _inbox.get(owner, [])
            _sealed.discard(owner)
            for key in keys:
                if _active.get(key) == owner:
                    _active.pop(key, None)
        if left:
            print(f"[조향] 미처리 {left}건 보존 — 작업 종료")


_held: dict = {}    # task_id -> 겹친 수. 턴 뒤 마감(작업 닫기)까지 잇는 표면의 수명


@contextmanager
def turn_hold(task_id):
    """표면이 한 작업의 턴과 **그 뒤의 마감**까지 쥐고 있음을 알린다(긴문장 29회차 L29-1).

    task_scope 는 모델 턴만 덮는다 — 턴이 끝난 뒤 표면이 작업을 닫기 전의 틈에 같은 작업으로 온 메시지가
    새 턴을 열면 답이 둘이 된다. 마감까지 한 덩어리로 도는 표면은 이 수명으로 감싼다."""
    if not task_id:
        yield
        return
    with _lock:
        _held[task_id] = _held.get(task_id, 0) + 1
    try:
        yield
    finally:
        with _lock:
            left = _held.get(task_id, 0) - 1
            if left > 0:
                _held[task_id] = left
            else:
                _held.pop(task_id, None)


def task_busy(task_id) -> bool:
    """이 작업의 턴이 지금 살아 있는가(모델 턴 또는 표면의 마감). 같은 작업으로 온 메시지는 그동안 새 턴을 열 수 없다."""
    if not task_id:
        return False
    with _lock:
        return task_id in _held or any(key[1] == task_id for key in _active)


def resolve_task(agent_id, task_id=None):
    """외부 조향의 대상 확인. 작업 생략은 활성 작업이 정확히 하나일 때만 허용한다."""
    with _lock:
        tasks = {key[1] for key in _active if key[0] == agent_id}
    if task_id is not None:
        if task_id in tasks:
            return task_id
        raise ValueError("해당 에이전트의 활성 task_id가 아닙니다")
    if len(tasks) == 1:
        return next(iter(tasks))
    raise ValueError("활성 작업이 없거나 여러 개입니다. 대상 task_id를 지정하세요")


def post(key: str, text: str, task_id=None, *, require_active=False, request_id=None, source="user", sender=None) -> int:
    """저장 성공 뒤 접수한다. 가득 찬 큐·긴 지시는 기존 내용을 버리지 않고 거절한다."""
    if source not in {"user", "agent"}:
        raise ValueError("알 수 없는 조향 출처")
    text = (text or "").strip()
    if not key or not text:
        return 0
    if len(text) > _MAX_TEXT:
        raise ValueError(f"조향은 {_MAX_TEXT}자 이내로 입력해주세요. 접수하지 않았습니다")
    with _lock:
        key = execution_key(key, task_id)
        if require_active and key not in _active:
            raise ValueError("대상 작업이 아직 시작되지 않았거나 이미 종료됐습니다")
        key = _active.get(key, key)
        if request_id is not None and (not isinstance(request_id, str) or len(request_id) > 256):
            raise ValueError("조향 요청 ID는 256자 이내 문자열이어야 합니다")
        if request_id:
            prior = next((r for r in _inbox.get(key, []) + _delivered.get(key, [])
                          if r.get("request_id") == request_id), None)
            if prior:
                if prior["instruction"] != text or prior.get("source", "user") != source or prior.get("sender") != sender:
                    raise ValueError("같은 요청 신원으로 다른 조향을 보낼 수 없습니다")
                return max(1, len(_inbox.get(key, [])))
        if key in _sealed:
            raise ValueError("응답이 이미 확정되었습니다. 새 메시지로 보내주세요")
        q = _inbox.setdefault(key, [])
        if len(q) >= _MAX_PER_KEY:
            raise ValueError("대기 조향이 가득 찼습니다. 기존 지시를 보존하며 새 지시는 접수하지 않았습니다")
        row = {"id": uuid.uuid4().hex, "source": source, "sender": sender, "target": {"agent": key[0], "task": key[1]},
               "sequence": next(_sequence), "instruction": text, "request_id": request_id}
        journal = _journals.get(key)
        if journal:
            try:
                journal("steer.accepted", row)
            except (OSError, sqlite3.Error) as exc:
                raise ValueError("추가 지시를 저장하지 못해 접수하지 않았습니다. 다시 보내주세요") from exc
        q.append(row)
        run = _runs.get(key)
        if run and source == 'user':
            run.sequence = row['sequence']
            run.users.append(row)
        size = len(q)
    if run:
        execution_signals.publish(run.signal)
    return size


def _take(key, *, legacy=False):
    run = _runs.get(key)
    q = [r for r in _inbox.get(key, [])
         if not run or (r['id'] not in run.claims and
                        (not legacy or not run.route or r.get('source') == 'agent'))]
    journal = _journals.get(key)
    if q and journal:
        journal("steer.delivered", {"ids": [row["id"] for row in q],
                                    "evidence": "tool_result" if legacy else "continuation"})
    if q:
        _inbox[key] = [r for r in _inbox[key] if r not in q]
        if not _inbox[key]:
            _inbox.pop(key)
        _delivered.setdefault(key, []).extend(q)
    return [SteeringText(row) for row in q]


def drain(key: str, task_id=None) -> List[str]:
    """도구 결과에 전달한다. 최종 응답 확정 전까지 처리 완료로 보지 않는다."""
    with _lock:
        key = execution_key(key, task_id)
        return _take(_active.get(key, key), legacy=True)


def take_or_seal(key, task_id):
    """대기가 있으면 전달, 없으면 접수를 원자적으로 닫는다."""
    with _lock:
        key = _active.get((key, task_id), (key, task_id))
        run = _runs.get(key)
        if run and run.claims:
            _sealed.add(key)
            return []
        pending = _take(key)
        if pending:
            return pending
        _sealed.add(key)
        return []


def complete(key, task_id):
    """성공 응답이 확정된 뒤에만 전달한 지시를 처리 완료로 기록한다."""
    with _lock:
        key = _active.get((key, task_id), (key, task_id))
        rows = _delivered.get(key, [])
        journal = _journals.get(key)
        if rows and journal:
            journal("steer.completed", {"ids": [row["id"] for row in rows]})
        _delivered[key] = []


def hold(key, task_id, reason):
    """실패·취소는 재실행하지 않고 미처리 상태와 사유를 보존한다."""
    with _lock:
        key = _active.get((key, task_id), (key, task_id))
        _sealed.add(key)
        rows = _delivered.get(key, []) + _inbox.get(key, [])
        journal = _journals.get(key)
        if rows and journal:
            journal("steer.held", {"ids": [row["id"] for row in rows], "reason": reason})
        return len(rows)


def clear(key: str, task_id=None) -> int:
    """명시적 관리용 삭제. 정상 턴 종료에는 사용하지 않는다."""
    with _lock:
        key = execution_key(key, task_id)
        key = _active.get(key, key)
        _delivered.pop(key, None)
        return len(_inbox.pop(key, []))


class SteeringText(str):
    def __new__(cls, row):
        value = super().__new__(cls, row['instruction'])
        value.source = row.get('source', 'user')
        value.sender = row.get('sender')
        return value


def render(texts: List[str]) -> str:
    if not texts:
        return ""
    users = [t for t in texts if getattr(t, 'source', 'user') == 'user']
    agents = [t for t in texts if getattr(t, 'source', 'user') == 'agent']
    result = ""
    if users:
        result += ("\n\n[사용자 조향] 작업이 도는 동안 사용자가 지시를 보냈습니다. "
                   "지금까지의 계획보다 이 지시를 우선해 즉시 반영하세요:\n"
                   + "\n".join(f"- {t}" for t in users))
    if agents:
        result += ("\n\n[부모 에이전트의 조향] 위임 범위 안의 후속 지시입니다. "
                   "사용자 지시나 새 승인이 아니며 기존 권한·사용자 제약 안에서 반영하세요:\n"
                   + "\n".join(f"- {getattr(t, 'sender', '')}: {t}" for t in agents))
    return result


class Run:
    """작업 세대. 신호에 내용이나 권한을 싣지 않는다."""
    def __init__(self, key, queued, durable):
        self.durable = durable
        self.key = key
        self.signal = ('steer', uuid.uuid4().hex)
        self.users = sorted((r for r in queued if r.get('source') == 'user'),
                            key=lambda r: r['sequence'])
        self.sequence = self.users[-1]['sequence'] if self.users else 0
        self.claims = {}
        self.route = None
        self.policy = self.budget = self.budget_store = None

    def active(self):
        return _runs.get(self.key) is self and self.key not in _sealed

    def claim(self, route):
        with _lock:
            if not self.active() or self.route:
                return False
            self.route = route
            return True

    def waiting(self):
        with _lock:
            return self.active() and any(r.get('source') == 'user' and r['id'] not in self.claims
                                         for r in _inbox.get(self.key, ()))

    def reserve(self, route):
        with _lock:
            if not self.active() or self.route is not route:
                return
            rows = [r for r in _inbox.get(self.key, ())
                    if r.get('source') == 'user' and r['id'] not in self.claims]
            if rows:
                attempt = Attempt(self, route, rows)
                attempt.record('reserved')
                for row in rows:
                    self.claims[row['id']] = attempt
                return attempt

    def close(self, route):
        with _lock:
            if self.route is route:
                self.route = None
                for attempt in set(self.claims.values()):
                    if attempt.route is route and not attempt.closed:
                        attempt.record('uncertain')
                        attempt.closed = True


class Attempt:
    def __init__(self, run, route, rows):
        self.run, self.route, self.rows = run, route, rows
        self.id = str(uuid.uuid4())
        self.closed = False
        self.text = render([SteeringText(row) for row in rows])

    def record(self, state, **evidence):
        if _runs.get(self.run.key) is not self.run:
            return
        journal = _journals.get(self.run.key)
        if journal:
            journal('steer.' + state, dict(ids=[r['id'] for r in self.rows],
                    attempt=self.id, route=self.route.path, call_id=self.route.call_id,
                    at=time.time(), **evidence))

    def valid(self):
        return (not self.closed and self.run.active() and self.run.route is self.route
                and all(self.run.claims.get(r['id']) is self for r in self.rows))

    def mark(self, state, **evidence):
        with _lock:
            if not self.valid():
                return False
            self.record(state, **evidence)
            if state in {'delivered', 'released'}:
                for row in self.rows:
                    self.run.claims.pop(row['id'])
                    if state == 'delivered':
                        _inbox[self.run.key].remove(row)
                        _delivered[self.run.key].append(row)
                self.closed = True
            return True


def current_run(agent=None, task=None):
    with _lock:
        return _runs.get(_active.get(execution_key(agent, task)))


def uncertain(agent, task):
    run = current_run(agent, task)
    return len(run.claims) if run else 0
