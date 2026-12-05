"""제시→사용 결합(2026-09-18, 공통 흐름 2단계 ①) — 형식은 공통(recall.used 사건), 해석은 기억별.

무엇을 고정하나:
  ① 공급원마다 제시 id 와 결합 키(join)가 payload 로 나오고, 사건에는 id·건수만 실린다(4KB 절단에 안전).
  ② 심층: 명시 조회(node 아래)=expanded, 증류가 used_at 을 올림=confirmed. 자동 회상은 사용이 아니다.
  ③ 점수·성공률은 여기서 고치지 않는다 — 사용 해석기는 DB 를 쓰지 않는다.
"""
import json
import sqlite3

import pytest
import boot_paths  # noqa: F401

import associative_recall as AR


def _tc(code, ok=True):
    return {"tool_name": "execute_ibl", "input": {"code": code, "edition": 2}, "success": ok}


def test_deep_usage_expanded_by_recall_op_or_confirmed_by_distill():
    join = {"paths": {"7": "여행/속초", "8": "가족/어머니", "9": "블로그"}, "db": ""}
    ev = {"ibl_codes": ['[self:memory]{op: "recall", node: "여행"}', '[self:memory]{op: "search", query: "블로그"}'],
          "response": "", "deep_touched": ["8"]}
    r = AR._used_deep(["7", "8", "9"], join, ev)
    assert r["used"] == ["7", "8"] and r["evidence"] == "confirmed+expanded" and r["opened"] == ["여행"]
    assert AR._used_deep(["9"], join, {"ibl_codes": [], "deep_touched": []})["used"] == []


def test_record_usage_emits_one_event_and_touches_no_store(monkeypatch):
    events = []
    import episode_logger
    monkeypatch.setattr(episode_logger, "record_trajectory_event", lambda kind, data=None: events.append((kind, data)))
    presented = [
        {"source": "recalled_memory", "ids": ["7"], "join": {"paths": {"7": "여행/속초"}}},
        {"source": "world_memory", "ids": ["ortools"], "join": {"names": {"ortools": ["OR-Tools"]}}},
        {"source": "guide_map", "ids": ["x"], "join": {}},          # 해석기 없는 공급원은 사건에 실리지 않는다
    ]
    out = AR.record_usage(presented, tool_calls=[_tc('[self:memory]{op: "recall", node: "여행"}')], response="OR-Tools 로 풉니다")
    assert [o["source"] for o in out] == ["recalled_memory"]  # 해석기가 없는 옛 공급원의 제시는 무시한다
    assert out[0]["used"] == ["7"] and out[0]["evidence"] == "expanded"
    assert events and events[-1][0] == "recall.used" and len(json.dumps(events[-1][1], ensure_ascii=False)) < 4096
    assert AR.record_usage([], tool_calls=[], response="x") == []


def test_usage_payload_carries_join_but_event_carries_ids_only():
    r = AR.Recall(AR.RecallRequest(None, "m", [], "pipeline"))
    r.blocks.append(AR.Block("recalled_memory", "recalled_memory", "<x/>", ids=["1", "2"],
                             join={"paths": {"1": "여행"}}))
    r.blocks.append(AR.Block("guide_map", "guide_map", "<g/>"))
    r.routed = True
    payload = r.usage_payload()
    assert payload == [{"source": "recalled_memory", "ids": ["1", "2"], "join": {"paths": {"1": "여행"}}, "recall_id": r.recall_id}]
    assert all("join" not in p for p in r.presented())


def test_deep_used_at_snapshot(tmp_path):
    db = tmp_path / "m.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE memories (id INTEGER PRIMARY KEY, used_at TEXT)")
    conn.executemany("INSERT INTO memories VALUES (?, ?)", [(1, None), (2, "2026-09-18T10:00:00")])
    conn.commit(); conn.close()
    assert AR.deep_used_at(str(db), ["1", "2"]) == {"1": None, "2": "2026-09-18T10:00:00"}
    assert AR.deep_used_at("", ["1"]) == {} and AR.deep_used_at(str(db), []) == {}


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-q"]))
