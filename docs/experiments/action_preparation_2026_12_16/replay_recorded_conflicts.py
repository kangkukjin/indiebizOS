"""충돌이 기록된 실제 턴의 도구 결과 원문을 지금 코드의 관측 경로에 다시 넣어 본다.

감독 저장소의 근거 파일(그 턴이 실제로 받은 결과)만 읽고, 메모리 Situation 에 넣는다.
기기에는 아무것도 보내지 않는다. 기록 당시의 판정(conflict)과 지금 코드의 판정을 나란히 낸다.
"""
import glob
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401
from execution_situation import Situation  # noqa: E402
from situation_evidence import observe_result  # noqa: E402

store = ROOT / "data/spill/supervision"
for events in sorted(glob.glob(str(store / "*/events.jsonl"))):
    turn = os.path.dirname(events)
    seen, recorded_conflict = [], False
    for line in open(events, errors="replace"):
        if '"reported_effect"' not in line:
            continue
        event = json.loads(line)
        obs = event.get("observation") or {}
        if event.get("kind") != "situation.observed" or obs.get("facet") != "reported_effect":
            continue
        recorded_conflict = recorded_conflict or bool(event.get("conflict"))
        ref = obs.get("source_ref") or {}
        if (ref.get("id"), obs.get("call_id")) not in seen:
            seen.append((ref.get("id"), obs.get("call_id")))
    if not recorded_conflict:
        continue
    situation = Situation("owner", "replay", lambda *a, **kw: None, lambda v: {"id": "replay"})
    loaded = 0
    for evidence_id, call_id in seen:
        path = os.path.join(turn, str(evidence_id) + ".txt")
        if not os.path.exists(path):
            continue
        try:
            value = json.loads(open(path, errors="replace").read())
        except ValueError:
            continue
        observe_result(situation, value, {"id": evidence_id}, call_id)
        loaded += 1
    rows = [r for r in situation.snapshot()["observations"] if r["latest"]["facet"] == "reported_effect"]
    print(os.path.basename(turn)[:8], "| 기록 당시: conflict | 다시 넣은 결과", loaded, "개 →",
          [(r["availability"], r["latest"]["value"].get("status"), r["latest"]["source_ref"].get("path")) for r in rows])
