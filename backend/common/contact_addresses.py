"""연락처 비교·표시. 정규화는 읽을 때만 적용한다."""
import re


def e164(value):
    """국내 번호를 E.164 로. 이 회선은 국제 발신을 지원하지 않으므로 +82 만 받는다."""
    digits = re.sub(r'[\s().-]', '', str(value or ''))
    if digits.startswith('0'):
        digits = '+82' + digits[1:]
    if not re.fullmatch(r'\+82[1-9][0-9]{7,10}', digits):
        raise ValueError('국내 전화번호가 필요합니다')
    return digits


def masked(number):
    number = str(number or '')
    return number[:3] + '*' * (len(number) - 7) + number[-4:] if len(number) > 7 else '****'


def normalized(kind, value):
    text = str(value or '').strip()
    if kind == 'phone':
        try:
            return e164(text)
        except ValueError:
            return text
    if kind == 'nostr' and re.fullmatch('[0-9a-fA-F]{64}', text):
        from nip17 import hex_to_npub
        return hex_to_npub(text.lower())
    return text.lower() if kind in ('email', 'nostr') else text
