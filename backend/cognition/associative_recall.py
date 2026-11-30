"""연상 회상의 공통 흐름 — 요청을 받고, 정책대로 기억을 조회하고, 문맥에 담고, 무엇을 제시했는지 남긴다.

정본 설계: docs/ASSOCIATIVE_RECALL_COMMON_FLOW_2026_09_18.md. 사용자 판정(2026-09-18):
「네 기억을 최소한의 공통 기반 위에 놓고, 차이는 의미상 필요하거나 성능으로 입증된 것만 유지한다.」

무엇이 공통인가(이 모듈): 주체 관문, 어느 채널에서 어느 기억이 자동으로 도는가(정책 표 `SOURCES`), 조회 순서와
문맥 조립, 회상 점수·코드의 이름 붙은 출력, 제시 기록(`recall.presented` 사건). 무엇이 기억별인가(공급원 함수가
부르는 각 저장소): 검색기(해마는 전용 인코더, 트리 기억은 `tree_recall`), 후보의 뜻, 성공의 정의와 학습.

두 상(相): 1상은 분류 전 회상, 2상은 분류 결과를 붙여 제시 기록을 확정하는 경계다.
그래서 `begin()` 은 1상만 돌고, 호출자는 반드시 `route(request_type)` 로 2상을 닫는다 — `text()` 는 그 전엔 거부한다
(`scripts/check_recall_assembly.py` 가 호출 자리마다 정적으로 확인한다). 공급원 호출은 이 모듈 밖에서 금지다 —
세 조립 지점이 각자 부분집합을 부르다 갈라진 것(agent_pipeline/agent_communication/recall-preview)이 이 모듈의 출생 이유다.

포식 기억은 정책 표에 `auto=False` 로 실린다 — 어휘가 기억의 입구라는 판정(2026-09-03)은 데이터로 보존된다.
"""
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


# ─────────────────────────── 계약 ───────────────────────────

@dataclass
class RecallRequest:
    runner: Any                      # config(allowed_nodes)·project_path·agent_id 를 가진 러너(없어도 된다: 표본 조립)
    message: str
    history: list
    channel: str = "pipeline"        # pipeline | agent_message | preview | sample
    action_hint: Optional[str] = None
    deep: bool = True                # 심층기억(지도·선택) 자동 주입 — 포식 표면은 끈다(필터버블 드리프트 방지)


@dataclass
class ReflexSignal:
    """해마 낱말 채널의 최고 점수·코드. ReflexSignal/reflex 이름은 기록·프리뷰 호환용이며 경로를 선택하지 않는다."""
    score: float = 0.0
    code: str = ""


@dataclass
class Block:
    source: str                      # 정책 표의 공급원 이름
    tag: str                         # 최상위 XML 태그(주입 표시·프리뷰 절 분리용)
    text: str
    status: str = "ok"               # ok | empty | closed | error | skipped
    ids: List[str] = field(default_factory=list)   # 제시된 후보의 식별자(기억별 뜻은 다르다 — 사건에 그대로 남긴다)
    ms: float = 0.0
    meta: Dict[str, Any] = field(default_factory=dict)
    join: Dict[str, Any] = field(default_factory=dict)   # 제시→사용 결합 키(사건엔 싣지 않고 턴 끝 payload 로 간다)


@dataclass(frozen=True)
class Source:
    name: str
    tag: str
    phase: int                       # 1 = 분류 전, 2 = 분류 뒤
    personal: bool                   # 주인 것 — 주체 관문(owner)만 통과
    fn: Optional[Callable] = None    # (req, recall) -> Block | None. None 이면 자동으로 돌지 않는다.
    auto: bool = True
    needs: str = ""                  # RecallRequest 의 불 필드 이름 — 거짓이면 건너뛴다
    once: bool = False               # 요청과 무관하게 같은 글이 실리는 구획 — 이어지는 세션에는 바뀔 때만 다시 싣는다


class Recall:
    """한 턴의 회상. blocks 순서 = 주입 순서."""

    def __init__(self, request: RecallRequest):
        self.request = request
        self.reflex = ReflexSignal()
        self.blocks: List[Block] = []
        self.routed = False
        self.request_type: Optional[str] = None
        self.recall_id = uuid.uuid4().hex

    # 파이프라인이 두 상 사이에 끼우는 블록(과제 원장·문맥 갱신 표식) — 조립은 여기 한 곳이다.
    def attach(self, source: str, text: str, tag: str = "") -> None:
        if text:
            self.blocks.append(Block(source, tag or source, text))

    def route(self, request_type: Optional[str], *, reflex_hint=None, force_role=None, context_update=False) -> "Recall":
        """분류 뒤 제시 기록을 확정한다. request_type=None 은 분류 없는 채널."""
        if self.routed:
            return self
        self.request_type = request_type
        _run_phase(self, 2, request_type=request_type, reflex_hint=reflex_hint, force_role=force_role,
                   context_update=context_update)
        self.routed = True
        _record_presented(self)
        _print_summary(self)
        return self

    def text(self) -> str:
        if not self.routed:
            raise RuntimeError("associative_recall: route(request_type) 전에 text() 를 불렀다 — 분류 뒤 제시 기록 확정이 빠진 주입")
        return "\n".join(b.text for b in self.blocks if b.text)

    def presented(self) -> List[Dict[str, Any]]:
        return [{"source": b.source, "tag": b.tag, "status": b.status, "ids": b.ids[:10],
                 "chars": len(b.text), "ms": round(b.ms, 1), **({"meta": b.meta} if b.meta else {})}
                for b in self.blocks]

    def usage_payload(self) -> List[Dict[str, Any]]:
        """턴 끝 결합용 — 사용 해석기가 있는 공급원의 제시 id 와 결합 키. 값으로 넘긴다(증류 큐는 스레드를 넘는다)."""
        return [{"source": b.source, "ids": list(b.ids), "join": b.join, "recall_id": self.recall_id}
                for b in self.blocks if b.ids and b.source in USAGE]

    def finish(self, *, tool_calls=None, response="", completed=True):
        """증류와 독립적인 턴 종료 관측. 중단도 확인된 호출·응답만 기록한다."""
        return record_usage(self.usage_payload(), tool_calls=tool_calls, response=response,
                            phase="turn", completed=completed)


def begin(runner, message: str, *, history: Optional[list] = None, channel: str = "pipeline",
          action_hint: Optional[str] = None, deep: bool = True) -> Recall:
    """1상 — 분류 전에 도는 공급원 전부. 회상 통계는 호환 필드 `recall.reflex` 로 나온다. 호출자는 `route()` 로 닫는다."""
    if channel == "pipeline":
        from dialogue_continuation import recall_query
        message = recall_query(message)
    req = RecallRequest(runner, message or "", history or [], channel, action_hint, deep)
    recall = Recall(req)
    _run_phase(recall, 1)
    return recall


def stub(text: str = "", score: float = 0.0, code: str = "") -> Callable:
    """시험·회원 러너용 `_associate` 대역 — 1상을 주어진 값으로 대신하고 2상은 실제로 돈다."""
    def _associate(runner, message, *, history=None, channel="pipeline", action_hint=None, deep=True):
        r = Recall(RecallRequest(runner, message or "", history or [], channel, action_hint, deep))
        if text:
            r.blocks.append(Block("stub", "stub", text))
        r.reflex = ReflexSignal(float(score or 0.0), code or "")
        return r
    return _associate


# ─────────────────────────── 실행 ───────────────────────────

def _principal_ok() -> bool:
    try:
        import principal
        return principal.recall_allowed("associative")
    except ImportError:
        return True


def _step(name: str, call: Callable):
    """회상 정지가 감독에 보이게 — 모델 호출 없는 준비 단계로 표시한다."""
    from contextlib import nullcontext
    try:
        from supervision_bus import current
        controller = current()
    except Exception:
        controller = None
    with controller.preparation(name) if controller else nullcontext():
        return call()


def _probe_excluded() -> tuple:
    """리허설 턴이 끄라고 한 공급원. 넣은 판과 뺀 판을 같은 요청으로 견주는 시험의 스위치다(2026-11-29).
    실사용 턴에서는 언제나 비어 있다 — 리허설 표식(origin:"training")이 없으면 값을 읽지 않는다."""
    try:
        from thread_context import get_recall_exclude, in_rehearsal
        return get_recall_exclude() if in_rehearsal() else ()
    except Exception:
        return ()


def _run_phase(recall: Recall, phase: int, **route_kw) -> None:
    req = recall.request
    owner = _principal_ok()
    excluded = _probe_excluded()
    recall.excluded = sorted(set(excluded) & {s.name for s in SOURCES})
    for src in SOURCES:
        if src.phase != phase or not src.auto or src.fn is None:
            continue
        if src.name in excluded:
            continue
        if not _enabled(req.channel, src.name):
            continue
        if src.needs and not getattr(req, src.needs, False):
            continue
        if src.personal and not owner:
            # 주인 것은 통째로 닫힌다(2026-09-14 주체 관문). 회원 자기 기억은 손발 회상(1단계)이 맡는다.
            continue
        t0 = time.monotonic()
        try:
            block = src.fn(req, recall, **route_kw) if phase == 2 else src.fn(req, recall)
        except Exception as e:  # noqa: BLE001 — 한 기억의 실패가 다른 기억을 막지 않는다
            print(f"[연상:{src.name}] 실패 (무시): {e}")
            block = Block(src.name, src.tag, "", status="error", meta={"error": type(e).__name__})
        if block is None:
            continue
        block.ms = (time.monotonic() - t0) * 1000
        recall.blocks.append(block)


def _record_presented(recall: Recall) -> None:
    try:
        from episode_logger import record_trajectory_event
        record_trajectory_event("recall.presented", {
            "recall_id": recall.recall_id,
            "channel": recall.request.channel, "request_type": recall.request_type,
            "reflex": {"score": round(float(recall.reflex.score or 0.0), 4), "code": (recall.reflex.code or "")[:120]},
            "blocks": recall.presented(),
            **({"excluded": recall.excluded} if getattr(recall, "excluded", None) else {}),
        })
    except Exception:
        pass


_LABELS = [("execution_memory", "실행기억"), ("memory_map", "기억지도"), ("recalled_memory", "선택기억"),
           ("episodic_memory", "일화기억"), ("guide_map", "가이드목차"), ("forage_memory", "포식기억"), ("connected_limbs", "손발"), ("repair_outcome", "수리결말"),
           ("decision_ledger", "결정원장")]


def _print_summary(recall: Recall) -> None:
    text = recall.text()
    parts = [label for tag, label in _LABELS if f"<{tag}" in text]
    head = (recall.request.message or "")[:40]
    print(f"[연상] {'+'.join(parts)}: \"{head}\"" if parts else f"[연상] 빈 결과: \"{head}\"")


# ─────────────────────────── 러너에서 읽는 것 ───────────────────────────

def _allowed_set(runner):
    allowed_nodes = (getattr(runner, "config", None) or {}).get("allowed_nodes")
    if not allowed_nodes:
        return None
    from ibl_access import resolve_allowed_nodes
    return resolve_allowed_nodes(allowed_nodes)


def deep_memory_db(runner) -> str:
    """이 자아의 심층기억 DB 경로(없으면 ""). memory 패키지를 import 경로에 올린다."""
    import os
    import sys
    if runner is None or not getattr(runner, "project_path", None):
        return ""
    mem_pkg = os.path.normpath(os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..",
        "data", "packages", "installed", "tools", "memory"))
    if mem_pkg not in sys.path:
        sys.path.insert(0, mem_pkg)
    import memory_db
    from thread_context import get_current_agent_id
    agent_id = get_current_agent_id() or getattr(runner, "agent_id", None)
    if not agent_id:
        return ""          # 이름 없는 자아(스위치 자리표 등)는 심층기억이 없다 — memory_None.db 를 만들지 않는다
    db_path = memory_db._get_db_path(str(runner.project_path), agent_id)
    return db_path if os.path.exists(db_path) else ""


# ─────────────────────────── 공급원 (1상) ───────────────────────────

# 해마 용례의 자동 주입. 2026-11-29 사용자 지시로 껐다 — "한동안 그렇게 쓰다가 문제없으면 해마기억 주입을 포기".
# 근거(docs/HIPPOCAMPUS_ABLATION_2026_11_29.md): 조회형 요청 12개를 켠 판·끈 판으로 두 번씩 돌렸을 때 왕복·실패·답에
# 차이가 없었고 켠 판이 요청당 2초 더 걸렸다. 실사용에서는 실린 턴의 70%가 기준 미달의 저신뢰 회상이었다.
# 끈 동안에도 남는 것: 사용자가 고른 액션(action_hint)의 용례, 어휘 입구 [self:memory]{op:"recall", store:"실행"},
# 턴 끝의 경험 증류와 용례 창고. 되돌리려면 이 값을 True 로 — 그 밖에 고칠 곳은 없다.
HIPPOCAMPUS_AUTO = False


def _hippocampus_wanted(req: RecallRequest) -> bool:
    """이 턴에 해마 검색을 하는가. 꺼 둔 동안에는 사용자가 액션을 고른 턴과, 켠 판을 견주려는 리허설 턴만."""
    if HIPPOCAMPUS_AUTO or req.action_hint:
        return True
    try:
        from thread_context import get_recall_include, in_rehearsal
        return in_rehearsal() and "hippocampus" in get_recall_include()
    except Exception:
        return False


def _hippocampus(req: RecallRequest, recall: Recall) -> Optional[Block]:
    """실행기억 — 해마. 검색기·검증(별칭·관용구·구현 조회·액션 검증)은 ibl_usage_rag 의 몫이고 여기선 부르기만 한다.
    action_hint(마법책에서 고른 액션)는 검색을 건너뛰어 그 액션을 Top-1 로 합성한다. 무효하면 검색으로 폴백."""
    if not _hippocampus_wanted(req):
        return None      # 검색 자체를 하지 않는다 — 구획도, 2초쯤의 검색 시간도 없다
    from ibl_usage_rag import build_execution_memory_detail, build_execution_memory_from_hint
    xml, score, code, presented = ("", 0.0, "", [])
    if req.action_hint:
        xml, score, code = build_execution_memory_from_hint(req.action_hint, _allowed_set(req.runner))
        if xml:
            presented = [{"id": "hint", "code": code, "kind": "hint", "alias": ""}]
        else:
            print(f"[연상] action_hint='{req.action_hint}' 유효하지 않음 — 해마 검색으로 폴백")
    if not xml:
        allowed = _allowed_set(req.runner)
        d = _step("execution_memory", lambda: build_execution_memory_detail(req.message, allowed, **BUDGET["hippocampus"]))
        xml, score, code, presented = d["xml"], d["top_score"], d["top_code"], d["presented"]
    recall.reflex = ReflexSignal(float(score or 0.0), code or "")
    if not xml:
        return Block("hippocampus", "execution_memory", "", status="empty", meta={"top_code": code or ""})
    return Block("hippocampus", "execution_memory", xml, ids=[p["id"] for p in presented],
                 meta={"refs": xml.count("<ref "), "top_code": (code or "")[:120]},
                 join={"items": presented})


def _memory_map(req: RecallRequest, recall: Recall) -> Optional[Block]:
    """심층기억의 지도(목차) — 가지·건수·요약만. 크면 최상위만. 문서가 손으로 고쳐졌으면 먼저 색인 반영(mtime 대조)."""
    def run():
        db_path = deep_memory_db(req.runner)
        if not db_path:
            return Block("memory_map", "memory_map", "", status="empty")
        import memory_tree
        memory_tree.sync_all(db_path)
        text = memory_tree.map_text(db_path, max_chars=memory_tree.MAP_FULL_CHARS)
        if not text:
            return Block("memory_map", "memory_map", "", status="empty")
        xml = (
            '<memory_map note="이 자아의 심층 기억 지도(목차) — 가지 (건수) — 요약. 지도가 크면 최상위 가지만 실린다. '
            '이 질문에 맞춰 기계가 고른 기억은 아래 <recalled_memory> 에 있다 — 그것으로 모자라고 관련 가지가 보이면 '
            '답하기 전에 [self:memory]{op:\"recall\", node:\"<가지>\"} 로 연다. 지속 가치가 있는 사용자 사실은 최종 응답 후 자동 선별된다. save 호출은 필요 없다.">\n'
            + text + "\n</memory_map>"
        )
        print(f"[연상:기억지도] {text.count(chr(10)) + 1}가지")
        return Block("memory_map", "memory_map", xml, meta={"branches": text.count(chr(10)) + 1})
    return _step("memory_map", run)


def _recalled_memory(req: RecallRequest, recall: Recall) -> Optional[Block]:
    """관련성 하한을 통과한 심층기억만 최대 안 2건 + 밖 1건. 0건도 정상이다."""
    def run():
        db_path = deep_memory_db(req.runner)
        if not db_path:
            return Block("recalled_memory", "recalled_memory", "", status="empty")
        import tree_recall
        from recall_store import DeepMemoryStore
        store = DeepMemoryStore(db_path)
        r = tree_recall.recall(store, req.message, **BUDGET["recalled_memory"])
        picked = r["items"] + r["outside"]
        if not picked:
            print(f"[연상:선택기억] {r['status']}")
            return Block("recalled_memory", "recalled_memory", "", status=r["status"])
        if r.get("outside_beats_inside"):
            note_outside_hit(store.key, req.message, r)
        branches = ", ".join("/".join(b) for b in r["branches"]) or "(가지 고르기 생략)"
        xml = (
            '<recalled_memory note="이 질문에 맞춰 기계가 고른 심층기억 후보 — 관련성 하한을 통과한 것만 고른 가지 안에서 최대 2건, 밖에서 최대 1건. '
            '관련 없으면 무시한다. 긴 기억은 잘려 있다(…): 전문과 같은 가지의 다른 기억은 '
            '[self:memory]{op:\"recall\", node:\"<가지>\"} 로 연다.">\n'
            f"고른 가지: {branches}\n" + "\n".join(it.label for it in picked) + "\n</recalled_memory>"
        )
        print(f"[연상:선택기억] {r['status']} 가지={branches} 건수={len(picked)}")
        return Block("recalled_memory", "recalled_memory", xml, status=r["status"], ids=[it.id for it in picked],
                     meta={"branches": ["/".join(b) for b in r["branches"]],
                           "outside_beats_inside": bool(r.get("outside_beats_inside"))},
                     join={"paths": {it.id: "/".join(it.path) for it in picked}, "db": db_path})
    return _step("recalled_memory", run)


def note_outside_hit(store_key: str, user_message: str, r: dict) -> None:
    """되먹임 원장(공통 회상 설계 §5.5): 가지 밖 항목이 가지 안보다 앞선 턴 = 사전이 모르는 흩어짐의 신호.
    정리 패스에서 AI 가 읽고 '함께 볼 가지'·'찾는 말'을 고친다. 개인 데이터라 git 밖(data/recall_index/)."""
    try:
        import json
        import os
        from datetime import datetime
        import tree_recall
        path = os.path.join(tree_recall._index_dir(), "outside_hits.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        row = {"at": datetime.now().isoformat(timespec="seconds"), "store": store_key,
               "query": (user_message or "")[:80], "chosen": ["/".join(b) for b in r["branches"]],
               "outside": ["/".join(it.path) for it in r["outside"]]}
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


# 일화 기억 구획이 스스로 무엇인지와 여는 법을 말한다. (2026-11-27 실측: 11-19 뒤 이 구획이 실린 260턴 가운데 지난 실행을
# 연 턴은 2건이었다. 구획에는 요청문과 번호만 있었고 번호가 무엇을 여는지는 어디에도 적혀 있지 않았다. 에피소드 6701은
# 같은 날 오전 6694가 보류한 길을 다시 걸었다 — 6694의 줄이 구획에 있었다.)
EPISODES_NOTE = ("이 몸이 전에 받은 닮은 요청이다. 번호는 그 실행의 기록을 여는 열쇠다. 지금 요청이 그 일을 잇거나 다시 하는 "
                 "것이면 방향을 정하기 전에 그 실행이 어디까지 갔는지 읽는다 — "
                 '[self:body]{op:"trajectory", view:"trace", episode_id:번호}. 길 기록이 있는 실행은 응답의 path 에 '
                 "닿은 곳, 닫은 길과 가지 않은 길, 지나온 걸음이 실린다. 관련 없으면 무시한다.")


def _episodes(req: RecallRequest, recall: Recall) -> Block:
    from xml.sax.saxutils import escape, quoteattr
    from episode_logger import current_trajectory_identity
    from episode_recall import QUERY_CHARS, search
    from runtime_utils import get_base_path
    budget = BUDGET["episodes"]
    result = search(get_base_path(), req.message[:QUERY_CHARS], limit=budget["limit"], history=req.history)
    rows = []
    ids = []
    opening, closing = "<episodic_memory>\n", "\n</episodic_memory>"
    remaining = budget["chars"] - len(opening + closing)   # 줄에 쓰는 예산. 안내문은 여기서 빼지 않는다
    opening = f"<episodic_memory note={quoteattr(EPISODES_NOTE)}>\n"
    for item in result.get("items", []):
        who = escape((item["agent"] or "")[:32])
        label = "당시 요청" if item.get("trace_args") else "당시 요청(요약만 남음)"
        if item.get("path_record"):
            label = "길 기록 있음 · " + label
        prefix = f'{item["started_at"][:10]} · {who} · #{item["episode_id"]} · {label} “'
        excerpt = item["excerpt"]
        while excerpt and len(prefix + escape(excerpt) + "…”\n") > remaining:
            excerpt = excerpt[:-1]
        if not excerpt:
            break
        line = prefix + escape(excerpt) + ("…" if excerpt != item["excerpt"] else "") + "”"
        rows.append(line)
        remaining -= len(line) + 1
        ids.append(str(item["episode_id"]))
    return Block("episodes", "episodic_memory", opening + "\n".join(rows) + closing if rows else "",
                 status=result["status"], ids=ids, join={"episode_id": current_trajectory_identity()["episode_id"]},
                 meta={"coverage": result.get("coverage"), "query_chars": min(len(req.message), QUERY_CHARS)})


def _guide_map(req: RecallRequest, recall: Recall) -> Optional[Block]:
    """가이드 목차 — 가이드가 달린 실행기억 가지와 파일명만(실행기억 지도의 자동 주입은 2026-09-17 폐지)."""
    def run():
        import hippo_tree
        hippo_tree.sync_all()
        text = hippo_tree.guide_map_text()
        if not text:
            return Block("guide_map", "guide_map", "", status="empty")
        from guide_registry import catalog_revision
        revision = catalog_revision()
        xml = (
            f'<guide_map catalog_revision="{revision}" note="가이드 목차 — 주제 가지: 가이드 파일명. '
            '이어지는 대화에서도 현재 목차를 기준으로 한다. 과거 가이드 전문은 같은 catalog_revision이 '
            '표시된 경우에만 재사용하고, 지문이 없거나 다르면 작업에 필요한 가이드를 read_guide로 다시 읽는다. '
            '가이드의 유일한 목차이니 일이 속한 가지의 파일명을 '
            'read_guide 에 그대로 넣어 연다(의식은 guide_files 로 지목). 성공한 IBL 문장의 주제별 모음은 여기 실리지 않는다 — '
            + ('위 <execution_memory> 의 닮은 용례로 부족한 큰 일이면 ' if _hippocampus_wanted(req)
               else '전에 통한 문장이나 저장된 함수를 보고 싶으면 ')
            + '[self:memory]{op:\"recall\", node:\"<가지>\", store:\"실행\"} 로 '
            '가지를 열고, node 를 생략하면 실행기억 지도 전체가 나온다.">\n'
            + text + "\n</guide_map>"
        )
        print(f"[연상:가이드목차] {text.count(chr(10)) + 1}가지")
        return Block("guide_map", "guide_map", xml, meta={"branches": text.count(chr(10)) + 1})
    return _step("guide_map", run)


def _ibl_body(registration) -> str:
    """등록 기기에 IBL 문장을 받아 실행할 IndieBiz OS 가 있으면 그 몸을 한 마디로 소개한다(없으면 "").

    2026-11-12 사용자 결정 — 등록 기기에 IndieBiz OS 가 있으면 그 몸에 요청하는 것이 기본 통로다. 소개 행이
    위치·용도만 말하던 때 중앙은 IndieBiz OS 가 도는 PC 의 재생기·브라우저를 직접 다루다 207초를 썼고(에피소드 6039),
    같은 일을 그 몸에 문장으로 보내면 2초였다. 판정 근거는 기기의 신고(limb_keys.has_ibl_body)다."""
    import limb_keys
    if not limb_keys.has_ibl_body(registration):
        return ""
    caps = (registration or {}).get("capabilities") or {}
    count = (caps.get("card") or {}).get("action_count") if isinstance(caps.get("card"), dict) else None
    return f"IndieBiz OS(자체 어휘 {count}개)" if count else "IndieBiz OS"


def _own_abilities(caps) -> str:
    """기기가 신고한 능력 가운데 헬퍼로 직접 다룰 수 있는 실행 수단만 짧게 옮긴다. 신고에 없는 것은 적지 않는다."""
    if not isinstance(caps, dict):
        return ""
    found = []
    if caps.get("shell"):
        found.append("셸")
    if caps.get("python"):
        found.append("Python")
    player = caps.get("media_player")
    if isinstance(player, str) and player:
        found.append("재생기 " + re.sub(r"\.exe$", "", re.split(r"[\\/]", player)[-1], flags=re.I))
    elif caps.get("media") or "media" in (caps.get("ops") or []):
        found.append("재생기")
    session = caps.get("media_session") if isinstance(caps.get("media_session"), dict) else {}
    if caps.get("interactive") or session.get("display") or isinstance(caps.get("screen"), dict):
        found.append("화면")
    found.extend(label for key, label in (("camera", "카메라"), ("microphone", "마이크"), ("speaker", "스피커"))
                 if session.get(key))
    return ", ".join(found)


def _connected_limbs(req: RecallRequest, recall: Recall) -> Optional[Block]:
    """등록 대상의 식별·환경·자체 능력·배치/용도·드라이버 참조. 상태와 계약은 필요할 때 조회한다."""
    def run():
        allowed = _allowed_set(req.runner)
        if allowed is not None and "limbs" not in allowed:
            return None
        import device_registry as dr
        import limb_keys
        import hardware_registry
        from guide_registry import (TASK_MEMORY_REF, device_memory_leaf, driver_catalog, driver_matches,
                                    driver_memories)
        from xml.sax.saxutils import escape, quoteattr
        # Read ownership once per recall. No guide bodies, observations or installation status.
        catalog = driver_catalog()
        memories = driver_memories()   # 드라이버에 딸린 기억 트리의 이름(가이드 등록부의 memory 칸)
        live = dr.live_with_capability(limb_keys.GUEST_PC_CLASS)
        live_ids = {e.get("device_id") for e in live}
        records = {r["device_id"]: r for r in limb_keys.list_keys(include_revoked=False)
                   if not r.get("expired") and not r.get("invitation") and not limb_keys.is_member(r)
                   and (r.get("registration") or {}).get("state", "active") == "active"}
        hardware = [r for r in hardware_registry.devices() if not r["revoked"]]
        records.update({r["device_id"]: r for r in hardware})
        candidates = list(live) + hardware
        candidates.extend(r for did, r in records.items()
                          if did not in live_ids and (r.get("registration") or {}).get("context")
                          and (r.get("registration") or {}).get("adapter") != "network-api")
        devices, names, references = [], [], {}

        def attr_text(attrs):
            return " ".join(f"{k}={quoteattr(str(v))}" for k, v in attrs.items() if v)

        def introduce(name, device_id, kind, platform, adapter, context="", scope="unknown", channel_scopes=(),
                      own="", body=""):
            # 손발은 하드웨어 단위다 — 같은 PC 에 딸린 통로(관리 서비스)의 드라이버도 이 한 행에 싣는다.
            drivers = [d for d in catalog["drivers"] if any(driver_matches(
                d, platform=str(platform), adapter=adapter, service_scope=s) for s in (scope, *channel_scopes))]
            references.update((d["id"], d) for d in drivers)
            shared = {"kind": kind, "os": platform, "adapter": adapter, "body": body, "own": own,
                      "drivers": ",".join(d["id"] for d in drivers),
                      "elevate": "unattended" if "machine" in channel_scopes else ""}
            devices.append((name, device_id, shared, context))
            names.append(name)

        from common.platform_utils import host_os
        introduce("본체", "__local__", "pc", host_os(), "local")
        seen = {"__local__"}
        for e in candidates:
            device_id = e.get("device_id")
            rec = records.get(device_id)
            if rec is None or device_id in seen:
                continue
            seen.add(device_id)
            reg = rec.get("registration") or {}
            if reg.get("attached_to") in records:
                continue  # 다른 손발에 딸린 통로 — 그 하드웨어의 행에서 소개한다
            caps = reg.get("capabilities") or rec.get("env") or {}
            platform = caps.get("os") or ("android" if reg.get("kind") == "phone" or caps.get("sdk") else "")
            attached = [((r.get("registration") or {}).get("capabilities") or {}).get("service_scope", "unknown")
                        for r in records.values() if (r.get("registration") or {}).get("attached_to") == device_id]
            introduce(e.get("alias") or device_id, device_id, reg.get("kind"), platform,
                      reg.get("adapter") or ("resident-v1" if reg else "portable"),
                      reg.get("context") or "", caps.get("service_scope", "unknown"), tuple(attached),
                      own=_own_abilities(caps), body=_ibl_body(reg))
        # 같은 사실을 한 번만 적는다(2026-11-29). 종류·OS·어댑터·몸·자체 능력·드라이버가 같은 기기는 class 로 묶어
        # 그 꼬리표를 한 번 적고, 기기 줄에는 이름·ID 와 사용자의 배치·용도 설명만 둔다. 혼자인 기기는 전처럼 한 줄이다.
        # 빼는 사실은 없다 — 기기를 다루는 턴이 조회를 한 번 더 하지 않게 하려는 것이다(실사용 턴의 20%가 기기를 다뤘고
        # 그 3분의 2는 요청문에 기기 이름이 없었다. 9대를 6부류로 적으면 기기 줄이 2,186자에서 1,791자가 된다).
        classes = {}
        for name, device_id, shared, context in devices:
            classes.setdefault(tuple(shared.items()), []).append((name, device_id, context))
        rows = []
        for key, members in classes.items():
            shared = dict(key)
            if len(members) == 1:
                name, device_id, context = members[0]
                rows.append(f"  <limb {attr_text({'name': name, 'device_id': device_id, **shared, 'memo': device_memory_leaf(name, memories)})}>"
                            f"{escape(context)}</limb>")
                continue
            rows.append(f"  <class {attr_text(shared)}>")
            rows.extend(f"    <limb {attr_text({'name': n, 'device_id': i, 'memo': device_memory_leaf(n, memories)})}>"
                        f"{escape(c)}</limb>" for n, i, c in members)
            rows.append("  </class>")
        # 드라이버 참조도 한 줄이다. 가이드 파일은 드라이버 이름.md 이고, 다를 때만 `→파일` 로 밝힌다. 괄호는 조작면.
        if references:
            items = []
            for identifier, driver in references.items():
                surfaces = "·".join(driver.get("surfaces", []))
                item = f"{identifier}({surfaces})" if surfaces else identifier
                if driver["file"] != identifier + ".md":
                    item += "→" + driver["file"]
                items.append(item)
            rows.append('  <drivers guide="이름.md">' + escape(", ".join(items)) + "</drivers>")
        note = ("등록 대상 소개이며 실시간 접속·실행 가능을 보증하지 않는다. 본문은 사용자의 배치·용도 설명이다. "
                "class 는 같은 부류의 기기를 묶은 것이고 그 꼬리표는 안의 모든 기기에 해당한다. "
                "body 가 있는 기기는 같은 IBL 을 쓰는 IndieBiz OS 몸이다 — 그 기기에서 할 일은 "
                "[limbs:guestpc]{op:\"ibl\",limb,code} 로 문장을 보내면 그 몸이 자기 어휘로 실행한다. "
                "own·drivers 는 헬퍼로 직접 조작하는 수단이다 — body 가 없는 기기의 길이고, body 가 있는 기기에서는 "
                "그 몸이 못 하는 일(중앙과의 파일 전송, 그 몸의 설치·기동)에 쓴다. "
                "드라이버 자료는 read_guide(query=드라이버 이름.md — drivers 줄의 괄호는 그 드라이버가 맡는 조작면), "
                "등록 대상 상세는 [self:limb]{op:list,limb:이름/ID}로 조회한다.")
        # 기기별 사실의 자리(2026-11-30): 드라이버는 어느 기기에나 통하는 부르는 법이고, 이 집의 이 기기가 실제로
        # 어떻게 움직였는지는 기억 트리의 낱장에 있다. 낱장이 있는 기기에만 memo 를 붙여 헛읽기를 만들지 않는다.
        if memories:
            note += (f" memo 는 그 기기를 움직이며 알게 된 사실의 낱장이다({TASK_MEMORY_REF}/ 아래) — 그 기기를 움직이기 전에 읽는다. "
                     f"기기·앱을 움직이다 새로 알게 된 것(안 되는 것, 통한 우회, 걸린 시간)은 그 턴에 "
                     f"{TASK_MEMORY_REF}/{memories[0]}/ 의 낱장에 적는다(적는 법은 그 폴더의 지도.md).")
        return Block("connected_limbs", "connected_limbs",
                     f"<connected_limbs note={quoteattr(note)}>\n" + "\n".join(rows) + "\n</connected_limbs>", ids=names)
    return _step("limb_presence", run)


def _pending_repair(req: RecallRequest, recall: Recall) -> Optional[Block]:
    """직전 자기수리의 미보고 판정 — 질의 무관 강제 주입. 주인 것만 줍는다(2026-08-25 — 물음은 신원이 아니라 소유)."""
    def run():
        from runtime_utils import get_base_path
        import red_report
        text = red_report.pending_scent(str(get_base_path()), owner=red_report.current_owner())
        return Block("pending_repair", "repair_outcome", text) if text else None
    return _step("pending_repair", run)


def _decision_ledger(req: RecallRequest, recall: Recall) -> Optional[Block]:
    """사용자 판정 원장 — 상시 다이제스트 + 질의 일치 상세. 원장이 비면 0토큰."""
    def run():
        import decision_ledger
        text = decision_ledger.scent_xml(req.message)
        return Block("decision_ledger", "decision_ledger", text) if text else None
    return _step("decisions", run)


# ─────────────────────────── 공급원 (2상) ───────────────────────────





# ─────────────────────────── 제시 → 사용 결합 (2026-09-18, 2단계 ①) ───────────────────────────
# 형식은 공통(사건 `recall.used`: 공급원별 제시 id·사용 id·증거 종류), 해석은 기억별(아래 USAGE 표의 함수).
# 갱신 규칙은 각 기억의 것 그대로다 — 해마 success_rate 는 record_recall_outcome, 심층 used_at 은 증류 SAME/UPDATE·
# 명시 조회(touch). 여기서는 무엇이 제시됐고 무엇이 쓰였는지를 한 경로로 남길 뿐, 점수·성공률을 고치지 않는다.

_DEEP_RECALL_RE = re.compile(r"\[self:memory\]\s*\{([^}]*)\}")
_QUOTED_RE = re.compile(r'(\w+)\s*:\s*"([^"]*)"')


def _ibl_codes(tool_calls) -> List[str]:
    out = []
    for tc in tool_calls or []:
        if isinstance(tc, dict) and tc.get("tool_name") == "execute_ibl":
            if "_t0" in tc or (tc.get("input") or {}).get("check"):
                continue  # 검사만 했거나 결과 도착 전 중단된 요청은 실행 증거가 아니다.
            code = (tc.get("input") or {}).get("code", "")
            if code:
                from ibl_edition import explicit_source
                try:
                    out.append(explicit_source(code, (tc.get('input') or {}).get('edition')))
                except ValueError:
                    continue
    return out


def _used_hippocampus(ids, join, ev) -> Dict[str, Any]:
    """동작 선택 인자와 호출 순서를 대조한다. 이름 호출도 같은 구문 관문을 쓴다."""
    from ibl_distill_gates import recall_used
    codes = ev.get("ibl_codes") or []
    used, attempted, successful, receipts = [], [], [], []
    actual = []
    import json
    for call in ev.get('tool_calls') or []:
        if '_t0' in call or (call.get('input') or {}).get('check'):
            continue
        try:
            raw = call.get('result')
            raw = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(raw, dict):
                actual.extend(raw.get('capability_usage') or [])
        except (ValueError, TypeError):
            continue
    for it in join.get("items") or []:
        alias = it.get("alias") or ""
        if it.get('function_ref'):
            matches = [r for r in actual if isinstance(r, dict) and isinstance(r.get('function_ref'), dict)
                       and all(r['function_ref'].get(k) == it['function_ref'].get(k)
                               for k in ('scope_id', 'function_id', 'revision'))]
            if matches:
                used.append(it['id'])
                attempted.append(it['id'])
                if any(r.get('success') is True and r.get('source_complete') is not False for r in matches):
                    successful.append(it['id'])
                receipts.extend({'id': it['id'], **{k: r[k] for k in
                    ('function_ref', 'run_id', 'call_id', 'success', 'source_complete') if k in r}} for r in matches)
            continue  # A name or a copied body cannot prove use of this revision.
        if (recall_used(it.get("code"), codes)
                or (alias and recall_used(f'[fn:{alias}]{{}}', codes))):
            used.append(it["id"])
    return {"used": used, "evidence": "executed", "ibl_calls": len(codes),
            'attempted': attempted, 'successful': successful, 'function_receipts': receipts,
            'quality_contribution': 'not_inferred'}




def _used_deep(ids, join, ev) -> Dict[str, Any]:
    """사용자 사실 — ① 명시 조회: 이 턴의 `[self:memory]{op:"recall", node|expand}` 가 제시 항목의 가지·id 를 열었다(expanded).
    ② 확인: 턴 끝 증류가 그 항목을 SAME/UPDATE 로 다시 만나 used_at 을 올렸다(confirmed — 호출자가 전후 대조로 준다)."""
    paths = join.get("paths") or {}
    opened, expanded_ids = [], set()
    for c in ev.get("ibl_codes") or []:
        for m in _DEEP_RECALL_RE.finditer(c):
            args = dict(_QUOTED_RE.findall(m.group(1)))
            if args.get("op") != "recall" or args.get("store") == "실행":
                continue
            if args.get("node"):
                opened.append(args["node"].strip("/"))
            for x in re.findall(r"#(\d+)", args.get("expand") or ""):
                expanded_ids.add(x)
    used, evidence = [], []
    for i in ids:
        p = paths.get(i, "")
        if i in expanded_ids or any(p == o or p.startswith(o + "/") for o in opened if o):
            used.append(i); evidence.append("expanded")
        elif i in set(ev.get("deep_touched") or []):
            used.append(i); evidence.append("confirmed")
    return {"used": used, "evidence": "+".join(sorted(set(evidence))) or "none", "opened": opened[:5]}


def _used_episodes(ids, join, ev):
    from episode_recall import opened_candidates
    from runtime_utils import get_base_path
    opened = opened_candidates(get_base_path(), join.get("episode_id"), ids)
    return {"used": [i for i in ids if i in opened], "evidence": "opened" if opened else "none",
            "views": opened}


def _used_capabilities(ids, join, ev):
    """자동주입 제거 전 제시 기록을 가진 재개 턴의 사용 증거를 해석한다."""
    import json
    used = set()
    for call in ev.get('tool_calls') or []:
        raw = call.get('result')
        try:
            raw = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            continue
        if isinstance(raw, dict):
            used.update(row['id'] for row in raw.get('capability_usage', []) if row.get('success'))
    actual = sorted(used.intersection(ids))
    return {'used': actual, 'evidence': 'executed' if actual else 'none',
            'quality_contribution': 'not_inferred'}


USAGE: Dict[str, Callable] = {
    "reusable_capabilities": _used_capabilities,
    "hippocampus": _used_hippocampus,
    "recalled_memory": _used_deep,
    "episodes": _used_episodes,
}


def deep_used_at(db_path: str, ids) -> Dict[str, Any]:
    """제시된 심층기억 id 의 used_at 스냅샷 — 턴 끝 증류 전후를 대조해 confirmed 를 가른다."""
    if not db_path or not ids:
        return {}
    try:
        import sqlite3
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        try:
            marks = ",".join("?" * len(ids))
            rows = conn.execute(f"SELECT id, used_at FROM memories WHERE id IN ({marks})", [int(i) for i in ids]).fetchall()
        finally:
            conn.close()
        return {str(i): u for i, u in rows}
    except Exception:
        return {}


def record_usage(presented, *, tool_calls=None, response: str = "", deep_touched=None,
                 phase="distill", completed=None) -> List[Dict[str, Any]]:
    """턴 끝 — 제시된 후보 중 무엇이 쓰였는지 기억별 해석기로 가르고 `recall.used` 사건 하나로 남긴다. 실패는 무시."""
    if not presented:
        return []
    ev = {"ibl_codes": _ibl_codes(tool_calls), "tool_calls": tool_calls or [], "response": response or "", "deep_touched": list(deep_touched or [])}
    out = []
    for p in presented:
        fn = USAGE.get(p.get("source"))
        if fn is None or not p.get("ids"):
            continue
        try:
            r = fn(list(p["ids"]), p.get("join") or {}, ev)
        except Exception as e:  # noqa: BLE001
            r = {"used": [], "evidence": "error", "error": type(e).__name__}
        out.append({"source": p["source"], **({"recall_id": p["recall_id"]} if p.get("recall_id") else {}),
                    "presented": list(p["ids"])[:10], "used": list(r.get("used") or [])[:10],
                    "evidence": r.get("evidence", ""), **{k: v for k, v in r.items() if k not in ("used", "evidence")}})
    if out:
        try:
            from episode_logger import record_trajectory_event
            record_trajectory_event("recall.used", {"blocks": out, "phase": phase,
                                                    **({"completed": completed} if completed is not None else {})})
        except Exception:
            pass
        print("[연상:사용] " + " · ".join(f"{o['source']} {len(o['used'])}/{len(o['presented'])}({o['evidence']})" for o in out))
    return out


# ─────────────────────────── 정책 표 ───────────────────────────
# 순서 = 주입 순서. 새 기억·새 채널은 여기 한 줄이다 — 파이프라인·통신·프리뷰·스위치는 이 표를 모른다.
# personal: 주인 것(주체 관문). needs: 요청의 불 필드(deep=심층기억 자동 주입 — 포식 표면은 False).

SOURCES = (
    Source("hippocampus", "execution_memory", 1, True, _hippocampus),
    Source("memory_map", "memory_map", 1, True, _memory_map, needs="deep"),
    Source("recalled_memory", "recalled_memory", 1, True, _recalled_memory, needs="deep"),
    Source("episodes", "episodic_memory", 1, True, _episodes),
    Source("guide_map", "guide_map", 1, True, _guide_map, once=True),
    Source("forage_memory", "forage_memory", 1, True, None, auto=False),   # 어휘가 입구: [self:forage]{op:"recall"} 로만
    Source("connected_limbs", "connected_limbs", 1, True, _connected_limbs, once=True),
    Source("pending_repair", "repair_outcome", 1, True, _pending_repair),
    Source("decision_ledger", "decision_ledger", 1, True, _decision_ledger, once=True),
)

# 채널별 정책 — 어느 공급원이 자동으로 도는가. None = 전부.
CHANNELS: Dict[str, Optional[Dict[str, set]]] = {
    "pipeline": None,
    "preview": None,
    "sample": None,
    "agent_message": None,
    "switch": None,
}

# 후보 수 — 기억별 자동 주입 분량의 정책 값(2026-09-18 ③: 코드 상수에서 표로). 값은 종전 그대로.
BUDGET: Dict[str, Dict[str, int]] = {
    "episodes": {"limit": 3, "chars": 600},
    "hippocampus": {"top_k": 5, "phrase_k": 2},                  # 낱말 Top-5 · 관용구 Top-2
    "recalled_memory": {"n_branches": 2, "k_in": 2, "k_out": 1},  # 가지 2 → 안 2건 + 밖 1건
}


def session_once_tags() -> tuple:
    """이어지는 세션에 한 번만 싣는 구획의 태그. 조립은 매 턴 온전한 글을 만든다 — 앞 턴의 사본이 문맥에 그대로 있는
    공급자(CLI 세션 재개)가 보낼 때 바뀌지 않은 구획을 한 줄로 바꾼다(providers/cli_sessions.omit_delivered).
    세션이 새로 열리거나 압축되면 다시 온전히 싣는다. 이력을 매 턴 다시 짜는 공급자에는 앞 턴의 사본이 없으므로 그대로다."""
    return tuple(src.tag for src in SOURCES if src.once)


def _enabled(channel: str, source: str) -> bool:
    policy = CHANNELS.get(channel)
    if channel not in CHANNELS:
        raise ValueError(f"associative_recall: 모르는 채널 {channel!r} — CHANNELS 에 정책을 적어라")
    if policy is None:
        return True
    if "only" in policy:
        return source in policy["only"]
    return source not in policy.get("exclude", set())
