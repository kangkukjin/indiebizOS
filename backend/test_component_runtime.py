"""실제 제한 프로세스와 부품 판본·계약 검증. 외부 서비스 호출 없음."""
from pathlib import Path
import json
import os
import socket

import boot_paths  # noqa: F401
import pytest
import component_runtime as c
from coding_process import available

pytestmark = pytest.mark.skipif(not available(), reason='macOS component sandbox')
ROOT = Path(__file__).resolve().parents[1]


def test_real_transform_preserves_contract_and_empty():
    spec = c.registry(ROOT)['web.naver_response']
    source = (ROOT / spec['source']).read_bytes()
    assert c.verify(spec, source)['cases'] == 3
    assert c.run(source, {'response': {'items': []}, 'type': 'news'}) == []
    with pytest.raises(ValueError, match='items'):
        c.run(source, {'response': {'different': []}, 'type': 'news'})


def test_candidate_cannot_read_or_write_host_or_use_environment(tmp_path, monkeypatch):
    secret = tmp_path / 'secret.txt'
    secret.write_text('private fixture')
    monkeypatch.setenv('NAVER_CLIENT_SECRET', 'credential fixture')
    source = ("import os\ndef transform(x):\n"
              "    results=[]\n"
              "    for mode in ('r','w'):\n"
              "        try: open(x,mode); results.append('allowed')\n"
              "        except PermissionError: results.append('denied')\n"
              "    return results+[os.getenv('NAVER_CLIENT_SECRET')]\n").encode()
    assert c.run(source, str(secret)) == ['denied', 'denied', None]
    assert secret.read_text() == 'private fixture'


def test_candidate_cannot_network_or_signal_host():
    with socket.socket() as server:
        server.bind(('127.0.0.1', 0)); server.listen()
        source = b'''import socket,os,signal
def transform(x):
    results=[]
    try: socket.create_connection(('127.0.0.1',x['port']),timeout=.2); results.append('allowed')
    except OSError: results.append('denied')
    try: os.kill(x['pid'],0); results.append('allowed')
    except PermissionError: results.append('denied')
    return results
'''
        assert c.run(source, {'port': server.getsockname()[1], 'pid': os.getpid()}) == ['denied', 'denied']


def test_invalid_contract_rejected():
    spec = c.registry(ROOT)['web.naver_response']
    with pytest.raises(ValueError, match='계약'):
        c.verify(spec, b'def transform(x): return []')


def test_call_runs_the_source_of_the_running_generation(tmp_path, monkeypatch):
    """따로 게시한 판본은 없다 — 지금 도는 코드 root 의 소스가 곧 부품이다."""
    import shutil
    import runtime_utils
    original = c.registry(ROOT)['web.naver_response']
    dest = tmp_path / original['source']
    dest.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / Path(original['source']).parent / 'runtime_components.json',
                    dest.parent / 'runtime_components.json')
    dest.write_text('def transform(x):\n    return [{"title": "generation", "meta": "", "summary": "", "url": ""}]\n')
    monkeypatch.setattr(runtime_utils, 'get_code_root', lambda: tmp_path)
    monkeypatch.setattr(runtime_utils, 'get_source_root', lambda: tmp_path)
    rows = c.call('web.naver_response', {'response': {'items': []}, 'type': 'news'})
    assert [row['title'] for row in rows] == ['generation']


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
