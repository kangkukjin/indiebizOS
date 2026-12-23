"""매물찾기의 얼린 낱말 — 공매노트낙찰·이베이리서치행 스크립트와 이베이리서치·링크확인 관용구 (2026-11-30).

왜 얼렸나(그날 기록): 정기 실행이 공매노트를 한 번에 여섯 번 셸 curl+정규식으로 새로 짜 읽었고, eBay 제품 리서치
읽기는 두 번의 실행에서 아홉 번 새로 지었으며(`[def:tp]`), 링크 확인은 다섯 호에서 되풀이됐다. 링크 확인은 로그인
없는 탐침의 403 을 "막혔다"로 옮겨 적었다.

지키는 계약:
  L1. 공매노트 목록·상세의 값은 사이트 표기를 원으로 바꾼 것이고, 화면 꼴이 달라 못 읽으면 0건이 아니라 못 읽었다고 말한다.
  L2. 이베이리서치행은 화면을 열지 않는다. 표지가 없으면 빈 값과 까닭을 돌려주고, 로그인 화면을 결과 없음으로 읽지 않는다.
  L3. 관용구의 이름·원문·시드가 서로 맞고, 개인 업무의 스크립트는 등록부에 origin: user 다(설치 파일에 싣지 않는다).
네트워크는 타지 않는다.

실행: .venv/bin/python -m pytest backend/test_resale_local_words.py
"""
import importlib.util
import io
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "data" / "scripts"
IDIOMS = ROOT / "data" / "idioms"


def load(name):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(module, args, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(args, ensure_ascii=False)))
    try:
        module.main()
    except SystemExit:
        pass
    return json.loads(capsys.readouterr().out)


# ── L1 공매노트낙찰 ──────────────────────────────────────────────────────────

CARD = ('<article class="item-card"><a class="item-image" href="/item/{id}/"></a><div class="item-body">'
        '<div class="badges"><span class="badge purple">낙찰</span><span class="item-type">동산 · 컴퓨터및주변기기</span></div>'
        '<h3><a href="/item/{id}/">{title}</a></h3><p class="item-location">서울 서초구 서초동</p>'
        '<div class="item-price"><span>낙찰가</span><strong>{price}</strong>{rate}</div>'
        '<div class="item-meta"><span><svg class="icon"></svg>개찰 2026.11.27</span></div></div></article>')


def list_page(total, cards):
    return (f'<section id="landing-list"><h2>조건에 맞는 낙찰기록 <strong>{total}</strong>건</h2>'
            f'<div class="item-list">{"".join(cards)}</div></section>')


DETAIL = """<h1>어느 재단 비품(노트북) 공매</h1>
<p>서울특별시에 있는 물건입니다. 공고기관은 파산재단(어느법원관할)입니다.</p>
<dl class="data-pairs"><div><dt>물건관리번호</dt><dd>2026-1100-000001</dd></div><div><dt>원문 물건명</dt><dd>어느 재단 비품(노트북)</dd></div>
<div><dt>재산유형</dt><dd>파산자산</dd></div><div><dt>용도</dt><dd>컴퓨터및주변기기</dd></div><div><dt>소재지</dt><dd>서울특별시 서초구</dd></div></dl>
<table><caption class="sr-only">회차</caption><thead><tr><th>회차</th><th>마감일</th><th>최저입찰가</th><th>상태</th></tr></thead>
<tbody><tr><td>2회</td><td>2026.11.25</td><td>40만 원</td><td>낙찰</td></tr><tr><td>1회</td><td>2026.11.24</td><td>70만 원</td><td>유찰</td></tr></tbody></table>
<table><thead><tr><th>개찰일</th><th>결과</th><th>낙찰가</th><th>낙찰가율</th><th>유효입찰자</th></tr></thead>
<tbody><tr><td>2026.11.26</td><td>낙찰</td><td>48.9만 원</td><td>—</td><td>2명</td></tr><tr><td>2026.11.25</td><td>유찰</td><td>—</td><td>—</td><td>0명</td></tr></tbody></table>"""


@pytest.fixture(scope="module")
def gm():
    return load("공매노트낙찰")


@pytest.mark.parametrize("label, expected", [
    ("5,488만 원", 54_880_000), ("48.9만 원", 489_000), ("1억 2,300만 원", 123_000_000),
    ("9,000원", 9_000), ("—", None), ("", None), (None, None)])
def test_won_reads_the_site_notation(gm, label, expected):
    assert gm.won(label) == expected


def test_list_rows_carry_price_rate_and_link(gm):
    page = list_page("162", [
        CARD.format(id="2026-1100-000001", title="어느 교육지원청 불용물품 공매", price="5,488만 원",
                    rate='<span class="discount">낙찰가율 498.2%</span>'),
        CARD.format(id="2026-1100-000002", title="어느 재단 비품(노트북) 공매", price="48.9만 원", rate="")])
    total, rows = gm.parse_list(page)
    assert total == 162 and [r["id"] for r in rows] == ["2026-1100-000001", "2026-1100-000002"]
    assert rows[0]["price"] == 54_880_000 and rows[0]["price_rate_pct"] == 498.2 and rows[0]["opened"] == "2026.11.27"
    assert rows[1]["price"] == 489_000 and rows[1]["price_rate_pct"] is None      # 낙찰가율이 없는 건이 많다
    assert rows[0]["url"] == "https://auction.minmins.kr/item/2026-1100-000001/" and rows[0]["result"] == "낙찰"


def test_detail_reads_rounds_and_results(gm):
    row = gm.parse_detail("2026-1100-000001", DETAIL)
    assert row["name"] == "어느 재단 비품(노트북)" and row["asset_type"] == "파산자산"
    assert row["agency"] == "파산재단(어느법원관할)"
    assert [(r["round"], r["min_bid"], r["state"]) for r in row["rounds"]] == [("2회", 400_000, "낙찰"), ("1회", 700_000, "유찰")]
    assert [(r["result"], r["price"], r["bidders"]) for r in row["results"]] == [("낙찰", 489_000, 2), ("유찰", None, 0)]


def test_list_run_reports_partial_reads_and_unreadable_pages(gm, monkeypatch, capsys):
    pages = {1: list_page("30", [CARD.format(id=f"A-{i}", title="물건", price="10만 원", rate="") for i in range(12)])}
    seen = []

    def fake_fetch(url):
        seen.append(url)
        page = int(re.search(r"page=(\d+)", url).group(1)) if "page=" in url else 1
        return pages.get(page, "<html>바뀐 화면</html>")

    monkeypatch.setattr(gm, "fetch", fake_fetch)
    monkeypatch.setattr(gm, "GAP_S", 0)
    out = run(gm, {"분류": "computers", "검색어": "파산재단"}, monkeypatch, capsys)
    assert out["success"] and out["total"] == 30 and len(out["items"]) == 12 and "30건 가운데 앞의 12건" in out["note"]
    assert "q=" in seen[0] and "computers" in seen[0]
    # 화면 꼴이 바뀌어 수도 행도 못 읽으면 0건이라고 하지 않는다.
    pages.clear()
    out = run(gm, {"분류": "kitchen"}, monkeypatch, capsys)
    assert out["items"] == [] and out["total"] is None and "0건으로 읽지 않는다" in out["note"]


def test_bad_input_is_refused_and_limits_are_reported(gm, monkeypatch, capsys):
    assert run(gm, {"분류": "책"}, monkeypatch, capsys)["success"] is False
    assert run(gm, {"쪽수": 0}, monkeypatch, capsys)["success"] is False
    monkeypatch.setattr(gm, "fetch", lambda url: DETAIL)
    monkeypatch.setattr(gm, "GAP_S", 0)
    out = run(gm, {"물건번호": [f"2026-1100-{i:06d}" for i in range(12)]}, monkeypatch, capsys)
    assert out["mode"] == "detail" and len(out["items"]) == gm.DETAILS_MAX
    assert out["clamped"] is True and out["requested"] == 12 and out["limit"] == gm.DETAILS_MAX


# ── L2 이베이리서치행 ────────────────────────────────────────────────────────

def research_text(rows):
    head = ("제품 리서치\nUS$142.79\n평균 판매 가격\nUS$2.50 – US$485.00\n판매 가격 범위\nUS$7.55\n평균 배송비\n"
            "67%\n무료 배송\n22.75%\n판매량\n101\n총 판매자\n리스팅\n마지막으로 판매된 날짜\n")
    body = "".join(f"사진, 전체 크기의 이미지 미리 보기\n{title}\n편집\n₩{price}\n고정가\n{ship}\n액션\n{sold}\n₩{price * sold}\n0\n2026년 11월 30일\n"
                   for title, price, ship, sold in rows)
    return head + body


@pytest.fixture(scope="module")
def tp():
    return load("이베이리서치행")


def test_research_rows_and_summary(tp, monkeypatch, capsys):
    text = research_text([("화면 개조 본체", 239, "₩40.00", 170), ("화면 키트", 55, "무료", 1_106)])
    out = run(tp, {"text": text}, monkeypatch, capsys)
    assert out["summary"] == {"avg_price_usd": 142.79, "price_low_usd": 2.5, "price_high_usd": 485.0,
                              "avg_shipping_usd": 7.55, "free_shipping_pct": 67, "sell_through_pct": 22.75, "sellers": 101}
    assert [(r["title"], r["sold"]) for r in out["items"]] == [("화면 키트", 1106), ("화면 개조 본체", 170)]   # 판 수가 많은 순
    assert out["items"][0]["shipping"] == 0.0 and out["items"][1]["shipping"] == 40.0 and out["items"][1]["price"] == 239.0
    assert out["rows_read"] == 2 and out["sold_sum"] == 1276 and "note" not in out
    assert {r["last_sold_day"] for r in out["items"]} == {"2026-11-30"} and tp.day("Dec 7, 2026") is None
    top = run(tp, {"text": text, "상위": 1}, monkeypatch, capsys)
    assert len(top["items"]) == 1 and top["rows_read"] == 2 and top["sold_sum"] == 1106


def test_listing_links_attach_by_title_and_gaps_are_reported(tp, monkeypatch, capsys):
    text = research_text([("화면 개조 본체", 239, "₩40.00", 170), ("화면 키트", 55, "무료", 1_106)])
    links = [{"name": "화면  개조 본체", "href": "https://www.ebay.com/itm/111?hash=abc"},      # 공백 차이는 같은 제목이다
             {"name": "다른 것", "href": "https://www.ebay.com/itm/999"},
             {"name": "화면 키트", "href": "https://www.ebay.com/sh/research"}]                  # 리스팅 주소가 아니다
    out = run(tp, {"text": text, "links": links}, monkeypatch, capsys)
    by_title = {r["title"]: r["url"] for r in out["items"]}
    assert by_title == {"화면 개조 본체": "https://www.ebay.com/itm/111", "화면 키트": None}
    assert out["links_attached"] == 1 and "2행 가운데 1행에만" in out["note"]
    full = run(tp, {"text": text, "links": links + [{"name": "화면 키트", "href": "https://www.ebay.com/itm/222"}]},
               monkeypatch, capsys)
    assert all(r["url"] for r in full["items"]) and "note" not in full


def test_missing_screen_is_not_read_as_no_sales(tp, monkeypatch, capsys):
    login = run(tp, {"text": "Sign in to your account\n로그인"}, monkeypatch, capsys)
    assert login["items"] == [] and login["summary"] == {} and "로그인" in login["note"]
    loading = run(tp, {"text": "제품 리서치\n불러오는 중"}, monkeypatch, capsys)
    assert loading["items"] == [] and "표지가 없다" in loading["note"]
    assert run(tp, {"상위": 3}, monkeypatch, capsys)["success"] is False


# ── L3 등록 상태 ─────────────────────────────────────────────────────────────

def test_idiom_sources_match_their_seeds():
    seeds = json.loads((IDIOMS / "resale_seeds.json").read_text(encoding="utf-8"))
    named = {row["alias"]: row for row in seeds if row.get("alias")}
    assert set(named) == {"이베이리서치", "링크확인"}
    for alias, row in named.items():
        source = (IDIOMS / row["source_file"]).read_text(encoding="utf-8")
        assert f"[def:{alias}](" in source and row["always_on"] is False     # 가이드·지도가 소개한다. 상시 소개가 아니다
    calls = "\n".join(row.get("ibl_code", "") for row in seeds if not row.get("alias"))
    assert "[fn:이베이리서치]" in calls and "[fn:링크확인]" in calls and '"공매노트낙찰"' in calls
    assert '[self:script]{id:"이베이리서치행"' in (IDIOMS / "ebay_research.ibl").read_text(encoding="utf-8")


def test_personal_task_scripts_stay_out_of_the_installer():
    registry = yaml.safe_load((SCRIPTS / "registry.yaml").read_text(encoding="utf-8"))
    for name in ("한달장사", "야후옥션낙찰", "공매노트낙찰", "이베이리서치행"):
        entry = registry[name]
        assert entry["origin"] == "user" and (SCRIPTS / entry["file"]).is_file(), name


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))


# ── 글의 신원과 판매 (docs/IBL_RESALE_NOUNS_DESIGN_2026_12_22.md) ──────────────

def _yahoo_page(tmp_path, page, rows):
    data = {"page": page, "props": {"pageProps": {"initialState": {"search": {"items": {"listing": {"items": rows}}}}}}}
    path = tmp_path / "page.html"
    path.write_text(f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>', encoding="utf-8")
    return str(path)


YAHOO = [{"auctionId": "g1", "title": "a", "price": 100, "endTime": "2026-12-22T13:20:01+09:00", "bidCount": 2},
         {"auctionId": "z2", "title": "b", "price": 200, "endTime": "2026-12-21T13:20:01+09:00", "isFleamarketItem": True},
         {"title": "번호가 없는 행", "price": 300}]


def test_yahoo_closed_list_gives_sold_identity(tmp_path, monkeypatch, capsys):
    out = run(load("야후옥션낙찰"), {"저장된_페이지": _yahoo_page(tmp_path, "/closedsearch/closedsearch/[[...params]]", YAHOO)}, monkeypatch, capsys)
    assert [r["sold_id"] for r in out["items"]] == ["야후옥션:g1", "야후플리마켓:z2", None]      # 번호를 지어내지 않는다
    assert {r["currency"] for r in out["items"]} == {"JPY"} and out["items"][0]["price_kind"] == "낙찰가"
    assert out["items"][1]["url"] == "https://paypayfleamarket.yahoo.co.jp/item/z2"


def test_yahoo_ongoing_list_is_never_a_sale(tmp_path, monkeypatch, capsys):
    out = run(load("야후옥션낙찰"), {"저장된_페이지": _yahoo_page(tmp_path, "/search/search/[[...params]]", YAHOO)}, monkeypatch, capsys)
    assert not any(r["sold_id"] for r in out["items"]) and out["items"][0]["listing_id"] == "야후옥션:g1"
    assert out["items"][0]["price_kind"] == "현재가" and "진행 중" in out["주의"]


def test_ebay_identity_comes_only_from_the_link():
    rows = [{"title": "Pen A"}, {"title": "Pen B"}]
    load("이베이리서치행").attach_links(rows, [{"name": "Pen A", "href": "https://www.ebay.com/itm/some-pen/377684157331?x=1"}])
    assert [r["listing_id"] for r in rows] == ["eBay:377684157331", None]


@pytest.mark.parametrize("name, nouns", [("야후옥션낙찰", {"판매": "sold_id", "매물": "listing_id"}),
                                         ("이베이리서치행", {"판매": "listing_id"})])
def test_scripts_declare_their_nouns(name, nouns):
    import boot_paths  # noqa: F401
    from ibl_noun_yields import script_problems
    entry = yaml.safe_load((SCRIPTS / "registry.yaml").read_text(encoding="utf-8"))[name]
    assert not script_problems(entry["yields"])
    assert {y["noun"]: y["roles"]["매물"]["id"] for y in entry["yields"]} == nouns
