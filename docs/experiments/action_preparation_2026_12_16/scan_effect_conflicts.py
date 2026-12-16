import json, sys, glob, collections
from pathlib import Path
root = str(Path(__file__).resolve().parents[3] / "data/spill/supervision")
tot = collections.Counter()
for f in sorted(glob.glob(root + "/*/events.jsonl")):
    rows = []
    for line in open(f, errors="replace"):
        if '"reported_effect"' not in line or 'situation.observed' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        o = (e.get("data") or e).get("observation") or e.get("observation") or {}
        if o.get("facet") != "reported_effect":
            continue
        d = e.get("data") or e
        path = (o.get("source_ref") or {}).get("path")
        rows.append((e.get("ts") or e.get("time") or d.get("ts"), o.get("call_id"), path, d.get("conflict"), d.get("late"),
                     (o.get("value") or {}).get("status"), o.get("signature", "")[:8], json.dumps(o.get("subject"), sort_keys=True)[-60:]))
    if not rows:
        continue
    tot["turns_with_effect"] += 1
    copy = [r for r in rows if r[2] and "operation_observations" in r[2]]
    if copy: tot["turns_with_copy"] += 1
    if any(r[3] for r in rows): tot["turns_with_conflict"] += 1
    if copy or any(r[3] for r in rows):
        print("==", f.split("/")[-2])
        for r in rows: print("  ", r[:7])
print(dict(tot))
