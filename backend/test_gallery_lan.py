"""Local movie gallery boundaries, original-quality remux and seek ranges."""
from pathlib import Path
import subprocess

import boot_paths  # noqa: F401
import pytest
from fastapi.testclient import TestClient
import face_gate
import hls_ladder


@pytest.fixture
def lan(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import gallery_lan
    folder = tmp_path / "shared"
    folder.mkdir()
    state = {"settings": {"access": "public"},
             "folders": [{"id": "films", "path": str(folder)}],
             "baskets": [{"slug": "cinema", "folder_ids": ["films"]}]}
    monkeypatch.setattr(gallery_lan.gallery, "_load_state", lambda: state)
    monkeypatch.setattr(gallery_lan, "_read_secret", lambda: "fixture")
    monkeypatch.setattr(face_gate, "_read_env", lambda name: "fixture")
    async def origin(request, endpoint, params, probe=False):
        assert request.state.secret == "fixture"
        if probe:
            assert endpoint == "media/cinema/films"
            return "etag", 12
        assert endpoint == "list/cinema"
        return gallery_lan.gallery.list_dir("cinema", params["path"], request.state.secret)

    monkeypatch.setattr(gallery_lan, "upstream", origin)
    cfg = dict(bind="192.168.1.2", port=18765, clients=["192.168.1.3"],
               slug="cinema", fid="films")
    app = gallery_lan.create_app(cfg)
    with TestClient(app, base_url="http://192.168.1.2:18765",
                    client=("192.168.1.3", 3000)) as client:
        yield client, state, folder


def test_only_selected_home_gallery(lan):
    client, state, folder = lan
    root = "/s/cinema/"
    assert 'data-home-gallery="1"' in client.get(root).text
    assert client.get(root + "list").status_code == 200
    assert client.get(root, headers={"Host": "elsewhere"}).status_code == 403
    assert client.get("/ping").status_code == 404
    assert client.get("/s/other/list").status_code == 404
    assert client.get(root + "list?path=films/..").status_code == 404
    assert client.get(root + "media/other?rel=movie.mp4").status_code == 404
    (folder / "outside").symlink_to(folder.parent, target_is_directory=True)
    assert client.get(root + "list?path=films/outside").status_code == 404
    with TestClient(client.app, base_url="http://192.168.1.2:18765") as other:
        assert other.get(root, headers={"X-Forwarded-For": "192.168.1.3"}).status_code == 403
    state["settings"]["access"] = "restricted"
    assert client.get(root).status_code == 404


def test_segment_ranges_and_version(lan, monkeypatch, tmp_path):
    import gallery_lan
    client, _, folder = lan
    (folder / "a.mp4").write_bytes(b"original")
    monkeypatch.setattr(gallery_lan, "CACHE", tmp_path)
    monkeypatch.setattr(gallery_lan, "cache_id", lambda *args: "version")
    (tmp_path / "version.mp4").write_bytes(b"initAAAABBBB")
    index = dict(init_end=4, segments=[(4, 4, 2), (8, 4, 3)])
    monkeypatch.setattr(gallery_lan, "prepare", lambda *args: index)
    playlist = client.get("/s/cinema/hls/films?rel=a.mp4").text
    assert "#EXT-X-BYTERANGE:8@4" in playlist
    url = playlist.splitlines()[-2]
    response = client.get(url, headers={"Range": "bytes=4-11"})
    assert response.status_code == 206 and response.content == b"AAAABBBB"
    assert client.get(url.replace("rev=version", "rev=other")).status_code == 404


@pytest.mark.parametrize("audio,expected", [("aac", "copy"), ("ac3", "aac")])
def test_original_uses_current_audio_policy(monkeypatch, tmp_path, audio, expected):
    import thumbnails
    monkeypatch.setattr(thumbnails, "_probe_media", lambda _: dict(
        video_codec="h264", width=1280, height=720, audio_codec=audio))
    monkeypatch.setattr(thumbnails, "probe_video_duration", lambda _: 60)
    commands = []

    def run(cmd, **kwargs):
        commands.append(cmd)
        return subprocess.CompletedProcess(cmd, 1)

    monkeypatch.setattr(subprocess, "run", run)
    hls_ladder._job_encode(str(tmp_path / "out.mp4"), "film.mp4", "orig")
    cmd, = commands
    assert cmd[cmd.index("-c:v") + 1] == "copy"
    assert cmd[cmd.index("-c:a") + 1] == expected


def test_fresh_original_remux(monkeypatch, tmp_path):
    import shutil
    import sys
    import threading
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    from functools import partial

    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg unavailable")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import gallery_lan
    monkeypatch.setattr(gallery_lan, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(gallery_lan, "STAGE", tmp_path)
    movie = tmp_path / "movie.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x90",
                    "-t", "7", "-g", "25", "-movflags", "+faststart",
                    "-c:v", "libx264", str(movie)], check=True)
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(
            SimpleHTTPRequestHandler, directory=str(tmp_path))) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/movie.mp4"
            idx = gallery_lan.prepare(url, gallery_lan.CACHE / "test.mp4", movie.stat().st_size)
            assert sum(row[2] for row in idx["segments"]) == pytest.approx(7, abs=0.1)
        finally:
            server.shutdown()
            thread.join()
