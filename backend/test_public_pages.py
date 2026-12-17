"""공개 면 — 등록부·관문·경로 (공개 페이지 범용 경로 1단계).

설계: docs/PUBLIC_PAGE_GENERAL_PATH_DESIGN_2026_12_17.md §3. 면의 재료는 실제 장부형 앱 틀
(data/instruments/templates/ledger.yaml)과 기본 설치 관용구다. 등록부는 tmp_path 로 돌린다.
"""
import json
import os
import shutil
import sys
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: F401,E402

import api_public_page  # noqa: E402
import face_gate  # noqa: E402
import public_pages  # noqa: E402
import surface_reach  # noqa: E402

LEDGER = "outputs/_public_page_test/rows.json"
ABS = os.path.normcase(os.path.realpath(ROOT / LEDGER))
SECRET = {"X-Showcase-Secret": "fixture-secret"}
HUMAN = {"Origin": "http://localhost:8765", "Sec-Fetch-Mode": "cors"}


def _ledger_app():
    text = (ROOT / "data/instruments/templates/ledger.yaml").read_text(encoding="utf-8")
    text = text.replace("__APP_ID__", "guestbook").replace("__APP_NAME__", "방명록").replace("__LEDGER_PATH__", LEDGER)
    app = yaml.safe_load(text)
    return {"id": app["instrument"], "name": app["name"], "icon": app.get("icon", ""), "edition": 2,
            "modes": app["modes"], "principal": {"kind": "owner"}}


WEATHER = {"id": "weather", "name": "날씨", "icon": "🌤️", "edition": 2,
           "action": "[sense:weather]{city: $city, days: 7}", "inputs": [{"key": "city"}], "view": []}
RISKY = {"id": "risky", "name": "위험", "edition": 2, "modes": [
    {"name": "아무 장부", "action": '[self:ledger]{op:"select", path:$path, target:"rows"}'},
    {"name": "AI", "action": '[self:ask]{prompt:$q}'}]}


@pytest.fixture
def pages(tmp_path, monkeypatch, installed_functions):
    apps = [_ledger_app(), dict(WEATHER), RISKY]
    monkeypatch.setattr(public_pages, "_data", lambda: tmp_path)
    monkeypatch.setattr(public_pages, "_instruments", lambda: apps)
    monkeypatch.setattr(public_pages, "_LAST_WRITE", {})
    monkeypatch.setattr(face_gate, "_read_env", lambda name: "fixture-secret")
    yield apps
    shutil.rmtree(ROOT / "outputs/_public_page_test", ignore_errors=True)


@pytest.fixture
def client(pages):
    app = FastAPI()
    app.include_router(api_public_page.router)
    with TestClient(app, base_url="http://localhost:8765") as c:      # 로컬 주소 — 주인 화면의 사람 판정이 로컬 출처를 본다
        yield c


def _sentence(app, mark):
    """앱 선언의 문장 가운데 mark 가 든 것 하나(모드 하나에 문장이 여럿일 수 있다 — 폼의 빈 레코드·제출·행 버튼)."""
    return next(t for t in surface_reach.templates_of(app) if mark in t)


def test_preview_shows_what_opening_gives_away(pages):
    seen = public_pages.preview("guestbook", ["목록", "새 항목"])
    assert seen["ok"], seen
    assert ["file", ABS] in seen["grant"]["write"] and ["file", ABS] in seen["grant"]["read"]
    assert all(r[0] in ("file", "clock") for r in seen["grant"]["read"] + seen["grant"]["write"])
    assert any("원장행지우기" in s["text"] for s in seen["sentences"])      # 목록의 행 버튼도 방문자가 부를 수 있는 문장이다

    outside = public_pages.preview("weather", ["날씨"])
    assert outside["ok"] and outside["grant"] == {"read": [], "write": []}   # 열린 노드만 — 열어 줄 내 자원이 없다


def test_sentences_that_cannot_be_pinned_stay_closed(pages):
    for mode, word in (("아무 장부", "글자로 정해지지"), ("AI", "AI")):
        seen = public_pages.preview("risky", [mode])
        assert not seen["ok"] and word in seen["sentences"][0]["why"], seen
        with pytest.raises(public_pages.Denied):
            public_pages.open_page("risky", [mode])
    assert not public_pages.preview("guestbook", ["없는 모드"])["ok"]
    assert public_pages.load()["pages"] == []


def test_gate_allows_only_the_opened_modes_and_the_granted_resources(pages):
    page = public_pages.open_page("guestbook", ["새 항목"])
    add = _sentence(pages[0], "원장행더하기")
    public_pages.authorize(page["slug"], add, {"name": "손님", "notes": ""}, ["name", "notes"], "1.1.1.1")
    for code, inputs in ((_sentence(pages[0], "$찾"), {"q": ""}),          # 열지 않은 모드
                         (add.replace(LEDGER, "outputs/other/rows.json"), {}),   # 원문이 아니다
                         ('[self:time]{}', {})):
        with pytest.raises(public_pages.Denied) as denied:
            public_pages.authorize(page["slug"], code, inputs, list(inputs), "1.1.1.1")
        assert denied.value.status == 403
    with pytest.raises(public_pages.Denied) as missing:
        public_pages.authorize("nope", add, {}, [], "1.1.1.1")
    assert missing.value.status == 404

    # 승인 뒤에 문장이 닿는 자원이 달라지면(관용구 본문 변경과 같은 상황) 그 요청은 승인 밖이다.
    state = public_pages.load()
    state["pages"][0]["grant"] = {"read": [["clock", "*"]], "write": []}
    public_pages._write(public_pages._registry_path(), state)
    with pytest.raises(public_pages.Denied) as outside:
        public_pages.authorize(page["slug"], add, {"name": "손님"}, ["name"], "1.1.1.1")
    assert outside.value.status == 403


def test_changed_app_sentences_close_the_page_until_reopened(pages):
    page = public_pages.open_page("guestbook", ["새 항목"])
    add = _sentence(pages[0], "원장행더하기")
    index = next(i for i, m in enumerate(pages[0]["modes"]) if m["name"] == "새 항목")
    pages[0]["modes"][index] = json.loads(json.dumps(pages[0]["modes"][index], ensure_ascii=False)
                                          .replace(LEDGER, "outputs/_public_page_test/elsewhere.json"))
    assert public_pages.page_manifest(public_pages.page_by_slug(page["slug"])) is None
    with pytest.raises(public_pages.Denied) as stale:
        public_pages.authorize(page["slug"], add, {"name": "손님"}, ["name"], "1.1.1.1")
    assert stale.value.status == 409
    with pytest.raises(public_pages.Denied) as moved:                    # 미리보기 뒤에 바뀐 것도 열지 않는다
        public_pages.open_page("weather", ["날씨"], digest="0" * 64)
    assert moved.value.status == 409


def test_daily_limits_count_per_visitor_and_per_page(pages):
    page = public_pages.open_page("weather", ["날씨"], guest_daily=2, global_daily=3)
    code = WEATHER["action"]
    for _ in range(2):
        public_pages.authorize(page["slug"], code, {"city": "서울"}, ["city"], "1.1.1.1")
    with pytest.raises(public_pages.Denied) as guest:
        public_pages.authorize(page["slug"], code, {"city": "서울"}, ["city"], "1.1.1.1")
    public_pages.authorize(page["slug"], code, {"city": "서울"}, ["city"], "2.2.2.2")
    with pytest.raises(public_pages.Denied) as everyone:
        public_pages.authorize(page["slug"], code, {"city": "서울"}, ["city"], "3.3.3.3")
    assert guest.value.status == everyone.value.status == 429
    assert public_pages.usage_today(page["slug"]) == 3


def test_page_route_serves_only_the_opened_modes(client, pages):
    page = public_pages.open_page("guestbook", ["목록"], title="우리 방명록")
    slug = page["slug"]
    assert client.get(f"/pub/page/{slug}").status_code == 403                  # 시크릿 없이는 닿지 않는다
    assert client.get("/pub/page/nope", headers=SECRET).status_code == 404
    html = client.get(f"/pub/page/{slug}", headers=SECRET).text
    assert "window.__PORTAL=" in html and f"/p/{slug}/run" in html and "우리 방명록" in html
    assert "<title>우리 방명록</title>" in html and "Launcher" not in html
    assert "원장행더하기" not in html and '"principal"' not in html          # 열지 않은 모드·주체 표식은 나가지 않는다
    assert client.post(f"/pub/run/{slug}", json={"code": "x"}).status_code == 403


def test_visitor_request_runs_through_the_gate_as_anonymous(client, pages):
    slug = public_pages.open_page("guestbook", ["목록", "새 항목"])["slug"]
    add, listing = _sentence(pages[0], "원장행더하기"), _sentence(pages[0], "$찾")

    def run(code, inputs):
        return client.post(f"/pub/run/{slug}", headers={**SECRET, "X-Client-Ip": "9.9.9.9"},
                           json={"code": code, "inputs": inputs, "declared_inputs": list(inputs), "edition": 2})

    denied = run('[self:ledger]{op:"select", path:"data/public_pages.json", target:"pages"}', {})
    assert denied.status_code == 403 and "선언되지" in denied.json()["error"]

    added = run(add, {"name": "지나가던 손님", "notes": "안녕하세요"})
    assert added.status_code == 200 and added.json().get("success"), added.text
    listed = run(listing, {"q": ""})
    assert listed.status_code == 200 and listed.json().get("success"), listed.text
    assert "지나가던 손님" in listed.text
    assert (ROOT / LEDGER).exists()

    lines = public_pages._audit_path().read_text(encoding="utf-8").splitlines()
    assert sum('"guest:9.9.9.9"' in line for line in lines) == 2 and any('"deny:9.9.9.9"' in line for line in lines)


def test_only_a_person_at_the_screen_opens_or_closes(client, pages):
    body = {"app": "weather", "modes": ["날씨"]}
    assert client.post("/pub/admin/preview", json=body).json()["ok"]
    assert client.post("/pub/admin/open", json=body).status_code == 403        # 무인 HTTP(출처 없음)는 열지 못한다
    opened = client.post("/pub/admin/open", json=body, headers=HUMAN)
    assert opened.status_code == 200, opened.text
    slug = opened.json()["page"]["slug"]
    state = client.get("/pub/admin/state").json()
    assert [p["slug"] for p in state["pages"]] == [slug] and state["pages"][0]["url"].endswith(f"/p/{slug}/")
    assert {c["app"] for c in state["candidates"]} == {"guestbook", "weather", "risky"}
    assert client.post("/pub/admin/close", json={"slug": slug}).status_code == 403
    assert client.post("/pub/admin/close", json={"slug": slug}, headers=HUMAN).json() == {"closed": True}
    assert client.get(f"/pub/page/{slug}", headers=SECRET).status_code == 404


def test_public_address_map_and_remote_gate():
    import public_face
    from api_launcher_web import is_public_remote_path
    assert public_face._map("GET", "p/abc123", {}, "") == {"redirect": "/p/abc123/"}
    assert public_face._map("GET", "p/abc123/", {}, "")["target"] == "/pub/page/abc123"
    assert public_face._map("POST", "p/abc123/run", {}, "")["target"] == "/pub/run/abc123"
    assert public_face._map("GET", "p/abc123/run", {}, "") == {"status": 404}
    assert public_face._map("GET", "p/abc123/admin", {}, "") == {"status": 404}
    assert is_public_remote_path("GET", "/pub/page/abc123") and is_public_remote_path("POST", "/pub/run/abc123")
    for method, path in (("GET", "/pub/admin"), ("GET", "/pub/admin/state"), ("POST", "/pub/admin/open"),
                         ("POST", "/pub/admin/close"), ("POST", "/pub/page/abc123"), ("GET", "/pub/run/abc123")):
        assert not is_public_remote_path(method, path), (method, path)


def _book(pages, **settings):
    text = (ROOT / "data/instruments/templates/guestbook.yaml").read_text()
    inst = yaml.safe_load(text.replace("__LEDGER_PATH__", LEDGER).replace("__APP_NAME__", "방명록"))
    pages.append({**inst, "id": "visitors"})
    seen = public_pages.preview("visitors", ["글 목록", "글쓰기"], images=settings.get("images", False))
    assert seen["ok"], seen
    assert len(seen["sentences"]) == 3
    page = public_pages.open_page("visitors", seen["modes"], digest=seen["digest"], **settings)
    return page["slug"], _sentence(inst, "원장행더하기"), _sentence(inst, "select")


def _run(client, slug, code, **inputs):
    return client.post(f"/pub/run/{slug}", headers=SECRET, json={
        "code": code, "inputs": inputs, "declared_inputs": list(inputs)})


def test_review_reopen_and_preserve_settings(client, pages):
    slug, add, listing = _book(pages, guest_daily=7, images=True)
    assert _run(client, slug, listing).json()["success"]
    original = public_pages.page_by_slug(slug)
    pages[-1]["modes"][1]["view"][0]["action"] = add.replace(LEDGER, "outputs/_public_page_test/new.json")
    assert public_pages.open_count() == 0
    assert client.get(f"/pub/page/{slug}", headers=SECRET).status_code == 409
    assert client.post(f"/pub/blob/{slug}", headers=SECRET).status_code == 409
    d = client.post("/pub/admin/review", json={"slug": slug}).json()
    assert add in d["changes"]["removed"]
    assert "new.json" in d["changes"]["added"][0]
    assert d["changes"]["new_resources"]["write"][0][1].endswith("new.json")
    url = "/pub/admin/reopen"
    body = dict(slug=slug, digest=d["digest"])
    assert client.post(url, json=body).status_code == 403
    assert client.post(url, json=dict(slug=slug, digest=original["digest"]), headers=HUMAN).status_code == 409
    response = client.post(url, json=body, headers=HUMAN).json()
    assert response["changes"] == d["changes"]
    assert "salt" not in response["page"]
    updated = public_pages.page_by_slug(slug)
    for key in ("slug", "title", "opened_at", "guest_daily", "images", "salt"):
        assert updated[key] == original[key]
    assert updated["reopened_at"] and public_pages.usage_today(slug) == 1
    assert client.get(f"/pub/page/{slug}", headers=SECRET).status_code == 200
    assert public_pages.open_count() == 1
    pages[-1]["modes"].pop()
    assert client.get("/pub/admin/state").json()["pages"][0]["missing"]
    assert client.post(url, json=body, headers=HUMAN).status_code == 409


def test_guestbook_actual_projection_mark_and_block(client, pages):
    slug, add, listing = _book(pages, write_interval_sec=0)
    inputs = dict(name="방문자", notes="인사", photo="", principal={"kind": "owner", "mark": "fake"})
    result = _run(client, slug, add, **inputs).json()
    assert result["success"] and "_by" not in json.dumps(result), result
    rows = json.loads((ROOT / LEDGER).read_text())["rows"]
    mark = rows[0]["_by"]
    assert len(mark) == 12 and "testclient" not in str(rows)
    assert "testclient" not in public_pages._usage_path().read_text()
    data = _run(client, slug, listing)
    assert mark not in data.text and "_by" not in data.text and "인사" in data.text
    assert "recordings" not in data.json()
    other = public_pages.open_page("visitors", ["글쓰기"])
    values = dict(inputs)
    public_pages.authorize(other["slug"], add, values, list(values), "testclient")
    assert values["principal"]["mark"] != mark
    body = {"slug": slug, "mark": mark}
    assert client.post("/pub/admin/block", json=body).status_code == 403
    assert client.post("/pub/admin/block", json=body, headers=HUMAN).status_code == 200
    assert _run(client, slug, add, **inputs).status_code == 429
    assert _run(client, slug, listing).status_code == 200
    assert client.post("/pub/admin/block", json=dict(body, block=False), headers=HUMAN).status_code == 200
    assert _run(client, slug, add, **inputs).json()["success"]
    assert json.loads((ROOT / LEDGER).read_text())["rows"][-1]["_by"] == mark


def test_write_limits_across_restart_and_day_boundary(client, pages, monkeypatch):
    slug, add, listing = _book(pages)
    day = ["2026-12-17"]
    monkeypatch.setattr(public_pages, "_today", lambda: day[0])
    def check(code):
        public_pages.authorize(slug, code, {}, [], "192.0.2.10")

    body = dict(slug=slug, guest_write_daily=2)
    assert client.post("/pub/admin/limits", json=body).status_code == 403
    assert client.post("/pub/admin/limits", json=body, headers=HUMAN).status_code == 200
    check(add)
    check(listing)
    with pytest.raises(public_pages.Denied, match="조금 뒤"):
        check(add)
    for key in public_pages._LAST_WRITE:
        public_pages._LAST_WRITE[key] -= 8
    check(add)
    public_pages._LAST_WRITE.clear()
    with pytest.raises(public_pages.Denied, match="쓰기 한도"):
        check(add)
    day[0] = "2026-12-18"
    check(add)
    assert json.loads(public_pages._usage_path().read_text())[slug]["2026-12-17"] == 3
    day[0] = "2026-12-31"
    check(listing)
    assert "2026-12-17" not in json.loads(public_pages._usage_path().read_text())[slug]


def _photo():
    import io
    from PIL import Image
    out = io.BytesIO()
    exif = Image.Exif()
    exif[270] = "private"
    exif[34853] = {1: "N", 2: (37, 30, 0)}
    Image.new("RGB", (2000, 500), "#a52826").save(out, "JPEG", exif=exif)
    assert Image.open(out).getexif().get_ifd(34853)
    return out.getvalue()


def test_public_photo_and_expired_only_when_unreferenced(client, pages):
    import io
    from PIL import Image
    slug, add, _ = _book(pages, images=True, write_interval_sec=0)
    url = f"/pub/blob/{slug}"
    photo = _photo()
    other = public_pages.open_page("weather", ["날씨"])["slug"]
    assert client.post(f"/pub/blob/{other}", headers=SECRET, content=photo).status_code == 404
    assert client.post(url, content=photo).status_code == 403
    assert client.post(url, headers=SECRET, content=b"RIFF invalid").status_code == 400
    assert client.post(url, headers={**SECRET, "Content-Length": str(21*1024**2)}, content=b"x").status_code == 413

    def upload():
        return client.post(url, headers=SECRET, content=photo).json()["path"]

    assert _run(client, slug, add, name="가", notes="나", photo="f"*32).status_code == 400
    pid = upload()
    path = public_pages.blob_path(slug, pid)
    data = client.get(f"{url}/{pid}", headers=SECRET)
    assert data.content == client.get(f"/pub/admin/blob/{slug}/{pid}").content
    im = Image.open(io.BytesIO(data.content))
    assert im.format == "JPEG" and im.size == (1600, 400) and not im.getexif()
    assert _run(client, slug, add, name="가", notes="나", photo=pid).json()["success"]
    os.utime(path, (1, 1))
    fresh = upload()
    assert path.exists()
    (ROOT / LEDGER).write_text('{"rows":[]}')
    upload()
    assert not path.exists() and public_pages.blob_path(slug, fresh).is_file()
    public_pages.close_page(slug)
    assert client.get(f"{url}/{fresh}", headers=SECRET).status_code == 404


def test_shell_blob_routes_and_cache(client, pages):
    import hashlib
    import re
    from api_launcher_web import is_public_remote_path
    import public_face
    slug, _, _ = _book(pages, images=True)
    html = client.get(f"/pub/page/{slug}", headers=SECRET)
    assert len(html.content) < 10000 and html.headers["cache-control"] == "no-store"
    assert f"/p/{slug}/blob" in html.text
    name = re.search(r'/p/_shell/([a-f0-9]+\.js)', html.text)[1]
    url = "/pub/shell/" + name
    assert client.get(url).status_code == 403
    asset = client.get(url, headers=SECRET)
    assert hashlib.sha256(asset.content).hexdigest() + ".js" == name
    assert "immutable" in asset.headers["cache-control"]
    assert "function renderPrim" in asset.text and "function fgSearch" not in asset.text
    assert client.get("/pub/shell/wrong.js", headers=SECRET).status_code == 404
    pid = "b" * 32
    for method, path, target in (("GET", "p/_shell/" + name, url),
                                 ("POST", f"p/{slug}/blob", f"/pub/blob/{slug}"),
                                 ("GET", f"p/{slug}/blob/{pid}", f"/pub/blob/{slug}/{pid}")):
        assert public_face._map(method, path, {}, "")["target"] == target
        assert is_public_remote_path(method, target)
        assert not is_public_remote_path("GET" if method == "POST" else "POST", target)
    assert not is_public_remote_path("GET", f"/pub/admin/blob/{slug}/{pid}")


def test_portal_page_tile_and_close(pages, monkeypatch):
    import portal_base
    core = portal_base._core()
    monkeypatch.setattr(core, "_derive_all_instruments", lambda: [])
    slug, _, _ = _book(pages)
    key = "page:" + slug
    portal = {"display": {key: {"enabled": True, "min_level": 0}}}
    tiles = core.visible_tiles({}, portal, None)
    assert next(t for t in tiles if t["key"] == key)["url"] == f"/p/{slug}/"
    public_pages.close_page(slug)
    assert not any(t["key"] == key for t in core.visible_tiles({}, portal, None))


def test_sibling_images_and_guest_message(tmp_path, monkeypatch):
    import api_bulletin
    import api_family_news as news
    import io
    from PIL import Image

    core = api_bulletin._core()
    for mod, mapping in ((core, {"_DATA": "board", "_LOCK_PATH": "board/lock", "_STATE_PATH": "board/state.json"}),
                         (news, {"_DATA": "news", "_STATE": "news/state.json", "_GUESTBOOK": "news/gb.json",
                                 "_UPLOADS": "news/uploads", "_UPLOADS_META": "news/uploads/uploads.json"})):
        for key, rel in mapping.items():
            monkeypatch.setattr(mod, key, tmp_path / rel)
        monkeypatch.setattr(mod, "_LAST_POST_BY_IP", {})
    news._DATA.mkdir()
    news._STATE.write_text('{"slug":"test"}')
    monkeypatch.setattr(face_gate, "_read_env", lambda name: "fixture-secret")
    app = FastAPI()
    app.include_router(api_bulletin.router)
    app.include_router(news.router)
    photo = _photo()
    with TestClient(app, headers=SECRET) as c:
        board = core.create_board("사진")
        slug = board["slug"]
        assert c.post(f"/bulletin/post/{slug}", data={"name": "나", "body": "글"},
                      files={"image": ("img.jpg", photo)}).json()["ok"]
        post = core.load_posts(board["id"])[0]
        resp = c.get(f'/bulletin/media/{slug}/{post["id"]}')
        assert not Image.open(io.BytesIO(resp.content)).getexif()
        assert "글" in c.get(f"/bulletin/page/{slug}").text
        assert core.delete_post(board["id"], post["id"])
        assert c.post("/family-news/gb/test", json={"name": "나", "msg": "안녕"}).json()["ok"]
        assert c.get("/family-news/gb/test").json()["entries"][0]["msg"] == "안녕"
        assert c.post("/family-news/upload/test?name=me", content=photo).json()["ok"]
        assert next(news._UPLOADS.glob("*.jpg")).read_bytes() == photo


def test_rolling_limit_keeps_recent_rows(client, pages):
    slug, add, listing = _book(pages, write_interval_sec=0)
    old = public_pages.page_by_slug(slug)
    pages[-1]["modes"][1]["view"][0]["action"] = add.replace("max_items:5000", "max_items:1")
    public_pages.reopen(slug, public_pages.review(slug)["digest"])
    assert public_pages.page_by_slug(slug)["digest"] != old["digest"]
    for note in ["first", "second"]:
        result = _run(client, slug, add.replace("max_items:5000", "max_items:1"),
                      name="가", notes=note, photo="")
        assert result.json()["success"], result.text
    rows = _run(client, slug, listing).json()["value"]["items"]
    assert [r["notes"] for r in rows] == ["second"]


def test_owner_ledger_removes_guest_entry_without_public_delete(client, pages):
    import asyncio
    from api_ibl import IBLRequest, execute_ibl_code

    slug, add, listing = _book(pages)
    assert _run(client, slug, add, name="손님", notes="인사", photo="").json()["success"]
    row = json.loads((ROOT / LEDGER).read_text())["rows"][0]
    delete = _sentence(pages[0], "원장행지우기")
    assert _run(client, slug, delete, item=row).status_code == 403
    req = IBLRequest(code=delete, project_id="앱모드", surface="web", edition=2,
                     inputs={"item": row}, declared_inputs=["item"])
    result = asyncio.run(execute_ibl_code(req))
    assert result["success"], result
    assert _run(client, slug, listing).json()["value"]["items"] == []
