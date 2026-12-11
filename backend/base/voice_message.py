"""음성 위임 메시지. 실행자는 앞 대화를 참고하고 기억 선별은 발화자를 구분한다."""

HISTORY = "[직전 음성대화 — 이번 요청의 참고 자료]\n"
CURRENT = "\n[이번 사용자 발화] "


def delegated_message(utterance, context):
    transcript = context.partition("\n음성모델이 정리한 요청: ")[0]
    history = "\n".join(line for line in transcript.splitlines() if line.startswith(("사용자 ", "AI ")))
    return HISTORY + history + CURRENT + utterance if history else utterance


def user_evidence(message):
    """(이번 발화, 직전 사용자 발화들). 채팅 원문과 종전 단일 발화는 그대로 쓴다."""
    if message.startswith(HISTORY):
        history, separator, current = message[len(HISTORY):].partition(CURRENT)
        if separator:
            prior = [line.removeprefix("사용자 ").strip() for line in history.splitlines()
                     if line.startswith("사용자 ")]
            return current, prior
    return message, []
