"""단서의 로컬 의미 후보. 검색 때 원장을 다시 대조하고 인코딩 중 SQLite 거래를 잡지 않는다."""
from collections import OrderedDict
from concurrent.futures import Future, TimeoutError
import hashlib
import json
import threading
import time
import weakref

from clue_events import CLAIMS, effective
from clue_index import ACTIVE, RANK_LIMIT

CACHE_BYTES = 64 * 1024 * 1024
MAX_EVENTS = 16384
WAIT_SECONDS = 0.150
BATCH_EVENTS = 64
BACKGROUND_EVENTS = 4 * BATCH_EVENTS
MAX_PREPARATIONS = 4
TEXT_VERSION = 1
# 개발 묶음으로 점검한 후보 하한. 근거 채택 여부를 판정하는 점수가 아니다.
MIN_SCORE = 0.42
SHORT_MIN_SCORE = 0.52
MAX_GAP = 0.18


def _prepared():
    from tree_recall import ready_model
    return ready_model()


def _parts(model, title, event):
    """긴 사건에서도 조건·결과를 모든 조각에 보존한다. 다른 사건은 섞지 않는다."""
    head = " ".join(filter(None, (title, event.get("scope"), event.get("outcome"),
                                  event.get("subject"), event.get("predicate"))))
    text = event["text"]
    extras = [*event.get("cues", []), *(event.get(k) for k in ("reason", "method", "check"))]
    tokenizer = model.tokenizer
    size = model.max_seq_length - tokenizer.num_special_tokens_to_add(pair=False)

    def tokens(s):
        return tokenizer.encode(s, add_special_tokens=False, truncation=False)

    core = head + " " + text
    if len(tokens(core)) <= size:
        for extra in filter(None, extras):
            if len(tokens(core + " " + extra)) <= size:
                core += " " + extra
        return [core]
    # 원문을 문자 경계에서 나눈다. 토큰을 다시 디코딩하면 기호와 공백이 손실될 수 있다.
    pieces = []
    while text and len(pieces) < 16:
        lo, hi = 0, len(text)
        while lo < hi:
            split = (lo + hi + 1) // 2
            if len(tokens(head + " " + text[:split])) <= size:
                lo = split
            else:
                hi = split - 1
        if not lo:
            return []
        pieces.append(head + " " + text[:lo])
        text = text[lo:]
    return [] if text else pieces


def _snapshot(store, reader, *, missing=None):
    """첫 조회는 판본만 읽는다. 본문은 캐시에 없는 사건만 다음 짧은 거래에서 읽는다."""
    with store.transaction() as db:
        store._audience(db, reader)
        if missing is None:
            return [tuple(row) for row in db.execute(f"""
                SELECT n.id,e.key,n.revision FROM node n JOIN event e ON e.node=n.id
                WHERE n.state IN ('active','conflict') AND e.state IN {ACTIVE}
                AND json_extract(e.payload,'$.kind') IN ('capture','claim','observe','summary','revise')
                ORDER BY n.id,e.key LIMIT ?""", (MAX_EVENTS + 1,))]
        batch = {}
        for start in range(0, len(missing), 160):
            group = missing[start:start + 160]
            slots = ",".join(["(?,?,?)"] * len(group))
            for r in db.execute(f"""WITH wanted(id,k,revision) AS (VALUES {slots})
                    SELECT n.id,e.key,n.revision,n.title,e.payload FROM wanted w
                    JOIN node n ON n.id=w.id AND n.revision=w.revision
                    JOIN event e ON e.node=n.id AND e.key=w.k
                    WHERE n.state IN ('active','conflict') AND e.state IN {ACTIVE}""",
                                [v for triple in group for v in triple]):
                event = effective(json.loads(r["payload"]))
                if event["kind"] in CLAIMS + ("summary",):
                    batch[r["id"], r["key"], r["revision"]] = (r["title"], event)
        return batch


_instances = weakref.WeakSet()
_guard = threading.Lock()


def invalidate(path, changed):
    """모델 대기 중에는 삭제할 키만 적는다. 실행 중인 검색은 반환 직전에 원장을 다시 읽는다."""
    root = str(path.resolve())
    with _guard:
        for search in list(_instances):
            if not search._cache and not search._busy:
                continue
            search._invalid.update((root, node) for node in changed)
            if not search._busy:
                search._purge()


class VectorSearch:
    """한 작업만 허용한다. 원장이 달라진 뒤에는 이전 작업의 결과를 발행하지 않는다."""

    def __init__(self, prepared=_prepared):
        self.prepared = prepared
        self._slot = threading.BoundedSemaphore(1)
        self._cache = OrderedDict()
        self._size = 0
        self._model = None
        self._busy = False
        self._warming = False
        self._preparing = set()
        self._invalid = set()
        with _guard:
            _instances.add(self)

    def _purge(self):
        if self._invalid:
            for key in list(self._cache):
                if (key[0][0], key[1][0]) in self._invalid:
                    self._discard(key)
            self._invalid.clear()

    def _finish(self):
        with _guard:
            self._busy = self._warming = False
            self._purge()
        self._slot.release()

    def prepare(self, store, reader):
        """인증된 턴의 독자만 미리 색인한다. 질문·결과를 만들지 않고 같은 요청은 합친다."""
        key = (str(store.path.resolve()), reader)
        with _guard:
            if key in self._preparing or len(self._preparing) >= MAX_PREPARATIONS:
                return
            self._preparing.add(key)

        def run():
            try:
                if self.prepared is _prepared:
                    from tree_recall import ready_model
                    model = ready_model(wait_loading=True)
                else:
                    model = self.prepared()
                if model is None:
                    return
                # 한 번에 BACKGROUND_EVENTS건씩 끝까지 채운다. 원장은 턴마다 자라므로 한 묶음에서 멈추면
                # 재기동 뒤 첫 검색들이 색인 없이 돈다. 묶음 사이에 자리를 내주어 먼저 온 검색이 끼어들 수 있다.
                for _ in range(MAX_EVENTS // BACKGROUND_EVENTS + 1):
                    if not self._slot.acquire(timeout=5):
                        return
                    try:
                        with _guard:
                            self._busy = self._warming = True
                        status = self._rank(store, reader, None, "", model, threading.Event())[1]
                    finally:
                        self._finish()
                    if status != "indexing":
                        return
            except Exception:
                # 원장 교체 등 준비 실패 시 실제 조회에서 현재 상태를 다시 판정한다.
                return
            finally:
                with _guard:
                    self._preparing.discard(key)

        worker = threading.Thread(target=run, daemon=True, name="clue-vector-prepare")
        try:
            worker.start()
        except Exception:
            with _guard:
                self._preparing.discard(key)
            raise
        return worker

    def lookup(self, store, reader, query, exclude=""):
        model = self.prepared()
        if model is None:
            return (), "unsupported"
        deadline = time.monotonic() + WAIT_SECONDS
        if not self._slot.acquire(blocking=False):
            with _guard:
                warming = self._warming
            if not warming:
                return (), "budget"
            if not self._slot.acquire(timeout=max(0, deadline - time.monotonic())):
                return (), "indexing"
        with _guard:
            self._busy = True
        future = Future()
        expired = threading.Event()

        def run():
            try:
                answer = self._rank(store, reader, query, exclude, model, expired)
            except Exception:
                answer = (), "failed"
            finally:
                self._finish()
            future.set_result(answer)

        try:
            threading.Thread(target=run, daemon=True, name="clue-vector-search").start()
        except Exception:
            self._finish()
            raise
        try:
            return future.result(timeout=max(0, deadline - time.monotonic()))
        except TimeoutError:
            expired.set()
            return (), "indexing"

    def _discard(self, key):
        self._size -= self._cache.pop(key).nbytes

    def _rank(self, store, reader, query, exclude, model, expired):
        import numpy as np

        if self._model is not model:
            self._cache.clear()
            self._size = 0
            self._model = model
        stat = store.path.stat()
        partition = (str(store.path.resolve()), stat.st_dev, stat.st_ino, TEXT_VERSION,
                     hashlib.sha256(repr(reader).encode()).digest())
        records = _snapshot(store, reader)
        if len(records) > MAX_EVENTS:
            return (), "budget"
        active = set(records)
        for key in list(self._cache):
            if key[0] == partition and key[1] not in active:
                self._discard(key)
        missing = [r for r in records if (partition, r) not in self._cache]
        status = "ok"
        # 화면 대기가 끝나도 다음 검색이 또 한 묶음씩 기다리지 않게 한다.
        # 백그라운드에서 한 원장이 모델을 독점하지 않도록 작업량을 제한한다.
        for start in range(0, len(missing), BATCH_EVENTS):
            if start >= BACKGROUND_EVENTS and (query is None or expired.is_set()):
                return (), "indexing"
            batch = missing[start:start + BATCH_EVENTS]
            entries = _snapshot(store, reader, missing=batch)
            pieces, offsets = [], {}
            for record, entry in entries.items():
                parts = _parts(model, *entry)
                if not parts:
                    status = "budget"
                    continue
                offsets[record] = slice(len(pieces), len(pieces) + len(parts))
                pieces.extend(parts)
            if pieces:
                vectors = model.encode(pieces, normalize_embeddings=True, batch_size=16,
                                       show_progress_bar=False).astype("float32")
                if not np.isfinite(vectors).all() or len(vectors) != len(pieces):
                    return (), "failed"
                # 쓰기·철회와 경합한 계산은 버린다.
                valid = _snapshot(store, reader, missing=list(offsets))
                for record, pos in offsets.items():
                    if record not in valid:
                        status = "indexing"
                        continue
                    vecs = vectors[pos].copy()
                    if vecs.nbytes > CACHE_BYTES:
                        return (), "budget"
                    while self._size + vecs.nbytes > CACHE_BYTES:
                        self._discard(next(iter(self._cache)))
                    self._cache[partition, record] = vecs
                    self._size += vecs.nbytes
        if query is None or expired.is_set():
            return (), "indexing" if expired.is_set() else status
        if not records:
            return (), "ok"
        q = model.encode([query], normalize_embeddings=True, show_progress_bar=False)[0]
        if not np.isfinite(q).all():
            return (), "failed"
        minimum = SHORT_MIN_SCORE if len(query.split()) <= 2 else MIN_SCORE
        best = {}
        for start in range(0, len(records), 512):
            if expired.is_set():
                return (), "budget"
            block, owners = [], []
            for record in records[start:start+512]:
                if record[0] == exclude:
                    continue
                vecs = self._cache.get((partition, record))
                if vecs is None:
                    if status == "ok":
                        status = "budget"
                    continue
                self._cache.move_to_end((partition, record))
                block.append(vecs)
                owners.extend([record] * len(vecs))
            if block:
                for record, score in zip(owners, np.concatenate(block) @ q):
                    if score >= minimum and (record[0] not in best or score > best[record[0]][0]):
                        best[record[0]] = (score, record)
        ranked = sorted(best.values(), key=lambda item: (-item[0], item[1]))
        return [r for score, r in ranked[:RANK_LIMIT] if score >= ranked[0][0] - MAX_GAP], status


shared = VectorSearch()
