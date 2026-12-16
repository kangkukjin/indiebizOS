"""회원 턴이 무엇을 남기는지 센다. 회원 대화의 본문은 읽지 않고 구조와 이름만 본다.

1) 회원 궤적 기록(data/member_episodes.db): 상황 기록·참조 인계·모델 입력 전달 사건 수.
2) 회원 기억 DB(data/member_home/*/memory.sqlite3): 저장된 턴 기록 수, 효과 보고가 든 기록 수, 쓰인 낱말 이름.
"""
import collections
import glob
import json
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

db = sqlite3.connect(f"file:{ROOT / 'data/member_episodes.db'}?mode=ro", uri=True)
print("회원 궤적:", db.execute("select count(distinct task_id), min(ts), max(ts) from trajectory_event").fetchone())
for row in db.execute("""select kind, count(*), count(distinct task_id) from trajectory_event
        where kind like 'supervision.situation%' group by 1 order by 2 desc"""):
    print("  ", row)

turns = with_calls = with_effect = receipts = 0
words = collections.Counter()
for path in glob.glob(str(ROOT / "data/member_home/*/memory.sqlite3")):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        receipts += conn.execute("select count(*) from talk_receipts").fetchone()[0]
    except sqlite3.Error:
        pass
    for (body,) in conn.execute("select body from episodes"):
        try:
            episode = json.loads(body) or {}
        except ValueError:
            continue
        turns += 1
        calls = episode.get("tool_calls") or []
        with_calls += bool(calls)
        with_effect += "operation-effect/1" in body
        for call in calls:
            if isinstance(call, dict):
                words.update(re.findall(r"\[([a-z]+:[a-z_]+)\]", json.dumps(call.get("input") or "", ensure_ascii=False)))
print("회원 기억: 접수", receipts, "| 저장된 턴 기록", turns, "| 도구 호출 있는 턴", with_calls, "| 효과 보고가 든 턴", with_effect)
print("  낱말:", words.most_common(12))
