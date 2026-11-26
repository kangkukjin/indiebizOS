"""응답 본문에 적힌 이미지 경로 수확 — 아웃오브프로세스 실행자의 산출 그림을 채팅에 싣는다.

api_system_ai.py 에 있던 것을 옮겼다(2026-11-26, 그 파일의 1500줄 한도). 동작은 그대로다.
"""
import base64
import re
from pathlib import Path

# 응답 본문 속 이미지 파일 경로 (claude_code 경로의 tool_images 폴백 수확용)
_IMG_PATH_RE = re.compile(r"/[^\s`'\"()\[\]]+\.(?:png|jpe?g)", re.IGNORECASE)


def images_from_response_paths(text: str, since_ts: float, cap: int = 2) -> list:
    """응답 텍스트에서 이 턴에 만들어진 이미지 파일을 수확 → [{base64, media_type}].

    claude_code(아웃오브프로세스) 실행 경로는 도구 결과가 CLI 로 텍스트만 오가서
    image_data 봉투 수확(get_last_tool_images)이 항상 빈다 — 대신 AI 가 응답에 적는
    결과 경로(예: data/outputs/gemini_image_x.png)를 읽어 채팅에 그림으로 싣는다.
    이 턴 시작 이후 mtime 인 실존 파일만(과거 산출물 재수확 방지), 5MB 상한."""
    out = []
    if not text:
        return out
    for p in dict.fromkeys(_IMG_PATH_RE.findall(text)):
        if len(out) >= cap:
            break
        try:
            f = Path(p)
            if not f.is_file() or f.stat().st_mtime < since_ts - 5:
                continue
            raw = f.read_bytes()
            if len(raw) > 5_000_000:
                continue
            media_type = "image/jpeg" if f.suffix.lower() in (".jpg", ".jpeg") else "image/png"
            out.append({"base64": base64.b64encode(raw).decode(), "media_type": media_type})
        except Exception:
            continue
    return out
