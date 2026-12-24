"""
chatgpt_image.py - ChatGPT 구독의 이미지 생성 ([engines:image]{model:"chatgpt"})

그리는 것은 Codex CLI 에 내장된 이미지 도구다(OpenAI 이미지 모델, ChatGPT 구독으로 돈다 — API 키·장당 과금 없음).
그 도구는 Codex 의 모델 턴 안에서만 불리므로, 여기서는 `codex exec` 를 한 번 띄워 "그림 도구를 한 번 불러라"만
시키고 Codex 가 자기 폴더(`$CODEX_HOME/generated_images/<스레드>/`)에 떨어뜨린 파일을 바라는 자리로 옮긴다.
실행 모델이 무엇이든(Claude·ChatGPT·그 밖) 같은 길이다. 실측 2026-12-24: codex-cli 0.180, 1536x1024 PNG.

Codex 가 정하는 것: 해상도·품질 단계. 그래서 image_size·quality 는 이 길에서 듣지 않는다(결과의 not_applied 로 알린다).
"""

import json
import os
import shutil
import struct
import subprocess
import tempfile
import time

TIMEOUT_S = 420

# 이 한 번의 호출에서만 끄는 Codex 기능 — 그림 도구 말고는 손이 없게 한다(사용자 config.toml 은 건드리지 않는다).
_OFF = ("plugins", "apps", "goals", "browser_use", "computer_use", "in_app_browser",
        "shell_tool", "unified_exec", "multi_agent", "multi_agent_v2", "memories", "hooks")


def _err(message: str) -> dict:
    return {"success": False, "error": message}


def _absent(message: str) -> dict:
    """이 몸에 ChatGPT 연결(Codex CLI·로그인)이 없다 — 그리다 실패한 것과 다르다(그림 낱말이 기본 길에서 이것만 Gemini 로 돌린다)."""
    return {"success": False, "error": message, "unavailable": True}


def _png_size(path: str):
    """PNG 머리에서 가로·세로를 읽는다(다른 형식이면 None)."""
    try:
        with open(path, "rb") as f:
            head = f.read(24)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", head[16:24])
    except Exception:
        pass
    return None


def _instruction(picture: str, editing: int, aspect_ratio, attached: str = "edit") -> str:
    lines = ["Use the built-in image generation tool exactly once, then reply with the single word: done.",
             "Do not ask questions, do not call any other tool, do not write or move files.",
             "Pass the picture description below to the tool as it is — do not shorten or reinterpret it."]
    if editing and attached != "edit":
        lines.append(f"{editing} image(s) are attached. Use them the way the description below says.")
    elif editing:
        lines.append(f"{editing} image(s) are attached. Edit the attached image according to the description: "
                     "change only what it asks and keep everything else — composition, background, lighting, "
                     "and the identity of any people — as close to the original as possible.")
    if aspect_ratio:
        lines.append(f"Aspect ratio (width:height): {aspect_ratio}")
    return "\n".join(lines) + "\n\nPicture:\n" + picture


def generate(picture: str, output_path: str, *, input_images=(), aspect_ratio=None, attached: str = "edit") -> dict:
    """그림 한 장을 output_path 에 놓는다 → {success, path, size?, seconds} 또는 {success: False, error}.

    attached: 첨부 그림(input_images)의 쓰임 — "edit"(기본)=그 그림을 고친다 / "described"=설명(picture)이 말하는 대로
    (슬라이드의 스타일 참고, 편집 지시가 설명에 이미 든 경우)."""
    try:
        from providers.codex import find_codex_binary, _codex_home
    except Exception:
        return _absent("이 몸에는 Codex(ChatGPT) 연결이 없습니다 — model:\"chatgpt\" 는 Codex CLI 가 있는 PC 에서만 됩니다.")
    binary = find_codex_binary()
    if not binary:
        return _absent("Codex CLI 를 찾지 못했습니다 — ChatGPT 데스크톱 앱(또는 codex CLI)을 설치하면 model:\"chatgpt\" 를 쓸 수 있습니다.")
    home = _codex_home()
    if not (home / "auth.json").exists():
        return _absent("ChatGPT 구독 로그인이 없습니다(Codex 의 auth.json 없음) — ChatGPT 앱에서 로그인한 뒤 다시 부르세요.")

    cmd = [binary, "exec", "--json", "--skip-git-repo-check", "--sandbox", "read-only",
           "-c", 'approval_policy="never"', "-c", "notify=[]",
           "-c", "tools.web_search=false", "-c", 'web_search="disabled"',
           "-c", "features.image_generation=true", "-c", 'model_reasoning_effort="low"']
    for feature in _OFF:
        cmd += ["-c", f"features.{feature}=false"]
    for path in input_images:
        cmd += ["--image", path]
    cmd += ["-"]

    # 구독으로만 돈다 — .env 의 OpenAI 키가 새어들면 API 과금으로 바뀐다(providers.codex._build_env 와 같은 방어).
    env = {k: v for k, v in os.environ.items() if k not in ("OPENAI_API_KEY", "CODEX_API_KEY")}
    start = time.time()
    with tempfile.TemporaryDirectory(prefix="chatgpt_image_") as cwd:   # 빈 폴더 — 프로젝트의 AGENTS.md·파일을 읽히지 않는다
        try:
            done = subprocess.run(cmd, input=_instruction(picture, len(input_images), aspect_ratio, attached),
                                  capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  cwd=cwd, env=env, timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return _err(f"ChatGPT 이미지 생성이 {TIMEOUT_S}초 안에 끝나지 않았습니다.")
        except Exception as exc:
            return _err(f"Codex 실행 실패: {type(exc).__name__}: {exc}")

    thread, said, failure, called = None, "", "", False
    for line in done.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        item = event.get("item") or {}
        if kind == "thread.started":
            thread = event.get("thread_id")
        elif kind in ("error", "turn.failed"):
            failure = str(event.get("message") or (event.get("error") or {}).get("message") or event)[:400]
        elif kind == "item.completed" and item.get("type") == "agent_message":
            said = str(item.get("text") or "")
        elif kind == "item.completed" and item.get("tool") == "image_generation":
            called = True

    folder = home / "generated_images" / str(thread) if thread else None
    produced = sorted((p for p in folder.iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime) \
        if folder and folder.is_dir() else []
    if not produced:
        why = failure or said or (done.stderr or "").strip()[-300:] or f"exit {done.returncode}"
        return _err("ChatGPT 가 그림을 만들지 않았습니다"
                    + ("" if called else "(그림 도구가 불리지 않음)") + f": {why[:400]}")
    shutil.copyfile(produced[-1], output_path)
    shutil.rmtree(folder, ignore_errors=True)   # 우리 호출이 만든 스레드의 그림 폴더 — Codex 쪽에 쌓아 두지 않는다
    out = {"success": True, "path": os.path.abspath(output_path), "seconds": round(time.time() - start)}
    size = _png_size(output_path)
    if size:
        out["size"] = f"{size[0]}x{size[1]}"
    return out
