"""실행기억 주제 트리(hippo_tree) — 문서 정본·색인 동기화·지도·배치 회귀 시험 (2026-09-03).

임시 DB(같은 스키마)와 임시 문서 폴더만 만진다 — 실 해마·임베딩 무접촉.
"""
import json
import os
import sqlite3
import sys
from datetime import datetime

import pytest

sys.path.insert(0, __file__.rsplit('/', 1)[0])
import boot_paths  # noqa: F401


def _mk_db(path):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE ibl_examples (
            id INTEGER PRIMARY KEY AUTOINCREMENT, intent TEXT NOT NULL, ibl_code TEXT NOT NULL,
            nodes TEXT DEFAULT '', alias TEXT DEFAULT '', category TEXT DEFAULT 'single', difficulty INTEGER DEFAULT 1,
            source TEXT DEFAULT 'synthetic', success_count INTEGER DEFAULT 0, fail_count INTEGER DEFAULT 0,
            avg_ms REAL DEFAULT -1.0, avg_tokens REAL DEFAULT -1.0, tags TEXT DEFAULT '',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    """)
    from ibl_example_index import ensure_current_examples
    ensure_current_examples(conn)
    conn.commit(); conn.close()


def _add(db, intent, code, topic="", ok=0):
    from ibl_edition import explicit_source
    code = explicit_source(code, 2)
    now = datetime.now().isoformat()
    conn = sqlite3.connect(db)
    try:
        conn.execute("SELECT topic FROM ibl_examples LIMIT 1")
    except sqlite3.OperationalError:
        conn.execute("ALTER TABLE ibl_examples ADD COLUMN topic TEXT DEFAULT ''")
    cur = conn.execute("INSERT INTO ibl_examples (intent, ibl_code, success_count, created_at, updated_at, topic, executable) VALUES (?,?,?,?,?,?,1)",
                       (intent, code, ok, now, now, topic))
    conn.commit(); conn.close()
    return cur.lastrowid


@pytest.fixture
def env(tmp_path, monkeypatch):
    import hippo_tree as HT
    import ibl_usage_db as mod
    db = str(tmp_path / "usage.db"); _mk_db(db)
    monkeypatch.setattr(HT, "DOC_DIR", str(tmp_path / "tree"))
    monkeypatch.setattr(HT, "GUIDE_DB_PATH", str(tmp_path / "guide_db.json"))   # 기본=씨앗 없음
    monkeypatch.setattr(HT, "_default_db_path", lambda: db)
    monkeypatch.setattr(mod, "DB_PATH", db)
    monkeypatch.setattr(mod.IBLUsageDB, "_instance", None)
    monkeypatch.setattr(mod.IBLUsageDB, "_index_single", lambda *a, **k: None)
    return HT, db


def test_guide_seed_from_guide_db_when_doc_has_no_line(env, tmp_path):
    """씨앗(2026-09-03): 가지 문서는 몸-사적이라 빈 몸의 지도에 가이드가 없다 — guide_db.json 의
    topic 이 껍데기·지도·회상의 guide 를 채운다. 문서의 guide: 줄은 덧붙이고 순서를 정할 뿐이다."""
    HT, db = env
    (tmp_path / "guide_db.json").write_text(json.dumps({"guides": [
        {"id": "a", "name": "A", "file": "a.md", "topic": "부동산"},
        {"id": "b", "name": "B", "file": "b.md", "topic": "부동산"},
        {"id": "c", "name": "C", "file": "c.md", "topic": "표 다루기"},
    ]}, ensure_ascii=False))
    _add(db, "실거래가 조회", '[sense:realty]{source: "molit"}', "부동산", ok=1)
    _add(db, "가격순 정렬", '[table:sort]{by: "price"}', "표 다루기")
    HT.refresh_all(db)
    assert HT.guide_of(HT.doc_path("부동산")) == "a.md, b.md", "껍데기 guide: 줄 = 씨앗"
    assert "부동산 (1)" in HT.map_text(db) and "guide: a.md, b.md" in HT.map_text(db)
    # 문서의 guide: 줄은 덧붙일 뿐 — 등록된 가이드(c.md)는 줄에서 빠져도 지도·회상에 남는다(합침, 2026-11-26)
    p = HT.doc_path("표 다루기"); t = _read(p).replace("guide: c.md", "guide: mine.md"); open(p, "w").write(t)
    assert HT.recall("표 다루기", db)["guide"] == "mine.md, c.md"
    assert "- 표 다루기: mine.md, c.md" in HT.guide_map_text()
    assert HT.guide_links()["표 다루기"]["seeded"] == ["c.md"]
    # 문서에 줄이 아예 없어도 지도·회상은 씨앗으로 채운다
    p2 = HT.doc_path("부동산"); open(p2, "w").write(_read(p2).replace("guide: a.md, b.md\n", ""))
    assert HT.guide_of(p2) == "" and HT.recall("부동산", db)["guide"] == "a.md, b.md"
    assert "guide: a.md, b.md" in HT.map_text(db)


def test_guide_registered_after_branch_line_still_reaches_the_map(env, tmp_path, monkeypatch):
    """2026-11-26: 가지 문서의 guide: 줄은 껍데기를 만들 때 등록부에서 한 번 베껴질 뿐 갱신되지 않는다 —
    그 뒤 같은 가지에 등록한 가이드가 지도에서 빠지면 안 된다(등록 104편 중 19편이 빠져 있던 결함)."""
    HT, db = env
    reg = tmp_path / "guide_db.json"
    reg.write_text(json.dumps({"guides": [{"id": "a", "file": "a.md", "topic": "부동산"}]}, ensure_ascii=False))
    _add(db, "실거래가 조회", '[sense:realty]{source: "molit"}', "부동산", ok=1)
    HT.refresh_all(db)
    assert HT.guide_of(HT.doc_path("부동산")) == "a.md"
    reg.write_text(json.dumps({"guides": [{"id": "a", "file": "a.md", "topic": "부동산"},
                                          {"id": "b", "file": "b.md", "topic": "부동산"}]}, ensure_ascii=False))
    monkeypatch.setattr(HT, "_seed_cache", (-1.0, {}))          # 같은 순간에 다시 써도 등록부를 새로 읽게
    assert HT.guide_of(HT.doc_path("부동산")) == "a.md", "줄 자체는 그대로다"
    assert HT.guide_map_text() == "- 부동산: a.md, b.md"
    assert HT.guide_links()["부동산"] == {"guide": "a.md, b.md", "source": "tree", "seeded": ["b.md"]}
    assert HT.recall("부동산", db)["guide"] == "a.md, b.md"
    # 줄에 이미 있는 이름은 겹쳐 싣지 않는다 — 순서와 덧붙임은 문서가 정한다
    assert HT.merge_guides("`b.md`, x.md", "a.md, b.md") == ("b.md, x.md, a.md", ["a.md"])
    assert HT.merge_guides("", "a.md") == ("a.md", ["a.md"]) and HT.merge_guides("x.md", "") == ("x.md", [])


def _read(p):
    return open(p, encoding="utf-8").read()


def test_empty_body_map_includes_guide_topics_without_writing_memory(env, tmp_path):
    HT, db = env
    (tmp_path / "guide_db.json").write_text(json.dumps({"guides": [
        {"file": "new.md", "name": "새 가이드", "topic": "새 주제"},
    ]}, ensure_ascii=False))
    assert "새 주제 (0) · guide: new.md" in HT.map_text(db)
    assert not (tmp_path / "tree").exists()
    assert HT.topic_counts(db) == {}


def test_refresh_renders_topic_doc_and_map(env):
    HT, db = env
    a = _add(db, "부동산 실거래가를 조회", '[sense:realty]{source: "molit", region: "오송"}', "부동산", ok=3)
    _add(db, "결과를 가격순 정렬", '[table:sort]{by: "price"}', "표 다루기")
    HT.refresh_all(db)
    doc = HT.doc_path("부동산")
    text = _read(doc)
    assert 'topic="부동산"' in text and f"‹#{a} · ✓3/✗0" in text and "[sense:realty]" in text
    assert "table:sort" not in text
    m = HT.map_text(db)
    assert "- 부동산 (1)" in m and "- 표 다루기 (1)" in m and "sense:realty" not in m


def test_doc_edit_syncs_update_delete_insert_with_syntax_gate(env):
    HT, db = env
    a = _add(db, "옛 의도", '[self:time]{}', "기억")
    b = _add(db, "지울 용례", '[self:time]{format:"%Y"}', "기억")
    HT.refresh_topic("기억", db)
    doc = HT.doc_path("기억")
    text = _read(doc).replace("옛 의도", "고친 의도")
    text = "\n".join(l for l in text.splitlines() if f"‹#{b}" not in l) + "\n"
    text = text.replace(HT.SECTION_NOTE, HT.SECTION_NOTE
                        + "\n- 새로 적은 용례 → `[self:memory]{op: \"recall\", node: \"가족\"}`"
                        + "\n- 깨진 용례 → `[self:memory{op: recall`")
    open(doc, "w", encoding="utf-8").write(text)
    os.utime(doc, (os.path.getmtime(doc) + 5, os.path.getmtime(doc) + 5))
    out = HT.sync_topic("기억", db)
    assert out["synced"] and out["updated"] == 1 and out["deleted"] == 1 and out["inserted"] == 1
    assert out.get("rejected"), out
    rows = {r["id"]: r for r in HT.rows_of("기억", db)}
    assert rows[a]["intent"] == "고친 의도" and b not in rows
    assert any(r["intent"] == "새로 적은 용례" for r in rows.values())
    assert HT.sync_topic("기억", db)["synced"] is False


def test_recall_children_move_and_unfiled(env):
    HT, db = env
    x = _add(db, "AI 동향 보고서 발행", '[self:report]{op: "new", type: "ai_trend"}', "보고서/AI 동향")
    _add(db, "부동산 발굴 보고서", '[self:report]{op: "new", type: "housing"}', "보고서/부동산")
    u = _add(db, "미배치 용례", '[sense:search]{query: "x"}')
    out = HT.recall("보고서", db)
    assert out["success"] and out["count"] == 0 and sorted(c["topic"] for c in out["children"]) == ["보고서/AI 동향", "보고서/부동산"]
    assert HT.recall("없는가지", db)["success"] is False
    mv = HT.move(x, "보고서/부동산", db)
    assert mv["success"] and "ai_trend" in _read(HT.doc_path("보고서/부동산"))
    assert [r["id"] for r in HT.unfiled(db)] == [u]
    assert "(뿌리 — 아직 가지가 없는 용례) (1)" in HT.map_text(db)


def test_explicit_recall_returns_only_selected_example_and_missing_is_failure(env):
    HT, db = env
    selected = _add(db, '선택한 원문', '[self:time]{}', '연구')
    _add(db, '무관한 원문', '[self:time]{format:"%Y"}', '연구')
    result = HT.recall('연구', db, expand=f'#{selected}')
    assert result['count'] == 1 and [r['id'] for r in result['items']] == [selected]
    assert '무관한 원문' not in json.dumps(result, ensure_ascii=False)
    assert not HT.recall('연구', db, expand='#999999')['success']
    assert not HT.recall('연구', db, expand='없는함수')['success']
    assert HT.recall_named(f'#{selected}', db)['text'] == result['text']
    assert not HT.recall_named('all', db)['success']
    with sqlite3.connect(db) as conn:
        conn.execute('UPDATE ibl_examples SET executable=0 WHERE id=?', (selected,))
    historical = HT.recall_named(f'#{selected}', db)
    assert historical['historical'] and not historical['executable']
    assert historical['items'][0]['id'] == selected


@pytest.mark.parametrize('repair', [False, True])
def test_handler_named_recall_uses_current_catalog_without_topic_or_map(env, monkeypatch, repair):
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace
    from function_library import register, retire
    HT, db = env
    package = Path(__file__).resolve().parents[1] / 'data/packages/installed/tools/memory'
    monkeypatch.syspath_prepend(str(package))
    spec = importlib.util.spec_from_file_location('_test_recall_handler', package / 'handler.py')
    handler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(handler)
    monkeypatch.setattr('repair_context.active', lambda: repair)
    monkeypatch.setattr(HT, 'sync_all', lambda *a: pytest.fail('명시 선택은 전체 지도 동기화를 하지 않는다'))
    monkeypatch.setattr(HT, 'map_text', lambda *a: pytest.fail('명시 선택은 지도를 반환하지 않는다'))
    first = register('직접조회', '#!ibl edition=2\n[def:직접조회](){return 1}')
    def read(name):
        # 함수 원장이 살아 있으면 용례 DB가 없는 몸에서도 이름 조회가 동작한다.
        with monkeypatch.context() as access:
            access.setattr(HT, '_default_db_path', lambda: str(Path(db).parent / 'absent' / 'usage.db'))
            out = json.loads(handler._op_recall({'store': '실행', 'expand': name}, SimpleNamespace()))
        assert not (Path(db).parent / 'absent').exists()
        assert 'sync_deferred' not in out
        return out
    result = read('직접조회')
    assert result['success'] and result['count'] == 1 and result['function_ref'] == first
    assert 'return 1' in result['text'] and 'map' not in result
    second = register('직접조회', '#!ibl edition=2\n[def:직접조회](){return 2}', expected_revision=first['revision'])
    assert read('직접조회')['function_ref'] == second
    assert 'return 2' in read('직접조회')['text']
    retire('직접조회')
    assert not read('직접조회')['success']
    assert not read('없는함수')['success']
    assert not read('주행')['success']
    assert not read('   ')['success']


@pytest.mark.parametrize('read_fails', [False, True])
def test_repair_id_recall_reads_wal_history_and_releases_snapshot(env, monkeypatch, read_fails):
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace
    HT, db = env
    selected = _add(db, '보존된 용례', '[self:time]{}', '연구')
    package = Path(__file__).resolve().parents[1] / 'data/packages/installed/tools/memory/handler.py'
    spec = importlib.util.spec_from_file_location('_test_snapshot_recall_handler', package)
    handler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(handler)
    monkeypatch.setattr('repair_context.active', lambda: True)
    snapshots = []
    original = HT.recall_named

    def read(expand, db_path, **kwargs):
        snapshots.append(Path(db_path))
        result = original(expand, db_path, **kwargs)
        assert result['historical'] and not result['executable']
        assert result['items'][0]['id'] == selected
        if read_fails:
            raise RuntimeError('조회 중단')
        return result

    monkeypatch.setattr(HT, 'recall_named', read)
    live = sqlite3.connect(db)
    try:
        live.execute('PRAGMA journal_mode=WAL')
        live.execute('UPDATE ibl_examples SET executable=0 WHERE id=?', (selected,))
        live.commit()
        before = list(live.iterdump())
        payload = {'store': '실행', 'expand': f'#{selected}'}
        if read_fails:
            with pytest.raises(RuntimeError, match='조회 중단'):
                handler._op_recall(payload, SimpleNamespace())
        else:
            out = json.loads(handler._op_recall(payload, SimpleNamespace()))
            assert out['success'] and out['sync_deferred'] and out['count'] == 1
        assert list(live.iterdump()) == before
        assert not Path(HT.DOC_DIR).exists()
        assert len(snapshots) == 1 and not snapshots[0].parent.exists()
    finally:
        live.close()


def test_file_unfiled_places_by_model_verdict(env):
    HT, db = env
    _add(db, "기존", '[sense:realty]{source: "molit"}', "부동산")
    u1 = _add(db, "실거래가 조회", '[sense:realty]{source: "molit", region: "평택"}')
    u2 = _add(db, "모름", '[self:ask]{prompt: "x"}')
    seen = {}

    def fake_ai(prompt, system_prompt):
        seen["prompt"] = prompt
        return json.dumps({str(u1): "부동산", str(u2): ""})
    out = HT.file_unfiled(fake_ai, db_path=db)
    assert "- 부동산 (1)" in seen["prompt"] and str(u1) in seen["prompt"]
    assert out["filed"] == 1 and out["skipped"] == 1 and out["new_topics"] == []
    assert "평택" in _read(HT.doc_path("부동산"))


def test_gist_and_guide_lines_reach_the_map(env):
    HT, db = env
    _add(db, "x", '[self:report]{op: "list"}', "보고서")
    p = HT.refresh_topic("보고서", db, guide="ai_trend_report.md")
    text = _read(p).replace(HT.GIST_PLACEHOLDER, "정기 보고서 발행 문장들")
    open(p, "w", encoding="utf-8").write(text)
    assert HT.gist_of(p) == "정기 보고서 발행 문장들" and HT.guide_of(p) == "ai_trend_report.md"
    assert "— 정기 보고서 발행 문장들 · guide: ai_trend_report.md" in HT.map_text(db)


def test_guide_map_lists_only_guides_and_injection_drops_execution_map(env):
    """2026-09-17 사용자 판정: 실행기억 지도의 프롬프트 자동 주입 폐지 — 매 턴 실리는 것은 가이드 목차뿐.
    지도(map_text)는 증류기·recall 을 위해 그대로 산다. 죽은 태그를 가리키는 프롬프트가 남지 않게 막는다."""
    HT, db = env
    _add(db, "x", '[self:report]{op: "list"}', "보고서")
    _add(db, "y", '[sense:price]{}', "투자")                      # 가이드 없는 가지
    HT.refresh_topic("보고서", db, guide="ai_trend_report.md, deep_research.md")
    HT.refresh_topic("투자", db)
    assert HT.guide_map_text() == "- 보고서: ai_trend_report.md, deep_research.md"
    assert "투자 (1)" in HT.map_text(db)                           # 내부 지도는 그대로

    import associative_recall as AR
    xml = AR._guide_map(AR.RecallRequest(None, "", [], "pipeline"), None).text
    assert xml.startswith("<guide_map ") and "ai_trend_report.md" in xml and "투자" not in xml
    assert not any(s.name == "execution_map" or s.tag == "execution_map" for s in AR.SOURCES)

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    live = [os.path.join(root, "data/common_prompts", n) for n in ("consciousness_prompt.md", "base_prompt_v7.md")]
    live.append(os.path.join(root, "data/common_prompts/fragments/12_ibl_only.md"))
    live += [os.path.join(root, "backend/cognition", n) for n in ("agent_cognitive.py", "switch_runner.py", "system_ai_tools.py")]
    for path in live:
        assert "<execution_map>" not in _read(path), f"주입되지 않는 태그를 가리킨다: {path}"


if __name__ == "__main__":                      # 러너는 하나 — pytest
    sys.exit(pytest.main([__file__, "-q"]))


# ---------------------------------------------------------------- 주행 절 (2026-09-04)
def test_note_run_writes_runs_section_and_keeps_examples(env, tmp_path):
    HT, db = env
    ex = _add(db, "원장 갱신", '[self:ledger]{op: "select", path: "a.json"}', topic="보고서/X")
    HT.refresh_topic("보고서/X", db)
    r = HT.note_run("보고서/X", "부동산 보고서 27호", ['[self:memory]{op: "recall", node: "보고서/X"}',
                                                    '[sense:realty]{region: "의정부"} >> [table:take]{n: 5}',
                                                    "x" * 500], when="2026-09-04", db_path=db)
    assert r["success"] and r["sentences"] == 3 and not r["truncated"]
    text = open(HT.doc_path("보고서/X"), encoding="utf-8").read()
    assert "## 주행" in text and "### 2026-09-04 · 부동산 보고서 27호 · 문장 3 · ✓" in text
    assert "…[+100자 절단]" in text                       # 긴 문장은 정직 절단
    assert text.index("## 용례") < text.index("## 주행") < text.index("## 갱신 기록")
    # 용례 절은 그대로 살아 있고, DB→문서 재렌더가 주행 절을 지우지 않는다
    HT.refresh_topic("보고서/X", db)
    text2 = open(HT.doc_path("보고서/X"), encoding="utf-8").read()
    assert "### 2026-09-04" in text2 and f"‹#{ex}" in text2
    known, fresh = HT.parse_section(text2)
    assert [k["id"] for k in known] == [ex] and not fresh  # 주행 줄은 용례로 색인되지 않는다
    assert "주행 1" in HT.map_text(db)


def test_note_run_trims_to_recent_runs(env):
    HT, db = env
    for i in range(HT.RUNS_MAX + 3):
        HT.note_run("보고서/Y", f"주행 {i}", ["[self:time]", "[self:time]"], when=f"2026-08-{(i % 28) + 1:02d}", db_path=db)
    text = open(HT.doc_path("보고서/Y"), encoding="utf-8").read()
    assert HT.runs_of(HT.doc_path("보고서/Y")) == HT.RUNS_MAX
    assert f"주행 {HT.RUNS_MAX + 2}" in text and "주행 0 " not in text   # 최신 유지, 오래된 것 탈락
    r = HT.note_run("보고서/Y", "긴 주행", ["[self:time]"] * (HT.RUNS_MAX_SENTENCES + 5), db_path=db)
    assert r["truncated"] and "문장 더 — 상한" in open(HT.doc_path("보고서/Y"), encoding="utf-8").read()
