import json, glob, os, re, time
from pathlib import Path
root = str(Path(__file__).resolve().parents[3] / "data/spill/supervision")
pat = re.compile(r"방금|아까|그 보고서|그 파일|이 보고서|위 보고서|직전|앞서|지난번|그 문서|그 표|만든 (보고서|파일|문서)|보고서.*(수정|고쳐|바꿔|추가)|다시 (써|만들)")
rows = []
for f in glob.glob(root + "/*/events.jsonl"):
    d = os.path.dirname(f); req = None; t0 = None; tools = []; task = None; refs = None
    for line in open(f, errors="replace"):
        try: e = json.loads(line)
        except ValueError: continue
        k = e.get("kind")
        if k == "turn.opened": t0 = e.get("time"); task = e.get("task_id")
        elif k == "situation.references": refs = e.get("included")
        elif k == "situation.observed" and req is None:
            o = e.get("observation") or {}
            if o.get("facet") == "request_ref":
                p = os.path.join(d, (o.get("value") or {}).get("id", "") + ".txt")
                req = open(p, errors="replace").read() if os.path.exists(p) else ""
        elif k == "tool.started" and e.get("role") == "execution":
            tools.append((e.get("name"), (e.get("input") or {}).get("excerpt", "")))
    rows.append((t0 or 0, task, refs, req or "", tools))
rows.sort()
hit = [r for r in rows if pat.search(r[3][:400])]
print("turns", len(rows), "with request text", sum(1 for r in rows if r[3]), "deixis hits", len(hit))
for t0, task, refs, req, tools in hit:
    print("==", time.strftime("%m-%d %H:%M", time.localtime(t0)), task, "refs", refs, "tools", len(tools))
    print("  Q:", req[:170].replace("\n", " "))
    for name, ex in tools[:3]: print("   -", name, ex[:150].replace("\n", " "))
