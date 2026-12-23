"""과거 요청 검색의 두 진입점, 권한, 실제로 보이는 이력의 경계."""
import importlib.util
import json
import sqlite3
import unicodedata
from pathlib import Path
from xml.etree import ElementTree

import boot_paths  # noqa: F401
import pytest

import associative_recall
import conversation_sessions as sessions
import episode_recall
import principal


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    path = data / "world_pulse.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE episode_log (id INTEGER PRIMARY KEY, started_at TEXT, agent TEXT,
                user_message TEXT, ended_at TEXT, source TEXT, run_id TEXT);
            CREATE TABLE episode_summary (episode_id INTEGER, started_at TEXT, agent TEXT,
                user_message TEXT, source TEXT, run_id TEXT);
        """)
        for i in range(1, 126):
            request = "일상 요청" if i > 10 else f"도예 가마 기록 {i}"
            if i in (2, 3):
                request = "도예 가마 열전대 A-105"
            conn.execute("INSERT INTO episode_log VALUES (?, ?, ?, ?, ?, ?, NULL)",
                         (i, f"2026-01-01T00:{i:03}", "작업자<&", request,
                          None if i == 4 else "done", {5: "training", 6: "test"}.get(i)))
        conn.executemany("INSERT INTO episode_summary VALUES (?,'old','숙련자',?,NULL,NULL)",
                         [(1, "옛 레거시 요청"), (126, "도예 가마 유약 A-105"),
                          (127, "모호한 사건"), (127, "같은 번호의 다른 사건")])
    monkeypatch.setenv("INDIEBIZ_BASE_PATH", str(tmp_path))
    monkeypatch.setattr(episode_recall.tree_recall, "search",
                        lambda *a, **kw: {"status": "indexing", "ids": []})
    return tmp_path


def load_body():
    path = Path(__file__).parents[1] / "data/packages/installed/tools/system_essentials/body_ops.py"
    spec = importlib.util.spec_from_file_location("body_for_episode_search", path)
    body = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(body)
    return body


def test_search_retention_unicode_collisions_and_permissions(catalog):
    body = load_body()
    query = unicodedata.normalize("NFD", "도예가마")
    result = body.op_trajectory({"view": "search", "query": query, "limit": 100})
    assert result["coverage"] == "lexical" and result["status"] == "indexing"
    items = {i["episode_id"]: i for i in result["items"]}
    assert set(items) == {1, 2, 3, 7, 8, 9, 10, 126}
    assert items[2]["trace_args"]["episode_id"] == 2
    assert "trace_args" not in items[126] and items[126]["availability"] == "요청 요약만 남음"
    assert not body.op_trajectory({"view": "search", "query": "  "})["success"]
    assert not body.op_trajectory({"view": "search", "query": "x", "episode_id": 3})["success"]
    with principal.narrow(principal.ANONYMOUS):
        denied = body.op_trajectory({"view": "search", "query": query})
        assert "items" not in denied and "count" not in denied
        assert denied["status"] == "forbidden"


@pytest.mark.parametrize("route", ["THINK", "EXECUTE"])
def test_automatic_visible_excerpt_duplicates_refill_and_budget(catalog, monkeypatch, route):
    source = next(s for s in associative_recall.SOURCES if s.name == "episodes")
    monkeypatch.setattr(associative_recall, "SOURCES", (source,))
    monkeypatch.setattr(episode_recall, "current_trajectory_identity", lambda: {"episode_id": 10})
    with_history = [sessions.HistoryMessage({"role": "user", "content": "도예 가마 열전대 A-105"}, ["3"]),
                    sessions.HistoryMessage({"role": "user", "content": "앞뒤만 보임"}, ["9"])]
    r = associative_recall.begin(None, "도예 가마", history=with_history).route(route)
    block = r.blocks[0]
    assert len(block.ids) == 3 and "3" not in block.ids and "10" not in block.ids
    # 줄에 쓰는 예산(600자)은 그대로다. 구획이 무엇이고 어떻게 여는지 말하는 안내문은 그 밖에 한 번 붙는다.
    parsed = ElementTree.fromstring(block.text)
    assert "9" in block.ids and len(block.text) - len(parsed.get("note")) <= 600 + len(' note=""')
    assert parsed.tag == "episodic_memory" and 'view:"trace"' in parsed.get("note")
    auto = episode_recall.search(catalog, "A-105", history=[])["items"]
    assert {i["episode_id"] for i in auto} == {126, 3}
    manual = episode_recall.search(catalog, "A-105")["items"]
    assert {i["episode_id"] for i in manual} == {126, 2, 3}


def test_no_match_and_semantic_failures(catalog, monkeypatch):
    q = "해파리"
    def broken(*args, **kwargs):
        raise RuntimeError("encoder offline")
    monkeypatch.setattr(episode_recall.tree_recall, "search", broken)
    assert episode_recall.search(catalog, q)["status"] == "partial"
    monkeypatch.setattr(episode_recall.tree_recall, "search",
                        lambda *a, **kw: {"status": "ok", "ids": []})
    out = episode_recall.search(catalog, q)
    assert out["status"] == "empty" and not out["items"]


@pytest.fixture
def workshop(catalog):
    """이름이 한 건에만 나오는 요청, 흔한 낱말만 나오는 요청, 숫자에 단위가 붙은 요청."""
    with sqlite3.connect(catalog / "data/world_pulse.db") as conn:
        conn.executemany("INSERT INTO episode_log VALUES (?, ?, '작업자', ?, 'done', NULL, NULL)", [
            (200, "2026-02-01T00:00", "한빛대 안내문을 만들어줘"),
            (201, "2026-02-01T00:01", "영상 제작 일정을 정리해줘"),
            (202, "2026-02-01T00:02", "영상 제작 비용을 알려줘"),
            (203, "2026-02-01T00:03", "영상 제작 도구를 골라줘"),
            (204, "2026-02-01T00:04", "가마 온도를 15일 동안 적어줘"),
            (205, "2026-02-01T00:05", "성과 표시 방식을 바꿔줘")])
    return catalog


def ids(result):
    return [i["episode_id"] for i in result["items"]]


def test_a_rare_name_alone_finds_its_request_and_common_words_alone_do_not(workshop):
    # 이름은 한 건에만 나오고 나머지 낱말은 그 요청에 없다. 흔한 두 낱말이 겹친 요청들이 대신 나오면 안 된다.
    assert ids(episode_recall.search(workshop, "한빛대 영상 제작 위탁 계약서")) == [200]
    # 질의의 드문 낱말이 원장에 없으면, 흔한 낱말이 겹친 요청은 그 대상의 기록이 아니다.
    empty = episode_recall.search(workshop, "새벽대 교직원 연수 영상 제작")
    assert empty["items"] == [] and empty["success"]
    # 흔한 낱말만으로 물으면 그 낱말의 요청들을 찾는다.
    assert set(ids(episode_recall.search(workshop, "영상 제작"))) == {201, 202, 203}
    # 띄어쓰기를 지운 본문에서 낱말 경계를 넘어 생긴 일치('성과 표시' ⊃ '과표')는 이름이 아니다.
    assert ids(episode_recall.search(workshop, "과표 계약서 위탁")) == []


def test_automatic_recall_needs_more_than_an_incidental_overlap(workshop, monkeypatch):
    # 의미 검색이 준비되지 않은 동안: 단위가 붙은 숫자 하나가 겹친 요청은 자동으로 싣지 않는다. 직접 물으면 찾는다.
    assert ids(episode_recall.search(workshop, "15일 납품 기한", history=[])) == []
    assert ids(episode_recall.search(workshop, "15일 납품 기한")) == [204]
    assert ids(episode_recall.search(workshop, "A-105 부품", history=[]))    # 식별자는 그것만으로 싣는다

    def semantic(similarities):
        def run(store, query, **kw):
            near = [k for k, s in similarities.items() if s >= kw["min_sim"]]
            return {"status": "ok", "semantic_searched": True, "similarities": similarities,
                    "ids": list(dict.fromkeys(near + store.lexical(query, store.items())))}
        monkeypatch.setattr(episode_recall.tree_recall, "search", run)

    # 드문 이름 둘이 같은 요청에 함께 나오면 의미 검색 없이도 싣는다. 하나뿐이면 싣지 않는다.
    assert ids(episode_recall.search(workshop, "한빛대 안내문 건은 어디까지 됐지", history=[])) == [200]
    assert ids(episode_recall.search(workshop, "한빛대 건은 어디까지 됐지", history=[])) == []

    request = "한빛대 초안을 다시 봐줘"              # #200 과 드문 이름 하나가 겹치고 질의의 절반은 덮지 못한다
    semantic({"200": 0.50, "205": 0.60})
    assert ids(episode_recall.search(workshop, request, history=[])) == []
    semantic({"200": 0.56, "205": 0.60})             # 드문 단서 + 어느 정도의 의미 유사도
    assert ids(episode_recall.search(workshop, request, history=[])) == [200]
    semantic({"200": 0.50, "205": 0.70})             # 낱말이 겹치지 않아도 요청문끼리 의미가 가깝다
    assert ids(episode_recall.search(workshop, request, history=[])) == [205]
    semantic({"200": 0.50, "205": 0.60})             # 직접 검색은 드문 단서만으로, 그리고 낮은 의미 하한으로 찾는다
    assert ids(episode_recall.search(workshop, request)) == [200, 205]


def test_saved_history_carries_only_linked_session_identity(tmp_path):
    from conversation_db import ConversationDB
    import execution_identity
    db = ConversationDB(str(tmp_path / "conversations.db"))
    user = db.get_or_create_agent("user", "human")
    agent = db.get_or_create_agent("assistant")
    store = sessions.SessionStore(db.db_path, "messages", sessions.pair_owner(user, agent))
    for label, eid in [("A", 11), ("B", 12)]:
        sid = store.create(label)["id"]
        binding = store.begin(sid)
        with sessions.scope(binding):
            sessions.bind_task(label)
            db.save_message(user, agent, "서로 같은 요청")
            execution_identity.record(db.db_path, "agent@session:" + sid, label, eid)
            history = db.get_history_for_ai(agent, user)
            assert history[-1].episode_ids == [str(eid)]
            assert set(json.loads(json.dumps(history[-1]))) == {"role", "content"}
        store.finish(binding)


def test_usage_only_counts_actual_opens_in_original_turn(catalog):
    with sqlite3.connect(catalog / "data/world_pulse.db") as conn:
        conn.execute("CREATE TABLE trajectory_event(episode_id INTEGER,kind TEXT,data TEXT)")
        conn.executemany("INSERT INTO trajectory_event VALUES (?,?,?)", [
            (42, "episode.opened", '{"episode_id":2,"view":"document"}'),
            (42, "episode.searched", '{"episode_ids":[3]}'),
            (43, "episode.opened", '{"episode_id":3,"view":"trace"}')])
    evidence = associative_recall._used_episodes(["2", "3"], {"episode_id": 42}, {})
    assert evidence == {"used": ["2"], "evidence": "opened", "views": {"2": ["document"]}}


def test_only_matching_run_supplies_a_missing_request(catalog):
    with sqlite3.connect(catalog / "data/world_pulse.db") as conn:
        conn.execute("UPDATE episode_log SET user_message=NULL,run_id='confirmed' WHERE id=1")
        conn.executemany("INSERT INTO episode_summary VALUES (1,'old','a',?,'usage',?)",
                         [("서로 다른 신원", "another"), ("같은 실행의 복원", "confirmed")])
    assert episode_recall.search(catalog, "복원")["items"][0]["episode_id"] == 1
    assert not episode_recall.search(catalog, "다른 신원")["items"]


def test_a_recalled_run_says_whether_its_path_record_is_still_kept(catalog, monkeypatch):
    """지난 실행의 길 기록(문제공간차트)이 턴 저장소에 남아 있으면 그 줄이 그렇게 말한다. 없는 것이 정상이다."""
    stores = {name: catalog / "data/spill/supervision" / name for name in ("kept2", "kept3", "gone")}
    stores["outside"] = catalog / "elsewhere/outside"
    for name, folder in stores.items():
        folder.mkdir(parents=True)
        if name != "gone":
            (folder / "problem_chart.json").write_text("{}")
    with sqlite3.connect(catalog / "data/world_pulse.db") as conn:
        conn.execute("CREATE TABLE trajectory_event (id INTEGER PRIMARY KEY, episode_id INTEGER, kind TEXT, data TEXT)")
        conn.executemany("INSERT INTO trajectory_event (episode_id, kind, data) VALUES (?, 'supervision.turn.opened', ?)",
                         [(2, json.dumps({"store": str(stores["kept2"])})), (3, json.dumps({"store": str(stores["kept3"])})),
                          (7, json.dumps({"store": str(stores["outside"])})), (8, "깨진 기록"),
                          (9, json.dumps({"store": str(stores["gone"])}))])
    # 턴 저장소 밖을 가리키는 기록, 깨진 기록, 차트를 남기지 않은 턴은 세지 않는다.
    assert episode_recall.path_records(catalog, [2, 3, 7, 8, 9, 126, "x"]) == {2, 3}
    # 7일 청소가 물을 것: 사건 기록이 남은 실행의 저장소. 깨진 기록은 세지 않는다.
    assert episode_recall.recorded_stores(catalog) == {"kept2", "kept3", "outside", "gone"}
    items = {i["episode_id"]: i for i in episode_recall.search(catalog, "A-105")["items"]}
    assert items[2].get("path_record") is True and items[3].get("path_record") is True and "path_record" not in items[126]
    source = next(s for s in associative_recall.SOURCES if s.name == "episodes")
    monkeypatch.setattr(associative_recall, "SOURCES", (source,))
    monkeypatch.setattr(episode_recall, "current_trajectory_identity", lambda: {"episode_id": 10})
    text = associative_recall.begin(None, "도예 가마 열전대 A-105", history=[]).route("THINK").blocks[0].text
    lines = {line.split(" · ")[2]: line for line in ElementTree.fromstring(text).text.strip().splitlines()}
    marked = [key for key, line in lines.items() if "길 기록 있음 · 당시 요청" in line]
    assert marked and set(marked) <= {"#2", "#3"} and "길 기록 있음" not in lines["#126"]


def test_a_recalled_run_says_what_experience_it_left_and_the_trace_carries_it(catalog, monkeypatch):
    """지난 실행이 단서 원장에 남긴 경험은 실행 번호로 열린다. 요청문으로 골라 싣지 않는다(2026-12-23)."""
    import principal
    from types import SimpleNamespace
    from clue_events import now
    from clue_store import ClueStore, Origin
    from execution_trace import ExecutionTrace
    graph = ClueStore(catalog / "data" / "task_memory" / "단서" / "graph.sqlite3")
    trial = dict(title="큰 목록은 나눠 받기", scope="응답 시간에 상한이 있는 원격 목록 조회", method="목록을 묶음으로 나눠 다시 받았다.",
                 text="한 번에 받는 호출은 응답하지 않았고 묶음으로 나누자 모두 돌아왔다.", cues=["응답 시간 초과"],
                 source="record-1", basis="measured", observed_at=now())
    fact = dict(title="가마 온도 안내", scope="제조사 안내문", text="안내문은 예열 구간을 따로 둔다고 적었다.", cues=["가마 예열"],
                source="doc-1", basis="reported")
    for episode in (2, 3):   # 같은 요청의 두 실행. 자동 제시는 둘 가운데 하나만 싣는다
        graph.learn_reading([trial, fact], [], origin=Origin(principal.OWNER.key(), "작업자"),
                            verified={"record-1", "doc-1"}, private=True, episode_id=episode, answer_hash="a" * 64)
    assert episode_recall.learned_counts(catalog, [2, 3, 4, "x"]) == {2: 1, 3: 1}   # 읽은 자료의 사실은 경험으로 세지 않는다
    learned = ExecutionTrace._learned(SimpleNamespace(resolver=SimpleNamespace(root=catalog)), [{"id": 2}, {"id": 4}])
    assert learned["total"] == 2 and [item["basis"] for item in learned["items"]] == ["measured", "reported"]
    assert learned["items"][0]["method"] == trial["method"] and "event_key" not in learned["items"][0]
    with principal.narrow(principal.member("a", 4, "d")):                      # 남의 비공개 낱장은 보이지 않는다
        assert graph.learned_in([2], principal.current().key()) == {}
    assert ExecutionTrace._learned(SimpleNamespace(resolver=SimpleNamespace(root=catalog)), [{"id": 4}]) is None
    items = {i["episode_id"]: i for i in episode_recall.search(catalog, "A-105")["items"]}
    assert items[2].get("experience") == 1 and "experience" not in items[126]
    source = next(s for s in associative_recall.SOURCES if s.name == "episodes")
    monkeypatch.setattr(associative_recall, "SOURCES", (source,))
    monkeypatch.setattr(episode_recall, "current_trajectory_identity", lambda: {"episode_id": 10})
    block = associative_recall.begin(None, "도예 가마 열전대 A-105", history=[]).route("THINK").blocks[0].text
    root = ElementTree.fromstring(block)
    lines = {line.split(" · ")[2]: line for line in root.text.strip().splitlines()}
    marked = [key for key, line in lines.items() if "경험 1건 · 당시 요청" in line]
    assert marked and set(marked) <= {"#2", "#3"} and "경험" not in lines["#126"]
    assert "learned" in root.attrib["note"]


# ── 반복 조사: 같은 대화 소유자·에이전트의 최근 조사와 그 산출물을 이어 쓴 후속 턴 (2026-12-16) ──

REPORT = "/x/부동산/outputs/오송 보고서.html"


@pytest.fixture
def inquiry(tmp_path, monkeypatch):
    """옛 대화 A: #300 조사(답변이 보고서를 링크) → #301 보고서 등록(IBL) → #302 다른 일. 지금 대화 B 의 턴이 묻는다."""
    from conversation_db import ConversationDB
    import execution_identity
    data = tmp_path / "data"
    data.mkdir()
    pulse = data / "world_pulse.db"
    requests = {300: "오송 주인세대 월세 조사해서 보고서로", 301: "그 보고서를 공유창고에 올려줘",
                302: "다음 주 일정 알려줘", 303: "솔미초 근처 주인세대 사진 다시 보여줘"}
    with sqlite3.connect(pulse) as conn:
        conn.executescript("""
            CREATE TABLE episode_log (id INTEGER PRIMARY KEY, started_at TEXT, agent TEXT,
                user_message TEXT, ended_at TEXT, source TEXT, run_id TEXT);
            CREATE TABLE episode_summary (episode_id INTEGER, started_at TEXT, agent TEXT,
                user_message TEXT, source TEXT, run_id TEXT);
            CREATE TABLE trajectory_event (run_id TEXT, event_seq INTEGER, episode_id INTEGER, task_id TEXT,
                parent_run_id TEXT, ts TEXT, kind TEXT, data TEXT, source TEXT);
        """)
        for i in range(1000, 1400):   # 흔한 낱말: 전세·월세·보고서
            conn.execute("INSERT INTO episode_log VALUES (?,?,?,?,?,NULL,NULL)",
                         (i, f"2026-11-01T00:{i:03}", "부동산", f"일상 요청 {i} 전세 월세 보고서", "done"))
        for i in range(401, 404):  # 같은 지역의 옛 요청 — 의미가 가까워 자동 제시 자리를 차지한다
            conn.execute("INSERT INTO episode_log VALUES (?,?,?,?,?,NULL,NULL)",
                         (i, f"2026-10-0{i - 400}T00:00", "부동산", f"오송 주인세대 아파트 시세 {i}", "done"))
        for i, text in requests.items():
            conn.execute("INSERT INTO episode_log VALUES (?,?,?,?,?,NULL,NULL)",
                         (i, f"2026-12-11T0{i - 300}:00", "부동산", text, "done"))

    def ibl(episode, seq, code, *, ok=True, cut=False):
        excerpt = json.dumps({"code": code, "edition": 2}, ensure_ascii=False)
        started = {"id": f"c{episode}{seq}", "name": "execute_ibl",
                   "input": {"chars": len(excerpt) + (5 if cut else 0), "excerpt": excerpt}}
        finished = {"id": f"c{episode}{seq}", "name": "execute_ibl", "is_error": not ok, "check_rejected": False,
                    "operation_failures": []}
        with sqlite3.connect(pulse) as conn:
            conn.executemany("INSERT INTO trajectory_event VALUES ('r',?,?,NULL,NULL,'t',?,?,NULL)", [
                (seq, episode, "supervision.tool.started", json.dumps(started, ensure_ascii=False)),
                (seq + 1, episode, "supervision.tool.finished", json.dumps(finished))])

    db = ConversationDB(str(tmp_path / "conversations.db"))
    user = db.get_or_create_agent("user", "human")
    agent = db.get_or_create_agent("부동산")
    store = sessions.SessionStore(db.db_path, "messages", sessions.pair_owner(user, agent))
    old = store.create("옛 대화")["id"]
    answers = {300: f"[보고서]({REPORT.replace(' ', '%20')})", 301: "올렸습니다", 302: "일정입니다"}
    for episode in (300, 301, 302):
        binding = store.begin(old)
        with sessions.scope(binding):
            sessions.bind_task(f"task{episode}")
            db.save_message(user, agent, requests[episode])
            db.save_message(agent, user, answers[episode])
            execution_identity.record(db.db_path, "agent_001@session:" + old, f"task{episode}", episode)
        store.finish(binding)
    now = store.begin(store.create("새 대화")["id"])
    ibl(301, 1, f'[self:warehouse]{{op:"add",level:4,paths:["{REPORT}"]}}')
    monkeypatch.setenv("INDIEBIZ_BASE_PATH", str(tmp_path))
    monkeypatch.setattr(principal, "recall_allowed", lambda *a: True)
    monkeypatch.setattr(episode_recall, "current_trajectory_identity", lambda: {"episode_id": 999})
    monkeypatch.setattr(sessions, "current", lambda: now)
    similarities = ({str(i): 0.30 for i in range(1000, 1400)} | {"401": 0.77, "402": 0.76, "403": 0.75}
                    | {"300": 0.61, "301": 0.10, "302": 0.05, "303": 0.20})

    def semantic(store_, query, **kw):
        near = [k for k, s in similarities.items() if s >= kw["min_sim"] and k in store_.rows]
        return {"status": "ok", "semantic_searched": True, "similarities": similarities,
                "ids": list(dict.fromkeys(near + store_.lexical(query, store_.items())))}
    monkeypatch.setattr(episode_recall.tree_recall, "search", semantic)
    return {"root": tmp_path, "pulse": pulse, "ibl": ibl, "similarities": similarities, "db": db,
            "store": store, "old": old}


QUESTION = "이사 가야 해서 오송에서 주인세대 전세를 다시 찾아줘"


def test_recent_inquiry_joins_automatic_recall_with_its_followup(inquiry):
    found = episode_recall.search(inquiry["root"], QUESTION, limit=3, history=[], agent="agent_001")
    assert found["recent"]["action"] == "inserted" and found["recent"]["replaced"] == 403
    assert [it["episode_id"] for it in found["items"]] == [401, 402, 300]
    (item,) = [it for it in found["items"] if it.get("recent")]
    assert item["episode_id"] == 300 and item["followups"] == [301]   # #302 는 보고서를 쓰지 않았다 — 거기서 멈춘다
    # 직접 검색·에이전트 열쇠 없는 호출은 그대로다.
    assert "recent" not in episode_recall.search(inquiry["root"], QUESTION, limit=3)
    assert "recent" not in episode_recall.search(inquiry["root"], QUESTION, limit=3, history=[])
    # 다른 에이전트의 대화는 후보가 아니다.
    other = episode_recall.search(inquiry["root"], QUESTION, limit=3, history=[], agent="agent_002")
    assert other["recent"] == {"pool": 0, "action": "none"}


def test_recent_inquiry_needs_a_rare_shared_word_and_some_meaning(inquiry, monkeypatch):
    inquiry["similarities"]["300"] = 0.54
    assert episode_recall.search(inquiry["root"], QUESTION, history=[], agent="agent_001")["recent"]["action"] == "none"
    inquiry["similarities"]["300"] = 0.61
    # 흔한 낱말끼리만 겹치면 같은 대상이 아니다.
    common = episode_recall.search(inquiry["root"], "월세 보고서 정리해줘", history=[], agent="agent_001")
    assert common["recent"]["action"] == "none"
    # 드문 낱말 하나만 겹쳐도 아니다.
    single = episode_recall.search(inquiry["root"], "오송 날씨 알려줘", history=[], agent="agent_001")
    assert single["recent"]["action"] == "none"
    # 지금 대화에 이미 보인 실행은 다시 싣지 않는다.
    shown = sessions.HistoryMessage({"role": "user", "content": "x"}, ["300"])
    seen = episode_recall.search(inquiry["root"], QUESTION, history=[shown], agent="agent_001")
    assert seen["recent"]["action"] == "none"


def test_followup_link_needs_a_successful_parsed_ibl_literal(inquiry):
    import recent_inquiry
    pulse = inquiry["pulse"]
    with sqlite3.connect(pulse) as conn:
        conn.execute("DELETE FROM trajectory_event")
    origin = recent_inquiry.recent_turns(sessions.current(), "agent_001")[-1]
    assert origin["episode_id"] == "300"
    assert recent_inquiry.followups(sessions.current(), origin, pulse) == []
    inquiry["ibl"](301, 1, f'[self:warehouse]{{op:"add",paths:["{REPORT}"]}}', ok=False)    # 실패한 호출
    inquiry["ibl"](301, 3, f'[self:warehouse]{{op:"add",paths:["{REPORT}"]}}', cut=True)    # 잘린 입력 발췌
    inquiry["ibl"](301, 5, '[self:warehouse]{op:"add",paths:["/x/부동산/outputs/다른 보고서.html"]}')
    inquiry["ibl"](301, 7, f'$p="오송 보고서.html"\nreturn $p')                               # 같은 파일명만
    assert recent_inquiry.followups(sessions.current(), origin, pulse) == []
    inquiry["ibl"](301, 9, f'$p="{REPORT}"\nreturn [self:warehouse]{{op:"add",paths:[$p]}}')
    assert recent_inquiry.followups(sessions.current(), origin, pulse) == ["301"]


def test_recent_inquiry_ignores_rewound_turns_and_other_owners(inquiry, monkeypatch):
    import recent_inquiry
    import turn_checkpoints
    binding = sessions.current()
    assert [c["episode_id"] for c in recent_inquiry.recent_turns(binding, "agent_001")] == ["302", "301", "300"]
    other = sessions.Binding(binding.db_path, binding.session_id, "pair:7:8", binding.turn_id)
    assert recent_inquiry.recent_turns(other, "agent_001") == []
    with sessions.connection(binding.db_path) as conn:   # 옛 대화를 #300 의 요청 앞으로 되감았다
        first = conn.execute("SELECT min(id) FROM messages WHERE session_id=?", (inquiry["old"],)).fetchone()[0]
        conn.execute("INSERT INTO conversation_hidden_messages SELECT session_id,id FROM messages "
                     "WHERE session_id=? AND id>=?", (inquiry["old"], first))
    assert recent_inquiry.recent_turns(binding, "agent_001") == []


def test_first_repeat_without_older_requests_still_finds_the_recent_inquiry(inquiry):
    # 같은 대상의 옛 요청이 없을 때(가장 흔한 반복 조사) — 자동 제시가 비어도 최근 조사는 들어간다.
    with sqlite3.connect(inquiry["pulse"]) as conn:
        conn.execute("DELETE FROM episode_log WHERE id BETWEEN 401 AND 403")
    found = episode_recall.search(inquiry["root"], QUESTION, limit=3, history=[], agent="agent_001")
    (item,) = [it for it in found["items"] if it.get("recent")]
    assert item["episode_id"] == 300 and item["followups"] == [301]


def test_recent_line_keeps_its_budget_and_the_note(inquiry, monkeypatch):
    class Runner:
        config = {"id": "agent_001"}
    monkeypatch.setattr("thread_context.get_current_agent_id", lambda: None)
    monkeypatch.setattr(associative_recall, "BUDGET", {**associative_recall.BUDGET,
                                                       "episodes": {"limit": 3, "chars": 300}})
    block = associative_recall._episodes(associative_recall.RecallRequest(Runner(), QUESTION, []), None)
    assert "300" in block.ids and "최근 조사" in block.text and "같은 대화 후속 #301" in block.text
    assert block.meta["recent"]["episode_id"] == 300
    assert "'최근 조사' 줄은" in block.text


@pytest.fixture
def answer_turn(inquiry):
    with sqlite3.connect(inquiry["pulse"]) as conn:
        conn.execute("ALTER TABLE episode_log ADD COLUMN task_id TEXT")
        conn.execute("UPDATE episode_log SET task_id='task302' WHERE id=302")
    with sqlite3.connect(inquiry["db"].db_path) as conn:
        conn.execute("UPDATE messages SET content=? WHERE content='일정입니다'",
                     ("가능합니다. 단 <평일> & 오전에만 됩니다. " + "긴 설명" * 70,))
    item = episode_recall._item(episode_recall._ledger(inquiry["pulse"])["302"], "다음 주 일정 알려줘")
    return item


def test_answer_preview_is_optional_and_keeps_candidates(inquiry, answer_turn, monkeypatch):
    from types import SimpleNamespace
    items = [answer_turn, dict(answer_turn, episode_id=301)]
    monkeypatch.setattr(episode_recall, "search", lambda *a, **kw: {"items": items, "status": "ok"})
    monkeypatch.setattr("thread_context.get_current_agent_id", lambda: "agent_001")
    req = associative_recall.RecallRequest(SimpleNamespace(config={}), QUESTION, [])

    def show():
        block = associative_recall._episodes(req, None)
        assert block.ids == ["302", "301"]
        return ElementTree.fromstring(block.text).text

    assert "가능합니다. 단 <평일> & 오전에만 됩니다.…" in show()
    items[1].update(followups=[303], followup_excerpt="오후로 정정")
    text = show()
    assert "오후로 정정" in text and "가능합니다" not in text
    assert not associative_recall._answer_excerpt("가능합니다.", 4)
    assert not associative_recall._answer_excerpt("미완성" * 100, 500)


def test_answer_is_bound_to_the_visible_completed_turn(inquiry, answer_turn, monkeypatch):
    import recent_inquiry
    from dataclasses import replace

    def read(binding=sessions.current(), agent="agent_001", item=answer_turn):
        return recent_inquiry.answer_for_episode(binding, agent, inquiry["pulse"], item)

    assert read().startswith("가능합니다.")
    assert not read(replace(sessions.current(), owner="other"))
    assert not read(agent="another")
    assert not read(item=dict(answer_turn, started_at="other"))
    with monkeypatch.context() as m:
        m.setattr(principal, "recall_allowed", lambda *a: False)
        assert not read()
    with sqlite3.connect(inquiry["db"].db_path) as conn:
        conn.execute("""INSERT INTO conversation_hidden_messages(session_id,message_id)
                        SELECT session_id,id FROM messages WHERE content LIKE '가능합니다%'""")
    assert not read()
