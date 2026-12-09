"""기간을 정해 같은 턴 재읽기·reuse 사용을 센다(설계 READ_REUSE_ACROSS_PROGRAMS_DESIGN_2026_12_09.md 10.2절).

사용: indiebizOS 에서 .venv/bin/python3 docs/experiments/read_reuse_2026_12_09/recount_period.py <시작 ISO> <끝 ISO> [v]
예: … 2026-11-24T00:00:00 2026-12-09T01:15:00  → 수리 전 기준선(재읽기 상황 124실행 중 reuse 33)
셋째 인자를 주면 실행별 줄을 찍는다. 실행 원장은 읽기 전용으로만 연다.
"""
import sqlite3, json, glob, os, datetime, collections, sys
since = datetime.datetime.fromisoformat(sys.argv[1]); until = datetime.datetime.fromisoformat(sys.argv[2])
verbose = len(sys.argv) > 3
turns = collections.defaultdict(list)
for f in glob.glob('data/ibl_runs/*/*.sqlite'):
    t = datetime.datetime.fromtimestamp(os.path.getmtime(f))
    if t < since or t > until + datetime.timedelta(hours=6): continue
    try:
        db = sqlite3.connect(f'file:{os.path.abspath(f)}?mode=ro', uri=True)
        c = db.execute("select request, result from continuation").fetchone()
        if not c or not c[0]: continue
        req = json.loads(c[0])
        conv = req.get('conversation') or {}
        turn = conv.get('turn_id') or req.get('task_id')
        if not turn: continue
        rq = dict((k, v) for k, v in (req['request'][1] if isinstance(req.get('request'), list) else []))
        created = db.execute("select created from lifecycle").fetchone()
        ts = created[0] if created else t.timestamp()
        if not (since.timestamp() <= ts <= until.timestamp()): continue
        res = json.loads(c[1] or '{}') if c[1] else {}
        calls = []
        for ci, rc, reu in db.execute("select call_info,receipt,reusable from calls"):
            if not reu or not rc: continue
            rc = json.loads(rc); ci = json.loads(ci or '{}')
            if rc.get('reuse_key') and 'value' in rc:
                calls.append((rc['reuse_key'], ci.get('action')))
        turns[turn].append(dict(ts=ts, f=f, reuse=rq.get('reuse'), calls=calls, agent=req.get('agent_id'),
                                task=req.get('task_id'), origin=conv.get('origin') or req.get('origin'),
                                reused=(res.get('reuse') or {}).get('reused_calls'), conv=conv))
    except Exception as e:
        print('ERR', f, e, file=sys.stderr)
multi = {k: sorted(v, key=lambda r: r['ts']) for k, v in turns.items() if len(v) >= 2}
print('턴', len(turns), '· 실행', sum(len(v) for v in turns.values()), '· 실행 2번 이상 턴', len(multi), '· 그 안 실행', sum(len(v) for v in multi.values()))
sit = with_reuse = hit = noreuse_dup_runs = dup_calls = 0
acts = collections.Counter(); rows = []
for turn, runs in multi.items():
    seen = {}
    for i, r in enumerate(runs):
        keys = [k for k, _ in r['calls']]
        overlap = [(k, a) for k, a in r['calls'] if k in seen and seen[k] != i]
        if r['reuse'] is not None:
            with_reuse += 1
            if r['reused']: hit += 1
            rows.append((r['ts'], turn, r['agent'], 'REUSE', r['reused'], len(keys)))
        elif overlap:
            noreuse_dup_runs += 1; dup_calls += len(overlap)
            for _, a in overlap: acts[a] += 1
            rows.append((r['ts'], turn, r['agent'], 'REREAD', len(overlap), len(keys)))
        for k in keys: seen.setdefault(k, i)
print('reuse 붙인 실행', with_reuse, '(영수증 받음', hit, ') · reuse 없이 같은 열쇠 재읽기 실행', noreuse_dup_runs, '· 재읽기 호출', dup_calls)
tot = hit + noreuse_dup_runs
print('재읽기 상황 실행', tot, '중 reuse로 받음', hit, f'({hit/tot:.0%})' if tot else '')
print(acts.most_common(10))
if verbose:
    for ts, turn, agent, kind, n, total in sorted(rows):
        print(datetime.datetime.fromtimestamp(ts).strftime('%m-%d %H:%M:%S'), kind, n, '/', total, agent, turn)
    one = next(iter(turns.values()))[0]
    print('conv keys sample', one['conv'])
