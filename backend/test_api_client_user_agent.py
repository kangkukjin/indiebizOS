"""공용 API 클라이언트는 정직한 자기 이름으로 부른다 — 'python-requests' 를 Kaggle·KOPIS 가 거절(2026-12-09)."""
import boot_paths  # noqa: F401
from common import api_client


def test_api_call_names_itself_and_keeps_the_service_auth_header(monkeypatch):
    seen = {}
    monkeypatch.setattr(api_client, "_do_request", lambda **kw: seen.update(kw) or {"ok": True})
    monkeypatch.setattr(api_client, "get_api_headers", lambda service: {"Authorization": "Bearer t"})
    monkeypatch.setattr(api_client, "check_api_key", lambda service: (True, None), raising=False)
    api_client.api_call("kaggle", "/competitions/list", extra_headers={"X-Extra": "1"})
    assert seen["headers"]["User-Agent"] == api_client.CLIENT_USER_AGENT
    assert seen["headers"]["Authorization"] == "Bearer t" and seen["headers"]["X-Extra"] == "1"
