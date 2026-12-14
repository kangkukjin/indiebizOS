"""Isolated directory and A2A transport tests. No network or home directory writes."""
import json
from unittest.mock import patch

import pytest

import agent_directory as directory


URL = "https://example.org/.well-known/agent-card.json"
CARD = dict(name="Test", version="1", description="test", skills=[{"name": "검사"}],
            supportedInterfaces=[{"url": "https://example.org/a2a", "protocolBinding": "JSONRPC",
                                  "protocolVersion": "0.3"}])
REQ = dict(id=1, request_key="test1", purpose="가상 시험", disclosure="합성", text="synthetic")
ROW = {"이름": "Test", "업무": "중복 검사", "범위": "예시", "지원지역": ["JP"], "요금": "무료",
       "등록정보": "https://example.org", "명함": URL, "확인사항": "", "근거": "자료",
       "시험": [{"날짜": "2026-01-01", "결과": "통과", "입력": "합성"}]}


@pytest.fixture
def call(tmp_path):
    def invoke(op, **kw):
        return directory.run({"op": op, **kw}, tmp_path / "private")

    invoke("import", rows=[ROW])
    with patch.object(directory, "exchange", return_value=CARD):
        invoke("refresh", id=1)
    return invoke


def test_reimport(call):
    a = call("search", query="중복 검사", region="jp", fee="무료")["items"][0]
    assert a["previous"] == 1 and a["requests"] == 0 and a["relation"] == "후보"
    call("edit", id=1, revision=a["revision"], note="테스트 용도", relation="신뢰")
    assert not call("import", rows=[ROW])["added"]
    assert not call("add", card_url=URL.replace("example.org", "EXAMPLE.ORG:443"),
                    name="다른 이름", work="시험")["added"]
    a = call("detail", id=1)
    assert a["name"] == "Test" and a["previous"] == 1 and a["note"] == "테스트 용도"
    with pytest.raises(ValueError):
        call("edit", id=1, revision=1, note="오래된 값")
    assert call("add", contact="other", name="Local", work="다른 경로")["added"]
    assert call("search")["count"] == 2


@pytest.mark.parametrize("bad", ["http://example.org", "https://user@example.org",
                                 "https://example.org:9000", "https://example.org/?key=s"])
def test_invalid_endpoint(bad):
    with pytest.raises(ValueError):
        directory.address(bad)


def test_local_and_cross_host():
    with pytest.raises(ValueError):
        directory.exchange("https://127.0.0.1/")
    for card in (dict(CARD, security=[{"auth": []}]), dict(CARD, supportedInterfaces=[])):
        with pytest.raises(ValueError):
            directory.endpoint(URL, card)
    with pytest.raises(ValueError):
        directory.endpoint("https://elsewhere.example/", CARD)


def approved(call):
    confirmation = call("preview", **REQ)["items"][0]["confirmation"]
    return dict(REQ, confirmation=confirmation, authorization="mock")


def test_stopped_or_paid(call):
    for i, update in enumerate([dict(fee="일부 무료"),
                                dict(fee="무료", note="보류", relation="중지")]):
        call("edit", id=1, revision=i + 2, **update)
        with pytest.raises(ValueError):
            call("preview", **REQ)
    assert call("search")["count"] == 0
    assert call("search", relation="중지")["count"] == 1


def test_changed(call):
    req = approved(call)
    with patch.object(directory, "exchange", return_value=dict(CARD, version="2")) as m:
        with pytest.raises(ValueError):
            call("send", **req)
        assert m.call_count == 1 and call("detail", id=1)["changed"]
    with patch.object(directory, "exchange", side_effect=TimeoutError("timeout")):
        with pytest.raises(TimeoutError):
            call("refresh", id=1)
    a = call("detail", id=1)
    assert a["version"] == "2" and a["problem"] == "timeout" and a["requests"] == 0


def test_unknown_no_resend(call):
    req = approved(call)
    with patch.object(directory, "exchange", side_effect=[CARD, TimeoutError("cut")]) as m:
        assert call("send", **req)["items"][0]["state"] == "unknown"
        assert call("send", **req)["replayed"] and m.call_count == 2
        with pytest.raises(ValueError):
            call("send", **dict(req, text="other"))
        assert m.call_count == 2


def test_delayed_reply_and_experience(call):
    def server(url, payload=None):
        if payload is None:
            return CARD
        task = dict(id="task", kind="task", status=dict(state="submitted"))
        if payload["method"] == "tasks/get":
            task.update(status=dict(state="completed"), artifacts=[
                dict(parts=[dict(kind="data", data={"flag": 1})])])
        return dict(jsonrpc="2.0", id=payload["id"], result=task)

    req = approved(call)
    with patch.object(directory, "exchange", side_effect=server):
        with pytest.raises(ValueError):
            call("send", **dict(req, purpose="바꿈"))
        assert call("send", **req)["items"][0]["state"] == "submitted"
        r = call("poll", request_key="test1")["items"][0]
        assert json.loads(r["result"]) == {"flag": 1}
        assert call("receipt", request_key="test1")["items"][0]["state"] == "received"
        with pytest.raises(ValueError):
            call("poll", request_key="test1")
    for _ in range(2):
        call("record", id=1, request_key="test1", note="직접 대조함")
    a = call("search", query="대조함")["items"][0]
    assert a["reviews"] == a["replies"] == 1 and a["relation"] == "후보"


def test_mismatched_and_failed():
    with pytest.raises(ValueError):
        directory.parse_reply(dict(jsonrpc="2.0", id="bad"), "ok", "")
    assert directory.parse_reply(dict(jsonrpc="2.0", id="ok", error={"code": 42}),
                                 "ok", "")[0] == "rpc_error"
