"""반복 조사 — 같은 대화 소유자·에이전트의 최근 턴과, 그 턴의 산출물을 이어 쓴 같은 대화의 후속 턴.

일화 자동 제시(episode_recall.search)가 부른다. 요청문 검색은 최근성을 모른다: 며칠 전에 한 번 조사한 대상을
새 대화에서 다시 물으면 옛 요청들이 그 자리를 차지하고, 직전 조사와 그 뒤 사용자가 겪은 문제는 빠진다
(2026-12-16 에피소드 7623 — docs/REPEATED_INQUIRY_REPAIR_DESIGN_2026_12_16.md).

여기서는 후보만 찾는다. 낱말·의미 조건은 호출자가 이미 계산한 값으로 거른다. 읽는 범위는 현재 대화 결속이
가리키는 저장소 하나, 같은 소유자, 같은 에이전트 열쇠다. 후속 연결의 근거는 원 턴의 확정 답변이 가리킨 산출물
경로가 후속 턴의 **성공한 IBL 호출에서 파서가 확인한 문자열 리터럴**로 다시 나온 것뿐이다 — 셸 명령·자유문의
경로, 같은 파일명, 가까운 시각은 근거가 아니다.
"""
import json
import re
import sqlite3
from pathlib import Path
from urllib.parse import unquote

import conversation_sessions as sessions
from conversation_handoff import _excluded_turns
from trace_read import readonly

POOL = 32            # 같은 소유자·에이전트의 최근 완료 턴 상한
FOLLOW_TURNS = 3     # 원 턴 뒤에 살피는 같은 대화의 완료 턴 상한
ANSWER_CHARS = 8000  # 산출물 경로를 찾는 확정 답변의 앞부분
_LINK = re.compile(r"\]\((/[^)\s]+)\)")


def recent_turns(binding, agent):
    """현재 결속과 같은 소유자·에이전트의 완료 턴. 최근 것부터 [{episode_id, session_id, turn_id}].

    한 턴이 에피소드 하나로만 이어질 때만 남긴다. 되감기로 빠진 턴, 지금 턴은 뺀다. 읽지 못하면 []."""
    if not binding or not binding.turn_id or not agent:
        return []
    try:
        with readonly(binding.db_path, seconds=2) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='execution_identity'").fetchone():
                return []
            rows = conn.execute("""SELECT l.session_id, l.turn_id, min(e.episode_id) AS episode_id,
                       count(DISTINCT e.episode_id) AS n
                FROM conversation_task_links l
                JOIN conversation_turns t ON t.id=l.turn_id AND t.session_id=l.session_id
                JOIN conversation_sessions s ON s.id=l.session_id
                JOIN execution_identity e ON e.task_id=l.task_id AND e.agent_key=? || '@session:' || s.id
                WHERE s.owner=? AND t.state='completed' AND t.id<>?
                GROUP BY l.session_id, l.turn_id
                ORDER BY max(t.started_at) DESC LIMIT ?""",
                                (str(agent), binding.owner, binding.turn_id, POOL * 2)).fetchall()
            found = []
            for row in rows:
                if row["n"] != 1 or _excluded_turns(conn, row["session_id"], [row["turn_id"]]):
                    continue
                found.append({"episode_id": str(row["episode_id"]), "session_id": row["session_id"],
                              "turn_id": row["turn_id"]})
            return found[:POOL]
    except (OSError, sqlite3.Error):
        return []


def _answer(conn, sid, turn):
    """그 턴의 확정 답변 — 요청자가 아닌 쪽이 그 턴에 남긴 메시지(숨긴 것 제외), 앞 ANSWER_CHARS 자."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    hidden = "conversation_hidden_messages" in tables
    if "messages" in tables:
        rows = conn.execute(f"""SELECT m.from_agent_id, m.content FROM messages m
            WHERE m.session_id=? AND m.request_turn_id=?
            {"AND NOT EXISTS (SELECT 1 FROM conversation_hidden_messages h WHERE h.session_id=m.session_id AND h.message_id=m.id)" if hidden else ""}
            ORDER BY m.id""", (sid, turn)).fetchall()
        if rows:
            requester = rows[0][0]
            return "\n".join(str(r[1] or "") for r in rows if r[0] != requester)[:ANSWER_CHARS]
    if "conversations" in tables:   # 시스템 AI 기억의 원문 표
        rows = conn.execute(f"""SELECT c.content FROM conversations c WHERE c.session_id=? AND c.request_turn_id=?
            AND c.role='assistant'
            {"AND NOT EXISTS (SELECT 1 FROM conversation_hidden_messages h WHERE h.session_id=c.session_id AND h.message_id=c.id)" if hidden else ""}
            ORDER BY c.id""", (sid, turn)).fetchall()
        return "\n".join(str(r[0] or "") for r in rows)[:ANSWER_CHARS]
    return ""


def artifact_paths(answer):
    """답변이 링크로 가리킨 절대 경로 — 문장 속에서 짐작한 경로는 아니다."""
    return {str(Path(unquote(m))) for m in _LINK.findall(answer or "")}


def _literals(node, out):
    kind = getattr(node, "kind", None)
    if kind == "literal" and isinstance(node.data.get("value"), str):
        out.add(node.data["value"])
    for value in (getattr(node, "data", None) or {}).values():
        for child in value if isinstance(value, list) else value.values() if isinstance(value, dict) else [value]:
            if hasattr(child, "kind"):
                _literals(child, out)


def ibl_literals(pulse_path, episode_id):
    """그 실행에서 성공한 execute_ibl 호출의 문자열 리터럴. 입력 발췌가 잘렸거나 파싱되지 않으면 그 호출은 뺀다."""
    from common.expression_parser import parse
    try:
        with readonly(pulse_path, seconds=2) as conn:
            rows = conn.execute("""SELECT kind, data FROM trajectory_event WHERE episode_id=?
                AND kind IN ('supervision.tool.started','supervision.tool.finished') AND json_valid(data)
                AND json_extract(data,'$.name')='execute_ibl' ORDER BY event_seq""", (int(episode_id),)).fetchall()
    except (OSError, sqlite3.Error, ValueError):
        return set()
    started, succeeded = {}, set()
    for kind, data in rows:
        event = json.loads(data)
        if kind == "supervision.tool.started":
            started[event.get("id")] = event.get("input") or {}
        elif not (event.get("is_error") or event.get("check_rejected") or event.get("operation_failures")):
            succeeded.add(event.get("id"))
    found = set()
    for ident, payload in started.items():
        excerpt = payload.get("excerpt")
        if ident not in succeeded or not isinstance(excerpt, str) or len(excerpt) != payload.get("chars"):
            continue
        try:
            code = json.loads(excerpt).get("code")
            if isinstance(code, str) and code.strip():
                _literals(parse(code), found)
        except Exception:   # 옛 판의 입력·파서 오류는 근거가 없는 것으로 본다
            continue
    return found


def followups(binding, origin, pulse_path):
    """원 턴 뒤 같은 대화에서 그 산출물을 이어 쓴 완료 턴의 에피소드 번호(순서대로, 최대 FOLLOW_TURNS).

    연결 증거가 없는 턴에서 멈춘다 — 대화가 다른 일로 넘어간 것으로 본다."""
    try:
        with readonly(binding.db_path, seconds=2) as conn:
            paths = artifact_paths(_answer(conn, origin["session_id"], origin["turn_id"]))
            if not paths:
                return []
            rows = conn.execute("""SELECT t.id FROM conversation_turns t
                WHERE t.session_id=? AND t.state='completed'
                AND t.started_at > (SELECT started_at FROM conversation_turns WHERE id=? AND session_id=?)
                ORDER BY t.started_at LIMIT ?""",
                                (origin["session_id"], origin["turn_id"], origin["session_id"],
                                 FOLLOW_TURNS)).fetchall()
            turns = [r[0] for r in rows]
            excluded = _excluded_turns(conn, origin["session_id"], turns)
            episodes = sessions.history_episodes(conn, origin["session_id"], turns)
    except (OSError, sqlite3.Error):
        return []
    found = []
    for turn in turns:
        ids = episodes.get(turn, [])
        if turn in excluded or len(ids) != 1:
            break
        if not paths & {str(Path(v)) for v in ibl_literals(pulse_path, ids[0]) if v.startswith("/")}:
            break
        found.append(str(ids[0]))
    return found


def answer_for_episode(binding, agent, pulse_path, item):
    """자동 제시할 같은 소유자·에이전트의 완료 답변. 번호만으로 대화나 판본을 추측하지 않는다."""
    import principal
    from logging_utils import mask_secrets

    if not (binding and binding.turn_id and agent and principal.recall_allowed("associative")):
        return ""
    key = str(item["episode_id"])
    try:
        with readonly(pulse_path) as pulse:
            row = pulse.execute("""SELECT task_id FROM episode_log
                WHERE id=? AND started_at=? AND ended_at IS NOT NULL""",
                                (key, item["started_at"])).fetchone()
            if not row or not row[0]:
                return ""
            task = row[0]
        with readonly(binding.db_path) as conn:
            matches = conn.execute("""
                SELECT l.session_id, l.turn_id
                FROM conversation_task_links l
                JOIN conversation_turns t ON t.id=l.turn_id AND t.session_id=l.session_id
                JOIN conversation_sessions s ON s.id=l.session_id
                JOIN execution_identity e ON e.task_id=l.task_id AND e.agent_key=? || '@session:' || s.id
                WHERE l.task_id=? AND e.episode_id=? AND s.owner=? AND t.state='completed'
                  AND t.id<>? LIMIT 2""", (agent, task, key, binding.owner, binding.turn_id)).fetchall()
            if len(matches) != 1:
                return ""
            sid, turn = matches[0]
            if _excluded_turns(conn, sid, [turn]):
                return ""
            if set(sessions.history_episodes(conn, sid, [turn]).get(turn, [])) != {key}:
                return ""
            return mask_secrets(_answer(conn, sid, turn))
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError):
        return ""
