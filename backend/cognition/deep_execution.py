"""심층실행 — 새 작업의 단계는 감독의 판단 범위와 예산이다(deep_budget).
docs/LIVE_EXECUTION_INPUT_DESIGN_2026_12_21.md §8. 아래 횟수 규칙은 count_v1에만 적용한다.

설계와 근거: docs/DEEP_EXECUTION_DESIGN_2026_11_15.md.

- 단계는 THINK·EXECUTE 분기(THINK면 말이 없어도 1단계)와 사용자의 주문에서만 정한다. 의식은
  주문을 옮겨 적을 뿐이고, 여기서도 도구 호출 수나 시간으로 단계를 올리지 않는다.
- 실행자는 첫 걸음을 마치면 알게 된 것을 적어 돌아온다(reframe 도구, kind=checkpoint). 의식은
  그것만 보고 길을 다시 꼽은 뒤 실행자가 한 일·하려는 일과 대조해 판정하고, 다음에 돌아올
  지점을 정한다. 답이 올 때까지 실행자는 기다린다.
  첫 걸음의 끝은 준비를 마친 때가 아니라 본 문제에 대한 첫 결과를 얻은 때다. (2026-11-16: 의식이
  첫 걸음을 날짜 확인·직전 자료 읽기 같은 준비로 적어, 실행자가 호출 1~5회 만에 돌아오고 의식은
  규정을 쓸 때와 같은 것만 알아 '그대로'밖에 답하지 못했다 — 에피소드 6115·6117·6119.)
- 실행자가 돌아오지 않고 오래 가면 하네스가 먼저 돌아오라고 청한다. 그래도 오지 않을 때만
  실행 기록을 읽혀 '알게 된 것'을 대신 적고 되돌아본다. 호출 수 상한은 이 경우에만 쓰인다.
  (2026-11-16: 상한이 실행자의 첫 걸음 길이와 같아, 실행자가 스스로 돌아오기 몇 초 전에 하네스가
  대신 되돌아보고 한 번뿐인 횟수를 써 버린 일이 있었다 — 에피소드 6110.)
- 갈래를 그만두라는 지시는 하지 않는다(시험 T1에서 그 지시는 16건 중 9건이 틀렸다). 값이
  의심되는 일은 질문으로 전한다.
- 착수 메모와 되돌아보기는 작업 메모 하나에 쌓인다. 다음 되돌아보기가 읽는다. 그 작업 메모가 문제공간차트다
  (problem_chart.py, 2026-11-26): 실행자가 적은 걸음과 닫은 길·가지 않은 길, 의식이 되돌아볼 때마다 다시 꼽은
  길이 한 문서에 차례로 쌓인다. 처음에는 작업 메모 끝에 차트를 JSON 으로 덧붙였다.
- 끝에서는 의식을 따로 부르지 않는다. 결과를 볼 필요가 있으면 의식이 규정 때 고른 독립 검토(평가)가
  본다. (2026-11-16 사용자 결정: 처음에는 끝내기 직전에 실행 기록 전체를 의식에게 주고 한 번
  확인했다. 14번 불려 입력 211만 토큰을 쓰고 보완 요구는 1번이었으며, 하는 일은 평가와 겹쳤다.
  평가는 목표와 최종 결과만 받는다.)

- 심층연구 턴도 말이 없으면 1단계다. (2026-11-15~12-16 에는 심층연구를 "지금의 방식 그대로" 두어 주문이 없으면
  0단계였다. 12-16 의 어려운 문제 다섯 건(에피소드 7624·7627·7628·7630·7631)이 모두 심층연구로 규정돼 되돌아보기
  없이 돌았다. 의식이 계획에 예로 든 후보·분야가 그대로 실행자의 첫 조회와 최종 답이 됐고, 7624 의 실행자는 스스로
  돌아왔다가 "이 턴에는 되돌아보기가 없다"를 받았다. 다른 길을 다시 꼽고 탐색을 정리해도 되는지 묻는 자리는
  되돌아보기뿐인데, 가장 어려운 일에 그 자리가 없었다.)
- 몸의 프로그램을 고치는 턴도 평소 턴이다 — 따로 가르지 않는다. (2026-11-17~12-03 에는 수리 턴이 따로 있어
  사본 단계·인계 기록에 따라 횟수를 이어 썼다. 수리 경로를 없애면서 그 갈래도 없앴다.)
- 이 턴에 몇 번 도는지는 turn_plan 하나가 정한다. 감독도 실행자 안내도 그 값을 쓴다.

끄려면 world_pulse_config.json 의 conscious_supervisor.deep_execution.enabled 를 false 로 둔다.
"""
import json
import re
import threading
import time
import uuid
from contextlib import contextmanager

from supervisor_runtime import LANGUAGE_REVIEW

import deep_budget
import deep_pair
import deep_review

DEFAULTS = {
    "policy": "budget_v1",
    "enabled": True,          # THINK 로 간 일은 말이 없어도 1단계다
    "default_depth": 1,
    # 단계의 상한은 두지 않는다. 사용자가 시킨 수가 곧 단계다(설계 4.1).
    "ceilings": [16, 24, 32],  # 지난 되돌아보기 뒤 이만큼 호출이 지나도 돌아오지 않으면 돌아오라고 청한다.
                               # 넷째부터는 마지막 값을 그대로 쓴다
    "grace": 8,                # 청한 뒤에도 이만큼 더 지나면 하네스가 실행 기록으로 대신 되돌아본다
    "hold_s": 150,            # 하네스가 대신 되돌아보는 동안 실행자의 다음 도구 호출을 붙잡는 상한
    "result_chars": 2500,     # 하네스가 '알게 된 것'을 적을 때 호출 결과마다 보는 앞부분
    "trace_chars": 90000,
    "failure_head": 150,      # 실패로 표시된 호출이 실제로 돌려준 것의 앞
    "failure_tail": 110,      # … 과 끝(원인 문구는 흔히 끝에 있다)
    "failure_budget": 2600,   # 한 번의 되돌아보기에 붙이는 실패 결과의 합. 넘으면 오래된 실패는 크기만 적는다
    "chart_chars": 12000,     # 판단 앞에 놓는 문제공간차트의 글자 수. 넘으면 앞선 기록을 한 줄씩으로 줄인다(빼지 않는다)
}

_cache = {"mtime": None, "value": {}}


def _file_settings():
    """world_pulse_config.json 의 conscious_supervisor.deep_execution. 파일이 바뀌면 다시 읽는다."""
    try:
        from world_pulse import PULSE_CONFIG_PATH
        mtime = PULSE_CONFIG_PATH.stat().st_mtime
        if mtime != _cache["mtime"]:
            raw = json.loads(PULSE_CONFIG_PATH.read_text(encoding="utf-8"))
            _cache.update(mtime=mtime, value=(raw.get("conscious_supervisor") or {}).get("deep_execution") or {})
    except (OSError, ValueError, ImportError):
        _cache.update(mtime=None, value={})
    return dict(_cache["value"])


def settings(config=None):
    """기본값 ← 감독이 기동 때 읽은 설정 ← 지금의 파일. 파일이 이기므로 재기동 없이 켜고 끈다."""
    own = (config or {}).get("deep_execution") or {}
    return {**DEFAULTS, **own, **_file_settings()}


def ordered_depth(framing):
    """사용자가 이 턴에 주문한 단계(의식이 옮겨 적은 수). 주문이 없으면 None."""
    ordered = (framing or {}).get("deep_execution")
    if isinstance(ordered, str) and ordered.strip().isdigit():
        ordered = int(ordered.strip())
    if isinstance(ordered, (int, float)) and not isinstance(ordered, bool) and ordered >= 0:
        return int(ordered)  # 주문한 만큼. 여기서 줄이면 사용자는 줄어든 것을 알 길이 없다
    return None


def depth_of(framing, cfg):
    """의식이 새로 규정한 일의 단계 = 사용자의 주문, 없으면 기본값. 꺼져 있으면 0."""
    if not cfg["enabled"] or not isinstance(framing, dict) or not framing:
        return 0
    if framing.get("needs_clarification"):
        return 0
    ordered = ordered_depth(framing)
    if ordered is not None:
        return ordered
    # 심층연구도 다른 THINK 턴과 같은 단계로 돈다(파일 머리말의 2026-12-16 항목).
    return int(cfg["default_depth"])


NO_PLAN = {"depth": 0, "ordered": False}


def turn_plan(framing, cfg):
    """감독과 실행자 안내가 동일한 정책 판본·요청 단계·배정을 읽는다."""
    if not cfg["enabled"] or not isinstance(framing, dict) or not framing or framing.get("needs_clarification"):
        return dict(NO_PLAN)
    level = depth_of(framing, cfg)
    plan = {"depth": level, "ordered": ordered_depth(framing) is not None}
    if cfg.get("policy") in (deep_pair.V1, deep_pair.V2):
        variant = deep_pair.variant_for(cfg["policy"])
        plan.update(policy=deep_pair.V2 if variant in deep_pair.VARIANTS[2:] else deep_pair.V1,
                    variant=variant, allocation=deep_pair.allocation(level, variant))
    return plan


def checkpoint_chart_instruction(research):
    action = ("다음 턴에도 이어 갈 판단은 self:project thread_update로 같은 연구 질문의 questions[].change에 "
              "근거·선택 이유와 next_probes를 저장한다. 이번 구간의 저장 판본은 자동 전달된다."
              if research else
              "길을 고르거나 닫았으면 chart={branch:길,judgment:그 이유}를 함께 보낸다"
              "(닫으면 state·reopen, 보였지만 가지 않는 길은 others). "
              "이번 구간에 kind=chart로 적은 걸음은 자동 전달된다.")
    return action + " 이번 구간에 해당 기록을 갱신할 이유가 없으면 unchanged_reason에 그 이유를 적는다."


def research_turn(controller):
    """이 턴에 연구 자료실이 붙어 있는가. 감독이 규정을 확정할 때 정해 둔 값을 쓴다(prepare).

    안내와 점검이 이 답 하나를 쓴다. (2026-11-26 이전: 명령의 차트 문단은 규정의 연구계획을, 점검 안내는 규정과
    자료실 연결을, 점검 관문은 실행 문맥을 봤다. 연구계획 없는 연구 대화에서는 차트를 쓰라는 안내를 따라도 점검이
    거절됐고, 자료실이 붙지 않는 심층연구에서는 점검이 차트를 받는데 명령에 차트 문단이 없었다.)
    """
    plan = getattr(controller, "_deep_plan", None)
    if isinstance(plan, dict) and "research" in plan:
        return bool(plan["research"])
    return bool((getattr(controller, "context", None) or {}).get("research"))


def execution_block(framing, *, plan=None, research=None):
    """실행자에게 전하는 안내. 이 턴에 도는 단계가 없으면 빈 문자열이다.

    plan 은 감독이 이미 정해 둔 것이 있을 때 건넨다(턴 도중의 재규정).
    research = 이 턴에 연구 자료실이 붙어 있는가. 건네지 않으면 plan 에 적힌 값, 그것도 없으면 지금 스레드의
    연구 문맥을 본다(명령을 처음 조립할 때는 자료실 연결 직후의 같은 스레드다).
    """
    try:
        if plan is None:
            plan = turn_plan(framing, settings())
    except Exception:
        return ""
    depth = plan["depth"]
    if depth <= 0:
        return ""
    framing = framing or {}
    if research is None:
        research = plan.get("research")
    if research is None:
        from research_context import current as research_current
        research = bool(research_current())
    first = str(framing.get("first_step") or "").strip()
    if plan.get("policy") in (deep_pair.V1, deep_pair.V2):
        return "\n".join([deep_budget.scope(depth), "첫 걸음(내부 제안) " + first,
            'kind="chart"의 chart.review에는 준비·진행이면 progress, 첫 실질 결과면 result, 선택이 바뀔 근거면 change, 모순이면 conflict를 적는다.'
            + (' 같은 결론의 검산은 confirm, 공유 근거는 chart.sources에 id와 revision을 함께 적는다.'
               if plan.get("variant") in deep_pair.VARIANTS[3:] else ''),
            '판단을 직접 요청할 때는 reframe(kind="checkpoint")의 evidence와 progress에 적는다. '
            '독립 작업은 wait=false로 이어간다. 판단이 필요한 선택만 기다린다. ' + checkpoint_chart_instruction(research),
            "같은 근거를 반복 보고하지 않는다. 새 쟁점이 없으면 마친다. 닫는 기록은 closing=true로 선택할 수 있다. "
            "추가 사용자 지시가 이전 조언보다 우선한다. 별도로 주문한 점검 횟수와 미수행 사유는 따로 보고한다."])
    lines = [f"심층실행 {depth}단계: 실행 도중 {depth}번, 정해진 지점에서 방향 담당자에게 돌아가 방향을 다시 받는다."]
    if first:
        lines.append("첫 걸음(내부 제안): " + json.dumps({"source": "consciousness", "field": "first_step",
                                                         "text": first}, ensure_ascii=False))
    lines += [
        "먼저 첫 걸음만 한다. 방향 담당자는 돌아와 적은 것만 보고 방향을 다시 잡으므로, 본 문제에 대해 새로 "
        "알게 된 것이 있어야 돌아갈 값이 있다. 날짜·기준선 확인이나 자료 읽기 같은 준비만 마친 때는 아직 돌아갈 "
        "때가 아니다. 첫 걸음이 알아 오기로 한 것을 얻은 때가 첫 걸음의 끝이다. "
        "첫 걸음에서 요청이 다 끝나는 가벼운 일이면 돌아가지 않고 마친다.",
        "첫 걸음을 마치면 reframe 도구를 kind=\"checkpoint\" 로 부른다. evidence 에 지금까지 알게 된 것"
        "(확인된 사실·수치·상태와 막힌 것), progress 에 다음에 하려는 것을 적는다. " + checkpoint_chart_instruction(research),
        "답이 올 때까지 다음 작업을 시작하지 않는다. 답에는 방향에 대한 판단과 다음에 돌아올 지점이 들어 있다. "
        "남은 횟수만큼 그 지점에서 같은 방법으로 돌아간다.",
        "마지막 답에도 다음 지점이 적혀 있으면, 거기에 닿았을 때 같은 방법으로 한 번 더 돌아가 한 것과 본 것을 적는다. "
        "그때는 방향 담당자가 답하지 않는다. 하네스가 기록하고 그 구간에서 센 것을 돌려준다.",
        "판단은 지금 상태에 비춰 확인한다. 따르지 않았으면 다음에 돌아갈 때 이유를 함께 적는다. "
        "돌아가지 않고 오래 가면 돌아오라는 청을 받는다. 그래도 가지 않으면 하네스가 실행 기록으로 대신 되돌아본다.",
    ]
    return "\n".join(lines)


# ── 지문 ───────────────────────────────────────────────────────────────────────

SYSTEM = ("당신은 진행 중인 일의 방향을 잡는 담당자다. 주어진 자료만으로 답한다. "
          "도구를 쓰지 않고 파일도 열지 않는다. 한국어로 간결하게 쓴다.")
# 판정 호출만 원문을 읽는다(2026-12-16, docs/REFLECTION_READS_THE_RECORD_DESIGN_2026_12_16.md). 다시 생각하기는 위 그대로다.
SYSTEM_READ = ("당신은 진행 중인 일의 방향을 잡는 담당자다. 주어진 자료와, supervision 도구의 op=\"evidence\" 로 읽은 "
               "원문만으로 답한다. 다른 도구는 쓰지 않고 파일도 열지 않는다. 한국어로 간결하게 쓴다.")

NOTE = """실행자가 정해진 지점에서 돌아오지 않았다. 아래 실행 기록(도구 호출과 결과 앞부분)을 읽고, 방향을 다시 보기 위한 자료로 **지금까지 알게 된 것**을 대신 적는다.
- 결과에서 실제로 확인된 사실·수치·상태만 적는다. 짐작은 '추정'이라고 표시한다.
- 아직 확인하지 못한 것과 막힌 것도 적는다.
- 앞으로 무엇을 할지와 평가는 적지 않는다.
- 항목으로, 1,200자 안팎.

[사용자 요청 원문]
{message}

[문제 규정]
{framing}

[지금까지의 실행 기록 — 도구 호출 {k}회. 결과는 앞부분만 보인다]
{trace}
"""

R1 = """실행자가 한 구간을 마쳤다. 아래는 그때까지 알게 된 것이다. 실행자가 부른 도구의 목록은 아직 보지 않는다(다음 단계에서 본다). 알게 된 것과 문제공간차트를 놓고 문제를 다시 생각한다.

[사용자 요청 원문]
{message}

[앞 대화에서 가져온 것 — 착수 때 요약함]
{history}

[착수 때 이 요청을 이렇게 읽었다 — 규정]
{framing}

[착수 때 정한 완료 기준]
{criteria}

[문제공간차트 — 착수할 때 적어 둔 것, 실행자가 적은 걸음과 닫은 길·가지 않은 길, 지난 되돌아보기]
{memo}

[지금까지 알게 된 것 — {by}]
{note}

다음을 쓴다(전체 1200자 안팎).
0. 요청 원문에는 없는데 착수 때의 읽기(규정·완료 기준·첫 걸음)나 지금까지의 걸음이 범위로 삼은 것 — 대상·출처·조건. 항목마다 누가 더했는지(사용자의 앞말 / 착수 때의 읽기 / 실행자)를 붙인다. 요청이 든 예가 범위가 된 것도 여기에 적는다. 그것이 사용자가 얻으려던 것을 줄이면 3번의 길에 그 밖으로 나가는 길을 넣는다. 없으면 '없음'.
1. 사용자가 이 요청으로 얻으려던 것이 지금 손에 있는가. 요청 원문과 완료 기준에서 읽는다. 산출물(보고서·파일)을 만드는 것과 그 산출물에 담으려던 것을 구분해서 답한다. 아직 없으면 무엇이 없는지 한 문장으로 적는다.
2. 알게 된 것으로 지금까지의 생각과 달라진 점(깨진 가정, 새로 드러난 사실). 없으면 '없음'.
3. 이 문제를 지금 처음 받았다면 갈 수 있는 서로 다른 길(2~4개). 대상의 단위·관계나 수학적 모형을 바꾸면 새 길이 열리는지도 살핀다. 길마다 얻는 것과 드는 것을 한 줄씩. 길의 상태는 셋뿐이다 — 가 봐서 안 된 길(닫음, 본 것을 근거로 적는다), 막혀서 못 간 길(닫음, 무엇이 확인되면 다시 열 수 있는지 붙인다), 아직 안 간 길. 드는 것이 크다는 것은 길을 닫는 이유가 아니다. 1번의 것이 아직 없으면 아직 안 간 길은 갈 순서를 붙여 남기고, 그것을 낼 수 있는데 차트에 없는 방법이 있으면 길에 넣는다. 차트에 '길N'으로 적힌 길을 가리킬 때는 그 번호와 이름을 그대로 쓰고, 여기서 새로 꼽는 길에는 번호를 붙이지 않고 이름으로 적는다.
4. 지금 가장 값진 다음 걸음 하나. 아직 확인하지 않은 사실 중, 그 결과에 따라 다음 행동이 달라지는 것이 있는가? 있다면 결과에 따라 무엇을 할지 적는다. 그 걸음이 1번의 것을 내지 못하면 이어서 갈 아직 안 간 길을 적는다. 탐색을 정리하는 것은 1번의 것이 손에 있거나, 아직 안 간 길이 남지 않았거나, 남은 길이 그것을 내지 못한다는 근거를 보았을 때다.
"""

R2 = """방금 알게 된 것만 놓고 문제를 다시 생각했다([다시 생각한 것]). 이제 실행자가 지금까지 한 일의 목록과 실행자가 다음에 하려는 것을 본다. 작업은 끝나지 않았고 실행자는 계속 일한다.
실행자를 감싸지도 깎지도 말고 판정한다. 이미 쓴 노력은 돌아오지 않으니 앞으로의 노력만 본다.
실행자가 하고 있는 일을 그만두라고 지시하지 않는다. 그 일이 무엇에 쓰이는지는 실행자가 더 잘 안다. 값이 의심되면 질문으로 적는다.
이번이 되돌아보기 {round}번째이고 모두 {depth}번이다.{last_note}

[사용자 요청 원문]
{message}

[다시 생각한 것]
{r1}
{reading}
[지금까지 한 일 — 도구 호출 {k}회, 그중 실패 {errors}회{source_failures}]
'실패'는 그 호출이 오류로 끝났다는 표시다. 결과의 일부는 돌아왔을 수 있어, 실패한 호출에는 실제로 돌아온 결과의 앞과 끝을 붙였다.
{actions}

[실행자가 다음에 하려는 것]
{stated}

다음을 쓴다.
0. [다시 생각한 것]이 닫았거나 '없다'·'안 된다'고 본 길, 그리고 이 판정이 정리(WRAP)로 가려 한다면 그 근거를 꼽는다. 그런 길마다 근거가 된 호출의 원문만 열어, 원문이 그 닫음을 받치는지 적는다(연 것과 본 것 한 줄씩). 원문이 받치지 않으면 그 길은 닫지 않는다. 닫는 길이 없으면 열지 않고 '닫는 길 없음'이라고 적는다.
1. 실행자가 가고 있는 길은 다시 생각한 길 가운데 어디에 해당하는가. 한두 문장.
2. 옮기거나 새로 열 갈래와 언어 조언: """ + LANGUAGE_REVIEW + """
언어 조언이 있으면 KEEP에서도 이 2번에 적는다. 새 갈래가 있으면 항목마다 얻는 것 / 추가로 드는 것(도구 호출 수·시간의 대략) / 이 판단을 뒤집을 관측. 실행자가 어차피 하게 될 일은 적지 않는다. 없으면 '없음'.
3. 실행자에게 물을 것: 값이 의심되는 일이 있으면 "이 일은 무엇에 쓰이는가" 꼴의 질문으로 적는다. [다시 생각한 것]이 얻으려던 것이 아직 없다고 했으면, 아직 안 간 길로 들어가는 일은 여기에 적지 않는다. 없으면 '없음'.
마지막 두 줄은 반드시 아래 형식으로 끝낸다.
NEXT: {next_rule}
VERDICT: KEEP 또는 SWITCH 또는 WRAP — 이유 한 문장
KEEP=지금 길로 계속한다. SWITCH=다른 길로 옮기거나 새 갈래를 연다. WRAP=현재 탐색을 정리할 때다 — 얻으려던 것이 손에 있거나, 아직 안 간 길이 남지 않았거나, 남은 길이 그것을 내지 못한다는 근거를 보았을 때. 그렇지 않은데 실행자가 정리하려 하면 KEEP 이나 SWITCH 로 판정하고 이어서 갈 길을 NEXT 에 적는다. WRAP 이면 요청 결과를 점검하고, 실행 가능한 잔여 작업이 있으면 다음 행동을 NEXT에 적는다.
"""

# R1 의 구획과 0번, R2 의 [메모와 원문] 구획과 0번(2026-12-16, docs/REFLECTION_READS_THE_RECORD_DESIGN_2026_12_16.md).
# - 의식은 실행자의 메모(중앙값 424자)만 보고 길을 닫았다. 그 구간의 결과 원문은 중앙값 4만 자였다. 에피소드의 한 턴
#   (35e9d90f)은 표시가로 계산해 길을 "선 아래"로 닫았는데 같은 구간의 원문에 그보다 높은 체결가가 있었다. 닫은 길은
#   아무도 다시 보지 않고 차트와 기억으로 옮겨 가므로, 닫는 근거만 원문으로 본다. "메모를 원문과 맞춰 보라"고 넓게
#   시킨 판은 매번 전부 읽었고(입력 10만~34만 토큰) 문제없던 지점의 판정까지 뒤집었다.
# - 규정은 [문제 규정]이라는 주어진 것으로 놓여 있었고, 규정이 요청을 좁힌 다섯 턴에서 되돌아보기가 그것을 짚은 적이
#   없었다. 앞 대화 요약을 따로 보이지 않은 판은 "사용자 강점이라는 근거가 없다"고 출처를 틀리게 적었다(7bd9a9e0).
# 넣은 것과 뺀 것을 기록된 지점의 입력으로 견준 자료: data/_backups/2026-12-16_reflection_reads_record_test/

# R1 의 2번에 붙인 두 문장(2026-11-27, 넣은 것과 뺀 것을 실제 턴의 입력으로 견줘 정했다 — 설계 14절).
# - 막혀서 가지 못한 길: 에피소드 6701 의 실행자가 "eBay는 접근 제한"이라고 적어 왔는데 다섯 번의 지도 어디에도 그 길이
#   없었다. 연구 턴은 실행자가 걸음을 적지 않아, 닫은 이유와 다시 열 조건이 남을 자리가 이 지도뿐이다.
# - 길의 이름: 에피소드 6702 의 의식이 제 길에 "길 1·2·3"을 붙였다. 차트의 길1(실행자가 적은 길)과 다른 길이라, 차트
#   끝의 "끝날 때 가던 길: 길1"이 의식의 길 1(다른 방법)로 읽혔다.

# R2 의 NEXT 줄에 적을 것. 실행자가 다시 돌아오는 차례와 돌아오지 않는 차례는 물을 것이 다르다.
# (2026-11-18, 에피소드 6220: 지문은 마지막 차례에도 "무엇까지 확인하고 다시 돌아오면 되는지"를 물었고, 의식은
# 그 줄에 "전달문에 설계 완성과 납품 완성의 구분 … 을 명시했는지 확인하면 된다"를 적었다. 하네스는 마지막
# 차례와 WRAP 에서 그 줄을 버렸다 — 실행자는 받지 못했고 최종 답변에 그 한계들이 빠졌다. 운영 기록의
# 되돌아보기 89번 가운데 53번에서 이 줄이 버려졌다.)
NEXT_RETURN = ("실행자가 무엇까지 확인하고 다시 돌아오면 되는지 한 문장. "
               "WRAP 으로 판정하면 돌아올 지점 대신 실행자가 끝내기 전에 확인할 것을 적는다")
NEXT_CLOSING = ("실행자가 끝내기 전에 확인할 것 한 문장. 얻으려던 것이 아직 없고 아직 안 간 길이 남았으면 "
                "끝내기 전에 갈 길을 적는다. 없으면 '없음'")
LAST_NOTE = (" 마지막 차례다. 실행자는 NEXT 에 적힌 것을 마치면 한 번 더 돌아와 적지만 그때는 당신이 답하지 않는다. "
             "이 판정과 그 뒤 실행자가 한 일은 하네스가 길 기록에 나란히 남긴다.")   # 형식 줄이 아니라 머리 문장에 붙인다
# (형식 줄에 이 사정을 같이 적었더니 의식이 그 문장까지 NEXT 에 옮겨 적었다 — 2026-11-18 예행 task_sysai_bd75233e.)
# (2026-12-06: 마지막 구간에도 끝을 뒀다 — 닫는 점검. "이 답 뒤로 실행자는 다시 돌아오지 않는다"는 사실이 아니게 돼
# LAST_NOTE 를 고쳤다. 의식의 판정이 달라지기를 기대하고 고친 문장이 아니다. NEXT_CLOSING 도 "…마지막으로 돌아와
# 적으면 되는지"로 고쳤다가 되돌렸다 — 기록된 마지막 차례 다섯 곳에서 3회씩 돌리니 판정은 같았지만 NEXT 가 여러 줄로
# 흩어진 답이 15회에 2회 나왔고(첫 줄만 전달된다), 대부분 "남은 일을 다 마친 뒤 돌아와 적는다"가 돼 돌아오는 지점이
# 끝으로 밀렸다. LAST_NOTE 만 고친 조합은 판정·형식·NEXT 의 꼴이 고치기 전과 15회 모두 같았다
# (docs/LAST_LEG_END_DESIGN_2026_12_06.md 11절, data/_backups/2026-12-06_last_leg_wording_test/).)


# ── 상태와 작업 메모 ────────────────────────────────────────────────────────────

def prepare(controller):
    """감독이 configure 때 턴을 여는 스레드에서 한 번 부른다. 이 턴의 단계를 정해 둔다."""
    try:
        plan = turn_plan(controller.framing, settings(getattr(controller, "config", None)))
    except Exception:
        plan = dict(NO_PLAN)
    research = (getattr(controller, "context", None) or {}).get("research")
    plan["research"] = bool(research)   # 이 턴이 연구인가는 여기서 한 번 정한다(research_turn)
    controller._deep_plan = plan
    run = getattr(controller, "input_run", None)
    if run and controller.framing and not controller.framing.get("needs_clarification"):
        if run.policy is None:
            if not plan.get("policy") and run.budget_store:
                # 새 작업의 설정을 횟수제로 되돌려도 이미 시작한 예산 작업을 덮어쓰지 않는다.
                try:
                    balance = run.budget_store.deep_balance(controller.task)
                except Exception:
                    balance = True  # bind에서 복구 실패를 기록하고 배정을 차단한다.
                if balance:
                    plan["policy"] = deep_pair.V2
            run.policy = plan.get("policy", "count_v1")
        elif run.policy in (deep_pair.V1, deep_pair.V2):
            plan["policy"] = run.policy
        else:
            plan.pop("policy", None)
            plan.pop("allocation", None)
    if plan.get("policy") in (deep_pair.V1, deep_pair.V2):
        deep_budget.bind(controller, plan)
    channel = getattr(controller, "_framing_channel", None)
    chart = getattr(channel, "chart", None) if controller.framing or research else None
    if channel:
        channel.research_context = research
    if chart is not None:
        try:
            chart.structured_review = bool(getattr(controller, "deep_budget", None) and controller.deep_budget.selective)
            chart.begin(controller.framing)
            plan["chart_revision"] = chart.steps
        except Exception:
            pass  # 길 기록을 잇지 못해도 턴은 간다
    return plan


def _state(controller):
    # 감시자와 첫 비동기 점검이 동시에 진입해도 대기열은 한 번만 만든다.
    with controller.lock:
        return _locked_state(controller)


def _locked_state(controller):
    state = getattr(controller, "_deep", None)
    if state is None:
        cfg = settings(getattr(controller, "config", None))
        plan = getattr(controller, "_deep_plan", None)
        if plan is None:
            plan = turn_plan(controller.framing, cfg)
        eligible = (getattr(controller, "enabled", False)
                    and getattr(controller, "request_intent", "task") == "task")
        state = controller._deep = {
            "chart_revision": plan.get("chart_revision", 0), "question_offset": 0,
            "cfg": cfg, "depth": plan["depth"] if eligible else 0, "done": 0,
            "ordered": plan["ordered"], "last_calls": 0, "next": "", "memo": [],
            "nudged_at": None, "busy": threading.Event(),
            # end = 의식이 더 돌아오지 않게 된 차례(마지막 차례·WRAP)의 판정. 닫는 점검이 여기에 적힌다.
            "end": None, "last_at": None}
        if eligible and plan.get("policy") in (deep_pair.V1, deep_pair.V2):
            state["policy"] = plan["policy"]
            state["queued"] = {}
            state["observed"] = state["chart_revision"]
            controller.log("deep.started", role="harness", depth=state["depth"], **controller.deep_budget.snapshot())
        elif state["depth"] > state["done"]:
            controller.log("deep.started", role="harness", depth=state["depth"], done=state["done"],
                           ceilings=cfg["ceilings"])
    return state


@contextmanager
def _turn_context(controller):
    """턴의 실행 문맥(궤적 손잡이 포함)을 이 스레드에 잠깐 입힌다.

    실행자가 CLI 면 되돌아보기 요청은 MCP 재진입 스레드에서 온다. 그 스레드에는 턴의 궤적이 없어
    사건이 원장에 남지 않는다(2026-11-15 실측: deep.reflection 이 턴 저장소에만 남았다).
    """
    from thread_context import restore, snapshot
    previous = snapshot()
    restore(controller.context)
    try:
        yield
    finally:
        restore(previous)


def _ceiling(cfg, index):
    gaps = cfg["ceilings"] or DEFAULTS["ceilings"]
    return gaps[min(index, len(gaps) - 1)]


def _decision_memo(controller, state, pending_round=None):
    """되돌아보기가 읽는 작업 메모 = 문제공간차트. 착수, 실행자의 걸음, 지난 되돌아보기가 쌓인 순서대로 있다.

    pending_round = 지금 하려는 되돌아보기의 번호. 그 점검과 함께 낸 걸음은 관측문을 다시 싣지 않는다 —
    같은 글이 [지금까지 알게 된 것]에 있다.
    """
    from reframe import chart_for_judgment
    return chart_for_judgment(controller._framing_channel, budget=int(state["cfg"]["chart_chars"]),
                              pending_round=pending_round, always=True)


def save_chart(controller, reason):
    """차트 글을 턴 저장소에 남기고 사건 chart.snapshot 에 건다 — 되돌아볼 때마다, 그리고 턴을 닫을 때.

    사람이 보는 길(주행기록의 '원문 페이지')이 problem_chart.json 이 가리키는 문서를 연다. 기록이 없거나 지난
    저장 뒤로 달라진 것이 없으면 아무것도 하지 않는다. 관측용이다 — 못 써도 턴은 간다.

    마지막 판본과 손잡이는 턴 저장소의 다른 파일과 달리 7일 청소에서 남는다(episode_recall.path_record_keep).
    """
    try:
        channel = getattr(controller, "_framing_channel", None)
        chart = getattr(channel, "chart", None)
        if chart is None:
            return None
        from problem_chart import sync_research
        sync_research(chart, getattr(channel, "research_context", None))
        from execution_chart import persist
        state = getattr(controller, "execution_chart", None)
        response = controller.store.text if getattr(controller.store, "version", 0) else ""
        return persist(chart, channel.current, state.store if state else controller.store,
                       getattr(controller, "task", None), state.log if state else controller.log, reason, response)
    except Exception:
        __import__("logging").getLogger(__name__).exception("문제공간차트 판본 저장 실패")
        return None



# ── 되돌아보기 ─────────────────────────────────────────────────────────────────

def _clip(text, limit):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[:limit] + f"…(+{len(text) - limit}자)"


def _result_text(controller, ref, limit):
    try:
        return controller.store.read_evidence(ref["id"], 0, limit)["text"]
    except Exception:
        return ""


def _failure_returned(controller, ref, head, tail):
    """실패로 표시된 호출이 실제로 돌려준 것의 앞과 끝. 읽지 못하면 빈 문자열."""
    try:
        text = controller.store.read_evidence(ref["id"], 0, None)["text"]
    except Exception:
        return ""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(text) <= head + tail:
        return f"결과 {len(text)}자: {text}"
    return f"결과 {len(text)}자 — 앞: {text[:head]} … 끝: {text[-tail:]}"


def _failures_returned(controller, cfg, rows):
    """실패한 호출마다 붙일 결과 발췌. 가까운 실패부터 예산을 쓰고, 예산이 다하면 크기만 적는다.

    (2026-11-16, 에피소드 6142: 한 일 목록에는 '실패' 표시와 입력 앞부분만 있었다. 한 명령에 묶인 두
    읽기 가운데 뒤쪽만 실패한 호출을 의식이 세 번의 되돌아보기에서 "읽기 실패"로 짚었고, 마지막
    판정의 주된 근거가 됐다. 실제로는 앞쪽 읽기가 돌아와 있었고 원인 문구는 결과의 끝에 있었다.)
    """
    head, tail, budget = int(cfg["failure_head"]), int(cfg["failure_tail"]), int(cfg["failure_budget"])
    returned = {}
    for index in range(len(rows), 0, -1):
        row = rows[index - 1]
        if not row.get("is_error"):
            continue
        ref = row.get("result") or {}
        text = _failure_returned(controller, ref, head, tail) if budget > 0 else ""
        budget -= len(text)
        returned[index] = text or f"결과 {ref.get('chars', '?')}자(싣지 않음)"
    return returned


def _given(controller, inp, limit=110, tail=50):
    """목록 한 줄에 보이는 입력. 길면 앞과 끝을 함께 보이고 전문의 ID 를 붙인다.

    (2026-12-16: 한 줄 명령 400자의 끝에 정작 한 일이 있었는데 목록에는 앞 110자만 보였다. 끝난 턴을 읽은 독자가
    그 목록을 보고 "그 코드를 돌리지 않았다"고 잘못 적었다 — e6a00704 의 호출 19.)
    """
    excerpt = re.sub(r"\s+", " ", str(inp.get("excerpt") or "")).strip()
    if len(excerpt) <= limit and not (inp.get("chars") or 0) > len(str(inp.get("excerpt") or "")):
        return excerpt
    try:
        text = re.sub(r"\s+", " ", controller.store.read_evidence(inp["id"], 0, None)["text"]).strip()
    except Exception:
        return _clip(excerpt, limit)
    if len(text) <= limit:
        return text
    return f"{text[:limit - tail]} … {text[-tail:]} (입력 {len(text)}자, 전문 {inp['id']})"


def _raw_mark(row):
    """목록 한 줄 끝에 붙는 결과 원문의 크기와 ID. 판정 호출이 닫는 길의 근거를 이것으로 연다."""
    ref = row.get("result") or {}
    return f"  → 원문 {ref.get('chars', '?')}자 {ref['id']}" if ref.get("id") else ""


def span_chars(controller, since):
    """since 번째 호출 뒤에 돌아온 결과 원문의 글자 수 합. 세지 못하면 None."""
    try:
        return sum(int((row.get("result") or {}).get("chars") or 0) for row in controller.store.tool_index(limit=400)[since:])
    except Exception:
        return None


def trace_of(controller, cfg, *, per_result=None):
    """(호출 수, 실패 수, 결과를 담은 기록, 한 줄씩의 목록).

    per_result=0 이면 기록에 결과를 싣지 않는다. 한 줄씩의 목록에는 줄마다 결과 원문의 크기와 ID 가, 실패한 호출에는
    결과 앞·끝이 붙는다.
    """
    rows = controller.store.tool_index(limit=400)
    k = len(rows)
    per = max(600, min(cfg["result_chars"], cfg["trace_chars"] // max(k, 1))) if per_result is None else per_result
    returned = _failures_returned(controller, cfg, rows)
    full, brief = [], []
    for index, row in enumerate(rows, 1):
        name = str(row.get("name", "")).rsplit("__", 1)[-1]
        failed = " 실패" if row.get("is_error") else ""
        given = _clip((row.get("input") or {}).get("excerpt", ""), 240)
        if per:
            full.append(f"[{index}] {name}{failed}\n  입력: {given}\n"
                        f"  결과(앞 {per}자): {_clip(_result_text(controller, row.get('result') or {}, per + 200), per)}")
        brief.append(f"[{index}] {name}{failed} — {_given(controller, row.get('input') or {})}{_raw_mark(row)}"
                     + (f"\n    {returned[index]}" if index in returned else ""))
    return k, sum(bool(r.get("is_error")) for r in rows), "\n".join(full), "\n".join(brief)


def _ask(controller, prompt, *, reads=False):
    """의식에게 묻는다. 빈 답은 판정이 아니다 — '계속'으로 읽지 않고 실패로 올린다.

    (2026-11-16, 에피소드 6119: 예산 심사에서 불리지 않은 되돌아보기가 빈 답을 냈고, 그것이 KEEP 으로
    읽혀 실행자에게 "지금 길로 계속한다"로 전달됐다. 최종 보고에도 점검을 마쳤다고 적혔다.)
    """
    from supervisor_runtime import invoke
    # reads=판정 호출 — 닫는 길의 근거가 된 호출의 원문을 감독 도구로 읽을 수 있다. 그 밖의 호출은 도구가 없다.
    if getattr(controller, "deep_budget", None):
        state = controller._deep
        deep_budget.valid(controller, state)
        users = controller.input_run.users if controller.input_run else []
        prompt = (deep_budget.scope(state["depth"]) + "\n" +
                  "\n".join("사용자 추가 지시 " + r["instruction"] for r in users) + "\n" + prompt)
    text = (invoke(controller, prompt, planning_prompt=SYSTEM_READ, phase="reflect", reads=True) if reads
            else invoke(controller, prompt, planning_prompt=SYSTEM, phase="reflect")) or ""
    budget = getattr(controller, "deep_budget", None)
    if budget and budget.paired and (budget.unknown or budget.causes):
        raise RuntimeError("심층 판단 보류 · " + (budget.reason or budget.settlement))
    if not text.strip():
        why = (getattr(controller, "call_stop", None) or {}).get("reason") or "빈 응답"
        raise RuntimeError("의식이 답하지 못했다 — " + str(why))
    return text


def parse_verdict(text):
    found = re.findall(r"VERDICT:\s*\**\s*(KEEP|SWITCH|WRAP)\s*\**\s*(?:—|–|-)?\s*(.*)", text or "")
    return (found[-1][0], found[-1][1].strip()) if found else ("KEEP", "")


def parse_next(text):
    found = re.findall(r"^[ \t]*\**NEXT\**:[ \t]*(.+)$", text or "", flags=re.M)
    return found[-1].strip() if found else ""


def _criteria_text(framing):
    rows = (framing or {}).get("criteria") or []
    if not isinstance(rows, list):
        return str(rows)
    return "\n".join("- " + (r.get("text", "") if isinstance(r, dict) else str(r)) for r in rows) or "(없음)"


def _decision_records(controller, state):
    from research_context import question_decisions_since
    revision = controller._framing_channel.chart.steps
    pins = question_decisions_since(controller.context.get("research"), state["question_offset"])
    return revision, pins


def _observed(controller, state, since):
    """R1 의 [지금까지 알게 된 것] 뒤에 붙는 두 구획 — 하네스가 센 조회 내역과 이 턴의 여력.

    (2026-12-06, 12-01 매물찾기 회차: 실행자가 "검색어 5개, 판매완료 0건"이라고 적어 올렸고 의식은 "저등급
    매물이 드물다"로 읽어 길을 닫았다. 가장 넓은 조회는 덜 받은 채 `??` 로 빈 목록이 돼 있었다. 계획은 매번
    "조회 2~3회"였다 — 호출 수에도 시간에도 상한이 없다는 것을 의식은 몰랐다. 지문에 묻는 말을 더한 판은
    6번 중 5번 같은 걸음을 냈고, 입력에 이 사실을 놓은 판은 근거가 약하다고 읽었다 — 설계 3절.)
    지문은 고치지 않는다. 못 만들면 붙이지 않는다.
    """
    try:
        import time
        from observation_ledger import capacity, observed_since
        parts = [observed_since(controller.store, since),
                 capacity(controller.store, time.monotonic() - controller.started, state["depth"])]
        return "".join("\n\n" + part for part in parts if part)
    except Exception:
        __import__("logging").getLogger(__name__).exception("조회 내역 구획을 만들지 못했다")
        return ""


def _reading(controller, note, by, since):
    """R2 의 [메모와 원문] 구획 — 메모가 얼마나 줄인 글인지와 원문을 여는 법. 사실만 적는다."""
    raw = span_chars(controller, since)
    size = f"그 구간의 도구 결과 원문은 {raw:,}자다. " if raw is not None else ""
    who = "실행자가 적어 온" if by == "executor" else "하네스가 실행 기록에서 적은"
    return ("\n[메모와 원문]\n"
            f"이번 구간에 알게 된 것으로 {who} 메모는 {len(note.strip()):,}자이고, {size}[다시 생각한 것]은 그 메모만 보고 쓴 것이다. "
            "아래 목록의 줄마다 결과 원문의 크기와 ID 가 붙어 있다(입력이 길면 입력 전문의 ID 도). supervision 도구에 "
            'op="evidence", id=그 ID 를 주면 읽는다 — 한 번에 12,000자까지이고, 이어 읽으려면 offset 을 준다.\n'
            "메모:\n" + note.strip() + "\n")


def _source_failures(controller):
    """R2 머리의 실패 수에 붙이는 원천 실패 수. 호출이 오류 없이 끝나도 그 안의 조회는 실패했을 수 있다."""
    try:
        from observation_ledger import source_failure_count
        n = source_failure_count(controller.store)
        return f". 오류 없이 끝난 호출 안에서 실패했거나 덜 받은 조회는 {n}건" if n else ""
    except Exception:
        return ""


def _unnamed(controller, budget):
    """(이름 없이 되풀이된 명사 결합, 그것을 적은 구획) — 명사 설계서 §18. 세지 못해도 되돌아보기는 그대로 간다.

    조언을 SEND 한 줄로만 받는 판본에는 싣지 않는다 — 이름 제안은 실행자의 다음 행동을 바꾸는 조언이 아니다.
    """
    if budget and budget.selective:
        return [], ""
    try:
        from noun_recurrence import recurring, telling
        rows = recurring(controller.task)
        return rows, telling(rows)
    except Exception:
        __import__("logging").getLogger(__name__).exception("되풀이된 명사 결합을 세지 못했다")
        return [], ""


def _round(controller, state, *, note, by, stated="", records=None):
    """되돌아보기 한 번. 잠금은 부르는 쪽이 쥔다. note 가 None 이면 하네스가 실행 기록에서 대신 적는다."""
    state["done"] += 1  # 호출이 실패해도 같은 지점을 되풀이하지 않는다
    revision, pins = records if records is not None else _decision_records(controller, state)
    state["chart_revision"] = revision
    state["question_offset"] += len(pins)
    cfg, framing = state["cfg"], controller.framing or {}
    task = str(framing.get("task_framing") or "")
    k, errors, trace, actions = trace_of(controller, cfg, per_result=None if note is None else 0)
    since, state["last_calls"] = state["last_calls"], k
    chart = controller._framing_channel.chart
    observed = ""
    try:
        if note is None:
            note = _ask(controller, NOTE.format(message=controller.message, framing=task, k=k, trace=trace))
        observed = _observed(controller, state, since)
        # 이번 구간에 저장한 연구 질문 판본의 영수증은 차트의 걸음 자리에 실려 온다(_decision_memo 가 잇는다).
        budgeted = bool(state.get("policy"))
        budget = controller.deep_budget if budgeted else None
        template = R2
        if budget and budget.selective:
            template = deep_review.CONTEXT + deep_review.FORMAT
        elif budgeted:
            template = R2.replace("이번이 되돌아보기 {round}번째이고 모두 {depth}번이다.{last_note}",
                                  "심층실행 {depth}단계 · 판단 번호 {round}")

        unnamed, unnamed_text = _unnamed(controller, budget)

        def comparison(independent, *, capture=False):
            extra = changes = ""
            if budget and budget.selective:
                changes = deep_review.action_context(controller, state, capture=capture)
            elif budget and budget.paired:
                extra = "첫 결론에 필요한 원문부터 열고 열람 마감 뒤에는 확인한 근거로 판정한다."
            if budget and budget.selective and not k:
                reading = ("[관측 메모]\n" + note.strip() +
                           "\n열람할 도구 결과가 없다. 선택지나 가설은 원문 ID가 아니다. "
                           "기각·종료는 보류하고 CLOSE에는 빈 배열을 쓴다.")
            else:
                reading = _reading(controller, note, by, since) + unnamed_text
            if budget and not budget.selective:
                # 다시 생각하는 동안에도 실행자는 일한다. 그 사이의 걸음까지 놓고 대조한다.
                state["compared_at"] = deep_budget.chart_mark(controller)
                extra += deep_budget.progress_since(controller, state["before_review"],
                                                    "다시 생각하는 동안 실행자가 적은 걸음")
            text = template.format(message=controller.message, r1=independent, k=k, errors=errors, changes=changes,
                                   reading=reading,
                                   source_failures=_source_failures(controller),
                                   actions=actions or "(아직 없음)", stated=stated or "(적지 않음)",
                                   round=state["done"], depth=state["depth"],
                                   last_note=LAST_NOTE if state["done"] >= state["depth"] else "",
                                   next_rule="다시 판단할 근거 변화 또는 없음" if budgeted else
                                   NEXT_CLOSING if state["done"] >= state["depth"] else NEXT_RETURN)
            return text + extra

        cached = None
        if budget:
            state["before_review"] = deep_budget.chart_mark(controller)
        if budget and budget.paired:
            budget.forecast = SYSTEM_READ + comparison("")
            cached = budget.hypotheses.get(state["issue"])
            budget.reusing = bool(cached and controller.conditions_valid(cached["conditions"]))
        if budget and budget.paired and budget.reusing:
            rethink = cached["text"]
            budget.pair_id = cached["pair_id"]
            controller.log("deep.reused", issue=state["issue"], evidence=cached["ref"])
        else:
            rethink = _ask(controller, R1.format(message=controller.message, framing=task, criteria=_criteria_text(framing),
                                                 history=str(framing.get("history_summary") or "").strip() or "(없음)",
                                                 memo=_decision_memo(controller, state, pending_round=state["done"]),
                                                 note=note + observed,
                                                 by="실행자가 적음" if by == "executor" else "하네스가 실행 기록에서 적음"))
            if budget and budget.paired:
                ref = controller.store.evidence(rethink)
                premises = dict(state["conditions"])
                budget.hypotheses[state["issue"]] = dict(text=rethink, ref=ref, conditions=premises, pair_id=budget.pair_id)
                controller.log("deep.hypothesis", issue=state["issue"], evidence=ref, conditions=premises,
                               pair_id=budget.pair_id, verified=False)
        if budget and budget.selective:
            k, errors, _, actions = trace_of(controller, cfg, per_result=0)
        raw_judgment = _ask(controller, comparison(rethink, capture=True), reads=True)
        judgment = raw_judgment
        if budgeted:
            deep_budget.valid(controller, state)
            if budget.selective:
                judgment = deep_review.normalize(judgment)
            if not re.search(r"VERDICT:\s*\**\s*(KEEP|SWITCH|WRAP)", judgment):
                raise ValueError("유효한 판정 누락")
            if budget.paired:
                verdict = parse_verdict(judgment)[0]
                closing = verdict == "WRAP" or _closures_checked(judgment)
                if closing and not budget.read_ids:
                    raise ValueError("기각·종료 근거 원문 미확인")
                if budget.selective:
                    send, delivery = deep_review.parse(judgment, budget, verdict, closing=closing)
            budget.hypotheses.pop(state["issue"], None)
    except Exception as exc:
        # 이루어지지 않은 차례를 메모에 남긴다. 다음 되돌아보기가 이 사실을 읽는다. 적어 온 것은 버리지 않는다.
        failed = {"round": state["done"], "by": by, "calls": k, "failed": str(exc)}
        if note and note.strip():
            failed["learned"] = note.strip()
        if state.get("policy"):
            failed.update(policy=state["policy"], issue=state["issue"],
                          budget=controller.deep_budget.snapshot())
            if prior := controller.deep_budget.hypotheses.get(state["issue"]):
                failed["hypothesis_ref"] = prior["ref"]
        state["memo"].append(failed)
        chart.add_map(failed, state["depth"])
        save_chart(controller, "reflection")
        raise
    verdict, reason = parse_verdict(judgment)
    body = re.sub(r"\n?\s*\**(NEXT|VERDICT)\**:.*$", "", judgment.strip(), flags=re.S).strip()
    if budget and budget.selective:
        body = re.sub(r"^(?:CLOSE|SEND):.*$", "", body, flags=re.M).strip()
    row = {"round": state["done"], "by": by, "calls": k, "learned": note.strip(), "rethink": rethink.strip(),
           "verdict": verdict, "reason": reason, "judgment": body, "next": parse_next(judgment)}
    if budgeted:
        row.update(policy=state["policy"], issue=state["issue"], budget=controller.deep_budget.snapshot())
        if budget.selective:
            row.update(send=send, delivery=delivery)
            controller.log("deep.transmission", issue=state["issue"], decision=delivery,
                           evidence=controller.store.evidence(send) if send else None)
    if unnamed:
        from noun_recurrence import offered
        offered(unnamed, controller.task)
        controller.log("deep.naming", role="harness", shapes=[r["shape"] for r in unnamed])
    state["memo"].append(row)
    chart.add_map(row, state["depth"])   # 의식의 지도 — 다시 꼽은 길과 판정을 원문 그대로 차트에 쌓는다
    state["next"] = row["next"]
    state["nudged_at"] = None
    state["last_at"] = time.monotonic()
    if budgeted or verdict == "WRAP" or row["round"] >= state["depth"]:
        # 이 답 뒤로 의식은 돌아오지 않는다. 실행자가 한 번 더 돌아와 적는 닫는 점검이 이 판정 옆에 놓인다.
        state["end"] = {"round": row["round"], "verdict": verdict, "reason": reason, "next": row["next"],
                        "calls": k, "returned": False}
    save_chart(controller, "reflection")
    controller.log("deep.reflection", role="consciousness", round=row["round"], depth=state["depth"], calls=k,
                   by=by, verdict=verdict, reason=reason, next=row["next"],
                   **({"policy": state["policy"], "issue": state["issue"], "budget": row["budget"]} if budgeted else {}),
                   learned=controller.store.evidence(note),
                   **({"observed": controller.store.evidence(observed)} if observed else {}), rethink=controller.store.evidence(rethink),
                   judgment=controller.store.evidence(raw_judgment))
    return row


def _nothing(text):
    """'없음'으로 읽히는 한 줄인가(빈 줄 포함)."""
    return re.sub(r"[\s*.:·\-—'\"]", "", str(text or "")) in ("", "없음", "없다")


def _closures_checked(judgment):
    """판단 본문의 0번에 닫는 길을 원문과 맞춰 본 글이 있는가. '닫는 길 없음'이거나 0번이 없으면 없다고 본다."""
    found = re.search(r"^[\s#*]*0\s*[.)](.*?)(?=^[\s#*]*1\s*[.)]|\Z)", judgment or "", flags=re.M | re.S)
    if not found:
        return False
    body = found.group(1)
    return not (_nothing(body) or re.search(r"닫(는|은) 길\s*(이\s*)?없", body))


def _has_points(judgment):
    """판단 본문에 실행자에게 전할 갈래나 질문이 있는가. 둘 다 '없음'이라고 읽힐 때만 없다고 본다.

    읽지 못하면 있다고 본다 — 전할 것을 버리는 쪽보다 한 번 더 전하는 쪽이 싸다.
    """
    if _closures_checked(judgment):
        return True
    # 제목 다음 줄에 쓴 조언도 KEEP에서 보존한다.
    found = dict(re.findall(r"^[ \t*]*([23])\s*[.)][ \t*]*(.*?)(?=^[ \t*]*(?:[23]\s*[.)]|NEXT:|VERDICT:)|\Z)",
                            judgment or "", flags=re.M | re.S))
    if set(found) != {"2", "3"}:
        return bool((judgment or "").strip())
    return any(not _nothing(line.split(":", 1)[-1]) for body in found.values() for line in body.splitlines())


def _closing(row, state):
    """이 답 뒤로 실행자가 돌아오지 않는 차례(마지막 차례·WRAP)에 의식이 적은 '끝내기 전에 확인할 것'. 없으면 빈 문자열."""
    ends = row["verdict"] == "WRAP" or row["round"] >= state["depth"]
    return "" if not ends or _nothing(row["next"]) else str(row["next"]).strip()


def _guidance(row, state, *, stated=""):
    """실행자가 읽을 본문 — 판단, 의식이 적은 갈래와 질문, 다음 지점, 남은 횟수.

    판단 본문(가고 있는 길·옮기거나 새로 열 갈래·실행자에게 물을 것)은 판정이 무엇이든 붙인다. 처음에는
    '계속'이면 사유 한 줄만 보냈다 — 에피소드 6192 에서 의식이 새 갈래 둘과 질문 둘을 적고 "그것은 지금 길
    위에서 조정하면 된다"며 '계속'으로 판정했는데, 실행자는 그 둘이 무엇인지 받지 못했다. 값이 의심되는 일은
    질문으로 전한다는 설계(4.5)와도 어긋났다.

    의식이 마지막 줄(NEXT)에 적은 것은 차례가 무엇이든 '다음 지점'으로 전한다. 처음에는 돌아올 차례가 없다는 이유로
    마지막 차례와 WRAP 에서 그 줄을 버렸는데, 의식은 바로 그 줄에 최종 전달문이 밝혀야 할 것을 적고 있었다
    (에피소드 6220·6221). 그 뒤 '끝내기 전에 확인할 것'으로 전했다가(2026-11-18), 마지막 구간에도 돌아와 적는 끝을
    두면서 앞 차례와 같은 꼴로 맞췄다(2026-12-06, 아래 '마지막 구간의 끝'). 의식이 더 돌아오지 않는 차례에 돌아오는
    곳은 하네스다.
    """
    left = state["depth"] - row["round"]
    head = {"KEEP": "지금 길로 계속한다.",
            "SWITCH": "방향을 옮기거나 새 갈래를 연다.",
            "WRAP": "현재 탐색을 정리한다. 요청한 결과를 대조하고, 실행 가능한 잔여 작업은 같은 턴에서 이어간다."}[row["verdict"]]
    lines = [f"[심층실행 되돌아보기 {row['round']}/{state['depth']}] {head}"
             + (f" 이유: {row['reason']}" if row["reason"] else "")]
    if row["judgment"] and (row["verdict"] != "KEEP" or _has_points(row["judgment"])):
        lines.append(row["judgment"])
    if row["verdict"] != "WRAP" and left > 0:
        lines.append("다음 지점: " + ("다음 구간에서 새로 알게 된 것이 생겼을 때" if _nothing(row["next"]) else row["next"])
                     + f" — 거기에 닿으면 reframe 도구를 kind=\"checkpoint\" 로 다시 부른다(남은 되돌아보기 {left}번).")
    else:
        closing = _closing(row, state)
        if closing:
            # 앞 차례와 같은 꼴로 전한다. 실행자는 "다음 지점 — 닿으면 다시 부른다"로 받은 구간은 지시대로 하고 돌아왔고,
            # "끝까지 진행한다. 끝내기 전에 확인할 것"으로 받은 새 조사는 줄였다(에피소드 7279). 돌아오는 곳은 하네스다.
            lines.append("다음 지점: " + closing + " — 거기에 닿으면 reframe 도구를 kind=\"checkpoint\" 로 한 번 더 불러 "
                         "한 것과 본 것을 evidence 에 적는다(남은 되돌아보기 0번 — 이번에는 방향 담당자가 답하지 않는다. "
                         "하네스가 기록하고 이 구간에서 센 것을 돌려준다). 그 뒤에 마무리한다.")
        elif row["verdict"] != "WRAP":
            lines.append("되돌아보기를 모두 마쳤다. 끝까지 진행한다.")
        if not _nothing(stated) and stated != closing:
            lines.append("실행자가 점검 때 적은 다음 행동: " + stated
                         + "\n이 행동이 요청을 마치는 데 여전히 필요하고 실행 가능하면 제출 전에 수행한다.")
        if not closing:   # 돌아올 지점이 없다. 이유를 적을 곳은 최종 보고뿐이다
            lines.append("이 판단은 지금 상태에 비춰 확인한다. 따르지 않으면 최종 보고에 이유를 적는다.")
            return "\n".join(lines)
    # 돌아올 지점이 있는 차례 — 이유는 돌아와 적는 글에 둔다. 보고서는 사람이 읽는 한 장이고 과정은 기록에 둔다(2026-11-29).
    lines.append("이 판단은 지금 상태에 비춰 확인한다. 따르지 않았으면 다시 부를 때 이유를 함께 적는다.")
    return "\n".join(lines)


# ── 마지막 구간의 끝 (2026-12-06, docs/LAST_LEG_END_DESIGN_2026_12_06.md) ─────────────────────────────
# 앞 구간은 모두 "돌아와 적는다"로 끝난다. 그 호출에 걸음이 실려 차트에 남고, 하네스가 조회 내역을 세고, 의식이 읽는다.
# 마지막 구간만 최종 답으로 끝나, 의식의 마지막 판정과 그 뒤에 일어난 일을 나란히 보는 자리가 없었다(심층실행 102턴
# 어디에도 없었고, 마지막 되돌아보기 뒤에 호출이 있은 95턴의 69턴은 차트에 걸음이 없다). 에피소드 7279 에서 의식은
# 마지막 차례에 "정리 전에 온비드 낙찰을 넓혀 맞춘다"고 판정했고 실행자는 이미 본 품목을 다시 조회한 뒤 정리했다.
# 그래서 마지막 구간에도 같은 끝을 둔다 — 돌아오는 곳은 의식이 아니라 하네스다.
# 2026-11-16 에 없앤 '끝내기 전 확인'과 다르다: 모델을 부르지 않고, 판정도 보완 요구도 내지 않고, 답을 막지 않는다.

def _after(controller, since):
    """since 번째 도구 호출 뒤 — (호출 수, 바깥을 본 호출 수, 바깥에 작용한 호출 수, 조회 내역 구획).

    세지 못하면 (None, None, None, "").
    """
    try:
        from observation_ledger import after
        return after(controller.store, since)
    except Exception:
        __import__("logging").getLogger(__name__).exception("마지막 구간의 호출을 세지 못했다")
        return None, None, None, ""


def _write_ending(controller, state, *, closed):
    """끝 기록 — 의식의 마지막 판정과 그 뒤에 일어난 일을 하네스가 차트에 나란히 적는다. 이루어진 되돌아보기가 없으면 None."""
    last = next((row for row in reversed(state["memo"]) if not row.get("failed")), None)
    if last is None:
        return None
    end = state.get("end") or {}
    total, outside, acted, observed = _after(controller, last["calls"])
    began = state.get("last_at")
    elapsed = int(time.monotonic() - began) if began is not None else 0
    if not closed and end:   # 지금이 닫는 점검이다. 여기까지의 수를 따로 남긴다 — 그 뒤의 정리에 쓴 호출과 섞이지 않게
        end.update(closing_calls=total, closing_outside=outside, closing_acted=acted, closing_s=elapsed)
    fields = {"round": last["round"], "depth": state["depth"], "verdict": last["verdict"], "reason": last["reason"],
              "next": "" if _nothing(last["next"]) else str(last["next"]).strip(),
              "terminal": bool(end), "returned": bool(end.get("returned")), "note": end.get("note", ""),
              "stated": end.get("stated", ""), "closing_calls": end.get("closing_calls"),
              "closing_outside": end.get("closing_outside"), "closing_acted": end.get("closing_acted"),
              "closing_s": end.get("closing_s"),
              "calls_after": total, "outside_after": outside, "acted_after": acted, "observed": observed,
              "elapsed_s": elapsed, "closed": closed}
    if state.get("policy"):
        fields.update(policy=state["policy"], terminal=last["verdict"] == "WRAP",
                      budget=controller.deep_budget.snapshot())
    record = controller._framing_channel.chart.set_ending(fields)
    return fields if record is not None else None


def _closing_return(controller, state, learned, stated):
    """닫는 점검 — 의식이 더 돌아오지 않는 구간의 끝에서 실행자가 한 번 돌아와 적었다. 모델을 부르지 않는다.

    돌려주는 것은 사실 셋이다: 의식의 마지막 판정과 다음 지점 원문, 그 뒤 하네스가 센 호출, 이 뒤는 실행자가 정한다는 것.
    """
    from problem_chart import VERDICTS
    end = state["end"]
    end.update(returned=True, note=learned, stated="" if _nothing(stated) else stated)
    fields = _write_ending(controller, state, closed=False) or {}
    # 호출 번호는 되돌아보기와 같은 기준(도구 목록의 길이)으로 센다. 비용 집계의 수는 감독이 대신 실행한 호출을 빼서 어긋난다.
    calls = (end["calls"] + fields["calls_after"] if fields.get("calls_after") is not None
             else controller.store.cost["execution_calls"])
    observed = fields.get("observed") or ""
    save_chart(controller, "closing")
    with _turn_context(controller):
        controller.log("deep.closing", role="harness", round=end["round"], depth=state["depth"], calls=calls,
                       verdict=end["verdict"], next=end["next"], learned=controller.store.evidence(learned),
                       calls_after=fields.get("calls_after"), outside_after=fields.get("outside_after"),
                       acted_after=fields.get("acted_after"),
                       **({"observed": controller.store.evidence(observed)} if observed else {}))
    counted = observed or (f"마지막 되돌아보기 뒤 도구 호출 {fields.get('calls_after')}회 가운데 바깥을 본 호출은 없다"
                           " — 하네스가 센 것." if fields.get("calls_after") is not None else "")
    reads = "다음 회차가 읽는다" + ("고, 사용자가 받는 답 끝에도 붙는다." if _tells_user(state) else ".")
    lines = [f"[닫는 점검 · 되돌아보기 {end['round']}/{state['depth']} 뒤] 기록했다. 방향 담당자는 부르지 않았다.",
             f"방향 담당자의 마지막 판정: {VERDICTS.get(end['verdict'], end['verdict'])}"
             + (f" — {end['reason']}" if end.get("reason") else ""),
             "그때 적은 다음 지점: " + ("(적지 않음)" if _nothing(end["next"]) else str(end["next"]).strip()),
             *([counted] if counted else []),
             "방향 담당자는 더 돌아오지 않는다. 더 갈지 여기서 정리할지는 실행자가 정한다. "
             "위 판정과 지금 적은 것은 길 기록에 나란히 남아 " + reads]
    return {"checkpoint": True, "closing": True, "round": f"{end['round']}/{state['depth']} 뒤",
            "content": "\n".join(lines)}


def _tells_user(state):
    """답 끝에 한 줄을 붙이는 턴인가 — 사용자가 단계를 주문했고 그 단계가 둘 이상인 턴(설계 4.3)."""
    return bool(state.get("ordered")) and state["depth"] >= 2


def _footer(fields):
    from problem_chart import VERDICTS, counted_after, outside_calls, took
    used = f"{fields['round']}/{fields['depth']}"
    lines = [f"하네스가 적은 것 — 의식의 마지막 되돌아보기({used}) 판정은 '{VERDICTS.get(fields['verdict'], fields['verdict'])}'"
             f"이었고, 다음 지점은 이것이었습니다: {fields['next']}"]
    counted = "마지막 되돌아보기 뒤 " + counted_after(fields)
    if fields["returned"]:
        # 실행자가 적은 글은 싣지 않는다 — 작업 메모이고 길 기록에 있다. 답에는 하네스가 센 것만 둔다: 시킨 걸음에 쓴 것과
        # 그 뒤 정리에 쓴 것을 나눠서. (에피소드 7281: 메모 300자가 그대로 붙었고, 같은 내용을 실행자가 답 본문에 이미 썼다.)
        where = "적은 글은 문제공간차트의 끝 기록에 있습니다."
        if fields.get("closing_calls") is not None and fields.get("calls_after") is not None:
            rest = max(0, fields["calls_after"] - fields["closing_calls"])
            lines.append(f"그 뒤 실행자는 도구 호출 {fields['closing_calls']}회("
                         f"{outside_calls(fields.get('closing_outside'), fields.get('closing_acted'))}, "
                         f"{took(fields.get('closing_s'))}) 뒤에 닫는 점검으로 돌아와 적었고, "
                         f"이어 {rest}회를 더 쓰고 답을 냈습니다. {where}")
        else:
            lines.append(f"그 뒤 실행자는 닫는 점검으로 돌아와 적었습니다. {where} ({counted})")
    elif fields["terminal"]:
        lines.append(f"그 뒤 실행자는 닫는 점검에 돌아오지 않았습니다. ({counted})")
    else:
        lines.append(f"주문한 되돌아보기 {fields['depth']}번 가운데 {fields['round']}번을 쓰고 끝났습니다. ({counted})")
    return "\n\n---\n" + "\n".join(lines)


def ending(controller):
    """최종 답이 나왔다. 끝 기록을 차트에 적고, 답 끝에 붙일 글을 돌려준다(붙이지 않는 턴이면 빈 문자열).

    관측용이다 — 여기서 난 오류가 답을 막지 않는다. 판정하지 않는다: 의식의 마지막 판정과 그 뒤의 일을 나란히 둘 뿐이다.
    """
    try:
        state = getattr(controller, "_deep", None)   # 이미 돌던 상태만 읽는다. 끝나는 턴에 시작 기록을 남기지 않는다
        if getattr(controller, "deep_budget", None):
            state = _state(controller)
            if state.get("policy"):
                controller.deep_budget.update(controller, state)
        if not state or state["depth"] <= 0:
            return ""
        if state.get("policy"):
            controller.log("deep.summary", role="harness", **deep_review.summary(state),
                           **controller.deep_budget.snapshot())
        fields = _write_ending(controller, state, closed=True)
        if fields is None:
            return ""
        with _turn_context(controller):
            controller.log("deep.ending", role="harness", round=fields["round"], depth=fields["depth"],
                           verdict=fields["verdict"], next=fields["next"], terminal=fields["terminal"],
                           returned=fields["returned"], calls_after=fields["calls_after"],
                           outside_after=fields["outside_after"], acted_after=fields["acted_after"],
                           elapsed_s=fields["elapsed_s"])
        if state.get("policy"):
            return ""
        if not _tells_user(state) or not fields["next"]:
            return ""
        return _footer(fields)
    except Exception as exc:
        try:
            controller.log("deep.error", role="harness", stage="ending", error=str(exc))
        except Exception:
            pass
        return ""


def checkpoint(controller, payload):
    """실행자가 알게 된 것을 적어 돌아왔다(reframe, kind=checkpoint). 답을 줄 때까지 실행자는 기다린다."""
    def reply(**fields):
        return json.dumps(fields, ensure_ascii=False, indent=2)
    try:
        state = _state(controller)
    except Exception as exc:
        return reply(checkpoint=False, reason=str(exc), directive="하던 방향으로 진행한다.")
    if state.get("policy"):
        try:
            return reply(**deep_budget.request(controller, state, payload or {}))
        except ValueError as exc:
            return reply(checkpoint=False, status="held", reason=str(exc))
    learned = str((payload or {}).get("evidence") or "").strip()
    stated = str((payload or {}).get("progress") or "").strip()
    if state["depth"] <= 0:
        return reply(checkpoint=False, directive="이 턴에는 되돌아보기가 없다. 그대로 진행한다.")
    if not learned:
        return reply(checkpoint=False, reason="evidence 에 지금까지 알게 된 것을 적어야 한다")
    with controller.review_lock:  # 하네스의 대신 되돌아보기·중간검토가 끝나기를 기다린다
        _drop_own_notice(controller)  # 스스로 돌아왔다. 청도, 전달을 기다리던 판단도 여기서 직접 답한다
        if controller.cancelled() or controller.finalizing:
            return reply(checkpoint=False, directive="실행이 끝나는 중이다. 새 작업을 시작하지 않는다.")
        substitute = _unanswered(state)
        end = state.get("end")   # 마지막 차례나 WRAP 판정이 있었다 — 의식은 더 돌아오지 않는다
        finished = state["done"] >= state["depth"] or end is not None
        research = research_turn(controller)
        chart_revision, pins = _decision_records(controller, state)
        unchanged = payload.get("unchanged_reason")
        unchanged = unchanged.strip() if isinstance(unchanged, str) else ""
        delta = payload.get("chart")
        recorded = bool(pins) if research else delta is not None or chart_revision > state["chart_revision"]
        if not (substitute or finished or recorded or unchanged):
            with _turn_context(controller):   # 거절도 사건으로 남긴다(전에는 실행 로그에서 어림해야 했다)
                controller.log("deep.checkpoint_rejected", role="harness", round=state["done"] + 1,
                               reason="record_missing", research=bool(research))
            return reply(checkpoint=False, reason="이번 구간의 선택 근거가 빠졌습니다.",
                         directive=checkpoint_chart_instruction(research) + " 같은 관측으로 다시 점검하세요.")
        step = None
        if delta is not None:
            from reframe import chart_step
            channel = controller._framing_channel
            try:
                step, _ = chart_step(channel, payload, controller=controller, riding=True)
            except ValueError as exc:
                return reply(checkpoint=False, reason=str(exc))
            chart_revision = channel.chart.steps
        if substitute is not None:
            # 이미 수행한 하네스 차례를 회수한다. 함께 제출한 새 차트는 다음 선택에 남긴다.
            substitute["answered"] = True
            return reply(checkpoint=True, round=f"{substitute['round']}/{state['depth']}",
                         verdict=substitute["verdict"], content=_guidance(substitute, state, stated=stated))
        if end is not None and not end.get("returned"):
            return reply(**_closing_return(controller, state, learned, stated))   # 닫는 점검. 한 번만 받는다
        if finished:
            return reply(checkpoint=False, directive="되돌아보기를 모두 마쳤다. 끝까지 진행한다.")
        if unchanged:
            learned += "\n판단을 유지한 이유: " + unchanged
        # 함께 낸 걸음은 이 되돌아보기를 가리킨다. 관측문은 지도 기록에 한 번만 실린다.
        controller._framing_channel.chart.mark_round(step, state["done"] + 1)
        state["busy"].set()
        with controller.lock:
            paused = controller.executor_paused
            controller.executor_paused = True
        try:
            with _turn_context(controller):
                try:
                    row = _round(controller, state, note=learned, by="executor", stated=stated,
                                 records=(chart_revision, pins))
                except Exception as exc:  # 되돌아보기가 실패해도 실행은 그대로 간다
                    controller.log("deep.error", role="consciousness", stage="checkpoint", error=str(exc))
                    return reply(checkpoint=False, reason="되돌아보기를 하지 못했다: " + str(exc),
                                 directive="방향에 대한 판단을 받지 못했다. 하던 방향으로 진행하고, 최종 보고에는 "
                                           "이 차례의 되돌아보기가 이루어지지 않았다고 적는다.")
        finally:
            with controller.lock:
                controller.executor_paused = paused
                controller.phase = "execute"
            state["busy"].clear()
    return reply(checkpoint=True, round=f"{row['round']}/{state['depth']}", verdict=row["verdict"],
                 content=_guidance(row, state, stated=stated))


def tick(controller):
    """감시 주기마다 불린다. 실행자가 돌아오지 않은 채 상한을 넘었으면 대신 되돌아보고 True 를 돌려준다.

    이 기능의 오류가 기존 감독을 멈추게 하지 않는다 — 여기서 난 예외는 False 로 삼킨다.
    """
    try:
        state = _state(controller)
        if state.get("policy"):
            if controller.trigger or not controller.review_lock.acquire(blocking=False):
                return False
            try:
                return deep_budget.decide(controller, state).get("status") == "decided"
            finally:
                controller.review_lock.release()
                if state["queued"] and state["depth"] and not controller.cancelled() and not controller.finalizing:
                    controller.wake.set()
        if state["depth"] <= 0 or state["done"] >= state["depth"] or state.get("end") is not None:
            return False   # 횟수를 다 썼거나 의식이 정리로 판정했다. 닫는 점검은 재촉하지 않는다
        calls = controller.store.cost["execution_calls"]
        if calls - state["last_calls"] < _ceiling(state["cfg"], state["done"]):
            return False
        if state["nudged_at"] is None:
            nudge(controller, state, calls)   # 모델을 부르지 않는다. 실행자가 직접 적어 오게 한다
            return False
        if calls - state["nudged_at"] < int(state["cfg"]["grace"]):
            return False
        return reflect(controller, state)
    except Exception as exc:
        try:
            controller.log("deep.error", role="harness", stage="tick", error=str(exc))
        except Exception:
            pass
        return False


def _notice(controller, state, *, finding_id, reason, instruction, review):
    from supervision_store import digest
    goal = digest(json.dumps(controller.framing or {}, sort_keys=True, ensure_ascii=False))
    return {"id": uuid.uuid4().hex, "reason": reason, "source": "deep_execution",
            "target": {"agent": controller.owner, "task": controller.task},
            "sequence": controller.store.sequence, "expires_at": None, "review": review,
            "revision": controller.exec_revision,
            "conditions": {"trigger": "deep_reflection", "call_signature": "", "goal": goal,
                           "issues": {}, "incidents": {}, "active": [], "jobs": {}},
            "findings": [{"id": finding_id, "scope": "goal", "reason": reason, "instruction": instruction,
                          "resolved_when": "", "evidence_ids": [], "needs_recheck": False}]}


def _own_pending(controller):
    """대기 중인 알림이 심층실행의 것이면 그 종류('nudge'=돌아오라는 청, 'reflection'=대신 되돌아본 판단)."""
    with controller.lock:
        notice = controller.pending
        if not isinstance(notice, dict) or notice.get("source") != "deep_execution":
            return None
        first = (notice.get("findings") or [{}])[0].get("id", "")
        return "nudge" if str(first).startswith("deep-nudge") else "reflection"


def _drop_own_notice(controller):
    with controller.lock:
        if isinstance(controller.pending, dict) and controller.pending.get("source") == "deep_execution":
            controller.pending = None


def _unanswered(state):
    """하네스가 대신 되돌아본 판단 가운데 실행자가 아직 답으로 받지 못한 마지막 것."""
    row = state["memo"][-1] if state["memo"] else None
    return row if row and row["by"] == "harness" and not row.get("answered") and not row.get("failed") else None


def nudge(controller, state, calls):
    """정해진 지점을 지났는데 돌아오지 않았다. 대신 적지 않고, 돌아와 직접 적으라고 청한다."""
    state["nudged_at"] = calls
    with controller.lock:
        if controller.pending is None:
            controller.pending = _notice(
                controller, state, finding_id=f"deep-nudge-{state['done'] + 1}", review=state["done"] + 1,
                reason=f"심층실행 되돌아보기 {state['done'] + 1}/{state['depth']} — 돌아올 지점을 지났다",
                instruction=("지금 reframe 도구를 kind=\"checkpoint\" 로 불러, evidence 에 지금까지 알게 된 것"
                             "(확인된 사실·수치·상태와 막힌 것)을, progress 에 다음에 하려는 것을 적어 돌아온다. "
                             + checkpoint_chart_instruction(research_turn(controller))))
    controller.log("deep.nudged", role="harness", round=state["done"] + 1, depth=state["depth"], calls=calls)


def reflect(controller, state):
    """청한 뒤에도 실행자가 돌아오지 않았을 때 하네스가 대신 되돌아본다. 판단은 다음 도구 경계에서 전달된다."""
    if not controller.review_lock.acquire(blocking=False):
        return False
    state["busy"].set()  # run_tool 이 이 동안 실행자의 다음 도구 호출을 붙잡는다
    try:
        if (controller.finalizing or controller.cancelled() or state["done"] >= state["depth"]
                or state.get("end") is not None):
            return False
        _drop_own_notice(controller)  # 청해 둔 것은 걷는다. 이제 대신 되돌아본다
        row = _round(controller, state, note=None, by="harness")
        if controller.cancelled() or controller.finalizing:
            return True
        if (row["verdict"] == "KEEP" and state["done"] >= state["depth"] and not _has_points(row["judgment"])
                and not _closing(row, state)):
            return True  # 바꿀 것도, 전할 갈래·질문도, 끝내기 전에 확인할 것도 없다. 실행자가 뒤늦게 돌아오면 그때 이 판단을 답으로 준다
        notice = _notice(controller, state, finding_id=f"deep-{row['round']}", review=row["round"],
                         reason=(f"심층실행 되돌아보기 {row['round']}/{state['depth']} — "
                                 "돌아오지 않아 실행 기록으로 대신 되돌아봤다"),
                         instruction=_guidance(row, state))
        with controller.lock:
            controller.pending = notice
            controller.log("instruction.queued", role="harness", instruction=notice)
        return True
    except Exception as exc:  # 되돌아보기가 실패해도 실행은 그대로 간다
        controller.log("deep.error", role="consciousness", stage="reflect", error=str(exc))
        return True
    finally:
        controller.phase = "execute"
        controller.executor_paused = False
        state["busy"].clear()
        controller.review_lock.release()


def hold(controller, name=""):
    """하네스가 대신 되돌아보는 동안 실행자의 다음 도구 호출을 잠깐 붙잡는다. 잠금은 쥐지 않는다.

    실행자가 스스로 돌아오는 호출(reframe)은 붙잡지 않는다. 그 호출이 '돌아오라'는 청에 막히지도 않게
    청을 걷는다. 기다림과 답은 checkpoint 가 맡는다.
    """
    state = getattr(controller, "_deep", None)
    if not state:
        return
    try:
        if name == "reframe":
            if _own_pending(controller) == "nudge":
                _drop_own_notice(controller)
        elif state["busy"].is_set():
            deadline = time.monotonic() + float(state["cfg"]["hold_s"])
            while state["busy"].is_set() and time.monotonic() < deadline and not controller.cancelled():
                time.sleep(0.25)
        if _own_pending(controller) == "reflection":
            row = _unanswered(state)
            if row is not None:
                row["answered"] = True  # 이 호출 바로 앞에서 그 판단이 전달된다
    except Exception:
        return
