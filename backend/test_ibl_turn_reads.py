"""같은 턴 앞 실행이 이미 읽은 것을 다시 읽은 실행에 사실 한 줄을 싣는다(2026-12-09).

설계: docs/READ_REUSE_ACROSS_PROGRAMS_DESIGN_2026_12_09.md 4.3절.
세는 조건이 `reuse` 가 영수증을 내주는 조건과 같은지, 그리고 새로 읽는 것이 맞는 읽기(쓰기 뒤·바뀐 파일·
다른 턴)에는 싣지 않는지를 본다.
"""
import json
import os
import sqlite3
import time

import boot_paths  # noqa: F401
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime
from ibl_v2_adapters import Adapter
from ibl_run_journal import Journal, reusable_receipts
from ibl_turn_reads import note_already_read


def adapter(fn, params, effects, **extra):
    return Adapter({"version": 1, "params": params, "result": "Record", "effects": effects,
                    "implementation_fingerprint": "impl-1", **extra}, fn)


def registry(calls):
    """자원을 선언하지 않은 읽기·쓰기. 선언 없는 쓰기는 모든 읽기와 겹친다."""
    return {"t:read": adapter(lambda rt, a: calls.append(("read", a["n"])) or {"n": a["n"]},
                              {"n": "Number"}, ["read_external"]),
            "t:write": adapter(lambda rt, a: calls.append(("write", a["n"])) or {"ok": True},
                               {"n": "Number"}, ["write_external"])}


def file_registry(calls):
    def read(rt, args):
        calls.append(("read", args["path"]))
        with open(args["path"], encoding="utf-8") as fh:
            return {"data": json.load(fh)}
    return {"t:read": adapter(read, {"path": "Text"}, ["read_external"], read_resources={"file": "path"})}


def run(source, reg, root, *, turn=None, task=None, reuse_id=None):
    """진입부(ibl_v2_entry)가 하는 순서대로: 턴을 원장에 적고, 돌리고, 사실 줄을 싣는다."""
    plan = compile_program(source, reg)
    with Journal(root, "ctx") as journal:
        journal.db.execute('CREATE TABLE IF NOT EXISTS continuation(request TEXT, result TEXT)')
        journal.db.execute('INSERT INTO continuation(request,result) VALUES(?,NULL)', (json.dumps(
            {'conversation': {'turn_id': turn} if turn else None, 'task_id': task}),))
        journal.db.commit()
        runtime = Runtime(plan, journal=journal, reuse_run=reuse_id,
                          reusable=reusable_receipts(root, reuse_id) if reuse_id else None)
        out = runtime.run()
        note_already_read(journal, runtime, out, {"run_id": reuse_id} if reuse_id else None)
        return journal.run_id, out


def told(out):
    return (out.get("continuation") or {}).get("already_read")


def test_next_program_is_told_which_reads_an_earlier_run_of_the_turn_already_did(tmp_path):
    calls = []
    first_id, first = run("$a = [t:read]{n:1}\n$b = [t:read]{n:2}\nreturn [$a, $b]", registry(calls), tmp_path, turn="T1")
    assert first["success"] and told(first) is None

    # 다른 모양으로 새로 짠 프로그램이 n=2 를 다시 읽는다 — 실제로 다시 부르고, 그 사실이 결과에 실린다
    calls.clear()
    second_id, second = run("$x = [t:read]{n:2}\n$y = [t:read]{n:3}\nreturn {x:$x, y:$y}", registry(calls), tmp_path, turn="T1")
    assert calls == [("read", 2), ("read", 3)]
    assert told(second) == [{"run_id": first_id, "calls": 1, "actions": ["t:read"]}]
    assert second["continuation"]["reuse_args"] == {"reuse": {"run_id": second_id}}

    # 적힌 건수는 그 run_id 를 reuse 에 넣었을 때 다시 부르지 않는 호출 수와 같다
    calls.clear()
    _, reused = run("$x = [t:read]{n:2}\n$y = [t:read]{n:4}\nreturn {x:$x, y:$y}", registry(calls), tmp_path,
                    turn="T1", reuse_id=first_id)
    assert calls == [("read", 4)] and reused["reuse"]["reused_calls"] == 1
    assert told(reused) is None, "reuse 를 붙인 실행에는 싣지 않는다"

    # 같은 것을 여러 실행이 읽었으면 가장 나중 실행을 가리킨다(그 결과의 reuse_args 가 바로 앞에 있다)
    _, third = run("return [t:read]{n:3}", registry(calls), tmp_path, turn="T1")
    assert told(third) == [{"run_id": second_id, "calls": 1, "actions": ["t:read"]}]

    # 다른 턴의 실행은 앞 실행이 아니다
    _, other = run("return [t:read]{n:1}", registry(calls), tmp_path, turn="T2")
    assert other["success"] and told(other) is None


def test_reads_that_must_be_fresh_after_a_write_are_not_called_already_read(tmp_path):
    calls = []
    run("return [t:read]{n:1}", registry(calls), tmp_path, turn="T1")
    # 같은 턴의 다른 실행이 (자원 미상으로) 썼다 — 그 앞의 읽기는 더는 '이미 읽은 것'이 아니다
    run("return [t:write]{n:1}", registry(calls), tmp_path, turn="T1")
    _, after_write = run("return [t:read]{n:1}", registry(calls), tmp_path, turn="T1")
    assert after_write["success"] and told(after_write) is None

    # 쓰기 뒤에 새로 읽은 것은 그 뒤 실행에 다시 '이미 읽은 것'이 된다
    _, again = run("$r = [t:read]{n:1}\nreturn $r.n", registry(calls), tmp_path, turn="T1")
    assert [row["calls"] for row in told(again)] == [1]

    # 이번 실행 자신이 쓰고 읽으면 싣지 않는다(쓰기가 있었던 실행)
    _, writes_then_reads = run("$w = [t:write]{n:9}\n$r = [t:read]{n:1}\nreturn $r", registry(calls), tmp_path, turn="T1")
    assert writes_then_reads["continuation"]["state_change_possible"] is True and told(writes_then_reads) is None
    assert 'read_sources' not in writes_then_reads['continuation']


def test_file_changed_since_the_earlier_read_is_not_called_already_read(tmp_path):
    calls = []
    data = tmp_path / "orders.json"
    data.write_text(json.dumps([{"qty": 102}]))
    root = tmp_path / "runs"
    source = f'$d = [t:read]{{path:"{data}"}}\nreturn $d.data[0].qty'
    first_id, _ = run(source, file_registry(calls), root, turn="T1")
    _, unchanged = run(source + " * 1", file_registry(calls), root, turn="T1")
    assert told(unchanged) == [{"run_id": first_id, "calls": 1, "actions": ["t:read"]}]

    time.sleep(0.01)
    data.write_text(json.dumps([{"qty": 204}, {"qty": 1}]))
    _, changed = run(source + " * 2", file_registry(calls), root, turn="T1")
    assert changed["success"] and told(changed) is None, "reuse 였어도 새로 읽었을 호출이다"


def test_only_finished_recent_runs_of_the_same_turn_or_task_count(tmp_path):
    calls = []
    # 대화 턴이 없으면 작업 id 로 가른다. 둘 다 없으면 싣지 않는다
    first_id, _ = run("return [t:read]{n:1}", registry(calls), tmp_path, task="task_a")
    _, same_task = run("$r = [t:read]{n:1}\nreturn $r.n", registry(calls), tmp_path, task="task_a")
    assert told(same_task) == [{"run_id": first_id, "calls": 1, "actions": ["t:read"]}]
    run("return [t:read]{n:7}", registry(calls), tmp_path)
    _, nameless = run("$r = [t:read]{n:7}\nreturn $r.n", registry(calls), tmp_path)
    assert told(nameless) is None

    # 이 실행이 시작한 뒤에 끝난(겹쳐 돈) 실행은 앞 실행이 아니다
    early_id, _ = run("return [t:read]{n:20}", registry(calls), tmp_path, turn="T9")
    with sqlite3.connect(tmp_path / (early_id + ".sqlite")) as db:
        db.execute("UPDATE lifecycle SET ended = ended + 3600")
    _, overlapping = run("$r = [t:read]{n:20}\nreturn $r.n", registry(calls), tmp_path, turn="T9")
    assert told(overlapping) is None

    # 오래 고쳐지지 않은 원장은 열지 않는다
    old_id, _ = run("return [t:read]{n:30}", registry(calls), tmp_path, turn="T8")
    stale = time.time() - 7 * 3600
    os.utime(tmp_path / (old_id + ".sqlite"), (stale, stale))
    _, late = run("$r = [t:read]{n:30}\nreturn $r.n", registry(calls), tmp_path, turn="T8")
    assert told(late) is None


def test_entry_writes_the_fact_for_real_vocabulary_in_one_task(tmp_path):
    """진입부 배선: 같은 작업 안에서 실제 낱말로 같은 파일을 두 프로그램이 읽으면 둘째 결과에 실린다."""
    from ibl_v2_entry import handle_request
    from thread_context import get_current_task_id, set_current_task_id
    (tmp_path / "note.txt").write_text("첫 줄\n둘째 줄\n", encoding="utf-8")
    before = get_current_task_id()
    set_current_task_id("task-turn-reads-fixture")
    try:
        first = handle_request({"edition": 2, "code": '[self:read]{path:"note.txt"}'}, str(tmp_path))
        second = handle_request({"edition": 2, "code": '$r = [self:read]{path:"note.txt"}\nreturn $r.text'}, str(tmp_path))
        third = handle_request({"edition": 2, "code": '$r = [self:read]{path:"note.txt"}\nreturn len($r.text)',
                                "reuse": second["continuation"]["reuse_args"]["reuse"]}, str(tmp_path))
    finally:
        set_current_task_id(before)
    assert first["success"] and told(first) is None
    assert second["success"], second.get("error")
    assert told(second) == [{"run_id": first["resume"]["run_id"], "calls": 1, "actions": ["self:read"]}]
    assert third["success"] and third["reuse"]["reused_calls"] == 1 and told(third) is None



def test_read_offer_on_first_result_and_later_check_is_optional(tmp_path, monkeypatch):
    import model_result_view
    from supervision_store import TurnStore
    from thread_context import actor_context
    from system_tools_ibl import _execute_ibl_unified
    from ibl_turn_reads import read_metrics

    import episode_logger
    events = []
    original = episode_logger.record_trajectory_event

    def observe(kind, data, *a, **kw):
        if kind == 'ibl.finished':
            events.append(data.get('read_reuse'))
        return original(kind, data, *a, **kw)

    monkeypatch.setattr(episode_logger, 'record_trajectory_event', observe)
    store = TurnStore(tmp_path / 'evidence')
    monkeypatch.setattr(model_result_view, 'evidence_store', lambda: store)
    path = tmp_path / 'first.txt'
    path.write_text('첫 판본', encoding='utf-8')
    (tmp_path / 'other.txt').write_text('별도', encoding='utf-8')

    def invoke(code, **kw):
        return json.loads(_execute_ibl_unified(dict(edition=2, code=code, **kw), str(tmp_path)))

    with actor_context(agent_id='system_ai', task_id='test-read-choice', origin='user'):
        first = invoke('return [self:read]{path:"first.txt"}')
        cont = first['continuation']
        rid = cont['reuse_args']['reuse']['run_id']
        assert cont['read_sources'] == {'self:read': 1} and 'reuse' in cont['reuse_when']
        assert 'first.txt' not in json.dumps(cont)
        assert read_metrics(first) == {'offered_calls': 1, 'offered_run': rid}
        other = invoke('return [self:read]{path:"other.txt"}')
        assert other['success'] and not told(other)
        code = '$r = [self:read]{path:"first.txt"}\nreturn $r.text'
        checked = invoke(code, check=True)
        assert checked['ok'] and not checked['executed']
        choice = checked['read_candidate']
        assert choice['actions'] == ['self:read'] and 'first.txt' not in json.dumps(choice)
        assert choice['reuse_args'] == {'reuse': {'run_id': rid, 'models': False}}
        assert read_metrics(checked) == {'candidate_run': rid, 'matching_inputs': 1}
        assert 'reuse' not in checked['execute_args']
        # 검사한 프로그램의 계산을 새로 하고 앞선 읽기만 빌린다.
        args = checked['execute_args']
        reused = invoke(**args, **choice['reuse_args'])
        assert reused['success'] and '첫 판본' in reused['value']
        assert read_metrics(reused) == {'requested_run': rid, 'read_hits': 1}
        assert 'read_sources' not in reused.get('continuation', {})
        fresh = invoke(**args)
        assert 'reuse' not in fresh and read_metrics(fresh)['repeat_calls'] == 1
        path.write_text('수정된 판본', encoding='utf-8')
        changed = invoke(**args, **choice['reuse_args'])
        assert '수정된 판본' in changed['value'] and read_metrics(changed)['read_hits'] == 0
        assert changed['reuse']['skipped'][0]['reason'] == 'resource_changed'
        assert events == [read_metrics(x) for x in (first, other, checked, reused, fresh, changed)]
        assert 'first.txt' not in json.dumps(events)


def test_precheck_rejects_unrelated_scopes_inputs_and_writes(tmp_path, monkeypatch):
    from thread_context import actor_context
    from ibl_v2_entry import handle_request
    import ibl_turn_reads as turns
    (tmp_path / 'a.txt').write_text('A', encoding='utf-8')
    code = 'return [self:read]{path:"a.txt"}'

    def invoke(source=code, **kw):
        return handle_request(dict(edition=2, code=source, **kw), str(tmp_path))

    with actor_context(agent_id='system_ai', task_id='test-read-A', origin='user'):
        result = invoke()
        args = result['continuation']['reuse_args']
        assert invoke(check=True)['read_candidate']
        assert 'read_candidate' not in invoke(check=True, **args)
        assert 'read_candidate' not in invoke(code.replace('a.txt', 'b.txt'), check=True)
        assert 'read_candidate' not in invoke('return [self:read]{path:$p}', inputs={'p': 'a.txt'}, check=True)
        with monkeypatch.context() as patch:
            patch.setattr('ibl_run_journal.receipt_access_scope', lambda: 'different')
            assert 'read_candidate' not in invoke(check=True)
            denied = invoke(**args)
            assert denied['reuse']['reused_calls'] == 0 and told(denied) is None
        with monkeypatch.context() as patch:
            patch.setattr(turns, 'earlier_runs', lambda *a, **kw: 1 / 0)
            checked = invoke(check=True)
            assert checked['ok'] and 'read_candidate' not in checked
    with actor_context(agent_id='system_ai', task_id='test-read-B', origin='user'):
        assert 'read_candidate' not in invoke(check=True)
    with actor_context(agent_id='system_ai', task_id='test-read-A', origin='user'):
        assert invoke(check=True)['read_candidate']
        changed = invoke('return [self:write]{path:"a.txt", content:"B"}')
        assert changed['success'], changed.get('error')
        assert 'read_candidate' not in invoke(check=True)
        assert 'read_sources' not in changed.get('continuation', {})


def test_excludes_live_reads_missing_turn_and_model_hits(tmp_path):
    from ibl_turn_reads import read_metrics
    calls = []
    reg = registry(calls)
    _, no_turn = run('return [t:read]{n:1}', reg, tmp_path)
    assert 'read_sources' not in no_turn.get('continuation', {})
    reg['t:read'].contract['per_run'] = True
    first_id, first = run('return [t:read]{n:1}', reg, tmp_path, turn='T')
    _, second = run('return [t:read]{n:1}', reg, tmp_path, turn='T', reuse_id=first_id)
    assert 'read_sources' not in first.get('continuation', {})
    assert calls == [('read', 1)] * 3 and second['reuse']['reused_calls'] == 0
    assert read_metrics({'reuse': {'run_id': 'R', 'model_calls': 3, 'reused_calls': 4}})['read_hits'] == 1


def test_best_source_keeps_fresh_and_changed_inputs_separate(tmp_path):
    from ibl_v2_entry import handle_request
    from thread_context import actor_context

    def run_program(source, **kw):
        return handle_request(dict(edition=2, code=source, **kw), str(tmp_path))

    for name in ('a', 'b', 'c'):
        (tmp_path / (name + '.txt')).write_text(name, encoding='utf-8')
    two = '$a = [self:read]{path:"a.txt"}\n$b = [self:read]{path:"b.txt"}\n'
    three = two + '$c = [self:read]{path:"c.txt"}\nreturn $c.text + $b.text + $a.text'
    with actor_context(agent_id='system_ai', task_id='test-read-ranking', origin='user'):
        original = run_program(two + 'return [$a.text, $b.text]')
        run_program('return [self:read]{path:"a.txt"}')
        choice = run_program(three, check=True)['read_candidate']
        assert choice['matching_inputs'] == 2
        assert choice['reuse_args']['reuse']['run_id'] == original['resume']['run_id']
        (tmp_path / 'b.txt').write_text('B2', encoding='utf-8')
        result = run_program(three, **choice['reuse_args'])
        assert result['value'] == 'cB2a' and result['reuse']['reused_calls'] == 1
        assert {row['reason'] for row in result['reuse']['skipped']} == {'resource_changed', 'no_matching_receipt'}
