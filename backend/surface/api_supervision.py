"""CLI의 감독 작업대·도구 경계. MCP 재진입도 같은 턴/같은 권한 문맥을 사용한다."""
import asyncio
import json

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()


class Request(BaseModel):
    agent_id: str
    task_id: str
    payload: dict = {}


def _with_display_window(result):
    """명령 봉투에 이 모델의 첫 표시 한도를 적는다 — MCP 경계가 셸 출력을 그 한도까지 그대로 보낸다.

    IBL 결과의 산문 표시와 같은 값이다(창/20 자, model_result_view.display_policy). 경계는 다른 프로세스라
    창을 모르고, 적지 않으면 셸 출력만 16,000자에서 파일 참조로 바뀐다.
    """
    if isinstance(result, dict) and result.get("shape") == "command":
        from model_result_view import display_policy
        result = {**result, "_display": {"max_chars": display_policy()["prose_chars"]}}
    return result


def dispatch(agent_id, task_id, payload, boundary=False, command=False):
    from supervision_bus import current
    from thread_context import snapshot, restore, set_current_agent_id
    supervisor = current(agent_id, task_id)
    if not supervisor:
        return {"active": False} if boundary else {"success": False, "error": "활성 감독 턴이 없습니다"}
    previous = snapshot()
    try:
        restore(supervisor.context)
        set_current_agent_id(agent_id)
        from providers.base import adopt_turn_token_ledger
        from model_call_context import adopt_call_context
        from episode_logger import trajectory_scope
        with adopt_turn_token_ledger(supervisor.owner, task_id), adopt_call_context(agent_id, task_id), \
                trajectory_scope(task_id=task_id, episode_id=getattr(supervisor, "episode_id", None)):
            if boundary:
                if payload.get("advice_only"):
                    with supervisor.lock:
                        return {"active": True, "advice": supervisor._take_language_advice()}
                return {"active": True, "instruction": supervisor.boundary(include_advice=False)}
            if command:
                # CLI 실행자의 셸(docs/BODY_HELD_COMMANDS_DESIGN_2026_11_17.md 4.6·4.8). 자기 Bash로 하던 일과
                # 같은 범위다: 승인 절차를 새로 걸지 않고, 사용자의 셸과 PATH로 돈다.
                if agent_id != supervisor.owner:
                    return {"success": False, "error": "이 턴의 실행자만 명령을 실행할 수 있습니다"}
                from execution_turn import adopt_session
                from providers.shell_door import door_of
                from research_context import library_only
                from system_tools import execute_tool
                # 활성 턴을 잇는다 — 이것이 없으면 명령이 턴 밖의 실행으로 보여 쓰기 경계가 걸리지 않는다.
                with adopt_session(agent_id, task_id) as binding:
                    if door_of(binding) != "body" or library_only():
                        return {"success": False, "error": "이 턴에는 몸의 셸이 열려 있지 않습니다"}
                    payload = {**payload, "approved": True, "_door": "cli"}
                    result = supervisor.run_tool("run_command", payload, lambda: execute_tool(
                        "run_command", payload, supervisor.project_path,
                        agent_id=agent_id, cancel_check=supervisor.cancelled))
                if isinstance(result, str):
                    try:
                        result = json.loads(result)
                    except ValueError:
                        return {"success": False, "error": result}
                return _with_display_window(result)
            return json.loads(supervisor.tool(payload))
    finally:
        restore(previous)


@router.post("/supervision")
async def bridge(req: Request):
    return await asyncio.to_thread(dispatch, req.agent_id, req.task_id, req.payload)


@router.post("/supervision/boundary")
async def boundary(req: Request):
    return await asyncio.to_thread(dispatch, req.agent_id, req.task_id, req.payload, True)


def situation_context(agent_id, task_id, channel='mcp', boundary_id=None, edited_file=None):
    """Read only; caller principal is preserved. No supervisor or remote polling required."""
    from thread_context import actor_context
    from execution_situation import current
    from situation_delivery import render
    with actor_context(agent_id=agent_id, task_id=task_id):
        situation = current()
        if situation is None:
            return {'active': False}
        channel = channel if channel in {'mcp', 'claude_hook'} else 'mcp'
        if channel == 'claude_hook' and isinstance(edited_file, str):
            situation.feedback('file_committed', path=edited_file)
        consumer = channel + ':' + agent_id
        if channel == 'mcp':
            # The CLI provider acknowledges an MCP delivery when its stream shows the tool result that
            # carried it, and forgets them all when the CLI compacts (situation_delivery.client_received,
            # client_history_lost). Until the first receipt this is a baseline; after it, only what changed.
            # Never a guessed ack: an unseen delivery leaves the cursor where it was.
            payload = situation.prepare(consumer, retained=situation.retained(consumer), compact=True)
        else:
            # Hook context has no observable receipt: a small standalone state every time.
            payload = situation.prepare(consumer, baseline=True, compact=True)
        context = render(payload) if payload else ''
        if payload:
            situation.persist('situation.context_prepared', channel=channel,
                              boundary_id=str(boundary_id)[:128] if boundary_id else None,
                              delivery_id=payload['delivery_id'],
                              context_utf8_bytes=len(context.encode('utf-8')),
                              receipt='unacknowledged')
        return {'active': True, 'context': context,
                'delivery': 'prepared; client receipt not acknowledged'}


@router.post('/situation')
async def situation(req: Request):
    return await asyncio.to_thread(situation_context, req.agent_id, req.task_id,
                                   req.payload.get('channel', 'mcp'), req.payload.get('boundary_id'),
                                   req.payload.get('edited_file'))


def turn_write(agent_id, task_id, phase, path):
    """CLI 실행자의 네이티브 편집(Edit·Write·MultiEdit·NotebookEdit)이 파일 도구와 같은 쓰기 관문을 지난다.

    훅이 편집 직전(before)·직후(after)에 부른다. 신원은 요청이 아니라 살아 있는 턴의 등록에서 온다 — 요청에
    실린 agent·task 가 활성 턴과 맞지 않으면 턴 밖의 호출로 판정한다(프로그램 경로는 거절).
    """
    import write_gate
    from execution_turn import adopt_session
    from thread_context import actor_context
    if not isinstance(path, str) or not path:
        return {'refusal': None}
    with adopt_session(agent_id, task_id) as binding:
        origin = 'user' if binding is not None and binding.owner_turn else ''
        with actor_context(agent_id=agent_id, task_id=task_id, origin=origin):
            if phase == 'after':
                write_gate.after([path])
                return {'recorded': binding is not None}
            refusal = write_gate.refusal(path)
            if refusal is None:
                write_gate.before(path)
            return {'refusal': refusal}


@router.post('/turn/write')
async def turn_write_route(req: Request):
    return await asyncio.to_thread(turn_write, req.agent_id, req.task_id,
                                   req.payload.get('phase'), req.payload.get('path'))


@router.post("/command")
async def command(req: Request):
    return await asyncio.to_thread(dispatch, req.agent_id, req.task_id, req.payload, command=True)
