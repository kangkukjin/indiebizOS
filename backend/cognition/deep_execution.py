"""심층실행 — 주문한 단계만큼 실행 도중에 의식이 돌아와 되돌아본다.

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

- 자기수리 턴에도 돈다 — 의식이 새로 규정한 수리가 사본에서 일하는 동안(정본 반영 전)에만. 적용을
  예약한 뒤와 정본에 반영된 뒤에는 청하지 않는다. 하네스가 자동으로 잇는 수리 턴과 업무 도중의 한정
  수리에는 없다. 사용자의 말로 이은 수리는 의식이 그 자리에서 다시 규정하므로 그것이 되돌아보기이고,
  남은 횟수만 이어 쓴다. 횟수와 작업 메모는 수리 인계 기록에 실려 재기동을 넘는다(record).
  (2026-11-17 사용자 채택, docs/REMAINING_REPAIRS_DESIGN_2026_11_17.md 1절.)
- 이 턴에 몇 번 도는지는 turn_plan 하나가 정한다. 감독도 실행자 안내도 그 값을 쓴다. 사용자가 주문한
  단계가 돌지 않으면 그 사실을 실행자에게 한 문장으로 알리고 사건 deep.not_applied 를 남긴다.
  (그 전에는 안내는 규정만 보고 하네스는 수리 권한까지 봐서, 수리 턴의 실행자가 "돌아가 방향을 받는다"는
  안내를 받고 돌아오면 "이 턴에는 되돌아보기가 없다"를 받았다.)

끄려면 world_pulse_config.json 의 conscious_supervisor.deep_execution.enabled 를 false 로 둔다.
"""
import copy
import json
import re
import threading
import time
import uuid
from contextlib import contextmanager

DEFAULTS = {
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
    """의식이 새로 규정한 일의 단계 = 사용자의 주문, 없으면 기본값. 꺼져 있으면 0.

    규정 출처가 repair 로 시작하면(수리 인계, 업무 도중의 한정 수리) 0 이다. 사용자의 말로 이은 수리가
    남은 횟수를 잇는 것은 turn_plan 이 인계 기록을 보고 정한다.
    """
    if not cfg["enabled"] or not isinstance(framing, dict) or not framing:
        return 0
    if framing.get("needs_clarification") or str(framing.get("_framing_source", "")).startswith("repair"):
        return 0
    ordered = ordered_depth(framing)
    if ordered is not None:
        return ordered
    if framing.get("deep_research"):
        return 0  # 심층연구는 지금의 방식 그대로 둔다
    return int(cfg["default_depth"])


NO_PLAN = {"depth": 0, "done": 0, "ordered": False, "memo": [], "asked": 0, "unmet": 0, "why": ""}


def handoff_facts():
    """이어받은 수리 턴의 사실. 이어받은 수리가 아니면 None.

    인계 기록과 '사용자의 말로 이었다'는 표식은 턴을 여는 스레드의 문맥에 있다. 감시 스레드나 도구 재진입
    스레드에서는 보이지 않을 수 있어, 감독은 configure 때 한 번 읽어 정해 둔다(prepare).
    """
    try:
        from component_continuation import is_task
        from repair_continuation import before_canonical, current
        row = current()
        if not row or is_task(row):
            return None
        from repair_resume import user_resumed
        carried = row.get("deep") if isinstance(row.get("deep"), dict) else {}
        return {"resumed": user_resumed(), "copy_stage": before_canonical(row),
                "depth": int(carried.get("depth") or 0), "done": int(carried.get("done") or 0),
                "ordered": bool(carried.get("ordered")), "memo": list(carried.get("memo") or []),
                "chart": carried.get("chart") if isinstance(carried.get("chart"), dict) else None}
    except Exception:
        return None


def turn_plan(framing, cfg, *, repair=False, handoff=None):
    """이 턴에 되돌아보기가 몇 번 도는가. 감독(_state)과 실행자 안내(execution_block)가 이 함수 하나를 쓴다.

    repair = 이 턴에 수리 권한이 있는가. handoff = 이어받은 수리의 사실(handoff_facts).
    돌려주는 것: depth 이 일이 받은 단계 전체(앞선 턴에서 한 것 포함) / done 앞선 턴에서 이미 한 수 /
    ordered 그 단계가 사용자의 주문인가 / memo 앞선 턴의 작업 메모 행 / asked·unmet·why 사용자가 주문한
    단계 가운데 이 턴에 돌지 않는 것과 그 이유. 이 턴에 도는 횟수는 depth - done 이다.
    """
    if not cfg["enabled"] or not isinstance(framing, dict) or not framing or framing.get("needs_clarification"):
        return dict(NO_PLAN)
    source = str(framing.get("_framing_source", ""))
    order = ordered_depth(framing)
    if handoff is not None or source == "repair_continuation":
        facts = handoff or {}
        done, memo = int(facts.get("done") or 0), list(facts.get("memo") or [])
        left = max(0, int(facts.get("depth") or 0) - done)
        resumed, copy_stage = bool(facts.get("resumed")), bool(facts.get("copy_stage"))
        if repair and resumed and copy_stage:
            # 사용자의 말로 이은 수리, 정본 반영 전. 의식이 방금 지금 상태에서 다시 규정했으므로 그것이
            # 되돌아보기다 — 기본 1단계를 새로 얹지 않고 남은 횟수만 잇는다. 그 말에 단계를 붙였으면 그 단계다.
            if order is not None:
                return {**NO_PLAN, "depth": done + order, "done": done, "ordered": True, "memo": memo}
            return {**NO_PLAN, "depth": done + left, "done": done, "ordered": bool(facts.get("ordered")), "memo": memo}
        if order is not None and resumed:
            asked, unmet = order, order
        elif facts.get("ordered") and left:
            asked, unmet = int(facts["depth"]), left
        else:
            return dict(NO_PLAN)
        why = ("하네스가 자동으로 잇는 수리 턴이다" if not resumed else
               "정본에 반영된 뒤의 수리 턴이다" if not copy_stage else "수리 권한이 없는 턴이다")
        return {**NO_PLAN, "done": done, "asked": asked, "unmet": unmet, "why": why}
    if source.startswith("repair"):
        # 업무 도중의 한정 수리(repair_execution). 의식 없이 요청문을 규정으로 쓰는 한 걸음이다.
        return {**NO_PLAN, "asked": order or 0, "unmet": order or 0, "why": "업무 도중의 한정 수리다"}
    return {**NO_PLAN, "depth": depth_of(framing, cfg), "ordered": order is not None}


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


def execution_block(framing, *, repair=False, plan=None, research=None):
    """실행자에게 전하는 안내. 이 턴에 도는 단계가 없으면 빈 문자열이다.

    사용자가 주문한 단계가 이 턴에 돌지 않으면 그 사실 한 문장을 돌려준다. 보고하라는 말은 붙이지 않는다 —
    사실을 받은 실행자가 판단한다. plan 은 감독이 이미 정해 둔 것이 있을 때 건넨다(턴 도중의 재규정).
    research = 이 턴에 연구 자료실이 붙어 있는가. 건네지 않으면 plan 에 적힌 값, 그것도 없으면 지금 스레드의
    연구 문맥을 본다(명령을 처음 조립할 때는 자료실 연결 직후의 같은 스레드다).
    """
    try:
        if plan is None:
            plan = turn_plan(framing, settings(), repair=repair, handoff=handoff_facts())
    except Exception:
        return ""
    depth = plan["depth"] - plan["done"]
    if depth <= 0:
        if plan["unmet"]:
            earlier = f" 앞선 턴에서 {plan['done']}번 되돌아봤다." if plan["done"] else ""
            return (f"사용자가 심층실행 {plan['asked']}단계를 주문했다.{earlier} "
                    f"이 턴에는 되돌아보기가 없다 — {plan['why']}.")
        return ""
    framing = framing or {}
    if research is None:
        research = plan.get("research")
    if research is None:
        from research_context import current as research_current
        research = bool(research_current())
    first = str(framing.get("first_step") or "").strip()
    lines = [f"심층실행 {depth}단계: 실행 도중 {depth}번, 정해진 지점에서 방향 담당자에게 돌아가 방향을 다시 받는다."]
    if plan["done"]:
        lines.append(f"이 수리는 앞선 턴에서 되돌아보기를 {plan['done']}번 마쳤다. 남은 {depth}번을 이 턴에서 잇는다.")
    if first:
        lines.append("첫 걸음(내부 제안): " + json.dumps({"source": "consciousness", "field": "first_step",
                                                         "text": first}, ensure_ascii=False))
    lines += [
        "먼저 첫 걸음만 한다. 방향 담당자는 돌아와 적은 것만 보고 방향을 다시 잡으므로, 본 문제에 대해 새로 "
        "알게 된 것이 있어야 돌아갈 값이 있다. 날짜·기준선 확인이나 자료 읽기 같은 준비만 마친 때는 아직 돌아갈 "
        "때가 아니다. 본 문제에 대한 첫 결과(첫 표본·첫 후보·첫 시도가 돌려준 것)를 얻은 때가 첫 걸음의 끝이다. "
        "첫 걸음에서 요청이 다 끝나는 가벼운 일이면 돌아가지 않고 마친다.",
        "첫 걸음을 마치면 reframe 도구를 kind=\"checkpoint\" 로 부른다. evidence 에 지금까지 알게 된 것"
        "(확인된 사실·수치·상태와 막힌 것), progress 에 다음에 하려는 것을 적는다. " + checkpoint_chart_instruction(research),
        "답이 올 때까지 다음 작업을 시작하지 않는다. 답에는 방향에 대한 판단과 다음에 돌아올 지점이 들어 있다. "
        "남은 횟수만큼 그 지점에서 같은 방법으로 돌아간다.",
        "판단은 지금 상태에 비춰 확인한다. 따르지 않으면 최종 보고에 이유를 적는다. "
        "돌아가지 않고 오래 가면 돌아오라는 청을 받는다. 그래도 가지 않으면 하네스가 실행 기록으로 대신 되돌아본다.",
    ]
    return "\n".join(lines)


# ── 지문 ───────────────────────────────────────────────────────────────────────

SYSTEM = ("당신은 진행 중인 일의 방향을 잡는 담당자다. 주어진 자료만으로 답한다. "
          "도구를 쓰지 않고 파일도 열지 않는다. 한국어로 간결하게 쓴다.")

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

[문제 규정]
{framing}

[완료 기준]
{criteria}

[문제공간차트 — 착수할 때 적어 둔 것, 실행자가 적은 걸음과 닫은 길·가지 않은 길, 지난 되돌아보기]
{memo}

[지금까지 알게 된 것 — {by}]
{note}

다음을 쓴다(전체 900자 안팎).
1. 알게 된 것으로 지금까지의 생각과 달라진 점(깨진 가정, 새로 드러난 사실). 없으면 '없음'.
2. 이 문제를 지금 처음 받았다면 갈 수 있는 서로 다른 길(2~4개). 길마다 얻는 것과 드는 것을 한 줄씩. 앞서 본 길 가운데 닫힌 것과, 알게 된 것 때문에 새로 열린 것을 표시한다. 막혀서 가지 못한 길도 닫힌 길로 적고, 무엇이 확인되면 다시 열 수 있는지 붙인다. 차트에 '길N'으로 적힌 길을 가리킬 때는 그 번호와 이름을 그대로 쓰고, 여기서 새로 꼽는 길에는 번호를 붙이지 않고 이름으로 적는다.
3. 지금 가장 값진 다음 걸음 하나. 아직 확인하지 않은 사실 중, 그 결과에 따라 다음 행동이 달라지는 것이 있는가? 있다면 결과에 따라 무엇을 할지 적는다.
"""

R2 = """방금 알게 된 것만 놓고 문제를 다시 생각했다([다시 생각한 것]). 이제 실행자가 지금까지 한 일의 목록과 실행자가 다음에 하려는 것을 본다. 작업은 끝나지 않았고 실행자는 계속 일한다.
실행자를 감싸지도 깎지도 말고 판정한다. 이미 쓴 노력은 돌아오지 않으니 앞으로의 노력만 본다.
실행자가 하고 있는 일을 그만두라고 지시하지 않는다. 그 일이 무엇에 쓰이는지는 실행자가 더 잘 안다. 값이 의심되면 질문으로 적는다.
이번이 되돌아보기 {round}번째이고 모두 {depth}번이다.{last_note}

[사용자 요청 원문]
{message}

[다시 생각한 것]
{r1}

[지금까지 한 일 — 도구 호출 {k}회, 그중 실패 {errors}회]
'실패'는 그 호출이 오류로 끝났다는 표시다. 결과의 일부는 돌아왔을 수 있어, 실패한 호출에는 실제로 돌아온 결과의 앞과 끝을 붙였다.
{actions}

[실행자가 다음에 하려는 것]
{stated}

다음을 쓴다.
1. 실행자가 가고 있는 길은 다시 생각한 길 가운데 어디에 해당하는가. 한두 문장.
2. 옮기거나 새로 열 갈래: 있으면 항목마다 얻는 것 / 추가로 드는 것(도구 호출 수·시간의 대략) / 이 판단을 뒤집을 관측. 실행자가 어차피 하게 될 일은 적지 않는다. 없으면 '없음'.
3. 실행자에게 물을 것: 값이 의심되는 일이 있으면 "이 일은 무엇에 쓰이는가" 꼴의 질문으로 적는다. 없으면 '없음'.
마지막 두 줄은 반드시 아래 형식으로 끝낸다.
NEXT: {next_rule}
VERDICT: KEEP 또는 SWITCH 또는 WRAP — 이유 한 문장
KEEP=지금 길로 계속한다. SWITCH=다른 길로 옮기거나 새 갈래를 연다. WRAP=더 해도 이득이 작으니 한계를 밝히고 마무리한다.
"""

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
NEXT_CLOSING = "실행자가 끝내기 전에 확인할 것 한 문장. 없으면 '없음'"
LAST_NOTE = " 마지막 차례라 이 답 뒤로 실행자는 다시 돌아오지 않는다."   # 형식 줄이 아니라 머리 문장에 붙인다
# (형식 줄에 이 사정을 같이 적었더니 의식이 그 문장까지 NEXT 에 옮겨 적었다 — 2026-11-18 예행 task_sysai_bd75233e.)


# ── 상태와 작업 메모 ────────────────────────────────────────────────────────────

def prepare(controller):
    """감독이 configure 때 턴을 여는 스레드에서 한 번 부른다. 이 턴의 단계를 정해 둔다.

    인계 기록은 그 스레드의 문맥에 있다. 상태(_state)는 감시 스레드나 도구 재진입 스레드에서 처음 만들어질 수
    있으므로 거기서 다시 읽지 않는다.
    """
    facts = handoff_facts()
    try:
        plan = turn_plan(controller.framing, settings(getattr(controller, "config", None)),
                         repair=bool(getattr(controller, "repair_granted", False)), handoff=facts)
    except Exception:
        plan = dict(NO_PLAN)
    research = (getattr(controller, "context", None) or {}).get("research")
    plan["research"] = bool(research)   # 이 턴이 연구인가는 여기서 한 번 정한다(research_turn)
    controller._deep_plan = plan
    channel = getattr(controller, "_framing_channel", None)
    chart = getattr(channel, "chart", None)
    if chart is not None:
        channel.research_context = research
        try:
            if facts:   # 이어받은 수리: 앞선 턴의 길 기록을 잇는다. 되돌아보기가 돌지 않는 턴에도 잇는다
                chart.load(facts.get("chart"), facts.get("memo"), facts.get("depth"))
            chart.begin(controller.framing)
        except Exception:
            pass  # 길 기록을 잇지 못해도 턴은 간다
    if plan["unmet"]:
        try:
            controller.log("deep.not_applied", role="harness", ordered=plan["asked"], done=plan["done"],
                           unmet=plan["unmet"], reason=plan["why"])
        except Exception:
            pass  # 기록을 못 남겨도 턴은 간다
    return plan


def _state(controller):
    state = getattr(controller, "_deep", None)
    if state is None:
        cfg = settings(getattr(controller, "config", None))
        plan = getattr(controller, "_deep_plan", None)
        if plan is None:
            plan = turn_plan(controller.framing, cfg, repair=bool(getattr(controller, "repair_granted", False)))
        eligible = (getattr(controller, "enabled", False)
                    and getattr(controller, "request_intent", "task") == "task")
        state = controller._deep = {
            "chart_revision": 0, "question_offset": 0,
            "cfg": cfg, "depth": plan["depth"] if eligible else 0, "done": plan["done"] if eligible else 0,
            "ordered": plan["ordered"], "last_calls": 0, "next": "",
            # 앞선 턴의 되돌아보기. 그 판단은 그 턴에서 이미 전했거나 그 턴과 함께 끝났다
            "memo": [{**row, "answered": True, "carried": True} for row in plan["memo"]] if eligible else [],
            "nudged_at": None, "busy": threading.Event(), "past_copy_logged": False}
        if state["depth"] > state["done"]:
            controller.log("deep.started", role="harness", depth=state["depth"], done=state["done"],
                           ceilings=cfg["ceilings"])
    return state


def past_copy(controller):
    """이 턴이 사본 단계를 지났는가 — 적용을 예약했거나, 수리 권한이 있는 턴이 정본에 반영한 뒤다.

    지났으면 되돌아보기를 청하지 않는다. 청하면 하네스가 실행자의 다음 도구 호출을 세우는데, 적용 예약과
    재기동 사이에 호출을 세우면 수리 절차가 꼬일 수 있다. 정본에 반영된 뒤에는 수리 도구가 활성 확인만
    받으므로 바꿀 방향이 없다. 단계를 읽지 못하면 지난 것으로 본다(세우지 않는 쪽이 안전하다).
    """
    if getattr(controller, "apply_scheduled", None):
        return True
    if not getattr(controller, "repair_granted", False):
        return False
    try:
        from repair_continuation import before_canonical
        return not before_canonical(getattr(controller, "repair_continuation", None), task=controller.task)
    except Exception:
        return True


def _note_past_copy(controller, state):
    """사본 단계를 지나 남은 되돌아보기가 돌지 않는다. 사용자가 주문한 단계였으면 한 번 남긴다."""
    if state["past_copy_logged"]:
        return
    state["past_copy_logged"] = True
    if state["ordered"] and state["depth"] > state["done"]:
        controller.log("deep.not_applied", role="harness", ordered=state["depth"], done=state["done"],
                       unmet=state["depth"] - state["done"], reason="적용을 예약했거나 정본에 반영된 뒤다")


def record(controller):
    """수리 인계 기록에 실을 것 — 이 일이 받은 단계, 지금까지 한 되돌아보기 수, 작업 메모.

    되돌아보기 상태는 메모리에 있고, 수리는 적용하면서 백엔드를 재기동해 이어지는 턴이 새 감독으로 시작한다.
    싣지 않으면 사용자가 그 수리를 이을 때 처음부터 다시 센다. 이 턴에 심층실행이 없었으면(하네스가 자동으로
    잇는 턴) 앞선 기록을 그대로 넘긴다.
    """
    try:
        state = _state(controller)
    except Exception:
        state = None
    deep = bool(state and state["depth"] > 0)
    if deep:
        out = {"depth": state["depth"], "done": state["done"], "ordered": bool(state["ordered"]),
               "memo": [{k: v for k, v in row.items() if k not in ("answered", "carried")}
                        for row in state["memo"]]}
    else:
        previous = (getattr(controller, "repair_continuation", None) or {}).get("deep")
        out = copy.deepcopy(previous) if isinstance(previous, dict) else None
    # 문제공간차트의 길 기록도 재기동을 넘긴다(걸음·닫은 길·가지 않은 길·재규정. 지도의 본문은 memo 가 나른다).
    # 되돌아보기가 돌지 않은 턴은 새로 쌓은 것이 있을 때만 갈아 끼운다 — 쓰지 않은 기록은 그대로 넘긴다.
    try:
        chart = getattr(getattr(controller, "_framing_channel", None), "chart", None)
        carried = chart.export() if chart is not None and (chart.fresh() or (deep and chart.records)) else None
    except Exception:
        carried = None
    if carried:
        out = {**(out or {}), "chart": carried}
    return out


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
        if not chart.records:
            return None
        if reason == "turn_closed":
            # 길의 끝. 최종 답변을 도착으로 싣고, 끝난 턴의 길 상태로 그린다. 적은 것이 없는 턴에는 차트도 없다.
            chart.end(controller.store.text if getattr(controller.store, "version", 0) else "")
        text = chart.render(channel.current)
        if getattr(controller, "_chart_saved", None) == text:
            return None
        ref = controller.store.evidence(text)
        directory = controller.store.directory
        kept = controller.store.read_evidence(ref["id"], 0, None)["text"]   # 비밀 값을 가린 판본
        (directory / "problem_chart.md").write_text(kept, encoding="utf-8")
        pointer = directory / "problem_chart.json"
        temp = pointer.with_suffix(".json.tmp")
        # task_id — 7일 청소 뒤 이 저장소에는 차트만 남는다. 그때 누구의 길인지 말하는 것은 이 손잡이뿐이다.
        temp.write_text(json.dumps({"id": ref["id"], "chars": ref["chars"], "records": len(chart.records),
                                    "task_id": getattr(controller, "task", None)},
                                   ensure_ascii=False), encoding="utf-8")
        temp.replace(pointer)
        controller._chart_saved = text
        controller.log("chart.snapshot", role="harness", reason=reason, records=len(chart.records), evidence=ref)
        return ref
    except Exception:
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


def trace_of(controller, cfg, *, per_result=None):
    """(호출 수, 실패 수, 결과를 담은 기록, 한 줄씩의 목록).

    per_result=0 이면 기록에 결과를 싣지 않는다. 한 줄씩의 목록에는 실패한 호출의 결과 앞·끝만 붙는다.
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
        brief.append(f"[{index}] {name}{failed} — {_clip(given, 110)}"
                     + (f"\n    {returned[index]}" if index in returned else ""))
    return k, sum(bool(r.get("is_error")) for r in rows), "\n".join(full), "\n".join(brief)


def _ask(controller, prompt):
    """의식에게 묻는다. 빈 답은 판정이 아니다 — '계속'으로 읽지 않고 실패로 올린다.

    (2026-11-16, 에피소드 6119: 예산 심사에서 불리지 않은 되돌아보기가 빈 답을 냈고, 그것이 KEEP 으로
    읽혀 실행자에게 "지금 길로 계속한다"로 전달됐다. 최종 보고에도 점검을 마쳤다고 적혔다.)
    """
    from supervisor_runtime import invoke
    text = invoke(controller, prompt, planning_prompt=SYSTEM, phase="reflect") or ""
    if not text.strip():
        why = (getattr(controller, "call_stop", None) or {}).get("reason") or "빈 응답"
        raise RuntimeError("의식이 답하지 못했다 — " + str(why))
    return text


def parse_verdict(text):
    found = re.findall(r"VERDICT:\s*\**\s*(KEEP|SWITCH|WRAP)\s*\**\s*(?:—|–|-)?\s*(.*)", text or "")
    return (found[-1][0], found[-1][1].strip()) if found else ("KEEP", "")


def parse_next(text):
    found = re.findall(r"^\s*\**NEXT\**:\s*(.+)$", text or "", flags=re.M)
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


def _round(controller, state, *, note, by, stated="", records=None):
    """되돌아보기 한 번. 잠금은 부르는 쪽이 쥔다. note 가 None 이면 하네스가 실행 기록에서 대신 적는다."""
    state["done"] += 1  # 호출이 실패해도 같은 지점을 되풀이하지 않는다
    revision, pins = records if records is not None else _decision_records(controller, state)
    state["chart_revision"] = revision
    state["question_offset"] += len(pins)
    cfg, framing = state["cfg"], controller.framing or {}
    task = str(framing.get("task_framing") or "")
    k, errors, trace, actions = trace_of(controller, cfg, per_result=None if note is None else 0)
    state["last_calls"] = k
    chart = controller._framing_channel.chart
    try:
        if note is None:
            note = _ask(controller, NOTE.format(message=controller.message, framing=task, k=k, trace=trace))
        # 이번 구간에 저장한 연구 질문 판본의 영수증은 차트의 걸음 자리에 실려 온다(_decision_memo 가 잇는다).
        rethink = _ask(controller, R1.format(message=controller.message, framing=task, criteria=_criteria_text(framing),
                                             memo=_decision_memo(controller, state, pending_round=state["done"]),
                                             note=note,
                                             by="실행자가 적음" if by == "executor" else "하네스가 실행 기록에서 적음"))
        judgment = _ask(controller, R2.format(message=controller.message, r1=rethink, k=k, errors=errors,
                                              actions=actions or "(아직 없음)", stated=stated or "(적지 않음)",
                                              round=state["done"], depth=state["depth"],
                                              last_note=LAST_NOTE if state["done"] >= state["depth"] else "",
                                              next_rule=NEXT_CLOSING if state["done"] >= state["depth"] else NEXT_RETURN))
    except Exception as exc:
        # 이루어지지 않은 차례를 메모에 남긴다. 다음 되돌아보기가 이 사실을 읽는다. 적어 온 것은 버리지 않는다.
        failed = {"round": state["done"], "by": by, "calls": k, "failed": str(exc)}
        if note and note.strip():
            failed["learned"] = note.strip()
        state["memo"].append(failed)
        chart.add_map(failed, state["depth"])
        save_chart(controller, "reflection")
        raise
    verdict, reason = parse_verdict(judgment)
    body = re.sub(r"\n?\s*\**(NEXT|VERDICT)\**:.*$", "", judgment.strip(), flags=re.S).strip()
    row = {"round": state["done"], "by": by, "calls": k, "learned": note.strip(), "rethink": rethink.strip(),
           "verdict": verdict, "reason": reason, "judgment": body, "next": parse_next(judgment)}
    state["memo"].append(row)
    chart.add_map(row, state["depth"])   # 의식의 지도 — 다시 꼽은 길과 판정을 원문 그대로 차트에 쌓는다
    state["next"] = row["next"]
    state["nudged_at"] = None
    save_chart(controller, "reflection")
    controller.log("deep.reflection", role="consciousness", round=row["round"], depth=state["depth"], calls=k,
                   by=by, verdict=verdict, reason=reason, next=row["next"],
                   learned=controller.store.evidence(note), rethink=controller.store.evidence(rethink),
                   judgment=controller.store.evidence(judgment))
    return row


def _nothing(text):
    """'없음'으로 읽히는 한 줄인가(빈 줄 포함)."""
    return re.sub(r"[\s*.:·\-—'\"]", "", str(text or "")) in ("", "없음", "없다")


def _has_points(judgment):
    """판단 본문에 실행자에게 전할 갈래나 질문이 있는가. 둘 다 '없음'이라고 읽힐 때만 없다고 본다.

    읽지 못하면 있다고 본다 — 전할 것을 버리는 쪽보다 한 번 더 전하는 쪽이 싸다.
    """
    found = dict(re.findall(r"^\s*\**\s*([23])\s*[.)]\s*\**\s*(.*)$", judgment or "", flags=re.M))
    if set(found) != {"2", "3"}:
        return bool((judgment or "").strip())
    return not (_nothing(found["2"].split(":", 1)[-1]) and _nothing(found["3"].split(":", 1)[-1]))


def _closing(row, state):
    """이 답 뒤로 실행자가 돌아오지 않는 차례(마지막 차례·WRAP)에 의식이 적은 '끝내기 전에 확인할 것'. 없으면 빈 문자열."""
    ends = row["verdict"] == "WRAP" or row["round"] >= state["depth"]
    return "" if not ends or _nothing(row["next"]) else str(row["next"]).strip()


def _guidance(row, state):
    """실행자가 읽을 본문 — 판단, 의식이 적은 갈래와 질문, 다음 지점(또는 끝내기 전에 확인할 것), 남은 횟수.

    판단 본문(가고 있는 길·옮기거나 새로 열 갈래·실행자에게 물을 것)은 판정이 무엇이든 붙인다. 처음에는
    '계속'이면 사유 한 줄만 보냈다 — 에피소드 6192 에서 의식이 새 갈래 둘과 질문 둘을 적고 "그것은 지금 길
    위에서 조정하면 된다"며 '계속'으로 판정했는데, 실행자는 그 둘이 무엇인지 받지 못했다. 값이 의심되는 일은
    질문으로 전한다는 설계(4.5)와도 어긋났다.

    의식이 마지막 줄(NEXT)에 적은 것은 차례가 무엇이든 전한다. 실행자가 다시 돌아오는 차례에는 '다음 지점'으로,
    돌아오지 않는 차례(마지막 차례·WRAP)에는 '끝내기 전에 확인할 것'으로. 처음에는 돌아올 차례가 없다는 이유로
    마지막 차례와 WRAP 에서 그 줄을 버렸는데, 의식은 바로 그 줄에 최종 전달문이 밝혀야 할 것을 적고 있었다
    (에피소드 6220·6221).
    """
    left = state["depth"] - row["round"]
    head = {"KEEP": "지금 길로 계속한다.",
            "SWITCH": "방향을 옮기거나 새 갈래를 연다.",
            "WRAP": "더 해도 이득이 작다. 한계를 밝히고 마무리한다."}[row["verdict"]]
    lines = [f"[심층실행 되돌아보기 {row['round']}/{state['depth']}] {head}"
             + (f" 이유: {row['reason']}" if row["reason"] else "")]
    if row["judgment"] and (row["verdict"] != "KEEP" or _has_points(row["judgment"])):
        lines.append(row["judgment"])
    if row["verdict"] != "WRAP" and left > 0:
        lines.append("다음 지점: " + ("다음 구간에서 새로 알게 된 것이 생겼을 때" if _nothing(row["next"]) else row["next"])
                     + f" — 거기에 닿으면 reframe 도구를 kind=\"checkpoint\" 로 다시 부른다(남은 되돌아보기 {left}번).")
    else:
        if row["verdict"] != "WRAP":
            lines.append("되돌아보기를 모두 마쳤다. 끝까지 진행한다.")
        closing = _closing(row, state)
        if closing:
            lines.append("끝내기 전에 확인할 것: " + closing)
    lines.append("이 판단은 지금 상태에 비춰 확인한다. 따르지 않으면 최종 보고에 이유를 적는다.")
    return "\n".join(lines)


def checkpoint(controller, payload):
    """실행자가 알게 된 것을 적어 돌아왔다(reframe, kind=checkpoint). 답을 줄 때까지 실행자는 기다린다."""
    def reply(**fields):
        return json.dumps(fields, ensure_ascii=False, indent=2)
    try:
        state = _state(controller)
    except Exception as exc:
        return reply(checkpoint=False, reason=str(exc), directive="하던 방향으로 진행한다.")
    learned = str((payload or {}).get("evidence") or "").strip()
    stated = str((payload or {}).get("progress") or "").strip()
    if state["depth"] <= 0:
        return reply(checkpoint=False, directive="이 턴에는 되돌아보기가 없다. 그대로 진행한다.")
    if state["done"] < state["depth"] and past_copy(controller):
        _note_past_copy(controller, state)
        return reply(checkpoint=False,
                     directive="적용을 예약했거나 정본에 반영된 뒤다. 이 뒤로는 되돌아보기가 없다. 그대로 진행한다.")
    if not learned:
        return reply(checkpoint=False, reason="evidence 에 지금까지 알게 된 것을 적어야 한다")
    with controller.review_lock:  # 하네스의 대신 되돌아보기·중간검토가 끝나기를 기다린다
        _drop_own_notice(controller)  # 스스로 돌아왔다. 청도, 전달을 기다리던 판단도 여기서 직접 답한다
        if controller.cancelled() or controller.finalizing:
            return reply(checkpoint=False, directive="실행이 끝나는 중이다. 새 작업을 시작하지 않는다.")
        substitute = _unanswered(state)
        finished = state["done"] >= state["depth"]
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
                         verdict=substitute["verdict"], content=_guidance(substitute, state))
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
                 content=_guidance(row, state))


def tick(controller):
    """감시 주기마다 불린다. 실행자가 돌아오지 않은 채 상한을 넘었으면 대신 되돌아보고 True 를 돌려준다.

    이 기능의 오류가 기존 감독을 멈추게 하지 않는다 — 여기서 난 예외는 False 로 삼킨다.
    """
    try:
        state = _state(controller)
        if state["depth"] <= 0 or state["done"] >= state["depth"]:
            return False
        calls = controller.store.cost["execution_calls"]
        if calls - state["last_calls"] < _ceiling(state["cfg"], state["done"]):
            return False
        if past_copy(controller):
            _note_past_copy(controller, state)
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
                or past_copy(controller)):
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
