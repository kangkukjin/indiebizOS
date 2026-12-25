"""[sense:http]·[sense:sqlite]·[self:body] 의 말없는 유실과 길을 말하지 않는 거절 (2026-12-23 셸→IBL 이식 실험).

임시 sqlite·로컬 서버·임시 git 저장소만 쓴다. 실행: .venv/bin/python -m pytest backend/test_webdb_word_repairs_2026_12_23.py -q
"""
import importlib.util
import os
import sqlite3
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

BACKEND = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BACKEND)
import boot_paths  # noqa: E402,F401
from ibl_v2_adapters import _partial_message  # noqa: E402

_TOOLS = os.path.join(os.path.dirname(BACKEND), "data", "packages", "installed", "tools")


def _load(package, name):
    spec = importlib.util.spec_from_file_location(f"webdb_{name}", os.path.join(_TOOLS, package, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- http
class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = self.path.encode()
        self.send_response(404 if self.path == "/404" else 200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", "a=1; Expires=Wed, 23 Dec 2026 00:00:00 GMT")
        self.send_header("Set-Cookie", "b=2")
        self.send_header("X-Folded", "하나".encode().hex() + "\r\n  둘째줄".encode().decode("latin-1"))
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(body)

    do_HEAD = do_GET


@pytest.fixture
def server():
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


@pytest.mark.parametrize("path", ["/x", "/404"])
def test_repeated_response_headers_are_all_kept(server, path):
    row = _load("web", "tool_http").probe({"url": server + path})["items"][0]
    assert row["headers"]["set-cookie"].split("\n") == ["a=1; Expires=Wed, 23 Dec 2026 00:00:00 GMT", "b=2"]
    assert "\n" not in row["headers"]["x-folded"]           # 접힌 한 줄은 두 값이 아니다
    assert row["content_type"] == "text/plain" and row["content_length"] == len(path)


def test_non_ascii_url_is_encoded_once(server):
    H = _load("web", "tool_http")
    url = server + "/한글 길/%ED%95%9C?질의=가+나&b=%20"
    row = H.probe({"url": url, "op": "body"})["items"][0]
    assert row["url"] == url and row["status"] == 200
    assert row["body_preview"] == "/%ED%95%9C%EA%B8%80%20%EA%B8%B8/%ED%95%9C?%EC%A7%88%EC%9D%98=%EA%B0%80+%EB%82%98&b=%20"
    assert H._ascii_url("http://한글.kr/a") == "http://xn--bj0bj06e.kr/a"
    signed = "https://x.test/a%2Fb?sig=%7E%2B&u=a|b"
    assert H._ascii_url(signed) == signed                   # 보낼 수 있는 주소는 바이트 그대로


# ---------------------------------------------------------------- sqlite
@pytest.fixture
def db(tmp_path):
    path = tmp_path / "t.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE logs (id INTEGER PRIMARY KEY, started_at TEXT)")
    conn.execute("CREATE TABLE other (z TEXT)")
    conn.executemany("INSERT INTO logs (started_at) VALUES (?)", [(str(i),) for i in range(500)])
    conn.commit()
    conn.close()
    return str(path)


def test_outer_sql_limit_is_the_authors_choice(db):
    S = _load("system_essentials", "sqlite_ops")

    def ask(query, **more):
        out = S.op_query({"path": db, "query": query, **more})
        return out["count"], [t["scope"] for t in out.get("truncations", [])]

    assert ask("SELECT id FROM logs LIMIT 300") == (300, ["selection"])
    assert ask("SELECT id FROM logs LIMIT ? OFFSET 10", params=[250]) == (250, ["selection"])
    assert ask("SELECT id FROM logs LIMIT 900") == (500, [])
    # LIMIT 를 적지 않은 조회는 행 전부다(2026-12-24 — 옛 기본 200 은 이것을 모두 거절했다).
    for query in ("SELECT id FROM logs", "SELECT id, 'limit 5' AS t FROM logs", "SELECT id FROM logs -- limit 5"):
        assert ask(query) == (500, []), query
    # 부속 질의의 LIMIT 는 그 안에서 고른 것이라고만 말한다.
    assert ask("SELECT id FROM logs WHERE id IN (SELECT id FROM logs WHERE (id > 0) LIMIT 400)") == (400, ["selection"])


def test_ceiling_refusal_names_a_way_that_works(db, monkeypatch):
    S = _load("system_essentials", "sqlite_ops")
    monkeypatch.setattr(S, "LIMIT_MAX", 300)
    for args in ({"query": "SELECT id FROM logs", "limit": 450}, {"query": "SELECT id FROM logs LIMIT 450"}):
        out = S.op_query({"path": db, **args})
        message = _partial_message(out, out)
        assert out["truncations"][0]["scope"] == "source" and out["count"] == 300
        assert "값을 올리세요" not in message and "OFFSET 300" in message
    pages = [S.op_query({"path": db, "query": f"SELECT id FROM logs ORDER BY id LIMIT 300 OFFSET {n}"}) for n in (0, 300)]
    assert [p["count"] for p in pages] == [300, 200]
    assert all(t["scope"] == "selection" for p in pages for t in p.get("truncations", []))
    chosen = S.op_query({"path": db, "query": "SELECT id FROM logs", "limit": 300})
    assert chosen["truncations"][0]["scope"] == "selection" and "warning" not in chosen


def test_sql_refusals_say_the_next_call(db):
    S = _load("system_essentials", "sqlite_ops")

    def error(query):
        out = S.op_query({"path": db, "query": query})
        assert out["success"] is False
        return out["error"]

    assert 'op:"tables"' in error(".tables")
    assert 'op:"schema", table:"logs"' in error(".schema logs")
    column = error("SELECT l.timestamp FROM logs l")
    assert "logs: id, started_at" in column and "other" not in column
    assert "한 문장" in error("SELECT 1 AS a; SELECT 2 AS b")


# ---------------------------------------------------------------- body
@pytest.fixture
def body(tmp_path, monkeypatch):
    B = _load("system_essentials", "body_ops")
    for i in range(4):
        (tmp_path / f"f{i}.txt").write_text("x")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(B, "_repo_root", lambda: str(tmp_path))
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "첫"], check=True)
    monkeypatch.setattr(B, "_DEFAULT_LIMIT", 2)
    monkeypatch.setattr(B, "_MAX_LIMIT", 3)
    return B


def test_body_partial_refusals_tell_total_and_ceiling(body):
    default = body.op_changes({})
    assert default["truncations"][0]["scope"] == "source"
    message = _partial_message(default, default)
    assert "전체 4건 중 2건" in message and "최대 3" in message and "path" in message
    over = body.op_changes({"limit": 9})
    message = _partial_message(over, over)
    assert "값을 올리세요" not in message and "days 를 줄이거나" in message
    chosen = body.op_changes({"limit": 3})
    assert chosen["truncations"][0]["scope"] == "selection" and "warning" not in chosen


def test_commit_without_message_points_to_diff(body):
    out = body.op_commit({"commit": "abc1234"})
    assert out["success"] is False and 'op: "diff", commit: "abc1234"' in out["message"]


def test_sqlite_takes_sql_as_the_query():
    """질의문을 `sql:` 로 적어 '알 수 없는 인자'로 거절되던 턴(한 달 기록 에피소드 4개, 2026-12-24)."""
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    registry = load_registry()
    issues = compile_program('return [sense:sqlite]{path:"~workspace/data/x.db", sql:"select 1"}', registry).report()['issues']
    assert not [i for i in issues if i['code'] == 'UNKNOWN_ARGUMENT'], issues
    wrong = compile_program('return [sense:sqlite]{path:"~workspace/data/x.db", statement:"select 1"}', registry).report()['issues']
    assert any(i['code'] == 'UNKNOWN_ARGUMENT' for i in wrong)
