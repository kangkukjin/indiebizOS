"""같은 턴에서 첫 읽기 직후, 다음 프로그램 검사 때, 재조회 후의 근거를 나누어 제공한다.

첫 결과의 read_sources는 방금 읽은 원천 종류만, 검사 시 read_candidate는 동일 입력 후보만 알린다.
어느 쪽도 reuse를 지정하거나 다음 실행의 신선도·권한·계약 검사를 대신하지 않는다.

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
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

WINDOW_SECONDS = 6 * 3600   # 이보다 오래 고쳐지지 않은 원장은 같은 턴의 앞 실행으로 보지 않는다
MAX_JOURNALS = 64           # 한 번에 여는 원장 수 상한(최근 것부터)
MAX_ROWS = 5                # 결과에 싣는 앞 실행 또는 액션 수 상한
REUSE_WHEN = "이전 시점으로 충분할 때만 reuse_args를 합치세요. 최신 조회·재확인에는 reuse를 쓰지 마세요."

_TURN = ("SELECT json_extract(request,'$.conversation.turn_id'), json_extract(request,'$.task_id'), "
         "json_extract(request,'$.conversation.session_id') FROM continuation")
_CALLS = ("SELECT json_extract(receipt,'$.reuse_key'), json_type(receipt,'$.value'), "
          "json_extract(receipt,'$.reuse_disabled'), json_type(receipt,'$.model_identity'), "
          "json_extract(receipt,'$.resource_state'), resources, reusable, state_change, "
          "json_extract(receipt,'$.access_scope') "
          "FROM calls WHERE (reusable=1 AND receipt IS NOT NULL) OR state_change=1 ORDER BY rowid")
_PROBE = ("SELECT json_extract(receipt,'$.action'), json_extract(receipt,'$.reuse_parts.args'), "
          "json_extract(receipt,'$.reuse_parts.target_node') FROM calls WHERE reusable=1 "
          "AND receipt IS NOT NULL AND json_type(receipt,'$.value') IS NOT NULL "
          "AND json_type(receipt,'$.model_identity') IS NULL "
          "AND coalesce(json_extract(receipt,'$.reuse_disabled'),0)=0 "
          "AND json_extract(receipt,'$.access_scope')=?")


def turn_of(db):
    """이 원장의 실행이 속한 턴. 대화 턴이 있으면 그것, 없으면 작업 id, 둘 다 없으면 None."""
    try:
        row = db.execute(_TURN).fetchone()
    except sqlite3.Error:
        return None
    return _turn(*row) if row else None


def _turn(turn_id, task, session):
    if turn_id:
        return ('turn', session, turn_id)
    return ('task', task) if task else None


def earlier_runs(root, own_run_id, turn, started, *, probe=False):
    """시작 순으로 실행·읽기·쓰기 반환. 검사 때는 입력 지문만, 재조회 대조 때는 실행 열쇠와 자원을 읽는다."""
    from ibl_run_journal import receipt_access_scope
    scope = receipt_access_scope()
    now, recent = time.time(), []
    with os.scandir(root) as entries:
        for entry in entries:
            name = entry.name
            if not re.fullmatch(r'[0-9a-f]{32}\.sqlite', name) or name[:-7] == own_run_id or entry.is_symlink():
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
                db.execute("BEGIN")
                if turn_of(db) != turn:
                    continue
                times = db.execute('SELECT created,ended,status,source_complete FROM lifecycle').fetchone()
                if not times or times[1] is None or times[1] > started:
                    if probe:
                        return []  # 진행 중인 쓰기가 있을 수 있다.
                    continue
                if probe:
                    # reuse 하나가 그 실행의 다른 읽기까지 되살릴 수 있다. 쓰기 경계를 넘겨 추천하지 않는다.
                    changes = db.execute("SELECT 1 FROM calls WHERE state_change=1 LIMIT 1").fetchone()
                    from script_workspace import current_scope
                    workspace = db.execute("SELECT scope FROM file_workspace").fetchone()
                    rows = (db.execute(_PROBE, (scope,)).fetchall()
                            if times[2:] == ('completed', 1) and not changes
                            and workspace == (current_scope(),) else [])
                    runs.append((times[0], run_id, rows, times[1] if changes else None))
                    continue
                rows = db.execute(_CALLS).fetchall()
        except (sqlite3.Error, OSError, ValueError):
            if probe:
                return []  # 앞선 쓰기 여부가 불명확하다.
            continue
        receipts, writes = {}, []
        for key, has_value, disabled, is_model, state, resources, reusable, state_change, access in rows:
            footprint = json.loads(resources) if resources else None
            if state_change:
                writes.append(footprint)
            if reusable and key and has_value and not disabled and not is_model and access == scope:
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
        if (result.get("success") and result.get("source_complete") and not journal.resuming
                and continuation.get("read_calls") == len(fresh) and not continuation.get("model_calls")):
            counts = Counter(action for _, action, _ in fresh)
            sources = dict(sorted(counts.items(), key=lambda row: (-row[1], row[0]))[:MAX_ROWS])
            if len(json.dumps(sources, ensure_ascii=False)) <= 240:
                continuation["read_sources"] = sources
                continuation["reuse_when"] = REUSE_WHEN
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


def _literal_reads(plan):
    """실행하지 않고 알 수 있는 직접 호출만 비교한다. 동적 값과 호출 본문은 추측하지 않는다."""
    from common.expression_ops import callable_identity
    from ibl_callable_contract import UNRESOLVED, normalize, selected
    from ibl_v2_analysis import constant_value
    from ibl_v2_ir import digest, digest_packed
    from ibl_v2_preflight import children

    signatures = set()
    stack = [plan.root]
    while stack:
        node = stack.pop()
        if node.kind != 'call':
            stack.extend(children(node))
            continue
        data = node.data
        action = f"{data['node']}:{data['action']}"
        spec = plan.registry.get(action)
        if not spec:
            continue
        args = constant_value(data['params'])
        if args is UNRESOLVED or not isinstance(args, dict):
            continue
        args = normalize(spec.contract, args)
        contract = selected(spec.contract, args)
        if contract.get('per_run') or contract['effects'] not in (['read_external'], ['unknown']):
            continue
        signatures.add((action, digest({'digest': digest_packed(callable_identity(args))}),
                        digest(data.get('target'))))
    return signatures


def offer_on_check(plan, root, checked):
    """같은 턴의 검사 결과에 선택지 하나만 싣는다. 검사한 요청·실행 인자는 바꾸지 않는다."""
    try:
        import conversation_sessions
        import thread_context
        binding = conversation_sessions.effect_current()
        turn = _turn(getattr(binding, 'turn_id', None), thread_context.get_current_task_id(),
                     getattr(binding, 'session_id', None))
        if not turn or not root.is_dir() or not checked.get('ok'):
            return
        probes = _literal_reads(plan)
        if not probes:
            return
        recent = earlier_runs(root, None, turn, time.time(), probe=True)
        last_write = max((end or 0 for _, _, _, end in recent), default=0)
        best = None
        for created, run_id, rows, _ in recent:
            matches = probes.intersection(rows)
            if matches and created > last_write and (not best or len(matches) >= best[0]):
                best = len(matches), run_id, matches
        if best:
            count, source, matches = best
            checked['read_candidate'] = {
                'actions': sorted({row[0] for row in matches})[:MAX_ROWS], 'matching_inputs': count,
                'reuse_args': {'reuse': {'run_id': source, 'models': False}},
                'when': REUSE_WHEN}
    except Exception:
        return  # 검사 결과와 실행 권한에는 영향이 없는 제안이다.


def read_metrics(result):
    """실제 반환 사본에서 확인한 제시·적중·재조회. 원문·인자·경로는 궤적에 복제하지 않는다."""
    if not isinstance(result, dict):
        return {}
    info = {}
    cont = result.get('continuation') or {}
    if cont.get('read_sources'):
        info.update(offered_run=cont['reuse_args']['reuse']['run_id'], offered_calls=cont['read_calls'])
    if result.get('read_candidate'):
        choice = result['read_candidate']
        info.update(candidate_run=choice['reuse_args']['reuse']['run_id'], matching_inputs=choice['matching_inputs'])
    if cont.get('already_read'):
        info['repeat_calls'] = sum(row['calls'] for row in cont['already_read'])
    reuse = result.get('reuse')
    if reuse and 'reused_calls' in reuse:
        info.update(requested_run=reuse['run_id'], read_hits=reuse['reused_calls'] - reuse.get('model_calls', 0))
    return info
