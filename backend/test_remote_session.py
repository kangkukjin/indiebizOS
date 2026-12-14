"""원격 HTTP 세션 계약을 WS 접속·후속 요청에도 적용한다. 모델 호출 없음."""
import boot_paths  # noqa: F401
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect


@pytest.fixture
def client(monkeypatch, launcher_auth):
    import api_launcher_web as auth
    import api_websocket as ws
    from websocket_manager import WebSocketManager
    manager = WebSocketManager()
    monkeypatch.setattr(ws, "manager", manager)
    monkeypatch.setattr(ws.streams, "manager", manager)
    monkeypatch.setattr(ws.runs, "registry", ws.runs.ChatRuns())
    app = FastAPI()
    app.include_router(ws.router)
    app.include_router(auth.router)
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize("path", ["/ws/chat/probe", "/ws/launcher"])
def test_remote_websocket_rejects_missing_session(client, path):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("wss://remote.invalid" + path):
            pytest.fail("미인증 접속이 수락됐다")
    assert exc.value.code == 1008


@pytest.mark.parametrize("via_cookie", [True, False])
def test_remote_session_allows_ping_and_revocation_blocks_next_request(
        client, monkeypatch, launcher_token, via_cookie):
    headers = ({"cookie": "launcher_session=" + launcher_token} if via_cookie
               else {"X-Launcher-Session": launcher_token})
    import api_websocket as ws
    called = []

    async def chat(*args):
        called.append(args)

    monkeypatch.setattr(ws.streams, "handle_chat_message", chat)
    with client.websocket_connect("wss://remote.invalid/ws/chat/probe", headers=headers) as sock:
        sock.send_json({"type": "ping"})
        assert sock.receive_json() == {"type": "pong"}
        assert client.post("/launcher/auth/logout", headers=headers).status_code == 200
        sock.send_json({"type": "chat", "message": "must not execute"})
        with pytest.raises(WebSocketDisconnect) as exc:
            sock.receive_json()
        assert exc.value.code == 1008
    assert called == []
    assert not ws.manager.is_connected("probe")


def test_local_desktop_still_connects_without_session(client):
    with client.websocket_connect("ws://localhost:8765/ws/chat/probe") as sock:
        sock.send_json({"type": "ping"})
        assert sock.receive_json() == {"type": "pong"}


def test_proxy_rewritten_local_host_requires_session(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("ws://localhost:8765/ws/chat/probe",
                                      headers={"x-forwarded-proto": "https"}):
            pytest.fail("프록시 신호를 로컬로 오인했다")


@pytest.mark.parametrize("failing", ["is_external_request", "verify_session"])
def test_auth_failure_is_closed(client, monkeypatch, failing):
    import api_launcher_web as auth

    def fail(*args):
        raise RuntimeError("auth unavailable")

    monkeypatch.setattr(auth, failing, fail)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("wss://remote.invalid/ws/chat/probe",
                                      headers={"cookie": "launcher_session=valid-session"}):
            pytest.fail("판정 실패를 통과로 처리했다")


@pytest.fixture
def web_client(monkeypatch, tmp_path, launcher_auth):
    import api_launcher_web as auth
    import launcher_react
    from fastapi.responses import JSONResponse
    root = tmp_path / "dist"
    root.mkdir()
    (root / "assets").mkdir()
    (root / "assets/app.js").write_text("/* test bundle */")
    (root / "assets/app.css").write_text("body {}")
    (root / "index.html").write_text('<html lang="ko"><head><meta name="indiebiz-remote-shell" content="1" />'
                                    '<script type="module" src="./assets/app.js"></script></head><body><div id="root"></div></body></html>')
    monkeypatch.setattr(launcher_react, "bundle_root", lambda: root)
    app = FastAPI()

    @app.middleware("http")
    async def guard(request, next_call):
        if auth.is_external_request(request) and not (
                auth.is_public_remote_path(request.method, request.url.path) or auth.verify_session(request)):
            return JSONResponse({"detail": "login required"}, status_code=401)
        return await next_call(request)

    app.include_router(auth.router)

    @app.get("/projects")
    def projects():
        return {"test": True}

    with TestClient(app, base_url="https://remote.invalid") as test_client:
        yield test_client, root


def test_shared_stream_tool_event_preserves_failure_and_call_identity():
    from chat_streams import tool_event_payload
    result = tool_event_payload({"type": "tool_result", "id": "parallel-call-a", "name": "execute_ibl",
                                 "result": {"error": "failed", "result_ref": "retained"},
                                 "is_error": True, "images": ["not duplicated"]}, "agent")
    assert result == {"type": "tool_result", "agent": "agent", "id": "parallel-call-a", "name": "execute_ibl",
                      "result": {"error": "failed", "result_ref": "retained"}, "is_error": True}
    assert tool_event_payload({"type": "tool_start", "id": "b", "input": {"code": "test"}}, "agent") == {
        "type": "tool_start", "agent": "agent", "name": "unknown", "id": "b", "input": {"code": "test"}}


def test_classic_launcher_with_desktop_bundle_keeps_session_cookie_flow(web_client):
    client, _ = web_client
    shell = client.get("/launcher/app")
    assert shell.status_code == 200
    assert 'id="apBrowse"' in shell.text
    for mode in ("autopilot", "manual", "app", "warehouse"):
        assert f'id="t-{mode}"' in shell.text
    assert 'data-indiebiz-surface="remote"' not in shell.text
    assert '<base href="/launcher/ui/">' not in shell.text
    assert 'href="/launcher/lite"' not in shell.text
    assert shell.headers["cache-control"] == "no-store"
    tool = client.get("/launcher/ui/")
    assert tool.status_code == 200
    assert 'data-indiebiz-surface="remote"' in tool.text
    assert '<base href="/launcher/ui/">' in tool.text
    assert tool.headers["cache-control"] == "no-store"
    assert client.get("/launcher/ui/assets/app.js").status_code == 200
    assert client.get("/launcher/ui/assets/app.css").headers["content-type"].startswith("text/css")
    assert client.get("/launcher/auth/session").json() == {"external": True, "authenticated": False}
    assert client.get("/projects").status_code == 401
    assert client.post("/launcher/auth/login", json={"password": "wrong"}).status_code == 401
    login = client.post("/launcher/auth/login", json={"password": "test-password"})
    assert login.status_code == 200
    assert "HttpOnly" in login.headers["set-cookie"] and "Secure" in login.headers["set-cookie"]
    assert client.get("/launcher/auth/session").json()["authenticated"] is True
    assert client.get("/projects").status_code == 200
    assert client.post("/launcher/auth/logout").status_code == 200
    assert client.get("/projects").status_code == 401


def test_bundle_asset_boundary_and_no_private_formats(web_client, tmp_path):
    client, root = web_client
    outside = tmp_path / "private.js"
    outside.write_text("private")
    (root / "assets/escape.js").symlink_to(outside)
    (root / "assets/private.json").write_text("{}")
    (root / "assets/app.js.map").write_text("{}")
    for path in ["assets/escape.js", "assets/private.json", "assets/app.js.map", "index.html", "%2e%2e/private.js"]:
        assert client.get("/launcher/ui/" + path).status_code == 404
    assert client.post("/launcher/ui/assets/app.js").status_code == 401
    assert client.get("/launcher/ui/missing.js").status_code == 404


def test_missing_old_or_partial_bundle_retains_legacy_and_portal_helper(web_client, monkeypatch):
    import api_launcher_web as auth
    import launcher_react
    client, root = web_client
    monkeypatch.setattr(auth, "_launcher_surface_html", lambda: "legacy-shared-phone-portal")
    assert auth.get_launcher_webapp_html() == "legacy-shared-phone-portal"
    assert client.get("/launcher/app").text == "legacy-shared-phone-portal"
    (root / "assets/app.js").unlink()
    assert client.get("/launcher/ui/").status_code == 503
    assert client.get("/launcher/app").text == "legacy-shared-phone-portal"
    (root / "index.html").write_text("old desktop bundle")
    assert client.get("/launcher/ui/").status_code == 503
    assert client.get("/launcher/app").text == "legacy-shared-phone-portal"
    monkeypatch.setattr(launcher_react, "bundle_root", lambda: None)
    assert client.get("/launcher/ui/").status_code == 503
    assert client.get("/launcher/app").text == "legacy-shared-phone-portal"
    assert client.get("/launcher/lite").status_code == 200


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))


def test_old_socket_cannot_control_or_remove_same_id_reconnection(client, monkeypatch):
    import api_websocket as ws
    cancelled = []
    monkeypatch.setattr(ws.runs.registry, 'cancel', lambda *a: cancelled.append(a))
    with client.websocket_connect('ws://localhost:8765/ws/chat/replaced') as old:
        with client.websocket_connect('ws://localhost:8765/ws/chat/replaced') as new:
            old.send_json({'type': 'cancel'})
            with pytest.raises(WebSocketDisconnect) as exc:
                old.receive_json()
            assert exc.value.code == 1000
            new.send_json({'type': 'ping'})
            assert new.receive_json() == {'type': 'pong'}
    assert cancelled == []


@pytest.mark.parametrize('path', ['/launcher/app', '/launcher/lite', '/launcher/ui/'])
def test_http_launcher_upgrades_before_login_but_local_and_https_stay(web_client, path):
    client, _ = web_client
    response = client.get('http://remote.invalid' + path + '?view=apps', follow_redirects=False)
    assert response.status_code == 307
    assert response.headers['location'] == 'https://remote.invalid' + path + '?view=apps'
    assert client.get('http://localhost:8765' + path).status_code == 200
    assert client.get('http://192.168.1.2:8765' + path).status_code == 200
    # TLS 종단은 터널이 담당: 오리진 HTTP를 다시 리다이렉트하면 무한 루프다.
    assert client.get('http://remote.invalid' + path,
                      headers={'x-forwarded-proto': 'https'}, follow_redirects=False).status_code == 200


def test_same_cookie_survives_new_process_but_logout_does_not(web_client, tmp_path):
    """새 프로세스에서 임시 사용자 데이터만으로 같은 쿠키를 확인한다."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    client, _ = web_client
    login = client.post("/launcher/auth/login", json={"password": "test-password"})
    token = login.json()["session_id"]
    assert "Max-Age=604800" in login.headers["set-cookie"]
    assert token.encode() not in (tmp_path / "data" / "tokens" / "launcher_sessions.db").read_bytes()
    script = """
import sys
import boot_paths
from fastapi import Request
import api_launcher_web as auth
cookie = b'launcher_session=' + sys.stdin.buffer.read()
req = Request({'type': 'http', 'headers': [(b'cookie', cookie)]})
print(auth.verify_session(req))
"""

    def fresh_process():
        run = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).parent,
                             env={**os.environ, "INDIEBIZ_BASE_PATH": str(tmp_path)},
                             input=token, text=True, capture_output=True, timeout=20, check=True)
        return run.stdout.strip().splitlines()[-1]

    assert fresh_process() == "True"
    assert client.post("/launcher/auth/logout").status_code == 200
    assert fresh_process() == "False"


def test_seven_days_is_absolute_for_cookie_and_header(web_client, monkeypatch):
    import launcher_sessions
    client, _ = web_client
    now = 2_000_000_000
    monkeypatch.setattr(launcher_sessions, "time", lambda: now)
    token = client.post("/launcher/auth/login", json={"password": "test-password"}).json()["session_id"]
    now += 604799
    assert client.get("/projects").status_code == 200
    now += 1
    assert client.get("/projects").status_code == 401
    assert not client.get("/launcher/auth/session").json()["authenticated"]
    client.cookies.clear()
    assert client.get("/projects", headers={"X-Launcher-Session": token}).status_code == 401


@pytest.mark.parametrize("change", [{"enabled": False}, {"enabled": True, "password": "new-password"}])
def test_settings_revoke_existing_sessions_even_if_restored(web_client, change):
    client, _ = web_client
    client.post("/launcher/auth/login", json={"password": "test-password"}).raise_for_status()
    assert client.post("/launcher/config", json={"enabled": True}).is_success
    assert client.get("/projects").status_code == 200
    assert client.post("/launcher/config", json=change).is_success
    assert client.get("/projects").status_code == 401
    assert client.post("http://localhost/launcher/config",
                       json={"enabled": True, "password": "test-password"}).is_success
    assert client.get("/projects").status_code == 401
    client.post("/launcher/auth/login", json={"password": "test-password"}).raise_for_status()
    assert client.get("/projects").status_code == 200


def test_header_logout_only_revokes_its_device(web_client, launcher_token):
    client, _ = web_client
    other = client.post("/launcher/auth/login", json={"password": "test-password"}).json()["session_id"]
    client.cookies.clear()
    headers = {"X-Launcher-Session": launcher_token}
    assert client.get("/projects", headers=headers).is_success
    assert client.post("/launcher/auth/logout", headers=headers).is_success
    assert client.get("/projects", headers=headers).status_code == 401
    assert client.get("/projects", headers={"X-Launcher-Session": other}).is_success


def test_broken_session_store_denies_access(web_client, launcher_token, tmp_path):
    client, _ = web_client
    (tmp_path / "data" / "tokens" / "launcher_sessions.db").write_bytes(b"broken")
    assert client.get("/projects", headers={"X-Launcher-Session": launcher_token}).status_code == 401
