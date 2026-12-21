"""전송 개시·수락·실제 입력·최종 응답을 각기 다른 사건으로 다룬다."""
import threading
from types import SimpleNamespace

import pytest
import boot_paths  # noqa
import execution_turn
import live_cli
import live_input
import steer_inbox as inbox
import supervision_bus


@pytest.fixture
def channel():
    events = []
    with inbox.task_scope(["agent", "alias"], "task", lambda k, v: events.append((k, v))):
        run = inbox.current_run("agent", "task")
        route = live_input.Route(execution_turn.Binding(None, "agent", "task"), run, "call", "Codex")
        assert run.claim(route)
        session = live_cli.Session(route, ["codex", "exec", "-c", "notify=[]", "-m", "chosen"], ".")
        session.sent = []
        session.send = session.sent.append
        session.ready = True
        session.thread_id, session.turn_id = "th", "turn"
        session.events = events
        yield session
        session.close()


def post(message="첫 번째", **kw):
    return inbox.post("alias", message, "task", require_active=True, **kw)


@pytest.mark.parametrize("reversed_order", [True, False])
def test_same_turn_and_one_consumer(channel, reversed_order):
    s = channel
    assert s.command == ["codex", "app-server", "-c", "notify=[]"]
    assert s.params["model"] == "chosen" and s.params["sandbox"] == "read-only"
    post(request_id="1")
    post("두 번째", request_id="2")
    s.flush()
    assert post(request_id="1") == 2
    with pytest.raises(ValueError):
        post("같은 ID로 다른 지시", request_id="1")
    assert not inbox.drain("agent", "task")
    s.flush()
    sent, = s.sent
    assert sent["method"] == "turn/steer"
    p = sent["params"]
    text = p["input"][0]["text"]
    assert text.index("첫 번째") < text.index("두 번째")
    assert p["expectedTurnId"] == "turn"
    ack = dict(id=sent["id"], result=dict(turnId="turn"))
    item = dict(type="userMessage", clientId=p["clientUserMessageId"])
    observed = dict(method="item/completed", params=dict(threadId="th", turnId="turn", item=item))
    s.codex_event(dict(method="item/started", params=dict(threadId="th", turnId="stale", item=item)))
    assert len(s.events) == 3
    for event in ([observed, ack] if reversed_order else [ack, observed]):
        s.codex_event(event)
    assert not s.pending
    assert not inbox.take_or_seal("alias", "task")
    inbox.complete("agent", "task")
    assert [k for k, v in s.events].count("steer.delivered") == 1
    assert s.events[-1][0] == "steer.completed" and len(s.events[-1][1]["ids"]) == 2


def test_uncertain_never_replays(channel):
    post()
    channel.flush()
    channel.close()
    assert not inbox.drain("alias", "task")
    assert not inbox.take_or_seal("agent", "task")
    assert inbox.uncertain("agent", "task") == 1
    assert channel.events[-1][0] == "steer.uncertain"
    assert not next(iter(channel.pending.values())).mark("delivered")


def test_rejection_only_releases_its_attempt(channel):
    post()
    channel.flush()
    channel.codex_event(dict(id=1, error={"code": -32602}))
    channel.flush()
    assert len(channel.sent) == 1
    assert inbox.take_or_seal("agent", "task") == ["첫 번째"]


@pytest.mark.parametrize("shells", [2, 9])
@pytest.mark.parametrize("reusable", [True, False])
def test_advice_isolated_from_user_and_future_threads(channel, monkeypatch, shells, reusable):
    s = channel
    s.can_inject = not reusable
    from collections import OrderedDict
    advice = dict(id="hint", text="검토 근거", conditions={})
    c = SimpleNamespace(pending=None, finalizing=False, lock=threading.RLock(),
                        log=lambda *a, **kw: None, _language_advice=OrderedDict(review=advice),
                        advice_reservations={}, cancelled=lambda: False, conditions_valid=lambda _: True)
    monkeypatch.setattr(supervision_bus, "current", lambda *a: c)
    for n in range(shells):
        item = dict(type="commandExecution", id=str(n), command="read")
        for kind in ["item/started", "item/completed"]:
            s.codex_event(dict(method=kind, params=dict(threadId="th", turnId="turn", item=item)))
            s.flush()
            assert len(s.sent) == int(not reusable)
    if not reusable:
        assert s.retired and s.sent[0]["method"] == "thread/inject_items"
        assert s.sent[0]["params"]["items"][-1]["output"] == "[감독 조언 · 사용자 조건 안에서 실행자가 선택] 검토 근거"


def test_claude_result_then_replay(channel):
    s = channel
    s.codex = False
    post()
    s.flush()
    s.claude_event(dict(type="result", result="이전"))
    assert s.output.get_nowait()["_intermediate"] and not s.finished
    for uid in ["wrong", s.sent[0]["uuid"]]:
        s.claude_event(dict(type="user", uuid=uid, isReplay=True, message=dict(content="재출력")))
    s.claude_event(dict(type="assistant", message=dict(content=[])))
    s.claude_event(dict(type="result", result="후속"))
    assert s.finished and not s.pending
    assert [k for k, _ in s.events].count("steer.provider_accepted") == 1


def test_terminal_before_ack_waits_for_same_turn(channel):
    import io
    s = channel
    post()
    s.flush()
    msg = dict(type="userMessage", clientId=s.sent[0]["params"]["clientUserMessageId"])
    for item in [msg, dict(type="agentMessage", phase="final_answer", text="후속")]:
        s.incoming.put(dict(method="item/completed", params=dict(threadId="th", turnId="turn", item=item)))
    s.incoming.put(dict(method="turn/completed", params=dict(threadId="th", turn=dict(id="turn", status="completed"))))
    s.incoming.put(dict(id=1, result=dict(turnId="turn")))
    s.sub = SimpleNamespace(close=lambda: None)
    s.proc = SimpleNamespace(stdin=io.StringIO())
    s.pump()
    assert s.finished and not s.pending
    assert s.events[-1][0] == "steer.delivered"


def test_file_change_receipt_preserves_kind(channel):
    s = channel
    item = dict(type="fileChange", id="write", changes=[dict(path="file", kind={"type": "add"})])
    s.codex_event(dict(method="item/completed", params=dict(threadId="th", turnId="turn", item=item)))
    assert s.output.get_nowait()["item"]["changes"] == [dict(path="file", kind="add")]
