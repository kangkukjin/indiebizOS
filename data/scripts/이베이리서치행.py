#!/usr/bin/env python3
"""이베이리서치행 — eBay 판매자 허브 ‘제품 리서치’ 화면(판매됨 탭)의 본문 글에서 요약과 행을 뽑는다.

화면을 여는 일은 하지 않는다. 내장 브라우저로 연 화면의 본문 글을 받아 읽기만 한다(관용구 `이베이리서치`가
화면을 열고 이 스크립트에 넘긴다). 화면의 표기는 한국어 판이다.

입력: stdin 으로 JSON 객체 하나.  출력: stdout 으로 JSON 객체 하나.
  text    리서치 화면의 본문 글(필수)
  상위    판 수가 많은 순으로 앞의 몇 행만 돌려줄지(선택, 기본 전부)
  links   화면에서 뽑은 링크 목록 [{name, href}] (선택). 리스팅 제목과 같은 이름의 /itm/ 주소를 행의 url 로 붙인다

돌려주는 것:
  summary  평균 판매 가격·가격 범위·평균 배송비·무료 배송 비율·판매율(화면의 ‘판매량 %’)·총 판매자 수
  items    리스팅 한 줄씩 — title · price · format · shipping · sold(기간 안에 그 리스팅이 판 수) · revenue · last_sold · url ·
           listing_id(`eBay:상품번호`, 주소를 붙인 행만)
  sold_sum 읽은 행의 판 수 합. 판매자별 합이 아니다(리스팅은 판매자가 아니다)

행의 ₩ 표기는 달러 금액이라 $ 로 바꿔 적는다(2026-11-28 행 매출 ÷ 수량으로 확인). 요약이나 행을 읽지 못하면
빈 값과 함께 까닭을 note 로 알린다 — 0건을 ‘팔린 것 없음’으로 읽지 않는다.
"""
import json
import re
import sys

READY_MARK = "평균 판매 가격"        # 화면이 다 떴다는 표지
ROWS_MARK = "마지막으로 판매된 날짜"   # 행 머리줄의 마지막 칸
ROW_SPLIT = ", 전체 크기의 이미지 미리 보기\n"
LOGIN_MARKS = ("로그인", "Sign in", "Security Measure")


def number(label):
    try:
        return float(str(label).replace(",", ""))
    except ValueError:
        return None


def money(label):
    """'₩12.34' · 'US$12.34' → 달러 숫자. 무료 배송 같은 글자는 0, 못 읽으면 None."""
    s = str(label).strip()
    if "무료" in s:
        return 0.0
    m = re.search(r"([\d,]+(?:\.\d+)?)", s)
    return number(m.group(1)) if m else None


def parse_summary(text):
    m = re.search(
        r"US\$([\d,.]+)\n평균 판매 가격\nUS\$([\d,.]+) – US\$([\d,.]+)\n판매 가격 범위\nUS\$([\d,.]+)\n평균 배송비\n"
        r"(\d+)%\n무료 배송\n([\d.]+)%\n판매량\n([\d,]+)\n총 판매자", text)
    if not m:
        return {}
    return {"avg_price_usd": number(m[1]), "price_low_usd": number(m[2]), "price_high_usd": number(m[3]),
            "avg_shipping_usd": number(m[4]), "free_shipping_pct": int(m[5]),
            "sell_through_pct": number(m[6]),          # 올린 것 가운데 팔린 비율(화면 표기는 ‘판매량 %’)
            "sellers": int(m[7].replace(",", ""))}


def day(label):
    """'2026년 12월 7일' → '2026-12-07'. 다른 꼴이면 None(짐작하지 않는다)."""
    m = re.fullmatch(r"(\d{4})년 (\d{1,2})월 (\d{1,2})일", str(label or "").strip())
    return f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}" if m else None


def parse_rows(text):
    if ROWS_MARK not in text:
        return []
    rows = []
    body = text.split(ROWS_MARK, 1)[-1]
    for block in body.split(ROW_SPLIT)[1:]:
        lines = block.split("\n")
        try:
            at = lines.index("편집")
            sold = int(lines[at + 5].replace(",", ""))
        except (ValueError, IndexError):
            continue
        rows.append({"title": lines[0].strip(),
                     "price": money(lines[at + 1]), "format": lines[at + 2].strip(),
                     "shipping": money(lines[at + 3]), "sold": sold,
                     "revenue": money(lines[at + 6]), "last_sold": lines[at + 8].strip() if len(lines) > at + 8 else None,
                     "last_sold_day": day(lines[at + 8]) if len(lines) > at + 8 else None,
                     "currency": "USD", "price_kind": "체결가"})
    return rows


def attach_links(rows, links):
    """제목이 같은 /itm/ 링크를 행에 붙인다. 붙인 수를 돌려준다. 주소의 질의 문자열은 뗀다."""
    by_title = {}
    for link in links if isinstance(links, list) else []:
        if not isinstance(link, dict):
            continue
        href = str(link.get("href") or link.get("url") or "")
        name = " ".join(str(link.get("name") or link.get("text") or "").split())
        if "/itm/" in href and name:
            by_title.setdefault(name, href.split("?")[0])
    hit = 0
    for row in rows:
        row["url"] = by_title.get(" ".join(row["title"].split()))
        number = re.search(r"/itm/(?:[^/]+/)?(\d+)", row["url"] or "")
        row["listing_id"] = f"eBay:{number[1]}" if number else None      # 주소를 못 붙인 행은 신원을 모른다
        hit += row["url"] is not None
    return hit


def main():
    try:
        args = json.load(sys.stdin)
    except ValueError:
        args = None
    if not isinstance(args, dict) or not isinstance(args.get("text"), str):
        print(json.dumps({"success": False, "error": "text(리서치 화면의 본문 글)가 필요합니다", "items": []},
                         ensure_ascii=False))
        return
    text = args["text"]
    summary, rows = parse_summary(text), parse_rows(text)
    linked = attach_links(rows, args.get("links"))
    rows.sort(key=lambda r: -r["sold"])
    total_rows = len(rows)
    top = args.get("상위")
    if isinstance(top, int) and not isinstance(top, bool) and top > 0:
        rows = rows[:top]
    out = {"success": True, "summary": summary, "items": rows, "rows_read": total_rows,
           "sold_sum": sum(r["sold"] for r in rows), "text_chars": len(text)}
    notes = []
    if READY_MARK not in text:
        if any(mark in text for mark in LOGIN_MARKS) and "제품 리서치" not in text:
            notes.append("리서치 화면이 아니라 로그인·인증 화면으로 보인다. 내장 브라우저의 eBay 로그인을 확인한다.")
        else:
            notes.append(f"‘{READY_MARK}’ 표지가 없다. 화면이 다 뜨기 전에 읽었거나 결과가 없는 검색어다.")
    elif not summary:
        notes.append("요약 칸의 꼴이 달라 읽지 못했다. 화면 표기가 바뀌었을 수 있다.")
    if summary and not rows:
        notes.append("요약은 읽었지만 행을 읽지 못했다. 본문을 받은 글자 수가 모자랐거나 행의 꼴이 바뀌었다.")
    if rows and args.get("links") is not None and linked < total_rows:
        notes.append(f"리스팅 주소는 읽은 {total_rows}행 가운데 {linked}행에만 붙였다(화면 요소를 앞쪽만 읽는다). url 이 빈 행의 주소는 화면에서 따로 본다.")
        out["links_attached"] = linked
    if notes:
        out["note"] = " ".join(notes)
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
