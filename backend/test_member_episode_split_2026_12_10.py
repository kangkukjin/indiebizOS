"""회원 턴의 에피소드는 본체 원장(world_pulse.db)과 따로 회원 원장(member_episodes.db)에 남는다(2026-12-10).

번호는 MEMBER_EPISODE_ID_BASE 부터 — 번호를 나르는 곳이 번호만 보고 원장을 고른다."""
import sqlite3

import episode_logger as EL


def _rows(conn_fn, sql, args=()):
    conn = conn_fn()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def _turn(monkeypatch, member, msg):
    monkeypatch.setattr(EL, "_in_member", lambda: member)
    EL.EpisodeLogger.start_episode("회원/시험" if member else "system_ai", msg, task_id=f"task_{msg}")
    eid = EL.EpisodeLogger.current().episode_id
    EL.record_trajectory_event("probe.event", {"n": 1})
    EL.EpisodeLogger.end_episode()
    monkeypatch.setattr(EL, "_in_member", lambda: False)
    return eid


def test_member_turn_goes_to_member_ledger_only(monkeypatch):
    owner = _turn(monkeypatch, False, "owner")
    member = _turn(monkeypatch, True, "member")
    assert not EL.is_member_episode_id(owner)
    assert EL.is_member_episode_id(member) and member >= EL.MEMBER_EPISODE_ID_BASE
    # 본체 원장에는 회원 턴의 흔적이 없다
    assert [r[0] for r in _rows(EL._get_db, "SELECT id FROM episode_log")] == [owner]
    assert not _rows(EL._get_db, "SELECT 1 FROM episode_summary WHERE episode_id=?", (member,))
    assert not _rows(EL._get_db, "SELECT 1 FROM trajectory_event WHERE episode_id=?", (member,))
    # 회원 원장에 한 벌이 온전히 있다
    row = _rows(EL._member_db, "SELECT agent, ended_at FROM episode_log WHERE id=?", (member,))[0]
    assert row[0] == "회원/시험" and row[1]
    assert _rows(EL._member_db, "SELECT 1 FROM episode_summary WHERE episode_id=?", (member,))
    kinds = {r[0] for r in _rows(EL._member_db, "SELECT kind FROM trajectory_event WHERE episode_id=?", (member,))}
    assert {"request.received", "probe.event", "run.ended"} <= kinds
    # 번호로 단건 조회는 회원 원장으로 간다
    assert EL.get_episode_detail(member)["agent"] == "회원/시험"
    assert EL.get_episode_detail(owner)["agent"] == "system_ai"


def test_member_turn_refresh_updates_member_row(monkeypatch):
    monkeypatch.setattr(EL, "_in_member", lambda: True)
    EL.EpisodeLogger.start_episode("회원/시험", "refresh", task_id="task_refresh")
    ep = EL.EpisodeLogger.current()
    EL.EpisodeLogger.end_episode()
    ep.buffer.append("[꼬리] 증류 뒤 덧붙음\n")
    EL.EpisodeLogger.refresh_episode(ep)
    log = _rows(EL._member_db, "SELECT log FROM episode_log WHERE id=?", (ep.episode_id,))[0][0]
    assert "증류 뒤 덧붙음" in log


def test_close_cut_routes_member_ids_to_sibling_ledger(tmp_path):
    main, mem = tmp_path / "world_pulse.db", tmp_path / "member_episodes.db"
    for path, eid in ((main, 7), (mem, EL.MEMBER_EPISODE_ID_BASE + 3)):
        with sqlite3.connect(path) as c:
            c.execute("CREATE TABLE episode_log (id INTEGER PRIMARY KEY, ended_at TEXT, log TEXT)")
            c.execute("INSERT INTO episode_log (id, ended_at, log) VALUES (?, NULL, '')", (eid,))
    n = EL.close_cut_episodes([7, EL.MEMBER_EPISODE_ID_BASE + 3], "r", db_path=str(main))
    assert n == 2
    for path in (main, mem):
        with sqlite3.connect(path) as c:
            assert c.execute("SELECT ended_at FROM episode_log").fetchone()[0]


def test_orphan_sweep_covers_member_ledger(monkeypatch):
    monkeypatch.setattr(EL, "_in_member", lambda: True)
    eid = EL._open_episode(None, "회원/시험", "끊긴 턴", member=True)
    conn = EL._member_db()
    conn.execute("UPDATE episode_log SET owner='99999999:1' WHERE id=?", (eid,))
    conn.commit()
    conn.close()
    EL._sweep_orphan_episodes()
    row = _rows(EL._member_db, "SELECT ended_at, log FROM episode_log WHERE id=?", (eid,))[0]
    assert row[0] and EL.ORPHAN_MARK in row[1]


def test_member_cannot_read_ledgers(monkeypatch):
    monkeypatch.setattr(EL, "_in_member", lambda: True)
    assert EL.get_episode_detail(EL.MEMBER_EPISODE_ID_BASE) is None   # 읽기 차단(예외는 None 으로)
