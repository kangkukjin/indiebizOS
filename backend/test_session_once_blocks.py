"""이어지는 세션에 한 번만 싣는 구획 — 바뀌지 않은 글을 턴마다 다시 보내지 않는다 (2026-11-29).

실측: 손발 목록(약 3천 자)은 요청과 무관하게 같은 글인데 턴마다 사용자 메시지 앞에 붙어 갔다. CLI 세션은 앞 턴의
메시지를 그대로 들고 있으므로 4턴짜리 세션에 같은 구획이 4번 쌓였다(세션 기록으로 확인: 4턴 12,501자).

지키는 계약:
  ① 정책 표가 정본이다 — 어느 구획이 대상인지는 associative_recall.SOURCES 의 once 가 정한다.
  ② 재개하는 세션에 같은 글이 이미 실렸을 때만 한 줄로 바꾼다. 한 글자라도 다르면 온전히 싣는다.
  ③ 세션이 새로 열리거나(세션 ID 가 다름) 압축되면 다시 온전히 싣는다.
  ④ 줄이는 일이 실패해도 턴은 온전한 글로 돈다.

실행: .venv/bin/python -m pytest backend/test_session_once_blocks.py
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boot_paths  # noqa: E402,F401

from providers import cli_provider  # noqa: E402
from providers.cli_sessions import (  # noqa: E402
    CliSessionStore, _SESSION_STORES, block_digests, clear_sessions_for_agent, omit_delivered)
from test_cli_stream_deadline import _FakeCli, _make  # noqa: E402

TAGS = ("connected_limbs",)                                   # 순수 함수 시험이 대상으로 삼는 구획 하나
ONCE = ("guide_map", "connected_limbs", "decision_ledger")    # 정책 표가 켠 구획(주입 순서)


def block(*names):
    rows = "\n".join(f'  <limb name="{n}" device_id="{n}-id">거실</limb>' for n in names)
    return f"<connected_limbs note='소개'>\n{rows}\n</connected_limbs>"


def turn(names, request, ledger="판정"):
    return ('<turn_context note="이번 턴 한정 부속 참고 정보.">\n<execution_memory>회상</execution_memory>\n'
            '<guide_map>목차</guide_map>\n' + block(*names)
            + f"\n<decision_ledger>{ledger}</decision_ledger>\n</turn_context>\n" + request)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_provider, "_data_dir", lambda: tmp_path)
    made = CliSessionStore("fakeonce", "FakeOnce")
    yield made
    _SESSION_STORES.remove(made)


def test_policy_table_names_the_blocks():
    import associative_recall as recall
    # 요청과 무관하게 같은 글이 실리는 세 구획. 요청에 따라 달라지는 회상(해마·심층 선택·일화)은 대상이 아니다.
    assert recall.session_once_tags() == ONCE
    assert [s.name for s in recall.SOURCES if s.once] == list(ONCE)
    assert cli_provider.CliSubprocessProvider._session_once_tags() == ONCE


def test_unchanged_block_becomes_one_line_and_everything_else_is_untouched():
    message = turn(["본체", "폰"], "안방에 음악 틀어줘")
    delivered = block_digests(message, TAGS)
    assert set(delivered) == {"connected_limbs"}
    sent, omitted = omit_delivered(message, TAGS, delivered)
    assert omitted == [{"tag": "connected_limbs", "chars": len(block("본체", "폰")),
                        "sent_chars": len(sent) - (len(message) - len(block("본체", "폰")))}]
    assert 'name="폰"' not in sent and '<connected_limbs unchanged="session">' in sent
    # 구획 밖의 글은 한 글자도 바뀌지 않는다.
    head, tail = message.split(block("본체", "폰"))
    assert sent.startswith(head) and sent.endswith(tail)
    assert "<guide_map>목차</guide_map>" in sent and "<decision_ledger>판정</decision_ledger>" in sent


def test_any_difference_or_missing_record_sends_the_full_block():
    message = turn(["본체", "폰"], "요청")
    assert omit_delivered(message, TAGS, {}) == (message, [])
    assert omit_delivered(message, TAGS, block_digests(turn(["본체"], "요청"), TAGS)) == (message, [])
    assert omit_delivered(message, (), block_digests(message, TAGS)) == (message, [])     # 대상 태그가 없으면 그대로
    # 같은 태그가 두 번 나오면 어느 것이 그 구획인지 알 수 없으므로 건드리지 않는다.
    doubled = message + "\n" + block("본체", "폰")
    assert block_digests(doubled, TAGS) == {} and omit_delivered(doubled, TAGS, block_digests(message, TAGS))[1] == []


def test_record_belongs_to_one_cli_session(store):
    digests = block_digests(turn(["본체"], "요청"), TAGS)
    store.record_blocks("worker", "S1", digests)
    assert store.delivered_blocks("worker", "S1") == digests
    assert store.delivered_blocks("worker", "S2") == {}          # 세션이 바뀌면 앞의 사본은 없다
    assert store.delivered_blocks("other", "S1") == {} and store.delivered_blocks("", "S1") == {}
    store.record_blocks("worker#abc", "S9", digests)             # 공급자가 파생한 열쇠
    assert store.clear_blocks("worker") == 2
    assert store.delivered_blocks("worker", "S1") == {} and store.delivered_blocks("worker#abc", "S9") == {}
    store.record_blocks("worker", "S1", digests)
    store.save_map({"worker": "S1"})
    assert clear_sessions_for_agent("worker")["ok"]              # '새 세션'은 구획 기록도 지운다
    assert store.delivered_blocks("worker", "S1") == {}


class _EchoCli(_FakeCli):
    """받은 프롬프트를 그대로 돌려주고 세션 ID 를 알리는 가짜 CLI."""
    SESSION = "S1"

    @property
    def CHILD_CODE(self):
        return ("import json,sys; print(json.dumps({'type':'session','id':%r})); "
                "print(json.dumps({'type':'text','content':sys.stdin.read()}))" % self.SESSION)

    def _capture_session_id(self, event):
        return event.get("id") if event.get("type") == "session" else None


def _send(provider, message, history):
    events = list(provider.process_message_stream(message, history=history))
    assert not [e for e in events if e["type"] == "error"], events
    return "".join(e.get("content", "") for e in events if e["type"] == "text")


def test_resumed_session_gets_the_block_once_until_it_changes_or_the_session_is_lost(store, monkeypatch):
    provider = _make(_EchoCli, disable_session_persistence=False)
    provider.SESSION_STORE = store
    monkeypatch.setattr(provider, "_get_session_key", lambda: "worker")
    earlier = [{"role": "user", "content": "앞선 요청"}]

    first = _send(provider, turn(["본체", "폰"], "첫 요청"), [])
    assert block("본체", "폰") in first                                   # 새 세션: 온전히
    assert store.load_map() == {"worker": "S1"} and store.delivered_blocks("worker", "S1")

    second = _send(provider, turn(["본체", "폰"], "둘째 요청"), earlier)
    # 이어지는 세션, 같은 글: 세 구획이 각각 한 줄이 된다. 요청에 따라 달라지는 회상과 요청문은 그대로다.
    assert 'name="폰"' not in second and "목차" not in second and "판정" not in second
    assert all(f'<{tag} unchanged="session">' in second for tag in ONCE)
    assert "둘째 요청" in second and "<execution_memory>회상</execution_memory>" in second

    third = _send(provider, turn(["본체", "폰", "TV"], "셋째 요청"), earlier)
    assert block("본체", "폰", "TV") in third                             # 글이 바뀐 구획만 온전히
    assert "목차" not in third and "판정" not in third
    fourth = _send(provider, turn(["본체", "폰", "TV"], "넷째 요청"), earlier)
    assert 'name="TV"' not in fourth and 'unchanged="session"' in fourth  # 바뀐 글이 실린 뒤로는 다시 한 줄

    # 요청 낱말이 걸려 상세가 붙은 결정 원장은 다른 글이다 — 온전히 간다. 그 다음 턴의 평소 원장도 온전히 간다:
    # 한 줄이 가리키는 것은 마지막으로 온전히 실린 글인데 그것이 상세 붙은 판이기 때문이다. 그 뒤로 다시 한 줄이다.
    matched = _send(provider, turn(["본체", "폰", "TV"], "스코핑", ledger="판정 + 상세"), earlier)
    assert "<decision_ledger>판정 + 상세</decision_ledger>" in matched and 'name="TV"' not in matched
    plain = _send(provider, turn(["본체", "폰", "TV"], "다음"), earlier)
    assert "<decision_ledger>판정</decision_ledger>" in plain and "목차" not in plain
    settled = _send(provider, turn(["본체", "폰", "TV"], "그 다음"), earlier)
    assert "판정" not in settled and '<decision_ledger unchanged="session">' in settled

    provider._note_compaction({"trigger": "auto"})                        # 압축: 앞 턴의 사본을 믿을 수 없다
    assert store.delivered_blocks("worker", "S1") == {}
    fifth = _send(provider, turn(["본체", "폰", "TV"], "다섯째 요청"), earlier)
    assert block("본체", "폰", "TV") in fifth and "목차" in fifth and "판정" in fifth

    provider.SESSION = "S2"
    sixth = _send(provider, turn(["본체", "폰", "TV"], "여섯째 요청"), [])  # 이력 없이 새 세션: 온전히
    assert block("본체", "폰", "TV") in sixth and store.load_map() == {"worker": "S2"}
    assert store.delivered_blocks("worker", "S1") == {} and store.delivered_blocks("worker", "S2")


def test_compaction_inside_a_turn_is_not_recorded_as_delivered(store, monkeypatch):
    class Compacting(_EchoCli):
        def _capture_session_id(self, event):
            if event.get("type") == "session":
                self._note_compaction({"trigger": "auto"})   # 이 턴의 메시지도 요약됐을 수 있다
            return super()._capture_session_id(event)

    provider = _make(Compacting, disable_session_persistence=False)
    provider.SESSION_STORE = store
    monkeypatch.setattr(provider, "_get_session_key", lambda: "worker")
    assert block("본체") in _send(provider, turn(["본체"], "요청"), [])
    assert store.load_map() == {"worker": "S1"} and store.delivered_blocks("worker", "S1") == {}
    assert block("본체") in _send(provider, turn(["본체"], "다음 요청"), [{"role": "user", "content": "요청"}])


def test_a_store_that_cannot_answer_never_breaks_the_turn(store, monkeypatch):
    provider = _make(_EchoCli, disable_session_persistence=False)
    provider.SESSION_STORE = store
    monkeypatch.setattr(provider, "_get_session_key", lambda: "worker")
    _send(provider, turn(["본체"], "요청"), [])
    monkeypatch.setattr(store, "delivered_blocks", lambda *a: (_ for _ in ()).throw(OSError("읽기 실패")))
    monkeypatch.setattr(store, "record_blocks", lambda *a: (_ for _ in ()).throw(OSError("쓰기 실패")))
    again = _send(provider, turn(["본체"], "다음 요청"), [{"role": "user", "content": "요청"}])
    assert block("본체") in again and "다음 요청" in again


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
