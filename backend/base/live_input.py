"""주 실행의 모델 호출에 한정한 입력 경로. 관측 커서·도구 원문과 분리한다."""
import os
from copy import deepcopy

import execution_turn
import principal
import steer_inbox
import supervision_bus


class Route:
    def __init__(self, binding, run, call_id, path):
        self.binding, self.run, self.call_id, self.path = binding, run, call_id, path

    def cancelled(self):
        check = self.binding.cancel_check
        return not self.run.active() or self.binding.chart_closed or bool(check and check())

    def close(self):
        self.run.close(self)


def acquire(provider, call, path):
    b = execution_turn.current()
    if path == "api" and os.environ.get("INDIEBIZ_LIVE_API") == "0":
        return
    if (not b or b.principal != principal.current() or call.get('_provider') != id(provider)
            or call.get('role') not in ('execution', 'system_ai')
            or call.get('phase') not in ('execute', 'execution', 'system_ai')
            or call.get('parent_call_id') or b.chart_closed):
        return
    run = steer_inbox.current_run(b.agent, b.task)
    alias = getattr(provider, 'agent_id', '') or b.agent
    if not run or steer_inbox.current_run(alias, b.task) is not run:
        return
    route = Route(b, run, call['call_id'], path)
    if not route.cancelled() and run.claim(route):
        call['_live_input'] = route
        return route


def advice_enabled():
    return os.environ.get("INDIEBIZ_LIVE_ADVICE") != "0"


def current():
    from model_call_context import _call
    return (_call.get() or {}).get('_live_input')


def pending_user():
    route = current()
    return bool(route and route.path == 'api' and route.run.waiting())


class Receipt:
    def __init__(self, attempt, observation, restore):
        self.attempt, self.observation, self.restore = attempt, observation, restore

    def acknowledge(self):
        if self.restore:
            self.restore()
            self.restore = None
        if self.attempt:
            self.attempt.mark('provider_accepted', evidence='response_started')
            self.attempt.mark('delivered', evidence='request_with_response')
            self.attempt = None
        if self.observation:
            self.observation.acknowledge()
            self.observation = None


def _tool(message, shape):
    if shape == 'gemini':
        return next((p.function_response.response for p in reversed(message.parts or [])
                     if getattr(p, 'function_response', None)), None)
    if shape == 'gemini_http':
        return next((p['functionResponse']['response'] for p in reversed(message.get('parts', []))
                     if 'functionResponse' in p), None)
    if message.get('role') == 'tool':
        return message
    blocks = message.get('content')
    if isinstance(blocks, list):
        return next((p for p in reversed(blocks) if isinstance(p, dict)
                     and p.get('type') == 'tool_result'), None)


def prepare(messages, provider, shape, observation, index):
    route = current()
    if not route or route.path != 'api' or route.cancelled():
        return observation
    attempt = route.run.reserve(route)
    original = messages[:]
    try:
        restore = None
        target = messages[index] if index >= 0 and index < len(messages) else None
        if attempt:
            text = attempt.text
            if shape == 'gemini':
                types = provider._genai_types
                messages.append(types.Content(role='user', parts=[types.Part.from_text(text=text)]))
            elif shape == 'gemini_http':
                messages.append({'role': 'user', 'parts': [{'text': text}]})
            elif target and _tool(target, shape) is not None and target.get('role') == 'user':
                target = messages[index] = deepcopy(target)
                target['content'].append({'type': 'text', 'text': text})
            else:
                messages.append({'role': 'user', 'content': text})
        controller = supervision_bus.current(*route.run.key)
        if target and controller and advice_enabled() and _tool(target, shape) is not None:
            with controller.lock:
                notice = controller._take_language_advice(attached=True)
            if notice:
                model_copy = deepcopy(target)
                box = _tool(model_copy, shape)
                advice = notice['instruction']
                if shape.startswith('gemini'):
                    box['supervisor_advice'] = advice
                elif isinstance(box.get('content'), list):
                    box['content'].append({'type': 'text', 'text': advice})
                else:
                    box['content'] = str(box.get('content', '')) + '\n' + advice
                messages[index] = model_copy
                controller.log('instruction.reserved', role='harness', instruction_id=notice['id'],
                               call_id=route.call_id, route='api')

                def restore():
                    if index < len(messages) and messages[index] is model_copy:
                        messages[index] = target
                    controller.log('instruction.provider_accepted', role='harness', instruction_id=notice['id'])
        if attempt or restore:
            from model_request_budget import check, payload_text
            check(provider, payload_text({'messages': messages, 'tools': provider.tools,
                                          'system': provider.system_prompt}))
            if route.cancelled():
                raise RuntimeError('추가 지시 전송 전 실행 중단')
            return Receipt(attempt, observation, restore)
        return observation
    except Exception:
        messages[:] = original
        if attempt:
            attempt.mark('released')
        raise
