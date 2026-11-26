"""
hippo_tree.py — 실행기억(해마 용례)의 **주제 가지 트리 문서** + 지도(목차)

2026-09-03 사용자 판정: "같은 방식으로 실행기억도 — 주제별 폴더로 만들어 서치할 수 있지 않을까" → 추천대로 착수.

원리(심층 기억 memory_tree 와 같은 배치, 다른 점 하나)
- 용례(의도 → IBL 문장) 평면 표 위에 **주제 가지**(`topic` 컬럼, `보고서/부동산` 꼴)를 얹는다.
  가지는 가이드와 맞물린다(`guide:` 줄) — 가이드는 주제의 산문, 가지 문서는 그 주제에서 실제로
  성공한 문장들. 결정화 사다리(용례 → 워크플로 → 가이드)가 한 자리에 놓인다.
- 가지마다 문서 하나: `data/hippocampus_tree/<가지>/memory.md`(표식 + `> 한 줄 요약` + `guide:` +
  `## 용례` 기계 절 + 갱신 기록). 문서가 정본, DB 는 색인 — 사람이 줄을 고치면 색인이 따라온다.
- **가이드 목차만 항상 올린다**(`<guide_map>`, 2026-09-17 — 옛 `<execution_map>` 상시 주입 폐지. 전체 지도는 recall 의 node 생략으로 본다), 가지의 내용은 AI 가 `[self:memory]{op:"recall",
  node, store:"실행"}` 로 연다.
- ★다른 점: 매 턴의 유사도 자동 주입(해마 Top-5·반사 0.85)은 **그대로 둔다** — "이 말을 IBL 로 어떻게
  쓰나"는 사용자 문장 자체가 단서라 벡터가 맞는 도구. 트리는 대체가 아니라 축 하나를 얹는 것.
- 어디에 넣을지는 AI 가 정한다: 증류기가 지도를 보고 topic 을 적는다(코드 분류기 없음). 미배치는
  `file_unfiled` 가 모델에게 배치시킨다.
- **관용구 절(2026-09-04, docs/IBL_IDIOM_TIER_HANDOFF.md)**: 낱말(용례 한 문장)과 얼린 워크플로 사이의
  층. 독립 문장 2~8개를 `;` 로 이은 골격에 구체값은 `${슬롯}` 으로 비운 것 — DB 에는 `category='phrase'`
  로 살고, 가지 문서의 `## 관용구` 절이 정본(용례 절과 같은 규약: 사람이 고친 블록은 구문 관문을 거쳐
  색인 반영, 지우면 색인에서도 지워짐). `## 주행`(녹취록)은 관용구의 증거로 남고, 관용구는 그 위의 추상.
"""
import json
import os
from pathlib import Path
import re
import sqlite3
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

import tree_doc   # 가지 문서 기질(표식·절·요약·갱신 기록·도장·동기화 계획) — 세 트리 기억이 한 벌을 쓴다(2026-09-18)

DOC_NAME = "memory.md"
SECTION = "## 용례"
LEDGER = tree_doc.LEDGER
RUNS = "## 주행"
RUNS_MAX = 20                 # 가지당 보존 주행 수
RUNS_MAX_SENTENCES = 30       # 주행당 문장 수 상한(넘으면 앞부분만, 절단 신고)
RUNS_MAX_LEN = 400            # 문장 한 줄 상한(넘으면 꼬리 절단 신고)
RUNS_NOTE = ("<!-- 이 가지에서 실제로 성공한 주행의 문장 묶음(실행 순서 그대로). 얼린 프로그램이 아니라 용례 — "
             f"다음 주행이 읽고 고쳐 쓴다. 최근 {RUNS_MAX}건·주행당 {RUNS_MAX_SENTENCES}문장, 오래된 것부터 빠진다. "
             "한 주행 = `### 날짜 · 의도 · 문장 n · ✓ · 호출 k · 실패 m · 타이핑 NK자` 머리(비용은 적합도 — "
             "호출이 적고 첫 프로그램이 맞은 주행이 좋은 주행) + (있으면) `놓침: ` 줄 + 번호 목록. -->")
RUN_HEAD_RE = re.compile(r"(?m)^### (\d{4}-\d{2}-\d{2})")
# 주행 머리 전체 — 비용 꼬리(호출·실패·타이핑)는 2026-09-05 부터, 옛 머리(꼬리 없음)도 읽는다
RUN_HEAD_FULL_RE = re.compile(
    r"^### (\d{4}-\d{2}-\d{2}) · (.*?) · 문장 (\d+) · ([✓✗])"
    r"(?: · 호출 (\d+) · 실패 (\d+) · 타이핑 ([\d.]+)(K?)자)?\s*$")
RUN_MISSED_PREFIX = "놓침: "
PHRASES = "## 관용구"
PHRASE_CATEGORY = "phrase"
PHRASE_MIN_SENTENCES = 2      # 한 문장은 낱말이다
PHRASE_MAX_SENTENCES = 10     # 프롬프트는 3~8 을 권하고, 관문은 10 에서 자른다(넘으면 거절)
PHRASES_NOTE = ("<!-- 기계가 읽는 절: 관용구 = 독립 문장 2~8개의 골격(실행 순서), 구체값은 `${슬롯}` 으로 비어 있다. "
                "얼린 프로그램이 아니라 다음 주행이 슬롯을 채우고 문장을 빼거나 더해 쓰는 모양이다. "
                "관용구는 이름 붙은 함수다(2026-09-05) — 머리의 이름으로 `[fn:이름]{슬롯…}` 을 부르면 그대로 돌고, 고치려면 "
                "`[def: 이름]{문장들}` 로 프로그램에 붙여 넣는다. 한 관용구 = `### 이름 — 의도 · 문장 n · 슬롯 a, b ‹#id · ✓성공/✗실패 · 날짜›` "
                "머리 + `호출: ` 줄 + 번호 목록(문장마다 `코드`). "
                "이 문서는 함수 참조와 사용 맥락이다. 설명 편집·카드 삭제는 기억만 바꾼다. 본문·이름의 변경과 신규 정의는 공통 관용구 저장으로 제출하며, 문서의 변경안은 후보로 보존한다. -->")
PHRASE_HEAD_RE = re.compile(r"^### (?:(\S+) — )?(.*?) · 문장 (\d+)(?: · 슬롯 (.*?))?(?:\s*‹#(\d+)[^›]*›)?\s*$")
PHRASE_CALL_RE = re.compile(r"^호출: `(.+)`\s*$")
PHRASE_LINE_RE = re.compile(r"^\d+\. `(.+)`\s*$")
MARKER_RE = tree_doc.marker_re("hippo-topic", "topic")
GUIDE_RE = re.compile(r"(?m)^guide:\s*(.+?)\s*$")
LINE_RE = re.compile(r'^- (.*?)\s+→\s+`(.+?)`\s*‹#(\d+)[^›]*›\s*$')      # 색인된 줄
NEW_LINE_RE = re.compile(r'^- (.*?)\s+→\s+`(.+?)`\s*(?:‹[^›]*›)?\s*$')   # 사람이 새로 적은 줄(#id 없음)
SECTION_NOTE = ("<!-- 기계가 읽는 절: 한 줄 = 용례 하나 `- 의도 → `IBL 문장` ‹#id · ✓성공/✗실패 · 날짜›`. "
                "줄을 고치면 색인이 따라오고, 지우면 색인에서도 지워지며, #id 없이 `- 의도 → `문장`` 을 적으면 "
                "새 용례가 된다(구문 관문 통과 시). 요약·guide·산문은 자유롭게 쓴다. -->")
GIST_PLACEHOLDER = "(한 줄 요약 — 이 주제에서 IBL 로 무엇을 하나. AI 가 채운다; 지도에 실린다)"
MAX_DEPTH = 3


def _default_db_path() -> str:
    try:
        import ibl_usage_db as U
        for name in ("DB_PATH", "_DB_PATH"):
            if hasattr(U, name):
                return str(getattr(U, name))
        for name in ("_db_path", "_resolve_db_path", "resolve_db_path", "db_path"):
            fn = getattr(U, name, None)
            if callable(fn):
                return str(fn())
    except Exception:
        pass
    from runtime_utils import get_base_path
    return str(get_base_path() / "data" / "ibl_usage.db")


def _base_dir() -> str:
    from runtime_utils import get_base_path
    return str(get_base_path())


DOC_DIR: Optional[str] = None   # 시험이 바꾼다; None 이면 <base>/data/hippocampus_tree
GUIDE_DB_PATH: Optional[str] = None   # 시험이 바꾼다; None 이면 <base>/data/guide_db.json
_seed_cache: Tuple[float, Dict[str, str]] = (-1.0, {})


def guide_db_path() -> str:
    return GUIDE_DB_PATH or os.path.join(_base_dir(), "data", "guide_db.json")


def seed_guides(topic: str) -> str:
    """가이드 씨앗 — guide_db.json 의 `topic` 필드(추적되는 데이터)로 가지↔가이드를 나른다 (2026-09-03).

    가지 문서(data/hippocampus_tree/)는 몸-사적(gitignore)이라 `guide:` 줄만으로는 빈 몸(새 설치)의
    지도에 가이드가 하나도 안 실린다. 등록(이 `topic`)이 곧 노출이다 — 문서의 `guide:` 줄은 순서를
    정하고 다른 가지의 가이드를 덧붙일 뿐, 등록된 가이드를 가리지 못한다(merge_guides, 2026-11-26).
    반환은 문서와 같은 꼴 — 쉼표 목록.
    """
    return _guide_seed_index().get(norm_topic(topic), "")


def _guide_seed_index() -> Dict[str, str]:
    """새 몸도 기억 문서 없이 guide_db의 같은 지도를 받는다."""
    global _seed_cache
    p = guide_db_path()
    try:
        mt = os.path.getmtime(p)
    except OSError:
        return {}
    key = (p, mt)
    if _seed_cache[0] != key:
        _seed_cache = (key, _read_guide_seeds(p))
    return _seed_cache[1]


def _read_guide_seeds(path: str) -> Dict[str, str]:
    idx: Dict[str, List[str]] = {}
    try:
        with open(path, encoding="utf-8") as f:
            for g in (json.load(f).get("guides") or []):
                t = norm_topic(g.get("topic"))
                if t and g.get("file"):
                    idx.setdefault(t, []).append(str(g["file"]))
    except (OSError, ValueError):
        return {}
    return {t: ", ".join(v) for t, v in idx.items()}


def _guide_names(text: str) -> List[str]:
    return [x for x in (p.strip().strip("`") for p in (text or "").split(",")) if x]


def merge_guides(line: str, seed: str) -> Tuple[str, List[str]]:
    """가지 문서 `guide:` 줄과 등록부 씨앗의 합 — (쉼표 목록, 씨앗에서만 온 이름들).

    2026-11-26: 줄이 씨앗을 통째로 대체하던 규칙을 합침으로 바꿨다. 줄은 껍데기를 만들 때 등록부에서
    한 번 베껴 적힐 뿐 갱신되지 않아, 그 뒤 등록된 가이드가 지도에서 빠졌다(등록 104편 중 19편 실측).
    줄에 적힌 것이 먼저 오고(순서·덧붙임은 문서가 정한다) 줄에 없는 등록 가이드가 뒤에 붙는다.
    가이드를 지도에서 내리는 길은 등록부의 `topic` 을 고치는 것 하나다.
    """
    names = _guide_names(line)
    seen = {os.path.basename(x) for x in names}
    seeded = []
    for x in _guide_names(seed):
        if os.path.basename(x) not in seen:
            seen.add(os.path.basename(x))
            seeded.append(x)
    return ", ".join(names + seeded), seeded


def guide_links(tree_dir=None, index_path=None) -> Dict[str, Dict[str, Any]]:
    """실행 지도와 생명주기가 공유하는 유효 가이드 링크 — 가지 문서 줄과 등록부 씨앗의 합.

    `source` 는 가지 문서에 줄이 있으면 tree, 없으면 tree-seed. `seeded` 는 씨앗에서만 온 이름들로,
    생명주기가 그 이름의 출처를 tree-seed 로 센다."""
    seeds = _guide_seed_index() if index_path is None else _read_guide_seeds(str(index_path))
    links = {t: {"guide": guide, "source": "tree-seed", "seeded": _guide_names(guide)}
             for t, guide in seeds.items()}
    root = Path(tree_dir or doc_dir())
    if root.is_dir():
        for path in sorted(root.rglob(DOC_NAME)):
            line = guide_of(str(path))
            if line:
                topic = norm_topic(str(path.parent.relative_to(root)))
                guide, seeded = merge_guides(line, seeds.get(topic, ""))
                links[topic] = {"guide": guide, "source": "tree", "seeded": seeded}
    return links


def doc_dir() -> str:
    return DOC_DIR or os.path.join(_base_dir(), "data", "hippocampus_tree")


# ─────────────────────────── 위치 ───────────────────────────

def norm_topic(topic: Optional[str]) -> str:
    parts = []
    for seg in str(topic or "").replace("\\", "/").split("/"):
        seg = re.sub(r"\s+", " ", seg).strip().strip(".")
        if seg:
            parts.append(seg)
    return "/".join(parts[:MAX_DEPTH])


def topic_dir(topic: str) -> str:
    t = norm_topic(topic)
    return os.path.join(doc_dir(), *t.split("/")) if t else doc_dir()


def doc_path(topic: str) -> str:
    return os.path.join(topic_dir(topic), DOC_NAME)


def parent_of(topic: str) -> Optional[str]:
    t = norm_topic(topic)
    if not t:
        return None
    return t.rsplit("/", 1)[0] if "/" in t else ""


# ─────────────────────────── 색인(DB) ───────────────────────────

def _conn(db_path: Optional[str] = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or _default_db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_column(db_path: Optional[str] = None) -> None:
    conn = sqlite3.connect(db_path or _default_db_path(), timeout=10)
    try:
        # 자리: 컬럼 → 선언. 여기 없는 컬럼을 rows_of 가 SELECT 하면 OperationalError 로 **가지 전체가 빈다**
        # (rows_of 의 except 는 [] 를 돌려준다) — 새 컬럼은 반드시 이 자리에도 등록한다.
        for col, decl in (("topic", "TEXT DEFAULT ''"), ("alias", "TEXT DEFAULT ''"),
                          ("returns", "TEXT DEFAULT ''"), ("provenance", "TEXT DEFAULT '{}'"),
                          # signature 는 NULL=미계산 / ''=인자 없음 을 구분해야 한다(2026-09-06) — 기본값을 주지 않는다
                          ("signature", "TEXT"),
                          ("bypass_count", "INTEGER DEFAULT 0"),     # 우회 횟수(2026-09-07)
                          # 상시 소개 여부(2026-09-07 사용자 판정): 1 = 시스템 프롬프트의 이름 지도에 선다
                          # = **어휘**. 어휘는 자동으로 늘지 않는다 — 사람이 부정기로 고른다
                          # (scripts/register_idiom.py). 0 = 등록만 — 이름으로 부를 수는 있으나 소개되지
                          # 않아 보통은 쓰이지 않는다(앱 버튼 같은 명시 호출의 자리).
                          ("always_on", "INTEGER DEFAULT 0")):
            try:
                conn.execute(f"SELECT {col} FROM ibl_examples LIMIT 1")
            except sqlite3.OperationalError:
                try:
                    conn.execute(f"ALTER TABLE ibl_examples ADD COLUMN {col} {decl}")
                    conn.commit()
                except sqlite3.OperationalError:
                    pass
    finally:
        conn.close()


def rows_of(topic: str, db_path: Optional[str] = None, kind: str = "all") -> List[Dict[str, Any]]:
    """가지의 용례 행. kind: "all" | "word"(관용구 제외) | "phrase"(관용구만)."""
    ensure_column(db_path)
    conn = _conn(db_path)
    try:
        where = {"word": " AND COALESCE(category,'') != ?", "phrase": " AND COALESCE(category,'') = ?"}.get(kind, "")
        args = (norm_topic(topic),) + ((PHRASE_CATEGORY,) if where else ())
        rows = conn.execute(
            "SELECT id, intent, ibl_code, nodes, category, source, success_count, fail_count, created_at, updated_at, "
            "COALESCE(topic,'') AS topic, COALESCE(alias,'') AS alias, COALESCE(returns,'') AS returns, signature, "
            "COALESCE(bypass_count,0) AS bypass_count, COALESCE(provenance,'{}') AS provenance "
            "FROM ibl_current_examples WHERE COALESCE(topic,'') = ?" + where +
            " ORDER BY created_at, id", args).fetchall()
        from ibl_usage_db import execution_success_rate
        import function_store
        view = function_store.snapshot()
        result = [function_store.project_memory(dict(r), view=view) for r in rows]
        for row in result:
            row['success_rate'] = execution_success_rate(row['success_count'] or 0, row['fail_count'] or 0)
        return result
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()


def _counts(db_path: Optional[str], phrase: bool) -> Dict[str, int]:
    ensure_column(db_path)
    conn = _conn(db_path)
    try:
        rows = conn.execute(
            "SELECT COALESCE(topic,'') AS t, COUNT(*) AS c FROM ibl_current_examples WHERE COALESCE(category,'') "
            + ("=" if phrase else "!=") + " ? GROUP BY t", (PHRASE_CATEGORY,)).fetchall()
        return {norm_topic(r["t"]): r["c"] for r in rows}
    except sqlite3.OperationalError:
        return {}
    finally:
        conn.close()


def topic_counts(db_path: Optional[str] = None) -> Dict[str, int]:
    """가지별 낱말(용례) 수 — 관용구는 뺀다(phrase_counts 가 센다)."""
    return _counts(db_path, phrase=False)


def phrase_counts(db_path: Optional[str] = None) -> Dict[str, int]:
    """가지별 관용구 수."""
    return _counts(db_path, phrase=True)


def all_topics(db_path: Optional[str] = None) -> List[str]:
    topics = set(topic_counts(db_path).keys()) | set(phrase_counts(db_path).keys())
    root = doc_dir()
    if os.path.isdir(root):
        for cur, _d, files in os.walk(root):
            if DOC_NAME in files:
                rel = os.path.relpath(cur, root)
                topics.add("" if rel == "." else norm_topic(rel.replace(os.sep, "/")))
    for t in list(topics):
        p = parent_of(t)
        while p is not None:
            topics.add(p)
            p = parent_of(p)
    topics.add("")
    return sorted(topics, key=lambda s: (s.count("/"), s))


def children_of(topic: str, db_path: Optional[str] = None) -> List[str]:
    t = norm_topic(topic)
    return [m for m in all_topics(db_path) if m and parent_of(m) == t]


def unfiled(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    return rows_of("", db_path)


# ─────────────────────────── 문서 렌더 ───────────────────────────

_one_line = tree_doc.one_line


def render_line(r: Dict[str, Any]) -> str:
    s, f = int(r.get("success_count") or 0), int(r.get("fail_count") or 0)
    meta = [f"#{r['id']}"]
    if s or f:
        meta.append(f"✓{s}/✗{f}")
    meta.append((r.get("created_at") or "")[:10])
    code = json.dumps(r.get("ibl_code") or "", ensure_ascii=False).replace("`", "\\u0060")
    return f"- {_one_line(r.get('intent'))} → `{code}` {tree_doc.meta(meta)}"


def render_section(rows: List[Dict[str, Any]]) -> str:
    body = [SECTION, SECTION_NOTE]
    body.extend(render_line(r) for r in rows)
    return "\n".join(body) + "\n"


# ─────────────────────────── 관용구 (phrase) ───────────────────────────

def split_sentences(code: str) -> List[str]:
    """A stored program is one closed unit for selection and reuse."""
    return [code] if isinstance(code, str) and code.strip() else []






def join_sentences(sentences: List[str]) -> str:
    return '\n'.join(s for s in sentences if s and s.strip())


def _parse_signature(raw) -> tuple:
    """저장된 서명 → (names, known). 규약의 단일 소스는 원장(ibl_usage_db.parse_signature)."""
    try:
        from ibl_usage_db import parse_signature
        return parse_signature(raw)
    except Exception:
        return ([], False)


def slot_names(code: str, signature: Any = None) -> List[str]:
    """Stored compiler signature, or explicit parameters in a current definition."""
    names, known = _parse_signature(signature)
    if known:
        return names
    from common.expression_parser import parse
    try:
        statements = parse(code).data['statements']
        if len(statements) == 1 and statements[0].kind == 'def':
            return [name for name, default in statements[0].data['params'].items() if default is None]
    except Exception:
        pass
    return []


def phrase_call_line(alias: str, code: str, returns: str = "", signature: Any = None,
                     *, observed: str = "", call_only: bool = False) -> str:
    """관용구를 그대로 쓰는 호출 한 줄 — `[fn:이름]{슬롯: "…", …} → 반환` (슬롯은 실행기가 계산한 저장 서명,
    반환은 ibl_typecheck 가 계산한 `items⟨열⟩`/`prose`/`?` — 2026-09-05: 부르기 전에 무엇이 나올지 알아야 뒤 문장을 쓴다)."""
    if not alias:
        return ""
    slots = slot_names(code or "", signature)
    args = ", ".join(f'{s}: "…"' for s in slots)
    prefix = ''
    from ibl_returns_observed import returns_display
    returns = returns_display(returns, observed)
    return prefix + f"[fn:{alias}]{{{args}}}" + (f" → {returns}" if returns else "")


def phrase_def_block(alias: str, code: str) -> str:
    """Stored functions already carry their explicit definition and signature."""
    return code


def phrase_expand_card(r: Dict[str, Any]) -> str:
    """expand:"이름" 이 여는 카드 — **호출 한 줄이 먼저**, 정의는 고칠 때만 쓰는 것으로 뒤에.

    2026-09-07 ep2952 재진단: 의식이 `[fn:유튜브팁보고서작성]` 을 지정했고 실행자는 expand 로 정의를 열었는데,
    옛 카드는 `[def:]` 본문이 먼저·호출 줄이 꼬리였다 — 본문이 보이자 실행자는 그것을 베껴 변형을 쳤다(35호출·실패 8).
    실행 0 인 정의는 그렇다고 말한다(슬롯 값의 모양은 검증 전 — 첫 호출이 검증이다)."""
    alias = (r.get("alias") or "").strip()
    code = r.get("ibl_code") or ""
    s, f = int(r.get("success_count") or 0), int(r.get("fail_count") or 0)
    ran = f"✓{s}/✗{f}" if (s or f) else "실행 0 — 아직 한 번도 돌지 않은 정의(슬롯 값의 모양은 검증 전, 첫 호출이 검증이다)"
    # 우회 횟수(2026-09-07): '실행 0' 만으로는 *아직 안 써 본 새 정의* 와 *열어 보고 매번 거부당한 낡은 정의* 가
    # 표면에서 글자가 같았다. 거부가 쌓였으면 이 본문을 다시 베끼지 말고 고쳐 부르라는 뜻이다.
    b = int(r.get("bypass_count") or 0)
    if b:
        ran += (f" · 거부 {b}회 — 이 정의를 열어 보고 부르지 않은 실행이 {b}번. 또 베끼지 말고, 안 맞는 문장을 "
                f"정의를 검증하고 현재 revision을 지정해 공통 저장으로 개정하세요")
    call = phrase_call_line(alias, code, (r.get("returns") or "").strip(), r.get("signature"),
                            observed=r.get("returns_observed") or "")
    from corpus_policy import applicability_note
    condition = applicability_note(r.get("provenance"))
    return "\n".join([
        f"호출: {call}",
        *([f"적용 조건: {condition}"] if condition else []),
        f"문장 {len(split_sentences(code))} · {ran}",
        "그대로 쓰려면 위 한 줄. 아래 정의는 문장을 빼거나 더할 때만 — 해당 판본의 함수 정의를 프로그램에 붙여 고친 뒤 "
        "[fn:이름]{…} 으로 부른다. 본문을 베껴 새로 치면 이름·성공/실패 귀속이 끊기고 다음 호가 또 처음부터 조립한다.",
        phrase_def_block(alias, code),
    ])


def render_phrase(r: Dict[str, Any]) -> str:
    s, f = int(r.get("success_count") or 0), int(r.get("fail_count") or 0)
    meta = [f"#{r['id']}"]
    if s or f:
        meta.append(f"✓{s}/✗{f}")
    meta.append((r.get("created_at") or "")[:10])
    code = r.get("ibl_code") or ""
    sents = split_sentences(code)
    slots = slot_names(code, r.get("signature"))
    alias = (r.get("alias") or "").strip()
    head = "### " + (f"{alias} — " if alias else "") + f"{_one_line(r.get('intent'))} · 문장 {len(sents)}"
    if slots:
        head += " · 슬롯 " + ", ".join(slots)
    head += " " + tree_doc.meta(meta)
    lines = [head]
    if alias:
        lines.append(f"호출: `{phrase_call_line(alias, code, (r.get('returns') or '').strip(), r.get('signature'))}`")
    for i, sent in enumerate(sents, 1):
        encoded = json.dumps(sent, ensure_ascii=False).replace("`", "\\u0060")
        lines.append(f"{i}. `{encoded}`")
    return "\n".join(lines)


def render_phrases(rows: List[Dict[str, Any]]) -> str:
    body = [PHRASES, PHRASES_NOTE]
    body.extend(render_phrase(r) for r in rows)
    return "\n".join(body) + "\n"


def _split_phrases(text: str) -> Tuple[str, str, str]:
    """`## 관용구` 절을 (앞, 절, 뒤) 로. 없으면 `## 주행` 앞(없으면 갱신 기록 앞)을 자리로 잡는다."""
    return tree_doc.split_section(text, PHRASES, anchors=(RUNS, LEDGER))


def _replace_phrases(text: str, section: str) -> str:
    return tree_doc.replace_section(text, PHRASES, section, anchors=(RUNS, LEDGER))


def parse_phrases(text: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """`## 관용구` 절 → (색인된 블록, 사람이 새로 적은 블록). 블록 = 머리 + 번호 목록, 코드 = 문장을 `; ` 로 이은 것."""
    _h, sec, _t = _split_phrases(text)
    known, fresh = [], []
    cur = None
    def _flush():
        if cur and cur["sentences"]:
            item = {"intent": cur["intent"], "ibl_code": join_sentences(cur["sentences"]), "alias": cur.get("alias") or ""}
            if cur["id"] is not None:
                item["id"] = cur["id"]; known.append(item)
            else:
                fresh.append(item)
    for line in sec.splitlines():
        hm = PHRASE_HEAD_RE.match(line)
        if hm:
            _flush()
            cur = {"alias": (hm.group(1) or "").strip(), "intent": hm.group(2).strip(),
                   "id": int(hm.group(5)) if hm.group(5) else None, "sentences": []}
            continue
        if PHRASE_CALL_RE.match(line):
            continue                                   # 호출 예시 줄은 파생(이름+슬롯) — 색인 대상이 아니다
        lm = PHRASE_LINE_RE.match(line)
        if lm and cur is not None:
            cur["sentences"].append(_document_source(lm.group(1).strip()))
    _flush()
    return known, fresh


def _split_section(text: str) -> Tuple[str, str, str]:
    return tree_doc.split_section(text, SECTION)


def _split_runs(text: str) -> Tuple[str, str, str]:
    """`## 주행` 절을 (앞, 절, 뒤) 로. 없으면 갱신 기록 앞을 자리로 잡는다."""
    return tree_doc.split_section(text, RUNS)


def runs_of(path: str) -> int:
    """문서의 주행 수(`### 날짜` 머리 계수)."""
    try:
        with open(path, encoding="utf-8") as f:
            _h, sec, _t = _split_runs(f.read())
    except OSError:
        return 0
    return len(RUN_HEAD_RE.findall(sec))


def _fmt_chars(n: int) -> str:
    """타이핑 자수 표기 — 1K 미만은 그대로, 그 위는 K 단위(머리 한 줄에 들어가는 폭)."""
    n = int(n or 0)
    if n < 1000:
        return f"{n}자"
    return f"{n / 1000:.1f}K자" if n < 10000 else f"{round(n / 1000)}K자"


def parse_run_heads(sec: str) -> List[Dict[str, Any]]:
    """`## 주행` 절의 머리들을 최신순 그대로 읽는다 — 비용 꼬리가 없는 옛 머리는 calls=None."""
    out: List[Dict[str, Any]] = []
    for line in (sec or "").splitlines():
        m = RUN_HEAD_FULL_RE.match(line)
        if not m:
            continue
        day, intent, n, mark, calls, failed, typed, k = m.groups()
        typed_chars = None
        if typed is not None:
            typed_chars = int(round(float(typed) * (1000 if k else 1)))
        out.append({"day": day, "intent": intent, "sentences": int(n), "ok": mark == "✓",
                    "calls": int(calls) if calls is not None else None,
                    "failed": int(failed) if failed is not None else None,
                    "typed_chars": typed_chars})
    return out


def run_cost_line(sec: str) -> str:
    """이름 먼저 회상의 주행 줄에 붙는 **최근 주행 비용 한 줄** — 예
    `최근: 호출 23·실패 7·타이핑 18K자 / 최소 호출: 9(2026-08-28)`. 비용 머리가 하나도 없으면 빈 문자열."""
    heads = [h for h in parse_run_heads(sec) if h["calls"] is not None]
    if not heads:
        return ""
    last = heads[0]
    best = min(heads, key=lambda h: (h["calls"], h["day"]))
    return (f"최근: 호출 {last['calls']}·실패 {last['failed']}·타이핑 {_fmt_chars(last['typed_chars'])}"
            f" / 최소 호출: {best['calls']}({best['day']})")


def _clean_missed(missed: Optional[Dict[str, Any]]) -> Dict[str, List[str]]:
    """증류의 되풀이 검토 답을 머리 뒤 한 줄로 실을 수 있게 거른다 — 이름(한글·영문·숫자·_)과
    문장 번호 범위(`3-7`·`4`)만. 그 밖(경로·질의어 따위 개인 명사)은 버린다."""
    out = {"retyped": [], "mergeable": []}
    if not isinstance(missed, dict):
        return out
    for x in (missed.get("retyped") or []):
        s = str(x).strip()
        if re.fullmatch(r"[\w가-힣]{1,30}", s) and s not in out["retyped"]:
            out["retyped"].append(s)
    for x in (missed.get("mergeable") or []):
        s = str(x).strip().replace("~", "-").replace("–", "-").replace(" ", "")
        if re.fullmatch(r"\d{1,3}(-\d{1,3})?", s) and s not in out["mergeable"]:
            out["mergeable"].append(s)
    return out


def note_run(topic: str, intent: str, sentences: List[str], ok: bool = True,
             when: Optional[str] = None, db_path: Optional[str] = None,
             calls: Optional[int] = None, failed: Optional[int] = None, typed_chars: Optional[int] = None,
             missed: Optional[Dict[str, Any]] = None, turn_cost=None, candidate_key=None) -> Dict[str, Any]:
    """주행 하나(성공한 문장 묶음)를 가지 문서의 `## 주행` 절에 적는다 (2026-09-04, 사용자 판정).

    왜: 증류는 에피소드당 대표 문장 하나를 코퍼스에 넣는데, 가장 값진 주행(보고서 40문장·앱 개발
    31문장)은 한 문장으로 대표되지 않아 '재사용 패턴 없음'으로 끝났다 — 학습 0건. 그리고 그
    코퍼스는 top-1 로 거의 쓰이지 않고(08-28~ 귀속 5회, 증류 출신 0), 에이전트가 실제로 읽는 것은
    지도→가지 문서(recall{store:"실행"})다. 그러니 주행의 문장들을 그 자리에 실행 순서대로 남긴다.
    얼린 워크플로가 아니라 용례다 — 다음 주행이 읽고 고쳐 쓴다.
    상한은 정직하게: 주행 RUNS_MAX 건(오래된 것부터 삭제)·주행당 RUNS_MAX_SENTENCES 문장·문장
    RUNS_MAX_LEN 자, 넘치면 절단을 표기한다.
    비용(2026-09-05, 사용자 판정 "적합도가 보여야 육종이 된다"): calls(execute_ibl 호출 수)·failed(실패
    호출)·typed_chars(타이핑 자수)가 오면 머리 꼬리에 `· 호출 k · 실패 m · 타이핑 NK자` 로 적고,
    missed({retyped:[이름…], mergeable:["3-7"…]} — 증류의 되풀이 검토)가 비어 있지 않으면 머리 바로 뒤에
    `놓침: 이름 재타이핑 … · 묶을 수 있던 문장 3-7` 한 줄을 남긴다. 저장 건수가 아니라 다음 주행이
    읽는 자리에 남기는 것이 목적 — 줄이는 판단은 모델이 한다.
    """
    topic = norm_topic(topic)
    sentences = [s for s in (sentences or []) if isinstance(s, str) and s.strip()]
    if not topic or not sentences:
        return {"success": False, "error": "topic 과 문장이 필요합니다"}
    path = doc_path(topic)
    if not os.path.exists(path):
        refresh_topic(topic, db_path)
    text = open(path, encoding="utf-8").read()
    marker = f"<!-- distill:{candidate_key} -->" if candidate_key else ""
    if marker and marker in text:
        return {"success": True, "same": True}
    head, sec, tail = _split_runs(text)
    day = (when or datetime.now().strftime("%Y-%m-%d"))[:10]
    shown = sentences[:RUNS_MAX_SENTENCES]
    head_line = f"### {day} · {_one_line(intent)[:120].replace(' · ', ' ')} · 문장 {len(sentences)} · {'✓' if ok else '✗'}"
    if calls is not None:
        head_line += f" · 호출 {int(calls)} · 실패 {int(failed or 0)} · 타이핑 {_fmt_chars(typed_chars or 0)}"
    lines = [head_line + (" " + marker if marker else "")]
    if turn_cost:
        lines.append("전체 비용(위 머리는 IBL만): " + json.dumps(turn_cost, ensure_ascii=False))
    m_ = _clean_missed(missed)
    if m_["retyped"] or m_["mergeable"]:
        parts = []
        if m_["retyped"]:
            parts.append("이름 재타이핑 " + ", ".join(m_["retyped"]))
        if m_["mergeable"]:
            parts.append("묶을 수 있던 문장 " + ", ".join(m_["mergeable"]))
        lines.append(RUN_MISSED_PREFIX + " · ".join(parts))
    for i, s in enumerate(shown, 1):
        one = _one_line(s).replace("`", "'")
        if len(one) > RUNS_MAX_LEN:
            one = one[:RUNS_MAX_LEN] + f" …[+{len(one) - RUNS_MAX_LEN}자 절단]"
        lines.append(f"{i}. `{one}`")
    if len(sentences) > len(shown):
        lines.append(f"- …[{len(sentences) - len(shown)}문장 더 — 상한 {RUNS_MAX_SENTENCES}]")
    entry = "\n".join(lines) + "\n"
    # 기존 절의 주행 블록들(### 머리 기준) — 최신이 위, 오래된 것부터 잘라낸다
    body = sec.split("\n", 1)[1] if sec else ""
    body = "\n".join(l for l in body.splitlines() if not l.startswith("<!--")).strip("\n")
    blocks = [b for b in re.split(r"(?m)^(?=### )", body) if b.strip()]
    blocks = [entry] + blocks
    dropped = max(0, len(blocks) - RUNS_MAX)
    blocks = blocks[:RUNS_MAX]
    new_sec = RUNS + "\n" + RUNS_NOTE + "\n" + "\n".join(b.rstrip("\n") for b in blocks) + "\n"
    from pathlib import Path
    temp = Path(path).with_suffix(".distill.tmp")
    temp.write_text(tree_doc.replace_section(text, RUNS, new_sec), encoding="utf-8")
    temp.replace(path)
    _stamp(topic, path)
    return {"success": True, "topic": topic, "doc": path, "sentences": len(shown),
            "truncated": len(sentences) > len(shown), "dropped_runs": dropped}


def _replace_section(text: str, section: str) -> str:
    return tree_doc.replace_section(text, SECTION, section)


def _marker(topic: str) -> str:
    return tree_doc.marker_line("hippo-topic", topic=norm_topic(topic))


gist_of = tree_doc.gist_of


def guide_of(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            m = GUIDE_RE.search(f.read(3000))
        return (m.group(1).strip() if m else "").strip("`")
    except OSError:
        return ""


def _stamp_path(topic: str) -> str:
    return os.path.join(topic_dir(topic), ".rendered")


def _stamp(topic: str, path: str) -> None:
    try:
        with open(_stamp_path(topic), "w") as f:
            f.write(tree_doc.stamp_value(path))
    except OSError:
        pass


PROPOSALS_NAME = "_topic_proposals.json"      # 트리 폴더 안(gitignore) — 새 하위 가지 제안의 횟수 원장
TOPIC_BIRTH_MIN = 2                             # 같은 하위 가지 제안이 이만큼 되풀이돼야 태어난다


def settle_topic(proposed: str, db_path: Optional[str] = None) -> Tuple[str, str]:
    """증류가 적어 낸 topic 을 실제로 기록할 가지로 정한다 — (가지, 안내문).

    반성 프롬프트는 "한두 건짜리 가지는 만들지 마라" 고 말하지만 경량 반성기는 한 주행에도 새 하위 가지를
    낳는다(2026-09-05 ep2836: '개발/설정 값 올리기' 1건짜리 출생). 산문 규칙은 관문이 아니다 — 여기서
    데이터로 집행한다: **새 하위 가지(깊이 2+)는 같은 제안이 TOPIC_BIRTH_MIN 번 되풀이돼야 태어나고**,
    그 전까지는 가장 가까운 기존 조상 가지에 기록한다(빈도가 증명하고 나서 칸이 생기는 결정화 사다리와 같은 규칙).
    기존 가지·새 최상위 가지(조상이 없는 새 주제)는 그대로 통과한다.
    """
    t = norm_topic(proposed)
    if not t:
        return "", ""
    existing = set(all_topics(db_path))
    if t in existing or "/" not in t:
        return t, ""
    ancestor = parent_of(t)
    while ancestor and ancestor not in existing:
        ancestor = parent_of(ancestor)
    if not ancestor:
        return t, ""                                   # 조상이 하나도 없는 새 주제 — 새 최상위 가지와 같다
    path = os.path.join(doc_dir(), PROPOSALS_NAME)
    try:
        ledger = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    except (OSError, ValueError):
        ledger = {}
    n = int(ledger.get(t, 0)) + 1
    if n >= TOPIC_BIRTH_MIN:
        ledger.pop(t, None)
        _save_json(path, ledger)
        return t, f"새 가지 '{t}' 출생(같은 제안 {n}회)"
    ledger[t] = n
    _save_json(path, ledger)
    return ancestor, (f"새 하위 가지 제안 '{t}' 은 {n}회째 — 되풀이가 증명될 때까지({TOPIC_BIRTH_MIN}회) "
                      f"조상 가지 '{ancestor}' 에 기록")


def _save_json(path: str, obj) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def refresh_topic(topic: str, db_path: Optional[str] = None, guide: str = "") -> str:
    """DB → 문서(`## 용례` 절만 다시 그린다; 요약·guide·산문·갱신 기록 보존). 없으면 껍데기 생성."""
    topic = norm_topic(topic)
    path = doc_path(topic)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        text = tree_doc.ensure_marker(open(path, encoding="utf-8").read(), _marker(topic), MARKER_RE, head_chars=1500)
    else:
        guide = guide or seed_guides(topic)      # 껍데기의 guide: 줄은 씨앗(guide_db topic)으로
        text = tree_doc.skeleton(_marker(topic), f"실행기억 — {topic or '(뿌리 — 아직 가지가 없는 용례)'}", GIST_PLACEHOLDER,
                                 extra=[f"guide: {guide}" if guide else ""])
    text = _replace_section(text, render_section(rows_of(topic, db_path, kind="word")))
    phrases = rows_of(topic, db_path, kind="phrase")
    if phrases or tree_doc.split_section(text, PHRASES)[1]:     # 절이 이미 있으면 비어도 다시 그린다
        text = _replace_phrases(text, render_phrases(phrases))
    from distill_receipts import atomic_text
    atomic_text(path, text)
    _stamp(topic, path)
    return path


def refresh_all(db_path: Optional[str] = None) -> List[str]:
    return [refresh_topic(t, db_path) for t in all_topics(db_path)]


# ─────────────────────────── 문서 → 색인 (사람이 고친 줄) ───────────────────────────

def _document_source(text):
    if text.startswith('"'):
        try:
            source = json.loads(text)
            if isinstance(source, str):
                return source
        except ValueError:
            pass
    return text


def parse_section(text: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    _h, sec, _t = _split_section(text)
    known, fresh = [], []
    for line in sec.splitlines():
        if not line.startswith("- "):
            continue
        m = LINE_RE.match(line)
        if m:
            known.append({"intent": m.group(1).strip(), "ibl_code": _document_source(m.group(2).strip()), "id": int(m.group(3))})
            continue
        m = NEW_LINE_RE.match(line)
        if m and m.group(1).strip() and m.group(2).strip():
            fresh.append({"intent": m.group(1).strip(), "ibl_code": _document_source(m.group(2).strip())})
    return known, fresh


def _index(db_path: Optional[str], example_id: int, intent: str, code: str) -> None:
    """실 DB 일 때만 임베딩 색인(시험 DB 는 벡터 없음)."""
    if db_path and os.path.abspath(db_path) != os.path.abspath(_default_db_path()):
        return
    try:
        from ibl_usage_db import IBLUsageDB
        IBLUsageDB()._index_single(example_id, intent, code)
    except Exception as e:
        print(f"[hippo_tree] 색인 실패(무시): {e}")


def sync_topic(topic: str, db_path: Optional[str] = None) -> Dict[str, Any]:
    """문서가 마지막 렌더보다 새로우면 절을 읽어 색인에 반영: 고침=UPDATE · 지움=DELETE · 새 줄=INSERT(구문 관문)."""
    from distill_receipts import projection_pending
    if projection_pending(db_path or _default_db_path()):
        return {"synced": False, "success": False, "reason": "pending_distill_projection"}

    topic = norm_topic(topic)
    path = doc_path(topic)
    if not os.path.exists(path):
        return {"synced": False, "reason": "no_doc"}
    try:
        stamp = open(_stamp_path(topic)).read() or 0
    except OSError:
        stamp = 0
    if not tree_doc.is_stale(path, stamp):
        return {"synced": False, "reason": "fresh"}
    _source_mtime = os.stat(path).st_mtime_ns
    text = open(path, encoding="utf-8").read()
    known, fresh = parse_section(text)
    pk, pf = parse_phrases(text)
    known += pk
    fresh += [dict(f, category=PHRASE_CATEGORY) for f in pf]
    existing = {r["id"]: r for r in rows_of(topic, db_path)}
    updated = deleted = inserted = 0
    rejected: List[str] = []
    definition_rejected = False
    from ibl_usage_db import _syntax_reason
    from ibl_edition import pin_source
    indexing = []
    gone = []
    conn = sqlite3.connect(db_path or _default_db_path(), timeout=10)
    try:
        conn.execute("BEGIN IMMEDIATE")
        from distill_receipts import pending_connection
        if pending_connection(conn) or os.stat(path).st_mtime_ns != _source_mtime:
            return {"synced": False, "success": False, "reason": "distill_projection_or_document_changed"}
        now = datetime.now().isoformat()
        # 세 갈래 계획은 기질(tree_doc.plan_sync), 실행(SQL·구문 관문·색인)은 여기 — 색인에 없는 id 는 새 줄로 온다.
        def _changed(k, r):
            _alias_changed = ("alias" in k) and (k.get("alias") or "") != (r.get("alias") or "")
            return k["intent"] != r["intent"] or k["ibl_code"] != r["ibl_code"] or _alias_changed
        plan = tree_doc.plan_sync(known, fresh, list(existing.values()), key=lambda r: r["id"], changed=_changed)
        for k, r in plan["update"]:
            if r.get('alias') or k.get('alias'):
                if k['ibl_code'] != r['ibl_code'] or (k.get('alias') or r.get('alias')) != r.get('alias'):
                    definition_rejected = True
                    rejected.append(f"#{k['id']}: 관용구 본문은 공통 관용구 개정으로 수정하세요. 문서 변경은 후보로 보존합니다.")
                    continue
            why = _syntax_reason(k["ibl_code"])
            if why:
                rejected.append(f"#{k['id']}: {why}")
                continue
            if r.get('alias'):
                conn.execute('UPDATE ibl_examples SET intent=?, updated_at=? WHERE id=?',
                             (k['intent'], now, k['id']))
            else:
                conn.execute("UPDATE ibl_examples SET intent=?, ibl_code=?, alias=?, updated_at=? WHERE id=?",
                             (k["intent"], k["ibl_code"], (k.get("alias") if "alias" in k else r.get("alias")) or "", now, k["id"]))
            updated += 1
            indexing.append((k["id"], k["intent"], k["ibl_code"]))
        gone = [r["id"] for r in plan["delete"]]
        if gone:
            ph = ",".join("?" * len(gone))
            conn.execute(f"DELETE FROM ibl_examples WHERE id IN ({ph})", gone)
            deleted += len(gone)
        for f in plan["insert"]:
            if f.get('alias') or f.get('category') == PHRASE_CATEGORY:
                definition_rejected = True
                rejected.append('관용구 정의는 공통 등록으로 추가하세요. 문서의 후보 원문은 보존합니다.')
                continue
            try:
                f["ibl_code"] = pin_source(f["ibl_code"])
            except ValueError as exc:
                rejected.append(str(exc))
                continue
            why = _syntax_reason(f["ibl_code"])
            if why:
                rejected.append(f"{f['ibl_code'][:40]}: {why}")
                continue
            nodes = ",".join(sorted(set(re.findall(r"\[([a-z_-]+):", f["ibl_code"]))))
            cat = "pipeline" if (">>" in f["ibl_code"] or "&" in f["ibl_code"]) else "single"
            cur = conn.execute(
                "INSERT INTO ibl_examples (intent, ibl_code, nodes, category, difficulty, source, tags, created_at, updated_at, topic, alias, executable) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,1)",
                (f["intent"], f["ibl_code"], nodes, cat, 1, "manual", "doc", now, now, topic, f.get("alias") or ""))
            inserted += 1
            indexing.append((cur.lastrowid, f["intent"], f["ibl_code"]))
        conn.commit()
    finally:
        conn.close()
    for ident, intent, source in indexing:
        _index(db_path, ident, intent, source)
    if gone:
        try:
            import sqlite_vec
            with sqlite3.connect(db_path or _default_db_path(), timeout=10) as vconn:
                vconn.enable_load_extension(True)
                sqlite_vec.load(vconn)
                vconn.enable_load_extension(False)
                vconn.execute(f"DELETE FROM ibl_examples_vec WHERE rowid IN ({','.join('?' for _ in gone)})", gone)
        except sqlite3.OperationalError:
            pass
    if not definition_rejected:
        refresh_topic(topic, db_path)
    out = {"synced": True, "updated": updated, "deleted": deleted, "inserted": inserted}
    if rejected:
        out["rejected"] = rejected
    return out


def sync_all(db_path: Optional[str] = None) -> Dict[str, int]:
    n = 0
    for t in all_topics(db_path):
        if sync_topic(t, db_path).get("synced"):
            n += 1
    return {"synced_docs": n}


# ─────────────────────────── 지도 · 회상 · 이동 ───────────────────────────

def map_lines(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    counts = topic_counts(db_path)
    pcounts = phrase_counts(db_path)
    out = []
    links = guide_links()
    topics = set(all_topics(db_path)) | set(links)
    for t in sorted(topics, key=lambda s: (s.count("/"), s)):
        p = doc_path(t)
        ex = os.path.exists(p)
        out.append({"topic": t, "count": counts.get(t, 0), "phrases": pcounts.get(t, 0), "runs": runs_of(p) if ex else 0,
                    "gist": gist_of(p) if ex else "",
                    "guide": links.get(t, {}).get("guide", ""), "doc": p if ex else None})
    return out


def map_text(db_path: Optional[str] = None) -> str:
    """항상 올리는 목차 — `- 주제 (n · 관용구 k · 주행 m) — 요약 · guide: x.md`. 뿌리(미배치)는 건수만."""
    lines = []
    for row in map_lines(db_path):
        if row["topic"] == "":
            if row["count"]:
                lines.append(f"- (뿌리 — 아직 가지가 없는 용례) ({row['count']})")
            continue
        s = (f"- {row['topic']} ({row['count']}" + (f" · 관용구 {row['phrases']}" if row.get("phrases") else "")
             + (f" · 주행 {row['runs']}" if row.get("runs") else "") + ")")
        if row["gist"]:
            s += f" — {row['gist']}"
        if row["guide"]:
            s += f" · guide: {row['guide']}"
        lines.append(s)
    return "\n".join(lines)


def guide_map_text() -> str:
    """매 턴 올리는 **가이드 목차** — `- 가지: a.md, b.md`. 가이드가 달린 가지만, 용례 수·요약 없이.

    2026-09-17 사용자 판정: 실행기억 지도의 상시 주입을 그만둔다 — 용례는 해마가 자동 연상하고 문법은
    프롬프트에 있으므로 가지를 찾아 열 입구를 매 턴 실을 이유가 없다. 다만 그 지도는 가이드의 유일한
    목차였고(의식이 12일간 194회 고름), 회상 용례의 가지(38%)나 임베딩 검색(Top-5 52%)으로는
    대체되지 않았다(실측). 그래서 목차만 남긴다. 전체 지도는 map_text() — 증류기와 recall(node 생략)이 쓴다.
    """
    links = guide_links()
    return "\n".join(f"- {t}: {links[t]['guide']}" for t in sorted(links, key=lambda s: (s.count("/"), s)))


EXPAND_HINT = ("본문은 요청할 때만 — expand:\"이름\"(현재 함수 정의, node 생략 가능) · "
               "expand:\"#id\"(용례 한 건, node 생략 가능) · expand:\"주행\"(node 필수) · "
               "expand:\"all\"(node 문서 전문). 그대로 쓰려면 [fn:이름]{슬롯: 값} 한 줄로 부른다.")


def _runs_count(text: str) -> int:
    """`## 주행` 절의 주행 수 = `### ` 머리 수(주석 블록은 세지 않는다)."""
    sec = _split_runs(text or "")[1]
    return len(re.findall(r"(?m)^### ", sec))


def render_names_first(topic: str, words: List[Dict[str, Any]], phrases: List[Dict[str, Any]],
                       text: str, expand: Optional[str] = None) -> str:
    """recall 이 모델에게 주는 본문 — **이름 먼저**(2026-09-05, 사용자 판정 "모델이 스스로 부르게").

    왜: 옛 recall 은 가지 문서 전문(24줄 프로그램·주행 문장 묶음)을 돌려줬고, 모델은 보이는 것을
    베껴 매 호 13~40K자를 다시 타이핑했다(`[fn:]` 호출 0). 본문이 안 보이면 베낄 것이 없어 부른다.
      · 이름 있는 관용구 → 서명(호출 한 줄)·문장 수·성공/실패·마지막 날짜
      · 한 문장 용례 → 그대로(낱말 사용)
      · 여러 문장 무명 용례 → 문장 수만(이름이 붙기 전까지 expand:"#id")
      · 주행 절 → 건수만(expand:"주행")
    expand 는 그 하나만 연다. 문서 파일 자체(정본·사람이 읽는 원장)는 그대로다."""
    exp = (expand or "").strip()
    if exp in ("all", "전문"):
        return text
    if exp == "주행":
        sec = _split_runs(text or "")[1]
        return sec if sec.strip() else "## 주행\n(아직 없음)\n"
    if exp.startswith("#"):
        try:
            rid = int(exp[1:])
        except ValueError:
            rid = -1
        for r in list(words) + list(phrases):
            if int(r.get("id") or -1) == rid:
                return render_phrase(r) if r.get("alias") or r.get("category") == PHRASE_CATEGORY else render_line(r)
        return f"(#{exp[1:]} 용례가 이 가지에 없습니다)"
    if exp:
        for r in list(phrases) + list(words):
            if (r.get("alias") or "").strip() == exp:
                return phrase_expand_card(r)
        names = [p["alias"] for p in list(phrases) + list(words) if (p.get("alias") or "").strip()]
        return f"(이름 '{exp}' 의 함수가 이 가지에 없습니다 — 부를 수 있는 이름: {', '.join(names) or '없음'})"

    lines = [f"# 실행기억 — {topic}"]
    g = gist_of(doc_path(topic)) if topic else ""
    if g:
        lines.append(f"> {g}")
    lines.append("")
    lines.append("## 부를 수 있는 함수 — 그대로 쓰려면 `[fn:이름]{슬롯: 값}` 한 줄(정의 없이 이름만으로 돈다). "
                 "이번 일에 안 맞는 문장이 있을 때만 expand:\"이름\" 으로 정의를 열어 `[def:]` 로 고친다.")
    named = [p for p in phrases if (p.get("alias") or "").strip()] + \
            [w for w in words if (w.get("alias") or "").strip()]        # 자동 작명된 다문장 프로그램도 부른다(처방 2)
    named.sort(key=lambda r: -(int(r.get("success_count") or 0) + int(r.get("fail_count") or 0)))
    for p in named:
        s, f = int(p.get("success_count") or 0), int(p.get("fail_count") or 0)
        code = p.get("ibl_code") or ""
        meta = [f"문장 {len(split_sentences(code))}"]
        meta.append(f"✓{s}/✗{f}" if (s or f) else "실행 0")     # 돈 적 없는 정의는 그렇다고 말한다(2026-09-07)
        if int(p.get("bypass_count") or 0):
            meta.append(f"거부 {int(p['bypass_count'])}회")       # 부르지 않고 손으로 친 실행의 수(2026-09-07)
        meta.append("마지막 " + (p.get("updated_at") or p.get("created_at") or "")[:10])
        if p.get('topic') and p['topic'] != topic:
            meta.append('상위 가지 ' + p['topic'])
        lines.append(f"- {p['alias']} — {_one_line(p.get('intent'))} · {' · '.join(meta)} ‹#{p['id']}›")
        lines.append(f"  {phrase_call_line(p['alias'], code, (p.get('returns') or '').strip(), p.get('signature'))}")
    if not named:
        lines.append("- (이 범위에 이름 붙은 함수가 없다. 자동 작명은 중단됐으며 검증 후 수동 등록한다.)")
    lines.append("")
    lines.append("## 용례 — 원문은 expand:\"#id\" 로 판본과 함께 확인한다. 구형 원문은 현재 작성 정답이 아니다")
    for r in words:
        if (r.get("alias") or "").strip():
            continue                                    # 위 '부를 수 있는 함수' 절에 이미 실렸다
        n = sentence_count(r.get("ibl_code") or "")
        from corpus_policy import exclusion_reason
        if not exclusion_reason(r) and not reference_needs_expansion(r.get("ibl_code") or ""):
            lines.append(render_line(r))
        else:
            s, f = int(r.get("success_count") or 0), int(r.get("fail_count") or 0)
            meta = [f"#{r['id']}"] + ([f"✓{s}/✗{f}"] if (s or f) else []) + [(r.get("created_at") or "")[:10]]
            lines.append(f"- {_one_line(r.get('intent'))} → (문장 {n}, 이름 없음 — expand:\"#{r['id']}\") ‹{' · '.join(meta)}›")
    for p in phrases:
        if not (p.get("alias") or "").strip():
            n = sentence_count(p.get("ibl_code") or "")
            lines.append(f"- (이름 없는 관용구) {_one_line(p.get('intent'))} · 문장 {n} — expand:\"#{p['id']}\" ‹#{p['id']}›")
    if not words and not phrases:
        lines.append("- (아직 없음)")
    lines.append("")
    # 주행은 건수 + 최근 비용 한 줄(호출·실패·타이핑, 최소 호출 주행의 날짜) — 본문은 expand 때만.
    # 비용이 보여야 다음 주행이 줄인다(2026-09-05); 무엇을 어떻게 줄일지는 모델의 몫.
    _cost = run_cost_line(_split_runs(text or "")[1])
    lines.append(f"## 주행 {_runs_count(text)}건" + (f" — {_cost}" if _cost else "") + " — expand:\"주행\" 로 문장을 연다")
    return "\n".join(lines) + "\n"


def v2_statements(code: str) -> List[str]:
    from common.expression_parser import parse
    return [code[n.start:n.end] for n in parse(code).data['statements']]


def sentence_count(code: str) -> int:
    from common.expression_parser import parse
    try:
        return len(parse(code).data['statements'])
    except Exception:
        return 0


def reference_needs_expansion(code: str) -> bool:
    """무명 여러 문장과 긴 본문은 원문을 명시적으로 열 때만 준다.

    1200자는 의미 판정이 아니라 자동 노출 상한이다. 한 문장의 write에도 보고서
    전체가 실릴 수 있다. 원장 내용·실행 가능성은 바꾸지 않는다.

    ★2026-09-26 수리: 판본만으로는 숨기지 않는다. 09-23 에 판본 2 를 통째로 숨기는 자리표(자격 정책 확정 전)가
    여기 들어왔고, 같은 날 corpus_policy.exclusion_reason 이 판본 1 을 구형(legacy_source)으로 제외했다. 둘을 OR 로
    묶는 반사 판정(`_top_for_execution`)·본문 노출이 저장 용례 3,721건 전부를 걸러 반사 후보가 0건이 됐다.
    역할을 가른다 — 자격은 exclusion_reason, 노출은 길이와 문장 수(판본을 아는 sentence_count).
    정본: docs/REFLEX_RULES_CONTRADICTION_REPAIR_2026_09_26.md
    """
    return len(code or "") > 1200 or sentence_count(code) != 1


def _hide_body(r: Dict[str, Any]) -> Dict[str, Any]:
    """JSON 봉투: 긴 본문·여러 문장·이름 있는 함수의 정의는 명시 expand로만 연다."""
    out = dict(r)
    out["edition"] = 2
    code = r.get("ibl_code") or ""
    n = sentence_count(code)
    alias = (r.get("alias") or "").strip()
    if alias:
        out["call"] = phrase_call_line(alias, code, (r.get('returns') or '').strip() if isinstance(r, dict) else "",
                                       r.get("signature") if isinstance(r, dict) else None)
        out["ibl_code"] = f"(문장 {n} — expand:\"{alias}\")"
    else:
        from corpus_policy import exclusion_reason
        reason = exclusion_reason(r)
        if reason:
            out['authoring_excluded'] = reason
        if reason or reference_needs_expansion(code):
            out["ibl_code"] = f"(문장 {n}, 이름 없음 — expand:\"#{r.get('id')}\")"
    return out


def _current_names(groups, db_path):
    """Resolve named examples through the current function catalog."""
    names = {r.get('alias') for group in groups for r in group if r.get('alias')}
    if not names:
        return groups
    conn = _conn(db_path)
    try:
        definitions = [dict(r) for r in conn.execute(
            "SELECT * FROM ibl_current_examples WHERE alias != '' ORDER BY updated_at DESC")]
    finally:
        conn.close()
    from ibl_usage_db import execution_success_rate
    selected = {}
    for row in definitions:
        row['success_rate'] = execution_success_rate(row.get('success_count', 0) or 0,
                                                    row.get('fail_count', 0) or 0)
        alias = row['alias']
        if alias not in selected:
            selected[alias] = row
    seen, out = set(), []
    for group in groups:
        rows = []
        for row in group:
            alias = row.get('alias')
            if not alias:
                rows.append(row)
            elif alias not in seen and alias in selected:
                rows.append(selected[alias])
                seen.add(alias)
        out.append(rows)
    return out


def recall_named(expand: str, db_path: Optional[str] = None, *, synchronize: bool = True) -> Dict[str, Any]:
    """명시 이름은 현재 함수 원장, #id는 역사 용례에서 직접 해소한다. 지도는 대체 결과가 아니다."""
    exp = expand.strip()
    if not exp or exp in ("all", "전문", "주행"):
        return {"success": False, "error": "가지 전체나 주행을 펼치려면 node를 지정하세요.", "expand": exp}
    if exp.startswith('#'):
        match = re.fullmatch(r'#(\d+)', exp)
        with _conn(db_path) as conn:
            row = conn.execute("SELECT COALESCE(topic,'') AS topic FROM ibl_examples WHERE id=?",
                               (int(match[1]),)).fetchone() if match else None
        if row is None:
            return {"success": False, "error": f"용례 {exp}를 찾을 수 없습니다.", "expand": exp}
        return recall(row['topic'], db_path, expand=exp, synchronize=synchronize)
    import function_store
    view = function_store.snapshot()
    try:
        with function_store.using(view):
            row = function_store.memory_reference(exp)
        if row is None:
            raise ValueError(f"현재 활성 함수 '{exp}'를 찾을 수 없습니다.")
        row = function_store.project_memory(row, view=view)
        if row.get('function_problem'):
            raise ValueError(row['function_problem'])
    except ValueError as exc:
        return {"success": False, "error": str(exc), "expand": exp}
    ref = row['function_ref']
    return {"success": True, "expand": exp, "text": phrase_expand_card(row),
            "function_ref": ref, "items": [_hide_body(row)], "count": 1, "expand_hint": EXPAND_HINT}


def recall(topic: str, db_path: Optional[str] = None, expand: Optional[str] = None,
           *, synchronize: bool = True) -> Dict[str, Any]:
    topic = norm_topic(topic)
    explicit_id = re.fullmatch(r'#(\d+)', (expand or '').strip())
    if explicit_id:
        with _conn(db_path) as conn:
            row = conn.execute("SELECT * FROM ibl_examples WHERE id=? AND COALESCE(topic,'')=?",
                               (int(explicit_id[1]), topic)).fetchone()
        if row is not None and not row['executable']:
            record = dict(row)
            return {'success': True, 'topic': topic, 'historical': True, 'executable': False,
                    'items': [record], 'count': 1, 'expand': expand,
                    'text': record['intent'] + '\n' + record['ibl_code']}
    if synchronize:
        sync_topic(topic, db_path)
    path = doc_path(topic)
    if not os.path.exists(path) and topic not in all_topics(db_path):
        return {"success": False, "topic": topic,
                "error": f"없는 가지: '{topic}' — 지도([self:memory]{{op:\"recall\", store:\"실행\"}} — node 생략)의 이름을 쓰거나 증류·move 로 가지를 만든다.",
                "topics": [m["topic"] for m in map_lines(db_path) if m["topic"]]}
    if synchronize and not os.path.exists(path):
        refresh_topic(topic, db_path)
    rows = rows_of(topic, db_path, kind="word")
    phrases = rows_of(topic, db_path, kind="phrase")
    # 가지를 좁혀 회상해도 상위의 공통 관용구는 보인다. 이름만 상속하며
    # 상위의 무명 용례·주행 본문은 끌어오지 않는다. 같은 이름은 가까운 정의가 우선.
    inherited = []
    seen = {r.get('alias') for r in rows + phrases if r.get('alias')}
    ancestor = parent_of(topic)
    while topic and ancestor is not None:
        for row in rows_of(ancestor, db_path):
            name = (row.get('alias') or '').strip()
            if name and name not in seen:
                inherited.append(row)
                seen.add(name)
        if not ancestor:
            break
        ancestor = parent_of(ancestor)
    counts = topic_counts(db_path)
    full = Path(path).read_text(encoding="utf-8") if os.path.exists(path) else ""
    exp = (expand or "").strip()
    if exp not in ("all", "전문", "주행") and not exp.startswith("#"):
        rows, phrases, inherited = _current_names([rows, phrases, inherited], db_path)
    # 한 정의를 요청했으면 이웃 용례 목록을 함께 싣지 않는다. 없는 선택도 명시 실패다.
    if exp and exp not in ("all", "전문", "주행"):
        def matches(row):
            return (str(row.get('id')) == exp[1:] if exp.startswith('#')
                    else (row.get('alias') or '').strip() == exp)
        rows, phrases, inherited = [[row for row in group if matches(row)]
                                    for group in (rows, phrases, inherited)]
        if not rows and not phrases and not inherited:
            error = f"'{exp}'의 정의·용례가 '{topic}' 가지에 없습니다. node를 생략하면 이름·ID로 직접 조회합니다."
            return {"success": False, "topic": topic, "expand": exp, "error": error, "text": error}
    elif exp == "주행":
        rows, phrases, inherited = [], [], []
    text = render_names_first(topic, rows, phrases + inherited, full, exp)
    opened = exp in ("all", "전문")
    visible = rows + phrases + inherited
    return {"success": True, "topic": topic, "doc": path,
            "guide": merge_guides(guide_of(path), seed_guides(topic))[0],
            "text": text, "expand": exp or None, "expand_hint": EXPAND_HINT,
            "items": visible if opened else [_hide_body(r) for r in visible], "count": len(visible),
            "example_count": len(rows),
            "phrases": phrases if opened else [_hide_body(r) for r in phrases], "phrase_count": len(phrases),
            "inherited_function_count": len(inherited),
            "children": [{"topic": c, "count": counts.get(c, 0), "gist": gist_of(doc_path(c))} for c in children_of(topic, db_path)],
            "parent": parent_of(topic)}


def move(example_id: int, topic: str, db_path: Optional[str] = None) -> Dict[str, Any]:
    ensure_column(db_path)
    topic = norm_topic(topic)
    conn = _conn(db_path)
    try:
        row = conn.execute("SELECT COALESCE(topic,'') AS topic FROM ibl_examples WHERE id=?", (example_id,)).fetchone()
        if not row:
            return {"success": False, "error": f"용례 {example_id} 없음"}
        old = norm_topic(row["topic"])
        conn.execute("UPDATE ibl_examples SET topic=? WHERE id=?", (topic, example_id))
        conn.commit()
    finally:
        conn.close()
    refresh_topic(old, db_path)
    refresh_topic(topic, db_path)
    return {"success": True, "id": example_id, "from": old, "to": topic}


# ─────────────────────────── 미배치 배치(AI 몫) ───────────────────────────

FILE_PROMPT = """아래는 실행기억(IBL 용례)의 주제 지도와, 아직 주제가 없는 용례들이다.
각 용례를 **가장 알맞은 주제 가지**에 넣어라. 규칙:
- 기존 가지를 우선한다. 정말 새 주제면 새 경로를 만들어도 된다(`상위/하위` 꼴, 최대 2단, 한국어 명사).
- 가지는 **무슨 일을 하는 문장인가**(작업 주제 — 부동산·보고서·일정… / 또는 어휘 부류 — 표 다루기·파일·웹 검색…)로 나눈다.
- 한두 건짜리 가지를 만들지 마라 — 여럿이 모일 주제만 새 가지, 아니면 가장 가까운 기존 가지.
- 판단 불가면 빈 문자열.

[주제 지도]
{map}

[배치할 용례]
{rows}

JSON 객체로만 응답: {{"<id>": "<가지 경로>", ...}}"""


def file_unfiled(ai_call: Callable[[str, str], Optional[str]], batch: int = 30,
                 db_path: Optional[str] = None, extra_map: str = "") -> Dict[str, Any]:
    import json
    rows = unfiled(db_path)
    filed, skipped, new_topics = 0, 0, set()
    known = set(all_topics(db_path))
    for i in range(0, len(rows), batch):
        chunk = rows[i:i + batch]
        m = map_text(db_path)
        if extra_map:
            m = (m + "\n" + extra_map).strip()
        listing = "\n".join(f"{r['id']}: {_one_line(r['intent'])[:120]} → {_one_line(r['ibl_code'])[:160]}" for r in chunk)
        resp = ai_call(FILE_PROMPT.format(map=m or "(아직 가지 없음)", rows=listing), "용례 배치기. JSON 객체로만 응답.")
        try:
            from runtime_utils import parse_first_json
            verdict = parse_first_json(resp or "") or {}
        except Exception:
            try:
                verdict = json.loads(resp or "{}")
            except Exception:
                verdict = {}
        if not isinstance(verdict, dict):
            verdict = {}
        conn = sqlite3.connect(db_path or _default_db_path(), timeout=10)
        try:
            for r in chunk:
                t = norm_topic(verdict.get(str(r["id"])) or verdict.get(r["id"]) or "")
                if not t:
                    skipped += 1
                    continue
                conn.execute("UPDATE ibl_examples SET topic=? WHERE id=?", (t, r["id"]))
                filed += 1
                if t not in known:
                    new_topics.add(t); known.add(t)
            conn.commit()
        finally:
            conn.close()
    refresh_all(db_path)
    return {"total": len(rows), "filed": filed, "skipped": skipped, "new_topics": sorted(new_topics)}
