"""회원 기기의 재생 회신과 단일 실행 결과를 대조한다."""
import json

from voice_message import CONTROL_REPLIES


def media_reply(payload, raw, reports):
    """모델이 한 동작으로 끝내도록 지정하고 실제 브라우저도 확인한 경우만."""
    from common.expression_parser import parse, Fault
    if len(reports) != 1 or payload.get('check'):
        return
    if str(payload.get('code') or '').lstrip().startswith('$checked:'):
        from system_tools_ibl import _resolve_checked_code
        payload, error = _resolve_checked_code(payload)
        if error:
            return
    if set(payload) - {'code', 'edition', 'inputs', 'check'}:
        return
    try:
        result = json.loads(raw) if isinstance(raw, str) else raw
        if (not isinstance(result, dict) or result.get('success') is not True or result.get('error')
                or result.get('executed') is not True or result.get('source_complete') is not True
                or result.get('run_status') != 'completed'):
            return
        statements = parse(payload.get('code') or '').data['statements']
    except (ValueError, KeyError, TypeError, Fault):
        return
    if len(statements) != 1 or statements[0].kind != 'call':
        return
    call = statements[0].data
    params = call['params']
    if (call.get('body') or not params or params.kind != 'record' or set(params.data) != {'fields'}
            or any(v.kind not in ('literal', 'ref') for v in params.data.get('fields', {}).values())):
        return
    action, playing, title = reports[0]
    if action == 'stop' and playing is False:
        return CONTROL_REPLIES[action]
    if action == 'play' and playing is True:
        return f'재생을 시작했어요. {title}'.strip()
    if action == 'volume' and playing is True:
        return CONTROL_REPLIES[action]


def direct_control(message, state, request):
    """대화창 턴의 기존 인증·기기·취소 경계와 실제 재생 회신을 그대로 사용한다."""
    import member_activity
    from member_bridge import home_served
    from voice_message import playback_control

    event = state.get('on_event')
    command = playback_control(message)
    if not (command and getattr(event, 'track_receipt', False) and getattr(event, 'turn_id', '')
            and home_served(state['device_id'])):
        return
    action = command['action']
    base = state['audit_base']
    audit = member_activity.start_action(base, state['task_id'], 'media ' + action)
    status = 'failed'
    try:
        result = request({'op': 'media', **command})
        expected = action in ('resume', 'volume')
        if (result.get('success') is not True or result.get('playing') is not expected
                or state['cancel'].is_set()):
            return {'error': result.get('error') or '기기에서 재생 상태를 확인하지 못했어요.'}
        status = 'completed'
        return {'final': CONTROL_REPLIES[action],
                'tool_calls': [{'name': 'media', 'input': command, 'result': result}]}
    finally:
        member_activity.finish_action(base, audit, status)
