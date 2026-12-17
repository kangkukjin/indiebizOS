"""Durable effect receipts for deterministic continuation of checked programs.

A started receipt without an outcome is deliberately not retryable. The file
lock excludes concurrent resumptions; SQLite FULL commits bracket each effect.
Member contents remain in the existing private session store and its lifecycle.
"""
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from functools import wraps
import uuid
from filelock import FileLock, Timeout
from ibl_v2_ir import Fault, digest, pack


def durable(operation):
    @wraps(operation)
    def wrapped(*args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except (sqlite3.Error, OSError) as exc:
            raise Fault("JOURNAL_IO", "실행 영수증 저장소를 확인할 수 없습니다. 외부 작업을 재시도하지 않습니다.", kind="protocol") from exc
    return wrapped


def runs_root():
    """주인 몸의 실행 영수증 루트 시임(2026-10-04). 런타임 상태 루트 환경변수 INDIEBIZ_RUNTIME_STATE_DIR
    가 있으면 그 아래(자식 프로세스까지 상속되는 회귀 격리 시임, docs/REGRESSION_TESTING.md),
    없으면 base/data/ibl_runs. 시험은 conftest 가 바꾼다."""
    import os
    state = os.environ.get("INDIEBIZ_RUNTIME_STATE_DIR")
    if state:
        return Path(state) / "ibl_runs"
    from runtime_utils import get_base_path
    return get_base_path() / "data/ibl_runs"


def journal_root(project_path):
    import member_runtime
    import principal
    p = principal.current()
    if p.kind == principal.KIND_MEMBER:
        project = (member_runtime.current() or {}).get('program_project')
        if project:
            return Path(project) / 'ibl_runs'
        return member_runtime.private_path("ibl_runs")
    return runs_root() / digest([p.key(), str(Path(project_path).resolve())])


def recorded_file_scope(root, resume):
    """Read only an owned journal's workspace key; ordinary resume validates identity."""
    if not isinstance(resume, dict) or not re.fullmatch('[0-9a-f]{32}', str(resume.get('run_id', ''))):
        return None
    path = Path(root) / (resume['run_id'] + '.sqlite')
    if path.is_symlink() or not path.is_file():
        return None
    try:
        with sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True, timeout=10) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='file_workspace'").fetchone():
                return None
            row = db.execute('SELECT scope FROM file_workspace').fetchone()
            return row[0] if row and isinstance(row[0], str) and re.fullmatch('[0-9a-f]{64}', row[0]) else None
    except sqlite3.Error:
        return None


def recorded_function_refs(root, resume):
    if not isinstance(resume, dict) or not re.fullmatch('[0-9a-f]{32}', str(resume.get('run_id', ''))):
        return None
    path = Path(root) / (resume['run_id'] + '.sqlite')
    if path.is_symlink() or not path.is_file():
        return None
    with sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True, timeout=10) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='function_snapshot'").fetchone():
            return None
        row = db.execute('SELECT refs,access_scope FROM function_snapshot').fetchone()
        if not row or row[1] != receipt_access_scope():
            raise Fault('RESUME_CHANGED', '원래 함수 실행의 접근 범위와 다릅니다.', kind='permission')
        return json.loads(row[0])


def model_reuse_identity(declaration):
    """Configuration and provider code identity; persist hashes, never credentials.

    The declaration guarantees that all prompt/source data are in call arguments.
    Opaque models and tools with hidden file/session inputs must not opt in.
    Include fallback configuration because oneshot can select a fallback provider.
    """
    from runtime_utils import get_base_path
    descriptors = dict(declaration)
    if 'role' in declaration:
        from model_resolver import resolve, resolve_compat_model
        try:
            descriptors['resolved'] = resolve(declaration['role'])
            descriptors['quality'] = resolve('evaluate')
            descriptors['fallbacks'] = [resolve_compat_model(k) for k in ('lightweight', 'system')]
        except (OSError, ValueError):
            return None  # Unknown configuration disables reuse, not the actual model call.
    root = get_base_path() / 'backend'
    paths = [root/'base/model_resolver.py', root/'services/oneshot_facade.py',
             root/'cognition/consciousness_agent.py', root/'ibl/ibl_quality.py']
    paths += sorted((root/'providers').rglob('*.py'))
    return digest({'configuration': descriptors,
                   'code': {str(p.relative_to(root)): digest(p.read_bytes().hex())
                            for p in paths if p.is_file()}})


def call_resources(spec, contract, args, mode, *, allow_bare=None):
    """Resolve a complete declared footprint; None means an unknown resource set."""
    declaration = contract.get(mode + '_resources')
    if not declaration:
        return None
    from ibl_callable_contract import resource_values
    resolved = resource_values(declaration, args, spec.resource_identity,
                               allow_bare=mode != 'write' if allow_bare is None else allow_bare,
                               nested=contract.get('nested_contracts'))
    if resolved is None:
        return None
    resources = []
    for realm, identity in resolved:
        inode = None
        if realm == 'file':
            import member_runtime
            if member_runtime.is_member():
                return None  # A remote body's paths are not the hub's inode namespace.
            from runtime_utils import file_resource_identity
            identity = file_resource_identity(identity)
            try:
                stat = os.stat(identity)
                inode = [stat.st_dev, stat.st_ino]
            except OSError:
                pass
        resources.append([realm, identity, inode])
    return resources


def resource_state(resources):
    """읽기 영수증의 신선도 지문 — 파일 자원의 [경로, 수정 시각 ns, 크기, SHA256].

    고친 프로그램이 `reuse` 로 옛 영수증을 빌릴 때 이 지문이 같을 때만 빌린다(긴문장 33회차 L33-2:
    제자리에서 바뀐 orders.json 을 옛 영수증 값으로 읽어 결과가 조용히 틀렸고 재독 검증도 통과했다).
    읽기 전후 내용 지문을 대조하며 불안정한 원천 영수증은 재사용하지 않는다.
    자원 미상(None)·파일 아닌 realm 은 검증 대상이 아니다(종전과 같다)."""
    if not resources:
        return None
    state = []
    for realm, identity, _inode in resources:
        if realm != 'file':
            continue
        try:
            stat = os.stat(identity)
            import hashlib
            with open(identity, 'rb') as stream:
                content_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
            after = os.stat(identity)
            stable = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size) == (
                after.st_dev, after.st_ino, after.st_mtime_ns, after.st_ctime_ns, after.st_size)
            state.append([identity, stat.st_mtime_ns, stat.st_size, content_hash if stable else None])
        except OSError:
            state.append([identity, None, None, None])
    return state or None


def resources_overlap(reads, writes):
    """Unknown footprints conflict; file ancestors and hard links also overlap."""
    if reads == [] or writes == []:
        return False
    if reads is None or writes is None:
        return True
    from ibl_callable_contract import resource_conflicts
    if resource_conflicts([(r, p) for r, p, _ in reads], [(r, p) for r, p, _ in writes]):
        return True
    for realm, path, inode in reads:
        for other_realm, other_path, other_inode in writes:
            if realm != other_realm:
                continue
            if inode is not None and inode == other_inode:
                return True
    return False


def request_fingerprints(request):
    """Diagnostic dimensions only: persist hashes, never source, arguments or secrets."""
    parts = {key: digest(value) for key, value in request.items()
             if key != 'invocation_dependency'}
    dependency = request.get('invocation_dependency')
    if isinstance(dependency, dict):
        parts.update({f'invocation_dependency.{key}': digest(value)
                      for key, value in dependency.items()
                      if not (key == 'environment_fingerprint' and
                              'environment_metadata_fingerprint' in dependency)})
    elif dependency is not None:
        parts['invocation_dependency'] = digest(dependency)
    return parts


class Journal:
    def __init__(self, root, identity, resume=None, *, repair=None, repair_record=None):
        self.repair, self.repair_record = repair, repair_record
        self.repair_plan, self.node_map, self.part_history = None, {}, None
        self.continuation_sites = set()
        if resume is not None and (not isinstance(resume, dict) or set(resume) != {"run_id"}):
            raise Fault("RESUME_ARGUMENT", "resume에는 반환된 run_id만 지정하세요.", kind="compile")
        self.run_id = resume["run_id"] if resume else uuid.uuid4().hex
        if not isinstance(self.run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", self.run_id):
            raise Fault("RESUME_ARGUMENT", "올바른 run_id가 필요합니다.", kind="compile")
        self.root, self.identity, self.resuming = Path(root), identity, resume is not None
        self.lock = threading.RLock()
        self.db = None
        self.started = False
        self.terminal = False

    def __enter__(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.root / (self.run_id + ".sqlite")
        if path.is_symlink() or (self.resuming and not path.is_file()):
            raise Fault("RESUME_NOT_FOUND", "이 문맥의 실행 기록이 없거나 보존 정책으로 정리되었습니다. 이 핸들로 재개할 수 없습니다.", kind="permission")
        self.file_lock = FileLock(str(path) + ".lock", timeout=0)
        try:
            self.file_lock.acquire()
        except Timeout as exc:
            raise Fault("RESUME_BUSY", "같은 실행이 이미 진행 중입니다.", kind="protocol") from exc
        try:
            if self.resuming and (path.is_symlink() or not path.is_file()):
                raise Fault("RESUME_NOT_FOUND", "기록이 정리되어 재개할 수 없습니다.", kind="permission")
            if not self.resuming:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
            self.db = sqlite3.connect(path, timeout=10, check_same_thread=False)  # cc-ok: begin/finish는 RLock, open/close는 워커 전후 단일 주체
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.executescript("CREATE TABLE IF NOT EXISTS meta(identity TEXT, blocked TEXT);"
                                 "CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY, request TEXT, receipt TEXT);"
                                 "CREATE TABLE IF NOT EXISTS lifecycle(created REAL, updated REAL, ended REAL, status TEXT, reason TEXT);")
            for table, column, declaration in (
                    ('calls', 'reusable', 'INTEGER NOT NULL DEFAULT 0'),
                    ('calls', 'state_change', 'INTEGER NOT NULL DEFAULT 1'),
                    ('calls', 'resources', 'TEXT'),
                    ('calls', 'request_parts', 'TEXT'),
                    ('calls', 'call_info', 'TEXT'),
                    ('calls', 'reuse_exclusion', 'TEXT'),
                    ('lifecycle', 'source_complete', 'INTEGER')):
                if column not in {r[1] for r in self.db.execute(f'PRAGMA table_info({table})')}:
                    self.db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {declaration}')
            old = self.db.execute("SELECT identity,blocked FROM meta").fetchone()
            if self.resuming:
                if self.repair and old is not None and not old[1]:
                    from ibl_v2_repair import activate
                    activate(self, self.repair, self.repair_record, self.identity)
                    old = self.db.execute("SELECT identity,blocked FROM meta").fetchone()
                if old is None or old[0] != self.identity:
                    raise Fault("RESUME_CHANGED", "소스·입력·함수·도구 구현·권한이 원래 실행과 다릅니다.", kind="protocol")
                if old[1]:
                    raise Fault("RESUME_CLEANED_UP", old[1], kind="protocol")
            else:
                self.db.execute("INSERT INTO meta VALUES(?,NULL)", (self.identity,))
                self.db.commit()
            if self.resuming and self.db.execute("SELECT 1 FROM sqlite_master WHERE name='repair_snapshot'").fetchone():
                record = json.loads(self.db.execute('SELECT record FROM repair_snapshot').fetchone()[0])
                self.node_map = record.get('node_map', {})
                from ibl_v2_repair import continuation_sites
                self.continuation_sites = continuation_sites(record)
                self.part_history = record.get('part_history')
                if self.part_history:
                    from ibl_v2_part_impact import inheritance
                    inheritance(self.db, record, record)
            now = time.time()
            if not self.db.execute('SELECT 1 FROM lifecycle').fetchone():
                self.db.execute('INSERT INTO lifecycle(created,updated,ended,status,reason) VALUES(?,?,NULL,?,NULL)',
                                (path.stat().st_mtime if self.resuming else now, now, 'running'))
            self.db.execute("UPDATE lifecycle SET updated=?, ended=NULL, status='running', reason=NULL, source_complete=NULL", (now,))
            self.db.commit()
            self.started = True
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *exc):
        try:
            if self.db is not None:
                try:
                    if self.started and not self.terminal:
                        self.complete({'success': False, 'error': '실행이 종료되었으나 최종 결과가 없습니다.'})
                finally:
                    self.db.close()
        finally:
            self.file_lock.release()

    def announce(self, plan_hash):
        # Publish the handle before the first effect. A lost final HTTP response
        # can recover it through the existing ticket/trajectory, without rerun.
        import member_runtime
        if member_runtime.is_member():
            return
        data = {"edition": 2, "resume": {"run_id": self.run_id}, "plan_hash": plan_hash}
        if getattr(self, "control", None):
            data["task_ref"] = self.control["task_ref"]
        try:
            # 표면 티켓은 아직 집히기 전이다(claim 은 Runtime._run) — 소유 슬롯이 비었으면 이 실행은 바깥 실행 안에서
            # 도는 것이라 바깥 티켓에 내 손잡이를 쓰지 않는다. 종전의 progress_ticket 읽기는 이 시점엔 항상 None 이어서
            # 손잡이가 티켓에 닿은 적이 없었다(2026-10-27, 99회차 수리 중 확인). 뒤따르는 좌표 신고는 손잡이를
            # 보존한다(spill.ticket_progress 병합) — 끊긴 표면이 running 회수에서 run_id 를 되찾는 통로.
            from thread_context import get_surface_ticket
            from common.spill import ticket_progress
            ticket = get_surface_ticket()
            if ticket:
                ticket_progress(ticket, data)
            from episode_logger import record_trajectory_event
            record_trajectory_event("ibl.checkpoint", data)
        except Exception:
            pass  # The SQLite receipt remains authoritative.

    @durable
    def begin(self, call_id, request_hash, cleanup=False, *, reusable=False, state_change=True,
              resources=None, request_parts=None, call_info=None, iteration_sites=(), source_node=None):
        with self.lock:
            row = self.db.execute("SELECT request,receipt,request_parts FROM calls WHERE id=?", (call_id,)).fetchone()
            if row:
                from ibl_v2_repair import inherited_request
                inherited = bool(self.node_map) and inherited_request(
                    json.loads(row[2]) if row[2] else None, request_parts)
                if row[0] != request_hash and not inherited:
                    before = json.loads(row[2]) if row[2] else None
                    changes = ({key: {'before': before.get(key), 'after': request_parts.get(key)}
                                for key in sorted(set(before) | set(request_parts))
                                if before.get(key) != request_parts.get(key)}
                               if before is not None and request_parts is not None else {})
                    raise Fault("RESUME_DIVERGED", "기록된 호출의 인자·코드·실행 환경 지문이 달라졌습니다.",
                                kind="protocol", details={
                                    'run_id': self.run_id, 'call_id': call_id,
                                    'changed': list(changes), 'fingerprints': changes,
                                    'dimensions_known': before is not None and request_parts is not None,
                                    'hint': '이 실행은 재개하지 않습니다. 완료된 결과나 실패 인자 참조를 회수해 '
                                            '필요한 부분만 새 실행으로 요청하세요. 효과 불명 호출은 먼저 확인하세요.'})
                if row[1] is None:
                    raise Fault("EFFECT_UNCERTAIN", "외부 작업의 완료를 확인할 수 없습니다. 영수증을 확인하기 전에는 재실행하지 않습니다.",
                                kind="protocol", details={"run_id": self.run_id, "call_id": call_id})
                receipt = json.loads(row[1])
                if receipt.get('suspended'):
                    # No tool effect occurred at this boundary. Before retrying,
                    # restore the uncertain marker in case this worker dies.
                    self.db.execute('UPDATE calls SET receipt=NULL WHERE id=?', (call_id,))
                    self.db.commit()
                    return None
                return receipt
            if self.part_history or (self.node_map and not any(
                    (loop, source_node) in self.continuation_sites for loop in iteration_sites)):
                raise Fault('REPAIR_DIVERGED', '수정 계승 중 원 실행에 없는 외부 호출을 만났습니다. 새 효과를 시작하지 않습니다.', kind='protocol')
            if cleanup:
                self.db.execute("UPDATE meta SET blocked=?", ("취소·예산 중단 후 finally가 외부 정리를 시작했습니다. 같은 실행의 재개는 허용하지 않습니다.",))
            # Invalidate reads that preceded this mutation, including unfinished
            # parallel reads. A read overlapping an in-flight mutation is also unsafe.
            if state_change:
                for old_id, footprint in self.db.execute('SELECT id,resources FROM calls WHERE reusable=1').fetchall():
                    if resources_overlap(json.loads(footprint) if footprint else None, resources):
                        reason = 'unknown_write_resources' if resources is None else 'overlapping_write'
                        self.db.execute('UPDATE calls SET reusable=0,reuse_exclusion=? WHERE id=?',
                                        (json.dumps({'reason': reason, 'write_call_id': call_id}), old_id))
            pending_write = next(((wid, json.loads(raw) if raw else None)
                                  for wid, raw in self.db.execute(
                                      'SELECT id,resources FROM calls WHERE state_change=1 AND receipt IS NULL')
                                  if resources_overlap(resources, json.loads(raw) if raw else None)), None)
            exclusion = ({'reason': 'unknown_write_resources' if pending_write[1] is None else 'overlapping_write',
                          'write_call_id': pending_write[0]} if reusable and pending_write else None)
            self.db.execute("INSERT INTO calls(id,request,receipt,reusable,state_change,resources,request_parts,call_info,reuse_exclusion) VALUES(?,?,NULL,?,?,?,?,?,?)",
                            (call_id, request_hash, int(reusable and not pending_write), int(state_change),
                             json.dumps(resources), json.dumps(request_parts) if request_parts is not None else None,
                             json.dumps(call_info), json.dumps(exclusion) if exclusion else None))
            self.db.execute("UPDATE lifecycle SET updated=?", (time.time(),))
            self.db.commit()
            return None

    @durable
    def finish(self, call_id, receipt):
        with self.lock:
            self.db.execute("UPDATE calls SET receipt=? WHERE id=?", (json.dumps(receipt, ensure_ascii=False), call_id))
            self.db.execute("UPDATE lifecycle SET updated=?", (time.time(),))
            self.db.commit()

    @durable
    def complete(self, result):
        with self.lock:
            blocked = self.db.execute("SELECT blocked FROM meta").fetchone()[0]
            uncertain = self.db.execute("SELECT COUNT(*) FROM calls WHERE receipt IS NULL").fetchone()[0]
            pending = self.db.execute("SELECT COUNT(*) FROM calls WHERE json_extract(receipt,'$.suspended')=1").fetchone()[0]
            # 호출 없이 생긴 대기(행 결과의 합류 보류)도 중단이다 — 영수증 수만 세면 '중단됨(interrupted)'으로 적혔다.
            pending = pending or (result.get('diagnostic') or {}).get('code') == 'PART_PENDING'
            status = "uncertain" if uncertain else "blocked" if blocked else "suspended" if pending else "completed" if result.get("success") else "interrupted"
            source = result.get('source_complete')
            self.db.execute("UPDATE lifecycle SET updated=?, ended=?, status=?, reason=?, source_complete=?",
                            (time.time(), time.time(), status, blocked or result.get("error"),
                             int(source) if type(source) is bool else None))
            self.db.commit()
            self.terminal = True
            return status

    def reuse_summary(self):
        with self.lock:
            safe = self.db.execute("SELECT COUNT(*) FROM calls WHERE reusable=1 AND receipt IS NOT NULL AND json_type(receipt,'$.value') IS NOT NULL AND COALESCE(json_extract(receipt,'$.reuse_disabled'),0)=0").fetchone()[0]
            changed = self.db.execute('SELECT 1 FROM calls WHERE state_change=1 LIMIT 1').fetchone()
            groups = self.db.execute(
                "SELECT COUNT(*) FROM calls WHERE reusable=1 AND receipt IS NOT NULL "
                "AND json_type(receipt,'$.value') IS NOT NULL "
                "AND json_type(receipt,'$.model_identity') IS NOT NULL "
                "AND COALESCE(json_extract(receipt,'$.reuse_disabled'),0)=0 "
                "GROUP BY json_extract(receipt,'$.reuse_key')").fetchall()
            exclusions = self.db.execute(
                "SELECT c.reuse_exclusion,w.call_info,COUNT(*) FROM calls c "
                "LEFT JOIN calls w ON w.id=json_extract(c.reuse_exclusion,'$.write_call_id') "
                "WHERE c.reuse_exclusion IS NOT NULL GROUP BY c.reuse_exclusion,w.call_info "
                "ORDER BY MIN(c.rowid)").fetchall()
        excluded = [{**json.loads(reason), **((json.loads(info) if info else None) or {}),
                     'excluded_calls': count} for reason, info, count in exclusions]
        models = sum(count == 1 for (count,) in groups)
        return {'read_calls': safe - sum(count for (count,) in groups),
                **({'model_calls': models} if models else {}),
                'state_change_possible': bool(changed),
                **({'read_exclusions': excluded[:20], 'read_exclusions_total': len(excluded)}
                   if excluded else {})}


def identity(plan, inputs, project_path, agent_id, *, input_evidence=None, policy=None):
    import principal
    import member_runtime
    from thread_context import get_allowed_nodes
    p, state = principal.current(), member_runtime.current() or {}
    allowed = get_allowed_nodes()
    # 권한은 순서 없는 내부 메타데이터다. None(무제한)과 빈 집합은 구분한다.
    allowed = None if allowed is None else sorted(set(allowed))
    return digest({"protocol": "ibl-resume/1", "plan": plan.fingerprint, "inputs": pack(inputs),
                   **({"policy": policy} if policy else {}),
                   **({"input_evidence": input_evidence} if input_evidence else {}),
                   "project": str(Path(project_path).resolve()), "agent": agent_id,
                   "principal": [p.key(), p.device_id, p.level], "allowed": allowed,
                   "member_task": state.get("local_task_id"), "member_policy": state.get("policy")})


def inspect_run(root, run_id):
    """Read only scoped metadata; never return inputs, values or receipt bodies."""
    if not isinstance(run_id, str) or not re.fullmatch(r'[0-9a-f]{32}', run_id):
        raise Fault('RESUME_ARGUMENT', '올바른 run_id가 필요합니다.', kind='compile')
    path = Path(root) / (run_id + '.sqlite')
    if path.is_symlink() or not path.is_file():
        return {'run_id': run_id, 'status': 'unavailable', 'resumable': False,
                'reason': '기록이 없거나 보존 정책으로 정리되었습니다.'}
    lock = FileLock(str(path) + '.lock', timeout=0)
    busy = False
    try:
        lock.acquire()
    except Timeout:
        busy = True
    try:
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=10) as db:
            db.execute('BEGIN')
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            life = db.execute('SELECT created,updated,ended,status,reason FROM lifecycle').fetchone() if 'lifecycle' in tables else None
            counts = db.execute('SELECT COUNT(*),SUM(receipt IS NULL) FROM calls').fetchone()
            last = db.execute('SELECT id FROM calls WHERE receipt IS NOT NULL ORDER BY rowid DESC LIMIT 1').fetchone()
            blocked = db.execute('SELECT blocked FROM meta').fetchone()
            source = (db.execute('SELECT source_complete FROM lifecycle').fetchone()
                      if 'lifecycle' in tables and 'source_complete' in
                      {r[1] for r in db.execute('PRAGMA table_info(lifecycle)')} else None)
        status = life[3] if life else 'interrupted'
        if busy:
            status = 'running'
        elif counts[1]:
            status = 'uncertain'
        elif blocked and blocked[0]:
            status = 'blocked'
        elif status == 'running':
            status = 'interrupted'
        return {'run_id': run_id, 'status': status, 'locked': busy,
                'source_complete': bool(source[0]) if source and source[0] is not None else None,
                'created_at': life[0] if life else None, 'updated_at': life[1] if life else None,
                'ended_at': life[2] if life else None, 'calls': counts[0], 'uncertain_calls': counts[1] or 0,
                'last_checkpoint': last[0] if last else None, 'reason': life[4] if life else None,
                'resumable': status in {'completed', 'interrupted'},
                'note': '재개는 원 소스·입력·의존성·권한의 일치를 다시 검사합니다.'}
    finally:
        if not busy:
            lock.release()


@durable
def validate_resume(root, resume, expected_identity):
    """Check a resume handle without entering or resetting the journal."""
    journal = Journal(root, expected_identity, resume)
    path = Path(root) / (journal.run_id + '.sqlite')
    if path.is_symlink() or not path.is_file():
        raise Fault('RESUME_NOT_FOUND', '현재 문맥의 실행 기록이 없습니다.', kind='permission')
    try:
        with FileLock(str(path) + '.lock', timeout=0):
            with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=10) as db:
                row = db.execute('SELECT identity,blocked FROM meta').fetchone()
            if not row or row[0] != expected_identity:
                raise Fault('RESUME_CHANGED', '원 실행의 소스·입력·의존성·권한과 다릅니다.', kind='protocol')
            if row[1]:
                raise Fault('RESUME_CLEANED_UP', row[1], kind='protocol')
    except Timeout as exc:
        raise Fault('RESUME_BUSY', '같은 실행이 진행 중입니다.', kind='protocol') from exc


def reusable_receipts(root, run_id):
    """편집한 프로그램이 재사용할 후보: 이 문맥(주체·프로젝트)의 지난 실행이 남긴 완료 영수증, reuse_key 별.

    값을 돌려주지 않는다 — 실행기가 액션·인자·구현 지문이 맞고 읽기 또는 명시된 모델 효과인 호출에서만 꺼내 쓴다.
    진행 중(잠금)인 실행은 반쯤 쓴 상태를 빌려주지 않도록 거절한다. 옛 영수증(reuse_key 없음)은 후보가 아니다."""
    if not isinstance(run_id, str) or not re.fullmatch(r'[0-9a-f]{32}', run_id):
        raise Fault('REUSE_ARGUMENT', '올바른 run_id가 필요합니다.', kind='compile')
    path = Path(root) / (run_id + '.sqlite')
    if path.is_symlink() or not path.is_file():
        raise Fault('REUSE_NOT_FOUND', '이 문맥의 실행 기록이 없거나 보존 정책으로 정리되었습니다. 이 핸들의 영수증을 재사용할 수 없습니다.', kind='permission')
    lock = FileLock(str(path) + '.lock', timeout=0)
    try:
        lock.acquire()
    except Timeout as exc:
        raise Fault('REUSE_BUSY', '같은 실행이 아직 진행 중입니다. 끝난 뒤 재사용하세요.', kind='protocol') from exc
    try:
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=10) as db:
            # Old journals lack the mutation ordering evidence: do not guess.
            if 'reusable' not in {r[1] for r in db.execute('PRAGMA table_info(calls)')}:
                return {}
            rows = db.execute('SELECT receipt FROM calls WHERE reusable=1 AND receipt IS NOT NULL ORDER BY rowid').fetchall()
    except sqlite3.Error as exc:
        raise Fault('JOURNAL_IO', '실행 영수증 저장소를 읽을 수 없습니다.', kind='protocol') from exc
    finally:
        lock.release()
    scope = receipt_access_scope()
    out, ambiguous_models = {}, set()
    for (raw,) in rows:
        try:
            receipt = json.loads(raw)
        except ValueError:
            continue
        if isinstance(receipt, dict) and 'value' in receipt and receipt.get('reuse_key') and not receipt.get('reuse_disabled'):
            # 검사 뒤에 주체·허용 노드가 바뀌어도 다른 범위에서 생성한 값은 빌리지 않는다.
            if receipt.get('access_scope', scope) != scope:
                continue
            key = receipt['reuse_key']
            if key in out and receipt.get('model_identity'):
                ambiguous_models.add(key)
            out.setdefault(key, receipt)
    return {key: value for key, value in out.items() if key not in ambiguous_models}


def migrate_completed_runs(root, *, backup_dir=None):
    """Repair old normal returns mislabelled interrupted; default is a dry run.

    Back up each qualifying SQLite under the caller's backup directory before
    changing metadata. Unknown effects, blocked runs and actual failures stay intact.
    """
    result = {'candidates': 0, 'updated': 0, 'skipped': 0}
    for path in Path(root).glob('*.sqlite'):
        if path.is_symlink() or not re.fullmatch(r'[0-9a-f]{32}', path.stem):
            continue
        try:
            with FileLock(str(path) + '.lock', timeout=0):
                with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=10) as db:
                    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    if not {'lifecycle', 'calls', 'meta'} <= tables:
                        continue
                    life = db.execute('SELECT ended,status,reason FROM lifecycle').fetchone()
                    if not life or life[0] is None or life[1] != 'interrupted' or life[2] is not None:
                        continue
                    meta = db.execute('SELECT blocked FROM meta').fetchone()
                    if (meta is None or meta[0] or
                            db.execute('SELECT 1 FROM calls WHERE receipt IS NULL LIMIT 1').fetchone()):
                        continue
                    result['candidates'] += 1
                    if backup_dir is None:
                        continue
                    saved = Path(backup_dir) / path.name
                    saved.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    fd = os.open(saved, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    os.close(fd)
                    with sqlite3.connect(saved, timeout=10) as backup:
                        db.backup(backup)
                with sqlite3.connect(path, timeout=10) as db:
                    if 'source_complete' not in {r[1] for r in db.execute('PRAGMA table_info(lifecycle)')}:
                        db.execute('ALTER TABLE lifecycle ADD COLUMN source_complete INTEGER')
                    db.execute("UPDATE lifecycle SET status='completed', source_complete=0 WHERE status='interrupted' AND reason IS NULL AND ended IS NOT NULL")
                result['updated'] += 1
        except (Timeout, OSError, sqlite3.Error):
            result['skipped'] += 1
    return result


def cleanup_runs(root, *, now=None, retention_days=30, max_bytes=512*1024*1024):
    """Prune completed receipts only, oldest first. Protected data may exceed cap."""
    now = time.time() if now is None else now
    root = Path(root)
    rows, total, removed = [], 0, 0
    for path in root.glob('*.sqlite'):
        if path.is_symlink() or not re.fullmatch(r'[0-9a-f]{32}', path.stem):
            continue
        size = path.stat().st_size
        total += size
        try:
            state = inspect_run(root, path.stem)
        except (sqlite3.Error, OSError):
            continue  # Unreadable is not known complete.
        if state['status'] == 'completed' and state['ended_at'] is not None:
            rows.append((state['ended_at'], path, size))
    for ended, path, size in sorted(rows):
        if now-ended < retention_days*86400 and total <= max_bytes:
            continue
        lock = FileLock(str(path)+'.lock', timeout=0)
        try:
            with lock:
                if not path.is_file() or path.is_symlink():
                    continue
                with sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=10) as db:
                    status = db.execute('SELECT status FROM lifecycle').fetchone()[0]
                    uncertain = db.execute('SELECT COUNT(*) FROM calls WHERE receipt IS NULL').fetchone()[0]
                    blocked = db.execute('SELECT blocked FROM meta').fetchone()[0]
                if status != 'completed' or uncertain or blocked:
                    continue
                path.unlink()
                # Keep the empty lock inode: removing it races another waiter.
                removed += 1
                total -= size
        except (Timeout, sqlite3.Error, OSError):
            continue
    return {'removed': removed, 'remaining_bytes': total, 'over_capacity': total > max_bytes,
            'retention_days': retention_days, 'max_bytes': max_bytes}


def maintain_owner_runs():
    import principal
    if not principal.is_owner():
        return {'skipped': 'private-session-lifecycle'}
    root = runs_root()
    return {p.name: cleanup_runs(p) for p in root.iterdir() if p.is_dir() and not p.is_symlink()} if root.exists() else {}


def receipt_access_scope():
    """영수증 값 조회 권한. 같은 몸이어도 다른 행위자/노드 권한의 값은 열지 않는다."""
    import principal
    from thread_context import get_current_agent_id, get_allowed_nodes
    p = principal.current()
    allowed = get_allowed_nodes()
    return digest([p.key(), p.device_id, p.level, get_current_agent_id(),
                   sorted(set(allowed)) if allowed is not None else None])


def receipt_value(root, ref):
    """현재 주체·프로젝트 루트의 완료 영수증만 조회. 실패/만료는 값으로 위장하지 않는다."""
    from ibl_v2_ir import unpack
    if (not isinstance(ref, dict) or set(ref) != {"run_id", "call_id"}
            or not re.fullmatch(r"[0-9a-f]{32}", str(ref.get("run_id", "")))
            or not re.fullmatch(r"[0-9a-f]{64}", str(ref.get("call_id", "")))):
        return {"available": False, "reason": "invalid_reference"}
    path = Path(root) / (ref["run_id"] + ".sqlite")
    if path.is_symlink() or not path.is_file():
        return {"available": False, "reason": "receipt_missing"}
    try:
        with sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True, timeout=10) as db:
            row = db.execute("SELECT receipt FROM calls WHERE id=?", (ref["call_id"],)).fetchone()
        receipt = json.loads(row[0]) if row and row[0] else {}
        if receipt.get("access_scope") != receipt_access_scope():
            return {"available": False, "reason": "receipt_scope_mismatch"}
        if "value" not in receipt:
            return {"available": False, "reason": "receipt_unsettled"}
        return {"available": True, "value": unpack(receipt["value"]),
                "action": receipt.get("action"), "producer": receipt.get("producer")}
    except (sqlite3.Error, ValueError, OSError):
        return {"available": False, "reason": "receipt_unreadable"}
