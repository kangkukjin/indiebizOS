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
