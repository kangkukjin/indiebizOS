"""실행 중인 함수·가지·행을 보고·보류하고·고쳐 넣기 — docs/IBL_TASK_INTERVENTION_DESIGN_2026_12_17.md §8 인수 시험."""
import boot_paths  # noqa: F401
import json
import sqlite3
import threading
from contextlib import contextmanager

import pytest
import task_receipts as T
import ibl_continuations as C
import ibl_run_parts as P
from ibl_v2_adapters import Adapter
from ibl_v2_entry import handle_request
from ibl_run_control import status, cancel
from thread_context import actor_context, snapshot, restore

ROWS = '[{id:"A",n:10},{id:"B",n:20},{id:"C",n:30}]'
BODY = '{$v=[t:read]{n:$it.n}; return {id:$it.id, revenue:$v}}'
CODE = f'$rows=[table:each]{{items:{ROWS},parallel:2}}{BODY}; return {{rows:$rows,total:sum(map($rows,($r)=>$r.revenue))}}'


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(tmp_path))
    with actor_context(agent_id='parts-agent', task_id='parts-task'):
        yield


@pytest.fixture
def launch(tmp_path, monkeypatch):
    """행마다 따로 풀어 주는 읽기 도구. 호출 횟수와 쓰기를 센다."""
    @contextmanager
    def start(code=CODE, values=None, fail=(), definitions=None, **options):
        numbers = (10, 20, 30, 40)
        entered = {n: threading.Event() for n in numbers}
        release = {n: threading.Event() for n in numbers}
        handles, reads, writes, output = [], [], [], []
        def read(rt, args):
            handles.append(rt.journal.control['task_ref'])
            reads.append(args['n'])
            entered[args['n']].set()
            assert release[args['n']].wait(15)
            if args['n'] in fail:
                raise RuntimeError('읽기 실패')
            return (values or {}).get(args['n'], args['n'])
        def write(rt, args):
            writes.append(args['content'])
            return args['content']
        reg = {'t:read': Adapter({'version': 1, 'params': {'n': 'Number'}, 'result': 'Number',
                                  'effects': ['read_external'], 'implementation_fingerprint': 'read-v1'}, read),
               't:write': Adapter({'version': 1, 'params': {'path': 'Text', 'content': 'Text'}, 'result': 'Text',
                                   'effects': ['write_external'], 'write_resources': {'file': 'path'}}, write)}
        monkeypatch.setattr('ibl_v2_adapters.load_registry', lambda *a, **k: reg)
        if definitions:
            import function_store
            from function_library import register, validate_changes
            for name in ('_root_provider', '_validator', '_registrar'):
                monkeypatch.setattr(function_store, name, getattr(function_store, name))
            monkeypatch.setattr('function_consumers.stored_programs', lambda: [])
            function_store.wire(lambda **_: tmp_path / 'functions', validate_changes, None)
            for name, source in definitions.items():
                register(name, '#!ibl edition=2\n' + source, edition=2)
        else:
            monkeypatch.setattr('ibl_v2_store.definitions', lambda: {})
        monkeypatch.setattr('tool_batch.prepared_plan', lambda *a: None)
        request = {'edition': 2, 'code': code, **options}
        context = snapshot()
        def run():
            restore(context)
            output.append(handle_request(request, str(tmp_path)))
        worker = threading.Thread(target=run)
        worker.start()
        run_ = type('Run', (), dict(entered=entered, release=release, handles=handles, reads=reads, writes=writes,
                                    output=output, worker=worker, request=request, root=str(tmp_path)))
        try:
            yield run_
        finally:
            for event in release.values():
                event.set()
            worker.join(15)
            assert not worker.is_alive()
    return start


def rows(ref):
    parts = status(ref)['progress']['parts']
    join = parts['joins'][0]['join_id']
    return {row['label']: row for row in T.status(ref, observe={'join_id': join})['progress']['rows']['items']}


def part(ref, part_id, **extra):
    return T.status(ref, observe={'part_id': part_id, **extra})['progress']['part']


def send(ref, request_id, **payload):
    return T.steer(ref, json.dumps({'protocol': 'ibl-part/1', **payload}), request_id)


def hold(ref, label, request_id='hold'):
    row = rows(ref)[label]
    out = send(ref, request_id, op='hold', part_id=row['part_id'], revision=row['revision'])
    assert out['delivery'] == 'accepted', out
    return row['part_id']


def decide(ref, part_id, body=None, request_id='decide'):
    current = part(ref, part_id)
    if body is None:
        return send(ref, request_id, op='resolve', part_id=part_id, revision=current['revision'], choice='original')
    proposed = send(ref, request_id + '-p', op='propose', part_id=part_id, revision=current['revision'], body=body)
    assert proposed['delivery'] == 'candidate', proposed
    return send(ref, request_id, op='resolve', part_id=part_id, revision=proposed['part']['revision'],
                choice='candidate', candidate_ref=proposed['candidate_ref'])


def resume(run):
    return handle_request({**run.request, 'resume': run.output[-1]['resume']}, run.root)


PLUS_TWO = 'return {id:$original.id, revenue:$original.revenue+2}'


def test_held_row_does_not_stop_the_others_and_joins_in_place(launch):
    """§8 첫 인수 시험 앞 절반: B 를 보류해도 C 는 B 의 결정을 기다리지 않고 시작·완료한다."""
    with launch() as run:
        assert run.entered[10].wait(5) and run.entered[20].wait(5)
        ref = run.handles[0]
        listing = rows(ref)
        join_id = listing['B']['part_id'].rsplit('.', 1)[0]
        page = T.status(ref, observe={'join_id': join_id, 'limit': 0})['progress']['rows']
        assert page['clamped'] and page['requested'] == 0 and page['limit'] == len(page['items']) == 1
        assert [listing[k]['row'] for k in 'ABC'] == [1, 2, 3] and listing['B']['execution'] == 'in_progress'
        b = hold(ref, 'B')
        run.release[20].set()
        assert run.entered[30].wait(5), 'C 가 B 의 보류를 기다렸다'
        seen = part(ref, b, include=['inputs', 'original', 'evidence', 'sources'])
        assert seen['state'] == 'accepted' and seen['execution'] == 'done'
        assert seen['item'] == {'id': 'B', 'n': 20} and seen['original'] == {'id': 'B', 'revenue': 20}
        assert [(e['action'], e['returned']) for e in seen['evidence'] if e['kind'] == 'invoke'] == [('t:read', 20)]
        # 원안이 준비됐으면 실행이 도는 동안 고쳐 넣을 수 있다 — 합류에서 멈추지 않는다.
        assert decide(ref, b, PLUS_TWO)['delivery'] == 'selected'
        run.release[10].set(); run.release[30].set()
        run.worker.join(10)
    out = run.output[0]
    assert out['success'] and out['value'] == {'rows': [{'id': 'A', 'revenue': 10}, {'id': 'B', 'revenue': 22},
                                                         {'id': 'C', 'revenue': 30}], 'total': 62}, out.get('error')
    assert sorted(run.reads) == [10, 20, 30]
    mark, = [e for e in out['evidence'] if e['kind'] == 'part_resolved']
    assert mark['index'] == 1 and mark['choice'] == 'candidate' and mark['parents']
    assert status(ref)['progress']['parts']['holds'][0]['state'] == 'joined'


def test_undecided_hold_suspends_at_the_join_and_survives_restart(launch, monkeypatch):
    """§8 첫 인수 시험 뒤 절반: 합류에서 멈추고, 실행기가 사라진 뒤 결정해 10·22·30, 합계 62."""
    code = CODE.replace('return {rows', '[t:write]{path:"표.txt",content:f"${sum(map($rows,($r)=>$r.revenue))}"}; return {rows')
    with launch(code) as run:
        assert run.entered[10].wait(5) and run.entered[20].wait(5)
        ref = run.handles[0]
        run.release[20].set()
        assert run.entered[30].wait(5)
        b = hold(ref, 'B')                       # B 는 이미 끝났다 — 묶음이 열려 있으면 고를 수 있다
        run.release[10].set(); run.release[30].set()
        run.worker.join(10)
        first = run.output[0]
        assert first['suspended'] and first['diagnostic']['code'] == 'PART_PENDING' and first['run_status'] == 'suspended'
        assert [p['row'] for p in first['waiting']['parts']] == [2] and run.writes == []
        assert not P._LIVE                       # 실행기는 사라졌다(재기동과 같은 조건)
        assert status(ref)['state'] == 'waiting_children' and not P.ready(_journal(run, ref))
        held = part(ref, b)
        assert held['state'] == 'held' and held['original'] == {'id': 'B', 'revenue': 20}
        assert resume(run)['diagnostic']['code'] == 'PART_PENDING'      # 결정 없이는 다시 돌려도 넘어가지 않는다
        assert decide(ref, b, PLUS_TWO)['delivery'] == 'selected'
        assert P.ready(_journal(run, ref))
        done = resume(run)
    assert done['success'] and done['value']['rows'][1] == {'id': 'B', 'revenue': 22} and done['value']['total'] == 62
    assert sorted(run.reads) == [10, 20, 30] and run.writes == ['62']
    again = resume(run)                         # 합류 기록 뒤 다시 돌려도 같은 선택, 쓰기는 한 번
    assert again['value'] == done['value'] and run.writes == ['62']


def _journal(run, ref):
    from ibl_run_journal import journal_root
    return (journal_root(run.root) / (ref['task_id'] + '.sqlite')).absolute()


def test_original_choice_and_late_hold(launch):
    with launch() as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        b = hold(ref, 'B')
        assert decide(ref, b)['choice'] == 'original'          # 보류에 닿기 전 철회도 원안으로 기록한다
        for event in run.release.values():
            event.set()
        run.worker.join(10)
        assert run.output[0]['success'] and run.output[0]['value']['total'] == 60
        assert not [e for e in run.output[0]['evidence'] if e['kind'] == 'part_resolved']
        late = send(ref, 'late', op='hold', part_id=b.rsplit('.', 1)[0] + '.0', revision='x')
        assert not late.get('accepted'), late                   # 끝난 실행에는 보류가 닿지 않는다


def test_hold_after_the_join_is_already_consumed(launch):
    code = CODE.replace('return {rows', '$gate=[t:read]{n:40}; return {rows')
    with launch(code) as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        row = rows(ref)['B']
        for n in (10, 20, 30):
            run.release[n].set()
        assert run.entered[40].wait(5)                          # 목록이 다음 계산으로 넘어갔다
        late = send(ref, 'late', op='hold', part_id=row['part_id'], revision=row['revision'])
        assert late['delivery'] == 'already_consumed' and not late['accepted']
        run.release[40].set()
        run.worker.join(10)
    assert run.output[0]['success'] and run.output[0]['value']['total'] == 60


def test_candidate_must_keep_the_return_contract(launch):
    with launch() as run:
        assert run.entered[10].wait(5) and run.entered[20].wait(5)
        ref = run.handles[0]
        b = hold(ref, 'B')
        run.release[20].set()
        assert run.entered[30].wait(5)
        revision = part(ref, b)['revision']
        propose = lambda body, rid: send(ref, rid, op='propose', part_id=b, revision=revision, body=body)
        assert '칸이 다릅니다' in propose('return {id:$original.id}', 'c1')['error']
        assert '후보는 text' in propose('return {id:$original.id, revenue:"많음"}', 'c2')['error']
        assert '입력 항목에서 온 값' in propose('return {id:"C", revenue:$original.revenue}', 'c3')['error']
        assert '순수' in propose('return {id:$original.id, revenue:[t:read]{n:40}}', 'c4')['error']
        ok = propose(PLUS_TWO, 'c5')
        assert ok['delivery'] == 'candidate' and ok['value'] == {'id': 'B', 'revenue': 22}
        assert propose(PLUS_TWO, 'c5') == ok                                    # 같은 요청의 재전송은 같은 응답
        assert '다른 변경' in propose('return $original', 'c5')['error']         # 같은 id 의 다른 내용은 충돌
        assert '판본' in propose(PLUS_TWO, 'c6')['error']                        # 옛 화면의 쓰기 요청은 만료
        # 사람이 원안을 고쳐 준 값도 같은 검사를 거친다.
        direct = lambda value, rid: send(ref, rid, op='propose', part_id=b, revision=ok['part']['revision'], value=value)
        assert '칸이 다릅니다' in direct({'id': 'B'}, 'v1')['error']
        given = direct({'id': 'B', 'revenue': 25}, 'v2')
        assert given['delivery'] == 'candidate' and given['checks'][-1] == {'check': 'changed', 'fields': ['revenue']}
        assert 'body' in send(ref, 'v3', op='propose', part_id=b, revision=given['part']['revision'])['error']


def test_failed_row_is_not_rescued_and_cancel_closes_the_hold(launch):
    with launch(fail=(20,)) as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        hold(ref, 'B')
        for event in run.release.values():
            event.set()
        run.worker.join(10)
        out = run.output[0]
        assert not out['success'] and not out.get('suspended')    # 실패는 기존 보고를 따른다 — 보류가 가리지 않는다
        assert status(ref)['progress']['parts']['holds'][0]['reason'] == 'run_ended'
    with launch() as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        b = hold(ref, 'B')
        for event in run.release.values():
            event.set()
        run.worker.join(10)
        assert run.output[0]['diagnostic']['code'] == 'PART_PENDING'
        cancel(ref)
        C.sweep()
        assert status(ref)['state'] == 'cancelled'
        assert not send(ref, 'x', op='resolve', part_id=b, revision=part(ref, b)['revision'], choice='original').get('accepted')


def test_more_rows_can_be_held_while_waiting_and_sweep_resumes(launch, monkeypatch):
    notice = []
    monkeypatch.setattr('notify_dispatch.notify_user', lambda *a, **kw: notice.append(a))
    with launch() as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        b = hold(ref, 'B', 'hb')
        for event in run.release.values():
            event.set()
        run.worker.join(10)
        assert run.output[0]['diagnostic']['code'] == 'PART_PENDING'
        C.sweep()
        assert notice == []                                   # 결정 전에는 깨우지 않는다
        c = b.rsplit('.', 1)[0] + '.2'
        waiting = T.status(ref, observe={'join_id': b.rsplit('.', 1)[0], 'limit': 201})['progress']['rows']
        assert waiting['clamped'] and waiting['requested'] == 201 and waiting['limit'] == 200
        # 멈춘 묶음은 모든 행의 자리를 내놓는다 — 보류하지 않은 행은 내용 없이 주소만.
        assert [(r['row'], r['state'], r['label']) for r in waiting['items']] == [(1, None, None), (2, 'held', 'B'), (3, None, None)]
        assert waiting['items'][2]['part_id'] == c and part(ref, c)['options'] == ['hold']
        assert send(ref, 'hc', op='hold', part_id=c, revision=waiting['items'][2]['revision'])['accepted']
        C.sweep()                                             # 다시 돌며 C 의 원안을 남기고 또 멈춘다
        assert part(ref, c)['original'] == {'id': 'C', 'revenue': 30} and notice == []
        decide(ref, b, PLUS_TWO, 'db')
        C.sweep()
        assert notice == []                                   # C 가 남았다
        decide(ref, c, request_id='dc')
        C.sweep()
        assert notice and notice[0][0] == '보류 결정 후 실행 완료' and json.loads(notice[0][1])['total'] == 62
        C.sweep()
        assert len(notice) == 1
    assert sorted(run.reads) == [10, 20, 30]


def test_decision_survives_language_change(launch, monkeypatch):
    """보류해 둔 사이 언어 구현이 바뀌면 같은 원장에서 이어 돌 수 없다. 다시 도는 실행이 보류와 결정을 물려받는다."""
    notice = []
    monkeypatch.setattr('notify_dispatch.notify_user', lambda *a, **kw: notice.append(a))
    with launch() as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        b = hold(ref, 'B', 'hb')
        for event in run.release.values():
            event.set()
        run.worker.join(10)
        assert run.output[0]['diagnostic']['code'] == 'PART_PENDING'
        import ibl_v2_compile
        old = ibl_v2_compile._code_identity
        monkeypatch.setattr(ibl_v2_compile, '_code_identity', lambda: {**old(), 'core': 'changed'})
        decide(ref, b, PLUS_TWO, 'db')
        C.sweep()
        assert notice and notice[0][0] == '보류 결정 후 실행 완료', notice
        assert json.loads(notice[0][1]) == {'rows': [{'id': 'A', 'revenue': 10}, {'id': 'B', 'revenue': 22},
                                                     {'id': 'C', 'revenue': 30}], 'total': 62}
    # 구현이 바뀌면 영수증 재사용 열쇠도 달라져 읽기는 다시 한다. 다시 읽은 값이 그때와 다르면 PART_CHANGED 로 멈춘다.
    assert sorted(run.reads) == [10, 10, 20, 20, 30, 30]


def _meta(run, ref):
    with sqlite3.connect(_journal(run, ref)) as db:
        return json.loads(db.execute('SELECT data FROM control_meta').fetchone()[0])


@pytest.mark.parametrize('code,reason', [
    (f'[table:each]{{items:{ROWS}}}{{[t:write]{{path:$it.id+".txt",content:"x"}}; [t:read]{{n:$it.n}}}}', '쓰기 본문'),
    ('[table:each]{items:[10,20,30],mode:"flat_map"}{return [[t:read]{n:$it}]}', '펼치는 반복'),
])
def test_unsupported_bodies_offer_only_what_holds(launch, code, reason):
    with launch(code) as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        parts = status(ref)['progress'].get('parts') or {'joins': []}
        offered = [j for j in parts['joins'] if j['rows'] == 3]
        assert not offered, reason                             # 못 하는 경계는 내놓지 않는다
        for event in run.release.values():
            event.set()
        run.worker.join(10)
    assert run.output[0]['success'], run.output[0].get('error')


def test_no_intervention_writes_nothing(launch):
    with launch() as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        for event in run.release.values():
            event.set()
        run.worker.join(10)
    with sqlite3.connect(_journal(run, ref)) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='part_events'").fetchone()
    assert run.output[0]['value']['total'] == 60 and 'parts' not in status(ref)['progress']


def test_owner_screen_reaches_a_run_started_by_an_agent(launch):
    """사람 통로: 실행한 에이전트와 행위자가 달라도 주인은 자기 실행의 행을 보고 결정한다. 다른 에이전트는 닿지 못한다."""
    with launch() as run:
        assert run.entered[10].wait(5) and run.entered[20].wait(5)
        ref = run.handles[0]
        with actor_context(agent_id='another-agent', task_id='other-task'):
            assert status(ref)['state'] == 'unknown'
            assert [r['task_id'] for r in P.waiting_runs()] == [ref['task_id']]
            seen = P.human(ref, {'op': 'overview'})
            assert seen['state'] == 'running' and seen['agent'] == 'parts-agent' and 'table:each' in seen['code']
            join = seen['parts']['joins'][0]
            assert (join['rows'], join['done']) == (3, 0)
            row = P.human(ref, {'op': 'view', 'join_id': join['join_id']})['rows']['items'][1]
            held = P.human(ref, {'op': 'hold', 'part_id': row['part_id'], 'revision': row['revision'], 'request_id': 'ui-1'})
            assert held['accepted'] and held == P.human(ref, {'op': 'hold', 'part_id': row['part_id'],
                                                              'revision': row['revision'], 'request_id': 'ui-1'})
            run.release[20].set()
            assert run.entered[30].wait(5)
            for event in run.release.values():
                event.set()
            run.worker.join(10)
            assert [r['task_id'] for r in P.waiting_runs()] == [ref['task_id']]      # 보류로 멈춘 실행도 목록에 남는다
            detail = P.human(ref, {'op': 'view', 'part_id': row['part_id'], 'include': ['original', 'sources']})['part']
            assert detail['original'] == {'id': 'B', 'revenue': 20} and detail['evidence'][0]['returned'] == 20
            proposed = P.human(ref, {'op': 'propose', 'part_id': row['part_id'], 'revision': detail['revision'],
                                     'body': PLUS_TWO, 'request_id': 'ui-2'})
            P.human(ref, {'op': 'resolve', 'part_id': row['part_id'], 'revision': proposed['part']['revision'],
                          'choice': 'candidate', 'candidate_ref': proposed['candidate_ref'], 'request_id': 'ui-3'})
            with pytest.raises(ValueError):
                P.human(ref, {'op': 'view', 'part_id': 'x'})
        done = resume(run)
    assert done['value']['total'] == 62
    mark, = [e for e in done['evidence'] if e['kind'] == 'part_resolved']
    assert mark['decided_by'] == 'human:local' and P.waiting_runs() == []


def test_collect_and_sequential_rows(launch):
    code = f'$rows=[table:each]{{items:{ROWS},on_error:"collect"}}{BODY}; return $rows'
    shown = lambda out: [r['value']['revenue'] if r['ok'] else -1 for r in out['value']]
    with launch(code, fail=(30,)) as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        b, c = hold(ref, 'B', 'hb'), hold(ref, 'C', 'hc')
        decide(ref, b, None, 'db')
        for event in run.release.values():
            event.set()
        run.worker.join(10)
        # C 는 실패했다 — 실패한 원안은 보류가 붙잡지 않고(사람이 성공으로 바꾸는 길 없음), B 는 원안대로 들어간다.
        assert run.output[0]['success'] and shown(run.output[0]) == [10, 20, -1], run.output[0].get('error')
        states = {h['row']: (h['state'], h.get('reason')) for h in status(ref)['progress']['parts']['holds']}
        assert states == {2: ('joined', None), 3: ('released', 'original_failed')}
    with launch(code) as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        a = hold(ref, 'A')
        run.release[10].set()
        assert run.entered[20].wait(5)                       # 순차 반복도 뒤 행은 계속 간다
        decide(ref, a, 'return {id:$original.id, revenue:$original.revenue+5}')
        for event in run.release.values():
            event.set()
        run.worker.join(10)
        assert shown(run.output[0]) == [15, 20, 30]


def test_changed_original_and_source_repair_are_refused(launch):
    with launch() as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        b = hold(ref, 'B')
        for event in run.release.values():
            event.set()
        run.worker.join(10)
        decide(ref, b, PLUS_TWO)
        repaired = handle_request({**run.request, 'code': run.request['code'] + '\n', 'check': True,
                                   'repair': {'run_id': ref['task_id']}}, run.root)
        assert 'REPAIR_UNSUPPORTED' in json.dumps(repaired, ensure_ascii=False)
        with sqlite3.connect(_journal(run, ref)) as db:
            db.execute("UPDATE part_events SET meta=json_set(meta,'$.original_hash','0') WHERE kind='held'")
        changed = resume(run)
        assert not changed['success'] and changed['diagnostic']['code'] == 'PART_CHANGED'


def test_joined_bundle_is_not_offered_again_after_a_later_wait(launch):
    """멈추기 전에 목록으로 넘어간 묶음은 다시 돌 때 새 보류를 받지 않는다 — 뒤 계산이 그 값을 이미 썼다."""
    code = (f'$first=[table:each]{{items:[40]}}{{[t:read]{{n:$it}}}}; '
            f'$rows=[table:each]{{items:{ROWS},parallel:2}}{BODY}; return {{first:$first,rows:$rows}}')
    with launch(code) as run:
        assert run.entered[40].wait(5)
        ref = run.handles[0]
        first = status(ref)['progress']['parts']['joins'][0]['join_id']
        run.release[40].set()
        assert run.entered[10].wait(5)
        b = hold(ref, 'B')
        for event in run.release.values():
            event.set()
        run.worker.join(10)
        assert run.output[0]['diagnostic']['code'] == 'PART_PENDING'
        with sqlite3.connect(_journal(run, ref)) as db:
            consumed, = db.execute("SELECT meta FROM part_events WHERE kind='consumed'").fetchone()
        assert json.loads(consumed)['joins'] == [first]
        decide(ref, b)
        assert resume(run)['value'] == {'first': [40], 'rows': [{'id': 'A', 'revenue': 10}, {'id': 'B', 'revenue': 20},
                                                              {'id': 'C', 'revenue': 30}]}
    assert sorted(run.reads) == [10, 20, 30, 40]


def select_part(ref, kind, item=None, index=0, parent=None):
    for join in status(ref)['progress']['parts']['joins']:
        if join['kind'] != kind or (parent and parent not in join['parents']):
            continue
        row = T.status(ref, observe={'join_id': join['join_id']})['progress']['rows']['items'][index]
        detail = part(ref, row['part_id'])
        if item is None or detail['item'] == item:
            return detail
    pytest.fail(f'{kind} {item} {parent} not found')


def pause(ref, detail, rid='hold', at='join'):
    out = send(ref, rid, op='hold', part_id=detail['part_id'], revision=detail['revision'], at=at)
    assert out.get('accepted'), out
    return detail['part_id']


def finish(run):
    for event in run.release.values():
        event.set()
    run.worker.join(8)
    assert not run.worker.is_alive()
    return run.output[0]


def choose(ref, pid, **edit):
    r = send(ref, 'p', op='propose', part_id=pid, revision=part(ref, pid)['revision'], **edit)
    assert r.get('accepted'), r
    assert send(ref, 'd', op='resolve', part_id=pid, revision=r['part']['revision'],
                choice='candidate', candidate_ref=r['candidate_ref'])['accepted']


DUTY = {'id': 'positive', 'predicate': '$value > 0', 'sources': [{'action': 't:read', 'targets': {}}]}
SHARED = '[def:work]($n):' + json.dumps({'completion': [DUTY]}) + '{$x=[t:read]{n:$n};return [t:read]{n:$x+20}}'
PAIR = '[fn:work]{n:10} & [fn:work]{n:20}'


@pytest.mark.parametrize('stored', [False, True])
def test_next_call_in_one_shared_invocation_preserves_sibling_and_completion(launch, stored):
    code = PAIR if stored else SHARED + ';' + PAIR
    with launch(code, definitions={'work': SHARED} if stored else {},
                completion=[{**DUTY, 'scope': [0], 'predicate': '$value == 20'}]) as run:
        assert run.entered[10].wait(4) and run.entered[20].wait(4), run.output
        ref = run.handles[0]
        branch = select_part(ref, 'branch')
        fn = select_part(ref, 'function', {'n': 10}, parent=branch['part_id'])
        pid = pause(ref, fn, at='next_boundary')
        overlap = send(ref, 'conflict', op='hold', part_id=branch['part_id'], revision=branch['revision'])
        assert '부모' in overlap['error']
        first = finish(run)
        assert first['diagnostic']['code'] == 'PART_PENDING', first
        assert sorted(run.reads) == [10, 20, 40]
        assert len(first['component_completion']['instances']) == 1
        assert 'partial' not in first and first['waiting']['parts'][0]['part_id'] == pid
        held = part(ref, pid)
        assert held['target']['action'] == 't:read' and held['original'] == {'n': 30}
        bad = send(ref, 'bad', op='propose', part_id=pid, revision=held['revision'], changes={'n': 'oops'})
        assert not bad.get('accepted'), bad
        choose(ref, pid, changes={'n': 20})
        done = resume(run)
        assert done['success'] and done['value'] == [20, 40], done
        assert done['completion']['status'] == done['component_completion']['status'] == 'satisfied'
        assert len(done['component_completion']['instances']) == 2
        assert resume(run)['value'] == [20, 40]
        assert sorted(run.reads) == [10, 20, 20, 40] and part(ref, pid)['state'] == 'joined'


def test_function_return_checked_before_certification(launch):
    with launch(SHARED + ';' + PAIR) as run:
        assert run.entered[10].wait(4) and run.entered[20].wait(4), run.output
        ref = run.handles[0]
        pid = pause(ref, select_part(ref, 'function', {'n': 10}))
        first = finish(run)
        assert first['suspended'] and len(first['component_completion']['instances']) == 1
        for i, bad in enumerate(({'value': 99}, {'body': 'return 42'}, {'body': 'return -$original'})):
            r = send(ref, f'bad-{i}', op='propose', part_id=pid, revision=part(ref, pid)['revision'], **bad)
            assert '완료 조건' in r['error'], r
        choose(ref, pid, body='return $original+2')
        done = resume(run)
        assert done['success'] and done['value'] == [32, 40], done
        assert done['component_completion']['status'] == 'satisfied'
        from ibl_v2_ir import digest, pack
        assert {c['value_hash'] for c in done['component_certificates']['obligations']} == {digest(pack(32)), digest(pack(40))}


def test_nested_rows_have_distinct_parents_and_join_in_place(launch):
    code = f'[table:each]{{items:[1,2],parallel:2}}{{[table:each]{{items:{ROWS}}}{BODY}}}'
    with launch(code) as run:
        assert run.entered[10].wait(4)
        ref = run.handles[0]
        outer = select_part(ref, 'row', 1)
        inner = select_part(ref, 'row', {'id': 'B', 'n': 20}, index=1, parent=outer['part_id'])
        pid = pause(ref, inner)
        first = finish(run)
        assert first['suspended'] and sorted(run.reads) == [10, 10, 20, 20, 30, 30]
        decide(ref, pid, PLUS_TWO)
        assert [group[1]['revenue'] for group in resume(run)['value']] == [22, 20]
        assert len(run.reads) == 6


def test_branch_return_and_next_pure_definition_are_isolated(launch):
    code = ('[def:twice]($n){return $n*2}; [def:work]($n){$x=[t:read]{n:$n};return [fn:twice]{n:$x}};'
            + PAIR)
    with launch(code) as run:
        assert run.entered[10].wait(4) and run.entered[20].wait(4), run.output
        ref = run.handles[0]
        a = pause(ref, select_part(ref, 'branch'), at='next_boundary')
        b = pause(ref, select_part(ref, 'branch', index=1), rid='hold-b')
        first = finish(run)
        assert first['suspended'] and len(first['waiting']['parts']) == 2
        assert part(ref, a)['target']['control'] == 'definition'
        assert part(ref, b)['original'] == 40
        bad = send(ref, 'bad', op='propose', part_id=a, revision=part(ref, a)['revision'],
                   definition='return [t:read]{n:30}')
        assert '순수' in bad['error']
        choose(ref, a, definition='return $n*3')
        decide(ref, b, 'return $original+1', request_id='b')
        done = resume(run)
        assert done['success'] and done['value'] == [30, 41], done
        assert sorted(run.reads) == [10, 20]


@pytest.mark.parametrize('workers', [1, 2])
def test_nested_pending_preserves_sequential_order_or_starts_independent_rows(launch, workers):
    code = ('[def:work]($n){return [t:read]{n:$n}};'
            '[table:each]{items:[10,20,30],parallel:' + str(workers) + ',on_error:"collect"}'
            '{return [fn:work]{n:$it} ?? 0}')
    with launch(code) as run:
        assert run.entered[10].wait(5), run.output
        ref = run.handles[0]
        pid = pause(ref, select_part(ref, 'function', {'n': 10}), at='next_boundary')
        first = finish(run)
        assert first['suspended'] and not any(e['kind'] in ('recovered', 'collected_error') for e in first['evidence'])
        assert sorted(run.reads) == ([10] if workers == 1 else [10, 20, 30])
        assert part(ref, pid)['original'] == 10  # no more calls, so hold at return
        choose(ref, pid, body='return $original+1')
        done = resume(run)
        assert [row['value'] for row in done['value']] == [11, 20, 30]
        assert sorted(run.reads) == [10, 20, 30]


def test_sibling_failure_has_priority_over_a_part_wait(launch):
    with launch(SHARED + ';' + PAIR, fail=(20,)) as run:
        assert run.entered[10].wait(4) and run.entered[20].wait(4)
        ref = run.handles[0]
        pid = pause(ref, select_part(ref, 'function', {'n': 10}), at='next_boundary')
        out = finish(run)
        assert not out.get('suspended') and not out['success'] and out['diagnostic']['code'] != P.PENDING
        assert part(ref, pid)['state'] == 'released'
        assert sorted(run.reads) == [10, 20]


def test_owner_http_holds_next_call_then_resumes_original(launch):
    import api_ibl
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(api_ibl.router)
    headers = {'origin': 'http://localhost', 'sec-fetch-mode': 'cors'}
    with TestClient(app, base_url='http://localhost') as client, launch(SHARED + ';' + PAIR) as run:
        assert run.entered[10].wait(5) and run.entered[20].wait(5)
        ref = run.handles[0]
        detail = select_part(ref, 'function', {'n': 10})
        payload = {'task_ref': ref, 'op': 'hold', 'part_id': detail['part_id'], 'revision': detail['revision'],
                   'at': 'next_boundary', 'request_id': 'ui-hold'}
        assert client.post('/ibl/part', json=payload).status_code == 403
        assert client.post('/ibl/part', headers=headers, json=payload).json()['accepted']
        assert finish(run)['suspended']
        held = part(ref, detail['part_id'])
        assert held['original'] == {'n': 30}
        payload = {**payload, 'op': 'resolve', 'choice': 'original', 'revision': held['revision'], 'request_id': 'ui-original'}
        del payload['at']
        assert client.post('/ibl/part', headers=headers, json=payload).json()['accepted']
        assert resume(run)['value'] == [30, 40]
        assert sorted(run.reads) == [10, 20, 30, 40]


def test_function_wait_is_not_caught_and_finally_runs_once_after_resume(launch):
    code = ('[def:work]($n){$x=[t:read]{n:$n};return [t:read]{n:$x+10}};'
            '[try]{return [fn:work]{n:10}}[catch]{return 0}[finally]{[t:read]{n:40}}')
    with launch(code) as run:
        assert run.entered[10].wait(5), run.output
        ref = run.handles[0]
        pid = pause(ref, select_part(ref, 'function'), at='next_boundary')
        first = finish(run)
        assert first.get('suspended') and run.reads == [10]
        assert not any(e['kind'] in {'failure', 'recovered', 'function_result'} for e in first['evidence'])
        choose(ref, pid, changes={'n': 30})
        assert resume(run)['value'] == resume(run)['value'] == 30
        assert run.reads == [10, 30, 40]


def test_held_function_failure_keeps_existing_fallback(launch):
    with launch('[def:f](){return [t:read]{n:10}}; [fn:f]{} ?? 99', fail=(10,)) as run:
        assert run.entered[10].wait(5), run.output
        ref = run.handles[0]
        pid = pause(ref, select_part(ref, 'function'))
        out = finish(run)
        assert out.get('value') == 99, out.get('error')
        assert part(ref, pid)['state'] == 'released'


def test_two_parallel_next_calls_wait_independently_and_recheck_input(launch):
    with launch(SHARED + ';' + PAIR) as run:
        assert run.entered[10].wait(5) and run.entered[20].wait(5)
        ref = run.handles[0]
        ids = [pause(ref, select_part(ref, 'function', {'n': n}), str(n), 'next_boundary') for n in (10, 20)]
        first = finish(run)
        assert [p['part_id'] for p in first['waiting']['parts']] == ids
        assert decide(ref, ids[0])['accepted']
        assert not P.ready(_journal(run, ref))
        choose(ref, ids[1], changes={'n': 10})
        with sqlite3.connect(_journal(run, ref)) as db:
            db.execute("UPDATE part_events SET meta=json_set(meta,'$.original_hash','stale') WHERE kind='held' AND part_id=?",
                       (ids[1],))
        assert resume(run)['diagnostic']['code'] == 'PART_CHANGED'
        assert sorted(run.reads) == [10, 20, 30]


def test_scoped_steering_excludes_same_part_but_allows_sibling(launch):
    from ibl_run_control import steer
    from ibl_v2_ir import digest
    with launch(SHARED + ';' + PAIR) as run:
        assert run.entered[10].wait(5) and run.entered[20].wait(5)
        ref = run.handles[0]
        a, b = [select_part(ref, 'function', {'n': n}) for n in (10, 20)]
        progress = status(ref)['progress']

        def change(detail, n):
            target = next(t for t in progress['boundaries'] if detail['part_id'] in t['scope_context']['parts']
                          and t['next_ordinal'] == 1)
            return {'root_task': progress['root_task'], 'plan_hash': progress['plan_hash'],
                    'scope': target['scope'], 'node_id': target['node_id'], 'ordinal': 1,
                    'revision': target['revision'], 'expected_args_hash': digest({'n': n}), 'changes': {'n': 10}}

        pid = pause(ref, a, at='next_boundary')
        with pytest.raises(ValueError, match='보류'):
            steer(ref, change(a, 30), 'conflicting')
        with pytest.raises(ValueError, match='request_id'):
            steer(ref, change(b, 40), 'hold')
        assert steer(ref, change(b, 40), 'ordinary')['accepted']
        assert not send(ref, 'overlap', op='hold', part_id=b['part_id'], revision=b['revision']).get('accepted')
        assert finish(run)['suspended']
        choose(ref, pid, changes={'n': 20})
        assert resume(run)['value'] == [20, 10]
        assert sorted(run.reads) == [10, 10, 20, 20]


def test_supplement_37_only_with_fresh_receipt_and_scope(launch):
    inputs = [{'id': str(i), 'n': 20 if i == 37 else 10, 'amount': None if i == 37 else 10}
              for i in range(1, 41)]
    code = CODE.replace(ROWS, '$items').replace('revenue:$v', 'revenue:$it.amount')
    with launch(code, inputs={'items': inputs}, completion=[{**DUTY, 'scope': ['rows', 36, 'revenue']}]) as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        pid = pause(ref, select_part(ref, 'row', index=36))
        assert finish(run)['suspended']
        held = part(ref, pid)
        assert held['original'] == {'id': '37', 'revenue': None}

        def read(token):
            return handle_request({'edition': 2, 'code': 'return [t:read]{n:40}',
                                   'inputs': {'part_context': token}}, run.root)['task_ref']
        def propose(rid, source):
            return send(ref, rid, op='propose', part_id=pid, revision=held['revision'],
                        source_ref=source, field=['revenue'])
        assert 'part_context' in propose('stale', read('different'))['error']
        with actor_context(agent_id='another-agent'):
            foreign = read(held['part_context'])
        assert not propose('denied', foreign).get('accepted')
        source = read(held['part_context'])
        proposed = propose('p', source)
        assert proposed.get('value') == {'id': '37', 'revenue': 40}, proposed
        assert proposed == propose('p', source)
        assert not P.ready(_journal(run, ref))
        seen = P.human(ref, {'op': 'view', 'part_id': pid})['part']
        assert seen['candidates'][0]['source_ref']['task_ref'] == source
        send(ref, 'd', op='resolve', part_id=pid, revision=proposed['part']['revision'],
             choice='candidate', candidate_ref=proposed['candidate_ref'])
        out = resume(run)
        assert out['value']['total'] == 430 and out['completion']['status'] == 'satisfied'
        assert [r['revenue'] for r in out['value']['rows']] == [10] * 36 + [40, 10, 10, 10]
        assert run.reads.count(10) == 39 and run.reads.count(20) == 1 and run.reads.count(40) == 3
        assert len([e for e in out['evidence'] if e['kind'] == 'part_source']) == 1


def test_human_answer_only_changes_one_field_and_does_not_mint_read(launch, monkeypatch):
    import ibl_questions as questions
    import ibl_run_journal
    monkeypatch.setattr(questions, 'runs_root', ibl_run_journal.runs_root)
    monkeypatch.setattr(questions, '_notify', lambda _: None)
    with launch(completion=[{**DUTY, 'scope': ['rows', 1, 'revenue']}]) as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        pid = hold(ref, 'B')
        finish(run)
        held = part(ref, pid)
        q = questions.ask({'title': 'B', 'context': [{'part_context': held['part_context']}],
                           'fields': [{'key': 'amount', 'type': 'select', 'options': [{'value': 25, 'label': '25'}]}]},
                          run.root)['task_ref']
        edit = dict(source_ref=q, source_path=['amount'], field=['revenue'])
        assert '응답' in send(ref, 'pending', op='propose', part_id=pid, revision=held['revision'], **edit)['error']
        questions.answer(q, {'amount': 25}, channel='local')
        choose(ref, pid, **edit)
        out = resume(run)
        assert out['success'] and out['value']['total'] == 65
        assert out['completion']['status'] == 'undetermined'
        seen = part(ref, pid)
        assert seen['candidates'][0]['source_ref']['answered_by'] and seen['decided_at']


def test_delegation_requires_authorized_completed_scoped_result(launch, monkeypatch):
    with launch() as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        pid = hold(ref, 'B')
        finish(run)
        held = part(ref, pid)
        from dataclasses import asdict
        from pathlib import Path
        import conversation_sessions as sessions
        import delegation_tasks
        import principal
        import task_worker_store as store
        from conversation_db import ConversationDB
        from test_task_worker_store import payload
        path = Path(run.root) / 'conversations.db'
        db = ConversationDB(str(path))
        db.create_task('parent', 'user', 'gui', 'check', 'agent')
        session = sessions.SessionStore(path, 'messages', 'pair:1:2')
        binding = session.begin(session.create()['id'])
        monkeypatch.setattr(delegation_tasks, '_owner_db_path', lambda _: path)
        monkeypatch.setattr(delegation_tasks, 'get_task_row', lambda owner, task: db.get_task(task))
        monkeypatch.setitem(T._STATUS, 'delegation', delegation_tasks.task_status)
        meta = dict(payload(binding.session_id), project_path=run.root, principal=asdict(principal.current()))
        row = store.accept(path, 'parent', 'one', held['part_context'], meta)
        child = T.ref('delegation', row['task_id'], 'test')
        edit = dict(source_ref=child, field=['revenue'])
        assert '소유' in send(ref, 'not-owned', op='propose', part_id=pid, revision=held['revision'], **edit)['error']
        with sessions.scope(binding):
            store.claim(path, row['worker_session'])
            assert 'wait' in send(ref, 'busy', op='propose', part_id=pid, revision=held['revision'], **edit)['error']
            store.finish(path, row['task_id'], 'completed', json.dumps({'part_context': held['part_context'], 'value': 28}))
            choose(ref, pid, **edit)
        session.finish(binding, 'completed')
        assert resume(run)['value']['total'] == 68


WRITE_TAIL = CODE.split('return {rows')[0] + (
    '[t:write]{path:"other",content:"fixed"};'
    '[t:write]{path:"total",content:f"${sum(map($rows,($r)=>$r.revenue))}"};'
    'return sum(map($rows,($r)=>$r.revenue))')


def test_impact_and_repair_keep_decisions_without_repeating_calls(launch):
    with launch(WRITE_TAIL) as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        pid = hold(ref, 'B')
        finish(run)
        decide(ref, pid, PLUS_TWO)
        assert resume(run)['value'] == 62
        args = {'op': 'view', 'part_id': pid, 'field': ['revenue'], 'include': ['impact']}
        detail = P.human(ref, args)['part']
        impact = detail['impact']
        assert impact['result_used'] and impact['computations'], impact
        effect, = impact['effects']
        assert effect['state'] == 'returned' and effect['targets']['path'] == 'total'
        assert part(ref, pid, field=['id'], include=['impact'])['impact']['effects'] == []
        handle = {'run_id': ref['task_id']}
        def repair(code, **options):
            return handle_request({**run.request, 'code': code, 'repair': handle, **options}, run.root)
        edited = WRITE_TAIL + '+1'
        assert 'REPAIR_UNSUPPORTED' in json.dumps(repair(edited.replace('n:20', 'n:30'), check=True))
        checked = repair(edited, check=True)
        assert checked.get('ok'), checked
        assert checked['repair']['inherited_parts'][0]['candidate_ref'] == detail['candidate_ref']
        handle['plan_hash'] = checked['repair']['plan_hash']
        assert 'REPAIR_CHANGED' in json.dumps(repair(edited + '+1'))
        fixed = repair(edited)
        assert fixed.get('value') == 63, fixed
        assert repair(edited)['value'] == 63
        assert sorted(run.reads) == [10, 20, 30] and run.writes == ['fixed', '62']


def test_post_join_unheld_row_and_uncertain_effect_are_visible(launch):
    with launch(WRITE_TAIL) as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        pid = rows(ref)['B']['part_id']
        finish(run)
        group, = T.status(ref, observe={'impact': True})['progress']['joined']
        assert group['rows'] == 3
        with sqlite3.connect(_journal(run, ref)) as db:
            db.execute('UPDATE calls SET receipt=NULL WHERE rowid=(SELECT max(rowid) FROM calls)')
        detail = part(ref, pid, impact=True)
        assert detail['state'] == 'joined' and detail['options'] == []
        assert detail['impact']['effects'][0]['state'] == 'EFFECT_UNCERTAIN'
        assert P.human(ref, {'op': 'overview'})['uncertain']
        failed = handle_request({**run.request, 'check': True, 'repair': {'run_id': ref['task_id']}}, run.root)
        assert 'EFFECT_UNCERTAIN' in json.dumps(failed)
        assert run.writes == ['fixed', '60']


def test_early_original_and_history_cas_on_failed_tail(launch):
    with launch(WRITE_TAIL + '/$divisor', inputs={'divisor': 0}) as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        pid = hold(ref, 'B')
        decide(ref, pid)
        assert not finish(run)['success'] and run.writes == ['fixed', '60']
        handle = {'run_id': ref['task_id']}
        edited = {**run.request, 'code': WRITE_TAIL + '/($divisor+1)', 'repair': handle}
        checked = handle_request({**edited, 'check': True}, run.root)
        assert checked.get('ok'), checked
        handle['plan_hash'] = checked['repair']['plan_hash']
        with sqlite3.connect(_journal(run, ref)) as db:
            db.execute("UPDATE part_events SET actor='changed' WHERE kind='resolved'")
        assert 'REPAIR_CHANGED' in json.dumps(handle_request(edited, run.root))
        assert sorted(run.reads) == [10, 20, 30] and run.writes == ['fixed', '60']


def test_write_or_fabricated_result_cannot_supply_required_read(launch):
    with launch(SHARED + ';' + PAIR) as run:
        assert run.entered[10].wait(5)
        ref = run.handles[0]
        pid = pause(ref, select_part(ref, 'function', {'n': 10}))
        finish(run)
        held = part(ref, pid)
        for i, code in enumerate(('return [t:write]{path:"file",content:"40"}', 'return 40')):
            source = handle_request({'edition': 2, 'code': code,
                                     'inputs': {'part_context': held['part_context']}}, run.root)
            assert source['success']
            proposal = send(ref, f'bad{i}', op='propose', part_id=pid, revision=held['revision'],
                            source_ref={**source['task_ref'], 'success': True, 'result': 40})
            assert '독립 읽기' in proposal['error']
        assert not part(ref, pid)['candidates']
        source = handle_request({'edition': 2, 'code': 'return [t:read]{n:20}',
                                 'inputs': {'part_context': held['part_context']}}, run.root)
        choose(ref, pid, source_ref=source['task_ref'])
        done = resume(run)
        assert done['value'] == [20, 40] and done['component_completion']['status'] == 'satisfied'
        assert run.writes == ['40']
