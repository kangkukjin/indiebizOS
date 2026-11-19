"""
system_ai_memory.py - 시스템 AI 메모리 관리
IndieBiz OS Core

시스템 AI의 기억 시스템:
- 시스템 메모: system_ai_memo.txt
- 대화 이력: SQLite DB (system_ai_memory.db)
- 태스크 관리: tasks 테이블 (위임 체인 지원)
"""

import sqlite3
import json
import base64
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Any, Optional
from contextlib import contextmanager
from history_excerpt import history_excerpt, earlier_window, HISTORY_TEXT_CHARS, EARLIER_MAX_ROWS
import conversation_sessions as sessions

# 경로 설정
BACKEND_PATH = Path(__file__).parent.parent
import os as _os
from runtime_utils import get_base_path as _get_base_path
DATA_PATH = _get_base_path() / "data"
# 대화/메모리 DB 영속 위치: INDIEBIZ_USERDATA 가 있으면 거기(폰=filesDir/userdata, BaseBundle
# 재추출에 안 지워짐 — business.db 선례). 없으면 data/(맥 기본, 회귀 0). 대화는 동기화가 없어
# wipe=영구손실이라 폰에선 영속 위치 필수.
_USERDATA = (_os.environ.get("INDIEBIZ_USERDATA") or "").strip()
_RUNTIME_STATE = (_os.environ.get("INDIEBIZ_RUNTIME_STATE_DIR") or "").strip()
# 회귀/격리 실행은 모듈 import 시점의 초기화도 자기 런타임 저장소 안에서 한다.
_PERSIST_DIR = Path(_RUNTIME_STATE or _USERDATA) if (_RUNTIME_STATE or _USERDATA) else DATA_PATH
_PERSIST_DIR.mkdir(parents=True, exist_ok=True)
MEMORY_DB_PATH = _PERSIST_DIR / "system_ai_memory.db"

# ============ 하드캡 요약 체크포인트 훅 (의존 역전) ============
# cognition/history_checkpoint 가 부팅 시 등록 — datastore 는 cognition 을 모른다.
_ckpt_schedule = None   # fn(thread)
_ckpt_apply = None      # fn(thread, history) -> history


# 대화 삭제 훅 — 삭제의 의미가 미치는 상위층 재고(의식 framing 캐시 등)를 상위층이 등록한다
# (datastore 는 cognition 을 임포트할 수 없다). cognitive_consciousness.install() 이 호출.
_clear_hooks: list = []


def register_clear_hook(fn) -> None:
    if fn not in _clear_hooks:
        _clear_hooks.append(fn)


def register_checkpoint_hooks(schedule_fn, apply_fn) -> None:
    """history_checkpoint.install() 이 호출 (register_probe 선례)."""
    global _ckpt_schedule, _ckpt_apply
    _ckpt_schedule = schedule_fn
    _ckpt_apply = apply_fn
SYSTEM_MEMO_PATH = _PERSIST_DIR / "system_ai_memo.txt"


def _get_connection():
    """WAL 모드가 적용된 DB 연결 반환"""
    conn = sqlite3.connect(str(MEMORY_DB_PATH), timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def _get_exclusive_connection():
    """배타적 트랜잭션용 연결 (위임 카운터 업데이트 등 Race Condition 방지)"""
    conn = sqlite3.connect(str(MEMORY_DB_PATH), timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.row_factory = sqlite3.Row
    conn.isolation_level = None
    try:
        conn.execute("BEGIN EXCLUSIVE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_memory_db():
    """메모리 DB 초기화"""
    DATA_PATH.mkdir(parents=True, exist_ok=True)

    conn = _get_connection()
    cursor = conn.cursor()

    # 대화 이력 테이블
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            summary TEXT,
            importance INTEGER DEFAULT 0,
            source TEXT
        )
    """)

    # 기존 테이블 마이그레이션 (source 컬럼 추가)
    cursor.execute("PRAGMA table_info(conversations)")
    columns = [row[1] for row in cursor.fetchall()]
    if 'source' not in columns:
        cursor.execute("ALTER TABLE conversations ADD COLUMN source TEXT")
        print("[system_ai_memory] conversations.source 컬럼 추가됨")
    if 'images' not in columns:
        cursor.execute("ALTER TABLE conversations ADD COLUMN images TEXT")
        print("[system_ai_memory] conversations.images 컬럼 추가됨")

    # 중요 기억 테이블 (시스템 AI가 기억해야 할 것들)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            source TEXT
        )
    """)

    # 태스크 테이블 (시스템 AI 위임 체인 지원)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            requester TEXT,
            requester_channel TEXT,
            original_request TEXT,
            delegated_to TEXT,
            delegation_context TEXT,
            parent_task_id TEXT,
            run_id TEXT,
            parent_run_id TEXT,
            pending_delegations INTEGER DEFAULT 0,
            status TEXT DEFAULT 'pending',
            result TEXT,
            ws_client_id TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP
        )
    """)

    # 기존 tasks 행은 지우지 않고 연결 칸만 보탠다. 값이 빈 옛 행은 task_id 로 run_id 를
    # 결정적으로 재계산할 수 있어 마이그레이션 시 추정 UPDATE 를 하지 않는다.
    for _col in ("run_id", "parent_run_id"):
        try:
            cursor.execute(f"ALTER TABLE tasks ADD COLUMN {_col} TEXT")
        except sqlite3.OperationalError:
            pass

    sessions.ensure_schema(conn, "conversations")
    conn.commit()
    conn.close()


def _save_images_to_files(conversation_id: int, images: list) -> str:
    """이미지를 파일로 저장하고 상대 경로 JSON 반환"""
    images_dir = DATA_PATH / "system_ai_images"
    images_dir.mkdir(exist_ok=True)

    paths = []
    for idx, img in enumerate(images):
        b64_data = img.get("base64", "")
        if not b64_data:
            continue
        media_type = img.get("media_type", "image/png")
        ext = "jpg" if "jpeg" in media_type else "png"
        filename = f"conv_{conversation_id}_{idx}.{ext}"
        filepath = images_dir / filename
        filepath.write_bytes(base64.b64decode(b64_data))
        paths.append(f"system_ai_images/{filename}")

    return json.dumps(paths, ensure_ascii=False) if paths else None


def _load_images_from_files(images_json: str) -> list:
    """파일에서 이미지를 base64로 로드"""
    if not images_json:
        return None
    paths = json.loads(images_json)
    images = []
    for rel_path in paths:
        filepath = DATA_PATH / rel_path
        if filepath.exists():
            b64_data = base64.b64encode(filepath.read_bytes()).decode()
            ext = filepath.suffix.lower()
            media_type = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
            images.append({"base64": b64_data, "media_type": media_type})
    return images if images else None


def save_conversation(role: str, content: str, importance: int = 0, source: str = None, images: list = None) -> int:
    """대화 저장 (이미지 포함 가능)

    Args:
        role: 역할 ('user', 'assistant', 'agent')
        content: 대화 내용
        importance: 중요도 (0-10)
        source: 발신자 정보 (예: 'user@gui', '스토리텔러@홍보', 'system_ai')
        images: 이미지 데이터 [{"base64": "...", "media_type": "image/png"}]

    Returns:
        저장된 대화 ID
    """
    # 첫 성공 온보딩의 종료조건 — 시스템 AI 가 실제로 답한 사실은 여기 한 곳을 지난다
    # (HTTP·WS 양 경로 공통). 이미 기록돼 있으면 프로세스 플래그로 즉시 반환(비용 0).
    if role == "assistant" and content:
        try:
            import onboarding_state
            if not onboarding_state._marked_this_process:
                _cfg = {}
                try:
                    from model_resolver import SYSTEM_AI_CONFIG_PATH
                    if SYSTEM_AI_CONFIG_PATH.exists():
                        _cfg = json.loads(SYSTEM_AI_CONFIG_PATH.read_text(encoding="utf-8"))
                except Exception:
                    _cfg = {}
                onboarding_state.mark_first_reply(_cfg.get("provider"), _cfg.get("model"))
        except Exception:
            pass

    init_memory_db()

    conn = _get_connection()
    cursor = conn.cursor()

    owner = source if source in ("appmaker", "rehearsal") else "system_ai"
    sid = sessions.resolve(conn, MEMORY_DB_PATH, owner, "conversations")
    cursor.execute("""
        INSERT INTO conversations (timestamp, role, content, importance, source, session_id, request_turn_id)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (datetime.now().isoformat(), role, content, importance, source, sid, sessions.request_turn(sid)))
    sessions.touch(conn, sid, content if role == "user" else None)

    conversation_id = cursor.lastrowid

    # 이미지가 있으면 파일로 저장 후 경로 업데이트
    if images:
        images_json = _save_images_to_files(conversation_id, images)
        if images_json:
            cursor.execute(
                "UPDATE conversations SET images = ? WHERE id = ?",
                (images_json, conversation_id)
            )

    conn.commit()
    conn.close()

    # 하드캡 요약 체크포인트 갱신 예약 (턴 종료=assistant 저장 시점만, fail-soft).
    # 선판정(SQL만)이 먼저라 대부분 no-op — LLM 은 캡 밖에 새 턴이 쌓였을 때만.
    if role == "assistant" and _ckpt_schedule:
        try:
            _ckpt_schedule("appmaker" if source == "appmaker" else "system_ai")
        except Exception:
            pass  # 체크포인트는 부가 기능 — 저장 경로를 절대 실패시키지 않는다

    return conversation_id


def clear_conversations() -> Dict[str, int]:
    """대화 이력 삭제 — conversations + history_checkpoints 를 **한 트랜잭션**으로, 이어서
    대화 이미지 파일(`system_ai_images/`)까지.

    체크포인트는 창 밖으로 밀려난 대화의 재귀 요약이다. 원문만 지우고 요약을 남기면
    삭제한 대화가 다음 대화의 머리에 되살아난다(삭제 의미·사생활 경계 결함, 2026-09-02).
    이미지는 행이 아니라 파일(`_save_images_to_files`)이라 DELETE 가 못 미친다 — 전체 삭제
    뒤에는 그 폴더의 파일 전부가 주인 없는 잔존물이므로 폴더째 비운다(DB 커밋 뒤 — 파일이
    먼저 사라지면 실패한 커밋의 행이 빈 파일을 가리킨다). 지우지 못한 파일 수는 숨기지
    않고 `images_failed` 로 신고한다.
    삭제 경로는 이 함수 하나 — 표면(API)은 여기만 부른다. 반환=삭제 행수·파일 수.
    """
    conn = _get_connection()
    try:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        n_conv = cur.execute("DELETE FROM conversations").rowcount
        for table in ("history_checkpoint_versions", "conversation_events", "conversation_turns"):
            if cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                cur.execute(f"DELETE FROM {table}")
        n_ckpt = 0
        has_ckpt = cur.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_checkpoints'"
        ).fetchone()
        if has_ckpt:
            n_ckpt = cur.execute("DELETE FROM history_checkpoints").rowcount
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    # 상위층 재고 폐기(의식 framing 캐시 등) — 대화가 사라졌는데 그 대화에서 뜬 지도가 남으면
    # 다음 대화가 옛 지도를 재사용한다. 실패는 말하고 계속(파일 청산은 이어져야 한다).
    for hook in list(_clear_hooks):
        try:
            hook()
        except Exception as e:
            print(f"[system_ai_memory] 대화 삭제 훅 실패 (무시): {getattr(hook, '__name__', hook)}: {e}")

    n_img, n_img_failed = 0, 0
    images_dir = DATA_PATH / "system_ai_images"
    if images_dir.is_dir():
        for f in images_dir.iterdir():
            if not f.is_file():
                continue
            try:
                f.unlink()
                n_img += 1
            except OSError:
                n_img_failed += 1
    out = {"conversations": n_conv, "checkpoints": n_ckpt, "images": n_img}
    if n_img_failed:
        out["images_failed"] = n_img_failed
    return out


def get_conversation_image_paths(conversation_id: int) -> List[str]:
    """대화 한 건의 첨부 이미지 **절대 경로** 목록. 없으면 빈 목록.

    용도: 채팅 첨부 사진을 편집 핸들러([engines:image_gemini] input_image 등)에 넘기려면
    비전 blob 이 아니라 파일 경로가 필요하다 — save_conversation 이 떨군 파일의 경로를
    진실 소스(DB images 컬럼)에서 읽는다(파일명 규칙 중복 구현 방지)."""
    init_memory_db()
    conn = _get_connection()
    try:
        row = conn.execute(
            "SELECT images FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    finally:
        conn.close()
    if not row or not row[0]:
        return []
    try:
        rels = json.loads(row[0]) or []
    except (json.JSONDecodeError, TypeError):
        return []
    out = []
    for rel in rels:
        p = DATA_PATH / rel
        if p.exists():
            out.append(str(p.resolve()))
    return out


# 본 대화와 섞이지 않는 전용 스레드(source 컬럼 값). rehearsal = 훈련이 시스템 AI에 맡긴 리허설 턴.
SEPARATE_THREADS = ("appmaker", "rehearsal")


def _thread_clause(thread: str, lead: str) -> str:
    """thread 는 코드-제어 상수만(사용자 입력 아님) → 고정 절로 매핑."""
    if thread in SEPARATE_THREADS:
        return f"{lead} source = '{thread}'"
    return f"{lead} (source IS NULL OR source NOT IN ('appmaker', 'rehearsal'))"


def get_recent_conversations(limit: int = 10, thread: str = "system_ai") -> List[Dict[str, Any]]:
    """최근 대화 조회.

    thread='appmaker' 는 앱메이커 전용 스레드(source='appmaker')만, 그 외(기본 'system_ai')는
    앱메이커를 제외한 나머지 — 앱메이커/시스템 AI 대화 격리(같은 conversations 테이블·source 컬럼).
    """
    init_memory_db()

    conn = _get_connection()
    cursor = conn.cursor()

    # thread 는 코드-제어 상수만(사용자 입력 아님) → 고정 절로 매핑.
    src_clause = _thread_clause(thread, "WHERE")
    cursor.execute(f"""
        SELECT id, timestamp, role, content, summary, importance, images
        FROM conversations
        {src_clause}
        ORDER BY id DESC
        LIMIT ?
    """, (limit,))

    rows = cursor.fetchall()
    conn.close()

    conversations = []
    for row in reversed(rows):  # 시간순으로 정렬
        # images = 상대 경로 목록(예: system_ai_images/conv_12_0.jpg) — base64 가 아니라
        # 경로만 실어 가볍게. 표면은 GET /system-ai/image?path= 로 당겨 렌더한다.
        images = None
        if row[6]:
            try:
                images = json.loads(row[6]) or None
            except (json.JSONDecodeError, TypeError):
                images = None
        conversations.append({
            "id": row[0],
            "timestamp": row[1],
            "role": row[2],
            "content": row[3],
            "summary": row[4],
            "importance": row[5],
            "images": images
        })

    return conversations


def get_history_for_ai(limit: int = 7, thread: str = "system_ai") -> List[Dict[str, str]]:
    """시스템 AI용 대화 히스토리 (조회 + 역할 매핑 + Observation Masking 통합)

    thread='appmaker' 는 앱메이커 전용 스레드(source='appmaker')만, 그 외(기본)는 앱메이커
    제외 — 두 대화가 서로의 히스토리에 안 섞이게(격리). System AI 호출부는 기본값이라 무변경.

    모든 시스템 AI 통로(GUI WebSocket, HTTP, 외부 채널)가 이 함수 하나만 호출하면
    동일한 히스토리를 받습니다.

    처리 내용:
    1. user/assistant 대화만 조회 (delegation, agent_report 제외)
    2. role을 Claude API 호환 형식으로 매핑
    3. Observation Masking: 오래된 긴 대화는 축약
       최근 limit 개 발화가 창이고, 그 앞의 더 오래된 발화는 예산 안에서 짧은 원문 발췌로 잇는다
       (history_excerpt.earlier_window)
    4. 최근 턴의 이미지는 파일에서 로드하여 포함

    프론트엔드 히스토리 표시에는 get_recent_conversations()를 사용하세요.

    Returns:
        [{"role": "user"|"assistant", "content": "...", "images": [...]}] 형식의 리스트
    """
    RECENT_TURNS_RAW = 2    # 최근 2턴은 원본 유지
    MASK_THRESHOLD = HISTORY_TEXT_CHARS

    init_memory_db()

    conn = _get_connection()
    cursor = conn.cursor()

    # thread 는 코드-제어 상수만(사용자 입력 아님) → 고정 절로 매핑.
    src_clause = _thread_clause(thread, "AND")
    sid = sessions.resolve(conn, MEMORY_DB_PATH, thread, "conversations")
    conn.commit()
    cursor.execute(f"""
        SELECT id, timestamp, role, content, summary, importance, images, request_turn_id
        FROM conversations
        WHERE role IN ('user', 'assistant') AND session_id=?
        AND {__import__('turn_checkpoints').visible('conversations')}
        {src_clause}
        ORDER BY id DESC
        LIMIT ?
    """, (sid, limit + (EARLIER_MAX_ROWS if limit > 0 else 0)))

    fetched = cursor.fetchall()
    rows = fetched[:limit]
    # 창 앞의 더 오래된 발화를 예산 안에서 잇는다(history_excerpt.earlier_window).
    older = fetched[limit:]
    earlier_rows = earlier_window([(r[2], r[3]) for r in older])
    episodes = sessions.history_episodes(conn, sid, [r[7] for r in rows] + [older[i][7] for i, _, _ in earlier_rows])
    conn.close()

    def stamped(row, content):
        """user 메시지만 절대 시각 프리픽스 — 시간 접지 (conversation_db._time_prefix 와
        같은 규약: 절대 시각=캐시 안정, assistant 미부착=모방 방지)"""
        try:
            t = str(row[1]).replace("T", " ")[:16]
            return f"[{t}] {content}" if len(t) == 16 else content
        except Exception:
            return content

    history = []
    for index, role, text in reversed(earlier_rows):  # 오래된 것부터
        row = older[index]
        msg = {"role": role, "content": stamped(row, text) if role == "user" else text}
        if role == "user" and row[7] in episodes:
            msg = sessions.HistoryMessage(msg, episodes[row[7]])
        history.append(msg)

    for idx, row in enumerate(reversed(rows)):  # 시간순으로 정렬
        role = row[2]       # 이미 'user' 또는 'assistant'만 조회됨
        content = row[3]
        images_json = row[6]

        # 최근 2턴은 원본, 오래된 긴 본문은 결과 쪽을 더 넓게 남기는 원문 발췌
        if idx < len(rows) - RECENT_TURNS_RAW and len(content) > MASK_THRESHOLD:
            content = history_excerpt(content)

        if role == "user":
            content = stamped(row, content)

        msg = {"role": role, "content": content}

        # 최근 턴만 이미지 로드 (토큰 절약)
        if idx >= len(rows) - RECENT_TURNS_RAW and images_json:
            loaded_images = _load_images_from_files(images_json)
            if loaded_images:
                msg["images"] = loaded_images

        if role == "user" and row[7] in episodes:
            msg = sessions.HistoryMessage(msg, episodes[row[7]])
        history.append(msg)

    history = sessions.bounded_history(history)

    # 하드캡 요약 체크포인트를 머리에 주입 (history_checkpoint — 없으면 무변화, fail-soft)
    if _ckpt_apply:
        try:
            history = _ckpt_apply(thread, history)
        except Exception:
            pass

    return history


def get_important_conversations(min_importance: int = 1, limit: int = 20) -> List[Dict[str, Any]]:
    """중요 대화 조회"""
    init_memory_db()

    conn = _get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT id, timestamp, role, content, summary, importance
        FROM conversations
        WHERE importance >= ?
        ORDER BY importance DESC, id DESC
        LIMIT ?
    """, (min_importance, limit))

    rows = cursor.fetchall()
    conn.close()

    return [{
        "id": row[0],
        "timestamp": row[1],
        "role": row[2],
        "content": row[3],
        "summary": row[4],
        "importance": row[5]
    } for row in rows]


def save_memory(category: str, title: str, content: str, source: str = None) -> int:
    """기억 저장"""
    init_memory_db()

    conn = _get_connection()
    cursor = conn.cursor()

    now = datetime.now().isoformat()

    cursor.execute("""
        INSERT INTO memories (created_at, updated_at, category, title, content, source)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (now, now, category, title, content, source))

    memory_id = cursor.lastrowid
    conn.commit()
    conn.close()

    return memory_id


def get_memories(category: str = None, limit: int = 50) -> List[Dict[str, Any]]:
    """기억 조회"""
    init_memory_db()

    conn = _get_connection()
    cursor = conn.cursor()

    if category:
        cursor.execute("""
            SELECT id, created_at, updated_at, category, title, content, source
            FROM memories
            WHERE category = ?
            ORDER BY updated_at DESC
            LIMIT ?
        """, (category, limit))
    else:
        cursor.execute("""
            SELECT id, created_at, updated_at, category, title, content, source
            FROM memories
            ORDER BY updated_at DESC
            LIMIT ?
        """, (limit,))

    rows = cursor.fetchall()
    conn.close()

    return [{
        "id": row[0],
        "created_at": row[1],
        "updated_at": row[2],
        "category": row[3],
        "title": row[4],
        "content": row[5],
        "source": row[6]
    } for row in rows]


def load_system_memo() -> str:
    """시스템 메모 로드"""
    if SYSTEM_MEMO_PATH.exists():
        return SYSTEM_MEMO_PATH.read_text(encoding='utf-8').strip()
    return ""


# 하위 호환성을 위한 별칭
load_user_profile = load_system_memo


def get_memory_context(include_conversations: int = 5) -> str:
    """시스템 AI를 위한 메모리 컨텍스트 생성"""
    context_parts = []

    # 최근 대화 이력
    if include_conversations > 0:
        recent = get_recent_conversations(include_conversations)
        if recent:
            context_parts.append("# 최근 대화 이력")
            for conv in recent:
                role_name = "사용자" if conv["role"] == "user" else "시스템 AI"
                # 긴 내용은 요약
                content = conv["content"]
                if len(content) > 200:
                    content = content[:200] + "..."
                context_parts.append(f"- {role_name}: {content}")

    return "\n".join(context_parts) if context_parts else ""


# ============ 태스크 관리 (시스템 AI 위임 체인) ============

def create_task(task_id: str, requester: str, requester_channel: str,
                original_request: str, delegated_to: str = "system_ai",
                delegation_context: str = None, parent_task_id: str = None,
                ws_client_id: str = None) -> int:
    """
    새 작업 생성

    Args:
        task_id: 작업 ID (예: "task_sysai_abc123")
        requester: 원래 요청자 (예: "user@gui")
        requester_channel: 요청 채널 ("gui", "system_ai" 등)
        original_request: 원래 요청 내용
        delegated_to: 위임 대상 (기본: "system_ai")
        delegation_context: 위임 컨텍스트 JSON
        parent_task_id: 부모 task ID (계층적 위임 추적)
        ws_client_id: WebSocket 클라이언트 ID (GUI 응답용)

    Returns:
        생성된 task의 DB ID
    """
    init_memory_db()
    conn = _get_connection()
    cursor = conn.cursor()
    from episode_logger import trajectory_run_id
    cursor.execute("""
        INSERT INTO tasks (task_id, requester, requester_channel,
                           original_request, delegated_to,
                           delegation_context, parent_task_id, run_id,
                           parent_run_id, ws_client_id, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
    """, (task_id, requester, requester_channel, original_request,
          delegated_to, delegation_context, parent_task_id,
          trajectory_run_id(task_id),
          trajectory_run_id(parent_task_id) if parent_task_id else "",
          ws_client_id))
    conn.commit()
    result = cursor.lastrowid
    conn.close()
    try:
        from episode_logger import record_trajectory_event
        record_trajectory_event("task.created", {
            "child_task_id": task_id,
            "child_run_id": trajectory_run_id(task_id),
            "parent_task_id": parent_task_id or "",
            "delegated_to": delegated_to or "",
        })
    except Exception:
        pass
    return result


def get_task(task_id: str) -> Optional[Dict]:
    """작업 정보 조회"""
    init_memory_db()
    conn = _get_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM tasks WHERE task_id = ?', (task_id,))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    out = dict(row)
    from episode_logger import trajectory_run_id
    out["run_id"] = out.get("run_id") or trajectory_run_id(task_id)
    if out.get("parent_task_id"):
        out["parent_run_id"] = out.get("parent_run_id") or trajectory_run_id(
            out["parent_task_id"])
    return out


def complete_task(task_id: str, result: str = None) -> bool:
    """작업 완료 처리 — status 업데이트 + 도구 이력 저장.

    result 는 **전문**을 저장한다(2026-10-05). 그동안 500자로 잘라 저장해 작업 조회가
    요약밖에 돌려주지 못했고, 동기 위임·백그라운드 접수의 결과 회수가 전문으로 돌아갈
    길이 없었다. 표시용 발췌는 소비자가 자른다."""
    from task_worker_store import defer_completion
    if defer_completion(MEMORY_DB_PATH, task_id, result):
        return True
    from repair_continuation import task_state
    pending = task_state(task_id)
    if pending and pending != "completed":
        init_memory_db()
        with _get_exclusive_connection() as conn:
            cursor = conn.execute("UPDATE tasks SET status=?, result=?, completed_at=NULL WHERE task_id=?",
                                  (pending, result if result else None, task_id))
            return cursor.rowcount > 0
    import json as _json
    init_memory_db()

    # 도구 호출 이력 수집
    tool_history_json = None
    try:
        from thread_context import get_tool_calls
        calls = get_tool_calls()
        if calls:
            tool_history_json = _json.dumps(calls, ensure_ascii=False)
    except Exception:
        pass

    conn = _get_connection()
    cursor = conn.cursor()
    # tool_history 컬럼 마이그레이션
    try:
        cursor.execute("ALTER TABLE tasks ADD COLUMN tool_history TEXT")
    except Exception:
        pass
    cursor.execute("""
        UPDATE tasks SET status = 'completed', result = ?,
                         completed_at = CURRENT_TIMESTAMP, tool_history = ?
        WHERE task_id = ?
    """, (result if result else None, tool_history_json, task_id))
    conn.commit()
    updated = cursor.rowcount > 0
    conn.close()
    return updated


# delete_task는 complete_task의 별칭
delete_task = complete_task


def update_task_delegation(task_id: str, delegation_context: str,
                           increment_pending: bool = True) -> bool:
    """
    태스크의 위임 컨텍스트 업데이트 (Race Condition 방지)

    Args:
        task_id: 작업 ID
        delegation_context: 위임 컨텍스트 JSON
        increment_pending: pending_delegations 증가 여부
    """
    init_memory_db()
    with _get_exclusive_connection() as conn:
        cursor = conn.cursor()
        if increment_pending:
            cursor.execute("""
                UPDATE tasks
                SET delegation_context = ?,
                    pending_delegations = COALESCE(pending_delegations, 0) + 1
                WHERE task_id = ?
            """, (delegation_context, task_id))
        else:
            cursor.execute("""
                UPDATE tasks
                SET delegation_context = ?
                WHERE task_id = ?
            """, (delegation_context, task_id))
        return cursor.rowcount > 0


def decrement_pending_and_update_context(task_id: str,
                                          delegation_context: str = None,
                                          new_response: dict = None) -> int:
    """
    pending_delegations 감소 + 컨텍스트 업데이트를 원자적으로 수행

    Args:
        task_id: 작업 ID
        delegation_context: 업데이트할 위임 컨텍스트 JSON (하위 호환용)
        new_response: 새 응답 항목 dict (원자적 append용, delegation_context보다 우선)

    Returns:
        감소 후 남은 pending_delegations 값
    """
    import json as _json

    init_memory_db()
    with _get_exclusive_connection() as conn:
        cursor = conn.cursor()

        if new_response:
            # 원자적 read-modify-write: 트랜잭션 내에서 현재 컨텍스트를 읽고 response 추가
            cursor.execute('SELECT delegation_context FROM tasks WHERE task_id = ?', (task_id,))
            row = cursor.fetchone()
            if row and row[0]:
                try:
                    ctx = _json.loads(row[0])
                    if 'responses' not in ctx:
                        ctx['responses'] = []
                    ctx['responses'].append(new_response)
                    delegation_context = _json.dumps(ctx, ensure_ascii=False)
                except _json.JSONDecodeError:
                    pass  # fallback to provided delegation_context

        if delegation_context:
            cursor.execute("""
                UPDATE tasks
                SET delegation_context = ?,
                    pending_delegations = MAX(0, COALESCE(pending_delegations, 0) - 1)
                WHERE task_id = ?
            """, (delegation_context, task_id))
        else:
            cursor.execute("""
                UPDATE tasks
                SET pending_delegations = MAX(0, COALESCE(pending_delegations, 0) - 1)
                WHERE task_id = ?
            """, (task_id,))

        cursor.execute('SELECT pending_delegations FROM tasks WHERE task_id = ?', (task_id,))
        row = cursor.fetchone()
        return row[0] if row else 0


def record_child_response(task_id: str, new_response: dict) -> dict:
    """자식 응답을 부모 원장에 **child_task_id 별 한 번만** 반영한다 (2026-10-05).

    기존 decrement_pending_and_update_context 는 응답이 올 때마다 카운터를 빼고 목록에
    붙였다 — 같은 응답의 재전송·늦은 중복 통지가 부모를 두 번 완료시킬 수 있었다.
    반환: {"remaining": 남은 pending, "duplicate": 이미 반영된 자식인가,
           "mode": 접수 때 기록된 위임 mode(sync/async, 모르면 "async"),
           "total": 이 사이클의 위임 수}. duplicate 면 원장은 바뀌지 않는다."""
    import json as _json
    init_memory_db()
    child_id = (new_response or {}).get("child_task_id") or ""
    with _get_exclusive_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT delegation_context, pending_delegations FROM tasks WHERE task_id = ?', (task_id,))
        row = cursor.fetchone()
        if not row:
            return {"remaining": 0, "duplicate": False, "mode": "async", "total": 0, "found": False}
        try:
            ctx = _json.loads(row[0]) if row[0] else {}
        except _json.JSONDecodeError:
            ctx = {}
        if not isinstance(ctx, dict):
            ctx = {}
        responses = ctx.setdefault("responses", [])
        delegations = ctx.get("delegations") or []
        entry = next((d for d in delegations if isinstance(d, dict) and d.get("child_task_id") == child_id), None)
        mode = (entry or {}).get("mode") or "async"
        if child_id and any(isinstance(r, dict) and r.get("child_task_id") == child_id for r in responses):
            return {"remaining": row[1] or 0, "duplicate": True, "mode": mode,
                    "total": len(delegations), "found": True}
        responses.append({**new_response, 'delivery_pending': mode == 'async'}
                         if 'delivery_pending' in new_response else new_response)
        cursor.execute("""
            UPDATE tasks
            SET delegation_context = ?,
                pending_delegations = MAX(0, COALESCE(pending_delegations, 0) - 1)
            WHERE task_id = ?
        """, (_json.dumps(ctx, ensure_ascii=False), task_id))
        cursor.execute('SELECT pending_delegations FROM tasks WHERE task_id = ?', (task_id,))
        left = cursor.fetchone()
        from task_worker_store import settle_waiting
        settle_waiting(conn, task_id)
        return {"remaining": (left[0] if left else 0) or 0, "duplicate": False, "mode": mode,
                "total": len(delegations), "found": True}


def mark_child_collected(task_id: str, child_task_id: str) -> bool:
    """부모 턴이 자식의 종료를 직접 읽어 갔다(`[self:task]` status·wait) — 그 응답을 '회수됨'으로 적는다 (긴문장 29회차 L29-1).

    비동기 자식의 완료 보고는 부모 러너에도 통지된다. 부모가 같은 턴에서 이미 결과를 손에 넣었다면 그 통지는 할 일이 없다 —
    러너와 표면이 이 표식으로 가른다(awaited_child_reports). 응답이 아직 원장에 없으면 아무것도 적지 않는다."""
    import json as _json
    if not task_id or not child_task_id:
        return False
    init_memory_db()
    with _get_exclusive_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT delegation_context FROM tasks WHERE task_id = ?', (task_id,))
        row = cursor.fetchone()
        if not row or not row[0]:
            return False
        try:
            ctx = _json.loads(row[0])
        except _json.JSONDecodeError:
            return False
        changed = False
        for r in (ctx.get("responses") or []) if isinstance(ctx, dict) else []:
            if isinstance(r, dict) and r.get("child_task_id") == child_task_id and not r.get("collected"):
                r["collected"] = True
                changed = True
        if changed:
            cursor.execute("UPDATE tasks SET delegation_context = ? WHERE task_id = ?",
                           (_json.dumps(ctx, ensure_ascii=False), task_id))
        return changed


def awaited_child_reports(task_id: str) -> Optional[Dict]:
    """이 작업이 아직 받아야 할 자식 보고 — {"total", "pending", "uncollected", "status"}. 이 사이클에 위임이 없으면 None.

    pending = 아직 응답하지 않은 자식. uncollected = 응답은 원장에 왔으나 부모 턴이 읽어 가지 않은 비동기 자식
    (그 보고는 러너의 새 턴이 전달한다). 둘 다 0 이면 기다릴 보고가 없다 — 표면은 작업을 닫고, 러너는 닫힌 작업에
    뒤늦게 닿은 통지로 새 턴을 열지 않는다."""
    import json as _json
    task = get_task(task_id) if task_id else None
    if not task:
        return None
    try:
        ctx = _json.loads(task.get("delegation_context") or "{}")
    except (ValueError, TypeError):
        return None
    delegations = [d for d in (ctx.get("delegations") or []) if isinstance(d, dict)] if isinstance(ctx, dict) else []
    if not delegations:
        return None
    modes = {d.get("child_task_id"): d.get("mode") or "async" for d in delegations}
    uncollected = sum(1 for r in ctx.get("responses") or []
                      if isinstance(r, dict) and not r.get("collected")
                      and modes.get(r.get("child_task_id"), "async") != "sync")
    return {"total": len(delegations), "pending": task.get("pending_delegations") or 0,
            "uncollected": uncollected, "status": task.get("status") or "pending"}


def settle_sync_delegation(task_id: str, child_task_id: str):
    """동기 대기가 시간 초과로 끝날 때의 원자적 정산 (2026-10-05).

    같은 배타 트랜잭션 안에서: 자식 응답이 이미 원장에 있으면 그 응답을 돌려주고(대기자가
    그대로 결과로 쓴다 — 보고기는 mode=sync 를 보고 부모 러너에 통지하지 않았다), 없으면
    해당 위임 항목의 mode 를 async 로 바꿔 **이후** 도착하는 보고가 평소대로 부모 러너에
    전달되게 한다. 보고기의 판정(record_child_response)과 같은 잠금을 쓰므로 둘 사이에
    끼어드는 경우가 없다 — 응답이 두 번 쓰이거나 영영 사라지는 창이 닫힌다."""
    import json as _json
    init_memory_db()
    with _get_exclusive_connection() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT delegation_context FROM tasks WHERE task_id = ?', (task_id,))
        row = cursor.fetchone()
        if not row or not row[0]:
            return None
        try:
            ctx = _json.loads(row[0])
        except _json.JSONDecodeError:
            return None
        for r in ctx.get("responses") or []:
            if isinstance(r, dict) and r.get("child_task_id") == child_task_id:
                return r
        changed = False
        for d in ctx.get("delegations") or []:
            if isinstance(d, dict) and d.get("child_task_id") == child_task_id and d.get("mode") == "sync":
                d["mode"] = "async"
                changed = True
        if changed:
            cursor.execute("UPDATE tasks SET delegation_context = ? WHERE task_id = ?",
                           (_json.dumps(ctx, ensure_ascii=False), task_id))
        return None


def fail_task(task_id: str, error: str) -> bool:
    """작업을 실패로 닫는다 — 원인은 result 에 남겨 작업 조회에서 보이게 한다 (2026-10-05).

    백그라운드 접수의 예외가 서버 traceback 으로만 사라지던 경로를 없앤다. 이미 끝난
    (completed/failed/cancelled) 작업은 덮지 않는다."""
    init_memory_db()
    with _get_exclusive_connection() as conn:
        cursor = conn.execute("""
            UPDATE tasks SET status = 'failed', result = ?, completed_at = CURRENT_TIMESTAMP
            WHERE task_id = ? AND COALESCE(status, 'pending') NOT IN ('completed', 'failed', 'cancelled')
        """, (error or "", task_id))
        return cursor.rowcount > 0


def clear_delegation_context(task_id: str) -> bool:
    """위임 컨텍스트 완전 클리어 (태스크 완료 시 사용)"""
    init_memory_db()
    with _get_exclusive_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE tasks
            SET delegation_context = NULL,
                pending_delegations = 0
            WHERE task_id = ?
        """, (task_id,))
        print(f"[시스템 AI 메모리] 위임 컨텍스트 클리어: {task_id}")
        return cursor.rowcount > 0


def get_pending_tasks(delegated_to: str = None) -> List[Dict]:
    """대기 중인 작업 목록 조회"""
    init_memory_db()
    conn = _get_connection()
    cursor = conn.cursor()
    if delegated_to:
        cursor.execute("""
            SELECT * FROM tasks
            WHERE status = 'pending' AND delegated_to = ?
            ORDER BY created_at DESC
        """, (delegated_to,))
    else:
        cursor.execute("""
            SELECT * FROM tasks WHERE status = 'pending'
            ORDER BY created_at DESC
        """)
    result = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return result


# 모듈 로드 시 DB 초기화
init_memory_db()
