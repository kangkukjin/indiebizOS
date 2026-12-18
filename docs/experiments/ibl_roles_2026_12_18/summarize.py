"""저장된 교재 시험 점수를 검산한다. 모델 호출이나 운영 DB 접근은 없다."""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONDITIONS = ("AA", "AH", "BA", "BH", "BP", "BQ", "AQ")
TASKS = "audio chain doc dupes join ledger log package receipt recover search sheet".split()


def records(name):
    with (ROOT / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def check(rows, conditions=CONDITIONS):
    assert len(rows) == len(conditions) * len(TASKS)
    assert {(r["task"], r["condition"]) for r in rows} == {
        (task, c) for task in TASKS for c in conditions
    }
    plans = {}
    for row in rows:
        stages = row["steps"]
        assert 1 <= len(stages) <= 4 and set(stages) <= set("DYN")
        assert "Y" not in stages[:-1]
        assert int(row["describe"]) == stages.count("D")
        assert int(row["attempts"]) == len(stages.replace("D", "")) <= 3
        assert int(row["models"]) == len(stages) + 1
        assert int(row["passed"]) == int(stages.endswith("Y"))
        assert int(row["first"]) == int(stages.lstrip("D").startswith("Y"))
        assert int(row["direct"]) == int(stages.startswith("Y"))
        key = row["task"], row["condition"][0]
        plan = tuple(v for k, v in row.items() if k.startswith("plan_"))
        assert plans.setdefault(key, plan) == plan
        tokens = sum(int(row[role + field]) for role in ("plan", "exec")
                     for field in ("_input", "_output"))
        assert tokens == int(row["tokens"])
        assert tokens - int(row["plan_cached"]) - int(row["exec_cached"]) == int(row["uncached_out"])
        assert abs(float(row["seconds"]) - float(row["plan_seconds"]) - float(row["exec_seconds"])) < .001


def summarize(rows):
    print("조건 과제 정답 즉답 조회 모델호출 총토큰 캐시제외입출력 합산초")
    for c in CONDITIONS:
        group = [r for r in rows if r["condition"] == c]
        fields = ("passed", "direct", "describe", "models", "tokens", "uncached_out")
        print(c, len(group), *(sum(int(r[k]) for r in group) for k in fields),
              round(sum(float(r["seconds"]) for r in group), 2))
    for pair in ("AABA", "AHBH", "AABQ", "BABQ", "BABH", "BABP", "BHBQ", "BPBQ", "AAAQ", "AQBQ"):
        x, y = pair[:2], pair[2:]

        def total(c, key):
            return sum(float(r[key]) for r in rows if r["condition"] == c)
        print(x, "→", y, *(f"{key} {total(y, key)/total(x, key)-1:+.1%}"
                             for key in ("tokens", "uncached_out", "seconds")))


def routing():
    rows = records("routing.csv")
    assert len(rows) == 15 and len({r["task"] for r in rows}) == 15
    print("의식 교재, 액션 일치, 액션과 op 모두 일치")
    for c in "ABL":
        action = [r for r in rows if r["action"] == r[c + "_action"]]
        print(c, len(action), sum(r["op"] == r[c + "_op"] for r in action))


if __name__ == "__main__":
    data = records("scores.csv")
    check(data)
    summarize(data)
    print("연구 대화 연결 과제 제외")
    summarize([r for r in data if r["task"] != "chain"])
    routing()
    applied = records("applied.csv")
    check(applied, ("VV",))
    for skip in (None, "chain"):
        print("적용판 비교, 제외 과제", skip)
        for field in ("passed", "direct", "describe", "models", "tokens", "uncached_out", "seconds"):
            old = sum(float(r[field]) for r in data if r["condition"] == "AA" and r["task"] != skip)
            new = sum(float(r[field]) for r in applied if r["task"] != skip)
            print(field, round(old, 3), round(new, 3), f"{new/old-1:+.1%}" if old else "")
