"""Public marketplace adapter contracts, including cursor and incomplete sources."""
import json

import boot_paths  # noqa: F401
import pytest
from test_shopping_sources import module

def product(pid=1, **fields):
    return {"type": "PRODUCT", "pid": pid, "name": f"RAM {pid}", "price": 10000,
            "status": "SELLING", "productImage": "https://example.com/image_w{res}.jpg",
            **fields}


def response(rows, cursor=None, total=20):
    return {"data": {"responses": {"mainGrid": {"searchResponse": {
        "data": rows, "cursor": cursor, "totalCount": total}},
        "recProductList": {"searchRecProductResponse": {"recProducts": [product(999)]}}}}}


def source(monkeypatch, pages):
    mod, calls = module("tool_used"), []
    pages = iter(pages)

    def get(url, params=None):
        calls.append((url, params.copy()))
        value = next(pages)
        if isinstance(value, Exception):
            raise value
        return json.dumps(value), 200

    monkeypatch.setattr(mod, "_get", get)
    return mod, calls


def test_current_search_contract_filters_ads_and_maps_product_fields(monkeypatch):
    mod, calls = source(monkeypatch, [response([
        {"type": "EXT_AD", "name": "unrelated"}, product(3, ad=True),
        product(1, status="SOLD_OUT", location="청주"), product(2, status="RESERVED"),
        product(4, status="UNKNOWN"),
    ])])
    result = mod.search_bunjang("RAM & 4GB", limit=10)
    assert calls == [("https://api.bunjang.co.kr/api/search/v8/web/search", {
        "q": "RAM & 4GB", "policyKey": "pw.product.keyword", "sort": "latest", "size": 40})]
    assert [r["title"] for r in result["items"]] == ["RAM 1", "RAM 2", "RAM 4"]
    first, reserved, unknown = result["items"]
    assert first["sold"] is True and first["location"] == "청주" and first["price"] == 10000
    assert first["url"] == "https://m.bunjang.co.kr/products/1"
    assert first["image"] == "https://example.com/image_w320.jpg"
    assert reserved["sold"] is False and "예약중" in reserved["meta"]
    assert unknown["sold"] is None and unknown["location"] is None


def test_cursor_not_page_length_or_count_controls_pagination(monkeypatch):
    mod, calls = source(monkeypatch, [response([product(1)], "opaque+cursor=", total=1),
                                    response([product(1), product(2)], None)])
    result = mod.search_bunjang("RAM", limit=2)
    assert len(calls) == 2 and calls[1][1]["cursor"] == "opaque+cursor="
    assert [r["title"] for r in result["items"]] == ["RAM 1", "RAM 2"]
    assert "truncations" not in result


def test_real_empty_does_not_use_recommendations(monkeypatch):
    mod, calls = source(monkeypatch, [response([], total=0)])
    result = mod.search_bunjang("nonexistent")
    assert result["items"] == [] and result["total_estimate"] == 0
    assert "truncations" not in result and len(calls) == 1


@pytest.mark.parametrize("bad", [{}, {"data": None}, response(None), response([None]),
                                 response([], cursor={}), response([product(name="")]),
                                 response([product(type="RENAMED")])])
def test_missing_or_invalid_main_grid_is_failure_not_zero(monkeypatch, bad):
    mod, _ = source(monkeypatch, [bad])
    result = mod.search_bunjang("RAM")
    assert result["success"] is False and "원천 구조 변경" in result["error"]


def test_later_http_failure_preserves_rows(monkeypatch):
    mod, _ = source(monkeypatch, [response([product()], "next"), RuntimeError("HTTP 503")])
    result = mod.search_bunjang("RAM")
    assert result["total"] == 1 and result["truncated"]
    assert result["truncations"][0]["reason"] == "fetch_error"


def test_repeated_cursor_is_partial_not_silent_success(monkeypatch):
    mod, calls = source(monkeypatch, [response([product()], "same"),
                                    response([product(2)], "same")])
    result = mod.search_bunjang("RAM")
    assert len(calls) == 2 and result["total"] == 2 and result["truncated"]
    assert "커서가 반복" in result["truncations"][0]["error"]


def test_region_missing_locations_is_observed_and_scan_is_bounded(monkeypatch):
    pages = [response([product(p * 60 + i + 1) for i in range(60)], str(p + 1)) for p in range(4)]
    mod, calls = source(monkeypatch, pages)
    result = mod.search_bunjang("RAM", region="청주")
    assert len(calls) == 4  # source can ignore size=40 and return 60 rows
    assert result["scanned"] == result["unlocated"] == 200 and result["items"] == []
    assert result["truncations"][0]["reason"] == "scan_limit"
    assert "지역 매물 부재를 단정할 수 없습니다" in result["note"]


def test_region_short_exhausted_source_preserves_unknown_locations(monkeypatch):
    mod, _ = source(monkeypatch, [response([product()], total=1)])
    result = mod.search_bunjang("RAM", region="청주")
    assert result["unlocated"] == 1 and result["items"] == []
    assert "판정 불가" in result["note"] and "truncations" not in result


def test_http_failure_is_not_empty(monkeypatch):
    mod = module("tool_used")
    monkeypatch.setattr(mod, "_get", lambda *a, **kw: ("Not Found", 404))
    result = mod.search_bunjang("RAM")
    assert result["success"] is False and "HTTP 404" in result["error"]


# ---- 판매완료 조회(sold=true, 2026-11-29) ----
# 실측한 원천 계약: 인자 없이 물으면 판매중만, status=SOLD_OUT 은 판매중에 판매완료를 더해 준다.

def test_sold_asks_for_sold_out_and_keeps_only_sold_rows(monkeypatch):
    mod, calls = source(monkeypatch, [response([
        product(1), product(2, status="SOLD_OUT", updatedAt="2026-11-20T01:02:03Z"),
        product(3, status="RESERVED"), product(4, status="SOLD_OUT"),
    ], total=75)])
    result = mod.search_bunjang("RAM", limit=10, sold=True)
    assert calls[0][1]["status"] == "SOLD_OUT"
    assert [r["title"] for r in result["items"]] == ["RAM 2", "RAM 4"]
    assert all(r["sold"] is True for r in result["items"])
    assert result["items"][0]["updated_at"] == "2026-11-20T01:02:03Z" and result["items"][1]["updated_at"] is None
    assert result["sold_only"] is True and result["scanned"] == 4
    # 원천의 totalCount 는 판매중+판매완료 합이라 판매완료 모집단으로 싣지 않는다.
    assert "total_estimate" not in result
    assert "표시가" in result["note"] and "truncations" not in result


def test_default_search_does_not_send_status(monkeypatch):
    mod, calls = source(monkeypatch, [response([product(1, updatedAt="2026-11-29T00:00:00Z")], total=1)])
    result = mod.search_bunjang("RAM", limit=10)
    assert "status" not in calls[0][1]
    assert "sold_only" not in result and result["total_estimate"] == 1
    assert result["items"][0]["updated_at"] == "2026-11-29T00:00:00Z"


def test_sold_scan_limit_is_reported_when_sold_rows_are_scarce(monkeypatch):
    # 다섯 쪽 내내 판매중만 오면 판매완료 0건은 '없음'이 아니라 '훑은 표본에 없음'이다.
    pages = [response([product(p * 40 + i + 1) for i in range(40)], str(p + 1)) for p in range(5)]
    mod, calls = source(monkeypatch, pages)
    result = mod.search_bunjang("RAM", limit=5, sold=True)
    assert len(calls) == 5 and all(c[1]["status"] == "SOLD_OUT" for c in calls)
    assert result["items"] == [] and result["scanned"] == 200
    assert result["truncations"][0]["reason"] == "scan_limit"


def test_sold_stops_when_limit_is_filled(monkeypatch):
    mod, calls = source(monkeypatch, [response([product(i, status="SOLD_OUT") for i in range(1, 41)], "next")])
    result = mod.search_bunjang("RAM", limit=3, sold=True)
    assert len(calls) == 1 and len(result["items"]) == 3
    # 조회 상한에 닿은 것이 아니라 요청한 개수만 고른 것이다 — 그래도 "이것이 전부"라고는 하지 않는다.
    assert [(t["scope"], t["reason"]) for t in result["truncations"]] == [("selection", "limit")]


def _used(tool_input):
    from types import SimpleNamespace
    return json.loads(module("handler").execute(tool_input, SimpleNamespace(tool_name="used_search")))


@pytest.mark.parametrize("src", ["danggeun", "joongna", "naver"])
def test_sold_on_sources_without_sold_listings_is_refused_not_empty(src):
    # 당근 검색은 어떤 인자로도 판매중 글만 준다(2026-11-29 실측) — 0건으로 답하면 '팔린 것 없음'으로 읽힌다.
    result = _used({"query": "자전거", "source": src, "region": "역삼동", "sold": True})
    assert result["success"] is False and result["error_type"] == "unsupported_option"
    assert result["items"] == [] and "bunjang" in result["error"]


def test_sold_must_be_boolean():
    result = _used({"query": "자전거", "sold": "yes"})
    assert result["success"] is False and result["error_type"] == "invalid_argument"


def test_unknown_source_with_sold_still_reports_unknown_source():
    result = _used({"query": "자전거", "source": "ebay", "sold": True})
    assert result["success"] is False and "알 수 없는 source" in result["error"]


# ── 글의 신원과 끊김 (docs/IBL_RESALE_NOUNS_DESIGN_2026_12_22.md) ──

def test_bunjang_rows_carry_listing_identity_and_status(monkeypatch):
    mod, _ = source(monkeypatch, [response([product(7), product(8, status="SOLD_OUT"), product(9, status="NEW_STATE")])])
    rows = mod.search_bunjang("RAM", limit=10)["items"]
    assert [(r["listing_id"], r["status"], r["currency"]) for r in rows] == [
        ("번개장터:7", "판매중", "KRW"), ("번개장터:8", "판매완료", "KRW"), ("번개장터:9", None, "KRW")]


def test_filled_limit_says_whether_more_remains(monkeypatch):
    mod, _ = source(monkeypatch, [response([product(1), product(2)], None)])
    assert "truncated" not in mod.search_bunjang("RAM", limit=2)      # 원천의 마지막 행에서 멈췄다
    mod, _ = source(monkeypatch, [response([product(1), product(2), product(3)], None)])
    assert mod.search_bunjang("RAM", limit=2)["truncated"] is True
    mod, _ = source(monkeypatch, [response([product(1), product(2)], "next")])
    assert mod.search_bunjang("RAM", limit=2)["truncations"][0]["scope"] == "selection"


def test_search_without_a_limit_is_a_selection_not_a_failure(monkeypatch):
    """개수를 적지 않은 검색은 기본 개수를 준다. 원천 절단으로 신고하면 판본 2 가 PARTIAL_SOURCE 로 거절한다."""
    from types import SimpleNamespace
    handler, rows = module("handler"), json.dumps(response([product(i) for i in range(1, 41)], "next"))
    monkeypatch.setattr("requests.Session.request", lambda *a, **k: SimpleNamespace(
        text=rows, encoding="utf-8", status_code=200, content=rows.encode(), json=lambda: json.loads(rows), headers={}))
    result = json.loads(handler.execute({"query": "RAM"}, SimpleNamespace(tool_name="used_search")))
    assert len(result["items"]) == 15 and [t["scope"] for t in result["truncations"]] == ["selection"], result


def _joongna(monkeypatch, count):
    mod = module("tool_used")
    page = "".join(f'{{"seq":{235000000 + i},"title":"펜 {i}","price":1000}}' + " " * 800 for i in range(count))
    monkeypatch.setattr(mod, "_get", lambda url, params=None: (page, 200))
    return mod


def test_joongna_counts_what_it_left_out(monkeypatch):
    whole = _joongna(monkeypatch, 3).search_joongna("펜", limit=5)
    assert [r["listing_id"] for r in whole["items"]] == ["중고나라:235000000", "중고나라:235000001", "중고나라:235000002"]
    assert "truncated" not in whole
    assert _joongna(monkeypatch, 3).search_joongna("펜", limit=2)["truncated"] is True
    full = _joongna(monkeypatch, 50).search_joongna("펜", limit=60)
    assert len(full["items"]) == 50 and (full["truncations"][0]["scope"], full["truncations"][0]["reason"]) == ("source", "first_page_only")   # 다음 화면은 읽지 않았다


def _danggeun(monkeypatch, href):
    mod = module("tool_used")
    monkeypatch.setattr(mod, "_resolve_danggeun_region", lambda region: (1, "서울 역삼동"))
    monkeypatch.setattr(mod, "_danggeun_loader", lambda query, rid: ({"buySellArticles": [
        {"title": "펜", "price": "1000", "status": "Ongoing", "href": href}]}, None))
    return mod.search_danggeun("펜", limit=5, region="역삼동")["items"][0]["listing_id"]


def test_danggeun_identity_survives_a_title_edit(monkeypatch):
    a = _danggeun(monkeypatch, "/kr/buy-sell/%EB%A7%8C%EB%85%84%ED%95%84-146-do2uc9z4pwut/")
    b = _danggeun(monkeypatch, "/kr/buy-sell/%EA%B8%89%EC%B2%98-do2uc9z4pwut/?in=x")
    assert a == b == "당근:do2uc9z4pwut"
    assert _danggeun(monkeypatch, "") is None and _danggeun(monkeypatch, "/kr/other/1") is None
