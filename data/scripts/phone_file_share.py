"""신문·보고서의 텍스트 파일을 이 폰에 저장하고 Android 공유창을 연다."""
import json
import sys


def run(args):
    from java import jclass

    filename = args["filename"]
    content = args["content"]
    mime = args["mime"]
    if not isinstance(content, str) or not content:
        raise ValueError("공유할 문서 내용이 없습니다.")
    if not isinstance(filename, str) or filename in ("", ".", "..") or any(c in filename for c in "/\\\0"):
        raise ValueError("공유할 파일 이름이 잘못됐습니다.")
    if not isinstance(mime, str) or not mime.startswith("text/"):
        raise ValueError("텍스트 문서 MIME 형식이 필요합니다.")
    saver = jclass("com.indiebiz.phoneagent.MediaSaver")
    location = str(saver.shareFile(content.encode("utf-8"), filename, mime))
    if location.startswith("ERROR"):
        raise RuntimeError(location)
    return {"success": True, "staged": True, "location": location, "message": "공유할 앱을 선택하세요."}


if __name__ == "__main__":
    print(json.dumps(run(json.load(sys.stdin)), ensure_ascii=False))
