"""같은 턴의 앞 실행이 이미 읽은 것을 이번 실행이 다시 읽었는가 — 실행 기록이 아는 사실 한 줄.

설계: docs/READ_REUSE_ACROSS_PROGRAMS_DESIGN_2026_12_09.md 4.3절.

`reuse` 없이 돈 실행의 읽기가 같은 턴 앞 실행의 영수증과 재사용 열쇠가 같으면 결과의
`continuation.already_read` 에 [{run_id, calls, actions}] 를 싣는다. 지시가 아니라 사실이다.
세는 조건은 실행기가 `reuse` 로 영수증을 내줄 때의 조건과 같다(ibl_v2_runtime 의 호출 경로):
읽기 효과이고, 성공 값이 있고, 열쇠가 같고, 이 실행 안의 겹치는 쓰기 뒤가 아니고, 파일 지문이 같다.
그래서 `calls` 는 그 `run_id` 를 `reuse` 에 넣었다면 다시 부르지 않았을 호출 수다.

- 턴은 원장이 이미 적는 것으로 가른다(ibl_continuations.remember 의 conversation.turn_id, 없으면 task_id).
  둘 다 없는 실행(수동·앱 표면)에는 싣지 않는다.
- 폴더를 통째로 열지 않는다. 최근에 고쳐진 원장만, 상한 개수까지 읽기 전용으로 열고 영수증 본문(값)은 읽지 않는다.
- 앞 실행의 영수증이라도 그 뒤 같은 턴의 다른 실행이 겹치는 자원에 썼으면 견주지 않는다. 한 실행 안에서
  원장이 하는 무효화(Journal.begin)를 턴으로 넓힌 것이다 — 브라우저 화면처럼 지문이 없는 상태를
  "이미 읽었다"고 알리지 않는다. 자원을 선언하지 않은 쓰기는 모든 읽기와 겹친다(resources_overlap).
- 싣지 않는 실행: `reuse` 를 붙인 실행(건너뛴 사유는 result.reuse 가 말한다), 쓰기가 있었던 실행
  (state_change_possible), 영수증을 남길 수 없는 상태(blocked·uncertain)로 끝난 실행.
"""
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

WINDOW_SECONDS = 6 * 3600   # 이보다 오래 고쳐지지 않은 원장은 같은 턴의 앞 실행으로 보지 않는다
MAX_JOURNALS = 64           # 한 번에 여는 원장 수 상한(최근 것부터)
MAX_ROWS = 5                # 결과에 싣는 앞 실행 수 상한

_TURN = ("SELECT json_extract(request,'$.conversation.turn_id'), json_extract(request,'$.task_id') "
         "FROM continuation")
_CALLS = ("SELECT json_extract(receipt,'$.reuse_key'), json_type(receipt,'$.value'), "
          "json_extract(receipt,'$.reuse_disabled'), json_type(receipt,'$.model_identity'), "
          "json_extract(receipt,'$.resource_state'), resources, reusable, state_change "
          "FROM calls WHERE (reusable=1 AND receipt IS NOT NULL) OR state_change=1 ORDER BY rowid")


def turn_of(db):
    """이 원장의 실행이 속한 턴. 대화 턴이 있으면 그것, 없으면 작업 id, 둘 다 없으면 None."""
    try:
        row = db.execute(_TURN).fetchone()
    except sqlite3.Error:
        return None
    return (row[0] or row[1] or None) if row else None


def earlier_runs(root, own_run_id, turn, started):
    """같은 턴에서 `started` 전에 끝난 실행들, 오래된 것부터: [(시작 시각, run_id, {열쇠: (지문, 자원)}, [쓰기 자원])]."""
    now, recent = time.time(), []
    with os.scandir(root) as entries:
        for entry in entries:
            name = entry.name
            if not name.endswith('.sqlite') or name[:-7] == own_run_id or entry.is_symlink():
                continue
            try:
                modified = entry.stat().st_mtime
            except OSError:
                continue
            if now - modified <= WINDOW_SECONDS:
                recent.append((modified, entry.path, name[:-7]))
    recent.sort(reverse=True)
    runs = []
    for _, path, run_id in recent[:MAX_JOURNALS]:
        try:
            with closing(sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True, timeout=0.5)) as db:
                if turn_of(db) != turn:
                    continue
                times = db.execute('SELECT created,ended FROM lifecycle').fetchone()
                if not times or times[1] is None or times[1] > started:
                    continue    # 아직 도는 실행·이 실행과 겹쳐 돈 실행은 '앞 실행'이 아니다
                rows = db.execute(_CALLS).fetchall()
        except (sqlite3.Error, OSError, ValueError):
            continue
        receipts, writes = {}, []
        for key, has_value, disabled, is_model, state, resources, reusable, state_change in rows:
            footprint = json.loads(resources) if resources else None
            if state_change:
                writes.append(footprint)
            if reusable and key and has_value and not disabled and not is_model:
                receipts.setdefault(key, (json.loads(state) if state else None, footprint))
        runs.append((times[0], run_id, receipts, writes))
    runs.sort(key=lambda run: run[0])
    return runs


def note_already_read(journal, runtime, result, reuse):
    """끝난 실행의 result['continuation'] 에 already_read 를 싣는다. 실을 것이 없으면 아무것도 바꾸지 않는다."""
    continuation = result.get('continuation') if isinstance(result, dict) else None
    fresh = getattr(runtime, 'fresh_reads', None)
    if reuse or not fresh or not isinstance(continuation, dict) or continuation.get('state_change_possible'):
        return
    try:
        from ibl_run_journal import resources_overlap
        with journal.lock:
            turn = turn_of(journal.db)
            started = journal.db.execute('SELECT created FROM lifecycle').fetchone()[0]
        if not turn:
            return
        known = {}
        for _, run_id, receipts, writes in earlier_runs(journal.root, journal.run_id, turn, started):
            if writes:
                known = {key: entry for key, entry in known.items()
                         if not any(resources_overlap(entry[2], write) for write in writes)}
            for key, (state, footprint) in receipts.items():
                known[key] = (run_id, state, footprint)
        found = {}
        for key, action, freshness in list(fresh):
            entry = known.get(key)
            if entry is None or (freshness and entry[1] != freshness):
                continue    # 없는 열쇠이거나, 그 뒤 파일이 바뀌어 reuse 였어도 새로 읽었을 호출
            row = found.setdefault(entry[0], {'run_id': entry[0], 'calls': 0, 'actions': []})
            row['calls'] += 1
            if action not in row['actions']:
                row['actions'].append(action)
        if found:
            continuation['already_read'] = sorted(found.values(), key=lambda row: -row['calls'])[:MAX_ROWS]
    except Exception:
        return  # 관측이다. 여기의 실패가 이미 끝난 실행의 결과를 바꾸지 않는다.
