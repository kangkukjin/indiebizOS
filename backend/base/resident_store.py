"""Resident PC jobs and append-only observations in the existing phone job database."""
import hashlib
import json
import time
import uuid

import phone_jobs


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS resident_tasks (
        id TEXT PRIMARY KEY, device TEXT NOT NULL, generation TEXT NOT NULL,
        request_id TEXT NOT NULL, fingerprint TEXT NOT NULL, summary TEXT NOT NULL,
        created REAL NOT NULL, state TEXT NOT NULL, result TEXT,
        cancel_requested INTEGER NOT NULL DEFAULT 0,
        UNIQUE(device,generation,request_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS resident_events (
        cursor INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT NOT NULL, device TEXT NOT NULL,
        event_id TEXT NOT NULL, kind TEXT NOT NULL, occurred REAL NOT NULL,
        received REAL NOT NULL, payload TEXT NOT NULL, UNIQUE(device,event_id))""")
    db.execute("CREATE INDEX IF NOT EXISTS resident_events_job ON resident_events(job,cursor)")
    db.execute("CREATE INDEX IF NOT EXISTS resident_events_kind ON resident_events(job,kind,cursor)")
    _reconcile(db)


def _reconcile(db):
    """Close the receipt of a command the device never pulled.

    phone_jobs expires a job still queued after JOB_TTL and later drops the row, but
    only the job: the receipt stayed 'queued' with no result, so pending() reported
    the operation as running for good and the cockpit's helper-update button stayed
    disabled (KHJoffice, 2026-10-17: clicked as the PC went down, '교체 중' for days).
    Closed as 'failed' (the one receipt vocabulary) with the reason in the result."""
    rows = db.execute("SELECT t.id,t.device FROM resident_tasks t LEFT JOIN jobs j ON j.id=t.id "
                      "WHERE t.result IS NULL AND t.state='queued' AND (j.id IS NULL OR j.state='expired')").fetchall()
    for row in rows:
        payload = {"error": "expired", "delivered": False}
        db.execute("UPDATE resident_tasks SET state='failed',result=? WHERE id=?",
                   (json.dumps(payload), row["id"]))
        _event(db, row["device"], row["id"], "expired:" + row["id"], "expired", payload)


def _event(db, device, job, event_id, kind, payload, occurred=None):
    now = time.time()
    db.execute("INSERT OR IGNORE INTO resident_events(job,device,event_id,kind,occurred,received,payload) "
               "VALUES(?,?,?,?,?,?,?)", (job, device, event_id, kind, occurred or now, now,
                                          json.dumps(payload, ensure_ascii=False)))


def _attribute(db, device, jid, relation, source):
    """One event per job+origin+relation. A later reference never rewrites the first origin."""
    payload = {"relation": relation, **source}
    key = hashlib.sha256(json.dumps([jid, payload], sort_keys=True, ensure_ascii=False,
                                    default=str).encode()).hexdigest()
    _event(db, device, jid, "attribution:" + key, "attribution", payload)


def submit(rec, command, request_id, owner=None, attribution=None):
    return accept(rec, command, request_id, owner, attribution)["id"]


def accept(rec, command, request_id, owner=None, attribution=None):
    """Create or recover the job and record its origin in the same ledger transaction.

    attribution is execution provenance captured by the calling service (principal,
    central task, conversation turn). It is not authority and never reaches the device:
    the delivered envelope and the idempotency fingerprint are unchanged. A job found
    by its request id is returned as-is; the caller is recorded as 'reused', leaving
    the 'submitted' origin intact. Jobs created before this record stay unattributed."""
    if attribution is not None:
        if not isinstance(attribution, dict) or len(json.dumps(attribution, ensure_ascii=False,
                                                              default=str).encode()) > 4096:
            raise ValueError("invalid_attribution")
        attribution = json.loads(json.dumps(attribution, ensure_ascii=False, default=str))
    reg = rec["registration"]
    if reg["state"] != "active" or reg.get("paused") or rec.get("revoked"):
        raise ValueError("registration_unavailable")
    if not request_id or len(request_id) > 160:
        raise ValueError("request_id_required")
    serialized = json.dumps(command, sort_keys=True, ensure_ascii=False)
    fingerprint = hashlib.sha256(serialized.encode()).hexdigest()
    with phone_jobs._db() as db:
        schema(db)
        old = db.execute("SELECT * FROM resident_tasks WHERE device=? AND generation=? AND request_id=?",
                         (rec["device_id"], reg["generation"], request_id)).fetchone()
        if old:
            if old["fingerprint"] != fingerprint:
                raise ValueError("request_id_conflict")
            jid = old["id"]
            if attribution is not None:
                _attribute(db, rec["device_id"], jid, "reused", attribution)
        else:
            jid = uuid.uuid4().hex
            now = time.time()
            envelope = {**command, "resident": True, "generation": reg["generation"]}
            # Secret stdin and environment are not copied into the history or events.
            summary = {k: v for k, v in command.items() if k not in {"stdin", "env"}}
            db.execute("INSERT INTO jobs(id,device,code,agent,created,updated,state) VALUES(?,?,?,?,?,?,'queued')",
                       (jid, rec["device_id"], json.dumps(envelope, ensure_ascii=False), owner, now, now))
            db.execute("INSERT INTO resident_tasks VALUES(?,?,?,?,?,?,?,'queued',NULL,0)",
                       (jid, rec["device_id"], reg["generation"], request_id, fingerprint,
                        json.dumps(summary, ensure_ascii=False), now))
            _event(db, rec["device_id"], jid, "submitted:" + jid, "queued", summary)
            if attribution is not None:
                _attribute(db, rec["device_id"], jid, "submitted", attribution)
    if not old:
        phone_jobs._wake()
    _watch_situation(rec, jid)
    from execution_signals import job_progress
    _follow_job(rec['device_id'], reg['generation'], jid, old['state'] if old else 'queued', progress=job_progress)
    return {"id": jid, "generation": reg["generation"], "relation": "reused" if old else "submitted"}


def _follow_job(device, generation, jid, state, *, progress=None):
    from execution_signals import capturing, ledger_state
    if capturing(group=True):
        key = ('resident', device, generation, jid)
        ledger_state(key, '장치 작업 ' + jid, state, phone_jobs._db_path(),
                     "SELECT CASE WHEN j.state IN ('expired','unknown') AND t.result IS NULL "
                     "THEN j.state ELSE t.state END FROM resident_tasks t LEFT JOIN jobs j ON j.id=t.id "
                     "WHERE t.device=? AND t.generation=? AND t.id=?", key[1:], progress=progress)


def attributions(job):
    """Recorded origins of one job, oldest first. Empty for jobs older than this record."""
    with phone_jobs._db() as db:
        schema(db)
        rows = db.execute("SELECT payload,occurred FROM resident_events WHERE job=? AND kind='attribution' "
                          "ORDER BY cursor", (job,)).fetchall()
    return [{**json.loads(row["payload"]), "recorded_at": row["occurred"]} for row in rows]


def _watch_situation(rec, jid):
    from execution_situation import current
    situation = current()
    if situation:
        _watch(situation, rec['device_id'], rec['registration']['generation'], jid)


def watch_reference(situation, subject, cursor=None):
    """Keep following a job this conversation already references (carried from a completed turn).

    A local read of the job's own ledger row by device, generation and id: no device is
    contacted and nothing is submitted. Only the receipt is refreshed; a result that was
    already delivered in its own turn is not attached again as new tool output. cursor is
    the ledger position the carried observation was made at: nothing is re-read into the
    turn while the job has not moved past it."""
    if subject.get('kind') == 'resident_job' and all(
            isinstance(subject.get(k), str) and subject[k] for k in ('device', 'generation', 'id')):
        _watch(situation, subject['device'], subject['generation'], subject['id'],
               publish_result=False, known_cursor=cursor)


def _watch(situation, device, generation, jid, *, publish_result=True, known_cursor=None):
    subject = {'kind': 'resident_job', 'device': device, 'generation': generation, 'id': jid}
    import threading
    lock = threading.Lock()
    seen = [None]

    def refresh():
        with lock:
            if not situation.closed:
                read()

    def read():
        with phone_jobs._db() as db:
            row = db.execute('SELECT state,result,summary,request_id FROM resident_tasks WHERE id=? AND device=? AND generation=?',
                             (jid, device, generation)).fetchone()
            event = db.execute("SELECT cursor,occurred,received FROM resident_events WHERE job=? AND device=? "
                               "AND kind!='attribution' ORDER BY cursor DESC LIMIT 1", (jid, device)).fetchone()
        signature = (tuple(row) if row else None, tuple(event) if event else None)
        unmoved = seen[0] is None and known_cursor is not None and event and event['cursor'] == known_cursor
        # A carried reference whose row this ledger cannot read keeps its last observation as it is.
        if signature == seen[0] or unmoved or (row is None and not publish_result):
            seen[0] = signature
            return
        seen[0] = signature
        result = json.loads(row['result']) if row and row['result'] else None
        summary = json.loads(row['summary']) if row else {}
        context = {'device': device, 'generation': generation, 'job_id': jid,
                   'request_id': row['request_id'] if row else None, 'command': summary}
        ref = situation.evidence({**context, 'result': result})
        situation.observe(subject, 'receipt', {'state': row['state'] if row else 'unavailable',
                          'result_observed': result is not None,
                          'request_id': context['request_id'], 'op': summary.get('op'),
                          'cwd': summary.get('cwd')}, source='resident_store:' + jid,
                          source_cursor=event['cursor'] if event else None,
                          observed_at=event['occurred'] if event else None, source_ref=ref)
        if result is not None and situation.on_result and publish_result:
            if summary.get('op') == 'shell' and isinstance(result, dict):
                from preflight_feedback import publish
                report = result.get('diagnostics') or result.get('preflight') or {
                    'phase': 'preflight', 'status': 'unsupported', 'language': 'unknown',
                    'source_hash': jid, 'executed': None, 'items': [], 'total': 0,
                    'coverage': {'syntax': 'helper_did_not_report'}}
                publish(report, {**subject, 'kind': 'remote_command'}, situation=situation)
            situation.on_result({'device': device, 'generation': generation, 'cwd': summary.get('cwd'),
                                 'op': summary.get('op'),
                                 'task_ref': {'kind': 'guestpc', 'task_id': jid},
                                 'result': result}, ref, 'resident:' + jid)
    situation.watch('resident:' + jid, refresh, signal=('resident', device, generation, jid))


def _changed(device, generation, jid):
    from execution_signals import publish, task_changed
    publish(('resident', device, generation, jid))
    task_changed({'kind': 'guestpc', 'task_id': jid})


def find_request(rec, request_id):
    """Recover an existing receipt in the same installation generation."""
    with phone_jobs._db() as db:
        schema(db)
        row = db.execute("SELECT * FROM resident_tasks WHERE device=? AND generation=? AND request_id=?",
                         (rec['device_id'], rec['registration']['generation'], request_id)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out['summary'] = json.loads(out['summary'])
        return out


def observe(rec, events):
    if len(events) > 64:
        raise ValueError("too_many_events")
    acknowledged, changed = [], set()
    with phone_jobs._db() as db:
        schema(db)
        for event in events:
            jid, eid = event.get("job_id", ""), event.get("event_id", "")
            if not eid or len(eid) > 160:
                raise ValueError("invalid_event_id")
            row = db.execute("SELECT * FROM resident_tasks WHERE id=? AND device=? AND generation=?",
                             (jid, rec["device_id"], rec["registration"]["generation"])).fetchone()
            if row is None:
                raise ValueError("job_not_owned")
            kind = event.get("kind")
            if kind not in {"started", "log", "result", "log_gap"}:
                raise ValueError("invalid_event_kind")
            payload = event.get("payload") or {}
            if len(json.dumps(payload).encode()) > (2 * 1024 * 1024 if kind == "result" else 128 * 1024):
                raise ValueError("event_too_large")
            existing = db.execute("SELECT job,kind,payload FROM resident_events WHERE device=? AND event_id=?",
                                  (rec["device_id"], eid)).fetchone()
            if existing:
                if existing["job"] != jid or existing["kind"] != kind or json.loads(existing["payload"]) != payload:
                    raise ValueError("event_id_conflict")
                acknowledged.append(eid)
                continue
            _event(db, rec["device_id"], jid, eid, kind, payload, event.get("occurred_at"))
            if kind == "started" and row["result"] is None:
                db.execute("UPDATE resident_tasks SET state='running' WHERE id=?", (jid,))
            if kind == "result" and row["result"] is None:
                state = ("cancelled" if payload.get("cancelled") else
                         "unknown" if payload.get("unknown") else
                         "failed" if payload.get("timeout") or payload.get("error") or payload.get("exit", 0) != 0 else "succeeded")
                from operation_effects import bind
                bound = bind(payload, device=rec['device_id'], generation=rec['registration']['generation'],
                             job_id=jid, request_id=row['request_id'], received_at=time.time())
                encoded = json.dumps(bound, ensure_ascii=False)
                db.execute("UPDATE resident_tasks SET state=?,result=? WHERE id=?", (state, encoded, jid))
                db.execute("UPDATE jobs SET state='completed',result=?,partial=NULL,updated=? WHERE id=?",
                           (encoded, time.time(), jid))
            if kind in {'result', 'started'}:
                changed.add(jid)
            acknowledged.append(eid)
    for jid in changed:
        _changed(rec['device_id'], rec['registration']['generation'], jid)
    phone_jobs._wake()
    return acknowledged


def undelivered(device, exclude=()):
    """Jobs put into a sync response that the device never acknowledged.

    A response can be written into a connection whose helper already died (its long
    poll outlives it by up to the wait), so 'dispatched' is not receipt. Until any
    device event for the job arrives the task stays 'queued' and every later sync
    offers the job again. The helper keeps a permanent record per job id and ignores
    an id it already holds, so a repeat can never run a command twice."""
    out = []
    with phone_jobs._db() as db:
        schema(db)
        rows = db.execute(
            "SELECT j.id,j.code,j.created,j.agent FROM jobs j JOIN resident_tasks t ON t.id=j.id "
            "WHERE t.device=? AND j.state='dispatched' AND t.state='queued' AND t.cancel_requested=0 "
            "AND t.result IS NULL ORDER BY j.created,j.id", (device,)).fetchall()
        for row in rows:
            if row["id"] in exclude:
                continue
            _event(db, device, row["id"], "redelivered:" + row["id"], "redelivered", {"unconfirmed": True})
            job = {"id": row["id"], "code": row["code"], "ts": row["created"]}
            if row["agent"]:
                job["agent_id"] = row["agent"]
            out.append(job)
    return out


def pending(device, op, settle=0, *, generation=None, screen_only=False):
    """Id of an unfinished task of this operation on the device, or None.

    With settle, a task whose result says the helper is restarting still counts for
    that many seconds: the job is over but its effect (the new helper reporting in)
    is not visible yet."""
    with phone_jobs._db() as db:
        schema(db)
        for row in db.execute("SELECT id,summary FROM resident_tasks WHERE device=? AND (? IS NULL OR generation=?) AND result IS NULL "
                              "AND state IN ('queued','running') ORDER BY created DESC", (device, generation, generation)):
            summary = json.loads(row["summary"])
            if screen_only and not (summary.get("screen_context") or {}).get("uses_screen"):
                continue
            if summary.get("op") == op:
                return row["id"]
        if settle:
            row = db.execute("SELECT e.job,e.payload,t.summary FROM resident_events e JOIN resident_tasks t ON t.id=e.job "
                             "WHERE e.device=? AND (? IS NULL OR t.generation=?) AND e.kind='result' AND e.received>? ORDER BY e.cursor DESC",
                             (device, generation, generation, time.time() - settle)).fetchall()
            for r in row:
                if json.loads(r["summary"]).get("op") == op and json.loads(r["payload"]).get("restarting"):
                    return r["job"]
    return None


def cancel(jid, device=None):
    with phone_jobs._db() as db:
        schema(db)
        row = db.execute("SELECT * FROM resident_tasks WHERE id=?", (jid,)).fetchone()
        if not row or (device and row["device"] != device):
            raise ValueError("job_not_found")
        if row["result"] or row["cancel_requested"]:
            return False
        pending = db.execute("UPDATE jobs SET state='cancelled',updated=? WHERE id=? AND state='queued'",
                             (time.time(), jid)).rowcount
        db.execute("UPDATE resident_tasks SET cancel_requested=1,state=? WHERE id=?",
                   ("cancelled" if pending else "cancel_requested", jid))
        _event(db, row["device"], jid, "cancel:" + jid, "cancel_requested", {"before_delivery": bool(pending)})
    _changed(row['device'], row['generation'], jid)
    phone_jobs._wake()
    return True


def cancellations(device):
    with phone_jobs._db() as db:
        schema(db)
        return [r[0] for r in db.execute("SELECT id FROM resident_tasks WHERE device=? "
                                       "AND cancel_requested=1 AND result IS NULL", (device,))]


def wait_result(job, timeout):
    deadline = time.monotonic() + max(0, timeout)
    while True:
        with phone_jobs._db() as db:
            schema(db)
            task = db.execute("SELECT state,result,device,generation FROM resident_tasks WHERE id=?", (job,)).fetchone()
        if not task:
            return None
        if task["result"] is not None:
            # 같은 호출의 접수 시점보다 반환할 결과와 함께 읽은 판본이 우선한다.
            _follow_job(task['device'], task['generation'], job, task['state'])
            return json.loads(task["result"])
        if task["state"] in {"cancelled", "expired", "unknown"} or time.monotonic() >= deadline:
            return None
        phone_jobs._pause(deadline - time.monotonic())


def history(device=None, job=None, cursor=0, limit=100, *, tail=False, include_images=False):
    limit = int(limit)
    if not 1 <= limit <= 200:
        raise ValueError("limit must be 1..200")
    with phone_jobs._db() as db:
        schema(db)
        where, params = [], []
        if device:
            # 한 하드웨어의 통로 여럿(사용자 세션·관리 서비스)은 목록으로 받아 한 이력으로 읽는다.
            devices = [device] if isinstance(device, str) else list(device)
            where.append("device IN (" + ",".join("?" * len(devices)) + ")")
            params.extend(devices)
        if job:
            where.append("id=?")
            params.append(job)
        clause = " WHERE " + " AND ".join(where) if where else ""
        tasks = [dict(r) for r in db.execute("SELECT * FROM resident_tasks" + clause +
                                            " ORDER BY created DESC LIMIT ?", (*params, limit))]
        for task in tasks:
            task["summary"] = json.loads(task["summary"])
            task["result"] = json.loads(task["result"]) if task["result"] else None
            current = db.execute("SELECT state FROM jobs WHERE id=?", (task["id"],)).fetchone()
            if current and current[0] in {"expired", "unknown"} and task["result"] is None:
                task["state"] = current[0]
            times = {}
            for kind in ("started", "result"):
                event = db.execute("SELECT occurred,received FROM resident_events WHERE job=? AND kind=? "
                                   "ORDER BY cursor LIMIT 1", (task["id"], kind)).fetchone()
                times[kind] = event[0] if event else None
                if kind == "result":
                    # When the hub ingested the authenticated report; occurred is the device's clock.
                    task["result_received_at"] = event[1] if event else None
            latest = db.execute("SELECT MAX(cursor), MAX(CASE WHEN kind!='attribution' THEN occurred END), "
                                "MAX(CASE WHEN kind='log' THEN occurred END) "
                                "FROM resident_events WHERE job=?", (task["id"],)).fetchone()
            task["last_event_cursor"], task["last_event_at"], task["last_progress_at"] = tuple(latest)
            task["started_at"], task["ended_at"] = times["started"], times["result"]
            task["seconds"] = (times["result"] - times["started"]
                               if all(v is not None for v in times.values()) else None)
            task["outcome"] = ("timeout" if (task["result"] or {}).get("timeout")
                               and task["state"] == "failed" else task["state"])
            if not include_images:
                task["result"] = _image_summary(task["result"], task["id"])
            task.pop("fingerprint", None)
        if job and tasks:
            row = tasks[0]
            _follow_job(row['device'], row['generation'], row['id'], row['state'])
        ev_where, ev_params = ["cursor> ?"], [max(0, int(cursor))]
        if device:
            ev_where.append("device IN (" + ",".join("?" * len(devices)) + ")")
            ev_params.extend(devices)
        if job:
            ev_where.append("job=?")
            ev_params.append(job)
        events = [dict(r) for r in db.execute("SELECT * FROM resident_events WHERE " +
                    " AND ".join(ev_where) + (" ORDER BY cursor DESC LIMIT ?" if tail else " ORDER BY cursor LIMIT ?"), (*ev_params, limit))]
        if tail:
            events.reverse()
        for e in events:
            e["payload"] = json.loads(e["payload"])
            if not include_images and e["kind"] == "result":
                e["payload"] = _image_summary(e["payload"], e["job"])
        return {"tasks": tasks, "events": events,
                "cursor": events[-1]["cursor"] if events else int(cursor)}


def _image_summary(result, job):
    """History is an index; full image bytes remain in durable task results."""
    if not isinstance(result, dict) or "b64" not in result:
        return result
    return {**{k: v for k, v in result.items() if k != "b64"},
            "image_omitted": True,
            "image_task_ref": {"kind": "guestpc", "task_id": job}}
