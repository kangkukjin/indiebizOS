#!/usr/bin/env python3
"""이베이완료행 — eBay 판매완료·판매중 검색 화면(한국어 판)의 본문 글에서 행을 뽑는다.

화면을 여는 일은 하지 않는다. [sense:crawl]로 받은 본문 글을 읽기만 한다.
입력(stdin JSON): text(본문 글) 또는 path(본문을 저장한 파일). 포함·제외(제목 정규식, 선택)·유사포함(기본 false)
출력(stdout JSON): items[title·date·price·list_price·ship·total·from·feedback·offer·bids], 요약[건수·중앙·p25·p75·처음·끝], 결과수, note
price 는 실제 표시된 판매가(원), list_price 는 할인 전 값, total 은 구매자가 낸 값(판매가+배송비)이다.
offer:true 는 제안을 받아들인 거래라 실제 값이 표시가보다 낮을 수 있다. ship 이 null 이면 배송비를 못 읽은 것이다.
‘더 적은 수의 단어와 일치하는 결과’ 뒤는 다른 물건이라 기본으로 뺀다.
"""
import json, re, statistics, sys

def won(s):
    return [int(x.replace(",", "")) for x in re.findall(r"KRW([\d,]+)", s)]

def main():
    a = json.load(sys.stdin)
    t = a.get("text") or (open(a["path"], encoding="utf-8").read() if a.get("path") else "")
    if not t:
        print(json.dumps({"success": False, "items": [], "note": "text 나 path 가 필요하다"}, ensure_ascii=False)); return
    n = re.search(r"결과 ([\d,]+)개", t)
    if not a.get("유사포함"):
        t = t.split("더 적은 수의 단어와 일치하는 결과")[0]
    items = []
    for p in re.split(r"판매됨 (?=20\d\d년)", t)[1:]:
        L = [x.strip() for x in p.split("\n") if x.strip()]
        d = re.match(r"(\d+)년 (\d+)월 (\d+)일", L[0]) if L else None
        price = next((won(x) for x in L if x.startswith("KRW")), [])
        if not d or not price or len(L) < 2:
            continue
        title = L[1]
        if a.get("포함") and not re.search(a["포함"], title, re.I): continue
        if a.get("제외") and re.search(a["제외"], title, re.I): continue
        s = next((x for x in L if "배송" in x), "")
        ship = 0 if "무료" in s else (won(s) or [None])[0]
        items.append({"title": title, "date": "%s-%02d-%02d" % (d[1], int(d[2]), int(d[3])), "price": price[0],
                      "list_price": price[1] if len(price) > 1 else None, "ship": ship,
                      "total": price[0] + ship if ship is not None else None,
                      "from": next((x[4:] for x in L if x.startswith("출발지 ")), ""),
                      "feedback": next((x.split("(")[-1].rstrip(")") for x in L if "긍정적 (" in x), ""),
                      "offer": any("오퍼 수락됨" in x for x in L), "bids": next((x for x in L if x.startswith("입찰")), "")})
    v = sorted(x["total"] for x in items if x["total"] is not None)
    q = statistics.quantiles(v, n=4) if len(v) > 1 else (v * 3 if v else [None] * 3)
    ds = [x["date"] for x in items]
    print(json.dumps({"success": True, "items": items, "결과수": int(n[1].replace(",", "")) if n else None,
        "요약": {"건수": len(items), "중앙": q[1], "p25": q[0], "p75": q[2], "처음": min(ds, default=None), "끝": max(ds, default=None)},
        "note": "" if items else "행 0건. 화면이 오류·인증 화면인지 본문을 확인한다. 판매 0건으로 읽지 않는다."}, ensure_ascii=False))

if __name__ == "__main__":
    main()
