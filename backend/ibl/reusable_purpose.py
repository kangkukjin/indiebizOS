"""명시적 통합 조회에만 쓰는 목적 순위. 이미 준비된 로컬 인코더를 빌린다."""
from collections import OrderedDict
from concurrent.futures import Future, TimeoutError
import hashlib
import threading
import time
import weakref

from reusable_catalog import explicit_matches

MIN_SCORE = 0.54
# 예문은 구체적인 소재만 같아도 높은 점수를 받는다. 용도 설명보다 엄격하게 제한한다.
MIN_EXAMPLE_SCORE = 0.80
MAX_ROWS = 512
WAIT_SECONDS = 3.0
_slot = threading.Lock()
_vectors = OrderedDict()
_encoder = None


def _scores(model, query, descriptions, question, stop):
    """모델과 실제로 인코딩한 내용이 같을 때만 재사용한다. 원문·검색어·후보 목록은 저장하지 않는다."""
    global _encoder
    if _encoder is None or model is not _encoder():
        _vectors.clear()
        _encoder = weakref.ref(model)

    def encode(texts):
        return model.encode(texts, normalize_embeddings=True, show_progress_bar=False)

    if question is None:
        question = encode([query])[0]
    keys = {sid: hashlib.sha256(text.encode()).digest() for sid, text in descriptions.items()}
    missing = [(key, descriptions[sid]) for sid, key in keys.items() if key not in _vectors]
    for key in keys.values():
        if key in _vectors:
            _vectors.move_to_end(key)
    for start in range(0, len(missing), 32):
        if stop.is_set():
            return question, {}
        batch = missing[start:start + 32]
        vectors = encode([text for _, text in batch])
        for (key, _), vec in zip(batch, vectors, strict=True):
            _vectors[key] = vec.copy()
            if len(_vectors) > 2 * MAX_ROWS:
                _vectors.popitem(last=False)
    return question, {sid: float(_vectors[key] @ question) for sid, key in keys.items()}


class Purpose:
    """한 요청에서 두 원장을 각각 검사한 뒤 보이는 행끼리 같은 기준으로 합친다."""

    def __init__(self, query):
        self.query = query
        self.model = None
        self.question = None
        self.scores = {}
        self.remaining = WAIT_SECONDS
        self.status = 'name'
        if len(query) > 256 or ':' in query or len(query.split()) < 2:
            return
        try:
            from tree_recall import ready_model
            self.model = ready_model()
        except Exception:
            self.status = 'failed'
            return
        self.status = 'ready' if self.model is not None else 'unavailable'

    def _expand(self, rows):
        if len(rows) > MAX_ROWS:
            self.status = 'limit'
            return
        descriptions = {r['id']: r['name'][:80] + ' ' + r['description'][:115] for r in rows
                        if isinstance(r.get('description'), str) and r['description'].strip()}
        # 용도와 실제 요청 예문을 따로 비교한다. 둘을 이어 붙여 기존 용도의 적중을 희석하지 않는다.
        for row in rows:
            if row.get('example_intent') and row['id'] in descriptions:
                descriptions[(row['id'], 'example')] = row['example_intent'][:115]
        if not descriptions:
            return
        if self.remaining <= 0 or not _slot.acquire(blocking=False):
            self.status = 'budget'
            return
        future, stop = Future(), threading.Event()
        start = time.monotonic()

        def work():
            try:
                answer = _scores(self.model, self.query, descriptions, self.question, stop)
            except Exception as exc:
                _slot.release()
                future.set_exception(exc)
            else:
                _slot.release()
                future.set_result(answer)

        try:
            threading.Thread(target=work, daemon=True, name='ibl-purpose').start()
        except Exception:
            _slot.release()
            self.status = 'failed'
            return
        try:
            self.question, scores = future.result(timeout=self.remaining)
            for key, score in scores.items():
                if isinstance(key, tuple):
                    if score < MIN_EXAMPLE_SCORE:
                        continue
                    key = key[0]
                self.scores[key] = max(self.scores.get(key, score), score)
            if self.status == 'ready':
                self.status = 'ok'
        except TimeoutError:
            stop.set()
            self.status = 'budget'
        except Exception:
            self.status = 'failed'
        finally:
            self.remaining -= time.monotonic() - start

    def matches(self, rows, *, merge=False):
        base = explicit_matches(self.query, rows)
        if self.model is None or not rows:
            return base
        if base and base[0][1] != 'terms':
            if merge:
                self.status = 'name'
            return base
        if not merge:
            self._expand(rows)
        # 점수 단위가 다른 두 경로는 순위로 합친다. 한쪽의 상위 근거가 다른 쪽의
        # 비슷한 설명 여러 개에 밀리지 않도록 첫 순위에 가장 큰 가중치를 둔다.
        lexical = {r['id']: i for i, (r, _) in enumerate(base)}
        similar = sorted((r['id'] for r in rows if self.scores.get(r['id'], 0) >= MIN_SCORE),
                         key=lambda sid: (-self.scores[sid], sid))
        semantic = {sid: i for i, sid in enumerate(similar)}

        def rank(row):
            sid = row['id']
            score = sum(1 / (1 + order[sid]) for order in (lexical, semantic) if sid in order)
            return -score, lexical.get(sid, len(rows)), sid

        return [(r, 'terms' if r['id'] in lexical else 'semantic')
                for r in sorted(rows, key=rank) if r['id'] in lexical or r['id'] in semantic]
