"""OpenAI Live 의 SIP 직접 발신 어댑터. 접수 요청 한 번이 전화 한 통을 울린다 — 재시도하지 않는다.

계약(2026-11-20 공식 문서 대조): POST /v1/live/sessions {session, transport:{type:"sip", destination, trunk}} →
200 또는 201 {session:{id}, transport:{type:"sip"}}. sideband 는 wss …/{id}/attach, 종료 요청은 POST …/{id}/hangup.
회선 설정은 정본 루트 .env 에서 올라온 환경변수만 읽는다. 값은 서버 밖(로그·예외·모델 지시문)으로 내보내지 않는다.
"""
import hashlib
import os
import re
import time

import httpx

LIVE = 'https://api.openai.com/v1/live/sessions'
ATTACH = 'wss://api.openai.com/v1/live/sessions/{id}/attach'
FIELDS = ('OPENAI_API_KEY', 'SIP_DOMAIN', 'SIP_PORT', 'SIP_TRANSPORT', 'SIP_USERNAME', 'SIP_AUTH_ID', 'SIP_PASSWORD')
FALLBACK_MODEL, VOICE = 'gpt-live-1', 'noeul'
_rejected_until = {}  # (키 지문, 모델) → 다음 별도 통화에서 다시 후보로 삼을 시각


class ConfigError(ValueError):
    """허브 설정이 없거나 이 회선의 조건과 다르다 — 요청을 보내지 않았다."""


class Rejected(Exception):
    """접수가 거절됐다 — 전화는 걸리지 않았다."""


class SubmissionUnknown(Exception):
    """응답을 받지 못했거나 읽지 못했다 — 전화가 이미 울렸을 수 있다. 다시 보내면 한 통이 더 걸린다."""


from common.contact_addresses import e164, masked


def trunk(env=None):
    env = os.environ if env is None else env
    missing = [name for name in FIELDS if not env.get(name)]
    if missing:
        raise ConfigError('허브의 발신 설정이 빠졌습니다: ' + ', '.join(missing))
    domain, port = env['SIP_DOMAIN'].strip(), env['SIP_PORT'].strip()
    if env['SIP_TRANSPORT'].strip().lower() != 'tls' or port != '5061' or not re.fullmatch(r'[A-Za-z0-9.-]+', domain):
        raise ConfigError('이 회선은 TLS·5061 포트로만 발신합니다. SIP_DOMAIN·SIP_PORT·SIP_TRANSPORT 를 확인하세요')
    try:
        caller = e164(env['SIP_USERNAME'])
    except ValueError as exc:
        raise ConfigError('SIP_USERNAME 은 이 회선의 070 발신번호여야 합니다') from exc
    return {'provider_url': f'sips:{domain}:{port}', 'caller_number': caller,
            'auth': {'type': 'digest', 'username': env['SIP_AUTH_ID'], 'password': env['SIP_PASSWORD']}}


def payload(number, instructions, greeting, env=None):
    """전화 상대용 세션. 사용자의 채팅 이력·도구는 싣지 않는다 — 소개와 상대 확인에 필요한 것만."""
    return {'session': {'store': False, 'audio': {'output': {'voice': VOICE}},
                        'delegation': {'type': 'client'}, 'instructions': instructions,
                        'input': [{'type': 'message', 'role': 'developer',
                                   'content': [{'type': 'input_text', 'text': greeting}]}]},
            'transport': {'type': 'sip', 'destination': e164(number), 'trunk': trunk(env)}}


def _scrub(text, env):
    for name in ('SIP_PASSWORD', 'SIP_AUTH_ID', 'OPENAI_API_KEY'):
        if env.get(name):
            text = text.replace(env[name], '[' + name + ']')
    return text[:300]


async def _call_model(client, headers, account):
    """발신 직전 계정의 정식 GPT-Live 대화 모델을 숫자 버전순으로 고른다. 목록 조회·해석 실패 시에만 기존 모델을 쓴다."""
    versions: dict[str, tuple[int, ...]] = {}
    try:
        response = await client.get('https://api.openai.com/v1/models', headers=headers, timeout=5)
        response.raise_for_status()
        rows = response.json()['data']
        if not isinstance(rows, list):
            raise TypeError
        ids = [row['id'] for row in rows if isinstance(row, dict) and isinstance(row.get('id'), str)]
        if rows and not ids:
            raise ValueError('모델 ID 누락')
        for model in ids:
            match = re.fullmatch(r'gpt-live-([0-9]+(?:\.[0-9]+)*)', model)
            if match:
                versions[model] = tuple(map(int, match[1].split('.')))  # path-ok: 모델 버전
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        versions = {FALLBACK_MODEL: ()}

    now = time.monotonic()
    for key, until in list(_rejected_until.items()):
        if until <= now:
            _rejected_until.pop(key, None)
    for model in sorted(versions, key=versions.__getitem__, reverse=True):
        if (account, model) not in _rejected_until:
            return model
    raise Rejected('현재 계정에서 전화에 사용할 수 있는 GPT-Live 대화 모델을 찾지 못했습니다')


async def submit(body, env=None, client=None):
    """접수를 한 번 요청하고 외부 세션 ID 를 돌려준다. 보내기 전 실패는 Rejected, 보낸 뒤의 불명은 SubmissionUnknown."""
    env = os.environ if env is None else env
    key = env['OPENAI_API_KEY']
    headers = {'Authorization': 'Bearer ' + key}
    account = hashlib.sha256(key.encode()).digest()
    own = client is None
    client = client or httpx.AsyncClient(timeout=httpx.Timeout(45, connect=10))
    try:
        model = await _call_model(client, headers, account)
        request = {**body, 'session': {**body['session'], 'model': model}}
        try:
            result = await client.post(LIVE, headers=headers, json=request)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise Rejected('OpenAI 음성 서버에 연결하지 못했습니다') from exc
        except httpx.HTTPError as exc:
            raise SubmissionUnknown('접수 응답을 받지 못했습니다') from exc
    finally:
        if own:
            await client.aclose()
    status = result.status_code
    if status in (200, 201):
        try:
            data = result.json()
            session_id, kind = data['session']['id'], data['transport']['type']
        except (KeyError, ValueError, TypeError) as exc:
            raise SubmissionUnknown('접수 응답을 해석하지 못했습니다') from exc
        if not isinstance(session_id, str) or not session_id or kind != 'sip':
            raise SubmissionUnknown('접수 응답이 SIP 세션이 아닙니다')
        return session_id
    try:
        error = result.json().get('error') or {}
        # 목록에는 SIP·목소리 호환 정보가 없다. 명시적 거절만 다음 통화에서 한 시간 제외한다.
        # 이 통화는 다른 모델로도 다시 발신하지 않는다.
        if status in (400, 403, 404, 422) and (
            error.get('code') in ('model_not_found', 'unsupported_model', 'model_not_supported')
            or error.get('param') in ('model', 'session.model')
            or (status in (400, 422) and error.get('param') in (
                'session.audio.output.voice', 'session.delegation', 'session.delegation.type', 'transport.type'))
        ):
            _rejected_until[account, model] = time.monotonic() + 3600
        detail = _scrub(str(error.get('code') or '') + ' ' + str(error.get('message') or ''), env).strip()
    except (ValueError, AttributeError):
        detail = ''
    if status == 504 or status >= 500 and status != 502:
        raise SubmissionUnknown(f'음성 서버 응답이 불명입니다 (HTTP {status})')
    reason = {401: 'OpenAI 키 인증에 실패했습니다', 403: 'GPT-Live 사용 권한을 확인해 주세요',
              429: 'OpenAI API 크레딧 또는 사용 한도를 확인해 주세요', 502: '회선 연결 설정에 실패했습니다'}.get(status)
    if 'token' in detail.lower() and 'instruction' in detail.lower():
        reason = '음성 세션 지시문은 공급자 한도 16,384 토큰 이하여야 합니다'
    raise Rejected((reason or f'발신 요청이 거절됐습니다 (HTTP {status})') + (': ' + detail if detail else ''))


def attach(session_id, env=None):
    env = os.environ if env is None else env
    return ATTACH.format(id=session_id), {'Authorization': 'Bearer ' + env['OPENAI_API_KEY']}


async def hangup(session_id, env=None, client=None):
    """종료를 요청한다. 실제 종료는 sideband 의 session.closed 로 관측한다."""
    env = os.environ if env is None else env
    own = client is None
    client = client or httpx.AsyncClient(timeout=15)
    try:
        result = await client.post(f'{LIVE}/{session_id}/hangup', headers={'Authorization': 'Bearer ' + env['OPENAI_API_KEY']})
        return not result.is_error
    except httpx.HTTPError:
        return False
    finally:
        if own:
            await client.aclose()
