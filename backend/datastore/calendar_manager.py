"""
calendar_manager.py - 통합 캘린더/스케줄러 관리자
IndieBiz OS Core

모든 이벤트(기념일, 약속, 스케줄 작업)를 하나의 저장소에서 관리합니다.
calendar_events.json이 유일한 정보 원천(Single Source of Truth)입니다.

이벤트 타입:
- anniversary: 기념일
- birthday: 생일
- appointment: 약속
- reminder: 리마인더
- schedule: 스케줄 작업 (실행 목적)
- other: 기타

반복 유형:
- none: 1회
- daily: 매일
- weekly: 매주 (weekdays[] 사용)
- monthly: 매월
- yearly: 매년 (month/day 사용)
- interval: N시간 간격 (interval_hours 사용)

실행 가능 이벤트:
- action 필드가 있으면 실행 가능 (run_switch, send_notification 등)
- action이 null이면 순수 캘린더 이벤트 (정보 기록만)

모듈화:
- calendar_actions.py: 액션 핸들러 + 가시적 실행 시스템
- calendar_html.py: HTML 캘린더 생성
"""

import runtime_work
import copy
import json
import os
import shutil
import tempfile
import time
import uuid
import threading
from datetime import datetime, date
from pathlib import Path
from typing import Callable, Dict, List, Optional

from runtime_utils import get_base_path
from calendar_rules import normalized_event
from functools import wraps

BASE_PATH = get_base_path()
# 설정 저장 잠금 — 동시 발화 스레드들의 _save_config 경주 봉쇄(B54-4). 프로세스 전역 한 개.
_SAVE_LOCK = threading.RLock()
def _locked(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with _SAVE_LOCK:
            return fn(*args, **kwargs)
    return wrapped


DATA_PATH = BASE_PATH / "data"
OUTPUTS_PATH = BASE_PATH / "outputs"
CALENDAR_CONFIG_PATH = DATA_PATH / "calendar_events.json"

# 이벤트 타입 라벨
EVENT_TYPE_LABELS = {
    "anniversary": "기념일",
    "birthday": "생일",
    "appointment": "약속",
    "reminder": "리마인더",
    "schedule": "스케줄",
    "other": "기타",
}

EVENT_TYPE_COLORS = {
    "anniversary": "#e91e63",
    "birthday": "#9c27b0",
    "appointment": "#2196f3",
    "reminder": "#ff9800",
    "schedule": "#4caf50",
    "other": "#607d8b",
}

EVENT_TYPE_EMOJI = {
    "anniversary": "\U0001f48d",
    "birthday": "\U0001f382",
    "appointment": "\U0001f4cb",
    "reminder": "\U0001f514",
    "schedule": "\u26a1",
    "other": "\U0001f4cc",
}

# ★합성(실행 믹스인 조립)은 calendar_actions(서비스층)가 한다 — 여기(데이터층)는
# 저장·루프 골격만 알고, 완성 클래스는 register_manager_class 로 주입받는다
# (2026-08-05 감사 ⑦ 후반부: 데이터층→서비스층 mixin import 가 매듭 -11 간선이었다).


def _timing(event):
    return {k: event.get(k) for k in ('date', 'time', 'repeat', 'enabled', 'weekdays', 'month', 'day', 'interval_hours')}


def _event_sources(path, events):
    from execution_signals import capturing, offer
    if not capturing():
        return

    def read(identity):
        with path.open(encoding='utf-8') as stream:
            rows = json.load(stream)['events']
        return next((_timing(row) for row in rows if row.get('id') == identity), None)

    for row in events:
        if not capturing():
            break
        identity = row.get('id')
        if isinstance(identity, str) and identity:
            offer(('calendar', str(path), identity), '일정 시각 · ' + str(row.get('title') or identity)[:80],
                  _timing(row), lambda identity=identity: read(identity))


class CalendarManagerBase:
    """통합 캘린더/스케줄러 관리자 — 저장·루프 골격 (실행 액션은 서브클래스가 제공)"""

    def __init__(self, log_callback: Callable[[str], None] = None):
        self.log_callback = log_callback or print
        # 저장소는 인스턴스 수명에 고정한다. 시험 격리가 해제된 뒤 끝나는
        # 작업 스레드도 자신이 연 저장소에만 기록해야 한다.
        self.config_path = Path(CALENDAR_CONFIG_PATH)
        self.config = self._load_config()
        self.running = False
        self.thread: Optional[threading.Thread] = None

        # 실행 가능 액션 등록 — 구체 목록은 서비스층 서브클래스의 _provide_actions()
        self.actions: Dict[str, Callable] = {}
        self.actions.update(self._provide_actions())

    def _provide_actions(self) -> Dict[str, Callable]:
        """실행 액션 사전 — 기본은 빈 사전(순수 저장소). 서비스층 합성이 override."""
        return {}

    def _log(self, message: str):
        """로그 출력"""
        timestamp = datetime.now().strftime("%H:%M:%S")
        full_message = f"[스케줄러 {timestamp}] {message}"
        self.log_callback(full_message)

    # =========================================================================
    # 설정 파일 관리
    # =========================================================================

    def _load_config(self) -> dict:
        """설정 파일 로드"""
        if self.config_path.exists():
            try:
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                # ★ 손상된 파일을 빈 설정으로 덮어쓰면 사용자 일정이 영구 유실된다(2026-06 생일 유실 사고).
                #   파싱 실패 시 손상본을 백업해 복구 가능하게 남긴다.
                try:
                    bak = self.config_path.with_name(
                        self.config_path.stem + f".corrupt.{datetime.now():%Y%m%d_%H%M%S}.json")
                    shutil.copy(self.config_path, bak)
                    print(f"[CalendarManager] 설정 로드 실패: {e} — 손상본 백업: {bak}")
                except Exception:
                    print(f"[CalendarManager] 설정 로드 실패: {e}")
        return {"events": []}

    def _save_config(self):
        """설정 파일 저장 — 원자적 쓰기 + 이전 파일 .bak 보존(로직 오류로 인한 유실 대비).

        ★B54-4 (2026-09-02 상상훈련 54회차): 같은 분에 due 인 작업은 각자 스레드에서
        `_execute_task → _save_config` 를 부른다. 임시 파일 이름이 `<path>.json.tmp` **하나**
        였고 잠금이 없어, 첫 스레드가 `os.replace` 로 옮긴 뒤 나머지 스레드가 없는 파일을
        옮기려다 `FileNotFoundError` 로 죽었다 — 죽는 자리가 "작업 시작" 로그 앞이라
        흔적 없이 **같은 분의 작업 중 하나만 돌았다**(라이브 7건 중 4건, 격리 4건 중 1건).
        잠금 한 개 + 스레드별 고유 임시 파일(같은 디렉터리 → 같은 파일시스템, 원자 교체 유지).
        """
        with _SAVE_LOCK:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            # 직전 파일을 .bak으로 보존 (1단계 롤백 안전망)
            if self.config_path.exists():
                try:
                    shutil.copy(self.config_path, self.config_path.with_suffix(".json.bak"))
                except Exception:
                    pass
            # 임시 파일에 쓰고 원자적 교체 (부분 쓰기 손상 방지)
            fd, tmp = tempfile.mkstemp(prefix=self.config_path.name + ".", suffix=".tmp",
                                       dir=str(self.config_path.parent))
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    json.dump(self.config, f, ensure_ascii=False, indent=2)
                os.replace(tmp, self.config_path)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
        from execution_signals import publish
        publish(('calendar_list', str(self.config_path)))
        # 쓰기 관문 원장 — 일정·스케줄 변경 사건(관측, 실패 무해)
        try:
            from write_ledger import log_write
            log_write(self.config_path, event="write", gate="calendar")
        except Exception:
            pass

    # =========================================================================
    # 이벤트 CRUD (캘린더 + 스케줄 통합)
    # =========================================================================

    def list_agent_schedules(self, owner_project_id: str, owner_agent_id: str = None) -> List[dict]:
        """특정 에이전트의 스케줄만 조회"""
        from part_references import schedule_view
        events = map(schedule_view, self.config.get("events", []))
        result = []
        for evt in events:
            if evt.get("owner_project_id") != owner_project_id:
                continue
            if owner_agent_id and evt.get("owner_agent_id") != owner_agent_id:
                continue
            result.append(evt)
        return result

    def list_events(self, year: int = None, month: int = None) -> List[dict]:
        """이벤트 목록 조회"""
        from part_references import schedule_view
        events = [schedule_view(e) for e in self.config.get("events", [])]
        result = self._listed(events, year, month)
        path = self.config_path
        _event_sources(path, result)
        from execution_signals import capturing, offer
        if capturing(group=True):
            existed = path.exists()

            def fields(rows):
                # 일정의 내용과 시각만 본다. 발화 횟수·실행 로그의 변화는 무관하다.
                return [{**_timing(row), **{k: row.get(k) for k in ('id', 'title', 'type', 'description')}}
                        for row in rows]

            def read():
                if not existed and not path.exists():
                    return []
                rows = json.loads(path.read_text(encoding='utf-8'))['events']
                return fields(CalendarManagerBase._listed(rows, year, month))

            offer(('calendar_list', str(path), year, month), f'일정 목록 {year or "*"}/{month or "*"}',
                  fields(result), read, group=True)
        return result

    @staticmethod
    def _listed(events, year, month):
        if year is None and month is None:
            return events

        result = []
        for evt in events:
            evt_date = evt.get("date", "")
            if not evt_date:
                repeat = evt.get("repeat", "none")
                if repeat in ("daily", "interval"):
                    result.append(evt)
                continue

            try:
                d = datetime.strptime(evt_date, "%Y-%m-%d").date()
            except ValueError:
                continue

            repeat = evt.get("repeat", "none")

            if repeat == "yearly":
                if month and d.month == month:
                    result.append(evt)
                elif year and not month:
                    result.append(evt)
            elif repeat == "monthly":
                if year and month:
                    result.append(evt)
                elif year:
                    result.append(evt)
            elif repeat in ("weekly", "daily", "interval"):
                result.append(evt)
            else:
                if year and month:
                    if d.year == year and d.month == month:
                        result.append(evt)
                elif year:
                    if d.year == year:
                        result.append(evt)

        return result

    @_locked
    def add_event(self, title: str, event_date: str = None, event_type: str = "other",
                  repeat: str = "none", description: str = "", event_time: str = None,
                  action: str = None, action_params: dict = None,
                  enabled: bool = True, weekdays: List[int] = None,
                  month: int = None, day: int = None,
                  interval_hours: int = None,
                  owner_project_id: str = None, owner_agent_id: str = None, execute_at: str = None) -> dict:
        """이벤트 추가 (캘린더 이벤트 + 실행 가능 이벤트 모두)"""
        event_id = f"evt_{uuid.uuid4().hex[:12]}"
        event = {
            "id": event_id,
            "title": title,
            "date": event_date,
            "type": event_type,
            "repeat": repeat,
            "description": description,
            "created_at": datetime.now().isoformat(),
            "enabled": enabled,
        }
        if owner_project_id:
            event["owner_project_id"] = owner_project_id
        if owner_agent_id:
            event["owner_agent_id"] = owner_agent_id
        if event_time:
            event["time"] = event_time
        if action:
            event["action"] = action
        if action_params:
            from ibl_edition import pin_source
            event["action_params"] = dict(action_params)
            if isinstance(action_params.get("pipeline"), str):
                event["action_params"]["pipeline"] = pin_source(action_params["pipeline"], action_params.get("edition"))
        if repeat == "weekly" and weekdays:
            event["weekdays"] = weekdays
        if repeat in ("yearly", "monthly"):
            if month is not None:
                event["month"] = month
            if day is not None:
                event["day"] = day
        if repeat == "interval" and interval_hours:
            event["interval_hours"] = interval_hours

        if execute_at:
            event["execute_at"] = execute_at
        event = normalized_event(event)
        self.config.setdefault("events", []).append(event)
        self._save_config()

        if action:
            self._log(f"실행 이벤트 추가: {title} ({repeat}, {event_time or ''})")
        return event

    @_locked
    def update_event(self, event_id: str, **kwargs) -> bool:
        """기존 불리언 계약. 실제 저장과 정규화는 한 입구를 쓴다."""
        return self.update_event_result(event_id, **kwargs) is not None

    @_locked
    def update_event_result(self, event_id: str, **kwargs) -> Optional[dict]:
        """저장한 판본의 사본을 같은 잠금 안에서 반환한다."""
        valid_keys = ("title", "date", "type", "repeat", "description", "time",
                      "action", "action_params", "enabled", "weekdays",
                      "month", "day", "interval_hours",
                      "owner_project_id", "owner_agent_id")
        events = self.config.get("events", [])
        for evt in events:
            if evt["id"] == event_id:
                candidate = normalized_event({**evt, **{k: v for k, v in kwargs.items() if k in valid_keys}}, kwargs)
                for key, value in candidate.items():
                    if key in valid_keys:
                        if candidate.get("enabled", True) and key == "action_params" and isinstance(value, dict) and isinstance(value.get("pipeline"), str):
                            from ibl_edition import pin_source
                            value = {**value, "pipeline": pin_source(value["pipeline"], value.get("edition"))}
                        evt[key] = value
                self._save_config()
                from execution_signals import publish
                publish(('calendar', str(self.config_path), event_id))
                return copy.deepcopy(evt)
        return None

    def add_goal_schedule(self, goal_id: str, goal_name: str,
                         every_frequency: str = None, schedule_at: str = None) -> dict:
        """Phase 26: Goal의 every/schedule 설정을 캘린더 이벤트로 등록"""
        action_params = {"goal_id": goal_id}

        if schedule_at:
            try:
                dt = datetime.fromisoformat(schedule_at)
                return self.add_event(
                    title=f"[Goal] {goal_name}",
                    event_date=dt.strftime("%Y-%m-%d"),
                    event_time=dt.strftime("%H:%M"),
                    event_type="schedule",
                    repeat="none",
                    action="run_goal",
                    action_params=action_params,
                    description=f"목표 실행: {goal_name}",
                )
            except ValueError:
                return {"error": f"잘못된 schedule_at 형식: {schedule_at}"}

        if every_frequency:
            freq = every_frequency.strip().lower()
            interval_hours = self._parse_frequency_to_hours(freq)

            if interval_hours is None:
                return {"error": f"지원하지 않는 빈도 형식: {every_frequency}"}

            now = datetime.now()
            return self.add_event(
                title=f"[Goal] {goal_name}",
                event_date=now.strftime("%Y-%m-%d"),
                event_time=now.strftime("%H:%M"),
                event_type="schedule",
                repeat="interval",
                interval_hours=interval_hours,
                action="run_goal",
                action_params=action_params,
                description=f"목표 반복 실행: {goal_name} (매 {every_frequency})",
            )

        return {"error": "every_frequency 또는 schedule_at 중 하나가 필요합니다."}

    def _parse_frequency_to_hours(self, freq: str) -> Optional[int]:
        """빈도 문자열을 시간(hours) 단위로 변환"""
        import re
        m = re.match(r'^(\d+)\s*(m|min|h|hr|hour|d|day|w|week)s?$', freq)
        if not m:
            return None

        value = int(m.group(1))
        unit = m.group(2)

        if unit in ("m", "min"):
            return max(1, value // 60) if value >= 60 else 1
        elif unit in ("h", "hr", "hour"):
            return max(1, value)
        elif unit in ("d", "day"):
            return value * 24
        elif unit in ("w", "week"):
            return value * 24 * 7
        return None

    @_locked
    def remove_goal_schedule(self, goal_id: str) -> bool:
        """특정 goal의 스케줄 이벤트 제거"""
        events = self.config.get("events", [])
        original_len = len(events)
        self.config["events"] = [
            e for e in events
            if not (e.get("action") == "run_goal" and
                    e.get("action_params", {}).get("goal_id") == goal_id)
        ]
        if len(self.config["events"]) < original_len:
            self._save_config()
            return True
        return False

    @_locked
    def delete_event(self, event_id: str) -> bool:
        """이벤트 삭제"""
        events = self.config.get("events", [])
        original_len = len(events)
        self.config["events"] = [e for e in events if e["id"] != event_id]
        if len(self.config["events"]) < original_len:
            self._save_config()
            from execution_signals import publish
            publish(('calendar', str(self.config_path), event_id))
            return True
        return False

    # =========================================================================
    # 스케줄러 호환 메서드 (기존 ProgramScheduler 인터페이스)
    # =========================================================================

    def get_tasks(self) -> List[dict]:
        """실행 가능한 이벤트만 반환 (action이 있는 것)"""
        events = self.config.get("events", [])
        from part_references import schedule_view
        return [schedule_view(e) for e in events if e.get("action")]

    def add_task(self, name: str, description: str = "", time_str: str = "09:00",
                 action: str = "test", enabled: bool = True,
                 repeat: str = "daily", weekdays: List[int] = None,
                 date: str = None, month: int = None, day: int = None,
                 interval_hours: int = None,
                 action_params: dict = None) -> dict:
        """스케줄러 호환 - add_event 래퍼"""
        return self.add_event(
            title=name,
            event_date=date,
            event_type="schedule",
            repeat=repeat,
            description=description,
            event_time=time_str,
            action=action,
            action_params=action_params,
            enabled=enabled,
            weekdays=weekdays,
            month=month,
            day=day,
            interval_hours=interval_hours
        )

    def update_task(self, task_id: str, **kwargs) -> bool:
        """스케줄러 호환 - update_event 래퍼"""
        if "time" in kwargs:
            kwargs["time"] = kwargs["time"]
        return self.update_event(task_id, **kwargs)

    def delete_task(self, task_id: str) -> bool:
        """스케줄러 호환 - delete_event 래퍼"""
        return self.delete_event(task_id)

    @_locked
    def toggle_task(self, task_id: str) -> Optional[bool]:
        """작업 활성화/비활성화 토글"""
        events = self.config.get("events", [])
        for evt in events:
            if evt["id"] == task_id:
                evt["enabled"] = not evt.get("enabled", True)
                self._save_config()
                from execution_signals import publish
                publish(('calendar', str(self.config_path), task_id))
                status = "활성화" if evt["enabled"] else "비활성화"
                self._log(f"작업 {status}: {evt.get('title', task_id)}")
                return evt["enabled"]
        return None

    def register_action(self, name: str, func: Callable):
        """작업 함수 등록"""
        self.actions[name] = func
        self._log(f"작업 함수 등록됨: {name}")

    # =========================================================================
    # 실행 루프
    # =========================================================================

    def start(self):
        """스케줄러 시작"""
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        from runtime_work import resident
        with resident():
            self.thread.start()
        self._log("통합 스케줄러 시작됨")

    def stop(self):
        """스케줄러 중지"""
        self.running = False
        if self.thread:
            self.thread.join(timeout=2)
        self._log("통합 스케줄러 중지됨")

    def is_running(self) -> bool:
        """실행 중 여부"""
        return self.running

    def _run_loop(self):
        """스케줄러 메인 루프"""
        while self.running:
            now = datetime.now()

            for evt in self.config.get("events", []):
                if not evt.get("action"):
                    continue
                if self._should_run_task(evt, now):
                    threading.Thread(
                        target=self._execute_task,
                        args=(evt,), kwargs={"due_only": True},
                        daemon=True
                    ).start()

            time.sleep(60)

    @staticmethod
    def _normalize_time(raw: str) -> str:
        """어떤 형태의 시간이든 HH:MM으로 정규화."""
        if not raw:
            return ""
        raw = raw.strip()
        for sep in (" ", "T"):
            if sep in raw:
                raw = raw.split(sep)[-1]
                break
        return raw[:5]

    @staticmethod
    def _time_to_minutes(hhmm: str):
        """HH:MM(무패딩 'H:MM' 허용) → 자정 기준 분. 해석 불가면 None.

        문자열 비교는 '4:00' > '09:00' 으로 뒤집혀서(무패딩) 숫자 비교로 간다.
        """
        try:
            h, m = hhmm.split(":", 1)
            h, m = int(h), int(m)
            if 0 <= h <= 23 and 0 <= m <= 59:
                return h * 60 + m
        except (ValueError, AttributeError):
            pass
        return None

    @staticmethod
    def _registered_after_today_slot(task: dict, now: datetime, task_min: int) -> bool:
        """오늘 등록됐고 그 등록 시각이 오늘의 예정 시각(task_min)보다 뒤인가 (F54-2)."""
        created = task.get("created_at")
        if not created:
            return False
        try:
            c = datetime.fromisoformat(created)
        except (ValueError, TypeError):
            return False
        if c.date() != now.date():
            return False
        return (c.hour * 60 + c.minute) > task_min

    def _should_run_task(self, task: dict, now: datetime) -> bool:
        """작업 실행 여부 판단"""
        from part_references import schedule_view
        if not task.get("enabled", True) or schedule_view(task).get("paused"):
            return False
        try:
            task = normalized_event(task)
        except ValueError:
            return False  # Invalid stored records never become an everyday job.
        if task.get("execute_at"):
            try:
                return not task.get("last_run") and now >= datetime.fromisoformat(task["execute_at"])
            except (TypeError, ValueError):
                return False

        current_time = now.strftime("%H:%M")
        repeat = task.get("repeat", "daily")

        task_time = self._normalize_time(task.get("time", ""))
        if repeat != "interval":
            # 따라잡기(latest-only catch-up, 2026-08-14): 옛 판정은 task_time ==
            # current_time 정확한 분 일치라, 그 분에 백엔드가 죽어 있으면(창 닫힘=
            # 백엔드 종료 생명주기) 그날 몫이 조용히 결번됐다(04시 신문·06시 AI팁 실측
            # 부류). "예정 시각이 지났고 아래 repeat별 last_run 검사가 오늘 아직 안
            # 돌았다고 하면" due — 재기동 후 첫 틱이 1회 만회한다. 밀린 회차 열거는
            # 하지 않는다(어제 몫은 소멸, 오늘 몫만 — dsh latest-only 선례).
            task_min = self._time_to_minutes(task_time)
            now_min = self._time_to_minutes(current_time)
            if task_min is None or now_min is None or now_min < task_min:
                return False
            # ★F54-2 (2026-09-02 54회차): 따라잡기는 "그 분에 몸이 죽어 있던" 결번을 만회하려는
            # 것인데 **새 등록**도 같은 판정("오늘 아직 안 돌았다")에 걸려, "매일 9시 브리핑"을
            # 15시에 등록하면 15시에 브리핑이 왔다(실측 7건 전부 이 경로로 즉시 발화). 반복형은
            # 등록 시각이 오늘의 예정 시각 뒤면 오늘 몫이 아니다 — 첫 발화 = 다음 예정 시각.
            # 1회성(repeat none, 명시 date)은 현행 유지(지난 예정 = 밀린 일, 만회한다).
            if repeat != "none" and self._registered_after_today_slot(task, now, task_min):
                return False

        last_run = task.get("last_run")

        if repeat == "daily":
            if last_run:
                try:
                    last_run_date = datetime.fromisoformat(last_run).date()
                    if last_run_date == now.date():
                        return False
                except (ValueError, TypeError):
                    pass
            return True

        elif repeat == "weekly":
            weekdays = task.get("weekdays", [])
            if now.weekday() not in weekdays:
                return False
            if last_run:
                try:
                    last_run_date = datetime.fromisoformat(last_run).date()
                    if last_run_date == now.date():
                        return False
                except (ValueError, TypeError):
                    pass
            return True

        elif repeat == "none":
            target_date = task.get("date")
            if not target_date:
                return False
            try:
                target = datetime.strptime(target_date, "%Y-%m-%d").date()
                if now.date() != target:
                    return False
                if last_run:
                    return False
                return True
            except ValueError:
                return False

        elif repeat == "yearly":
            target_month = task.get("month")
            target_day = task.get("day")
            if target_month is None or target_day is None:
                return False
            if now.month != target_month or now.day != target_day:
                return False
            if last_run:
                try:
                    last_run_date = datetime.fromisoformat(last_run).date()
                    if last_run_date == now.date():
                        return False
                except (ValueError, TypeError):
                    pass
            return True

        elif repeat == "monthly":
            if now.day != task.get("day"):
                return False
            if last_run:
                try:
                    last_run_date = datetime.fromisoformat(last_run).date()
                    if last_run_date == now.date():
                        return False
                except (ValueError, TypeError):
                    pass
            return True

        elif repeat == "interval":
            interval_hours = task.get("interval_hours", 1)
            if not last_run:
                # 첫 발화도 따라잡기: 정확한 분 일치 대신 "시작 시각이 지났으면" due.
                # (그 분에 백엔드가 죽어 있었으면 interval 은 영영 시동이 안 걸렸다.)
                start_min = self._time_to_minutes(self._normalize_time(task.get("time", "")))
                now_min = self._time_to_minutes(current_time)
                if start_min is not None and now_min is not None and now_min >= start_min:
                    return True
                return False
            try:
                last_run_dt = datetime.fromisoformat(last_run)
                elapsed = (now - last_run_dt).total_seconds() / 3600
                return elapsed >= interval_hours
            except (ValueError, TypeError):
                return False

        return False

    @runtime_work.tracked("schedule", defer=True)
    def _execute_task(self, task: dict, due_only=False):
        """작업 실행"""
        action_name = task.get("action")
        action_func = self.actions.get(action_name)

        if not action_func:
            self._log(f"알 수 없는 작업: {action_name}")
            return

        # last_run 은 발화 *시작* 시점에 찍는다 — 완료 시점에 찍으면 긴 작업(건강검사 ~5분)
        # 도중 60초 틱이 계속 due 로 보고 재발화해 같은 작업이 하루 3~8회 겹쳤다(실측).
        # 시작 기준이라 interval 기준점이 소요시간만큼 매일 밀리는 드리프트(+4분/일)도 함께 소멸.
        with _SAVE_LOCK:
            current = next((e for e in self.config.get("events", []) if e["id"] == task["id"]), None)
            if current is None or (due_only and not self._should_run_task(current, datetime.now())):
                return None
            from part_references import schedule_view
            if schedule_view(current).get("paused"):
                return None
            task = current
            action_func = self.actions.get(task.get("action"))
            if action_func is None:
                return None
            task["last_run"] = datetime.now().isoformat()
            self._save_config()

        self._log(f"작업 시작: {task.get('title', task.get('name', 'unknown'))}")

        # 호출 통로 기록 (action_health.channel) — 스케줄러 발화. 루프 스레드는 재사용되므로
        # finally 에서 반드시 해제한다. ★위임으로 연 에이전트 런은 도구 스레드가 새로 떠
        # 'agent' 로 읽힘(교차 스레드 전파 미해결 — thread_context 주석 참조).
        try:
            from thread_context import set_call_channel, clear_call_channel
            set_call_channel("scheduler", override=True)
            _chan_set = True
        except Exception:
            _chan_set = False

        try:
            result = action_func(task)

            failed = isinstance(result, dict) and result.get("success") is False
            outcome = f"실패 — {result.get('error') or '알 수 없는 오류'}" if failed else "완료"
            if isinstance(result, dict) and result.get("suspended"):
                outcome = "대기 중"
            if task.get("repeat") == "none":
                task["enabled"] = False
                self._log(f"1회 작업 {outcome}, 비활성화됨: {task.get('title')}")

            self._save_config()
            self._log(f"작업 {outcome}: {task.get('title')}")
            return result

        except Exception as e:
            self._log(f"작업 실패: {task.get('title')} - {str(e)}")
            return None
        finally:
            if _chan_set:
                try:
                    clear_call_channel()
                except Exception:
                    pass

    def explain_run_now(self, task_id: str) -> Optional[str]:
        """run_now 가 못 도는 이유(없으면 None). B54-5: 저장된 action 이 등록된 액션 이름이
        아니면(예: IBL 원문이 그대로 action 에 들어간 옛 이벤트) `_execute_task` 는 로그 한 줄만
        남기고 아무것도 안 했는데 호출자는 "즉시 실행 시작"을 받았다 — 여기서 먼저 말한다."""
        for evt in self.config.get("events", []):
            if evt["id"] != task_id:
                continue
            from part_references import schedule_view
            view = schedule_view(evt)
            if view.get("missing_project"):
                return "예약이 멈춰 있습니다: " + view["missing_project"]
            missing = view.get("missing_actions")
            if missing:
                return "사용할 수 없는 예약 어휘: " + ", ".join(missing)
            action = evt.get("action")
            if not action:
                return "실행 이벤트가 아닙니다(action 없음 — 캘린더 일정). do 에 IBL 문장을 주어 등록하세요."
            if action not in self.actions:
                return (f"알 수 없는 작업 '{str(action)[:60]}' — 등록된 액션: {sorted(self.actions)}. "
                        "IBL 문장은 do 로 주면 run_pipeline 으로 저장됩니다.")
            return None
        return f"이벤트 '{task_id}'를 찾을 수 없습니다."

    def run_task_now(self, task_id: str) -> bool:
        """작업 즉시 실행 — 미등록 액션이면 False(사유는 explain_run_now)."""
        if self.explain_run_now(task_id):
            return False
        for evt in self.config.get("events", []):
            if evt["id"] == task_id and evt.get("action"):
                threading.Thread(
                    target=self._execute_task,
                    args=(evt,),
                    daemon=True
                ).start()
                return True
        return False


# ============ 싱글톤 ============

_calendar_instance: Optional["CalendarManagerBase"] = None  # 합성판이 담기지만 골격 타입으로 표기


# 완성 클래스 슬롯 — calendar_actions(서비스층)가 합성 클래스를 등록한다.
_MANAGER_CLS = None


def register_manager_class(cls) -> None:
    """합성 CalendarManager 등록 (조립 루트 boot_common 경유, 부팅 시 1회)."""
    global _MANAGER_CLS
    _MANAGER_CLS = cls


def get_calendar_manager(log_callback: Callable[[str], None] = None) -> "CalendarManagerBase":
    """CalendarManager 인스턴스 반환 (싱글톤)"""
    global _calendar_instance
    if _calendar_instance is None:
        if _MANAGER_CLS is None:
            raise RuntimeError(
                "CalendarManager 미조립 — 조립 루트가 calendar_actions 를 import "
                "해야 한다 (boot_common.wire_local_subsystems 경유)")
        _calendar_instance = _MANAGER_CLS(log_callback)
    return _calendar_instance
