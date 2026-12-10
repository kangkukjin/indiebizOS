"""유튜브 릴레이의 받기는 듣는 쪽 속도와 상관없이 끝까지 간다 (2026-12-10).

듣는 쪽 속도로 ffmpeg 을 읽으면 유튜브 연결이 놀다 끊겨 곡이 잘린 채 캐시됐다(219초 곡이 192초).
"""
import asyncio
import io
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "surface"))

import api_ytrelay as relay  # noqa: E402


class FakeProc:
    def __init__(self, data):
        self.stdout = io.BytesIO(data)
        self.killed = False


def _wait(predicate, timeout=5):
    end = time.time() + timeout
    while time.time() < end and not predicate():
        time.sleep(0.01)
    return predicate()


def _patch(monkeypatch, finished, killed):
    monkeypatch.setattr(relay.thumbnails, "finish_stream_transcode",
                        lambda proc, tmp, dst: finished.append(Path(tmp).read_bytes()))
    monkeypatch.setattr(relay.thumbnails, "kill_stream", lambda proc: killed.append(proc))
    monkeypatch.setattr(relay, "_prune_cache", lambda: None)


def test_download_finishes_even_if_nobody_reads(tmp_path, monkeypatch):
    finished, killed = [], []
    _patch(monkeypatch, finished, killed)
    body = b"x" * (1 << 20)
    download = relay._Download(b"HEAD", FakeProc(body), str(tmp_path / "a.part"), str(tmp_path / "a.mp4"))
    assert _wait(lambda: finished)
    assert finished[0] == b"HEAD" + body          # 듣는 사람이 한 바이트도 안 읽어도 끝까지 받았다
    assert str(tmp_path / "a.mp4") not in relay._DRAINING
    download.reader.close()


def test_listener_follows_the_growing_file(tmp_path, monkeypatch):
    finished, killed = [], []
    _patch(monkeypatch, finished, killed)
    body = bytes(range(256)) * 4000
    download = relay._Download(b"HEAD", FakeProc(body), str(tmp_path / "b.part"), str(tmp_path / "b.mp4"))

    async def collect():
        return b"".join([chunk async for chunk in relay._live_body(download)])

    assert asyncio.run(collect()) == b"HEAD" + body


def test_second_listener_of_same_song_stops_when_leaving(tmp_path, monkeypatch):
    import os
    finished, killed = [], []
    _patch(monkeypatch, finished, killed)
    read_end, write_end = os.pipe()
    os.write(write_end, b"part")
    proc = FakeProc(b"")
    proc.stdout = os.fdopen(read_end, "rb", buffering=0)       # 유튜브에서 아직 받는 중인 출력
    def kill(p):                      # 진짜 kill_stream 처럼 여러 번 불러도 된다 — 죽이면 출력이 닫힌다
        if not killed:
            os.close(write_end)
        killed.append(p)
    monkeypatch.setattr(relay.thumbnails, "kill_stream", kill)
    dst, tmp = str(tmp_path / "c.mp4"), tmp_path / "c.part"
    relay._DRAINING.add(dst)          # 같은 곡을 이미 받는 판이 있다
    try:
        download = relay._Download(b"HEAD", proc, str(tmp), dst)
        assert not download.primary
        assert _wait(lambda: download.size == 8)
        assert not download.done       # 듣는 동안은 계속 받는다
        download.leave()
        assert _wait(lambda: download.done)
        assert killed and download.stopped
        assert _wait(lambda: not tmp.exists())   # 이 판의 조각은 지우고
        assert not finished                      # 캐시는 원래 받던 판이 만든다
        assert dst in relay._DRAINING
    finally:
        relay._DRAINING.discard(dst)
