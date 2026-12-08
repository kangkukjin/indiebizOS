"""영상 나레이션과 오디오 브리핑용 MP3를 만드는 등록 스크립트."""
import asyncio
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
import uuid

DATA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DATA.parent / "backend"))
import boot_paths  # noqa: F401
from tool_context import ToolContext

sys.path.insert(0, str(DATA / "packages/installed/tools/media_producer"))
from tts_engines import generate_tts


def narrate(args, project_path):
    if not (args.get("text") or "").strip():
        raise ValueError("낭독할 text가 필요합니다.")
    context = ToolContext(project_path, "tts")
    filename = args.get("output_filename") or f"tts_{uuid.uuid4().hex}.mp3"
    resolved = context.resolve_output_path(filename)
    if "error" in resolved:
        raise ValueError(resolved["error"])
    path = Path(resolved["path"])
    # 같은 이름으로 갱신하는 브리핑도 합성과 길이 측정이 끝나야 교체한다.
    from moviepy import AudioFileClip
    with NamedTemporaryFile(dir=path.parent, suffix=path.suffix or ".mp3", delete=False) as tmp:
        temporary = Path(tmp.name)
    try:
        meta = asyncio.run(generate_tts(
            args["text"], str(temporary), voice=args.get("voice"), engine=args.get("engine"),
            style=args.get("style"), rate=args.get("rate", "+0%"), pitch=args.get("pitch", "+0Hz"),
        ))
        with AudioFileClip(str(temporary)) as clip:
            duration = clip.duration
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return {"success": True, "path": str(path), "duration": duration, **meta}


if __name__ == "__main__":
    try:
        with redirect_stdout(sys.stderr):
            result = narrate(json.load(sys.stdin), os.environ.get("INDIEBIZOS_PROJECT_PATH"))
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False))
