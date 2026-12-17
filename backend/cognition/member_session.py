"""member_session.py — 회원 세션 러너(테넌트 경계): 시스템 AI 싱글턴에 깃발을 꽂지 않는다.

정본: docs/EXTERNAL_SERVICE_APP_HANDOFF.md §3-0 (2026-09-14, 1단계).

회원 세션 = 프로젝트 에이전트 모양의 `AgentRunner` **인스턴스**(레지스트리 미등록·폴링 루프 없음).
같은 인지 파이프라인(cognitive_stream)을 타되 실행 상태·프롬프트·기억 공급원·취소·임시 파일·비용이
세션마다 갈린다. 회원 세션 계약(§3-0 표):
- 실행 상태: 세션별 러너·히스토리(RAM, 상한)·잠금. 주인 `SystemAIRunner` 를 만지지 않는다.
- 프롬프트: 러너 초기화를 회원 주체 안에서 하므로 카탈로그가 회원 부재 필터를 지난다(member_profile).
- 기억: 회상은 주체 관문(0단계)이 닫고, 쓰기는 cognitive_distill._after_response 관문이 닫는다.
- 행위자 봉투: principal member:<id> · agent=member:<id> · task_member_* · origin=member.
- 임시 파일: data/_member_tmp/<nid>-<device>/ (세션 종료·부팅 시 삭제).
- 대화 턴: 허브에 자리가 있는 회원의 턴은 그 회원 저장소에 주인 턴과 같은 턴 원장으로 열린다(_open_turn).
  인계·복구 관측·완료 작업 참조는 주인과 같은 장치가 그 저장소를 읽고 쓴다 — 회원용을 따로 두지 않는다.
- 회원의 자리(파일·기억): 회원 기기, 또는 대화창 회원은 허브의 data/member_home/<nid>/ (member_home — 남는다).
- 비용·한도: data/member_policy.json — 회원당 세션 수·동시 턴·일일 턴. 메타 원장 data/member_usage.json
  (주체·날짜·턴 수·토큰). 관리자 작업 기록은 data/member_activity.sqlite3에 분리한다.
"""
import json
import os
import shutil
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Dict, Optional
from client_workflows import ClientWorkflowError

_DEFAULT_POLICY = {
    "max_sessions_per_member": 2,
    "max_concurrent_turns_per_member": 1,
    "daily_turns": None, "daily_turns_by_level": {}, "global_daily_turns": None,
    "max_jobs_per_turn": None,
    "history_turns": 20,
    "allowed_nodes": ["sense", "table", "self", "limbs", "engines"],
    "notice": "중앙 관리자는 회원·기기별 요청, 사용 모델, 도구 실행 상태와 누적 토큰 사용량을 작업 기록으로 확인할 수 있습니다.",
    "hard_token_limit": None, "deadline_s": None, "max_model_calls": None,
    "command_timeout_s": 120, "max_message_chars": 64000,
}
TMP_DIRNAME = "_member_tmp"


def _base() -> Path:
    from runtime_utils import get_base_path
    return Path(get_base_path())


def load_policy(base: Path = None) -> dict:
    p = Path(base or _base()) / "data" / "member_policy.json"
    pol = dict(_DEFAULT_POLICY)
    try:
        pol.update(json.loads(p.read_text(encoding="utf-8")))
    except Exception:
        pass
    return pol


class MemberSession:
    def __init__(self, neighbor_id: str, device_id: str, level: Optional[int], name: str, base: Path, policy: dict):
        self.neighbor_id = str(neighbor_id)
        self.device_id = str(device_id or "")
        self.level = level
        self.name = name or f"회원-{self.neighbor_id}"
        self.policy = policy
        self.id = uuid.uuid4().hex[:12]
        self.dir = Path(base) / "data" / TMP_DIRNAME / f"{self.neighbor_id}-{self.device_id or 'nodev'}-{self.id}"
        self.history = deque(maxlen=int(policy.get("history_turns", 20)) * 2)
        self.lock = threading.Lock()
        self.runner = None
        self.created_at = time.time()
        self.last_turn_at = None
        self.turns = 0
        self.cancel = threading.Event()
        self.closed = False
        self.conversation_id = ""
        self.conversations = {}

    # ── 러너(회원 주체 안에서 초기화 — 카탈로그·프롬프트가 회원 필터를 지난다) ──
    def _ensure_runner(self):
        if self.runner is not None:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        role_src = Path(_base()) / "data" / "member_role.md"
        agent_name = "클라이언트 담당 에이전트"
        role_text = role_src.read_text(encoding="utf-8") if role_src.exists() else "회원의 기기와 기억으로 일하는 회원도우미입니다."
        notice = self.policy.get("notice") or ""
        if notice:
            role_text += f"\n\n[고지] {notice}\n"
        temporary_role = self.dir / f"agent_{agent_name}_role.txt"
        temporary_role.write_text(role_text, encoding="utf-8")
        from member_runner import MemberRunner
        cfg = {"_temporary_role_path": str(temporary_role), "name": agent_name, "allowed_nodes": list(self.policy.get("allowed_nodes") or []),
               "_project_path": str(self.dir), "_project_id": "", "ai": {},
               "_member": {"neighbor_id": self.neighbor_id, "device_id": self.device_id, "level": self.level, "limits": {k: self.policy[k] for k in ("hard_token_limit", "deadline_s")}}}
        runner = MemberRunner(cfg)   # id 없음 → 레지스트리 미등록, start() 안 함(폴링 루프 없음)
        runner._init_ai()
        self.runner = runner

    def close(self):
        self.cancel.set()
        self.closed = True
        self.conversations.clear()
        if not self.lock.acquire(blocking=False):
            return
        try:
            self.cleanup()
        finally:
            self.lock.release()

    def cleanup(self):
        self.runner = None
        self.history.clear()
        try:
            if self.dir.exists():
                shutil.rmtree(self.dir, ignore_errors=True)
        except Exception:
            pass


class MemberSessionManager:
    _instance = None
    _ilock = threading.Lock()

    def __init__(self, base: Path = None):
        self.base = Path(base or _base())
        self.policy = load_policy(self.base)
        self.sessions: Dict[tuple, MemberSession] = {}
        self.lock = threading.RLock()
        self.active = {}
        self.sweep_orphans()

    @classmethod
    def instance(cls) -> "MemberSessionManager":
        with cls._ilock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    # ── 임시 저장소 — 세션 종료·부팅 시 삭제(§3-6) ──
    def sweep_orphans(self) -> int:
        root = self.base / "data" / TMP_DIRNAME
        live = {str(s.dir) for s in self.sessions.values()}
        n = 0
        if root.exists():
            for d in root.iterdir():
                if str(d) not in live:
                    shutil.rmtree(d, ignore_errors=True); n += 1
        return n

    # ── 메타 원장(허용 필드만: 주체·날짜·턴·토큰) ──
    def _usage_path(self) -> Path:
        return self.base / "data" / "member_usage.json"

    def _usage(self) -> dict:
        try:
            return json.loads(self._usage_path().read_text(encoding="utf-8"))
        except Exception:
            return {}

    def turns_today(self, neighbor_id: str) -> int:
        day = time.strftime("%Y-%m-%d")
        return int(((self._usage().get(str(neighbor_id)) or {}).get(day) or {}).get("turns", 0))

    def _bump_usage(self, neighbor_id: str, tokens: Optional[int]):
        day = time.strftime("%Y-%m-%d")
        u = self._usage()
        rec = u.setdefault(str(neighbor_id), {}).setdefault(day, {"turns": 0, "tokens": 0})
        rec["turns"] = int(rec.get("turns", 0)) + 1
        if tokens:
            rec["tokens"] = int(rec.get("tokens", 0)) + int(tokens)
        p = self._usage_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(u, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)

    # ── 세션 ──
    def get_or_create(self, neighbor_id, device_id, level, name) -> MemberSession:
        key = (str(neighbor_id), str(device_id or ""))
        with self.lock:
            s = self.sessions.get(key)
            if s is None:
                mine = [k for k in self.sessions if k[0] == str(neighbor_id)]
                if len(mine) >= int(self.policy.get("max_sessions_per_member", 2)):
                    raise MemberLimit("이 회원의 세션 수가 상한에 닿았습니다 — 다른 기기의 세션을 닫아 주세요.")
                s = MemberSession(neighbor_id, device_id, level, name, self.base, self.policy)
                self.sessions[key] = s
            return s

    def close(self, neighbor_id, device_id) -> bool:
        key = (str(neighbor_id), str(device_id or ""))
        with self.lock:
            s = self.sessions.pop(key, None)
        if s:
            s.close()
        return bool(s)

    @staticmethod
    def _refused(kind, reason, member, device):
        """턴이 시작되지 못한 까닭도 허브 로그에 남긴다 — 회원이 '안 된다'고 할 때 찾아볼 자리."""
        print(f"[회원턴] 접수 거절 {kind}: {reason} (회원={member} 기기={device})")
        return {"success": False, "error_type": kind, "error": reason}

    def turn(self, neighbor_id, device_id, level, name, message: str, *, local_task_id="", code=None, program_answer=None, on_event=None, body_session="", client_context=None, images=None, voice_memory=None) -> dict:
        """회원 한 턴. 접수는 원자 예약하고 요청·실행 메타데이터는 관리자 원장에 분리한다."""
        import principal
        import thread_context as tc
        import member_runtime as mr
        from member_bridge import has_body, request
        nid = str(neighbor_id)
        if not message.strip() or len(message) > int(self.policy["max_message_chars"]):
            return {"success": False, "error_type": "input", "error": "메시지가 비었거나 너무 깁니다"}
        with self.lock:
            day = time.strftime("%Y-%m-%d")
            cap = self.policy.get("daily_turns_by_level", {}).get(str(level), self.policy["daily_turns"])
            global_count = sum(int(days.get(day, {}).get("turns", 0)) for days in self._usage().values())
            if self.policy["global_daily_turns"] is not None and global_count >= int(self.policy["global_daily_turns"]):
                return self._refused("limit", "오늘의 전체 회원 한도에 닿았습니다", nid, device_id)
            if cap is not None and self.turns_today(nid) >= int(cap):
                return self._refused("limit", "오늘의 대화 한도에 닿았습니다", nid, device_id)
            if self.active.get(nid, 0) >= int(self.policy["max_concurrent_turns_per_member"]):
                return self._refused("busy", "이 회원의 이전 작업이 진행 중입니다", nid, device_id)
            try:
                s = self.get_or_create(nid, device_id, level, name)
            except MemberLimit as exc:
                return self._refused("limit", str(exc), nid, device_id)
            if not s.lock.acquire(blocking=False):
                return self._refused("busy", "이전 대화가 진행 중입니다", nid, device_id)
            self.active[nid] = self.active.get(nid, 0) + 1
            try:
                self._bump_usage(nid, None)  # 실패·취소도 예약한 턴을 소비한다
            except Exception:
                self.active[nid] -= 1
                s.lock.release()
                return self._refused("storage", "사용량 원장에 기록할 수 없습니다", nid, device_id)
        task_id = f"task_member_{uuid.uuid4().hex}"
        p = principal.member(nid, level, device_id)
        tokens = None
        state = {}
        status = 'failed'
        journal = None   # 이 턴의 대화 턴(store, binding) — 회원 자신의 저장소에 연다
        from contextlib import ExitStack
        scopes = ExitStack()
        import member_activity
        from episode_logger import EpisodeLogger
        episode_open = False
        try:
            with principal.narrow(p, "member_session"), tc.actor_context(
                    agent_id=p.key(), task_id=task_id, origin="member"), mr.turn_scope(
                    s.dir, device_id, task_id, s.cancel, self.policy) as state:
                if getattr(on_event, "track_receipt", False) and local_task_id:
                    on_event({"type": "task_started", "task_id": task_id})
                state['audit_base'] = self.base
                member_activity.begin(self.base, task_id, nid, device_id, name, local_task_id, message)
                # 회원 턴도 주인 턴과 같이 에피소드와 허브 로그로 남긴다(2026-12-10 — 분석 자료).
                EpisodeLogger.start_episode(f"회원/{name or nid}", message, task_id=task_id)
                episode_open = True
                print(f"[회원턴] 시작 회원={name or nid} 기기={device_id} 대화={local_task_id or '-'} task={task_id}")
                if principal.current() != p:
                    raise PermissionError("전송 관문의 회원 신원 불일치")
                if s.closed or s.cancel.is_set():
                    return {"success": False, "error_type": "cancelled", "error": "회원 작업이 중단됐습니다"}
                mr.current()["local_task_id"] = local_task_id
                if getattr(on_event, "track_receipt", False) and local_task_id:
                    from ibl_questions import member_project
                    state['program_project'] = str(member_project(local_task_id, self.base))
                mr.current()["body_session"] = body_session
                mr.current()["on_event"] = on_event
                online = has_body(device_id)   # 자기 기기, 또는 허브의 회원 폴더(대화창)
                mr.current()["client_context"] = client_context or {}
                import sqlite3
                import conversation_sessions as sessions
                try:
                    journal = _open_turn(self.base, nid, device_id, local_task_id, p.key(), message,
                                         getattr(on_event, "turn_id", None))
                    if journal:
                        scopes.enter_context(sessions.scope(journal[1]))
                        sessions.bind_task(task_id)
                except ValueError as exc:
                    # 턴을 열지 못하면 실행하지 않는다 — 주인 턴과 같은 규칙(무소유 실행 없음).
                    return self._refused("busy", str(exc), nid, device_id)
                except sqlite3.Error as exc:
                    print(f"[회원턴] 턴 원장 장애 {type(exc).__name__}: {exc}")
                    return self._refused("storage", "대화 기록을 열 수 없습니다. 잠시 뒤 다시 시도해 주세요.", nid, device_id)
                if s.conversation_id != local_task_id:
                    s.conversations[s.conversation_id] = list(s.history)
                    s.history.clear()
                    s.history.extend(s.conversations.pop(local_task_id, []))
                    s.conversation_id = local_task_id
                    while len(s.conversations) > 20:
                        s.conversations.pop(next(iter(s.conversations)))
                recalled = {}
                if online:
                    recalled = request({"op": "memory_recall", "query": message, "limit": 40})
                    if recalled.get("success") is False:
                        return recalled
                    if getattr(on_event, "track_receipt", False):
                        recalled.pop("earlier_conversations", None)
                mr.current()["files_available"] = bool(local_task_id and recalled.get("files_available"))
                mr.current()["screen_available"] = bool(local_task_id and recalled.get("screen_available"))
                mr.current()["shell_available"] = bool(local_task_id and recalled.get("shell_available"))
                mr.current()["javascript_available"] = bool(local_task_id and recalled.get("javascript_available"))
                short_result = None
                short_tokens = 0
                if program_answer is not None:
                    from ibl_questions import resume_member
                    if not state.get('program_project') or not online:
                        raise PermissionError('인증된 회원 대화에서만 답할 수 있습니다.')
                    sources = [item['code'] for item in recalled.get('sentences', []) if item.get('code')]
                    short_result = resume_member(program_answer, sources)
                elif online and code is None and not images and not client_context and not voice_memory:
                    from member_media import direct_control
                    short_result = direct_control(message, state, request)
                if voice_memory and online and code is None and not images and not client_context:
                    import voice_memory as memory_tool
                    from providers.base import turn_token_scope, read_turn_tokens, turn_limit_reason
                    limit = self.policy["hard_token_limit"]
                    def stopped():
                        return s.cancel.is_set() or time.monotonic() >= state["deadline"] or bool(turn_limit_reason())
                    with turn_token_scope(p.key(), task_id, hard_token_limit=limit, deadline_s=self.policy["deadline_s"]):
                        short_result = memory_tool.attempt(memory_tool.member, voice_memory, message, recalled,
                                                           request, task_id, s.dir, stopped)
                        short_tokens = read_turn_tokens() or 0
                        if stopped() and not short_result:
                            short_result = {"error": "회원 작업이 중단되거나 한도에 닿았습니다."}
                if code is None and short_result is None:
                    s._ensure_runner()
                    if short_tokens and self.policy["hard_token_limit"] is not None:
                        s.runner.config["_member"]["limits"]["hard_token_limit"] = max(1, self.policy["hard_token_limit"] - short_tokens)
                elif code is not None:
                    # 선언형 앱은 모델을 초기화하거나 호출하지 않는다. 같은 IBL 도구 관문만 사용한다.
                    from member_runner import MemberRunner
                    s.dir.mkdir(parents=True, exist_ok=True)
                    s.runner = MemberRunner.__new__(MemberRunner)
                    s.runner.project_path = s.dir
                    s.runner.config = {}
                if online and short_result is None:
                    s.history.clear()
                    s.history.extend(recalled.get("history", []))
                    remembered = {"memories": recalled.get("memories", []), "recent_results": recalled.get("recent_results", [])}
                    if recalled.get("earlier_conversations"):
                        remembered["earlier_conversations"] = recalled["earlier_conversations"]
                    if recalled.get("files"):
                        # 회원 폴더에 지금 있는 파일 — 전에 적어 둔 기록을 이 목록에서 찾아 읽는다.
                        remembered["files_in_member_folder"] = recalled["files"]
                        if recalled.get("files_count", 0) > len(recalled["files"]):
                            remembered["files_in_member_folder_total"] = recalled["files_count"]
                    s.runner.config["_member_memory"] = json.dumps(remembered, ensure_ascii=False)
                    if recalled.get("context_truncated"):
                        s.runner.config["_member_memory"] += "\n기기 회상 용량 제한으로 일부 이전 맥락이 생략됐습니다. 필요한 자료는 직접 읽거나 질문하세요."
                    s.runner.config["_member_memory"] += "\n회원 작업 폴더: " + str(recalled.get("workspace", "")) + "\n회원 PC 환경: " + json.dumps(recalled.get("environment", {}), ensure_ascii=False)
                    s.runner.config["_member_libraries"] = [str(x.get("code", "")) for x in recalled.get("sentences", [])]
                    s.runner.config["_member_sentences"] = "\n".join(str(x.get("code", "")) for x in recalled.get("sentences", []))
                model_message = message
                if (client_context or {}).get("workflow"):
                    from client_workflows import prepare
                    model_message = prepare(s.runner, client_context["workflow"], message, on_event)
                attachments = (client_context or {}).get("attachments", [])
                if attachments:
                    model_message += "\n<client_attachments>" + json.dumps(attachments, ensure_ascii=False) + "</client_attachments>"
                from agent_pipeline import drain_stream
                if short_result is not None:
                    result = short_result
                elif code is not None:
                    from ibl_edition import source_edition
                    # code 는 원문 문자열(구형 치환 결과) 또는 표면 바인딩 요청 dict(code·edition·inputs·declared_inputs,
                    # 2026-10-05 ①). dict 는 서버가 치환하지 않은 선언 원문 + 타입 보존 입력이다.
                    if isinstance(code, dict):
                        payload = {k: code[k] for k in ("code", "edition", "inputs", "declared_inputs") if k in code}
                    else:
                        payload = {"code": code, "edition": source_edition(code)}
                    raw = s.runner._member_tool("execute_ibl", payload)
                    try:
                        value = json.loads(raw) if isinstance(raw, str) else raw
                    except json.JSONDecodeError:
                        # 구형 IBL의 파일 읽기는 JSON 봉투 없이 본문 문자열을 돌려준다.
                        value = raw
                    result = {"final": json.dumps(value, ensure_ascii=False), "app_result": value,
                              "error": (value.get("error") or ("앱 실행 실패" if value.get("success") is False else None)) if isinstance(value, dict) else None}
                else:
                    def events():
                        from contextlib import closing
                        stream = s.runner.cognitive_stream(model_message, __import__("conversation_sessions").bounded_history(list(s.history)), agent_name="클라이언트 담당 에이전트", cancel_check=s.cancel.is_set,
                                                           utterance_author="member", images=images or None)
                        with closing(stream):
                            for event in stream:
                                from providers.base import turn_limit_reason
                                limited = turn_limit_reason()
                                if limited and event.get('type') == 'final':
                                    yield {"type": "error", "content": limited['reason']}
                                    # A saved intermediate file is not completion.
                                    # Providers may label a budget stop as user
                                    # cancellation; preserve the actual reason.
                                    event = {**event, "content": limited['reason']}
                                # 회원은 질문에서 실행을 닫고 같은 대화의 다음 요청으로 답한다.
                                if event.get("type") == "async_question" and event.get("questions") and not state.get("input_required"):
                                    state["questions"] = event["questions"]
                                    state["input_required"] = "\n\n".join(q["question"] for q in event["questions"])
                                question = state.get("input_required")
                                if question:
                                    from providers.base import read_turn_tokens
                                    yield {"type": "_turn_meta", "turn_tokens": read_turn_tokens(), "clarify": True}
                                    yield {"type": "final", "content": question}
                                    return
                                if on_event and event.get("type") in ("text", "tool_call", "tool_result", "tool_start", "status", "error"):
                                    on_event(event)
                                yield event
                    result = drain_stream(events())
                response = result.get("final") or result.get("error") or ""
                tokens = (result.get("turn_tokens") or 0) + short_tokens
                success = not bool(result.get("error")) and not s.cancel.is_set()
                if journal and (short_result is not None or code is not None):
                    try:
                        calls = (result.get("tool_calls") or []) if code is None else [
                            {"name": "execute_ibl", "input": payload, "result": result.get("app_result")}]
                        _record_direct(message, task_id, calls, success, response)
                    except Exception as exc:
                        print(f"[회원턴] 직접 실행 기록 실패 {type(exc).__name__}: {exc}")
                saved = False
                if online and not s.cancel.is_set():
                    receipt = request({"op": "memory_save", "record": {
                        "id": task_id, "user": message, "assistant": response,
                        "episode": {"task": task_id, "success": success,
                                    "tool_calls": result.get("tool_calls", [])}}})
                    saved = receipt.get("success") is True and receipt.get("saved") is True
                    if saved and success and code is None and short_result is None:
                        # 선별도 같은 회원 예산 안에서 끝낸다. 저장은 회원 기기의 승인 판을 지난다.
                        from providers.base import turn_token_scope, read_turn_tokens
                        limit = self.policy["hard_token_limit"]
                        remaining = max(1, int(limit) - int(tokens or 0)) if limit is not None else None
                        try:
                            with turn_token_scope(p.key(), task_id, (), hard_token_limit=remaining):
                                known = [m.get("content") for m in recalled.get("memories", []) if isinstance(m, dict)]
                                for index, content in enumerate(s.runner.select_local_memory(message, known)):
                                    request({"op": "memory_save", "record": {"id": f"{task_id}:memory:{index}", "content": content}})
                                tokens = int(tokens or 0) + int(read_turn_tokens() or 0)
                        except Exception:
                            pass  # 대화 저장 성공과 장기 기억 선별 실패는 다른 결과다.
                tokens = state.get('tokens') or tokens
                status = 'cancelled' if s.cancel.is_set() else ('completed' if success else 'failed')
                if state.get('input_required'):
                    status = 'waiting_input'
                if success:
                    s.history.append({"role": "user", "content": message})
                    s.history.append({"role": "assistant", "content": response})
                s.turns += 1
                s.last_turn_at = time.time()
                return {"success": success, "response": response,
                        "error_type": "cancelled" if s.cancel.is_set() else result.get("error_type"),
                        "error": "작업을 중단했습니다" if s.cancel.is_set() else result.get("error"), "memory_saved": saved,
                        "session": s.id, "task_id": task_id, "tokens": tokens, "app_result": result.get("app_result"),
                        "files": state.get("delivered_files", []), "input_required": state.get("input_required"),
                        **({"questions": state["questions"]} if state.get("questions") else {}),
                        "sources": state.get("research_sources", []), "turns_today": self.turns_today(nid)}
        except ClientWorkflowError as exc:
            return {"success": False, "error_type": "input", "error": str(exc)}
        except Exception as exc:
            import traceback
            print(f"[회원턴] 예외 {type(exc).__name__}: {exc}\n{traceback.format_exc()}")
            # 회원에게는 예외 원문을 보내지 않는다(경로·모델 원문이 담길 수 있다). 허브 로그와 에피소드에는 남는다.
            return {"success": False, "error_type": type(exc).__name__,
                    "error": "회원 작업을 완료하지 못했습니다. 모델 설정과 기기 연결을 확인하세요."}
        finally:
            tokens = state.get('tokens') or tokens
            if s.cancel.is_set():
                status = 'cancelled'
            if episode_open:
                print(f"[회원턴] 종료 상태={status} 토큰={tokens or 0} 모델={json.dumps(state.get('models', []), ensure_ascii=False)}")
                EpisodeLogger.end_episode()
            try:
                member_activity.finish(self.base, task_id, status, tokens, state.get('models', []))
            except Exception:
                # 원장 장애가 세션 잠금 해제를 건너뛰어 다음 작업까지 막아서는 안 된다.
                pass
            if journal:
                try:
                    # 물음을 남기고 끝난 턴도 끝난 턴이다. 닫지 못하면 그 대화의 다음 턴이 열리지 않으므로 로그에 남긴다.
                    journal[0].finish(journal[1], 'completed' if status == 'waiting_input' else status)
                except Exception as exc:
                    print(f"[회원턴] 턴 원장 마감 실패 {type(exc).__name__}: {exc}")
            scopes.close()
            # 인지 생성기가 반환한 뒤에만 삭제. close()는 진행 중인 작업의 경로를 먼저 지우지 않는다.
            remembered = list(s.history) if not s.closed else []
            s.cleanup()
            s.history.extend(remembered)
            s.lock.release()
            with self.lock:
                self.active[nid] = max(0, self.active.get(nid, 1) - 1)
                if tokens:
                    u = self._usage()
                    rec = u[nid][day]
                    rec["tokens"] = int(rec.get("tokens", 0)) + int(tokens)
                    path = self._usage_path()
                    tmp = path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(u), encoding="utf-8")
                    os.replace(tmp, path)


class MemberLimit(Exception):
    pass


def _open_turn(base, member, device, chat, owner, message, turn_id=None):
    """회원 턴을 그 회원의 저장소(허브의 회원 폴더)에 대화 턴으로 연다. (store, binding) 또는 None.

    주인 턴과 같은 턴 원장이다 — 그래서 인계·중단 복구 관측·완료 작업 참조가 주인과 같은 장치로 돈다
    (회원용을 따로 만들지 않는다). 다른 것은 누구의 저장소인가뿐이다. 세션은 기기와 대화 번호로 갈린다(접수
    원장의 열쇠와 같다). 기억이 자기 PC 에 있는 회원은 허브에 둘 자리가 없어 열지 않는다."""
    from member_bridge import home_served
    if not home_served(device):
        return None
    import conversation_sessions as sessions
    import member_home
    store = sessions.SessionStore(member_home.database(member, base), None, owner)
    sid = store.named(str(device) + "\n" + str(chat or ""), " ".join(str(message).split())[:60])["id"]
    with sessions.connection(store.path) as conn:
        # 이 회원·기기의 세션 잠금을 쥐고 들어온다 — 실행 중으로 남은 턴은 끝을 적지 못한 턴이다.
        # 중단으로 닫아 다음 턴이 복구 관측으로 받게 한다(남겨 두면 이 대화의 턴이 다시 열리지 않는다).
        conn.execute("UPDATE conversation_turns SET state='interrupted',finished_at=? "
                     "WHERE session_id=? AND state='running'", (sessions.now(), sid))
    return store, store.begin_request(sid, turn_id=turn_id)[0]


def _record_direct(message, task_id, calls, success, response):
    """실행자를 거치지 않은 턴(직접 제어·선언형 앱·짧은 응답)도 같은 턴 원장에 요청·도구 결과·끝을 남긴다."""
    from conversation_handoff import Handoff
    from situation_evidence import record_direct
    handoff = Handoff()
    if not handoff.available:
        return
    handoff.record("started", {"message": message})
    for index, call in enumerate(calls):
        ident = "direct:" + str(index)
        handoff.record("tool_start", {"id": ident, "name": call.get("name"), "input": call.get("input")})
        handoff.record("tool_result", {"id": ident, "name": call.get("name"), "result": call.get("result")})
    record_direct(handoff, task_id, calls)
    handoff.finish(bool(success), response)
