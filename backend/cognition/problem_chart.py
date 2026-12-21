"""문제공간차트 — 한 턴의 길 기록.

설계와 근거: docs/PROBLEM_SPACE_CHART_REDESIGN_2026_11_26.md.

목적(사용자, 2026-11-26): 일을 하면서 어떻게 여기에 도달했는지를 기억해야 일이 잘되지 않을 때 대안을
찾기 쉽다. 차트는 ① 지나온 갈림을 순서대로 남기고 ② 가지 않은 길과 닫은 길을 이유·조건과 함께 간직하며
③ 막힌 자리에서 판단 앞에 놓인다.

- 기록은 쌓인다. 덮어쓰지 않는다. (2026-11-23 첫 판은 대상별 최신 판단만 남겼다. 한 갈래가 네 번 바뀐
  턴에서 마지막 판단만 남았고, 고르지 않은 대안을 적는 칸이 없었다.)
- 차례로 쌓이는 것은 넷이다. 실행자의 걸음(step), 의식의 지도(map — 되돌아보기 원문), 재규정(reframe),
  연구 질문 판본의 영수증(receipt). 착수는 첫 규정에서 뜬다. 작업 메모를 따로 두지 않는다 — 이 차트가 그것이다.
- 막힌 자리에서 감독이 내린 판정(review — 방아쇠·판정·이유·교정)도 그 자리에 쌓인다. 길을 기억한다면 어디서 막혔고
  무슨 교정을 받았는지가 빠질 수 없다. (2026-11-26, 에피소드 6654: 도구 실패가 이어져 감독이 재작업을 지시했는데
  그 일이 차트에 없었다. 되돌아보기의 판정은 쌓으면서 막힌 자리의 판정은 쌓지 않았다.)
- 턴이 끝나면 도착(arrival — 최종 답변)이 마지막에 실린다. 길 기록에는 끝이 있어야 한다. (2026-11-26 첫 실제 턴들:
  실행자는 갈림에서 걸음을 적고 그 뒤로는 적지 않았다. 15분 턴의 차트가 6분 30초에서 끊겨, 차트만 보고는 어디에
  닿았는지 알 수 없었고 끝난 턴의 길이 "가는 중"으로 남았다. 끝은 몸이 이미 아는 사실이라 실행자에게 따로 시키지 않는다.)
- 길의 상태(가는 중·닫음·안 감)는 실행자가 칸으로 적은 것만으로 만든다. 의식의 지도는 원문 그대로 싣는다.
  산문을 쪼개 칸에 넣지 않는다. 길을 가르고 닫는 판단은 AI의 몫이고 여기서는 쌓고 보여 주기만 한다.
- 연구 턴의 실행자는 판단을 연구 질문에 적는다. 그 영수증에는 다음 조사와 함께 확인하지 못한 것(gaps)도 실린다.
  (2026-11-27, 에피소드 6694·6701: 실행자가 "미국 eBay 동일품 체결가"를 빈자리로 적어 두었는데 차트에는 다음 조사
  한 줄만 실려, 막혀서 확인하지 못한 것이 길의 지금 상태에 없었다.)
- '길의 지금 상태'는 의식이 마지막으로 다시 꼽은 길이 어느 기록에 있는지도 가리킨다. 의식의 지도는 산문이라 칸으로
  옮기지 않지만, 닫은 길과 가지 않은 길이 거기에만 있는 턴이 있다(연구 턴은 실행자가 걸음을 적지 않는다).
- 다른 턴이 이 턴의 길을 읽을 때는 줄인 글(digest)을 받는다: 기록마다 머리 한 줄, 마지막 지도와 도착은 원문, 길의 지금
  상태. 전문은 턴 저장소의 차트 문서다. (2026-11-27, 에피소드 6701: 같은 날 오전 턴이 보류한 길을 다시 걸었다. 일화
  기억에는 그 턴의 요청문만 실렸고, 그 턴이 어디에 닿았는지는 여는 길이 두 단계 뒤에 있었다.)
- 크기를 넘는 걸음은 자르지 않고 거절한다. 걸음 수에는 상한이 없다. 판단 앞에 놓는 글이 예산을 넘으면
  앞선 기록을 한 줄씩으로 줄여 싣는다. 빼지는 않는다 — 길이 기억이기 때문이다.
"""
import re
import threading
import time

# 연구 질문의 관례를 따른 크기. 넘으면 저장 전체를 거절한다(자르면 무엇이 빠졌는지 적은 쪽이 모른다).
LIMITS = {"branch": 200, "evidence": 2000, "judgment": 1000, "progress": 1000, "reopen": 500, "why": 500,
          "others": 8}

STATES = {"going": "가는 중", "closed": "닫음", "unvisited": "안 감"}
ENDED_GOING = "끝날 때 가던 길"   # 끝난 턴의 차트에서 '가는 중'을 대신한다. 닫는 걸음 없이 끝난 길이다
ARRIVAL_CHARS = 2000              # 도착 기록에 싣는 최종 답변의 앞부분. 전문은 턴 저장소의 최종 답변 문서다
VERDICTS = {"KEEP": "계속", "SWITCH": "방향 전환", "WRAP": "마무리"}
TRIGGERS = {"executor": "실행자가 청함", "review": "감독 검토"}
STUCK = {"repeated_failure": "실패 반복", "unchanged_repeat": "같은 호출 반복", "job_failed": "작업 실패",
         "job_stalled": "작업 정체", "milestone": "이정표"}
DECISIONS = {"CONTINUE": "계속", "REWORK": "재작업", "UNKNOWN": "판단 불가", "APPROVED": "승인"}

# 실행자가 적는 걸음의 꼴. 도구 정의(reframe.TOOL_SCHEMA)와 MCP 노출(mcp_server.ChartDelta)이 이것을 쓴다.
STEP_SCHEMA = {
    "type": "object",
    "properties": {
        "branch": {"type": "string",
                   "description": "길 이름. 번호(길2)는 현재 턴의 차트에 이미 있는 길에만 쓴다. 앞 턴에서 이어온 길은 이름으로 쓴다."},
        "judgment": {"type": "string",
                     "description": "이 관측으로 내린 판단. 이 길을 가는 이유 또는 닫는 이유"},
        "state": {"type": "string", "enum": ["going", "closed"],
                  "description": "going=이 길을 간다(기본) · closed=이 길을 닫는다"},
        "sources": {"type": "array", "maxItems": 16,
                    "items": {"type": "object", "properties": {"id": {"type": "string"},
                                                               "revision": {"type": "string"}},
                              "required": ["id", "revision"], "additionalProperties": False},
                    "description": "이 판단이 의존하는 원문별 고정 ID와 판본. 다른 길과 공유한 원문도 같은 ID를 쓴다."},
        "review": {"type": "string", "enum": ["progress", "result", "change", "conflict", "confirm"],
                   "description": "감독 검토 신호. 준비·단순 진행은 progress, 첫 실질 결과는 result, 선택을 바꾸는 근거는 change, 모순은 conflict, 같은 결론 검산은 confirm"},
        "reopen": {"type": "string",
                   "description": "state=closed인 길을 다시 열 조건. 진행 중인 길의 다음 확인은 progress에 쓴다."},
        "others": {
            "type": "array",
            "items": {"type": "object",
                      "properties": {"branch": {"type": "string"}, "why": {"type": "string"}},
                      "required": ["branch", "why"], "additionalProperties": False},
            "description": "이 자리에서 보였지만 지금 가지 않는 길과, 가지 않는 이유 또는 갈 조건",
        },
    },
    "required": ["branch", "judgment"],
    "additionalProperties": False,
    "description": ("문제공간차트에 적는 걸음. evidence에 본 것(대상·시도·결과·출처), progress에 다음에 하려는 것을 "
                    "함께 적는다. 걸음은 쌓인다. kind=chart에서 chart를 빼고 evidence·progress를 비우면 차트를 읽는다. "
                    "checkpoint와 함께 적어도 된다."),
}


HISTORICAL_CONTEXT = (
    "당시 판단의 원문이다. 이 기록을 찾아 열었다는 사실은 지금 답한 질문이나 행동 승인을 특정하지 않는다. "
    "짧은 동의에 실행을 연결할 때는 직전 원질문 또는 사용자가 직접 선택한 답장 참조에서 "
    "무엇을 누구에게 하기로 했는지 확인한다. 확인할 수 없으면 원질문을 복원하거나 사용자에게 묻는다."
)


def executor_guide(research):
    """실행자 명령에 싣는 차트 안내. 연구 자료실이 붙은 턴은 질문의 판단을 연구 질문에, 방법의 갈림을 차트에 적게 한다.

    2026-12-16: 연구 턴에는 차트를 읽는 법만 알렸더니 걸음이 0개였다(7624·7627). 연구 원장은 질문의 내용 판단을 담고
    경험 학습(clue_learning.path_passages)은 연구 영수증을 빼므로, 자료 결합·정제에서 해 본 방법이 어디에도 남지 않았다
    (7627: 표마다 다른 시군구 코드, 시도마다 있는 같은 구 이름). 그래서 방법의 갈림만 차트에 적게 했다.

    문장은 넣은 것과 뺀 것을 행동으로 견줘 정한다(설계 7절). 2026-11-26 판은 그 시험 전이다.
    "권받은 접근과 다른 방법" 문장은 2026-11-27 에 넣었다(설계 14절): 의식이 기성 변환기를 권한 과제에서 실행자가 직접
    조립한 세 턴(6702·6713·6716) 모두 그 선택이 걸음에도 답변에도 없었다. 실행자는 점검 때 한 번 적고 그 뒤로는 적지 않았다.
    2026-12-08 에 넣은 정정 인계 문장은 2026-12-09 에 뺐다: 그 문장을 넣고 뺀 비교 세 번 모두 토큰이 늘고 핵심 답은 같았다
    (docs/READ_REUSE_ACROSS_PROGRAMS_DESIGN_2026_12_09.md 1절).
    """
    read = ("같은 시도가 거듭 실패하거나 목표에 다가가지 못하면 reframe(kind=chart)로 문제공간차트를 읽고, "
            "안 간 길과 다시 열 조건이 맞은 길에서 다음 행동을 고른다.")
    if research:
        return ("질문에 대한 판단은 연구 질문에 저장한다. 자료를 다루는 방법에서 선택이 갈리면 그 걸음은 차트에 적는다: "
                "자료를 고르거나 버린 까닭, 결합·정제에서 막힌 곳과 푼 방법, 닫은 분석 경로. "
                "reframe(kind=chart, chart={branch:방법의 이름, judgment:그 방법을 고르거나 닫은 이유}, "
                "evidence=대상·시도·결과·출처, progress=다음에 하려는 것). 질문의 답은 걸음에 되풀이하지 않는다. "
                + read + " 차트에는 적은 걸음과 저장한 연구 판단의 영수증, 지난 되돌아보기가 순서대로 실린다.")
    return ("다음 행동이 하나면 바로 실행한다. 선택이 갈리면 첫 관측부터 문제공간차트에 걸음을 적는다. "
            "reframe(kind=chart, chart={branch:길의 이름이나 번호, judgment:그 길을 가는 이유나 닫는 이유}, "
            "evidence=대상·시도·결과·출처, progress=다음에 하려는 것). "
            "그 자리에서 보였지만 지금 가지 않는 길은 chart.others=[{branch, why}]에 이유나 갈 조건과 함께 적는다. "
            "길을 닫으면 chart.state=\"closed\"로 적고, 무엇이 확인되면 다시 열지 chart.reopen에 적는다. "
            "일부만 진행하고 기다릴 때는 누구에게 무엇까지 했고 어떤 확인이 오면 다음 행동이 바뀌는지 적는다. "
            "걸음은 쌓이므로 같은 길에 다시 적어도 앞선 걸음이 남는다. "
            "도구 호출 대상은 다음 판단에 필요한 미확인 자료로 좁힌다. 이미 확인한 결과는 재사용하고, 남은 독립 조회만 묶는다. "
            "닫은 길은 모든 조회 대상에서 빼고, 다시 열 조건이 확인됐을 때만 다시 연다. "
            "정정은 해당 길에만 걸음을 더하고 다른 길의 근거는 그대로 쓴다. "
            "권받은 접근과 다른 방법으로 하기로 했으면 그것도 선택이다. 마지막 점검을 지난 뒤라도 고른 방법과 이유를 걸음으로 적는다. "
            + read + " 예정된 checkpoint에 함께 적어도 된다.")


def execute_guide(research=False):
    if research:
        return executor_guide(True)
    return ("다음 행동이 분명하면 바로 진행한다. 관측으로 선택이 갈리면 reframe(kind=chart)에 "
            "대상·이미 한 행동(evidence), 선택 이유(chart.branch, chart.judgment), "
            "누가 무엇을 기다리며 어떤 확인이 오면 진행할지(progress)를 한 걸음으로 남긴다. "
            "같은 턴은 reframe(kind=chart)로 읽는다. 후속 답은 현재 대화와 정정을 먼저 보고, "
            "빠진 판단이 필요하면 원래 에피소드의 self:body trajectory trace에서 문제공간차트 원문을 연다. "
            "후속 답의 값과 승인은 바로 앞 질문이 지정한 대상과 행동에 적용한다. 이미 마친 일은 이어서 다시 실행하지 않는다. "
            "다른 대상에 새 값을 적용하거나 외부에 알리려면 그 대상에 대한 근거와 요청을 각각 확인한다. "
            "일부가 막혀도 독립적으로 가능한 일은 마친다. 남은 항목은 확인한 근거와 다시 진행하는 데 필요한 입력을 알린다.")


def _text(value, name, limit, *, required=True):
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ValueError(f"{name}: 비어 있습니다. 적어서 다시 보내세요")
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{name}: 문자열로 적으세요")
    value = value.strip()
    if limit and len(value) > limit:
        raise ValueError(f"{name}: {len(value)}자입니다. 상한은 {limit}자입니다. 줄여서 다시 보내세요 "
                         "(차트는 넘는 기록을 자르지 않고 받지 않습니다)")
    return value


def _indent(text):
    return "\n".join("   " + line for line in str(text).splitlines())


ENDING_HEAD = "마지막 되돌아보기 뒤 · 하네스가 적음"


def outside_calls(seen, acted):
    """'그 가운데 바깥을 본 호출 N회' — 읽지는 않고 바깥에 작용한 호출(다른 몸·기기에 시킨 일)이 있으면 그 수를 잇는다.

    (에피소드 7285: 마지막 되돌아보기 뒤 폰에 검색·재생을 시킨 호출 둘이 '바깥을 본 호출'에 들지 않아 2회로만 적혔다.)
    """
    return f"그 가운데 바깥을 본 호출 {seen}회" + (f"·바깥에 작용한 호출 {acted}회" if acted else "")


def counted_after(record):
    """마지막 되돌아보기 뒤를 센 글 — '도구 호출 N회, 그 가운데 바깥을 본 호출 M회, 걸린 시간'. 세지 못했으면 '세지 못했다'."""
    total = record.get("calls_after")
    if total is None:
        return "세지 못했다"
    return (f"도구 호출 {total}회, {outside_calls(record.get('outside_after'), record.get('acted_after'))}, "
            f"{took(record.get('elapsed_s'))}")


def ending_calls(record):
    """끝 기록의 호출 줄 — 하네스가 센 것이다. 세는 기준(마지막 되돌아보기 뒤인지 닫는 점검 뒤인지)을 줄에 이름으로 적는다.

    닫는 점검이 있었고 턴이 닫혔으면 닫는 점검 뒤의 몫을 먼저 적고 마지막 되돌아보기 뒤의 합을 잇는다.
    (에피소드 7286: 닫는 점검 줄 아래에 '그 뒤의 호출(턴이 닫힐 때까지): 23회'로 적혀 닫는 점검 뒤에 23회를 쓴 것으로
    읽혔다 — 마지막 되돌아보기 뒤의 합이었고 닫는 점검 뒤는 17회였다. 7285는 44회 뒤에 닫는 점검을 하고 곧 답했는데
    '그 뒤 44회'로 적혔다.)
    """
    until = "턴이 닫힐 때까지" if record.get("closed") else "닫는 점검까지"
    whole = counted_after(record)
    if record.get("calls_after") is None or not record.get("closed") or record.get("closing_calls") is None:
        return f"마지막 되돌아보기 뒤의 호출({until}): {whole}."
    less = lambda total, part: max(0, int(record.get(total) or 0) - int(record.get(part) or 0))
    rest = {"calls_after": less("calls_after", "closing_calls"), "outside_after": less("outside_after", "closing_outside"),
            "acted_after": less("acted_after", "closing_acted"), "elapsed_s": less("elapsed_s", "closing_s")}
    return f"닫는 점검 뒤의 호출(턴이 닫힐 때까지): {counted_after(rest)}. 마지막 되돌아보기 뒤를 합치면 {whole}."


def took(seconds):
    seconds = int(seconds or 0)
    return f"{seconds // 60}분 {seconds % 60}초" if seconds >= 60 else f"{seconds}초"


def closing_when(record):
    """닫는 점검이 온 때 — 마지막 되돌아보기 뒤 거기까지의 호출 수와 시간. 그 뒤의 정리와 섞지 않고 따로 적는다.

    (에피소드 7281: 끝 기록에는 턴이 닫힐 때까지의 합(13회·2분 59초)만 있어, 의식이 시킨 걸음에 쓴 것(5회·57초)과 그 뒤
    정리에 쓴 것(8회)이 구분되지 않았다. 닫는 점검의 자리도 턴 전체의 호출 번호로 적었는데 세는 기준이 달라 하나 어긋났다.)
    """
    if record.get("closing_calls") is None:
        return ""
    return (f"마지막 되돌아보기 뒤 도구 호출 {record['closing_calls']}회, "
            f"{outside_calls(record.get('closing_outside'), record.get('closing_acted'))}, "
            f"{took(record.get('closing_s'))} 만에")


def _clip(text, limit):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[:limit] + "…"


class Chart:
    """한 턴의 길 기록. 턴의 판단 통로(reframe.TurnChannel)가 하나씩 갖는다."""

    def __init__(self):
        self.lock = threading.RLock()
        self.records = []      # 쌓인 순서대로. n 은 1부터
        self.branches = []     # 처음 나타난 순서대로. 번호(길N)는 여기서의 차례다
        self.request = ""
        self.saved_snapshot = None
        self.sealed = False
        self.steps = 0         # 이 턴에 실행자가 적은 걸음 수(점검 관문이 본다). 이어받은 걸음은 세지 않는다
        self.review_steps = {}  # 길별 최신 검토 근거. 단순 진행은 앞선 근거를 밀어내지 않는다.
        self.unscoped = 0
        self.source_versions = {}
        self.structured_review = False
        self.receipts_seen = 0
        self._receipt_ids = set()
        self.start = None      # 착수 때 규정에서 뜬 첫 걸음과 접근
        self.ended = False     # 이 턴이 끝났는가(end). 끝난 차트는 길 상태의 말이 달라진다

    # ── 쌓기 ────────────────────────────────────────────────────────────────────

    def begin(self, framing):
        """착수 — 첫 규정의 첫 걸음과 접근을 한 번 떠 둔다. 재규정 뒤에도 처음 것이 남는다."""
        with self.lock:
            if self.start is None and isinstance(framing, dict) and framing:
                self.start = {
                    "first_step": str(framing.get("first_step") or "").strip(),
                    "approach": str((framing.get("capability_focus") or {}).get("hint") or "").strip(),
                }

    def _lookup(self, label):
        """(이미 있는 길 또는 None, 다듬은 이름). 없는 번호는 거절한다."""
        name = " ".join(label.split())
        numbered = re.match(r"길\s*(\d+)(?=\s|$)", name)
        if numbered:
            no = int(numbered[1])
            if not 1 <= no <= len(self.branches):
                have = f"지금 있는 번호는 길1~길{len(self.branches)}입니다" if self.branches else "차트에 아직 길이 없습니다"
                raise ValueError(f"길{no}: 차트에 없는 번호입니다. {have}. 새 길이면 번호 없이 이름을 적으세요")
            return self.branches[no - 1], name
        return next((b for b in self.branches if b["name"] == name), None), name

    def _branch(self, found, name, state, n):
        if found is not None:
            return found
        existing = next((b for b in self.branches if b["name"] == name), None)
        if existing is not None:   # 같은 걸음의 others 에 같은 새 이름이 두 번 나왔다
            return existing
        row = {"no": len(self.branches) + 1, "name": name, "state": state, "steps": [],
               "seen_at": n if state == "unvisited" else None, "why": "", "reopen": ""}
        self.branches.append(row)
        return row

    def add_step(self, delta, evidence, progress, *, riding=False):
        """실행자의 걸음 하나. 고친 것 없이 거절하거나(ValueError) 통째로 쌓는다. 돌려주는 것 = (기록, 새로 쌓였는가).

        riding = 점검(checkpoint)과 함께 낸 걸음. 그 관측문은 되돌아보기가 보관하므로 크기를 여기서 묻지 않는다.
        """
        if not isinstance(delta, dict):
            raise ValueError("chart는 {branch, judgment} 꼴의 객체입니다")
        delta = dict(delta)
        if "subject" in delta and "branch" not in delta:
            delta["branch"] = delta.pop("subject")   # 옛 계약(2026-11-23). 오래 떠 있는 MCP 서버가 보여 줄 수 있다
        unknown = set(delta) - STEP_SCHEMA["properties"].keys()
        if unknown:
            raise ValueError("chart에 쓸 수 있는 칸은 branch·judgment·state·review·sources·reopen·others입니다. 모르는 칸: "
                             + ", ".join(sorted(map(str, unknown))))
        review = delta.get("review")
        if "review" in delta and review not in STEP_SCHEMA["properties"]["review"]["enum"]:
            raise ValueError("chart.review는 progress, result, change, conflict, confirm 중 하나입니다")
        sources = {}
        rows = delta.get("sources", [])
        if not isinstance(rows, list) or len(rows) > 16:
            raise ValueError("chart.sources는 원문 16개까지의 목록입니다")
        for row in rows:
            if (not isinstance(row, dict) or set(row) != {"id", "revision"} or
                    any(not isinstance(v, str) or not v.strip() or len(v) > 256 for v in row.values())
                    or row["id"] in sources):
                raise ValueError("chart.sources에는 고유한 id와 revision이 필요합니다")
            sources[row["id"]] = row["revision"]
        label = _text(delta.get("branch"), "chart.branch", LIMITS["branch"])
        judgment = _text(delta.get("judgment"), "chart.judgment", LIMITS["judgment"])
        seen = _text(evidence, "evidence", None if riding else LIMITS["evidence"])
        following = _text(progress, "progress", LIMITS["progress"])
        state = delta.get("state") or "going"
        if state not in ("going", "closed"):
            raise ValueError('chart.state는 "going" 또는 "closed"입니다')
        reopen = _text(delta.get("reopen"), "chart.reopen", LIMITS["reopen"], required=False)
        if reopen and state != "closed":
            raise ValueError('chart.reopen은 길을 닫을 때(state="closed") 적습니다. '
                             "가는 길을 바꿀 조건은 judgment나 progress에 적으세요")
        raw_others = delta.get("others") or []
        if not isinstance(raw_others, list) or len(raw_others) > LIMITS["others"]:
            raise ValueError(f"chart.others는 목록이고 한 걸음에 {LIMITS['others']}개까지입니다")
        with self.lock:
            if self.sealed:
                raise ValueError("현재 작업의 차트가 닫혀 있습니다")
            found, name = self._lookup(label)
            others = []
            for item in raw_others:
                if not isinstance(item, dict) or set(item) - {"branch", "why"}:
                    raise ValueError("chart.others의 항목은 {branch, why}입니다")
                other_label = _text(item.get("branch"), "chart.others.branch", LIMITS["branch"])
                why = _text(item.get("why"), "chart.others.why", LIMITS["why"])
                other, other_name = self._lookup(other_label)
                if (other is not None and other is found) or (other is None and found is None and other_name == name):
                    raise ValueError("chart.others에는 지금 가는 길과 다른 길을 적습니다")
                others.append((other, other_name, why))
            # 여기부터는 거절하지 않는다.
            n = len(self.records) + 1
            branch = self._branch(found, name, state, n)
            was = branch["state"] if branch["steps"] or branch["seen_at"] else "new"
            record = {"n": n, "kind": "step", "branch": branch["no"], "state": state, "was": was,
                      "evidence": seen, "judgment": judgment, "next": following, "reopen": reopen,
                      "others": [], "round": None, "ts": time.time()}
            for other, other_name, why in others:
                target = self._branch(other, other_name, "unvisited", n)
                record["others"].append({"branch": target["no"], "why": why})
            last = next((r for r in reversed(self.records)
                         if r["kind"] == "step" and r["branch"] == branch["no"]), None)
            record.update(review=review, sources=sources)
            same = ("state", "evidence", "judgment", "next", "reopen", "others", "review", "sources")
            if last is not None and all(last[k] == record[k] for k in same):
                if riding:
                    self.review_steps[branch["no"]] = (self.steps, last, True)
                return last, False   # 같은 걸음을 다시 보냈다. 한 번만 남긴다
            for item in record["others"]:
                target = self.branches[item["branch"] - 1]
                if target["state"] == "unvisited":
                    target["why"] = item["why"]
            branch["state"] = state
            branch["steps"].append(n)
            branch["why"] = judgment if state == "closed" else ""
            branch["reopen"] = reopen
            self.records.append(record)
            self.steps += 1
            choice = state == "closed" or was in ("closed", "unvisited") or record["others"]
            # review가 없던 호출의 명시적인 준비 보고만 걸러 낸다. 길의 상태는 항상 선언값을 쓴다.
            progress = review == "progress" or (review is None and re.match(
                r"^(?:준비만|준비 단계|목록 조회만|준비 완료(?:[.!]|$))", seen))
            self.source_versions.update(sources)
            if not review:
                self.unscoped = self.steps
            prior = self.review_steps.get(branch["no"])
            if self.structured_review:
                progress = review in (None, "progress", "confirm")
                if prior and sources and prior[1]["sources"] != sources:
                    progress = False
            changed = not prior or any(prior[1][k] != record[k] for k in ("state", "evidence", "others", "sources"))
            if self.structured_review and review in ("conflict", "change"):
                changed = True
            if riding or (changed and (choice or not progress)):
                self.review_steps[branch["no"]] = (self.steps, record, riding)
            return record, True

    def _append(self, record):
        with self.lock:
            if self.sealed:
                return None
            record = {"n": len(self.records) + 1, **record}
            self.records.append(record)
            return record

    def add_map(self, row, depth):
        """의식의 지도 — 되돌아보기 한 번의 원문(알게 된 것·다시 생각한 것·판정). 이루어지지 않은 차례도 남긴다."""
        row = {k: v for k, v in dict(row).items() if k != "answered"}
        return self._append({"kind": "map", "row": row, "depth": int(depth or 0)})

    def add_reframe(self, *, no, trigger, kind, broken, previous, new):
        return self._append({"kind": "reframe", "no": no, "trigger": trigger, "why": kind,
                             "broken": str(broken or "").strip(), "previous": str(previous or "").strip(),
                             "new": str(new or "").strip(), "ts": time.time()})

    def add_review(self, *, trigger, status, reason, corrections=()):
        """막힌 자리의 감독 판정. 의식의 말(이유·교정 지시)을 그대로 싣는다."""
        return self._append({"kind": "review", "trigger": str(trigger or ""), "status": str(status or ""),
                             "reason": str(reason or "").strip(),
                             "corrections": [str(c).strip() for c in corrections or () if str(c or "").strip()],
                             "ts": time.time()})

    def add_receipts(self, pins):
        """연구 질문에 저장한 판단의 영수증. 다음 턴으로 넘기는 판단은 연구 질문이 맡고, 여기에는 한 줄로 실린다."""
        with self.lock:
            for pin in pins or ():
                key = (pin.get("question_id"), pin.get("revision_digest"))
                if all(key) and key in self._receipt_ids:
                    continue
                self._append({"kind": "receipt", **{k: pin.get(k) for k in (
                    "question_id", "revision", "revision_digest", "answer_excerpt", "next_probes", "subjects",
                    "gaps")}})
                if all(key):
                    self._receipt_ids.add(key)

    def end(self, response=""):
        """턴이 끝났다. 최종 답변이 있으면 도착으로 한 번 싣는다 — 어떻게 여기까지 왔는가의 '여기'다.

        답변은 실행자의 말 그대로다. 앞부분만 싣고 전체 길이를 밝힌다(전문은 최종 답변 문서에 있다).
        """
        with self.lock:
            self.ended = True
            text = str(response or "").strip()
            if not text:
                return None
            head = text if len(text) <= ARRIVAL_CHARS else text[:ARRIVAL_CHARS]
            last = self.records[-1] if self.records else None
            if last is not None and last["kind"] == "arrival":
                last.update(text=head, chars=len(text))   # 같은 턴의 답변이 고쳐졌다. 도착은 하나다
                return last
            return self._append({"kind": "arrival", "text": head, "chars": len(text), "ts": time.time()})

    def set_ending(self, fields):
        """마지막 되돌아보기 뒤 — 하네스가 적는 끝 기록. 의식의 마지막 판정과 그 뒤에 일어난 일을 나란히 둔다.

        턴에 하나다. 닫는 점검 때 처음 적고 턴을 닫을 때 그 뒤의 호출 수를 고친다. 도착보다 앞에 둔다.
        (2026-12-06, docs/LAST_LEG_END_DESIGN_2026_12_06.md 4.2: 걸음은 돌아오는 호출에 실려 오는데 마지막 구간에는
        돌아오는 호출이 없었다 — 심층실행 102턴 가운데 마지막 되돌아보기 뒤에 호출이 있은 95턴의 69턴에 걸음이 없다.
        하네스가 아는 사실은 실행자에게 시키지 않고 하네스가 적는다.)
        """
        with self.lock:
            if self.sealed:
                return None
            found = next((r for r in self.records if r["kind"] == "ending"), None)
            if found is not None:
                found.update(fields)
                return found
            record = {"kind": "ending", **fields, "ts": time.time()}
            last = self.records[-1] if self.records else None
            if last is not None and last["kind"] == "arrival":
                record["n"], last["n"] = last["n"], last["n"] + 1
                self.records.insert(len(self.records) - 1, record)
            else:
                record["n"] = len(self.records) + 1
                self.records.append(record)
            return record

    def mark_round(self, record, number):
        """점검과 함께 낸 걸음이 가리키는 되돌아보기. 그 관측문은 지도 기록에 한 번만 실린다."""
        with self.lock:
            if record is not None and record.get("kind") == "step":
                record["round"] = number

    # ── 그리기 ──────────────────────────────────────────────────────────────────

    def counts(self):
        with self.lock:
            return " · ".join(f"{label} {sum(b['state'] == key for b in self.branches)}"
                              for key, label in STATES.items())

    def _name(self, no):
        branch = self.branches[no - 1]
        return f"길{branch['no']} {branch['name']}"

    def receipt(self, record, added=True):
        """쓰기의 응답 한 줄. 번호를 돌려줘야 다음 걸음에서 그 번호로 가리킬 수 있다."""
        with self.lock:
            head = (f"걸음 {record['n']} 기록" if added else f"이미 적힌 걸음입니다(걸음 {record['n']})")
            line = f"{head} — {self._name(record['branch'])}({STATES[record['state']]})."
            if record["others"]:
                line += " 안 간 길로 적음: " + ", ".join(self._name(o["branch"]) for o in record["others"]) + "."
            return f"{line} 지금 {self.counts()}."

    def text_of(self, record):
        """기록 하나의 원문(사건의 근거로 남긴다)."""
        with self.lock:
            return self._full(record, None)

    def _first_step(self, record):
        return self.branches[record["branch"] - 1]["steps"][:1] == [record["n"]]

    def _step_head(self, record):
        branch = self.branches[record["branch"] - 1]
        named = self._first_step(record)   # 이름은 그 길의 첫 걸음에 한 번 적는다. 전체 이름은 '길의 지금 상태'에 있다
        head = f"길{branch['no']}" + (f" {branch['name']}" if named else "")
        if record["state"] == "closed":
            head += " · 닫음"
        elif record["was"] == "closed":
            head += " · 다시 엶"
        elif record["was"] == "unvisited":
            head += " · 안 가던 길을 감"
        if record.get("review"):
            head += " · " + {"progress": "진행", "result": "첫 결과", "change": "근거 변경",
                              "conflict": "근거 충돌", "confirm": "추가 검산"}[record["review"]]
        return head

    def _learned(self, number):
        return any(r["kind"] == "map" and r["row"].get("round") == number and r["row"].get("learned")
                   for r in self.records)

    def _full(self, record, pending_round):
        n, kind = record["n"], record["kind"]
        if kind == "step":
            head = f"{n}. [{self._step_head(record)}]"
            number = record.get("round")
            if number and number == pending_round:
                seen = "이번에 적어 낸 '알게 된 것'(아래)"
            elif number and self._learned(number):
                seen = f"되돌아보기 {number}에 적어 낸 '알게 된 것'"
            else:
                seen = record["evidence"]
            parts = [("본 것", seen), ("판단", record["judgment"]), ("다음", record["next"])]
            if sum(len(v) for _, v in parts) <= 240 and not any("\n" in v for _, v in parts):
                lines = [head + " " + " → ".join(f"{k}: {v}" for k, v in parts)]
            else:
                lines = [head] + [_indent(f"{k}: {v}") for k, v in parts]
            if record["others"]:
                lines.append("   그때 보였지만 가지 않은 길: " + "; ".join(
                    f"{self._name(o['branch'])} — {o['why']}" for o in record["others"]))
            if record["reopen"]:
                lines.append("   다시 열 조건: " + record["reopen"])
            return "\n".join(lines)
        if kind == "map":
            row = record["row"]
            where = (f"심층실행 {record['depth']}단계 · 판단 {row.get('round')}" if row.get("policy") else
                     f"되돌아보기 {row.get('round')}/{record['depth']}")
            if row.get("failed"):
                lines = [f"{n}. [{where} · 이루어지지 않음] (도구 호출 {row.get('calls')}회 뒤)",
                         "   사유: " + str(row["failed"])]
                if row.get("learned"):
                    lines += ["   알게 된 것:", _indent(row["learned"])]
                return "\n".join(lines)
            writer = "실행자가 적음" if row.get("by") == "executor" else "실행자가 돌아오지 않아 하네스가 적음"
            verdict = VERDICTS.get(row.get("verdict"), str(row.get("verdict")))
            return "\n".join([
                f"{n}. [의식의 지도 · {where} · {verdict}] (도구 호출 {row.get('calls')}회 뒤, {writer})",
                "   알게 된 것:", _indent(row.get("learned", "")),
                "   다시 생각한 것:", _indent(row.get("rethink", "")),
                f"   판정: {row.get('verdict')} — {row.get('reason', '')}",
                *([_indent(row["judgment"])] if row.get("judgment") else []),
                "   다음 지점: " + (row.get("next") or "(정하지 않음)")])
        if kind == "reframe":
            trigger = TRIGGERS.get(record.get("trigger"), str(record.get("trigger") or ""))
            lines = [f"{n}. [재규정 {record.get('no')} · {trigger}] 깨진 것: {record.get('broken') or '(적지 않음)'}"]
            if record.get("previous"):
                lines += ["   앞선 규정:", _indent(record["previous"])]
            lines += ["   새 규정:", _indent(record.get("new", ""))]
            return "\n".join(lines)
        if kind == "review":
            head = (f"{n}. [감독 검토 · {STUCK.get(record.get('trigger'), record.get('trigger'))} · "
                    f"{DECISIONS.get(record.get('status'), record.get('status'))}]")
            lines = [head + " " + (record.get("reason") or "(이유를 적지 않음)")]
            lines += [_indent("교정: " + c) for c in record.get("corrections") or ()]
            return "\n".join(lines)
        if kind == "ending":
            verdict = VERDICTS.get(record.get("verdict"), str(record.get("verdict")))
            where = (f"심층실행 {record.get('depth')}단계 · 판단 {record.get('round')}" if record.get("policy") else
                     f"되돌아보기 {record.get('round')}/{record.get('depth')}")
            lines = [f"{n}. [{ENDING_HEAD}]",
                     f"   의식의 마지막 판정({where} · {verdict}): {record.get('reason') or '(이유를 적지 않음)'}",
                     "   그때의 다음 지점: " + (record.get("next") or "(정하지 않음)")]
            if record.get("returned"):
                when = closing_when(record)
                lines += [f"   닫는 점검({when + ' ' if when else ''}실행자가 적음):", _indent(record.get("note", ""))]
                if record.get("stated"):
                    lines.append("   그때 적은 다음 행동: " + _clip(record["stated"], 300))
            elif record.get("policy"):
                lines.append("   추가 관측 기록 없음")
            elif record.get("terminal"):
                lines.append("   닫는 점검: 실행자는 돌아오지 않았다.")
            else:
                lines.append("   남은 되돌아보기를 쓰지 않고 끝났다.")
            lines.append("   " + ending_calls(record))
            if record.get("observed"):
                lines.append(_indent(record["observed"]))
            return "\n".join(lines)
        if kind == "arrival":
            whole = int(record.get("chars") or 0)
            cut = f" (앞 {len(record.get('text', ''))}자. 전문 {whole}자는 이 턴의 최종 답변 문서)" \
                if whole > len(record.get("text", "")) else ""
            return f"{n}. [도착 · 최종 답변]{cut}\n" + _indent(record.get("text", ""))
        subjects = " · ".join(record.get("subjects") or [])
        probes = record.get("next_probes") or []
        line = (f"{n}. [연구 판단 저장 · 질문 {record.get('question_id')} 판본 {record.get('revision')}] "
                + (f"대상: {subjects} → " if subjects else "") + f"판단: {record.get('answer_excerpt') or ''}"
                + (f" → 다음: {probes[0]}" if probes else ""))
        gaps = [str(g) for g in record.get("gaps") or () if str(g or "").strip()]
        if gaps:
            line += "\n   확인하지 못한 것: " + "; ".join(gaps)
        return line + f"\n   판본 지문: {record.get('revision_digest')}"

    def _brief(self, record):
        n, kind = record["n"], record["kind"]
        if kind == "step":
            return f"{n}. [{self._step_head(record)}] 판단: {_clip(record['judgment'], 140)}"
        if kind == "map":
            row = record["row"]
            where = (f"심층실행 {record['depth']}단계 · 판단 {row.get('round')}" if row.get("policy") else
                     f"되돌아보기 {row.get('round')}/{record['depth']}")
            if row.get("failed"):
                return f"{n}. [{where} · 이루어지지 않음] {_clip(row['failed'], 140)}"
            verdict = VERDICTS.get(row.get("verdict"), str(row.get("verdict")))
            return f"{n}. [의식의 지도 · {where} · {verdict}] {_clip(row.get('reason', ''), 160)}"
        if kind == "reframe":
            return f"{n}. [재규정 {record.get('no')}] 깨진 것: {_clip(record.get('broken', ''), 140)}"
        if kind == "ending":
            came = ("닫는 점검: " + _clip(record.get("note", ""), 120)) if record.get("returned") else "닫는 점검 없음"
            return f"{n}. [{ENDING_HEAD}] 다음 지점: {_clip(record.get('next', ''), 120)} → {came}"
        if kind == "arrival":
            return f"{n}. [도착 · 최종 답변] {_clip(record.get('text', ''), 160)}"
        if kind == "review":
            return (f"{n}. [감독 검토 · {STUCK.get(record.get('trigger'), record.get('trigger'))} · "
                    f"{DECISIONS.get(record.get('status'), record.get('status'))}] {_clip(record.get('reason', ''), 140)}")
        return (f"{n}. [연구 판단 저장 · 질문 {record.get('question_id')} 판본 {record.get('revision')}] "
                + _clip(record.get("answer_excerpt", ""), 140))

    def _probe_lines(self):
        """연구 질문에 적어 둔 다음 조사 — 질문마다 가장 나중 판본의 것. 연구 턴에서는 이것이 갈 수 있는 길이다.

        연구 자료실이 붙은 턴의 실행자는 판단을 차트의 걸음이 아니라 연구 질문에 적는다. 그 영수증의 칸
        (next_probes)을 그대로 옮긴다. (2026-11-26: 연구 턴의 차트 아래쪽이 늘 "적은 길이 없다"로만 나왔다.)
        """
        latest = {}
        for record in self.records:
            if record["kind"] == "receipt":
                latest[record.get("question_id")] = record
        lines = []
        for record in latest.values():
            probes = record.get("next_probes") or []
            lines.append(f"연구 질문에 적어 둔 다음 조사: 질문 {record.get('question_id')} 판본 {record.get('revision')} — "
                         + (probes[0] if probes else "(적지 않음)"))
            gaps = [str(g) for g in record.get("gaps") or () if str(g or "").strip()]
            if gaps:
                lines.append(f"연구 질문에 적어 둔 확인하지 못한 것: 질문 {record.get('question_id')} 판본 "
                             f"{record.get('revision')} — " + "; ".join(gaps))
        return lines

    def _map_line(self):
        """의식이 마지막으로 다시 꼽은 길이 어느 기록에 있는가. 지도는 산문 그대로 두고 자리만 가리킨다."""
        last = next((r for r in reversed(self.records) if r["kind"] == "map" and not r["row"].get("failed")), None)
        if last is None:
            return []
        after = [str(r["n"]) for r in self.records if r["n"] > last["n"] and r["kind"] != "arrival"]
        line = (f"의식이 마지막으로 다시 꼽은 길(닫힌 길·새로 열린 길 포함): 걸음 {last['n']}의 '다시 생각한 것' — "
                + (f"심층실행 {last['depth']}단계 · 판단 {last['row'].get('round')}" if last["row"].get("policy") else
                   f"되돌아보기 {last['row'].get('round')}/{last['depth']}"))
        return [line + (f". 그 뒤에 쌓인 기록: 걸음 {'·'.join(after)}" if after else "")]

    def _state_lines(self):
        lines = []
        for key, label in STATES.items():
            if key == "going" and self.ended:
                label = ENDED_GOING
            for branch in (b for b in self.branches if b["state"] == key):
                line = f"{label}: 길{branch['no']} {branch['name']}"
                if key == "unvisited":
                    line += (f" — {branch['why']}" if branch["why"] else "") + f" (걸음 {branch['seen_at']}에서 봄)"
                else:
                    if key == "closed" and branch["why"]:
                        line += " — " + _clip(branch["why"], 300)
                    line += " (걸음 " + "·".join(map(str, branch["steps"])) + ")"
                    if key == "closed" and branch["reopen"]:
                        line += " · 다시 열 조건: " + branch["reopen"]
                lines.append(line)
        lines += self._probe_lines()
        lines += self._map_line()
        return lines or ["(실행자가 적은 길이 " + ("없다)" if self.ended else "아직 없다)")]

    def render(self, framing=None, *, goal=True, budget=None, pending_round=None):
        """AI와 사람이 같이 읽는 글. 위는 어떻게 여기까지 왔는가, 아래는 어디로 갈 수 있는가.

        goal=False 는 목표를 따로 받은 독자(되돌아보기·검토·재규정)에게 줄 때 쓴다. budget 을 넘으면 앞선 기록을
        한 줄씩으로 줄인다. 가장 최근 기록과 '길의 지금 상태'는 줄이지 않는다.
        """
        with self.lock:
            title = "# 문제공간차트"
            task = str((framing or {}).get("task_framing") or "").strip()
            if goal and task:
                title += " — " + task
            elif goal and self.request:
                title += " — 사용자 요청: " + _clip(self.request, 300)
            head = [title]
            start = self.start or {}
            if start.get("first_step") or start.get("approach"):
                head.append("착수: 첫 걸음 " + (start.get("first_step") or "(적지 않음)"))
                if start.get("approach"):
                    head.append("착수: 접근 " + start["approach"])
            tail = ["", "## 길의 지금 상태", *self._state_lines()]
            bodies = [self._full(r, pending_round) for r in self.records]

            def text(shortened):
                note = ([f"(앞선 기록 {shortened}개는 한 줄로 줄여 실었다. 뺀 것은 없다.)"] if shortened else [])
                return "\n".join([*head, "", "## 지나온 걸음", *note, *(bodies or ["(아직 없음)"]), *tail])

            out, shortened = text(0), 0
            if budget:
                while len(out) > budget and shortened < len(self.records) - 1:
                    bodies[shortened] = self._brief(self.records[shortened])
                    shortened += 1
                    out = text(shortened)
            return out


def sync_research(chart, research):
    """이번 실행에서 연구 질문에 저장한 판단의 영수증을 차트에 잇는다(저장 순서대로, 한 번씩)."""
    if not research:
        return
    from research_context import question_decisions_since
    with chart.lock:
        pins = question_decisions_since(research, chart.receipts_seen)
        chart.receipts_seen += len(pins)
        chart.add_receipts(pins)


# ── 다른 턴이 읽는 줄인 글 ─────────────────────────────────────────────────────

_HEAD = re.compile(r"^(\d+)\. \[([^\]\n]*)\]", re.M)   # 기록의 머리는 줄의 첫 칸에서 시작한다. 본문은 세 칸 들여 있다
STATE_TITLE = "## 길의 지금 상태"
STEPS_TITLE = "## 지나온 걸음"
DIGEST_CHARS = 9000


def navigation(text, count):
    """저장된 판본의 실제 문자 범위. 구조가 모호한 문서는 전문으로 읽는다."""
    parts = text.split("\n" + STEPS_TITLE + "\n")
    if len(parts) != 2:
        return None
    blocks = parts[1].split("\n\n" + STATE_TITLE + "\n")
    if len(blocks) != 2:
        return None
    body, state = blocks
    heads = list(_HEAD.finditer(body))
    if not heads or len(heads) != count or heads[0].start() != 0:
        return None
    start = len(text) - len(parts[1])
    steps = {}
    for n, head in enumerate(heads, 1):
        if head[1] != str(n):
            return None
        end = heads[n].start() - 1 if n < len(heads) else len(body)
        steps[n] = {"offset": start + head.start(), "length": end - head.start()}
    return {"state": state, "steps": steps}


def digest(text, limit=DIGEST_CHARS):
    """저장된 차트 글을 다른 턴의 독자에게 줄 글로 줄인다. 닿은 곳과 길의 상태를 먼저, 지나온 걸음은 머리 한 줄씩.

    다른 턴의 독자는 그 턴이 어디에 닿았고 무엇이 닫히고 남았는지부터 필요하다. 그래서 도착과 '길의 지금 상태',
    의식이 마지막으로 다시 꼽은 길(원문)을 앞에 두고, 지나온 걸음은 기록마다 머리 한 줄로 싣는다. 빼는 기록은 없다.
    render 가 그린 글의 꼴만 읽는다(기록 머리 `N. [...]`, 세 칸 들여 쓴 본문, 두 제목). 의식의 산문은 쪼개지 않는다 —
    지도는 통째로 싣거나 머리만 싣는다. 짧은 차트는 그대로 돌려주고, 꼴을 읽지 못하면 글의 끝을 돌려준다.
    """
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    cut = text.rfind("\n" + STATE_TITLE)
    body, state = (text[:cut], text[cut + 1:].strip()) if cut >= 0 else (text, "")
    heads = list(_HEAD.finditer(body))
    if not heads:
        return "(앞부분 생략)\n" + text[-limit:]
    top = body[:heads[0].start()].strip()
    if top.endswith(STEPS_TITLE):
        top = top[:-len(STEPS_TITLE)].rstrip()
    blocks = [(m.group(2), body[m.start():heads[i + 1].start() if i + 1 < len(heads) else len(body)].rstrip())
              for i, m in enumerate(heads)]
    last_map = max((i for i, (kind, _) in enumerate(blocks) if kind.startswith("의식의 지도")), default=None)
    arrival = max((i for i, (kind, _) in enumerate(blocks) if kind.startswith("도착")), default=None)
    ending = max((i for i, (kind, _) in enumerate(blocks) if kind == ENDING_HEAD), default=None)

    judgments = {}

    def one_line(index):
        kind, block = blocks[index]
        first, _, rest = block.partition("\n")
        if kind.startswith("의식의 지도"):
            verdict = next((line.strip() for line in rest.splitlines() if line.startswith("   판정:")), "")
            first += " " + verdict if verdict else ""
        elif kind.startswith("길") and first.endswith("]") and rest.startswith("   본 것: "):
            # 긴 걸음은 머리에 길 번호만 있다. 양쪽 경계가 분명할 때만 원문의 판단을 요약한다.
            judgment_marker, next_marker = "\n   판단: ", "\n   다음: "
            if rest.count(judgment_marker) == rest.count(next_marker) == 1:
                _, _, tail = rest.partition(judgment_marker)
                judgment, boundary, _ = tail.partition(next_marker)
                if boundary:
                    judgments[index] = " 판단: " + _clip(judgment, 140)
        return first if len(first) <= 320 else first[:320] + "…"

    def build(whole_map, lines):
        parts = [top, "(이 턴의 길 기록을 줄인 글이다. 닿은 곳과 길의 상태를 먼저 싣고, 지나온 걸음은 기록마다 머리 한 줄로 "
                      "실었다. 뺀 기록은 없다.)"]
        if arrival is not None:
            parts += ["", "## 닿은 곳", blocks[arrival][1]]
        if ending is not None:
            # 의식의 마지막 판정과 그 뒤에 일어난 일. 다음 회차가 못 간 걸음을 여기서 읽는다 — 줄이지 않는다.
            parts += ["", "## 마지막 되돌아보기 뒤 (원문)", blocks[ending][1]]
        if state:
            parts += ["", state]
        if whole_map and last_map is not None:
            parts += ["", "## 의식이 마지막으로 다시 꼽은 길 (원문)", blocks[last_map][1]]
        parts += ["", STEPS_TITLE, *lines]
        return "\n".join(parts).strip()

    lines = [one_line(i) for i in range(len(blocks))]
    whole_map = True
    out = build(whole_map, lines)
    if len(out) > limit:
        whole_map = False
        out = build(whole_map, lines)
    if len(out) > limit:
        return out[:limit] + f"…(+{len(out) - limit}자. 전문은 그 턴의 문제공간차트 문서)"
    # 남은 예산에 최근 판단부터 싣는다. 기존 도착·지도·걸음 머리의 자리를 지킨다.
    remaining = limit - len(out)
    for index, summary in reversed(judgments.items()):
        if len(summary) <= remaining and len(lines[index]) + len(summary) <= 320:
            lines[index] += summary
            remaining -= len(summary)
    return build(whole_map, lines)
