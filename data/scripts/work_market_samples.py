"""저장된 날짜별 일감 표본을 다시 읽는다. 새 조회는 하지 않는다.

`일감공고수집`이 track:true로 남긴 `outputs/money_reports/samples/<출처>/YYYY-MM-DD.json`이 재료다.
한 공고가 여러 날에 실리면 한 줄로 합쳐 처음 본 날·마지막으로 본 날·실린 날 수를 붙인다.
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "outputs" / "money_reports" / "samples"
KST = ZoneInfo("Asia/Seoul")
SOURCES = ("g2b", "wishket", "nia")
SORTS = ("price", "first_seen", "last_seen", "days_seen", "deadline")


def sample_key(row):
    """일감공고수집과 같은 단위 — 차수만 오른 변경공고는 같은 공고다."""
    return re.sub(r"-\d+$", "", row.get("bid_no") or "") or row.get("url") or row.get("title")


def number(row):
    """정렬·거르기에 쓰는 금액. 나라장터는 price(추정가격), 위시켓은 price_text의 첫 금액."""
    if isinstance(row.get("price"), (int, float)):
        return int(row["price"])
    found = re.search(r"([\d,]{4,})\s*원", row.get("price_text") or "")
    return int(found[1].replace(",", "")) if found else None


def text_of(row):
    return " ".join(str(row.get(k) or "") for k in ("title", "agency", "category", "category_detail", "summary"))


def as_list(value):
    if value is None or value == "":
        return []
    return [str(v) for v in value] if isinstance(value, (list, tuple)) else [str(value)]


def dates_in(folder, args):
    files = sorted(p.stem for p in folder.glob("????-??-??.json"))
    if args.get("from") or args.get("to"):
        return [d for d in files if (args.get("from") or "0") <= d <= (args.get("to") or "9")]
    return files[-int(args.get("days") or 14):]


def matches(row, args, now_text):
    blob = text_of(row)
    words, exclude = as_list(args.get("words")), as_list(args.get("exclude"))
    if words and not any(w.lower() in blob.lower() for w in words):
        return False
    if any(w.lower() in blob.lower() for w in exclude):
        return False
    for key in ("category", "agency", "kind"):
        if args.get(key) and str(args[key]) not in str(row.get(key) or ""):
            return False
    price = number(row)
    if args.get("min_price") is not None and (price is None or price < int(args["min_price"])):
        return False
    if args.get("max_price") is not None and (price is None or price > int(args["max_price"])):
        return False
    if args.get("open_only") and row.get("deadline") and str(row["deadline"]) <= now_text:
        return False
    return True


def run(args):
    source = args.get("source") or "g2b"
    if source not in SOURCES:
        return {"success": False, "error": f"source는 {'/'.join(SOURCES)} 가운데 하나", "items": []}
    sort = args.get("sort") or "price"
    if sort not in SORTS:
        return {"success": False, "error": f"sort는 {'/'.join(SORTS)} 가운데 하나", "items": []}
    folder = SAMPLES / source
    dates = dates_in(folder, args)
    if not dates:
        return {"success": True, "source": source, "dates": [], "by_day": [], "count": 0, "items": [],
                "scope": "그 기간에 저장된 표본이 없음"}
    now_text = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    one = re.sub(r"-\d+$", "", str(args.get("bid_no") or "")) or args.get("url")
    merged, by_day = {}, []
    for date in dates:
        rows = json.loads((folder / f"{date}.json").read_text(encoding="utf-8"))
        hit = fresh = 0
        for row in rows:
            key = sample_key(row)
            if one and key != one:
                continue
            if not one and not matches(row, args, now_text):
                continue
            hit += 1
            fresh += row.get("new_to_sample") is True
            entry = merged.setdefault(key, {"first_seen": date, "days_seen": 0, "seen_on": []})
            entry["days_seen"] += 1
            entry["seen_on"].append(date)
            # 값은 마지막으로 본 날의 것. 차수·금액·마감이 바뀌면 여기서 드러난다.
            entry.update({k: v for k, v in row.items() if k != "new_to_sample"})
            entry["last_seen"] = date
            entry["price_number"] = number(row)
        by_day.append({"date": date, "total": len(rows), "matched": hit, "new_matched": fresh})
    items = list(merged.values())
    order = {"price": lambda r: r.get("price_number") or -1, "first_seen": lambda r: r["first_seen"],
             "last_seen": lambda r: r["last_seen"], "days_seen": lambda r: r["days_seen"],
             "deadline": lambda r: str(r.get("deadline") or "9")}[sort]
    items.sort(key=order, reverse=sort != "deadline")
    limit = int(args.get("limit") or 40)
    for row in items:
        if len(row["seen_on"]) > 6:
            row["seen_on"] = row["seen_on"][:3] + ["…"] + row["seen_on"][-2:]
    note = "나라장터 표본은 날마다 직전 24시간만 담으므로 한 공고는 보통 하루만 실린다. 이틀 이상 실린 것은 변경·재공고다." \
        if source == "g2b" else "위시켓 표본은 그날의 모집 중 최신 30건이다. 표본에서 빠졌다고 마감된 것은 아니다."
    return {"success": True, "source": source, "dates": dates, "by_day": by_day, "count": len(items),
            "returned": min(limit, len(items)), "items": items[:limit],
            "scope": f"{dates[0]}~{dates[-1]} 저장 표본 {len(dates)}일치(새 조회 없음). {note}"}


if __name__ == "__main__":
    try:
        print(json.dumps(run(json.loads(sys.stdin.read() or "{}")), ensure_ascii=False))
    except (ValueError, OSError) as exc:
        print(json.dumps({"success": False, "error": f"{type(exc).__name__}: {exc}", "items": []}, ensure_ascii=False))
        sys.exit(1)
