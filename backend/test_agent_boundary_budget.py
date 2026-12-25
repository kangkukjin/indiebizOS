"""에이전트 경계 예산 · Claude Code 도구 집합 회귀 (2026-09-04, ep2800 실측).

재현한 결함: 세 파일을 `&` 로 한 문장에 읽으면 REST 봉투 31,909자인데 MCP 경계 예산이 고정
24,000자라 잘렸고, 에이전트는 파일을 하나씩 다시 읽었다(재읽기 4왕복 ≈ 70초). 그 학습의 결과가
1액션 문장 60~75% — 큰 문장을 쓰면 벌 받는 통로였다. in-process 프로바이더는 원래부터
액션당 16,000자 × 액션 수였고 MCP 경계만 예외였다.

고정하는 계약:
  B1  경계의 액션당 예산은 in-process 프로바이더의 MAX_TOOL_RESULT_LENGTH 와 **같은 수**(동율 관문).
  B2  예산 = 액션당 × 액션 수, 상한 = 호스트 CLI 한도(MAX_MCP_OUTPUT_TOKENS, 기본 25,000토큰 ×
      1.6자/토큰 실측). env 로 호스트 한도를 올리면 상한도 따라간다.
  B3  3액션 문장의 32K 봉투는 손대지 않고 통과한다(ep2800 재현). 같은 봉투를 1액션으로 보면 줄인다.
  B4  Claude Code 명령은 `--tools` 로 내장 집합을 좁힌다(ToolSearch 소멸·MCP eager, CLI 2.1.258 실측)
      — 그리고 TOOL_POLICY 는 더는 ToolSearch 를 시키지 않는다(시키면 존재하지 않는 도구 호출 = 헛왕복).
  B5  세션 키는 도구 정책 지문을 달고 있다(ep2811: 정책을 바꿔도 resume 된 트랜스크립트가 옛 습관
      — ToolSearch 호출 — 을 재생했다). 정책이 바뀌면 키가 바뀌어 fresh, '새 대화' 스윕은 파생 키도 지운다.

실행: .venv/bin/python -m pytest backend/test_agent_boundary_budget.py -q
"""
import json
import os
import sys

import pytest

BACKEND = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BACKEND)
sys.path.insert(0, BACKEND)
sys.path.insert(0, ROOT)
import boot_paths  # noqa: E402,F401


def _mcp():
    import mcp_server
    return mcp_server


# ---------------------------------------------------------------- B1 동율
def test_b1_per_action_budget_equals_inprocess_providers():
    m = _mcp()
    from providers import anthropic as pa, openai as po, ollama as pl
    assert m._PER_ACTION_CHARS == pa.MAX_TOOL_RESULT_LENGTH == po.MAX_TOOL_RESULT_LENGTH == pl.MAX_TOOL_RESULT_LENGTH


# ---------------------------------------------------------------- B2 식·상한
def test_b2_budget_scales_with_actions_under_host_cap(monkeypatch):
    m = _mcp()
    monkeypatch.delenv("MAX_MCP_OUTPUT_TOKENS", raising=False)
    cap = int(m._HOST_MCP_TOKENS_DEFAULT * m._CHARS_PER_TOKEN)
    assert m._agent_budget_chars(1) == m._PER_ACTION_CHARS
    assert m._agent_budget_chars(2) == min(2 * m._PER_ACTION_CHARS, cap)
    assert m._agent_budget_chars(3) == cap                       # 48K > 40K → 호스트 상한
    assert m._agent_budget_chars(0) == m._agent_budget_chars(1)  # 0·음수는 1
    monkeypatch.setenv("MAX_MCP_OUTPUT_TOKENS", "50000")
    assert m._agent_budget_chars(3) == 3 * m._PER_ACTION_CHARS   # env 로 올리면 상한이 따라온다
    monkeypatch.setenv("MAX_MCP_OUTPUT_TOKENS", "garbage")
    assert m._agent_budget_chars(3) == cap                       # 깨진 env 는 기본값


def test_b2_count_actions_from_code():
    m = _mcp()
    assert m._count_actions('[self:read]{path: "a"} & [self:read]{path: "b"} & [self:read]{path: "c"}') == 3
    assert m._count_actions('[sense:search]{query: "x"} >> [table:take]{n: 3}') == 2
    assert m._count_actions("") == 1


def test_cli_host_has_room_for_declared_display_and_keeps_explicit_limit(monkeypatch):
    from common.spill import DISPLAY_MCP_OUTPUT_TOKENS
    from providers.claude_code import ClaudeCodeProvider
    inst = object.__new__(ClaudeCodeProvider)
    inst._effective_token = None
    monkeypatch.setattr(inst, '_identity_env', lambda: {})
    monkeypatch.delenv('MAX_MCP_OUTPUT_TOKENS', raising=False)
    env = inst._build_env()
    assert env['MAX_MCP_OUTPUT_TOKENS'] == str(DISPLAY_MCP_OUTPUT_TOKENS)
    monkeypatch.setenv('MAX_MCP_OUTPUT_TOKENS', env['MAX_MCP_OUTPUT_TOKENS'])
    assert _mcp()._host_cap_chars() >= 60000 + 16000
    monkeypatch.setenv('MAX_MCP_OUTPUT_TOKENS', '10000')
    assert inst._build_env()['MAX_MCP_OUTPUT_TOKENS'] == '10000'


def test_declared_display_does_not_remove_overall_delivery_bound():
    from common.spill import AUTO_SPILL_THRESHOLD
    from ibl_envelope import display_delivery_budget
    ordinary = json.dumps({'items': [{'text': '가' * 70000}]}, ensure_ascii=False)
    assert display_delivery_budget(ordinary, 16000) == 16000
    huge = json.dumps({'_display': {'max_chars': 60000}, 'items': [
        {'text': '가' * (AUTO_SPILL_THRESHOLD + 10000)}]}, ensure_ascii=False)
    assert display_delivery_budget(huge, 16000) == AUTO_SPILL_THRESHOLD


# ---------------------------------------------------------------- B3 ep2800 재현
def _envelope(total_chars: int) -> str:
    body = ("가" * 400 + "\n") * (total_chars // 401 + 1)
    env = {"success": True, "steps_completed": 1, "steps_total": 1, "_results_summarized": True,
           "results": [{"step": 1, "type": "parallel", "branches": 3, "shape": "text"}],
           "final_result": body[: total_chars - 200]}
    return json.dumps(env, ensure_ascii=False)


def test_b3_three_action_envelope_passes_untouched(monkeypatch):
    m = _mcp()
    monkeypatch.delenv("MAX_MCP_OUTPUT_TOKENS", raising=False)
    raw = _envelope(32_000)
    assert 31_000 < len(raw) < m._agent_budget_chars(3)
    assert m._trim_for_agent(raw, actions=3) == raw
    one = m._trim_for_agent(raw, actions=1)
    assert len(one) <= m._agent_budget_chars(1) + 120 and "생략" in one


def test_verbose_small_envelope_keeps_explicit_final_result():
    final = json.dumps({"items": [7, 8, 9, 10], "count": 4})
    env = {"success": True, "results": [{"step": 1, "result": final}], "final_result": final}
    raw = json.dumps(env)
    assert _mcp()._trim_for_agent(raw) == raw


def test_tail_slice_survives_explicit_reference_delivery(tmp_path, monkeypatch):
    from system_tools import _execute_ibl_unified
    from thread_context import actor_context
    rows = [{"id":n,"body":"원장 내용"*160} for n in range(1,11)]
    with actor_context(agent_id='probe',task_id='task_take_delivery'):
        first=json.loads(_execute_ibl_unified({'code':'return $rows','edition':2,'inputs':{'rows':rows}},str(tmp_path)))
        assert first['success'],first
        raw=_execute_ibl_unified({'code':'return $입력[-4:]','edition':2,
            'inputs':first['result_ref']['input_args']},str(tmp_path))
    original=json.loads(raw)
    assert original['success'], original
    assert original['value']==rows[-4:]
    delivered=_mcp()._trim_for_agent(raw,actions=1)
    assert len(delivered)<=_mcp()._agent_budget_chars(1)
    out=json.loads(delivered)
    assert out['value']==rows[-4:] and 'result_ref' in out


@pytest.mark.parametrize("success", [True, False])
def test_oversized_final_stays_recoverable_json(tmp_path, monkeypatch, success):
    from common import spill

    monkeypatch.setattr(spill, "spill_dir", lambda: str(tmp_path))
    final = {"items": [{"id": 7, "body": "큰 값" * 20000}], "count": 1}
    from test_ibl_check_client import packet
    env = {**packet(final), "success": success}
    if not success:
        env.update(error="실패 상세" * 10000, resume={"from_step": 2, "vars_ref": "/tmp/live.json"})
    raw = json.dumps(env, ensure_ascii=False)
    text = _mcp()._trim_for_agent(raw)
    out = json.loads(text)
    assert len(text) <= _mcp()._agent_budget_chars(1)
    assert out["success"] is success and out["_spilled"] and out["_trimmed"]
    saved, error = spill.read_ref(out["ref"])
    assert error is None and json.loads(saved) == env
    assert out["value_summary"]["count"] == 1


# ---------------------------------------------------------------- B4 도구 집합
def test_b4_command_narrows_builtins_and_policy_stops_asking_toolsearch():
    from providers.claude_code import ClaudeCodeProvider as P
    assert "ToolSearch" not in P.TOOL_POLICY
    assert all(not t.startswith("mcp__") for t in P.EAGER_BUILTIN_TOOLS)
    assert "Bash" in P.EAGER_BUILTIN_TOOLS and "Write" in P.EAGER_BUILTIN_TOOLS
    inst = object.__new__(P)
    inst._binary_path = "claude"; inst.model = None; inst.system_prompt = "S"
    cmd = inst._build_command(stream=True, mcp_config_path="/tmp/x.json")
    i = cmd.index("--tools")
    assert cmd[i + 1] == ",".join(P.EAGER_BUILTIN_TOOLS)
    j = cmd.index("--allowed-tools")
    assert "mcp__indiebizos__execute_ibl" in cmd[j + 1]
    # 원샷(tools_mode) 경로는 그대로 — 도구 0
    cmd0 = inst._build_command(stream=False, mcp_config_path=None, tools_mode="none")
    assert cmd0[cmd0.index("--tools") + 1] == "" and "--allowed-tools" not in cmd0


# ---------------------------------------------------------------- B5 정책 지문
def test_b5_session_key_carries_tool_policy_fingerprint(monkeypatch, tmp_path):
    from providers.claude_code import ClaudeCodeProvider as P
    from providers import cli_provider as cp
    inst = object.__new__(P)
    inst.agent_id = "system_ai"; inst.agent_name = "시스템 AI"
    monkeypatch.setattr(cp, "get_current_registry_key", lambda: None, raising=False)
    fp = P.tool_policy_fingerprint()
    key = inst._get_session_key()
    assert key.endswith("#" + fp) and len(fp) == 8
    monkeypatch.setattr(P, "TOOL_POLICY", P.TOOL_POLICY + " (개정)")
    assert inst._get_session_key() != key                     # 정책이 바뀌면 키가 바뀐다
    # '새 대화'(bare key) 스윕이 파생 키도 지운다
    monkeypatch.setattr(cp, "_data_dir", lambda: tmp_path)
    store = cp.CliSessionStore("probe", "Probe")
    store.save_map({key: "sess-1", "다른": "sess-2"})
    store.clear_agent(key.split("#")[0])
    assert store.load_map() == {"다른": "sess-2"}


# ---------------------------------------------------------------- B6 지침 누출 차단 (2026-10-20)
def test_b6_every_branch_drops_setting_sources_and_auto_memory(monkeypatch):
    """docs/AGENT_INSTRUCTION_LEAK_AUDIT_2026_10_20.md R1·R2: EXECUTE 를 포함한 모든 분기가
    `--setting-sources ""`(cwd 조상 CLAUDE.md·설정 파일 미적재)를 주고, env 가 자동 기억을 끈다.
    감독 훅은 `--settings`(명령줄 층)로 EXECUTE 에 그대로 남는다."""
    from providers.claude_code import ClaudeCodeProvider as P
    inst = object.__new__(P)
    inst._binary_path = "claude"; inst.model = None; inst.system_prompt = "S"
    inst._effective_token = None
    monkeypatch.setattr(inst, "_identity_env", lambda: {})
    execute = inst._build_command(stream=True, mcp_config_path="/tmp/x.json")
    assert execute[execute.index("--setting-sources") + 1] == ""
    assert "hooks" in json.loads(execute[execute.index("--settings") + 1])   # 감독 훅 생존
    oneshot = inst._build_command(stream=False, mcp_config_path=None, tools_mode="none")
    assert oneshot[oneshot.index("--setting-sources") + 1] == ""
    assert "--settings" not in oneshot
    assert inst._build_env()["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    # 옛 resume 세션(CLAUDE.md attachment·Memory 절을 트랜스크립트에 품음)은 지문 변경으로 폐기된다
    import inspect
    assert "setting-sources:none;auto-memory:off" in inspect.getsource(P.tool_policy_fingerprint)
    assert len(P.tool_policy_fingerprint()) == 8


if __name__ == "__main__":
    import pytest as _pytest
    raise SystemExit(_pytest.main([__file__, "-q"]))


@pytest.mark.parametrize("provider", ["anthropic", "openai", "ollama"])
def test_provider_large_error_preserves_json_state_and_original_bytes(tmp_path, monkeypatch, provider):
    import importlib
    from hashlib import sha256
    from common import spill
    module = importlib.import_module("providers." + provider)
    cls = getattr(module, {"anthropic": "AnthropicProvider", "openai": "OpenAIProvider",
                           "ollama": "OllamaProvider"}[provider])
    monkeypatch.setattr(spill, "_root", lambda: str(tmp_path))
    env = {"success": False, "error": "실패 상세" * 10000, "error_count": 5, "halted": True,
           "steps_completed": 1, "steps_total": 2,
           "resume": {"from_step": 2, "vars_ref": "/tmp/live.json"},
           "result_ref": {"id": "original", "read": "read_result"}}
    raw = json.dumps(env, ensure_ascii=False, indent=2)
    text = cls._truncate_tool_result(object.__new__(cls), raw)
    out = json.loads(text)
    assert len(text) <= module.MAX_TOOL_RESULT_LENGTH
    assert out["success"] is False and out["error"] and out["halted"]
    assert out["error_count"] == 5 and out["resume"] == env["resume"]
    assert out["result_ref"] == env["result_ref"]
    assert "error" in out["_transport_omitted"]
    body, error = spill.read_ref(out["ref"])
    assert error is None and sha256(body.encode()).digest() == sha256(raw.encode()).digest()


def test_transport_condensation_retains_original_reference_and_nested_failures(tmp_path, monkeypatch):
    from common import spill
    from ibl_result_transport import fit_tool_result
    monkeypatch.setattr(spill, "_root", lambda: str(tmp_path))
    rows = [{"text": "보고서" * 300} for _ in range(50)]
    inner = {"items": rows, "error_count": 3, "rows_unprocessed": 2, "halted": True}
    env = {"edition": 2, "success": False, "executed": True,
           "diagnostic": {"code": "SOURCE_INCOMPLETE", "has_partial": True, "partial": inner},
           "result_ref": {"id": "execution-original"}}
    raw = json.dumps(env, ensure_ascii=False)
    out = json.loads(fit_tool_result(raw, 16000))
    assert out["result_ref"] == env["result_ref"]
    shown = out["diagnostic"]["partial"]
    assert shown["error_count"] == 3 and shown["rows_unprocessed"] == 2 and shown["halted"]
    assert shown["_omitted_items"] > 0
    assert spill.read_ref(out["transport_ref"])[0] == raw
    # 행 축소로도 안 맞는 산문: 신판 진단의 미완료 증거는 참조 봉투에서도 보인다.
    env["diagnostic"]["partial"] = {"items": [{"text": "큰 산문" * 20000}],
                                     "error_count": 3, "rows_unprocessed": 2}
    out = json.loads(fit_tool_result(json.dumps(env, ensure_ascii=False), 16000))
    assert out["success"] is False and out["executed"] is True
    assert out["diagnostic"]["code"] == "SOURCE_INCOMPLETE"
    assert out["diagnostic"]["partial"]["error_count"] == 3


def test_plain_text_overflow_is_recoverable_and_body_action_count_is_not_metadata(tmp_path, monkeypatch):
    from common import spill
    from ibl_result_transport import provider_tool_result
    monkeypatch.setattr(spill, "_root", lambda: str(tmp_path))
    raw = '"_action_count": 99999\n' + "plain text\n" * 5000
    text = provider_tool_result(raw)
    assert len(text) <= 16000
    out = json.loads(text)
    assert spill.read_ref(out["ref"])[0] == raw

# ---------------------------------------------------------------- B6 호스트가 결과를 파일로 떨구는 문턱
def test_bridge_tools_declare_the_host_result_limit():
    """Claude Code 는 선언이 없는 MCP 도구의 결과가 50,000자를 넘으면 본문 대신 앞 2KB와 파일 경로만 준다.

    MAX_MCP_OUTPUT_TOKENS 와 따로 도는 검사다. 2026-12-24 에 첫 표시를 창에 맞춰 50,000자로 올리자 꽉 찬 결과가
    전부 파일로 떨어졌고(직렬화 52,000~59,000자), 실행자는 그 파일을 셸로 읽었다. 도구 정의가 한도를 선언한다.
    """
    import anyio
    import mcp_server
    from common.spill import AUTO_SPILL_THRESHOLD
    from result_read_contract import MAX_LIMIT
    tools = anyio.run(mcp_server.mcp.list_tools)
    assert {t.name for t in tools} >= {"execute_ibl", "run_command", "read_guide", "supervision"}
    for tool in tools:
        wire = tool.model_dump(by_alias=True, exclude_none=True)      # tools/list 응답에 실리는 꼴
        limit = wire.get("_meta", {}).get("anthropic/maxResultSizeChars")
        assert isinstance(limit, int) and 2 * AUTO_SPILL_THRESHOLD <= limit <= 500_000, tool.name
    # 창에 맞춘 첫 표시 한 쪽은 그대로 나가고, 호스트가 재는 꼴(직렬화)로도 선언 안이다
    page = json.dumps({"success": True, "value": '가"\n' * (MAX_LIMIT // 3), "_display": {"max_chars": MAX_LIMIT}},
                      ensure_ascii=False)
    shown = mcp_server._trim_for_agent(page)
    assert shown == page and len(page) > 50_000
    wire = json.dumps([{"type": "text", "text": shown}, {"type": "text", "text": "x" * 6000}], ensure_ascii=False)
    assert len(wire) < mcp_server._HOST_RESULT_CHARS


def test_shell_tool_shows_the_ibl_shapes_within_the_host_description_limit(monkeypatch):
    """셸로 하던 일의 IBL 꼴은 셸을 고르는 자리(도구 설명)에 실린다 (2026-12-24).

    가이드 이름만 댔을 때는 한 번도 열리지 않았다. 글의 정본은 가이드의 표시 구간이고 다리는 그것을 읽어 붙인다.
    Claude Code 는 처음부터 싣는 도구의 설명을 4,096자에서 자른다(공식 문서 MCP 편) — 넘으면 뒤가 조용히 사라진다.
    """
    import anyio
    import mcp_server
    guide = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "data", "guides", "shell_to_ibl.md"), encoding="utf-8").read()
    shapes = guide.split("<!-- SHELL_TOOL_SHAPES:START -->", 1)[1].split("<!-- SHELL_TOOL_SHAPES:END -->", 1)[0].strip()
    tools = {t.name: t for t in anyio.run(mcp_server.mcp.list_tools)}
    description = tools["run_command"].description
    assert description.startswith("셸 명령을 실행합니다") and description.endswith(shapes)
    assert "[self:read]" in shapes and "INDIEBIZ_SCRIPT_RESULT" in shapes and "~turn/" in shapes
    for tool in tools.values():
        assert len(tool.description or "") <= 4096, tool.name
    # 가이드가 없는 몸에서는 셸 도구의 제 설명만 남는다.
    monkeypatch.setattr(mcp_server.os.path, "abspath", lambda path: "/nonexistent/mcp_server.py")
    assert mcp_server._shell_shapes() == ""
