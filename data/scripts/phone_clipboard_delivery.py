"""맥 런처에서 보낸 클립보드를 이 폰에서 받아 도착 알림을 표시한다."""
import json
import sys


def run(args):
    from java import jclass

    text = args["text"]
    if not isinstance(text, str) or not text.strip():
        raise ValueError("복사할 텍스트가 없습니다.")
    actions = jclass("com.indiebiz.phoneagent.PhoneActions")
    if not actions.setClipboard(text):
        return {"success": False, "copied": False, "error": "폰 클립보드에 복사하지 못했습니다."}
    notified = bool(actions.notify("📋 맥 클립보드 도착", "입력창을 길게 눌러 붙여넣기 하세요"))
    if not notified:
        return {"success": False, "copied": True, "notified": False, "error": "복사했지만 도착 알림을 표시하지 못했습니다."}
    return {"success": True, "copied": True, "notified": True}


if __name__ == "__main__":
    print(json.dumps(run(json.load(sys.stdin)), ensure_ascii=False))
