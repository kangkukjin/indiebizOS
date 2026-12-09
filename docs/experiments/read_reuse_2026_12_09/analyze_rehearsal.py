"""예행 턴(또는 임의의 task_id 묶음)의 실행 원장을 읽어 같은 턴 안의 다시 읽기와 reuse 사용을 센다.

사용: indiebizOS 에서 .venv/bin/python3 docs/experiments/read_reuse_2026_12_09/analyze_rehearsal.py rehearsal_after.json
실행 원장은 읽기 전용으로만 연다.
"""
import glob
import json
import os
import sqlite3
import sys


def runs_of(task_ids):
    found = {t: [] for t in task_ids}
    for f in glob.glob('data/ibl_runs/*/*.sqlite'):
        try:
            db = sqlite3.connect(f'file:{os.path.abspath(f)}?mode=ro', uri=True)
            row = db.execute("select request, result from continuation").fetchone()
            if not row or not row[0]:
                continue
            req = json.loads(row[0])
            if req.get('task_id') not in found:
                continue
            res = json.loads(row[1] or '{}')
            rq = dict(req['request'][1]) if isinstance(req.get('request'), list) else {}
            code = rq.get('code', ['scalar', ''])[1] if isinstance(rq.get('code'), list) else ''
            created = (db.execute("select created from lifecycle").fetchone() or [0])[0]
            calls = []
            for ci, rc, reu in db.execute("select call_info, receipt, reusable from calls"):
                ci, rc = json.loads(ci or '{}'), json.loads(rc or '{}')
                if reu and rc.get('reuse_key') and 'value' in rc:
                    calls.append((rc['reuse_key'], ci.get('action')))
            found[req['task_id']].append({
                'created': created, 'run_id': os.path.basename(f)[:-7], 'reuse_passed': 'reuse' in rq,
                'reused_calls': (res.get('reuse') or {}).get('reused_calls', 0), 'calls': calls,
                'code': code[:160]})
        except (sqlite3.Error, ValueError, KeyError, TypeError):
            continue
    for runs in found.values():
        runs.sort(key=lambda r: r['created'])
    return found


def summarize(runs, actions=('sense:crawl', 'sense:stock')):
    seen, rereads, rereads_unreused = set(), 0, 0
    for r in runs:
        keys = [k for k, a in r['calls'] if a in actions]
        dup = [k for k in keys if k in seen]
        rereads += len(dup)
        if not r['reuse_passed']:
            rereads_unreused += len(dup)
        seen.update(keys)
    return {'runs': len(runs), 'reuse_runs': sum(r['reuse_passed'] for r in runs),
            'reused_calls': sum(r['reused_calls'] for r in runs),
            'same_key_rereads': rereads, 'external_rereads': rereads_unreused,
            'read_calls': sum(1 for r in runs for _, a in r['calls'] if a in actions)}


if __name__ == '__main__':
    rows = json.load(open(sys.argv[1]))
    found = runs_of([r['task_id'] for r in rows])
    for r in rows:
        s = summarize(found[r['task_id']])
        print(json.dumps({'kind': r['kind'], 'n': r['n'], 'state': r['state'], 'sec': r['seconds'], **s}, ensure_ascii=False))
