"""같은 대화 턴 안에서 reuse 없이 다시 읽은 호출을 센다(설계 READ_REUSE_ACROSS_PROGRAMS_DESIGN_2026_12_09.md 3절).

사용: indiebizOS 에서 .venv/bin/python3 docs/experiments/read_reuse_2026_12_09/count_duplicate_reads.py
실행 원장은 읽기 전용으로만 연다. 시작일은 since 를 고친다.
"""
import sqlite3,json,glob,os,datetime,collections,sys
since=datetime.datetime(2026,11,24)
turns=collections.defaultdict(list)
for f in glob.glob('data/ibl_runs/*/*.sqlite'):
    t=datetime.datetime.fromtimestamp(os.path.getmtime(f))
    if t<since: continue
    try:
        db=sqlite3.connect(f'file:{os.path.abspath(f)}?mode=ro',uri=True)
        c=db.execute("select request from continuation").fetchone()
        if not c or not c[0]: continue
        req=json.loads(c[0])
        conv=req.get('conversation') or {}
        turn=conv.get('turn_id') or req.get('task_id')
        if not turn: continue
        rq=dict((k,v) for k,v in (req['request'][1] if isinstance(req.get('request'),list) else []))
        used_reuse='reuse' in rq
        created=db.execute("select created from lifecycle").fetchone()
        calls=[]
        for ci,rc,reu in db.execute("select call_info,receipt,reusable from calls"):
            if not reu or not rc: continue
            rc=json.loads(rc); ci=json.loads(ci or '{}')
            if rc.get('reuse_key') and 'value' in rc:
                calls.append((rc['reuse_key'],ci.get('action'),rc.get('source')))
        turns[turn].append((created[0] if created else t.timestamp(),f,used_reuse,calls,req.get('agent_id'),req.get('task_id')))
    except Exception as e:
        pass
nt=nr=0; dup_turns=0; dup_calls=0; total_reads=0; reuse_runs=0; by_action=collections.Counter(); examples=[]
for turn,runs in turns.items():
    runs.sort()
    if len(runs)<2: continue
    nt+=1
    seen={}; tdup=0
    for i,(ts,f,ur,calls,agent,task) in enumerate(runs):
        nr+=1; reuse_runs+=ur
        for k,a,src in calls:
            total_reads+=1
            if k in seen and seen[k]!=i:
                if not ur:
                    tdup+=1; by_action[a]+=1
        for k,a,src in calls: seen.setdefault(k,i)
    if tdup: dup_turns+=1; dup_calls+=tdup; examples.append((tdup,task,agent,len(runs)))
print('turns with >=2 runs',nt,'runs',nr,'runs using reuse',reuse_runs)
print('reusable read calls',total_reads,'repeated reads (same key, earlier run same turn, no reuse)',dup_calls,'in turns',dup_turns)
print(by_action.most_common(12))
examples.sort(reverse=True); print(examples[:15])

# coverage: duplicate key found in immediately previous run vs only further back; reuse hit rate
prev=far=0; acts_far=collections.Counter()
hits=collections.Counter()
for turn,runs in turns.items():
    runs.sort()
    for i,(ts,f,ur,calls,agent,task) in enumerate(runs):
        if ur:
            db=sqlite3.connect(f'file:{os.path.abspath(f)}?mode=ro',uri=True)
            r=json.loads(db.execute("select result from continuation").fetchone()[0] or '{}')
            hits['reused' if (r.get('reuse') or {}).get('reused_calls') else 'zero']+=1
            continue
        prevkeys={k for k,_,_ in runs[i-1][3]} if i else set()
        older=set()
        for j in range(max(0,i-1)): older|={k for k,_,_ in runs[j][3]}
        for k,a,_ in calls:
            if k in prevkeys: prev+=1
            elif k in older: far+=1; acts_far[a]+=1
print('dup from previous run',prev,'only from older runs',far,acts_far.most_common(5))
print('reuse runs hit',hits)
