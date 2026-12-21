"""Claude Code 네이티브 도구 실행 직전의 감독 지시 전달과 편집의 쓰기 관문. stdout는 훅 프로토콜 자리다."""
import json
import os
import sys
import urllib.request

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import boot_paths  # noqa: E402,F401

SITUATION_URL = 'http://127.0.0.1:8765/ibl/situation'
WRITE_URL = 'http://127.0.0.1:8765/ibl/turn/write'
EDIT_TOOLS = ('Edit', 'Write', 'MultiEdit', 'NotebookEdit')


def check(advice_only=False):
    if os.environ.get("INDIEBIZOS_SUPERVISED") != "1":
        return None
    payload = {"agent_id": os.environ.get("INDIEBIZOS_AGENT_ID", ""),
               "task_id": os.environ.get("INDIEBIZOS_TASK_ID", ""), "payload": {"advice_only": advice_only}}
    req = urllib.request.Request("http://127.0.0.1:8765/ibl/supervision/boundary",
                                 data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=2 if advice_only else 220) as response:
        result = json.load(response)
    if advice_only:
        return (result.get("advice") or {}).get("instruction", "")
    if not result.get("active"):
        return "감독 턴이 종료됐습니다. 더 실행하지 말고 현재 결과로 마무리하세요."
    if result.get("instruction"):
        return "[의식 개입 — 이 도구는 아직 실행되지 않았습니다] " + json.dumps(result["instruction"], ensure_ascii=False)
    return None


def edit_target(tool):
    """네이티브 편집 도구가 쓰려는 파일의 절대 경로. 편집 도구가 아니면 None."""
    if not isinstance(tool, dict) or tool.get('tool_name') not in EDIT_TOOLS:
        return None
    params = tool.get('tool_input') or {}
    path = params.get('file_path') or params.get('notebook_path')
    if not isinstance(path, str) or not path:
        return None
    return path if os.path.isabs(path) else os.path.join(tool.get('cwd') or os.getcwd(), path)


def turn_write(phase, path):
    payload = {'agent_id': os.environ.get('INDIEBIZOS_AGENT_ID', ''),
               'task_id': os.environ.get('INDIEBIZOS_TASK_ID', ''),
               'payload': {'phase': phase, 'path': path}}
    req = urllib.request.Request(WRITE_URL, data=json.dumps(payload).encode(),
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=60) as response:
        return json.load(response)


def write_refusal(tool):
    """네이티브 편집이 파일 도구와 같은 쓰기 관문을 지난다. 거절이면 그 문장(편집은 실행되지 않는다)."""
    path = edit_target(tool)
    if not path:
        return None
    try:
        return turn_write('before', path).get('refusal')
    except Exception as exc:
        return f'Error: 쓰기 관문을 확인하지 못해 이번 편집은 실행하지 않았습니다: {type(exc).__name__}'


def with_advice(context):
    try:
        return "\n".join(filter(None, (context, check(advice_only=True))))
    except Exception:
        return context


def main():
    if '--post' in sys.argv:
        try:
            payload = json.load(sys.stdin)
            path = edit_target(payload)
            if path:
                try:
                    turn_write('after', path)
                except Exception:
                    pass  # 기록이 빠진 경로는 [self:patch]{op:"status"} 에서 주인 불확실로 보인다
            context = with_advice(situation_context(payload))
            if context:
                print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PostToolUse',
                                                         'additionalContext': context}}, ensure_ascii=False))
        except Exception:
            pass  # A completed edit cannot be rejected or retried by a diagnostics hook.
        return 0
    try:
        instruction = check()
    except Exception as exc:
        instruction = f"감독 통로를 확인하지 못해 이번 도구는 실행하지 않았습니다: {type(exc).__name__}"
    if instruction:
        sys.stderr.write(instruction + "\n")
        return 2
    try:
        payload = json.load(sys.stdin)
        refusal = write_refusal(payload)
        if refusal:
            sys.stderr.write(refusal + "\n")
            return 2
        context = with_advice(situation_context(payload))
        output = context_output(payload, context)
        if payload.get('tool_name') == 'Bash':
            from command_preflight import check as precheck, blocked, rejection
            params = (output or {}).get('hookSpecificOutput', {}).get('updatedInput', payload['tool_input'])
            # Bash is a tool name, not evidence of bash vs zsh. Only an explicit
            # runtime selection can be checked without guessing the CLI's default.
            executable = os.environ.get('CLAUDE_CODE_SHELL')
            from pathlib import Path
            if (executable and Path(executable).name in ('bash', 'zsh', 'bash.exe', 'zsh.exe')
                    and Path(executable).is_file() and os.access(executable, os.X_OK)):
                report = precheck([executable, '-c', params['command']], cwd=payload.get('cwd'))
                if blocked(report):
                    sys.stderr.write(json.dumps(rejection(report), ensure_ascii=False) + '\n')
                    return 2
            else:
                output = output or {'hookSpecificOutput': {'hookEventName': 'PreToolUse'}}
                previous = output['hookSpecificOutput'].get('additionalContext', '')
                output['hookSpecificOutput']['additionalContext'] = previous + '\nshell preflight: unsupported (CLI runtime not explicitly selected)'
    except (ValueError, TypeError) as exc:
        sys.stderr.write(f"도구 입력을 확인하지 못해 실행하지 않았습니다: {type(exc).__name__}\n")
        return 2
    if output:
        print(json.dumps(output, ensure_ascii=False))
    return 0


def situation_context(tool=None):
    if os.environ.get('INDIEBIZOS_SITUATION') != '1':
        return ''
    try:
        payload = {'agent_id': os.environ.get('INDIEBIZOS_AGENT_ID', ''),
                   'task_id': os.environ.get('INDIEBIZOS_TASK_ID', ''),
                   'payload': {'channel': 'claude_hook',
                               'boundary_id': (tool or {}).get('tool_use_id'),
                               'edited_file': ((tool or {}).get('tool_input') or {}).get('file_path')
                                   if (tool or {}).get('hook_event_name') == 'PostToolUse'
                                   and (tool or {}).get('tool_name') in ('Edit', 'Write', 'MultiEdit') else None}}
        req = urllib.request.Request(SITUATION_URL,
            data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=10) as response:
            return json.load(response).get('context', '')
    except Exception:
        return ''  # Missing context is not permission to cancel or repeat an already completed tool.


def context_output(payload, context=''):
    output = shell_input(payload)
    if context:
        output = output or {'hookSpecificOutput': {'hookEventName': 'PreToolUse'}}
        output['hookSpecificOutput']['additionalContext'] = context
    return output


def shell_input(payload):
    """Bash의 마지막 파이프에서 앞 명령 실패를 보존한다. 실행/재시도는 CLI 소유다.

    PreToolUse updatedInput은 전체 입력을 교체하므로 나머지 필드를 보존한다.
    permissionDecision을 주지 않아 변경된 명령도 기존 권한 검사를 거친다.
    set -e는 쓰지 않는다. 명시적인 || 복구와 셸 제어 흐름은 원문대로다.
    """
    if not isinstance(payload, dict):
        raise ValueError("invalid hook payload")
    if payload.get("tool_name") != "Bash":
        return None
    params = payload.get("tool_input")
    if not isinstance(params, dict) or not isinstance(params.get("command"), str):
        raise ValueError("invalid Bash input")
    prefix = "set -o pipefail\n"
    command = params["command"]
    if not command.strip() or command.startswith(prefix):
        return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
            "updatedInput": {**params, "command": prefix + command}}}


if __name__ == "__main__":
    raise SystemExit(main())
