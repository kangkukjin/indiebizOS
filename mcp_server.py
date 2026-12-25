"""IndieBiz OS MCP Server — CLI 제공자와 외부 MCP 클라이언트의 공통 IBL 실행 경계.

외부 사용 (Claude Desktop): project_path를 호출 시 명시.
내부 사용 (indiebizOS가 spawn한 CLI 제공자): INDIEBIZOS_PROJECT_PATH env로 기본값 주입.
"""
import json
import os
import re
import sys
import uuid
import urllib.request
from typing import Annotated, Optional, List, Literal

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend"))
import boot_paths  # noqa: E402,F401

import anyio
from mcp.server.fastmcp import FastMCP, Context
from mcp.types import ToolAnnotations
from pydantic import Field
from reframe import TOOL_SCHEMA as REFRAME_SCHEMA
from clue_memory import schema as clue_schema
from result_read_contract import read_result_schema, is_observation_request

ChartDelta = Annotated[dict, Field(json_schema_extra=REFRAME_SCHEMA["input_schema"]["properties"]["chart"])]
ResultRead = Annotated[dict, Field(json_schema_extra=read_result_schema())]

mcp = FastMCP("indiebiz")
_STDIO_SESSION = uuid.uuid4().hex
BASE = os.environ.get("INDIEBIZOS_BACKEND_URL", "http://localhost:8765")
# 내부 spawn 시 부모(indiebizOS)가 현재 작업 컨텍스트의 project_path를 env로 주입
DEFAULT_PROJECT_PATH = os.environ.get("INDIEBIZOS_PROJECT_PATH", ".")
# 내부 spawn 시 부모가 이 에이전트의 신원(agent_id)을 env로 주입.
# channel_send/read의 발신 신원 게이트에 사용된다. 외부(Claude Desktop) 사용 시엔 없음 → 신원 없음.
DEFAULT_AGENT_ID = os.environ.get("INDIEBIZOS_AGENT_ID", "")
# 내부 spawn 시 부모가 현재 태스크 ID를 env로 주입 (시스템 AI 위임 체인).
# threading.local 컨텍스트가 재진입 /ibl/execute 스레드에 없으므로 payload로 복원한다.
DEFAULT_TASK_ID = os.environ.get("INDIEBIZOS_TASK_ID", "")
# 태스크 출처('user'=사람의 직접 명령) — task_id 와 같은 부류. 쓰기 관문 원장(write_ledger)
# 행위자·자기수정 게이트의 축이라 재진입에서도 끊기면 안 된다 (2026-08-21).
DEFAULT_TASK_ORIGIN = os.environ.get("INDIEBIZOS_TASK_ORIGIN", "")
# 궤적 신원(부모 에피소드·부모 run) — task_id 와 같은 부류 (2026-08-29 척추).
# contextvar 는 프로세스 경계를 못 건너므로 부모(claude_code 프로바이더)가 env 로 주입,
# payload 로 복원해 재진입 실행의 사건이 부모 에피소드에 실리게 한다.
DEFAULT_EPISODE_ID = os.environ.get("INDIEBIZOS_EPISODE_ID", "")
DEFAULT_PARENT_RUN_ID = os.environ.get("INDIEBIZOS_PARENT_RUN_ID", "")

# ── 신원 주입: 두 전송 경로 대응 ──────────────────────────────────────────
# stdio  : 부모가 매 spawn 마다 env(INDIEBIZOS_*)로 주입 → 위 DEFAULT_* 가 그 값.
# http(/mcp): 단일 공유 인스턴스라 env 로는 per-call 신원을 못 실음 → 매 요청 HTTP 헤더로 받는다.
#   부모(claude_code 프로바이더)가 spawn 마다 config 헤더(X-IndieBiz-Agent-Id/-Project-Path)를 실어 보낸다.
# 우선순위: 명시 인자 > HTTP 헤더 > env 기본값. (헤더가 없으면 stdio 동작 그대로 = 하위호환.)
_HDR_AGENT = "x-indiebiz-agent-id"
_HDR_PROJECT = "x-indiebiz-project-path"
_HDR_TASK = "x-indiebiz-task-id"
_HDR_ORIGIN = "x-indiebiz-task-origin"
_HDR_EPISODE = "x-indiebiz-episode-id"
_HDR_PARENT_RUN = "x-indiebiz-parent-run-id"


def _http_identity(ctx):
    """HTTP 마운트 경로면 요청 헤더에서 (agent_id, project_path, task_id, origin)을 꺼낸다.
    stdio(요청 없음)면 (None,)*4 → 호출부가 env 기본값으로 폴백.

    ★HTTP 헤더는 ASCII 전용이라, 한글 agent_id("홈페이지")·프로젝트 경로는 퍼센트 인코딩으로
    실어 보낸다(프로바이더가 quote) → 여기서 unquote. ASCII 값은 unquote no-op."""
    from urllib.parse import unquote
    try:
        req = ctx.request_context.request if ctx is not None else None
        if req is not None:
            return (unquote(req.headers.get(_HDR_AGENT) or "") or None,
                    unquote(req.headers.get(_HDR_PROJECT) or "") or None,
                    unquote(req.headers.get(_HDR_TASK) or "") or None,
                    unquote(req.headers.get(_HDR_ORIGIN) or "") or None)
    except Exception:
        pass
    return (None, None, None, None)


def _http_trajectory(ctx):
    """HTTP 마운트 경로의 궤적 신원(episode_id, parent_run_id) — _http_identity 와 한 부류.
    stdio(요청 없음)면 (None, None) → 호출부가 env 기본값으로 폴백."""
    from urllib.parse import unquote
    try:
        req = ctx.request_context.request if ctx is not None else None
        if req is not None:
            return (unquote(req.headers.get(_HDR_EPISODE) or "") or None,
                    unquote(req.headers.get(_HDR_PARENT_RUN) or "") or None)
    except Exception:
        pass
    return (None, None)


def _trim_for_agent(raw: str, actions: int = 1) -> str:
    """최종 반환값을 보존하며 전달 예산에 맞춘다. 초과하면 중간 실행 기록부터 접는다."""
    budget = _agent_budget_chars(actions)
    from ibl_envelope import display_delivery_budget
    from ibl_result_transport import fit_tool_result
    display_budget = display_delivery_budget(raw, budget)
    if display_budget > budget:
        from common.spill import DISPLAY_MCP_OUTPUT_TOKENS
        budget = min(display_budget, _host_cap_chars(DISPLAY_MCP_OUTPUT_TOKENS))
    return fit_tool_result(raw, budget)


# 에이전트에게 줄 응답의 크기 예산(문자) — 2026-09-04 개정: 고정 24,000자 → **프로바이더 규칙과
# 같은 식**. in-process 프로바이더(anthropic/openai/ollama)는 액션당 MAX_TOOL_RESULT_LENGTH=16,000자
# × 문장의 액션 수로 자른다. 이 MCP 경계만 문장 크기와 무관한 24K 고정이라, 세 파일을 `&` 로 한
# 문장에 읽으면(실측 31,909자) 잘리고 에이전트가 파일을 하나씩 다시 읽었다(ep2800: 재읽기 4왕복).
# 그 뒤 에이전트는 큰 문장을 쓰면 벌 받는다는 걸 학습해 1액션 문장 60~75% 로 굳었다.
# 상한은 호스트 CLI 자체 한도(MAX_MCP_OUTPUT_TOKENS, 기본 25,000토큰 — 2.1.258 바이너리 실측) ×
# 실봉투 1.6자/토큰(실측 31,715자=19,425토큰). 호스트가 자기 한도로 구조 무지 절단을 하기 *전에*
# 여기서 원문 참조를 보존하는 구조 축약을 하는 것이 이 경계의 남은 역할이다 — 더 좁게 조이지 않는다.
# 큰 데이터를 줄이는 일은 언어(table:take/select/brief 등 원샷 낱말)의 몫이지 경계의 몫이 아니다.
_PER_ACTION_CHARS = 16_000          # = providers.*.MAX_TOOL_RESULT_LENGTH (test_agent_boundary_budget 이 동율 고정)
_HOST_MCP_TOKENS_DEFAULT = 25_000   # claude CLI MAX_MCP_OUTPUT_TOKENS 기본값
_CHARS_PER_TOKEN = 1.6              # 한글·JSON 혼합 실봉투 실측


# 호스트(Claude Code)가 결과를 파일로 떨구는 문턱. 선언이 없는 도구는 결과가 50,000자를 넘으면 본문 대신
# 앞 2KB와 파일 경로만 모델에 준다(<persisted-output>). MAX_MCP_OUTPUT_TOKENS 와는 따로 도는 검사라 그 값을
# 올려도 바뀌지 않는다. 도구 정의의 _meta["anthropic/maxResultSizeChars"] 로 도구마다 올린다(상한 500,000).
# 2026-12-24: 첫 표시를 창에 맞춰 50,000자로 올린 날부터 꽉 찬 결과(봉투·실행 상황·이스케이프를 더해
# 52,000~59,000자)가 모두 파일로 떨어졌고, 실행자는 그 파일을 셸로 읽었다(그날 세 턴에서 10건).
# 호스트는 직렬화한 결과로 재므로 이 경계가 내보내는 최대 글자(AUTO_SPILL_THRESHOLD)의 두 배를 선언한다.
from common.spill import AUTO_SPILL_THRESHOLD as _DELIVERY_MAX_CHARS  # noqa: E402
_HOST_RESULT_CHARS = 2 * _DELIVERY_MAX_CHARS
_RESULT_META = {"anthropic/maxResultSizeChars": _HOST_RESULT_CHARS}


def _host_cap_chars(default_tokens: int = _HOST_MCP_TOKENS_DEFAULT) -> int:
    """호스트 CLI 의 MCP 결과 한도(토큰)를 문자로 — env 로 올리면 여기도 따라 올라간다."""
    try:
        tokens = int(os.environ.get("MAX_MCP_OUTPUT_TOKENS") or 0)
    except ValueError:
        tokens = 0
    if tokens <= 0:
        tokens = default_tokens
    return int(tokens * _CHARS_PER_TOKEN)


def _agent_budget_chars(actions: int = 1) -> int:
    """문장의 액션 수에 비례, 호스트 한도 이하. 액션 0·음수는 1 로."""
    n = max(1, int(actions or 1))
    return min(_PER_ACTION_CHARS * n, _host_cap_chars())


_ACTION_HEAD_RE = re.compile(r"\[[a-z_]+:[a-z_]+\]")


def _count_actions(code: str) -> int:
    """IBL 코드의 액션 머리 수(문자열 안 머리는 과계수될 수 있으나 그건 예산을 넓힐 뿐)."""
    return max(1, len(_ACTION_HEAD_RE.findall(code or "")))


# 이미지 계약은 모델 미리보기·네이티브·MCP가 같은 코어를 사용한다.
from image_envelopes import harvest_images as _harvest_images_for_mcp


# 반복 관측은 백엔드의 실행 수명에서 직결 경로와 함께 관리한다.
# MCP는 반환된 사실 통지를 나르며 프로세스 전역 호출 체인을 만들지 않는다.
import sys as _sys
_sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend", "base"))

# 표면 대기 상한은 backend/common/spill.py 가 소유한다(클라이언트 벽과 짝인 수라 한 곳에서만
# 정해져야 한다 — 여기서 따로 적으면 벽과 어긋나도 아무도 모른다). spill 은 stdlib 뿐이라
# 얇게 끌어와도 이 서버의 가벼움을 해치지 않는다.
_sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend"))
from common.spill import TICKET_MAX_WAIT_S as _MAX_WAIT_S  # noqa: E402


def _post_backend(path: str, payload: dict, timeout: int) -> str:
    """백엔드 REST 로의 blocking HTTP POST. 반드시 워커 스레드에서 부를 것.

    ★이벤트 루프에서 직접 부르면 안 된다: FastMCP 는 동기 툴을 루프 위에서 그대로
    실행하는데, HTTP 마운트(/mcp)일 때 이 서버는 백엔드와 *같은 프로세스·같은 루프*라
    자기가 막은 루프가 처리해야 할 /ibl/execute 응답을 기다리는 자기 교착이 된다
    (모든 호출이 urllib timeout 까지 동결 — 라이브 검증에서 실측 120초). stdio 는
    별도 프로세스라 우연히 무사했을 뿐, 같은 이유로 blocking 은 스레드로 뺀다.
    """
    payload = dict(payload)
    # HTTP MCP shares a server process, so the caller's live parent belongs to
    # this request, not the server environment. Every tool uses this transport.
    try:
        request = mcp.get_context().request_context.request
        request_parent = request.headers.get("x-runtime-parent") if request else None
    except (AttributeError, LookupError, ValueError):
        request_parent = None
    parent = (payload.pop("_runtime_parent", None) or request_parent
              or os.environ.get("INDIEBIZ_RUNTIME_PARENT"))
    headers = {"Content-Type": "application/json"}
    if parent:
        headers["X-Runtime-Parent"] = parent
    data = json.dumps(payload).encode()
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode()
    except urllib.error.HTTPError as e:
        return json.dumps({"error": e.read().decode()})
    except Exception as e:
        # ★타임아웃은 다른 실패와 다른 사건이다(F51-1): 실행은 백엔드에서 계속 돌고
        #   결말 봉투는 티켓으로 남는다. 뭉개면 호출자가 "실행이 죽었다"로 오독한다.
        #   read 타임아웃=TimeoutError(socket.timeout), connect 타임아웃=URLError(reason=...).
        _reason = getattr(e, "reason", None)
        if isinstance(e, TimeoutError) or isinstance(_reason, TimeoutError):
            return json.dumps({"error": "timed out", "_surface_timeout": True,
                               "_timeout_s": timeout})
        return json.dumps({"error": str(e), "_transport_error": True})


def _surface_timeout_envelope(ticket: str, timeout_s: int) -> str:
    """표면 대기가 끊겼을 때의 정직한 봉투(F51-1) — '죽었다'가 아니라 '기다림이 끝났다'.

    실행은 백엔드에서 계속 돌고, 최종 봉투는 티켓(data/spill/, 24h)으로 남는다.
    회수는 유한 대기의 반복이라 어떤 길이의 실행도 덮는다."""
    return json.dumps({
        "success": False, "surface_timeout": True, "ticket": ticket,
        "error": (f"표면 대기({timeout_s}초)가 실행보다 먼저 끝났습니다 — 실행은 백엔드에서 "
                  "계속 돌고 있고, 결과 봉투는 잃지 않습니다."),
        "note": (f'회수: execute_ibl{{code: "", recover: "{ticket}", wait: {_MAX_WAIT_S}}} — wait 초 '
                 f"동안 결말을 기다렸다가 돌려줍니다(≤{_MAX_WAIT_S}, 생략하면 즉답). 완료면 원 "
                 "봉투가, 아직 돌고 있으면 진행 상태(마지막 움직임 시각 포함)가 옵니다(보관 24h). "
                 "★셸 sleep 으로 기다리지 말 것 — 그 자리는 이 wait 가 맡는다."),
    }, ensure_ascii=False)


# A transport wait may expire; it is not a model-visible business result.
_RPC_WAIT_S = 30


def _execute_until_complete(payload, ticket, cancel_check, *, path="/ibl/execute"):
    import time
    from completion_lease import TRANSPORT_LOSS_S, pulse
    from tool_completion import (DeferredToolResult, CompletionState,
                                 CompletionWaitError, await_completion, observe_wait)
    channel = payload.get("completion_channel", "")
    pulse(channel, ticket)
    raw = _post_backend(path, payload, _RPC_WAIT_S)
    def decode(value):
        try:
            return json.loads(value) if isinstance(value, str) else value
        except (ValueError, TypeError):
            return None
    first = decode(raw)
    if not (isinstance(first, dict) and
            (first.get("_surface_timeout") or first.get("_transport_error"))):
        return raw
    unavailable_since = time.monotonic()

    def poll(seconds):
        nonlocal unavailable_since
        result = _post_backend("/ibl/recover", {"ticket": ticket, "wait": seconds}, seconds + 5)
        value = decode(result)
        terminal = isinstance(value, dict) and value.get('_recovered_from_ticket') == ticket
        unavailable = not terminal and (not isinstance(value, dict) or
            value.get('transient') or value.get('_surface_timeout') or value.get('_transport_error'))
        if unavailable:
            if unavailable_since is None:
                unavailable_since = time.monotonic()
            if time.monotonic() - unavailable_since >= TRANSPORT_LOSS_S:
                raise CompletionWaitError(ticket, 'transport_unavailable')
        else:
            unavailable_since = None
        pending = not terminal and (unavailable or value.get('status') == 'running')
        # This renews the local waiter lease, not the business progress timestamp.
        pulse(channel, ticket)
        if isinstance(value, dict) and value.get('status') in ('unknown', 'invalid', 'unreadable', 'interrupted'):
            value = {**value, 'ticket': ticket}
            result = json.dumps(value, ensure_ascii=False)
        return CompletionState(not pending, result,
                               value.get('progress') if isinstance(value, dict) else None)
    try:
        return await_completion(DeferredToolResult(ticket, poll), cancel_check=cancel_check,
                                notify=observe_wait)
    except CompletionWaitError as exc:
        return json.dumps({**exc.result, 'ticket': ticket}, ensure_ascii=False)


@mcp.tool(meta=_RESULT_META)
async def execute_ibl(code: str, project_path: str = "",
                      resume: Optional[dict] = None,
                      reuse: Optional[dict] = None,
                      budget: Optional[dict] = None,
                      code_edits: Optional[List[dict]] = None,
                      recover: Optional[str] = None,
                      wait: float = 0,
                      check: bool = False,
                      describe: Optional[List[str]] = None,
                      read_result: Optional[ResultRead] = None,
                      edition: Optional[int] = None,
                      value_protocols: Optional[List[str]] = None,
                      function_refs: Optional[List[dict]] = None,
                      attention: Optional[List[str | dict]] = None,
                      composition: Optional[str] = None,
                      completion: Optional[List[dict]] = None,
                      repair: Optional[dict] = None,
                      inputs: Optional[dict] = None,
                      ctx: Context = None,
                      origin: Optional[Literal["training"]] = None):
    # ★반환 타입 주석 없음이 의도: str 로 못박으면 FastMCP 구조화 출력 검증이
    # 이미지 블록 리스트와 실패의 CallToolResult 반환을 거부한다.
    """현재 IBL로 코드를 작성·검사·실행합니다. 기본은 명시 값·함수 문법입니다.

    주 교재: read_guide(query="ibl_composition.md"). 함수는 [def:f]($x){return $x},
    반복은 목록 >> [table:each]{parallel:4}{return $it}, 조건은 Bool 식입니다.
    결과는 value이며 목록은 목록 그대로입니다. 필요한 도구 계약은 code="",
    describe=["node:action"] 또는 ["fn:이름"]으로 조회합니다. code와 describe를 함께 주면
    계약 조회 성공 후 코드를 한 번 실행하고 descriptions를 덧붙입니다. 긴 프로그램은 check=True로 먼저 검사합니다.
    검사를 통과하면 반환된 execute_args.code("$checked:…")를 code에 그대로 넣어 원문을 다시 적지 않고 실행합니다.
    issues의 location/call_path/hint로 오류를 모아 고친 뒤 전체를 재검사합니다.
    거절된 긴 프로그램은 원문을 다시 적지 않습니다. 반환된 revise_args.code("$rejected:…")를 code에 넣고
    code_edits=[{old, new}]로 고칠 조각만 보냅니다(old는 원문에 한 번 나오는 글, 여러 곳이면 all:true).
    warnings는 의도를 확인하며 incomplete는 실행 중 검사할 경계가 있다는 뜻입니다.

    작업 전제를 직접 조회하고 단계마다 선택. 생략 시 유지(기본 결과 근거), [] 해제. 액션명 또는 {action,match:{id},fields:["time"],before:["self:write"]}로 변경 시 멈출 쓰기 지정. 읽기 전용 후보 재선별 rows,where는 task_receipts.md 참고.
    inputs는 이름→값 객체입니다. 문자열 안의 $이름은 치환하지 않습니다.
    이전 호출의 변수는 자동 상속하지 않습니다. 큰 본문은 저장 파일을 self:read로
    읽어 .text를 전달하고, 일반 데이터는 inputs로 받습니다.
    read_result는 result_ref.read_args를 그대로 사용해 저장된 값·증거를 읽습니다.
    페이지는 next_read를 따르고 읽기 위해 원래 실행을 반복하지 않습니다.
    recover는 이전 실행의 ticket을 회수하며 wait는 유한 대기 시간입니다.
    실행 중인 작업을 다시 시작하지 말고 반환된 작업 ID·티켓을 사용합니다.
    이미지 블록은 호스트의 이미지 출력으로 전달하며 base64로 쪼개 읽지 않습니다.

    origin="training"은 이번 실행과 하위 실행을 훈련 출처로 기록합니다. 생략하면 부모
    요청의 출처를 상속합니다. 출처 표식은 외부 효과 격리나 수리 권한을 부여하지 않습니다.
    recover는 기존 실행을 조회하므로 그 실행의 출처를 변경하지 않습니다.

    project_path를 비우면 현재 프로젝트를 사용합니다. 실행은 판본 2만 지원합니다.
    작성 요청의 기본 형식은 edition:2입니다.
    resume={run_id}는 동일한 현재 프로그램의 실행 영수증으로 재개합니다.
    reuse={run_id}는 고친 프로그램에서 이전 실행의 같은 읽기·선언 모델 호출(액션·인자·구현·모델 설정 동일)의 성공 영수증을 재사용합니다.
    reuse={run_id,models:false}면 모델만 새로 판단합니다.
    inputs 값 자리의 {"$ref": result_ref.id, "path": [...]}는 저장된 결과를 복사 없이 전달합니다.
    """
    from ibl_request_contract import project_execution_options
    execution_options = project_execution_options(locals())
    # ctx 는 FastMCP 가 자동 주입(모델에 노출 안 됨). HTTP 경로면 헤더에서 신원을 꺼낸다.
    if origin is not None and origin != "training":
        raise ValueError('origin은 "training" 또는 생략만 허용합니다.')
    h_agent, h_project, h_task, h_origin = _http_identity(ctx)
    effective_path = project_path or h_project or DEFAULT_PROJECT_PATH
    agent_id = h_agent or DEFAULT_AGENT_ID
    task_id = h_task or DEFAULT_TASK_ID
    effective_origin = origin or h_origin or DEFAULT_TASK_ORIGIN
    from ibl_edition import authoring_request
    payload = authoring_request(execution_options)
    payload["project_path"] = effective_path
    if agent_id:
        payload["agent_id"] = agent_id  # 신원이 있을 때만 전달 (없으면 현 동작 그대로)
    if task_id:
        payload["task_id"] = task_id  # 태스크 컨텍스트 복원 (시스템 AI cross 위임 체인)
    if effective_origin:
        payload["origin"] = effective_origin  # 태스크 출처 복원 — 원장 행위자·자기수정 게이트 축
    # 궤적 신원 복원(2026-08-29 척추) — 이 실행을 부모 에피소드의 자식 run 으로 잇는다
    h_epi, h_prun = _http_trajectory(ctx)
    episode_id = h_epi or DEFAULT_EPISODE_ID
    parent_run_id = h_prun or DEFAULT_PARENT_RUN_ID
    if episode_id:
        try:
            payload["episode_id"] = int(episode_id)
        except (TypeError, ValueError):
            pass
    if parent_run_id:
        payload["parent_run_id"] = parent_run_id
    if recover:
        # 회수 경로(F51-1) — 실행이 아니라 조회. 신원·payload 는 필요 없다.
        # wait 를 주면 백엔드가 그만큼 유한 대기하므로 HTTP 대기도 그 위로 잡는다
        # (여기가 먼저 끊기면 유한 대기를 준 의미가 없다).
        _w = max(0.0, min(float(wait or 0), float(_MAX_WAIT_S)))
        raw = await anyio.to_thread.run_sync(
            lambda: _post_backend("/ibl/recover",
                                  {"ticket": recover, "wait": _w}, int(_w) + 30)
        )
    else:
        # 표면 티켓(F51-1) — 아래 대기(120초)가 실행보다 먼저 끝나도 백엔드가 이 티켓으로
        # 최종 봉투를 남긴다(data/spill/, 24h). hex 12자 = api_ibl 의 valid_ticket 계약.
        import uuid
        ticket = uuid.uuid4().hex[:12]
        payload["ticket"] = ticket
        # Both CLI providers use this same completion wait. Cancellation releases
        # the waiter; the durable ticket remains available for the original job.
        import threading
        cancelled = threading.Event()
        from completion_lease import channel_from_context, channel_cancelled, pulse
        channel = channel_from_context(ctx)
        if channel:
            payload['completion_channel'] = channel
        try:
            raw = await anyio.to_thread.run_sync(
                lambda: _execute_until_complete(payload, ticket,
                    lambda: cancelled.is_set() or channel_cancelled(channel)),
                abandon_on_cancel=True,
            )
        finally:
            cancelled.set()
            pulse(channel, ticket, active=False)
    # 표시 축약·이미지 분리 전에 실행기의 상태를 읽는다. 두 CLI에 같은 MCP 판정을 전달한다.
    from ibl_result_transport import tool_result_is_error
    is_error = tool_result_is_error(raw)
    # 이미지 봉투 승격은 예산 절단보다 먼저 — base64 를 들어낸 정리본에 예산을 적용해야
    # 봉투가 잘려 이미지가 유실되거나 base64 조각이 모델에 새는 일이 없다.
    cleaned, images = _harvest_images_for_mcp(raw)
    text = await anyio.to_thread.run_sync(lambda: _trim_for_agent(cleaned, _count_actions(code)))
    blocks = [text]
    if agent_id and task_id:
        def read_situation():
            try:
                response = _post_backend('/ibl/situation', {'agent_id': agent_id, 'task_id': task_id,
                                         'payload': {'channel': 'mcp'}}, 10)
                response = json.loads(response) if isinstance(response, str) else response
                return response.get('context', '') if isinstance(response, dict) else ''
            except Exception:
                return ''  # Context transport failure cannot turn an executed write into a failed tool.
        situation = await anyio.to_thread.run_sync(read_situation)
        if situation:
            blocks.append(situation)
    if images:
        import base64 as _b64
        from mcp.server.fastmcp import Image as _McpImage
        for env in images:
            try:
                fmt = (env.get("media_type") or "image/png").split("/")[-1]
                blocks.append(_McpImage(data=_b64.b64decode(env["b64"]), format=fmt))
            except Exception as e:
                blocks.append(f"[이미지 블록 변환 실패: {e}]")
    if is_error:
        from mcp.types import CallToolResult, TextContent
        return CallToolResult(isError=True, content=[
            TextContent(type="text", text=block) if isinstance(block, str)
            else block.to_image_content() for block in blocks])
    return blocks if len(blocks) > 1 else text


def _shell_shapes():
    """셸 도구 설명 뒤에 붙는 'IBL 로 쓰는 꼴' — 가이드 shell_to_ibl.md 의 표시 구간이 정본이다(2026-12-24).

    그 가이드는 이름만 적어 두었을 때 한 번도 열리지 않았다(그날 세션들의 셸 141건, 가이드 읽기 17번 중 0번).
    셸로 하는 법을 아는 일에는 가이드를 찾을 까닭이 생기지 않는다. 그래서 꼴을 셸을 고르는 자리에 직접 보인다.
    낱말 이름은 이 몸의 데이터라 코드에 적지 않고 읽어 온다. 가이드가 없는 몸에서는 아무것도 붙지 않는다."""
    try:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "guides", "shell_to_ibl.md")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        return text.split("<!-- SHELL_TOOL_SHAPES:START -->", 1)[1].split("<!-- SHELL_TOOL_SHAPES:END -->", 1)[0].strip()
    except (OSError, IndexError):
        return ""


def _tool_with_shapes(fn):
    import inspect
    shapes = _shell_shapes()
    description = inspect.cleandoc(fn.__doc__) + (f"\n\n{shapes}" if shapes else "")
    return mcp.tool(meta=_RESULT_META, description=description)(fn)


@_tool_with_shapes
async def run_command(command: str, timeout: Annotated[int, Field(ge=1, le=300)] = 60,
                      approved: bool = False, ctx: Context = None, cwd: str = None,
                      mode: str = None, io: str = None, yield_ms: int = None,
                      request_id: str = None, lifetime: str = None, shell: str = None):
    """셸 명령을 실행합니다. 명령은 몸이 쥐고 돌립니다.

    timeout(초, 최대 300) 안에 끝나면 출력이 그대로 옵니다. 끝나지 않으면 명령을 죽이지 않고 계속 돌린 채
    task_ref와 그때까지의 출력, signs(시작 뒤 초·마지막 출력 뒤 초·쓴 CPU 초·살아 있는 프로세스·입력 통로
    상태)가 돌아옵니다. 그 뒤는 execute_ibl의 [self:task]{op:"wait"|"status"|"cancel", ref:task_ref}로
    기다리거나 봅니다. 명령이 끝나면 그 명령이 백그라운드(&)로 띄워 둔 하위 프로세스도 함께 끝납니다(끝낸 것이
    있으면 결과에 적습니다). 명령의 입력 통로는 닫혀 있습니다. 입력을 주고받을 프로세스는 mode="session"
    (또는 io="pty")으로 시작하고 [self:task]{op:"control"}로 다룹니다.
    cwd는 위치이며 권한을 넓히지 않습니다. 호출 사이에 셸 상태(cd·변수)는 이어지지 않습니다.
    승인된 수리에서는 사용자 파일은 정본 프로젝트, 몸의 구현은 사본에서 실행하며 lifetime=task입니다.
    """
    agent, _, task, _ = _http_identity(ctx)
    req = {"agent_id": agent or DEFAULT_AGENT_ID, "task_id": task or DEFAULT_TASK_ID,
           "payload": {"command": command, "timeout": timeout, "approved": approved}}
    req['payload'].update({k: v for k, v in dict(cwd=cwd, mode=mode, io=io, yield_ms=yield_ms,
                            request_id=request_id, lifetime=lifetime, shell=shell).items() if v is not None})
    raw = await anyio.to_thread.run_sync(
        lambda: _post_backend("/ibl/command", req, timeout + 40))
    from ibl_result_transport import tool_result_is_error
    from mcp.types import CallToolResult, TextContent
    shown = _command_text(raw)
    if shown is not None:
        # 통지는 줄인 출력 뒤에 붙인다. 출력이 길어 접혀도 통지는 남는다.
        return CallToolResult(isError=shown[1], content=[
            TextContent(type="text", text=_trim_command(shown[0], raw) + _command_notice(raw))])
    return CallToolResult(isError=tool_result_is_error(raw), content=[
        TextContent(type="text", text=_trim_for_agent(raw))])


def _command_text(raw):
    """몸이 쥔 명령의 봉투(shape='command')를 실행자가 읽을 글자로 편다 — (글, 실패 여부). 다른 봉투는 None.

    출력은 셸이 낸 글자 그대로 준다(JSON 문자열로 감싸면 줄바꿈·따옴표가 모두 이스케이프된다). 끝난 명령은
    출력 뒤에 종료 코드를, 아직 도는 명령은 출력 뒤에 접수증과 살아 있다는 신호를 붙인다.
    """
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(value, dict) or value.get("shape") != "command":
        return None
    output = value.get("output") or ""
    if value.get("timed_out"):
        status = {k: value[k] for k in ("state", "task_ref", "generation", "cursor", "signs", "note") if k in value}
        return (output + "\n\n" if output else "") + "[아직 실행 중] " + json.dumps(status, ensure_ascii=False), False
    if value.get("state") in ("succeeded", "failed"):
        code = value.get("exit_code")
        text = output + (f"\n[exit code: {code}]" if code else "")
        note = (value.get("left_behind") or {}).get("note")   # 명령과 함께 끝낸 하위 프로세스가 있었다
        text = (text or "(명령어가 출력 없이 완료됨)") + (f"\n[{note}]" if note else "")
        return text, not value.get("success")
    return json.dumps({k: v for k, v in value.items() if k != "shape"}, ensure_ascii=False), True


def _trim_command(text, raw):
    """셸이 낸 글자를 전달 예산에 맞춘다. 봉투가 표시 한도(_display.max_chars)를 말하면 그것이 예산이다.

    몸이 지금 도구를 부른 모델의 창에 맞춰 한도를 적는다(IBL 결과의 첫 표시와 같은 값). 한도를 모르면
    액션 하나의 예산(16,000자)이다 — 2026-12-24: 45,000자 파일을 cat 한 결과 셋이 파일 참조로 바뀌어
    같은 파일을 읽기 도구로 다시 읽었다(한 턴의 셸 38건 가운데 9건이 넘쳤다).
    """
    budget = _agent_budget_chars(1)
    try:
        display = json.loads(raw).get("_display")
    except (ValueError, TypeError, AttributeError):
        display = None
    cap = display.get("max_chars") if isinstance(display, dict) else None
    if isinstance(cap, int) and not isinstance(cap, bool) and cap > budget:
        budget = min(cap, _DELIVERY_MAX_CHARS)
    from ibl_result_transport import fit_tool_result
    return fit_tool_result(text, budget)


def _command_notice(raw):
    """명령 봉투에 감독이 붙인 통지(supervisor_instruction)를 셸 글자 뒤에 놓을 글로 편다. 없으면 빈 글.

    _command_text 는 출력만 편다. 통지를 따로 놓지 않으면 명령 뒤에 전달된 감독 조언은 '전달됨'으로 적히고도
    실행자에게 닿지 않는다(2026-12-24: 에피소드 7996 의 조언 둘과 8000 의 조언 셋 중 둘이 셸 명령 뒤에 전달돼
    실행자의 요청 기록 어디에도 없었다. execute_ibl 뒤에 전달된 하나만 닿았다).
    """
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return ""
    notice = value.get("supervisor_instruction") if isinstance(value, dict) else None
    if not notice:
        return ""
    body = notice.get("instruction") if isinstance(notice, dict) else notice
    if not isinstance(body, str) or not body.strip():
        body = json.dumps(notice, ensure_ascii=False)
    head = "supervisor_instruction" + (" · 위 명령은 이미 실행됨" if value.get("already_executed") else "")
    return f"\n\n[{head}]\n{body}"


@mcp.tool(meta=_RESULT_META)
async def read_guide(query: str, read: bool = True, ctx: Context = None,
                     if_hash: str = None, section: str = None):
    """작업 가이드(워크플로우·레시피)를 가이드 DB에서 검색해 읽습니다.

    복잡한 정기 작업(동향 보고서·작업계획서·출판·배포 등) 전에 관련 가이드를 먼저 확인하세요.
    많은 IBL 액션 설명도 "자세히 read_guide(query=...)" 로 이 도구를 가리킵니다.

    Args:
        query: 검색 키워드 (예: "AI 동향 보고서", "법률", "통계").
        read: True(기본)면 가장 잘 맞는 가이드 본문까지, False면 목록만 반환.
        if_hash: 현재 문맥에 보유한 content_hash. 같으면 본문을 재전송하지 않음.
        section: 반환된 sections의 정확한 절 제목. 제목을 모르면 생략. 본문을 잃었으면 둘 다 생략해 전문을 읽음.

    ※ in-process 프로바이더(Gemini 등)는 이 도구를 자기 프로세스에서 직접 갖는다.
      이 MCP 노출은 아웃오브프로세스인 Claude Code 가 같은 능력을 갖게 하는 통로다.
    """
    header_agent, _, header_task, _ = _http_identity(ctx)
    agent_id, task_id = header_agent or DEFAULT_AGENT_ID, header_task or DEFAULT_TASK_ID
    raw = await anyio.to_thread.run_sync(
        lambda: _post_backend("/ibl/read_guide", {"query": query, "read": read, "if_hash": if_hash, "section": section,
                                               "agent_id": agent_id, "task_id": task_id}, 30)
    )
    # execute_ibl·직결 공급자와 같은 판정 소유자를 쓴다. 본문 안 error만으로는
    # MCP 성공으로 취급돼 모델과 감독의 실패 집계에서 가이드 오류가 빠진다.
    from ibl_result_transport import tool_result_is_error
    if tool_result_is_error(raw):
        from mcp.types import CallToolResult, TextContent
        return CallToolResult(isError=True, content=[TextContent(type="text", text=raw)])
    return raw


@mcp.tool(meta=_RESULT_META, description=clue_schema()["description"],
          annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
async def clue_memory(op: Literal["search", "read", "expand"], query: str = "", id: str = "",
                      event_key: str = "", cursor: str = "", ctx: Context = None):
    agent, _, task, _ = _http_identity(ctx)
    request = {k: v for k, v in dict(op=op, query=query, id=id, event_key=event_key, cursor=cursor).items() if v}
    payload = dict(agent_id=agent or DEFAULT_AGENT_ID, task_id=task or DEFAULT_TASK_ID, request=request)
    return await anyio.to_thread.run_sync(lambda: _post_backend("/ibl/clue_memory", payload, 10))


@mcp.tool(meta=_RESULT_META)
async def todo_write(todos: List[dict], ctx: Context = None):
    """현재 대화의 할일 목록을 전체 교체합니다. 진행에 따라 같은 목록의 상태를 갱신하세요.

    각 항목: content(작업 내용), activeForm(진행형 설명), status(pending/in_progress/completed).
    in_progress는 한 번에 하나만. 막힌 일은 pending으로 두고 content에 이유를 기록합니다.
    []는 명시적 비우기입니다. 계획 파일 작성이나 실제 작업의 수행을 대신하지 않습니다.
    """
    agent, _, task, _ = _http_identity(ctx)
    payload = {"agent_id": agent or DEFAULT_AGENT_ID, "task_id": task or DEFAULT_TASK_ID, "todos": todos}
    raw = await anyio.to_thread.run_sync(lambda: _post_backend("/ibl/todo", payload, 60))
    from ibl_result_transport import tool_result_is_error
    if tool_result_is_error(raw):
        from mcp.types import CallToolResult, TextContent
        return CallToolResult(isError=True, content=[TextContent(type="text", text=raw)])
    return raw


def _chart_call_id(ctx):
    """MCP 재전달은 같은 세션의 요청 번호로 식별한다. 회수 티켓은 전송마다 독립이다."""
    if ctx is None:
        return None
    context = ctx.request_context
    request = context.request
    session = request.headers.get("mcp-session-id") if request is not None else _STDIO_SESSION
    if not session or context.request_id is None:
        return None
    import hashlib
    identity = json.dumps([session, context.request_id], ensure_ascii=False)
    return hashlib.sha256(identity.encode()).hexdigest()


@mcp.tool(meta=_RESULT_META)
async def reframe(evidence: str = "", broken_assumption: str = "", progress: str = "",
                  kind: str = "other", ctx: Context = None, chart: ChartDelta | None = None,
                  unchanged_reason: str = "", wait: bool = True, closing: bool = False) -> str:
    """규정(현재 태스크·이 계획의 전제)이 실행 중 사실이 아니게 됐을 때 의식에게 재규정을 요청합니다.

    전제가 깨졌거나, 이 틀 안에서는 풀 수 없거나, 그대로 하면 위험하다는 것을 알게 됐을 때 부르세요.
    깨진 계획 위에 계속 짓거나 혼자 목표를 바꾸지 마세요 — 새 규정(문제·접근·전제·달성 기준)이
    돌아오고 작업은 그 자리에서 이어집니다(처음부터 다시 시작하지 않습니다). 사소한 오류·재시도로
    풀리는 실패에는 쓰지 않습니다. 한 턴에 최대 2회.

    심층실행의 되돌아보기도 이 도구로 합니다. 새로운 실질 근거가 있을 때 kind="checkpoint" 로 부르고 evidence 에
    지금까지 알게 된 것, progress 에 다음에 하려는 것을 적으면, 접수 상태 또는 판단과 재검토 조건이
    돌아옵니다(재규정 횟수에 세지 않습니다. broken_assumption 은 비웁니다).

    문제공간차트도 이 도구로 씁니다(kind="chart", 새 선택 근거를 감독이 살펴볼 수 있습니다). 차트에는 지나온 걸음, 닫은 길과
    가지 않은 길, 지난 되돌아보기가 순서대로 쌓입니다. chart 를 주면 걸음 하나를 적고 영수증 한 줄을 받습니다.
    chart 없이 evidence·progress 를 비우면 차트 전체를 읽습니다.

    Args:
        evidence: 재규정이면 전제가 깨졌음을 보여주는 근거(실제 도구 결과·오류·수치를 3줄 안팎으로).
            되돌아보기면 지금까지 알게 된 것(확인된 사실·수치·상태와 막힌 것).
            차트의 걸음이면 본 것(대상·시도·결과·출처). 차트를 읽을 때는 비웁니다.
        broken_assumption: 깨진 전제 또는 틀린 규정 한 문장('이 계획의 전제' 줄을 그대로 인용하면 좋다). 재규정에는 꼭 적는다.
        progress: 재규정이면 지금까지 확보한 사실·산출물 요약. 되돌아보기와 차트의 걸음이면 다음에 하려는 것.
        kind: impossible(이 틀 안에서 불가) · dangerous(그대로 하면 위해) · wrong_problem(문제가 다른 것) · other
            · checkpoint(심층실행의 되돌아보기) · chart(의식 호출 없이 이번 턴의 문제공간차트 읽기·쓰기).
        wait: 독립 작업을 이어가면 false로 접수하고 판단이 필요하면 true로 기다린다.
        closing: 새 판단 없이 마지막 관측만 기록한다.
        unchanged_reason: checkpoint에서 이번 구간에 적을 걸음이 없을 때 그 이유.
        chart: 걸음 하나. branch(길의 이름. 이미 있는 길이면 번호 "길2"도 됩니다)와 judgment(그 길을 가는 이유나
            닫는 이유)는 꼭 적습니다. 길을 닫으면 state="closed" 와 reopen(무엇이 확인되면 다시 여는가),
            그 자리에서 보였지만 지금 가지 않는 길은 others=[{branch, why}]. 걸음은 쌓입니다.
            review는 준비·진행 progress, 첫 실질 결과 result, 선택 근거 변경 change, 모순 conflict, 같은 결론 검산 confirm입니다. 의존 원문은 sources=[{id, revision}]에 적습니다.
            checkpoint와 함께 적어도 됩니다.

    ※ in-process 프로바이더는 같은 도구를 자기 프로세스에서 직접 갖는다(system_tools 'reframe').
      이 MCP 노출은 아웃오브프로세스인 Claude Code 가 같은 능력을 갖게 하는 통로다(read_guide 와 동형).
    """
    h_agent, _h_project, h_task, _h_origin = _http_identity(ctx)
    payload = {
        "broken_assumption": broken_assumption, "evidence": evidence,
        "progress": progress or "", "kind": kind or "other",
        "agent_id": h_agent or DEFAULT_AGENT_ID or None,
        "task_id": h_task or DEFAULT_TASK_ID or None,
    }
    if not wait or closing:
        payload.update(wait=wait, closing=closing)
    if unchanged_reason:
        payload["unchanged_reason"] = unchanged_reason
    if chart is not None:
        payload["chart"] = chart
        if kind == "chart" and (call_id := _chart_call_id(ctx)):
            payload["chart_call_id"] = call_id
    # 통신 대기와 의식의 호출 한도는 별개다. 재제출 없이 같은 결과를 회수한다.
    import threading
    import uuid
    from completion_lease import channel_from_context, channel_cancelled, pulse
    ticket = uuid.uuid4().hex[:12]
    payload["ticket"] = ticket
    channel = channel_from_context(ctx)
    cancelled = threading.Event()
    if channel:
        payload["completion_channel"] = channel
    try:
        return await anyio.to_thread.run_sync(
            lambda: _execute_until_complete(payload, ticket,
                lambda: cancelled.is_set() or channel_cancelled(channel), path="/ibl/reframe"),
            abandon_on_cancel=True,
        )
    finally:
        cancelled.set()
        pulse(channel, ticket, active=False)


@mcp.tool(meta=_RESULT_META)
async def supervision(op: str, id: str = "", offset: Annotated[int, Field(ge=0)] = 0,
                      limit: Annotated[int, Field(ge=1, le=24000)] = 12000,
                      name: str = "", input: Optional[dict] = None, version: Optional[int] = None,
                      patches: Optional[List[dict]] = None, ctx: Context = None) -> str:
    """의식·실행 공유 작업대. 인계의 target_blocks 본문을 우선 사용하고 누락·변경된 블록만 response로 읽습니다.
    state/evidence로 상태·근거를 읽습니다. response는 id로 특정 블록을 읽습니다.
    의식은 execute(name,input)로 기존 도구를 사용합니다. 필요한 스키마는 evidence(id='tool:이름').
    실행자는 execute를 사용할 수 없습니다. execute_ibl 등 자신의 도구를 직접 호출하세요.
    보완할 때 patch(version,patches=[{id,hash,old_string,new_string}])로 변경 부분만 교체합니다.
    독립적인 여러 블록은 patches 한 배열, 같은 블록의 여러 수정은 replacements 배열로 묶습니다.
    장문 응답 전체를 다시 출력하지 마세요. 수정 불필요 시 keep.
    response의 offset은 블록 번호, evidence의 offset은 문자 위치입니다.
    limit는 문자 수 1~24000(기본 12000)입니다. execute_ibl.read_result의 60000 한도와 다릅니다.
    """
    agent, _, task, _ = _http_identity(ctx)
    payload = {"op": op, "id": id, "offset": offset, "limit": limit, "name": name,
               "input": input or {}, "version": version, "patches": patches or []}
    req = {"agent_id": agent or DEFAULT_AGENT_ID, "task_id": task or DEFAULT_TASK_ID, "payload": payload}
    return await anyio.to_thread.run_sync(lambda: _post_backend("/ibl/supervision", req, 240))


if __name__ == "__main__":
    mcp.run()
