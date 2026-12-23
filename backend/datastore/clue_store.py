"""IndieBiz OS의 단일 지식 원장. 생성 경위는 본문·검색 색인과 분리한다."""
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
import json
from pathlib import Path
import time
import sqlite3

import clue_index
from clue_events import (CLAIMS, Refused, dependencies, digest, effective, encode, now,
                         project, request, require, result, sources, uid, validate)


@dataclass(frozen=True)
class Origin:
    """서비스가 묶은 경험의 주체와 기록 실행자. 발언자·개인 대상은 확인한 경우만 지정."""
    creator: str
    executor: str
    speaker: str = ""
    subject: str = ""
    # 자동 업무의 출처는 사람의 신원, 단서 본문, 공유 범위와 분리한다.
    work_kind: str = ""
    work_task: str = ""
    delegators: tuple = ()

    @property
    def reader(self):
        # 자동 업무는 생성자 개인 권한을 상속하지 않는다.
        return self if self.work_kind else self.creator

    def __post_init__(self):
        if self.work_kind:
            require(self.work_kind in ("scheduler", "delegation") and self.work_task and not self.speaker)
            require(all(isinstance(v, str) and v for v in self.delegators))
        require(self.creator and self.executor and all(isinstance(v, str) and len(v) <= 256
                for v in (self.creator, self.executor, self.speaker, self.subject)), "unavailable")


class _Connection(sqlite3.Connection):
    """커밋한 판본만 캐시에서 폐기하기 위해 갱신된 낱장을 연결별로 모은다."""
    changed = None


class ClueStore:
    """학습 입력은 생산자가 재사용 가능한 것으로 확인한 사건과 근거 참조에 한정한다."""

    def __init__(self, path, semantic=None, *, relations=True):
        self.path = Path(path)
        self.semantic = semantic
        self.relations = relations

    @contextmanager
    def transaction(self, write=False, *, deadline=None):
        require(not self.path.is_symlink(), "unavailable")
        if not self.path.exists():
            require(write, "uninitialized")
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        timeout = 2 if deadline is None else max(0, deadline - time.monotonic())
        with closing(sqlite3.connect(self.path, timeout=timeout, factory=_Connection)) as db:
            if deadline is not None:
                db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 2000)
            db.row_factory = sqlite3.Row
            if not db.execute("PRAGMA user_version").fetchone()[0]:
                require(write, "uninitialized")
                db.executescript("BEGIN IMMEDIATE;\n" + clue_index.SCHEMA + "\nPRAGMA user_version=1;COMMIT;")
            require(db.execute("PRAGMA user_version").fetchone()[0] == 1, "incompatible")
            if write:
                db.changed = set()
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
            if db.changed:
                from clue_vectors import invalidate
                invalidate(self.path, db.changed)

    @staticmethod
    def _audience(db, reader):
        """해당 연결에서 검색 순위·이웃·직접 조회 모두 같은 자료 범위를 본다."""
        db.execute("CREATE TEMP TABLE audience(prefix TEXT)")
        db.execute("CREATE TEMP TABLE work_visible(id TEXT PRIMARY KEY)")
        if isinstance(reader, Origin):
            require(reader.work_kind, "unavailable")
            # read는 지난 판본까지 싣는다. 모든 사건이 같은 실행에 귀속된 낱장만 허용한다.
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_origin'").fetchone():
                db.execute("""INSERT INTO work_visible
                    SELECT n.id FROM main.node n JOIN event e ON e.node=n.id
                    LEFT JOIN work_origin w ON w.node=e.node AND w.key=e.key
                        AND w.creator=? AND w.executor=? AND w.task=? AND w.kind=? AND w.delegators=?
                    WHERE instr(n.identity,?)=1
                    GROUP BY n.id HAVING count(*)=count(w.key)""",
                           (reader.creator, reader.executor, reader.work_task, reader.work_kind,
                            encode(list(reader.delegators)), "private/" + digest(reader.creator.encode()) + "/"))
        elif reader:
            db.execute("INSERT INTO audience VALUES(?)", ("private/" + digest(reader.encode()) + "/",))
        db.execute("""CREATE TEMP VIEW visible AS SELECT * FROM main.node
                      WHERE identity IS NULL OR identity NOT GLOB 'private/*'
                      OR id IN (SELECT id FROM work_visible)
                      OR EXISTS(SELECT 1 FROM audience WHERE instr(identity, prefix)=1)""")
        # 과거 저장분에도 보이지 않는 필수 전제의 참조가 섞이면 그 파생 낱장을 감춘다.
        db.execute("""CREATE TEMP VIEW node AS
            WITH RECURSIVE hidden(id) AS (
                SELECT d.node FROM dependency d JOIN visible v ON v.id=d.node
                LEFT JOIN visible parent ON parent.id=d.parent WHERE parent.id IS NULL
                UNION SELECT d.node FROM dependency d JOIN hidden h ON h.id=d.parent
            ) SELECT * FROM visible WHERE id NOT IN (SELECT id FROM hidden)""")
        db.execute("""CREATE TEMP VIEW posting AS SELECT p.* FROM main.posting p
                      JOIN temp.node n ON n.id=p.node""")

    def _search(self, q, reader, *, exclude="", limit=4, automatic=False):
        deadline = time.monotonic() + 0.5
        rows, status = (), "off"
        if automatic:
            # 정확 일치와 이미 확인된 직접 전제는 의미 계산 없이 바로 돌려준다.
            try:
                with self.transaction(deadline=deadline) as db:
                    self._audience(db, reader)
                    first, resolved = clue_index.search(db, q["query"], relations=self.relations, fast_path=True)
            except sqlite3.OperationalError:
                if time.monotonic() < deadline:
                    raise
                return result(complete=False, semantic_status="budget", warnings=["search_budget"])
            if resolved:
                return first
            if time.monotonic() + .15 >= deadline:
                first.update(semantic_status="budget", complete=False, warnings=["semantic_budget"])
                return first
        if automatic or q.get("mode") == "hybrid":
            status = "unsupported"
            if self.semantic is not None:
                try:
                    rows, status = self.semantic.lookup(self, reader, q["query"], exclude)
                except Exception:
                    rows, status = (), "failed"
        # 추론이 끝난 뒤 같은 읽기 거래에서 판본과 전제, 현재 독자를 다시 확인한다.
        try:
            with self.transaction(deadline=deadline) as db:
                self._audience(db, reader)
                return clue_index.search(db, q["query"], exclude=exclude, limit=limit,
                                         semantic_rows=rows, status=status, relations=self.relations and not exclude)
        except sqlite3.OperationalError:
            if time.monotonic() < deadline:
                raise
            return result(complete=False, semantic_status="budget", warnings=["search_budget"])

    def call(self, raw, *, origin=None, verified=None, reader="", automatic=False):
        """조회가 기본이다. verified는 모델 인자 밖에서 공급한 이번 관측의 불투명 참조 집합."""
        try:
            q = request(raw)
            op = q["op"]
            writing = op in ("capture", "append")
            if writing:
                require(isinstance(origin, Origin) and verified is not None, "unavailable")
                e = validate(q["entry"], op == "capture")
                require(set(sources(e)) <= set(verified), "unverified")
            if op == "search":
                return self._search(q, reader, automatic=automatic)
            with self.transaction(writing) as db:
                if not writing:
                    self._audience(db, reader)
                if op == "receipt":
                    return self.receipt(db, q["operation"], q.get("id", ""), q["key"])
                if writing:
                    answer = self._write(db, q, e, origin)
                else:
                    row = self.node(db, q["id"])
                    k = q.get("event_key")
                    if k:
                        self.event(db, row["id"], k, active=False)
                    if op == "read":
                        answer = clue_index.read(db, row, k, q.get("cursor"))
                        if (automatic and isinstance(reader, str) and reader and
                                (row["identity"] or "").startswith("private/" + digest(reader.encode()) + "/")
                                and row["state"] in ("active", "conflict")):
                            answer["_private_read"] = True
                        return answer
                    return clue_index.expand(db, row["id"], k, q.get("query", ""))
            if op == "capture":
                try:
                    related = dict(query=" ".join([e["title"], e["text"], *e.get("cues", [])]),
                                   mode=q.get("mode", "lexical"))
                    answer.update(self._search(related, origin.creator, exclude=answer["id"], limit=3))
                except (Refused, OSError, sqlite3.Error):
                    answer.update(complete=False, warnings=["related_unavailable"])
            return answer
        except Refused as exc:
            return result(exc.status, saved=False, **exc.detail)
        except (TypeError, ValueError, RecursionError, OverflowError):
            return result("invalid", saved=False)
        except (OSError, sqlite3.Error):
            return result("unknown")

    @staticmethod
    def node(db, node):
        row = db.execute("SELECT * FROM node WHERE id=?", (node,)).fetchone()
        require(row, "unavailable")
        return row

    @staticmethod
    def event(db, node, k, active=True):
        row = db.execute("SELECT * FROM event WHERE node=? AND key=?", (node, k)).fetchone()
        require(row, "unavailable")
        if active:
            require(row["state"] in ("active", "duplicate", "conflict"), "needs_review")
        return effective(json.loads(row["payload"]))

    def receipt(self, db, op, target, key, fingerprint=None):
        record = db.execute("SELECT * FROM receipt WHERE operation=? AND target=? AND key=?",
                            (op, target, key)).fetchone()
        if not record:
            return result("absent", saved=False, complete=True)
        require(fingerprint is None or record["input_hash"] == fingerprint, "key_conflict")
        n = self.node(db, record["node"])
        return result("found" if fingerprint is None else "ok", saved=True, indexed=True,
                      complete=True, event_key=key, id=n["id"], revision=n["revision"],
                      summary_stale=bool(n["summary_stale"]))

    @staticmethod
    def _check_scope(db, node, target):
        def scope(n):
            identity = ClueStore.node(db, n)["identity"] or ""
            return identity.split("/", 2)[1] if identity.startswith("private/") else ""
        parent = scope(target)
        require(not parent or parent == scope(node), "unavailable")

    def check(self, db, node, entry):
        kind = entry["kind"]
        e = entry.get("replacement", entry)
        if kind == "revise":
            target = self.event(db, node, entry["target_key"], active=False)
            require(target["kind"] not in ("retire", "revise"))
            require(not db.execute("SELECT 1 FROM event WHERE node=? AND key=? AND state='revised'",
                                   (node, entry["target_key"])).fetchone())
        for ref in e.get("premises", []):
            if "id" in ref:
                parent = self.node(db, ref["id"])
                require(parent["revision"] == ref["revision"], "stale_premise")
                require(parent["state"] != "retired", "needs_review")
                require((ref["id"], ref["event_key"]) != (node, entry.get("target_key")))
        for parent, basis in dependencies(node, entry):
            self._check_scope(db, node, parent)
            require(self.event(db, parent, basis)["kind"] in CLAIMS, "invalid_basis")
        for name in ("to", "successor"):
            if name in entry:
                self._check_scope(db, node, entry[name])
                require(entry[name] != node)
                require(self.node(db, entry[name])["state"] in ("active", "conflict"), "needs_review")
        if kind == "link":
            require(not db.execute("""SELECT 1 FROM edge WHERE src=? AND dst=? AND rel=?
                AND basis_key=? AND to_key=?""", (node, e["to"], e["rel"], e["basis_key"],
                                                 e.get("to_key", ""))).fetchone(), "duplicate")
        if "via" in e:
            require(db.execute("SELECT 1 FROM edge WHERE src||'/'||key=? AND (src=? OR dst=?)",
                               (e["via"], node, node)).fetchone(), "unavailable")

    @staticmethod
    def _attribute(db, node, key, origin):
        db.execute("INSERT OR IGNORE INTO origin VALUES(?,?,?,?,?,?)",
                   (node, key, origin.creator, origin.executor, origin.speaker, origin.subject))
        if origin.work_kind:
            db.execute("""CREATE TABLE IF NOT EXISTS work_origin(
                node TEXT, key TEXT, creator TEXT, executor TEXT, task TEXT, kind TEXT, delegators TEXT,
                PRIMARY KEY(node,key,creator,executor,task,kind,delegators))""")
            db.execute("INSERT OR IGNORE INTO work_origin VALUES(?,?,?,?,?,?,?)",
                       (node, key, origin.creator, origin.executor, origin.work_task,
                        origin.work_kind, encode(list(origin.delegators))))

    def origins(self, node, event_key):
        """내부 출처 대조용. 도구에는 제공하지 않는다."""
        with self.transaction() as db:
            return [Origin(*r) for r in db.execute(
                "SELECT creator,executor,speaker,subject FROM origin WHERE node=? AND key=?",
                (node, event_key))]

    def _write(self, db, q, entry, origin, identity=None):
        op, key, target = q["op"], q["key"], q.get("id", "")
        fingerprint = digest(encode([entry, origin.subject]).encode())
        old = self.receipt(db, op, target, key, fingerprint)
        if old["saved"]:
            self._attribute(db, old["id"], key, origin)
            return old
        node = target or uid()
        if target:
            row = self.node(db, node)
            require(not db.execute("SELECT 1 FROM event WHERE node=? AND key=?", (node, key)).fetchone(),
                    "key_conflict")
            require(q["expected_revision"] == row["revision"], "revision_conflict", revision=row["revision"])
            require(row["state"] != "retired", "retired")
        else:
            db.execute("INSERT INTO node(id,title,identity) VALUES(?,?,?)", (node, entry["title"], identity))
        self.check(db, node, entry)
        if entry["kind"] == "revise" and "replacement" in entry:
            # 정정하는 사람이 원래 주장의 적용 대상을 무심코 바꾸지 않게 한다.
            original = db.execute("SELECT subject FROM origin WHERE node=? AND key=? LIMIT 1",
                                  (node, entry["target_key"])).fetchone()
            require(original and original[0] == origin.subject, "subject_mismatch")
        self._attribute(db, node, key, origin)
        event = dict(entry, key=key, at=now())
        db.execute("INSERT INTO event(node,key,payload,state) VALUES(?,?,?,'active')", (node, key, encode(event)))
        db.executemany("INSERT INTO dependency VALUES(?,?,?,?)",
                       ((node, key, p, k) for p, k in dependencies(node, event)))
        db.execute("INSERT INTO receipt VALUES(?,?,?,?,?)", (op, target, key, node, fingerprint))
        blocked = []
        if entry["kind"] == "revise":
            blocked.append((node, entry["target_key"]))
        if entry["kind"] == "retire":
            blocked.extend((node, r[0]) for r in db.execute("SELECT key FROM event WHERE node=?", (node,)))
        changed = {node}
        seen = set()
        while blocked:
            p, b = blocked.pop()
            if (p, b) in seen:
                continue
            seen.add((p, b))
            for dep in db.execute("SELECT node,key FROM dependency WHERE parent=? AND basis_key=?", (p, b)):
                changed.add(dep["node"])
                db.execute("UPDATE event SET state='needs_review' WHERE node=? AND key=? AND state!='revised'",
                           tuple(dep))
                blocked.append(tuple(dep))
        for n in changed:
            self.refresh(db, n)
        return self.receipt(db, op, target, key, fingerprint)

    def refresh(self, db, node):
        rows = db.execute("SELECT * FROM event WHERE node=? ORDER BY seq", (node,)).fetchall()
        events = [json.loads(r["payload"]) for r in rows]
        subjects = dict(db.execute("SELECT key,subject FROM origin WHERE node=? AND subject!=''", (node,)))
        view = project(events, {r["key"] for r in rows if r["state"] == "needs_review"}, subjects)
        revision = digest(encode([events, view["statuses"]]).encode())
        db.execute("UPDATE node SET revision=?,state=?,summary=?,last_verified=?,summary_stale=? WHERE id=?",
                   (revision, view["state"], view["summary"], view["last_verified"], view["summary_stale"], node))
        db.executemany("UPDATE event SET state=? WHERE node=? AND key=?",
                       ((view["statuses"].get(r["key"], "active"), node, r["key"]) for r in rows))
        clue_index.index(db, node, events[0]["title"], view)
        if getattr(db, "changed", None) is not None:
            db.changed.add(node)

    def rebuild(self):
        with self.transaction(write=True) as db:
            for node, in db.execute("SELECT id FROM node").fetchall():
                self.refresh(db, node)
            return db.execute("PRAGMA integrity_check").fetchone()[0]

    def learn(self, identity, observation, *, origin, verified):
        """한 대상의 새 관측을 합친다. 안정된 대상 식별자는 생산자가 정하며 제목으로 추측하지 않는다."""
        with self.transaction(write=True) as db:
            return self._learn(db, identity, observation, origin, verified)

    def learn_feedback(self, node, basis, revision, *, origin, turn, step, entry, before, after,
                       episode_id, answer_hash, allowed):
        """검토된 선택 하나. 원문 대신 사건·걸음·판본·근거 지문만 같은 거래에 남긴다."""
        require(isinstance(origin, Origin) and not origin.work_kind and allowed(), "unavailable")
        require(type(step) is int and step > 0 and turn and entry["kind"] == "observe")
        require(entry["outcome"] == (after["outcome"] if after else "inconclusive"))
        require(not after or (after["n"] > step and after["outcome"] in ("pass", "fail")))
        require(not before or (after and 0 < before["n"] <= step and before["outcome"] in ("pass", "fail")))
        key = digest(encode(["use", turn, node, basis, step]).encode())
        observation = validate(entry)
        observation["basis_key"] = basis  # 내부에서만 붙인다. 원 주장 철회가 이 관측에도 전파된다.
        observation["baseline"] = before["outcome"] if before else None
        with self.transaction(write=True) as db:
            self._audience(db, origin.reader)
            row = self.node(db, node)
            require((row["identity"] or "").startswith("private/" + digest(origin.creator.encode()) + "/")
                    and row["state"] in ("active", "conflict"), "unavailable")
            require(self.event(db, node, basis)["kind"] in ("capture", "claim"), "invalid_basis")
            # 가시성 확인 뒤 쓰기에는 원본 표를 쓴다. BEGIN IMMEDIATE 안에서 판본도 대조한다.
            db.execute("DROP VIEW temp.posting")
            db.execute("DROP VIEW temp.node")
            old = self.receipt(db, "append", node, key)
            if old["saved"]:
                original = self.event(db, node, key)
                require(all(original.get(k) == v for k, v in observation.items() if k != "observed_at"),
                        "key_conflict")
                return None
            if row["revision"] != revision:
                # 같은 턴에 한 낱장의 다른 선택을 이미 저장했을 때만 연속 추가한다.
                prior = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clue_use'").fetchone()
                require(prior and db.execute("""SELECT 1 FROM clue_use WHERE node=? AND turn=?
                    AND read_revision=? AND saved_revision=?""", (node, turn, revision, row["revision"])).fetchone(),
                        "revision_conflict")
            require(allowed(), "cancelled")
            saved = self._write(db, dict(op="append", id=node, key=key, expected_revision=row["revision"]),
                                observation, origin)
            db.execute("""CREATE TABLE IF NOT EXISTS clue_use(
                node TEXT, key TEXT, basis_key TEXT, turn TEXT, read_revision TEXT, saved_revision TEXT,
                choice_step INTEGER, before_step INTEGER, after_step INTEGER, PRIMARY KEY(node,key))""")
            db.execute("INSERT INTO clue_use VALUES(?,?,?,?,?,?,?,?,?)",
                       (node, key, basis, turn, revision, saved["revision"], step,
                        before and before["n"], after and after["n"]))
            self._link_episode(db, [saved], origin, episode_id, answer_hash)
            require(allowed(), "cancelled")
            return dict(step=step, decision=entry["decision"], outcome=entry["outcome"],
                        baseline=observation["baseline"], before_step=before and before["n"],
                        after_step=after and after["n"])

    def learn_reading(self, facts, judgments, *, origin, verified, private,
                      episode_id=None, answer_hash="", public_facts=(), correction=None, selection=None):
        """전제의 실제 사건 키를 같은 거래에서 붙인다. 실패한 묶음은 일부만 남지 않는다."""
        prefix = "private/" + digest(origin.creator.encode()) + "/" if private else ""
        saved = []
        with self.transaction(write=True) as db:
            def save_report(fact, namespace, author=origin):
                identity = namespace + "reading/" + digest(encode([fact["source"], fact["text"], fact["scope"]]).encode())
                saved.append(self._learn(db, identity, fact, author, verified))

            for fact in facts:
                save_report(fact, prefix)
            if correction:
                require(private)
                report, lesson = correction
                require(report["basis"] == "reported" and lesson["basis"] == "synthesis")
                save_report(report, prefix, replace(origin, speaker=origin.creator))
                judgments = [*judgments, (lesson, [len(facts)])]
            references = [{k: item[k] for k in ("id", "event_key", "revision")} for item in saved]
            for judgment, indexes in judgments:
                premises = [references[i] for i in indexes]
                entry = dict(judgment, premises=premises)
                identity = prefix + "inference/" + digest(encode(
                    [judgment["basis"], judgment["scope"], sorted(r["id"] for r in premises)]).encode())
                saved.append(self._learn(db, identity, entry, origin, verified))
            # 독립 선별한 공개 요약은 혼합 판단의 전제 번호 공간에 들어가지 않는다.
            for fact in public_facts:
                require(private and fact["basis"] == "reported")
                save_report(fact, "")
            self._link_episode(db, saved, origin, episode_id, answer_hash)
            if selection and saved:
                # 원문·질문·모델 응답은 캐시하지 않는다. 철회된 사건은 재생하지 않는다.
                db.execute("""CREATE TABLE IF NOT EXISTS reading_selection(
                    fingerprint TEXT PRIMARY KEY, refs TEXT NOT NULL)""")
                refs = [(r["id"], r["event_key"], self.node(db, r["id"])["revision"]) for r in saved]
                db.execute("INSERT OR IGNORE INTO reading_selection VALUES(?,?)", (selection, encode(refs)))
        return saved

    @staticmethod
    def _link_episode(db, saved, origin, episode_id, answer_hash):
        if episode_id is not None:
            require(type(episode_id) is int and episode_id > 0 and len(answer_hash) == 64)
            # 같은 근거가 여러 업무에서 재발견될 수 있다. 검색·도구에는 원장 신원을 싣지 않는다.
            db.execute("""CREATE TABLE IF NOT EXISTS reading_episode(
                node TEXT, key TEXT, creator TEXT, executor TEXT, episode_id INTEGER, answer_hash TEXT,
                PRIMARY KEY(node,key,creator,executor,episode_id,answer_hash))""")
            db.executemany("INSERT OR IGNORE INTO reading_episode VALUES(?,?,?,?,?,?)", (
                (r["id"], r["event_key"], origin.creator, origin.executor, episode_id, answer_hash)
                for r in saved))

    def learned_in(self, episode_ids, reader, *, limit=8):
        """이 실행들이 남긴 낱장을 실행 번호로 읽는다. 고르는 판단이 없다 — 독자에게 보이는 것을 그대로 돌려준다.

        {번호: {"total": n, "experience": m, "items": [...]}}. 해 본 결과(measured)와 그것을 전제로 한 판단을
        읽은 자료의 사실보다 앞에 두고 limit 건까지 싣는다. 원장이 없거나 읽지 못하면 빈 dict 다.
        """
        ids = sorted({i for i in episode_ids if type(i) is int and i > 0})
        out = {}
        if not ids or not isinstance(reader, str) or not reader or not self.path.is_file():
            return out
        order = {"measured": 0, "synthesis": 1, "hypothesis": 2}
        try:
            with self.transaction() as db:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reading_episode'").fetchone():
                    return out
                self._audience(db, reader)
                rows = db.execute(f"""SELECT DISTINCT r.episode_id, n.id, n.title, e.key, e.payload, e.seq
                    FROM reading_episode r JOIN temp.node n ON n.id=r.node
                    JOIN event e ON e.node=r.node AND e.key=r.key
                    WHERE r.episode_id IN ({",".join("?" * len(ids))})
                    AND n.state IN ('active','conflict') AND e.state IN {clue_index.ACTIVE}
                    ORDER BY r.episode_id, e.seq""", ids).fetchall()
        except (Refused, OSError, sqlite3.Error):
            return out
        for row in rows:
            entry = effective(json.loads(row["payload"]))
            if entry["kind"] not in CLAIMS:
                continue
            item = dict(id=row["id"], title=row["title"],
                        **{k: entry[k] for k in ("basis", "scope", "method", "text", "reason", "observed_at")
                           if entry.get(k)})
            found = out.setdefault(row["episode_id"], {"total": 0, "experience": 0, "items": []})
            found["total"] += 1
            found["experience"] += entry.get("basis") == "measured"
            found["items"].append(item)
        for found in out.values():
            found["items"] = sorted(found["items"], key=lambda item: order.get(item.get("basis"), 3))[:limit]
        return out

    def reuse_reading(self, selection, origin, episode_id, answer_hash):
        """동일한 선별 입력에 한해 새 발견 경위만 기록한다. 판본이 바뀌면 옛 판단을 되살리지 않는다."""
        with self.transaction(write=True) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reading_selection'").fetchone():
                return None
            row = db.execute("SELECT refs FROM reading_selection WHERE fingerprint=?", (selection,)).fetchone()
            if not row:
                return None
            saved = []
            for node, key, revision in json.loads(row["refs"]):
                if not db.execute("""SELECT 1 FROM node n JOIN event e ON n.id=e.node
                        WHERE n.id=? AND e.key=? AND n.revision=? AND n.state='active'
                        AND e.state IN ('active','duplicate')""", (node, key, revision)).fetchone():
                    return []
                saved.append(dict(id=node, event_key=key, revision=revision, saved=True))
            for item in saved:
                self._attribute(db, item["id"], item["event_key"], origin)
            self._link_episode(db, saved, origin, episode_id, answer_hash)
            return saved

    def _learn(self, db, identity, observation, origin, verified):
        require(isinstance(identity, str) and 0 < len(identity) <= 200)
        require(isinstance(origin, Origin), "unavailable")
        entry = validate(observation, capture=True)
        require(set(sources(entry)) <= set(verified), "unverified")
        key = digest(encode([identity, entry, origin.subject]).encode())
        row = db.execute("SELECT * FROM node WHERE identity=?", (identity,)).fetchone()
        if not row:
            return self._write(db, {"op": "capture", "key": key}, entry, origin, identity)
        if db.execute("SELECT 1 FROM receipt WHERE operation='capture' AND key=?", (key,)).fetchone():
            self._attribute(db, row["id"], key, origin)
            return self.receipt(db, "capture", "", key)
        entry.pop("title")
        entry["kind"] = "claim"
        return self._write(db, {"op": "append", "key": key, "id": row["id"],
                               "expected_revision": row["revision"]}, entry, origin)
