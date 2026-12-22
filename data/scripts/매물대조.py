"""한 회차의 실물 매물을 이전 관측과 대조한다. 조회·저장과 매입 판단은 호출자가 맡는다."""
import json
import sys
import unicodedata

STATES = {"미식별", "미조회", "접근실패", "비교불가", "조건부", "거래확인", "제외"}
FIELDS = ("시장", "pid", "title", "price", "url", "status", "model_key", "경로",
          "매입총액", "매입상한", "조사", "근거", "다음확인",
          "판본", "색", "흠", "부속")
FLAWS = {"", "새것같음", "쓴흔적", "고장·파손"}
COMPARE = ("title", "price", "status", "model_key", "경로", "매입총액", "매입상한", "조사")


def text(value):
    if not isinstance(value, str):
        raise ValueError("문자열이 필요합니다")
    return unicodedata.normalize("NFC", value.strip())


def normalize(row):
    if not isinstance(row, dict):
        raise ValueError("목록의 각 행은 객체여야 합니다")
    data = {k: row.get(k) for k in FIELDS}
    for key in ("시장", "pid", "title"):
        value = data[key]
        if key == "pid" and type(value) is int:
            value = str(value)
        if not isinstance(value, str) or not text(value):
            raise ValueError(f"{key} 누락 또는 형식 오류")
        data[key] = text(value)
    for key in ("price", "매입총액", "매입상한"):
        value = data[key]
        if value is not None and (type(value) is not int or (key != "매입상한" and value < 0)):
            raise ValueError(f"{key}은 원 단위 정수 또는 null이어야 합니다")
    for key in ("url", "status", "model_key", "경로", "근거", "다음확인", "조사", "판본", "색", "흠", "부속"):
        data[key] = text(data[key]) if data[key] is not None else ""
    if data["흠"] not in FLAWS:
        raise ValueError("흠은 새것같음·쓴흔적·고장·파손 중 하나이고 모르면 비웁니다")
    data["조사"] = data["조사"] or ("미조회" if data["model_key"] else "미식별")
    state = data["조사"]
    if state not in STATES:
        raise ValueError(f"알 수 없는 조사 상태 {state}")
    if state not in ("미식별", "제외") and not data["model_key"]:
        raise ValueError("모델·판본 식별 전에는 미식별 또는 제외로 기록하세요")
    if state == "미식별" and data["model_key"]:
        raise ValueError("식별한 모델의 조사 상태를 갱신하세요")
    if state not in ("미식별", "미조회") and not data["근거"]:
        raise ValueError(f"{state}에 근거가 필요합니다")
    if state in ("접근실패", "조건부", "비교불가") and not data["다음확인"]:
        raise ValueError(f"{state}에 다음확인이 필요합니다")
    return data


def compare(args):
    if not isinstance(args, dict) or set(args) - {"목록", "이전"}:
        raise ValueError("목록, 이전만 받습니다")
    if not isinstance(args.get("목록"), list) or not isinstance(args.get("이전", []), list):
        raise ValueError("목록은 필수 목록이고 이전은 선택 목록입니다")
    previous = {}
    models = set()
    for raw in args.get("이전", []):
        row = normalize(raw)
        previous[row["시장"], row["pid"]] = row
        if row["model_key"]:
            models.add(row["model_key"])

    current = {}
    for raw in args["목록"]:
        row = normalize(raw)
        key = row["시장"], row["pid"]
        if current.setdefault(key, row) != row:
            raise ValueError(f"같은 회차의 {key} 내용이 다릅니다. 원문을 대조해 한 행으로 합치세요")

    items, new_models = [], set()
    for key, row in current.items():
        old = previous.get(key)
        model = row["model_key"]
        if model and model not in models:
            new_models.add(model)
        changes = [k for k in COMPARE if old[k] != row[k]] if old else []
        cost, limit = row["매입총액"], row["매입상한"]
        items.append({
            **row,
            "새글": old is None,
            "새품목": model not in models if model else None,
            "달라진칸": changes,
            "상한여유": limit - cost if cost is not None and limit is not None else None,
        })
    return {
        "success": True, "items": items,
        "요약": {
            "고유글": len(items), "새글": sum(r["새글"] for r in items),
            "새품목": len(new_models), "중복": len(args["목록"]) - len(items),
            "조사별글": {s: sum(r["조사"] == s for r in items) for s in sorted(STATES)},
        },
    }


if __name__ == "__main__":
    try:
        result = compare(json.load(sys.stdin))
    except ValueError as exc:
        result = {"success": False, "error": str(exc), "items": []}
    print(json.dumps(result, ensure_ascii=False))
