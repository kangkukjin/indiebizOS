"""로컬 모델 등록부 → 제공자 → 서버 기동의 계약. 실제 모델 없이 작은 가짜 서버로 본다."""
import json
import socket
import sys

import boot_paths  # noqa: F401
import pytest

import local_models
import model_resolver as models
from providers import get_provider

FAKE_SERVER = '''
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, body, kind="application/json"):
        self.send_response(200); self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        if self.path == "/props":
            return self.send(json.dumps({"default_generation_settings": {"n_ctx": 32768}}).encode())
        self.send(json.dumps({"data": [{"id": "small"}]}).encode())
    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        text = json.dumps([req["model"], req.get("chat_template_kwargs")])
        chunk = {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "m",
                 "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": "stop"}]}
        self.send(("data: " + json.dumps(chunk) + "\\n\\ndata: [DONE]\\n\\n").encode(), "text/event-stream")
HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
'''


@pytest.fixture
def registry(monkeypatch, tmp_path):
    monkeypatch.setattr(models, "_data_path", lambda: tmp_path)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    (tmp_path / "server.py").write_text(FAKE_SERVER, encoding="utf-8")
    entry = {"id": "small", "label": "작은 모델", "base_url": f"http://127.0.0.1:{port}/v1",
             "start": [sys.executable, "server.py", str(port)], "cwd": str(tmp_path),
             "context_window_tokens": 4096, "input_modalities": ["text", "image"]}

    def write(**changes):
        entry.update(changes)
        (tmp_path / "local_models.json").write_text(json.dumps({"models": [entry]}), encoding="utf-8")
        return entry
    write()
    started = []
    import common.platform_utils as platform_utils
    real = platform_utils.spawn_detached
    monkeypatch.setattr(platform_utils, "spawn_detached",
                        lambda cmd, **kw: started.append((real(cmd, **kw), kw)) or started[-1][0])
    yield write, started
    for child, _ in started:
        child.kill()
        child.wait()


def _provider(model="small"):
    return get_provider("local", api_key="", model=model, system_prompt="s", tools=[])


def test_selecting_a_stopped_model_starts_it_once_and_answers(registry, monkeypatch):
    _, started = registry
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    monkeypatch.setenv("INDIEBIZ_RUNTIME_CONTROL", "secret")
    assert local_models.listing()[0]["running"] is False
    p = _provider()
    assert p.init_client() and not started          # 고르기·초기화만으로는 켜지 않는다
    assert json.loads(p.process_message("안녕")) == ["small", None]
    assert p.context_window_tokens == 32768         # 등록부 값보다 서버의 실제 창
    p.disable_thinking = True
    assert json.loads(p.process_message("안녕"))[1] == {"enable_thinking": False}
    assert len(started) == 1
    env = started[0][1]["env"]
    assert "OPENAI_API_KEY" not in env and "INDIEBIZ_RUNTIME_CONTROL" not in env
    assert local_models.listing()[0]["running"] is True


def test_failures_say_what_is_wrong(registry):
    write, started = registry
    entry = write(start=[sys.executable, "-c", "raise SystemExit(3)"])
    p = _provider()
    p.init_client()
    with pytest.raises(RuntimeError, match="종료 코드 3"):
        p.process_message("안녕")
    entry = write(start=None)
    with pytest.raises(local_models.LocalModelError, match="꺼져 있습니다"):
        local_models.ensure_running(entry)
    assert _provider("없는 모델").init_client() is False


def test_another_model_on_the_same_address_is_not_used(registry):
    write, _ = registry
    entry = dict(write())
    local_models.ensure_running(entry)
    with pytest.raises(local_models.LocalModelError, match="다른 모델"):
        local_models.ensure_running({**entry, "id": "other"})


def test_registry_declares_key_and_image_support(registry, tmp_path):
    write, _ = registry
    assert models.provider_needs_api_key("local") is False
    assert models.image_input_support({"provider": "local", "model": "small"}) is True
    write(input_modalities=["text"])
    assert models.image_input_support({"provider": "local", "model": "small"}) is False
    assert models.image_input_support({"provider": "local", "model": "없음"}) is None
    assert "start" not in local_models.listing()[0]
    (tmp_path / "local_models.json").write_text("{", encoding="utf-8")
    with pytest.raises(local_models.LocalModelError, match="읽지 못했습니다"):
        local_models.entries()
