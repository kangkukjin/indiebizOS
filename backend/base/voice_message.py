"""음성 위임 메시지. 실행자는 앞 대화를 참고하고 기억 선별은 발화자를 구분한다."""

import re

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


CONTROL_REPLIES = {'stop': '음악을 멈췄어요.', 'pause': '음악을 일시정지했어요.',
                   'resume': '이어서 재생했어요.', 'volume': '음량을 조절했어요.'}


def playback_control(utterance):
    """명시적 대상·단일 명령 전체만 인정한다. 기기 지정, 부정, 조건, 인용 등은 일반 대화로."""
    if not isinstance(utterance, str) or len(utterance) > 100:
        return None
    text = re.sub(r'[ \t]+', '', utterance.strip()).rstrip('.!。！')
    media = r'(?:지금)?(?:재생중인|듣고있는|나오는)?(?:음악|노래|곡|라디오|뮤직)(?:을|를)?(?:좀)?'
    please = r'(?:줘|줘요|주세요|주라|줄래|줄래요)?'
    for action, verb in (('pause', r'(?:잠깐|잠시)멈춰|일시정지(?:해)?'),
                         ('stop', r'멈춰|꺼|정지(?:해)?|중지(?:해)?|그만틀어'),
                         ('resume', r'다시재생(?:해)?|이어서틀어|재개(?:해)?|계속재생(?:해)?')):
        if re.fullmatch(media + '(?:' + verb + ')' + please, text):
            return {'action': action}
    match = re.fullmatch(r'(?:' + media + r')?(?:음량|볼륨)(?:을|를)?(?:좀)?'
                         r'(100|[1-9]?[0-9])(?:%|퍼센트|프로)?(?:으?로(?:낮춰|올려)?)?'
                         r'(?:해|맞춰|바꿔|설정해|조절해)?' + please, text)
    if match:
        return {'action': 'volume', 'volume': int(match[1])}
