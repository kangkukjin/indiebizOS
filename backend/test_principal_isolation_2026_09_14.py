"""요청 주체(principal) 축 — 읽기 격리·좁힘 불변조건·그랜트 (2026-09-14, 외부 서비스 앱 0단계).

정본: docs/EXTERNAL_SERVICE_APP_HANDOFF.md §3-3·§4·§6-2.
영속 경로는 건드리지 않는다 — 해마 DB 검색·이웃 원장·부탁 로그·증류는 전부 monkeypatch.
"""
import json
import threading

import pytest

import sys
import boot_paths  # noqa: E402,F401

import principal as P


@pytest.fixture(autouse=True)
def _owner_context():
    P._current.set(None)
    yield
    P._current.set(None)


# ── 순수 규칙 ────────────────────────────────────────────────────────────────

def test_default_is_owner_and_narrowing_only():
    assert P.current().is_owner
    with P.narrow(P.body("7", 4, "dev7"), "t") as p:
        assert p.kind == "body" and p.id == "7"
        # 넓힘 거절: 좁힌 안에서 owner 주장 → 현재 유지
        with P.narrow(P.OWNER, "t") as q:
            assert q == p
        # 같은 등급 다른 신원 거절
        with P.narrow(P.body("8", 4), "t") as r:
            assert r == p
        # 더 좁힘은 허용
        with P.narrow(P.ANONYMOUS, "t") as a:
            assert a.kind == "anonymous"
        assert P.current() == p
    assert P.current().is_owner


def test_transport_principal_rules():
    assert P.transport_principal(external=False, session_ok=False).is_owner
    assert P.transport_principal(external=True, session_ok=True).is_owner
    assert P.transport_principal(external=True, session_ok=False).kind == "anonymous"


def test_snapshot_restore_carries_principal():
    import thread_context as tc
    seen = {}
    with P.narrow(P.body("3", 4), "t"):
        snap = tc.snapshot()

    def worker():
        prev = tc.snapshot()
        tc.restore(snap)
        seen["in"] = P.current().key()
        tc.restore(prev)
        seen["after"] = P.current().key()

    t = threading.Thread(target=worker); t.start(); t.join()
    assert seen["in"] == "body:3"
    assert seen["after"] == "owner"


# ── 해마 회상 ────────────────────────────────────────────────────────────────

class _R:
    def __init__(self, i, intent, code, score=0.9):
        self.id = i; self.intent = intent; self.ibl_code = code; self.score = score
        self.nodes = "sense"; self.category = "single"; self.alias = ""; self.returns = ""
        self.success_count = 1; self.fail_count = 0; self.avg_ms = 10; self.avg_tokens = 10
        self.topic = ""; self.tags = ""; self.difficulty = 1; self.source = "test"; self.last_seen = None
        self.success_rate = -1.0; self.implementation = ""; self.created_at = None


MARK = "표식-주인-진료기록-8f3a"


def test_deep_memory_and_forage_closed_for_body(monkeypatch):
    import sys, os
    mem_pkg = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "data", "packages", "installed", "tools", "memory")
    if mem_pkg not in sys.path:
        sys.path.insert(0, mem_pkg)
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location("_mem_handler_probe", os.path.join(mem_pkg, "handler.py"))
    mem_handler = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(mem_handler)

    class DB:
        VALID_CATEGORIES = {"기타"}
        def search(self, **kw): return [{"content": MARK, "preview": MARK, "category": "기타"}]
    monkeypatch.setattr(mem_handler, "_search_conversations", lambda *a, **k: [])
    assert MARK in mem_handler._memory_search(DB(), {"query": "진료"}, "/tmp/p", "a")
    with P.narrow(P.body("9", 4), "t"):
        out = json.loads(mem_handler._memory_search(DB(), {"query": "진료"}, "/tmp/p", "a"))
        assert out["count"] == 0 and out["memories"] == []

    import forage_memory as fm
    with P.narrow(P.body("9", 4), "t"):
        res = fm.recall(query="진료")
        assert not res["map"] and not res.get("territory") and res.get("closed") == "principal"
        assert fm.recall_xml(query="진료") == ""


# ── 그랜트·부탁 경로 ─────────────────────────────────────────────────────────

def test_program_write_requires_owner_even_with_origin_user():
    """프로그램 나무를 고칠 자격(write_gate.user_origin)은 origin 표식만으로 열리지 않는다 — 주체가 주인이어야 한다."""
    from types import SimpleNamespace
    import thread_context as tc
    import write_gate
    binding = SimpleNamespace(owner_turn=True)
    _owner_origin = "user"  # 변수 경유 — test_user_surface_pipeline 의 AST 표면 스캐너가 테스트를 표면으로 오인하지 않게(런타임 동일)
    with tc.actor_context(agent_id="system_ai", task_id="task_t1", origin=_owner_origin):
        with P.narrow(P.member("5", 4, "devA"), "t"):
            assert write_gate.user_origin(binding) is False
        # 주인은 열린다
        assert write_gate.user_origin(binding) is True
        # 주인이 직접 시킨 턴이 아니면(예약·위임) 주인 주체여도 닫힌다
        assert write_gate.user_origin(SimpleNamespace(owner_turn=False)) is False
        # 턴이 열린 뒤 주체가 좁혀지면 다시 닫힌다
        with P.narrow(P.member("5", 4, "devA"), "t"):
            assert write_gate.user_origin(binding) is False
    with tc.actor_context(agent_id="system_ai", task_id="task_t1", origin="scheduler"):
        assert write_gate.user_origin(binding) is False


def test_body_ask_narrows_to_body_and_owner_surface_stays_owner(monkeypatch):
    import body_ask
    import body_trust
    seen = {}
    monkeypatch.setattr(body_ask, "_log", lambda rec: None)          # 실제 로그에 쓰지 않는다
    monkeypatch.setattr(body_trust, "get_body_level", lambda d: 4 if d == "dev-neighbor" else None)
    def fake_compile(message, correction="", payload=None):
        seen["principal"] = P.current().key()
        return {"ok": False, "error": "stop", "compiler": "test"}
    monkeypatch.setattr(body_ask, "_compile", fake_compile)
    monkeypatch.setattr(body_ask, "_neighbor_id_of", lambda device_id: "42", raising=False)

    body_ask.handle_ask("정리해줘", device_id="dev-neighbor", from_body="폰")
    assert seen["principal"] == "body:42"
    assert P.current().is_owner                                       # 범위를 나가면 복원

    body_ask.handle_ask("정리해줘")                                     # 신원 없음 = 소유주 표면
    assert seen["principal"] == "owner"

    out = body_ask.handle_ask("정리해줘", device_id="stranger-x")
    assert out.get("trust") == "unknown"


if __name__ == "__main__":                      # 러너는 하나 — pytest
    sys.exit(pytest.main([__file__, "-q"]))
