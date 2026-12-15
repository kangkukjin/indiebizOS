"""2026-12-15 시스템 AI 재사용 조사. 운영 DB는 읽기 전용, 결과는 집계만 출력한다."""
import datetime
import json
import re
import sqlite3
import sys
import unicodedata
from collections import Counter
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
START, END = "2026-12-01", "2026-12-15T13:54:00"  # 운영 기기 현지 시각
WEB = {"주소마다읽기", "본문에서찾기", "검색묶음추리기", "주소별발췌"}
SCRIPT_ID = re.compile(r'\[self:script\]\s*\{\s*id:\s*"([^"]+)"')


def db(name):
    connection = sqlite3.connect((DATA / name).as_uri() + "?mode=ro", uri=True)
    connection.execute("BEGIN")
    return closing(connection)


def script_logs():
    # 실행 로그의 초 단위 시각과 ID를 함께 쓴다. 일치만으로 호출자 신원을 보장하지 않는다.
    logs = []
    cutoff = datetime.datetime.fromisoformat(START).timestamp() - 86400
    for path in (DATA / "script_runs").glob("*.log"):
        name = unicodedata.normalize("NFC", path.stem.rsplit("-", 1)[0])
        if path.stat().st_mtime < cutoff:
            continue
        with path.open(errors="replace") as stream:
            match = re.match(r"^# (.+?) @ (\S+) exit=(-?\d+)", stream.readline(220))
            if not match or not START <= match[2] < END:
                continue
            logs.append((path, name, match[2]))
    return logs


def response(path):
    raw = path.read_text(errors="replace").partition("--- stdout ---\n")[2].partition("--- stderr ---")[0]
    return json.loads(raw)


def observe(world, tasks, history):
    logs = script_logs()
    seen, runs, direct, functions = set(), set(), set(), set()
    outcomes, totals, scripts, responses = Counter(), Counter(), Counter(), Counter()
    rows = world.execute("""
        SELECT id, task_id, user_message FROM episode_log
        WHERE agent='system_ai' AND source='usage' AND started_at>=? AND started_at<?
    """, (START, END))
    for episode, task, message in rows:
        channel = tasks.execute("SELECT requester_channel FROM tasks WHERE task_id=?", (task,)).fetchone()
        group = channel[0] if channel else "unknown"
        events = world.execute("""
            SELECT run_id, kind, ts, data FROM trajectory_event WHERE episode_id=?
            AND kind IN ('ibl.started','ibl.checkpoint','ibl.finished') ORDER BY event_seq
        """, (episode,))
        flags, names, parents = {"업무"}, set(), set()
        current = None
        for parent, kind, ts, data in events:
            parents.add(parent)
            event = json.loads(data)
            if kind == "ibl.started":
                assert current is None
                current = event
                begin, run = ts[:19], None
                flags.add("IBL 기록")
                totals[group, "프로그램 요청"] += 1
                continue
            assert current is not None
            if kind == "ibl.checkpoint":
                run = event["resume"]["run_id"]
                continue
            actions = set(current["actions"])
            heads = {s[3:] for s in actions if s.startswith("fn:")}
            if run:
                assert run not in runs
                runs.add(run)
                flags.add("체크포인트")
                if actions & {"sense:crawl", "sense:search"}:
                    flags.add("웹 경로")
                calls = history.execute("""
                    SELECT c.name, f.success, f.source_complete FROM function_calls f
                    JOIN components c ON c.key='idiom:'||f.function_id WHERE f.run_id=?
                """, (run,)).fetchall()
                if calls:
                    totals[group, "함수 포함 실행"] += 1
                    flags.add("관용구")
                    if any(s.startswith("table:") for s in actions):
                        flags.add("관용구와 table")
                        totals[group, "table 포함 실행"] += 1
                for name, success, complete in calls:
                    functions.add(name)
                    names.add(name)
                    outcomes[group, success, complete] += 1
                    if name in heads:
                        direct.add(name)
                        if name in WEB:
                            flags.update({"웹 경로", "웹 관용구"})
            if "self:workflow" in actions:
                totals[group, "workflow 요청"] += 1
            if "self:script" in actions:
                row = world.execute("SELECT code FROM ibl_code_corpus WHERE code_sha256=?",
                                    (current["code_sha256"],)).fetchone()
                assert row, "스크립트 원문 보존 범위 확인 필요"
                ids = set(SCRIPT_ID.findall(row[0]))
                is_list = '[self:script]{op:"list"}' in row[0]
                assert len(SCRIPT_ID.findall(row[0])) + int(is_list) == current["actions"].count("self:script")
                if is_list:
                    totals[group, "목록 요청"] += 1
                if run:
                    for path, name, stamp in logs:
                        if name not in ids or not begin <= stamp <= ts[:19]:
                            continue
                        assert path not in seen
                        seen.add(path)
                        result = response(path)
                        names.add(name)
                        flags.add("직접 스크립트")
                        scripts[group, name] += 1
                        responses[name, result.get("success"), result.get("published"),
                                  result.get("count") == 0] += 1
            current = None
        assert current is None and len(parents) <= 1
        if any(name in (message or "") for name in names):
            flags.add("요청에 이름 포함")
        if flags & {"직접 스크립트", "관용구"}:
            flags.add("하나 이상")
        totals.update((group, flag) for flag in flags)
    for group in sorted({key[0] for key in totals}):
        print(group, {key: n for (ch, key), n in totals.items() if ch == group})
    print("함수 전체 종류 / 본문에도 있는 종류", len(functions), len(direct))
    print("채널·성공·원천 완전", outcomes)
    print("직접 스크립트", scripts)
    print("성공·발행·빈 결과", responses)


def retrieval():
    # 조회 순위만 재현한다. 스크립트는 실행하지 않는다.
    sys.path.insert(0, str(ROOT / "backend"))
    import boot_paths  # noqa: F401
    from reusable_catalog import explicit_matches
    from script_mutation import registry_view

    registry = registry_view(DATA / "scripts/registry.yaml")
    rows = [{"id": name, "description": entry.get("description", "")}
            for name, entry in registry.items()]
    targets = [name for name in registry if len(name) >= 4]

    def found(query, target):
        return any(row["id"] == target for row, _ in explicit_matches(query, rows)[:10])

    print("현재 등록 / 비교 대상 / 정확한 이름 / 앞 절반", len(rows), len(targets),
          sum(found(name, name) for name in targets),
          sum(found(name[:(len(name) + 1) // 2], name) for name in targets))
    for query in ("블로그마을", "블로그 마을", "블로그마을주간갱신"):
        print(query, found(query, "블로그마을주간갱신"))


if __name__ == "__main__":
    with db("world_pulse.db") as w, db("system_ai_memory.db") as t, db("capability_history.db") as h:
        observe(w, t, h)
    retrieval()
