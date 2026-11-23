"""arXiv API의 단일 연결과 3초 요청 간격을 프로세스에서 공유한다."""
import threading
import time

from requests.exceptions import Timeout

INTERVAL = 3.0
MAX_QUEUE_WAIT = 10.0
_slots = threading.BoundedSemaphore(1 + int(MAX_QUEUE_WAIT // INTERVAL))
_connection = threading.Lock()
_next_start = 0.0


def request(get, url, deadline, *, timeout, **kwargs):
    global _next_start
    queue_deadline = min(deadline, time.monotonic() + MAX_QUEUE_WAIT)
    busy = "arXiv 로컬 요청 대기 한도에 도달했습니다. 잠시 뒤 다시 시도하세요."
    if not _slots.acquire(blocking=False):
        raise Timeout(busy)
    try:
        if not _connection.acquire(timeout=max(0.0, queue_deadline - time.monotonic())):
            raise Timeout(busy)
        try:
            if _next_start >= queue_deadline:
                raise Timeout(busy)
            delay = _next_start - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            now = time.monotonic()
            if now >= queue_deadline:
                raise Timeout(busy)
            _next_start = now + INTERVAL
            return get(url, timeout=min(timeout, deadline - now), **kwargs)
        finally:
            _connection.release()
    finally:
        _slots.release()
