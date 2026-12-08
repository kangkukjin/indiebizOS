"""에피소드통계 mode:"vocab" 의 계수 관습 — 재사용 제외·내장 호출·의존 참여 (2026-12-08)."""
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def mix():
    spec = importlib.util.spec_from_file_location('episode_vocab_mix_test', ROOT / 'data/scripts/episode_vocab_mix.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SOURCE = '[sense:search]{query:"a"} >> [table:each]{} { return [sense:crawl]{url:$it.url} } >> [table:select]{columns:["url"]}'
EACH = SOURCE.index('[table:each]')
EVENTS = [
    {'id': 1, 'node_id': 'call:0:25', 'kind': 'invoke', 'parents': [], 'action': 'sense:search'},
    {'id': 2, 'node_id': 'call:0:25', 'kind': 'call', 'parents': [1], 'selected_parents': [1]},
    {'id': 3, 'node_id': 'call:60:80', 'kind': 'invoke', 'parents': [2], 'action': 'sense:crawl'},
    {'id': 4, 'node_id': 'call:60:80', 'kind': 'receipt_reused', 'parents': [3]},
    {'id': 5, 'node_id': 'call:60:80', 'kind': 'invoke', 'parents': [2], 'action': 'sense:crawl'},
    {'id': 6, 'node_id': 'call:60:80', 'kind': 'call', 'parents': [5], 'selected_parents': [5]},
    {'id': 7, 'node_id': f'call:{EACH}:90', 'kind': 'call', 'parents': [2, 6], 'selected_parents': [6]},
    {'id': 8, 'node_id': 'call:95:120', 'kind': 'invoke', 'parents': [7], 'action': 'table:select'},
]


def test_counts_real_calls_and_dependency_links(mix):
    program = mix.program_calls(EVENTS, [(0, SOURCE)])
    # 재사용한 crawl(3)은 새 호출이 아니고, each 는 invoke 없이 끝난 자리의 원문 머리로 센다.
    assert program['calls'] == [(1, 'sense:search'), (5, 'sense:crawl'), (7, 'table:each'), (8, 'table:select')]
    assert program['linked'] == {1, 5, 7, 8}


def test_single_vocabulary_program_is_not_linked(mix):
    events = [{'id': 1, 'node_id': 'call:0:9', 'kind': 'invoke', 'parents': [], 'action': 'sense:search'},
              {'id': 2, 'node_id': 'call:10:19', 'kind': 'invoke', 'parents': [1], 'action': 'sense:search'}]
    assert mix.program_calls(events, [(0, '')])['linked'] == set()


def _world(tmp_path, runs):
    conn = sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE trajectory_event(episode_id, event_seq, kind, data)')
    conn.execute('CREATE TABLE ibl_code_corpus(code_sha256, code)')
    for seq, (run_id, actions, events) in enumerate(runs):
        conn.execute('INSERT INTO trajectory_event VALUES (1, ?, ?, ?)',
                     (seq * 2, 'ibl.started', json.dumps({'actions': actions, 'code_sha256': 'x'})))
        conn.execute('INSERT INTO trajectory_event VALUES (1, ?, ?, ?)',
                     (seq * 2 + 1, 'ibl.checkpoint', json.dumps({'resume': {'run_id': run_id}})))
        if events is None:
            continue
        folder = tmp_path / 'runs' / 'scope'
        folder.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(folder / f'{run_id}.sqlite')
        db.execute('CREATE TABLE continuation(request TEXT, result TEXT)')
        db.execute('CREATE TABLE repair_snapshot(record TEXT)')
        db.execute('INSERT INTO continuation VALUES (?, ?)', ('{}', json.dumps({'evidence': events})))
        db.execute('INSERT INTO repair_snapshot VALUES (?)', (json.dumps({'source': SOURCE, 'library_source': ''}),))
        db.commit()
        db.close()
    return conn


def test_rows_carry_evidence_runs_and_missing_receipts_stay_apart(mix, tmp_path):
    conn = _world(tmp_path, [('a' * 32, [], EVENTS), ('b' * 32, ['sense:crawl', 'fn:주소마다읽기'], None)])
    out = mix.vocab_mix(conn, [(1, '2026-12-08T00:00:00')], tmp_path / 'runs')
    rows = {(r['층'], r['어휘']): r for r in out['items']}
    crawl = rows[('기본', 'sense:crawl')]
    assert (crawl['호출'], crawl['조합안호출'], crawl['의존참여호출'], crawl['원문등장']) == (1, 1, 1, 1)
    assert crawl['근거실행'] == [{'run_id': 'a' * 32, 'episode': 1}]
    assert rows[('함수', '주소마다읽기')]['호출'] == 0 and rows[('함수', '주소마다읽기')]['원문등장'] == 1
    assert out['coverage']['영수증읽음'] == 1 and out['coverage']['영수증없음'] == 1
    assert out['coverage']['복수어휘프로그램'] == 1


def test_pruned_receipt_is_restored_from_supervision_record(mix, tmp_path):
    run_id = 'c' * 32
    conn = _world(tmp_path, [(run_id, ['sense:search'], None)])
    conn.execute('INSERT INTO ibl_code_corpus VALUES (?, ?)', ('x', SOURCE))
    session = tmp_path / 'spill' / 'session'
    session.mkdir(parents=True)
    ref = 'd' * 64
    observation = {'observation': {
        'subject': {'kind': 'call', 'id': 'ab', 'path': [],
                    'context': {'task_ref': {'kind': 'ibl_run', 'task_id': run_id, 'owner': '/p'}}},
        'facet': 'reported_outcome', 'value': {'success': True},
        'source': 'tool_result', 'source_ref': {'id': ref, 'path': []}}}
    (session / 'events.jsonl').write_text(json.dumps(observation, ensure_ascii=False) + '\n', encoding='utf-8')
    (session / f'{ref}.txt').write_text(json.dumps({'evidence': EVENTS, 'resume': {'run_id': run_id}}), encoding='utf-8')
    out = mix.vocab_mix(conn, [(1, '2026-12-08T00:00:00')], tmp_path / 'runs', spill_root=tmp_path / 'spill')
    assert out['coverage']['감독기록복원'] == 1 and out['coverage']['영수증없음'] == 0
    assert {r['어휘']: r['호출'] for r in out['items']}['table:each'] == 1


if __name__ == '__main__':
    import sys
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
