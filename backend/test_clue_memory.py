"""같은 본체의 두 실행 경로와 출처 보존."""
from contextlib import contextmanager, nullcontext
import json
import threading
from types import SimpleNamespace

import boot_paths  # noqa: F401
import clue_experience
import clue_memory
import execution_turn
import limb_keys
import member_runtime
import principal
import runtime_utils
import thread_context


@contextmanager
def turn(tmp_path, who, task, *, direct=True):
    state = (member_runtime.turn_scope(tmp_path, who.device_id, task, threading.Event(), {})
             if not who.is_owner else nullcontext())
    ai = SimpleNamespace(_provider=SimpleNamespace(tools=[{"name": "execute_ibl"}]))
    runner = SimpleNamespace(ai=ai, _ai_base=SimpleNamespace(_provider=None))
    with principal.narrow(who), thread_context.actor_context(who.key(), task, origin="user"), state:
        token = execution_turn.enter(runner, owner_turn=who.is_owner and direct)
        try:
            yield ai
        finally:
            execution_turn.leave(token)


def test_actual_two_turns_one_lesson(tmp_path, monkeypatch):
    import ibl_registry
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    monkeypatch.setattr(runtime_utils, "in_test_process", lambda: False)
    monkeypatch.setattr(ibl_registry, "load_nodes_installed", lambda: {
        "nodes": {"test": {"actions": {"lookup": {"returns": "items"}}}}})
    record = dict(member_id="min", approved=True, web=True, device_id="phone", key="fake", env={"client": "talk"})
    monkeypatch.setattr(limb_keys, "get_by_device", lambda d: record)
    monkeypatch.setattr(limb_keys, "validate", lambda k: record)
    query = dict(op="search", query="분모 확인")
    raw = {"items": [{"name": "private-canary"}], "total": 10}
    graph = clue_experience.store()
    assert not graph.path.exists()
    who = principal.member("min", 4, "phone")
    with turn(tmp_path, who, "member-task"):
        clue_experience.observe("test", "lookup", raw)
        assert graph.path.exists()
        assert "private-canary".encode() not in graph.path.read_bytes()
        record["approved"] = False
        assert clue_memory.lookup(query)["status"] == "unavailable"
        record["approved"] = True
        member_runtime.current()["cancel"].set()
        assert clue_memory.lookup(query)["status"] == "unavailable"
    assert clue_memory.lookup(query)["status"] == "unavailable"
    with turn(tmp_path, principal.OWNER, "owner-task") as ai:
        dispatch = clue_memory.bind(ai, lambda *a: "normal")
        assert dispatch("read_guide", {}) == "normal"
        assert any(t["name"] == "clue_memory" for t in ai._provider.tools)
        row = json.loads(dispatch("clue_memory", query))["items"][0]
        clue_experience.observe("test", "lookup", raw)
        detail = clue_memory.lookup(dict(op="read", id=row["id"]))
        assert "member:min" not in json.dumps(detail)
        assert len(detail["items"]) == 1
        assert {o.creator for o in graph.origins(row["id"], detail["items"][0]["key"])} == {who.key(), "owner"}
        assert clue_memory.lookup(dict(query, creator="fake"))["status"] == "invalid"
        assert clue_memory.lookup(dict(op="append"))["status"] == "unavailable"
    assert json.loads(dispatch("clue_memory", query))["status"] == "unavailable"
    with turn(tmp_path, principal.OWNER, "scheduler", direct=False):
        assert clue_memory.lookup(query)["status"] == "unavailable"



def test_mcp_and_direct_clue_tools_share_guide_priority():
    import asyncio
    import mcp_server

    tools = asyncio.run(mcp_server.mcp.list_tools())
    description = next(t.description for t in tools if t.name == "clue_memory")
    assert description == clue_memory.schema()["description"]
    assert "가이드를 신뢰해 그 절차부터" in description and "실패 복구" in description


def test_mcp_reentry_uses_live_task_and_exposes_no_origin(tmp_path, monkeypatch):
    import asyncio
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import mcp_server
    from api_ibl import router

    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        monkeypatch.setattr(mcp_server, "_http_identity", lambda _: ("owner", "", "first", ""))
        monkeypatch.setattr(mcp_server, "_post_backend", lambda path, payload, timeout:
                            client.post(path, json=payload).text)

        def search():
            return json.loads(asyncio.run(mcp_server.clue_memory("search", query="대조")))

        assert search()["status"] == "unavailable"
        with turn(tmp_path, principal.OWNER, "first"):
            origin = clue_experience.current_origin()
            clue_experience.store().learn("docs", dict(title="문서 대조", text="셀 너비 유지", source="trial"),
                                          origin=origin, verified={"trial"})
            answer = search()
            assert answer["items"][0]["title"] == "문서 대조"
            assert "owner" not in json.dumps(answer)
            assert client.post("/ibl/clue_memory", json=dict(agent_id="owner", task_id="first",
                               request=dict(op="capture", key="s"))).json()["status"] == "unavailable"
        assert search()["status"] == "unavailable"



def test_clue_mcp_records_only_live_turn_lookups_after_context_loss(tmp_path, monkeypatch):
    import asyncio
    from contextlib import closing
    from contextvars import Context
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import episode_logger as journal
    import mcp_server
    from api_ibl import router

    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    monkeypatch.setattr(journal, "get_base_path", lambda: tmp_path)
    journal._ensure_episode_tables()
    app = FastAPI()
    app.include_router(router)
    task = "clue-mcp-test"
    monkeypatch.setattr("tree_recall.ready_model", lambda **kw: None)
    monkeypatch.setattr(mcp_server, "_http_identity", lambda _: ("owner", "", task, ""))

    with TestClient(app) as client:
        # 실제 MCP는 별도 프로세스다. TestClient에 원 호출자의 ContextVar를 물려주지 않는다.
        def post(path, payload, timeout):
            return Context().run(client.post, path, json=payload).text

        monkeypatch.setattr(mcp_server, "_post_backend", post)

        def call(op, **kwargs):
            return json.loads(asyncio.run(mcp_server.clue_memory(op, **kwargs)))

        with journal.trajectory_scope(task_id=task, episode_id=718) as trace, \
                turn(tmp_path, principal.OWNER, task):
            clue_experience.store().learn("docs", dict(title="비교", text="private-canary", source="trial"),
                                          origin=clue_experience.current_origin(), verified={"trial"})
            result = call("search", query="비교")
            assert len(result["items"]) == 1
            node = result["items"][0]["id"]
            assert call("read", id=node)["items"]
            assert call("expand", id=node)["items"] == []
            assert call("search", query="관측불가")["items"] == []
            assert clue_memory.lookup(dict(op="read", id=node))["items"]
            assert journal.capture_trace() is trace
        assert call("search", query="비교")["status"] == "unavailable"

    with closing(journal._get_db()) as db:
        rows = db.execute("SELECT * FROM trajectory_event WHERE kind='clue.lookup' ORDER BY event_seq").fetchall()
    assert [json.loads(r["data"]) for r in rows] == [
        {"op": "search", "status": "ok", "hits": 1, "semantic_status": "off",
         "complete": True, "truncated": False},
        {"op": "read", "status": "ok", "hits": 1},
        {"op": "expand", "status": "ok", "hits": 0},
        {"op": "search", "status": "ok", "hits": 0, "semantic_status": "unsupported",
         "complete": False, "truncated": False},
        {"op": "read", "status": "ok", "hits": 1},
    ]
    assert {(r["episode_id"], r["task_id"], r["run_id"]) for r in rows} == {(718, task, trace.run_id)}


def test_clue_bridge_isolates_other_trajectory_and_restores_on_error(tmp_path, monkeypatch):
    import episode_logger as journal
    import pytest
    from api_ibl import ClueRequest, clue_memory_bridge

    request = ClueRequest(agent_id="owner", task_id="target", request={"op": "search", "query": "test"})
    with journal.trajectory_scope(task_id="caller") as caller, turn(tmp_path, principal.OWNER, "target"):
        def observe(payload):
            return journal.capture_trace()

        monkeypatch.setattr(clue_memory, "lookup", observe)
        # 턴 생성 때 이웃의 궤적을 물려받았다면 그쪽에 기록하지 않는다.
        assert clue_memory_bridge(request) is None
        assert journal.capture_trace() is caller

        def fail(payload):
            assert journal.capture_trace() is None
            raise RuntimeError("test failure")

        monkeypatch.setattr(clue_memory, "lookup", fail)
        with pytest.raises(RuntimeError, match="test failure"):
            clue_memory_bridge(request)
        assert journal.capture_trace() is caller


def test_conclusion_keeps_its_creator_and_each_premise(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    record = dict(member_id="b", approved=True, web=True, device_id="d", key="fixture", env={"client": "talk"})
    monkeypatch.setattr(limb_keys, "get_by_device", lambda _: record)
    monkeypatch.setattr(limb_keys, "validate", lambda _: record)
    member = principal.member("b", 3, "d")
    first = dict(title="검증", text="신청 완료 뒤에도 확인서가 없는 사례", source="article")
    with turn(tmp_path, member, "first"):
        case = clue_memory.remember(dict(op="capture", key="case", entry=first), evidence={"article"})
        assert case["saved"]
    with turn(tmp_path, principal.OWNER, "second"):
        premise = {k: case[k] for k in ("id", "revision", "event_key")}
        entry = dict(title="검사법", basis="synthesis", scope="증명서 발급", premises=[premise],
                     reason="접수와 발급 시점이 다름", text="발급 여부까지 확인한다")
        conclusion = clue_memory.remember(dict(op="capture", key="rule", entry=entry), evidence=set())
        assert conclusion["saved"]
    with turn(tmp_path, member, "third"):
        link = clue_memory.lookup(dict(op="expand", id=conclusion["id"]))["items"][0]
        assert link["id"] == case["id"]
        assert link["edges"][0]["rel"] == "dependency"
    db = clue_experience.store()
    assert db.origins(case["id"], "case")[0].creator == member.key()
    assert db.origins(conclusion["id"], "rule")[0].creator == "owner"


def test_research_evidence_requires_a_real_read_in_the_current_run(tmp_path, monkeypatch):
    import pytest
    import research_context
    from research_store import ResearchStore
    from research_library import ResearchLibrary

    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    library = ResearchStore(tmp_path, "fixture-project")
    tid = library.create_thread("조사")["id"]
    run, _ = library.begin_run(tid, "비교", "unique")
    ctx = dict(project_uid=library.uid, epoch=library.epoch, thread_id=tid, run_id=run)
    with turn(tmp_path, principal.OWNER, run), research_context.scope(ctx):
        quote = "단서기억 합성 자료입니다"
        receipt = ResearchLibrary(library, tid).capture(quote, title="합성", run=run, paragraphs=[["p1", quote]])
        ref = dict(version_ref=receipt["version_ref"], extraction_revision=1, locator="p1", quote=quote)
        with pytest.raises(ValueError):
            clue_memory.research_source(library, ref)
        with library.connect(True) as db:
            db.execute("INSERT INTO research_access VALUES (?,?,?,?,?)", (run, ref["version_ref"], 1, "p1", quote))
        token = clue_memory.research_source(library, ref)
        assert len(token) == 64
        entry = dict(title="표본", text="합성 표본이 한 건", basis="measured", source=token,
                     scope="합성 첫 쪽", observed_at="2026-01-01T08:00:00+09:00", method="첫 쪽 행 수")
        assert clue_memory.remember(dict(op="capture", key="sample", entry=entry), evidence={token})["saved"]
        assert quote.encode() not in clue_experience.store().path.read_bytes()
        with pytest.raises(ValueError):
            clue_memory.research_source(library, dict(ref, locator="p9"))


def test_recall_policy_does_not_inject_candidates_and_logs_counts_only(tmp_path, monkeypatch):
    import episode_logger
    from ai_agent import AIAgent
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    monkeypatch.setattr(runtime_utils, "in_test_process", lambda: False)
    events, prompts, prepares = [], [], []
    monkeypatch.setattr("clue_vectors.shared.prepare", lambda graph, reader: prepares.append(reader))
    monkeypatch.setattr(episode_logger, "record_trajectory_event",
                        lambda kind, data: events.append((kind, data)))

    def respond(message, **kwargs):
        prompts.append(message)
        return "완료"

    with turn(tmp_path, principal.OWNER, "first") as ai:
        ai._custom_execute_tool = lambda *args: None
        ai._provider.is_ready = True
        ai._provider.process_message = respond
        ai.role = "execution"
        list(AIAgent.process_message_stream(ai, "간단한 질문"))
        assert prompts[-1] == "간단한 질문" and prepares == []
        clue_experience.store().learn("docs", dict(title="위키", text="private-canary", source="trial"),
                                     origin=clue_experience.current_origin(), verified={"trial"})
        list(AIAgent.process_message_stream(ai, "사내 위키를 평가해줘"))
        assert clue_memory.RECALL_GUIDE in prompts[-1] and "private-canary" not in prompts[-1]
        clue_memory.lookup(dict(op="search", query="위키"))
        assert prepares == [principal.OWNER.key()]
        assert ("clue.lookup", {"op": "search", "status": "ok", "hits": 1, "semantic_status": "off",
                                "complete": True, "truncated": False}) in events
        assert "위키" not in str(events)


def test_auto_search_mcp_api_parity_and_cancel(tmp_path, monkeypatch):
    import asyncio
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import mcp_server
    from api_ibl import router
    from clue_vectors import VectorSearch
    from test_clue_vectors import Encoder

    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    graph = clue_experience.store()
    encoder = Encoder()
    graph.semantic = VectorSearch(lambda: encoder)
    monkeypatch.setattr(clue_memory, "store", lambda: graph)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client, turn(tmp_path, principal.OWNER, "direct"):
        graph.learn("배송", dict(title="사례", source="src", text="소포가 안 옴"),
                    origin=clue_experience.current_origin(), verified={"src"})
        monkeypatch.setattr(mcp_server, "_http_identity", lambda _: ("owner", "", "direct", ""))
        monkeypatch.setattr(mcp_server, "_post_backend", lambda path, payload, timeout:
                            client.post(path, json=payload).text)
        query = dict(op="search", query="배송 지연")
        api = clue_memory.lookup(query)
        assert api["items"][0]["match"]["channels"] == ["semantic"]
        assert api == json.loads(asyncio.run(mcp_server.clue_memory(**query)))
        assert clue_memory.lookup(dict(query, mode="lexical"))["status"] == "invalid"
        binding = execution_turn.current()
        original = encoder.encode

        def cancel(*args, **kwargs):
            binding.cancel_check = lambda: True
            return original(*args, **kwargs)

        encoder.encode = cancel
        assert clue_memory.lookup(query)["status"] == "unavailable"
