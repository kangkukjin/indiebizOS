"""Cross-ledger read contracts on synthetic stores; no live DB writes or providers."""
import boot_paths  # noqa: F401
import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from execution_trace import ExecutionTrace
from execution_trace_scope import TraceAccess
from episode_logger import trajectory_run_id

FIXTURE = json.loads((Path(__file__).parent / 'fixtures/execution_trace_cases.json').read_text())
ACCESS = TraceAccess(None, True)


@pytest.fixture
def trace(tmp_path):
    (tmp_path / 'data/spill/supervision').mkdir(parents=True)
    (tmp_path / 'projects/project-a').mkdir(parents=True)
    (tmp_path / 'projects/project-b').mkdir()
    (tmp_path / 'projects/projects.json').write_text(json.dumps([
        {'id': p, 'type': 'project', 'path': str(tmp_path / 'projects' / p)} for p in FIXTURE['projects']]))
    pulse = tmp_path / 'data/world_pulse.db'
    with sqlite3.connect(pulse) as c:
        c.executescript('''CREATE TABLE episode_log(id INTEGER PRIMARY KEY,task_id,run_id,parent_run_id,ended_at,started_at,log);
            CREATE TABLE trajectory_event(run_id,event_seq,episode_id,task_id,parent_run_id,ts,kind,data,source,
            PRIMARY KEY(run_id,event_seq));''')
        for eid, task in [(1, 'shared-task'), (2, 'shared-task'), (3, 'concurrent-task')]:
            c.execute('INSERT INTO episode_log VALUES(?,?,?,?,?,?,?)',
                      (eid, task, trajectory_run_id(task), '', 'closed', '2026-09-11T10:00:00', 'raw episode log'))
        for seq, e in enumerate(FIXTURE['events'], 1):
            c.execute('INSERT INTO trajectory_event VALUES(?,?,?,?,?,?,?,?,?)',
                      (trajectory_run_id('shared-task'), seq, 1, 'shared-task', '', '2026-09-11T10:00:00', e['kind'], json.dumps(e['data']), 'usage'))
        c.execute('INSERT INTO trajectory_event VALUES(?,?,?,?,?,?,?,?,?)',
                  (trajectory_run_id('shared-task'), 100, 2, 'shared-task', '', '', 'other.project', '{}', 'usage'))
        c.execute('INSERT INTO trajectory_event VALUES(?,?,?,?,?,?,?,?,?)',
                  (trajectory_run_id('concurrent-task'), 1, 3, 'concurrent-task', '', '', 'other.task', '{}', 'usage'))
    from conversation_db import ConversationDB
    from execution_identity import record
    for p, eid in [('project-a', 1), ('project-b', 2)]:
        db = tmp_path / 'projects' / p / 'conversations.db'
        ConversationDB(str(db)).create_task('shared-task', 'requester', 'gui', 'raw task request', 'Display Name')
        with sqlite3.connect(db) as c:
            c.execute("UPDATE tasks SET status='completed',result='task result bytes' WHERE task_id='shared-task'")
        record(db, 'agent-a', 'shared-task', eid)
    # These are observations of the same event, followed by an actual repeated write.
    write = {'episode_id': 1, 'run': trajectory_run_id('shared-task'), 'event_seq': 8,
             'task': 'shared-task', 'event': 'write', 'gate': 'fixture'}
    (tmp_path / 'data/write_ledger.jsonl').write_text(json.dumps(write) + '\n' + json.dumps(write) + '\n')
    return ExecutionTrace(tmp_path), tmp_path


def pages(service, **kwargs):
    out, cursor = [], None
    for _ in range(100):
        page = service.query(ACCESS, cursor=cursor, **kwargs)
        out.append(page)
        cursor = page['next_cursor']
        if not cursor:
            return out
    pytest.fail('non-advancing cursor')


def source_files(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file() and p.suffix not in {'.db-shm', '.db-wal'}}


def test_cost_rounds_parent_child_and_snapshot_dedup(trace):
    svc, root = trace
    before = source_files(root)
    result = pages(svc, episode_id=1, limit=2)
    assert all(p['status'] == 'ok' for p in result), result
    assert result[-1]['usage']['measured'] == FIXTURE['expected_usage']
    assert result[-1]['usage']['records'] == 3
    events = [e for p in result for e in p['events']]
    assert len([e for e in events if e['source'] == 'writes']) + sum(len(e.get('observations', [])) for e in events) == 2
    assert all(e['kind'] not in {'other.project', 'other.task'} for e in events)
    assert all('raw original' not in json.dumps(e) for e in events)
    assert source_files(root) == before


def test_same_task_other_project_and_same_agent_concurrency(trace):
    svc, _ = trace
    a = svc.query(ACCESS, project='project-a', owner='agent-a', task_id='shared-task')
    b = svc.query(ACCESS, project='project-b', owner='agent-a', task_id='shared-task')
    assert a['identity']['episode_ids'] == [1]
    assert b['identity']['episode_ids'] == [2]
    assert a['identity']['run_id'] == b['identity']['run_id']
    assert b['events'][0]['kind'] == 'other.project'
    denied = svc.query(TraceAccess(frozenset({'project-a'}), True), episode_id=2)
    assert denied['status'] == 'forbidden'
    assert 'identity' not in denied


def test_missing_empty_lock_corrupt_and_no_mutation(trace):
    svc, root = trace
    from episode_logger import read_trajectory_page
    from trace_read import jsonl_page
    assert read_trajectory_page(root / 'data/no.db', [1])['status'] == 'missing'
    assert not (root / 'data/no.db').exists()
    assert read_trajectory_page(root / 'data/world_pulse.db', [99])['status'] == 'empty'
    db = sqlite3.connect(root / 'data/world_pulse.db')
    db.execute('BEGIN EXCLUSIVE')
    try:
        assert read_trajectory_page(root / 'data/world_pulse.db', [1])['status'] == 'unavailable'
    finally:
        db.rollback(); db.close()
    path = root / 'bad.db'; path.write_text('not sqlite')
    assert read_trajectory_page(path, [1])['status'] == 'malformed'
    path = root / 'data/write_ledger.jsonl'
    with path.open('a') as f:
        f.write('{bad}\n{"cut":')
    page = jsonl_page('writes', path)
    assert page['status'] == 'partial'
    assert 'truncated_tail' in page['reason'] and 'malformed_record' in page['reason']


def test_pagination_frozen_append_rotation_and_delete(trace):
    svc, root = trace
    first = svc.query(ACCESS, episode_id=1, limit=1)
    with sqlite3.connect(root / 'data/world_pulse.db') as c:
        c.execute('INSERT INTO trajectory_event VALUES(?,?,?,?,?,?,?,?,?)',
                  (trajectory_run_id('shared-task'), 101, 1, 'shared-task', '', '', 'late.complete', '{}', 'usage'))
    cursor = first['next_cursor']; kinds = []
    while cursor:
        page = svc.query(ACCESS, episode_id=1, limit=1, cursor=cursor)
        assert not page['cursor_expired']
        kinds += [e['kind'] for e in page['events']]
        cursor = page['next_cursor']
    assert 'late.complete' not in kinds
    assert any(e['kind'] == 'late.complete' for p in pages(svc, episode_id=1) for e in p['events'])
    path = root / 'data/write_ledger.jsonl'
    path.rename(root / 'data/write_ledger.jsonl.1')
    path.write_text('')
    page = svc.query(ACCESS, episode_id=1, limit=1, cursor=first['next_cursor'])
    assert page['cursor_expired'] and page['partial']
    assert page['next_cursor'] is None


def test_runtime_conflict_late_completion_never_repairs(trace):
    svc, root = trace
    svc.runtime_probe = lambda ids: {'status': 'running', 'episode_ids': ids, 'observed_at': 'now'}
    before = source_files(root)
    row = svc.query(ACCESS, episode_id=1)
    assert row['state']['task'] == 'completed'
    assert row['state']['assessment'] == 'conflict'
    assert source_files(root) == before
    svc.runtime_probe = lambda ids: {'status': 'unknown'}
    assert svc.query(ACCESS, episode_id=1)['state']['task'] == 'completed'


def add_store(svc, root, *, duplicate=False):
    from supervision_store import TurnStore
    store_id = 'a' * 32
    store = TurnStore(root / 'data/spill/supervision' / store_id)
    ev = store.evidence('PRIVATE EVIDENCE' * 10)
    row = store.log('tool.finished', task_id='shared-task', result=ev)
    if duplicate:
        store.sequence = 0
        store.log('tool.finished', task_id='shared-task', result=ev)
    with sqlite3.connect(root / 'data/world_pulse.db') as c:
        c.execute('INSERT INTO trajectory_event VALUES(?,?,?,?,?,?,?,?,?)',
                  (trajectory_run_id('shared-task'), 9, 1, 'shared-task', '', '',
                   'supervision.tool.finished', json.dumps({**row, 'store': str(store.directory)}), 'usage'))
    return store, ev


def test_evidence_inspection_bounds_hash_missing_and_permissions(trace):
    svc, root = trace
    store, ev = add_store(svc, root)
    page = svc.query(ACCESS, episode_id=1)
    ref = page['links']['evidence'][0]['source_ref']
    before = source_files(root)
    doc = svc.document(ACCESS, ref, episode_id=1, limit=12)
    assert doc['text'] == 'PRIVATE EVID'
    assert doc['next_offset'] == 12
    assert not store.evidence_coverage and not store.coverage
    assert source_files(root) == before
    assert svc.document(ACCESS, ref, episode_id=2)['status'] == 'forbidden'
    assert svc.document(TraceAccess(None, False), ref, episode_id=1)['status'] == 'forbidden'
    assert svc.document(ACCESS, '../../secret', episode_id=1)['status'] == 'forbidden'
    assert svc.document(ACCESS, ref, episode_id=1, offset=-1)['status'] == 'malformed'
    assert svc.document(ACCESS, ref, episode_id=1, limit=12001)['status'] == 'malformed'
    (store.directory / (ev['id'] + '.txt')).unlink()
    assert svc.document(ACCESS, ref, episode_id=1)['status'] == 'missing'
    (store.directory / (ev['id'] + '.txt')).symlink_to(root / 'data/world_pulse.db')
    assert svc.document(ACCESS, ref, episode_id=1)['status'] == 'forbidden'


def test_problem_chart_is_listed_by_name_among_the_trace_documents(trace):
    """사람이 보는 길: 차트의 마지막 판본이 '원문 페이지' 목록에 이름으로 오른다. 사건의 근거 목록 속에서 찾게 두지 않는다."""
    from types import SimpleNamespace
    import deep_execution
    from problem_chart import Chart
    svc, root = trace
    store, _ = add_store(svc, root)
    empty = svc.query(ACCESS, episode_id=1)
    assert not any(d['label'] == '문제공간차트' for d in empty['links']['documents']) and 'path' not in empty  # 안 쓴 턴에는 없다
    chart = Chart()
    chart.add_step({'branch': '지역 공급', 'judgment': '가까운 곳부터 본다',
                    'others': [{'branch': '공개 장터', 'why': '지역 조사가 막히면'}]}, '목록 2건', '개별 글을 연다')
    channel = SimpleNamespace(chart=chart, current={'task_framing': '녹음기 중고를 찾는다'}, research_context=None)
    controller = SimpleNamespace(_framing_channel=channel, store=store,
                                 log=lambda kind, **fields: store.log(kind, task_id='shared-task', **fields))
    ref = deep_execution.save_chart(controller, 'turn_closed')
    assert deep_execution.save_chart(controller, 'turn_closed') is None      # 달라진 것이 없으면 다시 남기지 않는다
    page = svc.query(ACCESS, episode_id=1)
    listed = [d for d in page['links']['documents'] if d['label'] == '문제공간차트']
    assert len(listed) == 1 and listed[0]['status'] == 'ok'
    text = svc.document(ACCESS, listed[0]['source_ref'], episode_id=1)['text']
    assert text.startswith('# 문제공간차트 — 녹음기 중고를 찾는다') and '안 감: 길2 공개 장터 — 지역 조사가 막히면' in text
    snapshot = next(e for e in page['events'] if e['kind'] == 'supervision.chart.snapshot')
    assert snapshot['summary']['records'] == 1 and snapshot['summary']['reason'] == 'turn_closed'
    chart.add_step({'branch': '길2', 'judgment': '장터로 옮긴다'}, '지역 글 접근 거부', '시세를 견준다')
    later = deep_execution.save_chart(controller, 'turn_closed')
    assert later['id'] != ref['id']
    listed = [d for d in svc.query(ACCESS, episode_id=1)['links']['documents'] if d['label'] == '문제공간차트']
    assert len(listed) == 1 and '장터로 옮긴다' in svc.document(ACCESS, listed[0]['source_ref'], episode_id=1)['text']
    # 다른 턴이 이 실행을 열 때 길 기록은 첫 쪽에 실려 온다. 원문 목록에서 한 번 더 열게 두지 않는다.
    first = svc.query(ACCESS, episode_id=1)
    assert list(first)[:2] == ['status', 'path'] and '장터로 옮긴다' in first['path']['text']
    assert first['path']['full_chars'] == len(svc.document(ACCESS, listed[0]['source_ref'], episode_id=1)['text'])
    (store.directory / 'problem_chart.json').write_text('{"id": "../../secret"}')   # 손잡이는 내용 주소만 가리킬 수 있다
    blocked = svc.query(ACCESS, episode_id=1)
    assert not any(d['label'] == '문제공간차트' for d in blocked['links']['documents']) and 'path' not in blocked


def test_the_path_record_outlives_the_seven_day_sweep_while_its_episode_is_remembered(trace, monkeypatch):
    """2026-11-27 판정: 문제공간차트는 그 실행의 일화가 남아 있는 동안 남는다.

    7일 청소는 턴 저장소를 통째로 지웠고, 그 뒤 지난 턴의 길은 일화 기억의 요청문 한 줄로만 남았다. 차트 파일만
    남겨서는 열리지 않는다 — 흔적 조회가 저장소의 주인을 사건 파일 첫 줄로 확인하는데 그 파일도 지워진다.
    그래서 차트 손잡이가 자기 일을 적어 두고, 사건 파일이 없을 때는 그것으로 확인한다.
    """
    import os
    import time
    from types import SimpleNamespace
    import deep_execution
    import episode_recall
    from common import spill
    from problem_chart import Chart
    svc, root = trace
    monkeypatch.setattr(spill, "_root", lambda: str(root / 'data/spill'))
    store, _ = add_store(svc, root)
    with sqlite3.connect(root / 'data/world_pulse.db') as c:
        c.execute('INSERT INTO trajectory_event VALUES(?,?,?,?,?,?,?,?,?)',
                  (trajectory_run_id('shared-task'), 10, 1, 'shared-task', '', '',
                   'supervision.turn.opened', json.dumps({'store': str(store.directory)}), 'usage'))
    chart = Chart()
    chart.add_step({'branch': '지역 공급', 'judgment': '가까운 곳부터 본다',
                    'others': [{'branch': '공개 장터', 'why': '지역 조사가 막히면'}]}, '목록 2건', '개별 글을 연다')
    channel = SimpleNamespace(chart=chart, current={'task_framing': '녹음기 중고를 찾는다'}, research_context=None)
    controller = SimpleNamespace(_framing_channel=channel, store=store, task='shared-task',
                                 log=lambda kind, **fields: store.log(kind, task_id='shared-task', **fields))
    ref = deep_execution.save_chart(controller, 'turn_closed')
    pointer = store.directory / 'problem_chart.json'
    assert json.loads(pointer.read_text())['task_id'] == 'shared-task'

    def age():
        old = time.time() - 30 * 24 * 3600
        for path in store.directory.iterdir():
            os.utime(path, (old, old))

    age()
    keep = episode_recall.path_record_keep(root)
    names = {'problem_chart.json', 'problem_chart.md', ref['id'] + '.txt', ref['id'] + '.evidence.json'}
    assert {os.path.basename(path) for path in keep} == names
    assert spill.gc_evidence(keep=keep) > 0
    assert {path.name for path in store.directory.iterdir()} == names           # 근거 원문과 사건 파일은 지워진다
    page = svc.query(ACCESS, episode_id=1)
    assert '가까운 곳부터 본다' in page['path']['text']
    listed = [d for d in page['links']['documents'] if d['label'] == '문제공간차트']
    assert len(listed) == 1 and listed[0]['status'] == 'ok'
    assert '안 감: 길2 공개 장터' in svc.document(ACCESS, listed[0]['source_ref'], episode_id=1)['text']
    assert episode_recall.path_records(root, [1]) == {1}                         # 일화 기억의 줄에도 길 기록이 있다고 뜬다

    # 손잡이가 다른 일을 적고 있으면 열리지 않는다
    written = json.loads(pointer.read_text())
    pointer.write_text(json.dumps({**written, 'task_id': 'concurrent-task'}))
    other = svc.query(ACCESS, episode_id=1)
    assert 'path' not in other and not any(d['label'] == '문제공간차트' for d in other['links']['documents'])
    assert svc.document(ACCESS, listed[0]['source_ref'], episode_id=1)['status'] == 'forbidden'
    # 일을 적지 않은 손잡이(이 수리 전에 남긴 차트)는 사건 파일이 지워지면 열 길이 없으므로 남기지 않는다
    pointer.write_text(json.dumps({k: v for k, v in written.items() if k != 'task_id'}))
    assert episode_recall.path_record_keep(root) == set()
    pointer.write_text(json.dumps(written))
    assert len(episode_recall.path_record_keep(root)) == 4

    # 사건 기록을 읽지 못한 날에는 가리지 않고 남긴다
    monkeypatch.setattr(episode_recall, 'recorded_stores', lambda base: None)
    assert len(episode_recall.path_record_keep(root)) == 4
    monkeypatch.undo()
    monkeypatch.setattr(spill, "_root", lambda: str(root / 'data/spill'))
    assert episode_recall.recorded_stores(root / 'nowhere') is None

    # 일화가 지워지면 닿을 길이 없다. 다음 청소에서 차트도 지워진다
    with sqlite3.connect(root / 'data/world_pulse.db') as c:
        c.execute('DELETE FROM trajectory_event WHERE episode_id=1')
    assert episode_recall.recorded_stores(root) == set()
    age()
    assert spill.gc_evidence(keep=episode_recall.path_record_keep(root)) == 4 and not store.directory.exists()


def test_consciousness_stream_metadata_and_evidence_are_readable(trace):
    svc, root = trace
    store, _ = add_store(svc, root)
    evidence = store.evidence({"type": "thinking", "content": "자료 조건 확인"})
    store.log("model.stream", task_id="shared-task", role="consciousness",
              phase="plan_completion", call_id="planning-call", event_type="thinking",
              first_elapsed_s=12.5, elapsed_s=12.6, chunks=1, evidence=evidence)
    page = svc.query(ACCESS, episode_id=1)
    event = next(e for e in page["events"] if e["kind"] == "supervision.model.stream")
    assert event["summary"]["event_type"] == "thinking"
    assert event["summary"]["first_elapsed_s"] == 12.5
    assert event["summary"]["chunks"] == 1
    assert event["summary"]["call_id"] == "planning-call"
    assert "자료 조건 확인" not in json.dumps(page, ensure_ascii=False)
    doc = svc.document(ACCESS, event["links"][0]["source_ref"], episode_id=1)
    assert json.loads(doc["text"])["content"] == "자료 조건 확인"


def test_supervision_restarted_seq_is_ambiguous_not_collapsed(trace):
    svc, root = trace
    add_store(svc, root, duplicate=True)
    page = svc.query(ACCESS, episode_id=1)
    rows = [r for r in page['events'] if r['source'] == 'supervision']
    assert len(rows) == 2
    assert rows[0]['source_record_id'] != rows[1]['source_record_id']
    assert 'ambiguous_supervision_sequence' in page['diagnostics']


def test_response_review_hash_cas_remain_owner_contract(trace):
    svc, root = trace
    store, _ = add_store(svc, root)
    store.put_response('unapproved original')
    store.log('response.delivered', task_id='shared-task', response=store.manifest())
    ref = [r for r in svc.query(ACCESS, episode_id=1)['links']['evidence'] if r['label'] == 'response'][0]['source_ref']
    assert svc.document(ACCESS, ref, episode_id=1)['status'] == 'missing'
    (store.directory / 'review_status.json').write_text(json.dumps({'status': 'UNKNOWN', 'response': store.manifest()}))
    assert svc.document(ACCESS, ref, episode_id=1)['status'] == 'forbidden'
    (store.directory / 'review_status.json').write_text(json.dumps({'status': 'ACHIEVED', 'response': store.manifest()}))
    before = source_files(root)
    assert svc.document(ACCESS, ref, episode_id=1)['text'] == 'unapproved original'
    assert not store.fully_read()
    assert source_files(root) == before
    store.patch(1, [{'id': '0', 'hash': store.blocks[0]['hash'], 'text': 'changed after review'}])
    assert svc.document(ACCESS, ref, episode_id=1)["status"] == "forbidden"
    with pytest.raises(ValueError):
        store.patch(1, [{'id': '0', 'hash': store.blocks[0]['hash'], 'text': 'stale'}])


def test_jsonl_read_budget_advances(trace, monkeypatch):
    from trace_read import jsonl_page
    import trace_read
    _, root = trace
    monkeypatch.setattr(trace_read, 'JSON_BYTES', 30)
    path = root / 'data/budget.jsonl'
    path.write_text(''.join(json.dumps({'task': 'unrelated', 'x': i}) + '\n' for i in range(20)))
    page = jsonl_page('test', path, predicate=lambda r: False)
    assert page['more'] and page['high_water']['after'] > 0
    cursor = page['high_water']; total = page['scanned_bytes']
    while not cursor['done']:
        page = jsonl_page('test', path, cursor, predicate=lambda r: False)
        total += page['scanned_bytes']; cursor = page['high_water']
    assert total == path.stat().st_size


def test_bad_cursor_and_changed_task_metadata(trace):
    svc, root = trace
    page = svc.query(ACCESS, episode_id=1, limit=1)
    assert svc.query(ACCESS, episode_id=2, cursor=page['next_cursor'])['status'] == 'forbidden'
    with sqlite3.connect(root / 'projects/project-a/conversations.db') as c:
        c.execute("UPDATE tasks SET status='pending'")
    changed = svc.query(ACCESS, episode_id=1, cursor=page['next_cursor'])
    assert changed['cursor_expired']


def test_task_without_recorded_owner_cannot_claim_requested_scope(trace):
    svc, root = trace
    with sqlite3.connect(root / 'projects/project-a/conversations.db') as c:
        c.execute("DELETE FROM execution_identity")
    result = svc.query(ACCESS, project='project-a', owner='agent-a', task_id='shared-task')
    assert result['status'] == 'partial'
    assert 'state' not in result


def test_episode_log_pages_detect_content_change_even_same_length(trace):
    svc, root = trace
    summary = svc.query(ACCESS, episode_id=1)
    ref = summary['links']['documents'][0]['source_ref']
    page = svc.document(ACCESS, ref, episode_id=1, limit=3)
    with sqlite3.connect(root / 'data/world_pulse.db') as c:
        c.execute("UPDATE episode_log SET log='RAW episode log' WHERE id=1")
    next_page = svc.document(ACCESS, ref, episode_id=1, offset=3, cursor=page['next_cursor'])
    assert next_page['reason'] == 'cursor_expired'


def test_supervision_file_bound_frozen_before_later_trajectory_page(trace):
    svc, root = trace
    store, _ = add_store(svc, root)
    page = svc.query(ACCESS, episode_id=1, limit=1)
    store.log('late.added', task_id='shared-task')
    cursor = page['next_cursor']; kinds = []
    while cursor:
        page = svc.query(ACCESS, episode_id=1, limit=1, cursor=cursor)
        kinds.extend(e['kind'] for e in page['events'])
        cursor = page['next_cursor']
    assert 'supervision.late.added' not in kinds


def test_missing_source_appearing_midpage_expires_and_retention_deletes(trace):
    svc, root = trace
    first = svc.query(ACCESS, episode_id=1, limit=1)
    (root / 'data/write_ledger.jsonl.1').write_text('{}\n')
    assert svc.query(ACCESS, episode_id=1, limit=1, cursor=first['next_cursor'])['cursor_expired']
    first = svc.query(ACCESS, episode_id=1, limit=1)
    with sqlite3.connect(root / 'data/world_pulse.db') as c:
        c.execute("DELETE FROM trajectory_event WHERE episode_id=1 AND event_seq=4")
    assert svc.query(ACCESS, episode_id=1, limit=1, cursor=first['next_cursor'])['cursor_expired']


def test_failed_runtime_and_malformed_private_metadata_preserve_other_sources(trace):
    svc, root = trace
    def broken(ids):
        raise RuntimeError('unavailable runtime observer')
    svc.runtime_probe = broken
    before = source_files(root)
    page = svc.query(ACCESS, episode_id=1)
    assert page['status'] == 'ok' and page['events']
    assert page['state']['task'] == 'completed'
    assert any(s['source'] == 'runtime' and s['status'] == 'unavailable' for s in page['sources'])
    assert source_files(root) == before
    store, ev = add_store(svc, root)
    ref = svc.query(ACCESS, episode_id=1)['links']['evidence'][0]['source_ref']
    path = store.directory / (ev['id'] + '.txt')
    path.write_text('changed bytes')
    before = source_files(root)
    assert svc.document(ACCESS, ref, episode_id=1)['reason'] == 'evidence_hash_mismatch'
    assert svc.document(ACCESS, 'invalid ref', episode_id=1)['status'] == 'forbidden'
    assert source_files(root) == before
    (root / 'projects/projects.json').write_text('[null]')
    before = source_files(root)
    assert svc.query(ACCESS, episode_id=1)['status'] == 'malformed'
    assert source_files(root) == before


def test_pending_publication_summary_never_exposes_or_delivers_bytes(trace):
    svc, root = trace
    store, _ = add_store(svc, root)
    store.log('delivery.pending', task_id='shared-task', manifest={
        'hash': 'b' * 64, 'artifacts': [{'staged': '/PRIVATE-DRAFT', 'bytes': 7}],
        'notifications': [{'body': 'PRIVATE-NOTIFICATION'}]})
    before = source_files(root)
    page = svc.query(ACCESS, episode_id=1)
    event = next(e for e in page['events'] if e['kind'] == 'supervision.delivery.pending')
    assert event['summary']['artifact_count'] == 1 and event['summary']['notification_count'] == 1
    assert 'PRIVATE-DRAFT' not in json.dumps(page)
    assert 'PRIVATE-NOTIFICATION' not in json.dumps(page)
    assert source_files(root) == before


def test_write_observation_rows_do_not_depend_on_page_size(trace):
    """A trace consumer can count source records without inspecting hidden page folds."""
    svc, _ = trace
    small = [e for p in pages(svc, episode_id=1, limit=1) for e in p['events']]
    large = [e for p in pages(svc, episode_id=1, limit=100) for e in p['events']]
    assert {e['source_record_id'] for e in small} == {e['source_record_id'] for e in large}
    writes = [e for e in large if e['source'] == 'writes']
    assert len(writes) == 2  # identical lines are distinct observations
    assert all(e['links'][0]['relation'] == 'observation_of' for e in writes)


def test_large_trace_discovers_one_store_without_event_count_cutoff(trace):
    svc, root = trace
    store, _ = add_store(svc, root)
    with sqlite3.connect(root / 'data/world_pulse.db') as c:
        c.executemany('INSERT INTO trajectory_event VALUES(?,?,?,?,?,?,?,?,?)', [
            (trajectory_run_id('shared-task'), seq, 1, 'shared-task', '', '',
             'supervision.tool.finished', json.dumps({'store': str(store.directory), 'seq': seq}), 'usage')
            for seq in range(101, 2201)])
    page = svc.query(ACCESS, episode_id=1, limit=100)
    links_source = next(s for s in page['sources'] if s['source'] == 'store_links')
    assert links_source['status'] == 'ok', links_source
    assert any(e['source'] == 'supervision' for e in page['events'])


def test_store_discovery_deduplicates_handles_preserving_first_reference(trace):
    from episode_trace_reader import read_trace_store_links
    svc, root = trace
    store, _ = add_store(svc, root)
    with sqlite3.connect(root / 'data/world_pulse.db') as c:
        c.execute('INSERT INTO trajectory_event VALUES(?,?,?,?,?,?,?,?,?)',
                  (trajectory_run_id('shared-task'), 101, 1, 'shared-task', '', '',
                   'supervision.tool.finished', json.dumps({'store': str(store.directory), 'seq': 2}), 'usage'))
    links = read_trace_store_links(root / 'data/world_pulse.db', [1])
    assert links['status'] == 'ok'
    assert len(links['rows']) == 1
    assert links['rows'][0]['seq'] == 1
    assert links['rows'][0]['record'].endswith(':9')


def test_store_discovery_error_remains_visible_on_final_page(trace):
    svc, root = trace
    with sqlite3.connect(root / 'data/world_pulse.db') as c:
        c.execute('INSERT INTO trajectory_event VALUES(?,?,?,?,?,?,?,?,?)',
                  (trajectory_run_id('shared-task'), 101, 1, 'shared-task', '', '',
                   'supervision.tool.finished', '{"broken":', 'usage'))
    last = pages(svc, episode_id=1, limit=1)[-1]
    assert 'store_links:malformed_store_link' in last['diagnostics']



@pytest.mark.parametrize('generation', ['1' * 32, '2' * 32])
def test_retired_generation_address_keeps_scoped_evidence(trace, generation):
    svc, root = trace
    store, evidence = add_store(svc, root)
    old = root / 'data/restart_control/generations' / generation / 'data/spill/supervision' / store.directory.name
    assert not old.exists()
    with sqlite3.connect(root / 'data/world_pulse.db') as conn:
        conn.execute("UPDATE trajectory_event SET data=json_set(data,'$.store',?) WHERE kind LIKE 'supervision.%'", (str(old),))
    before = source_files(root)
    result = pages(svc, episode_id=1, limit=1)
    refs = [ref for page in result for ref in page['links']['evidence']]
    assert refs and not any('forbidden_store_reference' in p['diagnostics'] for p in result)
    doc = svc.document(ACCESS, refs[0]['source_ref'], episode_id=1)
    assert doc['text'] == 'PRIVATE EVIDENCE' * 10
    assert svc.document(ACCESS, refs[0]['source_ref'], episode_id=2)['status'] == 'forbidden'
    assert source_files(root) == before and not store.coverage and not store.evidence_coverage
    # Rebinding the same directory to another task cannot preserve access.
    event_path = store.directory / 'events.jsonl'
    event_path.write_text(json.dumps({'seq': 1, 'task_id': 'other-task'}) + '\n')
    assert svc.document(ACCESS, refs[0]['source_ref'], episode_id=1)['status'] == 'forbidden'


@pytest.mark.parametrize('address', ['outside', 'bad-generation', 'traversal', 'wrong-namespace', 'other-task', 'symlink'])
def test_generation_reference_does_not_expand_authority(trace, address):
    svc, root = trace
    store, _ = add_store(svc, root)
    sid = store.directory.name
    path = root / 'data/restart_control/generations' / ('1' * 32) / 'data/spill/supervision' / sid
    if address == 'outside':
        path = root.parent / 'outside' / sid
    elif address == 'bad-generation':
        path = root / 'data/restart_control/generations/invalid/data/spill/supervision' / sid
    elif address == 'traversal':
        path = root / 'data/restart_control/generations' / ('1' * 32) / '../data/spill/supervision' / sid
    elif address == 'wrong-namespace':
        path = root / 'data/restart_control/generations' / ('1' * 32) / 'data/other/supervision' / sid
    elif address == 'other-task':
        (store.directory / 'events.jsonl').write_text(json.dumps({'task_id': 'other-task'}) + '\n')
    else:
        moved = store.directory.with_name('b' * 32)
        store.directory.rename(moved)
        store.directory.symlink_to(moved, target_is_directory=True)
    with sqlite3.connect(root / 'data/world_pulse.db') as conn:
        conn.execute("UPDATE trajectory_event SET data=json_set(data,'$.store',?) WHERE kind LIKE 'supervision.%'", (str(path),))
    result = svc.query(ACCESS, episode_id=1)
    assert result['partial'] and not result['links']['evidence']
    assert not any(d['label'] == 'supervision response' for d in result['links']['documents'])


@pytest.mark.parametrize('limit', [1, 2, 100])
def test_filtered_jsonl_pages_measure_scan_separately_from_results(trace, monkeypatch, limit):
    import trace_read, write_ledger
    svc, root = trace
    monkeypatch.setattr(trace_read, 'JSON_BYTES', 80)
    monkeypatch.setattr(write_ledger, '_ROTATE_BYTES', 4096)
    path = root / 'data/write_ledger.jsonl'
    rows = [{'episode_id': 9, 'n': i} for i in range(50)] + [{'episode_id': 1, 'n': i} for i in range(3)]
    path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    cursor, seen, scans = None, [], []
    for _ in range(5):
        page = write_ledger.read_trace_page([1], cursor, limit, path)
        seen.extend(r['n'] for r in page['rows']); scans.append(page['scanned_bytes'])
        assert page['rows'] or page['scan_complete'], page
        cursor = page['high_water']
        if not page['more']:
            break
    assert seen == [0, 1, 2] and page['scan_complete'] and page['stop_reason'] == 'end'
    assert sum(scans) == path.stat().st_size
    # No matches prove absence only after consuming the frozen snapshot.
    empty = write_ledger.read_trace_page([88], None, limit, path)
    assert empty['status'] == 'empty' and empty['scan_complete'] and not empty['more']


def test_scan_exhaustion_is_partial_and_always_advances(trace, monkeypatch):
    import trace_read
    _, root = trace
    path = root / 'data/scan.jsonl'
    path.write_text(''.join(json.dumps({'n': i}) + '\n' for i in range(20)))
    page = trace_read.jsonl_page('scan', path, predicate=lambda r: False, scan_bytes=10)
    assert page['status'] == 'partial' and not page['scan_complete']
    assert page['stop_reason'] == 'scan_budget' and page['high_water']['after'] > 0
    ticks = iter(range(100))
    monkeypatch.setattr(trace_read.time, 'monotonic', lambda: next(ticks))
    timed = trace_read.jsonl_page('scan', path, predicate=lambda r: False)
    assert timed['stop_reason'] == 'time_budget' and timed['high_water']['after'] > 0
    assert timed['more'] and timed['rows'] == []


def test_missing_generation_store_is_missing_not_permission_denial(trace):
    import shutil
    svc, root = trace
    store, _ = add_store(svc, root)
    shutil.rmtree(store.directory)
    page = svc.query(ACCESS, episode_id=1)
    missing = [s for s in page['sources'] if s['source'] == 'store_reference']
    assert missing and missing[0]['status'] == 'missing'
    assert not page['links']['evidence'] and page['partial']


def test_multiple_generation_aliases_do_not_duplicate_store_rows(trace):
    svc, root = trace
    store, _ = add_store(svc, root)
    for seq, generation in [(10, '1' * 32), (11, '2' * 32)]:
        recorded = root / 'data/restart_control/generations' / generation / 'data/spill/supervision' / store.directory.name
        with sqlite3.connect(root / 'data/world_pulse.db') as conn:
            data = {'store': str(recorded), 'seq': 1}
            conn.execute('INSERT INTO trajectory_event VALUES(?,?,?,?,?,?,?,?,?)',
                         (trajectory_run_id('shared-task'), seq, 1, 'shared-task', '', '',
                          'supervision.tool.finished', json.dumps(data), 'usage'))
    result = pages(svc, episode_id=1, limit=1)
    events = [e for p in result for e in p['events']]
    assert len([e for e in events if e['source'] == 'supervision']) == 1
    observations = [link for e in events for link in e['links'] if link.get('relation') == 'supervision_observation']
    assert len(observations) == 3



@pytest.mark.parametrize("with_new_identity", [False, True])
def test_historical_task_evidence_is_readonly_and_scoped(trace, with_new_identity):
    svc, root = trace
    db = root / "projects/project-a/conversations.db"
    with sqlite3.connect(db) as conn:
        if not with_new_identity:
            conn.execute("DROP TABLE execution_identity")
        conn.executescript("""
            CREATE TABLE pursuit(id,agent_key,version,status);
            CREATE TABLE pursuit_turn(pursuit_id,task_id,episode_id,state,source_order,input,response);
            CREATE TABLE pursuit_event(id INTEGER PRIMARY KEY,pursuit_id,task_id,kind,created_at);
            INSERT INTO pursuit VALUES('old','agent-a',3,'active');
            INSERT INTO pursuit_turn VALUES('old','shared-task','1','applied',1,'old request','old answer');
            INSERT INTO pursuit_event VALUES(1,'old','shared-task','summary','2026-09-11');
        """)
    before = source_files(root)
    result = pages(svc, episode_id=1, limit=1)
    refs = [ref for page in result for ref in page["links"]["documents"] if ref["label"] == "pursuit response"]
    assert refs
    assert svc.document(ACCESS, refs[0]["source_ref"], episode_id=1)["text"] == "old answer"
    assert svc.document(ACCESS, refs[0]["source_ref"], episode_id=2)["status"] == "forbidden"
    assert source_files(root) == before


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))


@pytest.mark.parametrize('conflict', [False, True])
def test_billable_replay_is_deduplicated_across_pages_and_conflict_stays_unknown(trace, conflict):
    svc, root = trace
    with sqlite3.connect(root / 'data/world_pulse.db') as conn:
        data = {'call_id': 'parent', 'round_index': 1, 'accounting': 'billable_usage',
                'input': 999 if conflict else 100, 'output': 10}
        conn.execute('INSERT INTO trajectory_event VALUES(?,?,?,?,?,?,?,?,?)',
                     (trajectory_run_id('shared-task'), 99, 1, 'shared-task', '', '',
                      'model.usage', json.dumps(data), 'usage'))
    result = pages(svc, episode_id=1, limit=2)[-1]
    assert result['usage']['measured'] == FIXTURE['expected_usage']
    assert result['usage']['records'] == 3
    assert result['usage']['duplicates_removed'] == 1
    assert ('conflicting_billable_usage' in result['usage']['partial_reasons']) == conflict
    assert not result['usage']['complete']
