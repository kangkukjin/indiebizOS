"""그림 낱말의 ChatGPT 길과 회원 개방(2026-12-24).

[engines:image]{model:"chatgpt"} 는 Gemini 키 없이 ChatGPT 구독(Codex 내장 이미지 도구)으로 그리고,
회원 턴의 그림은 주인과 같은 핸들러로 그려 회원의 자리 images/ 에 놓인다. 실제 모델 호출은 하지 않는다.
"""
import boot_paths  # noqa: F401
import base64
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import principal as P
import member_profile as MP

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "data/packages/installed/tools/media_producer"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (1536).to_bytes(4, "big") + (1024).to_bytes(4, "big") + b"rest"


def _module(name):
    spec = importlib.util.spec_from_file_location(f"_probe_media_producer_{name}", PACKAGE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _cfg():
    from ibl_registry import load_nodes_installed
    return load_nodes_installed()["nodes"]["engines"]["actions"]["image"]


# ── ChatGPT 길: codex exec 한 번 → Codex 폴더의 그림을 바라는 자리로 ──

def _fake_codex(monkeypatch, tmp_path, chatgpt, *, produce=True, said="done"):
    home = tmp_path / "codex_home"
    home.mkdir()
    (home / "auth.json").write_text("{}")
    import providers.codex as codex
    monkeypatch.setattr(codex, "find_codex_binary", lambda: "/fake/codex")
    monkeypatch.setattr(codex, "_codex_home", lambda: home)
    seen = {}

    def run(cmd, **kwargs):
        seen.update(cmd=cmd, prompt=kwargs["input"], env=kwargs["env"], cwd=kwargs["cwd"])
        events = [{"type": "thread.started", "thread_id": "t-1"}]
        if produce:
            folder = home / "generated_images" / "t-1"
            folder.mkdir(parents=True)
            (folder / "exec-1.png").write_bytes(PNG)
            events.append({"type": "item.completed", "item": {"type": "tool_call", "tool": "image_generation"}})
        events.append({"type": "item.completed", "item": {"type": "agent_message", "text": said}})
        return SimpleNamespace(stdout="\n".join(json.dumps(e) for e in events), stderr="", returncode=0)
    monkeypatch.setattr(chatgpt.subprocess, "run", run)
    return home, seen


def test_chatgpt_path_moves_the_picture_and_runs_on_the_subscription(tmp_path, monkeypatch):
    chatgpt = _module("chatgpt_image")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    home, seen = _fake_codex(monkeypatch, tmp_path, chatgpt)
    out = chatgpt.generate("겨울 한옥", str(tmp_path / "a.png"), aspect_ratio="9:16", input_images=["/x/original.png"])
    assert out["success"] and out["size"] == "1536x1024" and (tmp_path / "a.png").read_bytes() == PNG
    assert not (home / "generated_images" / "t-1").exists()          # Codex 쪽에 쌓아 두지 않는다
    assert "OPENAI_API_KEY" not in seen["env"]                        # 구독으로만 — API 과금 길을 열지 않는다
    assert "features.image_generation=true" in seen["cmd"] and "features.shell_tool=false" in seen["cmd"]
    assert seen["cmd"][seen["cmd"].index("--sandbox") + 1] == "read-only"
    assert seen["cmd"][seen["cmd"].index("--image") + 1] == "/x/original.png"
    assert "겨울 한옥" in seen["prompt"] and "9:16" in seen["prompt"]
    assert Path(seen["cwd"]).resolve() != ROOT.resolve()              # 프로젝트 폴더에서 돌지 않는다


def test_chatgpt_path_says_why_when_no_picture_came(tmp_path, monkeypatch):
    chatgpt = _module("chatgpt_image")
    _fake_codex(monkeypatch, tmp_path, chatgpt, produce=False, said="I can't create that image.")
    out = chatgpt.generate("x", str(tmp_path / "a.png"))
    assert out["success"] is False and "I can't create that image." in out["error"] and "불리지 않음" in out["error"]
    assert not (tmp_path / "a.png").exists()


def test_chatgpt_path_without_login_is_a_stated_failure(tmp_path, monkeypatch):
    chatgpt = _module("chatgpt_image")
    home, _ = _fake_codex(monkeypatch, tmp_path, chatgpt)
    (home / "auth.json").unlink()
    out = chatgpt.generate("x", str(tmp_path / "a.png"))
    assert "로그인" in out["error"] and out["unavailable"] is True      # 그리다 실패한 것과 가른다(기본 길의 Gemini 전환 조건)


def test_word_takes_chatgpt_without_a_gemini_key_and_reports_unheard_options(tmp_path, monkeypatch):
    gemini = _module("gemini_image")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    asked = {}

    def generate(picture, output_path, *, input_images=(), aspect_ratio=None):
        asked.update(picture=picture, aspect_ratio=aspect_ratio)
        Path(output_path).write_bytes(PNG)
        return {"success": True, "path": output_path, "size": "1536x1024", "seconds": 30}
    monkeypatch.setattr("common.pkg_utils.load_singleton", lambda *a, **k: SimpleNamespace(generate=generate))
    out = json.loads(gemini.generate_gemini_image(
        {"prompt": "사과", "model": "ChatGPT", "image_size": "4K", "style_preset": "blueprint"}, str(tmp_path)))
    assert out["success"] and out["model"].startswith("chatgpt") and "1536x1024" in out["model"]
    assert out["not_applied"] == ["image_size"]                       # 듣지 않은 값을 말없이 넘기지 않는다
    assert "STYLE GUIDELINES" in asked["picture"] and asked["aspect_ratio"] is None
    # Gemini 를 고른 길은 그대로 키를 요구한다
    for chosen in ({"model": "gemini"}, {"quality": "pro"}, {"model": "gemini-3-pro-image-preview"}):
        assert "GEMINI_API_KEY" in gemini.generate_gemini_image({"prompt": "사과", **chosen}, str(tmp_path))["error"]


def test_default_is_chatgpt_and_gemini_only_when_chosen(tmp_path, monkeypatch):
    """주인 결정(2026-12-24 "기본은 chatgpt로 해줘. 누가 하든"): 모델을 말하지 않으면 ChatGPT, Gemini 는 고른 때만."""
    gemini = _module("gemini_image")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    drew = []

    def generate(picture, output_path, *, input_images=(), aspect_ratio=None):
        drew.append(output_path)
        Path(output_path).write_bytes(PNG)
        return {"success": True, "path": output_path, "size": "1536x1024", "seconds": 30}
    monkeypatch.setattr("common.pkg_utils.load_singleton", lambda *a, **k: SimpleNamespace(generate=generate))
    out = json.loads(gemini.generate_gemini_image({"prompt": "사과", "image_size": "2K"}, str(tmp_path)))
    assert out["model"].startswith("chatgpt") and "chatgpt_image_" in drew[0] and out["not_applied"] == ["image_size"]

    posted = []

    class Client:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False

        def post(self, url, **kwargs):
            posted.append(url)
            import base64
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"candidates": [{"content": {"parts": [
                {"inlineData": {"data": base64.b64encode(PNG).decode()}}]}}]})
    import httpx
    monkeypatch.setattr(httpx, "Client", Client)
    for chosen, model in (({"model": "gemini"}, "gemini-3.1-flash-image-preview"), ({"quality": "pro"}, "gemini-3-pro-image-preview"),
                          ({"model": "gemini-2.5-flash-image"}, "gemini-2.5-flash-image")):
        out = json.loads(gemini.generate_gemini_image({"prompt": "사과", **chosen}, str(tmp_path)))
        assert out["model"].startswith(model) and model in posted[-1] and "note" not in out
    assert len(drew) == 1                                             # 고른 길은 ChatGPT 를 건드리지 않는다


def test_default_turns_to_gemini_only_when_this_body_has_no_chatgpt(tmp_path, monkeypatch):
    """기본 길에서 이 몸에 ChatGPT 연결이 없으면 Gemini 로 그리고 그 사실을 적는다. 그리다 실패한 것·고른 것은 돌리지 않는다."""
    gemini = _module("gemini_image")
    answer = {}
    monkeypatch.setattr("common.pkg_utils.load_singleton",
                        lambda *a, **k: SimpleNamespace(generate=lambda *a, **k: dict(answer)))
    posted = []

    class Client:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False

        def post(self, url, **kwargs):
            posted.append(url)
            import base64
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"candidates": [{"content": {"parts": [
                {"inlineData": {"data": base64.b64encode(PNG).decode()}}]}}]})
    import httpx
    monkeypatch.setattr(httpx, "Client", Client)

    answer.update(success=False, error="Codex CLI 를 찾지 못했습니다", unavailable=True)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    out = json.loads(gemini.generate_gemini_image({"prompt": "사과"}, str(tmp_path)))
    assert out["model"].startswith("gemini-3.1-flash") and "Codex CLI" in out["note"] and "gemini_image_" in out["path"]
    assert gemini.generate_gemini_image({"prompt": "사과", "model": "chatgpt"}, str(tmp_path))["unavailable"]   # 고른 것은 그대로 실패
    monkeypatch.delenv("GEMINI_API_KEY")
    assert "GEMINI_API_KEY" in gemini.generate_gemini_image({"prompt": "사과"}, str(tmp_path))["error"]

    answer.clear(); answer.update(success=False, error="ChatGPT 이미지 생성이 420초 안에 끝나지 않았습니다.")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    posted.clear()
    assert "420초" in gemini.generate_gemini_image({"prompt": "사과"}, str(tmp_path))["error"] and not posted


# ── 회원: 같은 핸들러, 놓이는 자리만 회원의 것 ──

def test_image_word_is_open_to_members_and_lands_on_their_place(monkeypatch):
    import member_bridge
    cfg = _cfg()
    with P.narrow(P.member("A", 4, "devA")):
        assert MP.entry("engines", "image")["lands_on"] == "body"
        assert MP.fingerprint_ok(MP.entry("engines", "image"))
        monkeypatch.setattr(member_bridge, "has_body", lambda device: False)
        assert MP.gate("engines", "image", cfg, params={"prompt": "x"})["error_type"] == "no_body"
        monkeypatch.setattr(member_bridge, "has_body", lambda device: True)
        assert MP.gate("engines", "image", cfg, params={"prompt": "x", "model": "chatgpt"}) is None


def test_member_picture_goes_to_the_member_folder(tmp_path, monkeypatch):
    member = _module("member_image")
    got, sent = {}, []

    def handler_generate(tool_input, output_base):
        got.update(tool_input, base=output_base)
        path = Path(output_base) / tool_input["output_path"]
        path.write_bytes(PNG)
        return json.dumps({"success": True, "path": str(path), "model": "chatgpt / 1536x1024",
                           "format": "PNG", "width": 1536, "height": 1024, "not_applied": ["quality"],
                           "image_data": {"b64": "QUJD", "media_type": "image/jpeg", "path": str(path)}})
    monkeypatch.setattr(member, "load_singleton", lambda *a, **k: SimpleNamespace(generate_gemini_image=handler_generate))

    def exchange(command):
        sent.append(command)
        if command["op"] == "read":
            return {"success": True, "content": base64.b64encode(b"original").decode(), "encoding": "base64"}
        return {"success": True, "saved": True, "path": command["path"]}
    out = member.generate({"prompt": "초록 사과로", "model": "chatgpt", "quality": "pro", "api_key": "member-key",
                           "output_path": "/etc/../사과.jpg", "input_image": "uploads/사과.jpg"}, {}, exchange, tmp_path)
    assert out["success"] and out["path"] == "images/사과.png" and out["files"] == [
        {"path": "images/사과.png", "bytes": len(PNG), "on": "body"}]
    assert out["not_applied"] == ["quality"] and "![그림](images/사과.png)" in out["message"]
    # 잰 값과 그림은 주인 턴처럼 결과에 실린다(형식·크기를 확인하거나 그림을 보려는 뒤 호출이 없도록). 허브 경로는 빠진다.
    assert (out["format"], out["width"], out["height"]) == ("PNG", 1536, 1024)
    assert out["image_data"] == {"b64": "QUJD", "media_type": "image/jpeg"} and str(tmp_path) not in json.dumps(out)
    assert "api_key" not in got and got["output_path"] == "사과.png" and got["base"] == str(tmp_path)
    assert [Path(p).parent for p in got["input_image"]] == [tmp_path]  # 원본은 회원의 자리에서 받아 임시 자리에만
    assert sent[0] == {"op": "read", "path": "uploads/사과.jpg", "encoding": "base64"}
    assert sent[1]["path"] == "images/사과.png" and base64.b64decode(sent[1]["content"]) == PNG
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]       # 허브의 턴 폴더에 남기지 않는다


def test_member_picture_failures_stay_failures_and_hide_hub_paths(tmp_path, monkeypatch):
    member = _module("member_image")
    failing = SimpleNamespace(generate_gemini_image=lambda i, base: {
        "success": False, "error": f"Codex 실행 실패: {base}/x 와 {Path.home()}/.codex/auth.json"})
    monkeypatch.setattr(member, "load_singleton", lambda *a, **k: failing)
    out = member.generate({"prompt": "x"}, {}, lambda c: {"success": True}, tmp_path)
    assert out["success"] is False and str(tmp_path) not in out["error"] and str(Path.home()) not in out["error"]

    working = SimpleNamespace(generate_gemini_image=lambda i, base: (
        (Path(base) / i["output_path"]).write_bytes(PNG), {"success": True, "path": str(Path(base) / i["output_path"])})[1])
    monkeypatch.setattr(member, "load_singleton", lambda *a, **k: working)
    refused = member.generate({"prompt": "x"}, {}, lambda c: {"success": False, "error_type": "quota", "error": "한도"}, tmp_path)
    assert refused == {"success": False, "error_type": "quota", "error": "한도"}   # 한도 거절을 성공으로 바꾸지 않는다
    assert member.generate({"prompt": " "}, {}, lambda c: {"success": True}, tmp_path)["success"] is False
    assert member.generate({"prompt": "x", "input_image": "/etc/passwd"}, {}, lambda c: {"success": True}, tmp_path)["success"] is False


# ── 강의 앱: 그림 모델의 세 번째 값(chatgpt) ──

def test_attached_pictures_follow_the_description_when_asked(tmp_path, monkeypatch):
    chatgpt = _module("chatgpt_image")
    edit = chatgpt._instruction("x", 1, None)
    described = chatgpt._instruction("x", 2, "16:9", "described")
    assert "Edit the attached image" in edit
    assert "Edit the attached image" not in described and "the way the description below says" in described
    assert "16:9" in described


def test_slide_pictures_take_the_chatgpt_path_without_a_gemini_key(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    reference = tmp_path / "prev.png"
    reference.write_bytes(PNG)
    for name, references in (("slide_native", [str(reference), str(tmp_path / "missing.png")]), ("slide_image", None)):
        module = _module(name)
        monkeypatch.setattr(module, "_gemini_key", lambda: "")
        asked = {}

        def generate(picture, output_path, **options):
            asked.update(options, picture=picture)
            Path(output_path).write_bytes(PNG)
            return {"success": True, "path": output_path}
        monkeypatch.setattr("common.pkg_utils.load_singleton", lambda *a, **k: SimpleNamespace(generate=generate))
        out = tmp_path / f"{name}.png"
        if references is None:
            assert module._gen_image("장면", str(out), quality="chatgpt") == str(out)
        else:
            assert module._gen_image("슬라이드", str(out), quality="chatgpt", reference_images=references) == str(out)
        assert asked["aspect_ratio"] == "16:9" and asked["attached"] == "described" and out.read_bytes() == PNG
        assert asked["input_images"] == ([str(reference)] if references else [])   # 없는 참고 그림은 넘기지 않는다
        monkeypatch.setattr("common.pkg_utils.load_singleton", lambda *a, **k: SimpleNamespace(
            generate=lambda *a, **k: {"success": False, "error": "한도 초과"}))
        try:
            module._gen_image("x", str(out), quality="chatgpt")
            raise AssertionError("실패가 성공으로 넘어갔다")
        except RuntimeError as exc:
            assert "한도 초과" in str(exc)


def _lecture(name):
    package = ROOT / "data/packages/installed/tools/lecture_workspace"
    spec = importlib.util.spec_from_file_location(f"_probe_lecture_{name}", package / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(package))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(package))
    return module


def test_lecture_illustration_passes_chatgpt_as_the_model(tmp_path, monkeypatch):
    slide_ai = _lecture("slide_ai")
    seen = []

    class Handler:
        @staticmethod
        def execute(tool_input, ctx):
            seen.append(tool_input)
            target = Path(ctx.project_path) / "outputs" / tool_input["output_path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(PNG)
            return json.dumps({"success": True, "path": str(target)})
    monkeypatch.setattr(slide_ai, "_load_media_handler", lambda: Handler)
    for quality in ("chatgpt", "fast", "pro", "이상한 값"):
        slide_ai._generate_one_illustration("삽화", "vintage_book", tmp_path / f"{len(seen)}.png", quality)
    assert seen[0]["model"] == "chatgpt" and "quality" not in seen[0] and "image_size" not in seen[0]
    assert [s.get("quality") for s in seen[1:]] == ["fast", "pro", "pro"] and all("model" not in s for s in seen[1:])


def test_lecture_slides_hand_chatgpt_to_the_picture_modules(tmp_path, monkeypatch):
    handler = _lecture("handler")
    seen = {}

    def stop(kind):
        def create(tool_input, *args, **kwargs):
            seen[kind] = dict(tool_input)
            return json.dumps({"success": False, "error": "여기까지만"})
        return create
    monkeypatch.setattr(handler, "_load_slide_native", lambda: SimpleNamespace(create_native_slide=stop("native")))
    monkeypatch.setattr(handler, "_load_slide_image", lambda: SimpleNamespace(create_image_slide=stop("image")))
    deck = {"title": "강의", "slides": []}
    for quality, expected in (("chatgpt", "chatgpt"), ("fast", "fast"), ("pro", "pro")):
        for kind, call in (("native", lambda: handler._generate_native_slide(
                               "L", deck, tmp_path, "지시", "s1", None, "vintage_book", image_quality=quality)),
                           ("image", lambda: handler._generate_image_slide(
                               "L", deck, tmp_path, "지시", "s1", None, "vintage_book", image_quality=quality))):
            try:
                call()
            except RuntimeError as exc:
                assert "여기까지만" in str(exc)
            assert seen[kind]["quality"] == expected, (kind, quality, seen[kind])
        if quality == "chatgpt":
            assert "image_size" not in seen["native"]      # 해상도는 ChatGPT 가 정한다


# ── 준비·마무리 왕복 줄이기(2026-12-24): 그림 한 장에 모델 왕복이 4~9번 붙던 세 자리 ──

def test_result_says_what_the_file_is(tmp_path):
    """형식·크기는 이름이 아니라 놓인 파일을 잰 값이다 — .png 이름에 JPEG 내용이면 JPEG 라고 말한다."""
    from PIL import Image
    gemini = _module("gemini_image")
    Image.new("RGB", (30, 20)).save(tmp_path / "a.png")
    Image.new("RGB", (8, 12)).save(tmp_path / "b.png", format="JPEG")
    assert gemini._picture_facts(str(tmp_path / "a.png")) == {"format": "PNG", "width": 30, "height": 20}
    assert gemini._picture_facts(str(tmp_path / "b.png")) == {"format": "JPEG", "width": 8, "height": 12}
    assert gemini._picture_facts(str(tmp_path / "없음.png")) == {}


def test_chatgpt_result_carries_measured_facts(tmp_path, monkeypatch):
    from PIL import Image
    gemini = _module("gemini_image")

    def generate(picture, output_path, **kwargs):
        Image.new("RGB", (48, 32)).save(output_path)
        return {"success": True, "path": output_path, "size": "48x32", "seconds": 1}
    monkeypatch.setattr("common.pkg_utils.load_singleton", lambda *a, **k: SimpleNamespace(generate=generate))
    out = json.loads(gemini.generate_gemini_image({"prompt": "사과"}, str(tmp_path)))
    assert (out["format"], out["width"], out["height"]) == ("PNG", 48, 32) and out["image_data"]["b64"]


def test_member_turn_sends_word_pictures_as_image_blocks():
    """회원 턴의 낱말 결과에 든 그림은 base64 글이 아니라 이미지 블록으로 간다(주인 턴의 수확과 같은 추출)."""
    from member_runner import _image_blocks
    plain = json.dumps({"success": True, "value": {"path": "images/a.png"}})
    assert _image_blocks(plain) == plain                               # 그림 없는 결과는 받은 그대로
    shown = json.dumps({"success": True, "value": {"path": "images/a.png"},
                        "images": [{"media_type": "image/jpeg", "base64": "QUJD"}]})
    out = _image_blocks(shown)
    assert out["images"] == [{"base64": "QUJD", "media_type": "image/jpeg"}]
    assert "QUJD" not in out["content"] and json.loads(out["content"])["value"]["path"] == "images/a.png"
    assert _image_blocks(plain, always=True) == {"content": plain, "images": []}


def test_catalogue_line_names_the_arguments():
    """간략판 목록 줄이 인자 이름을 말한다 — 없으면 그림 턴마다 describe 왕복이 먼저 붙는다."""
    from ibl_access import render_action_brief
    line = render_action_brief("engines", "image", _cfg())
    for name in ("prompt", "aspect_ratio", "output_path", "input_image", "width"):
        assert name in line

