"""공통 채팅 첨부 업로드와 원문 보존의 운반 계약."""
import boot_paths  # noqa: F401
import pytest


@pytest.mark.parametrize('name', ['보고서.docx', '메모.pages', '설정.json', 'code.py', '표.csv'])
def test_chat_attachment_types_upload_without_changing_bytes(tmp_path, monkeypatch, name):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import api_launcher_web
    monkeypatch.setattr(api_launcher_web, '_UPLOAD_DIR', str(tmp_path))
    app = FastAPI(); app.include_router(api_launcher_web.router)
    raw = b'original bytes for transport'
    with TestClient(app) as client:
        result = client.post('/launcher/upload', params={'name':name}, content=raw)
    assert result.status_code == 200
    from pathlib import Path
    assert Path(result.json()['path']).read_bytes() == raw


def test_pdf_upload_size_boundary(tmp_path, monkeypatch):
    import hashlib
    from pathlib import Path

    import fitz
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import api_launcher_web
    from chat_streams import _process_documents

    monkeypatch.setattr(api_launcher_web, '_UPLOAD_DIR', str(tmp_path))
    app = FastAPI()
    app.include_router(api_launcher_web.router)
    with fitz.open() as pdf:
        pdf.new_page().insert_text((72, 72), 'PDF boundary check')
        document = pdf.tobytes()
    # Pad before the EOF marker to preserve both the PDF and its xref offsets.
    prefix, marker, suffix = document.rpartition(b'%%EOF')
    assert marker
    limit = 50 * 1024 * 1024
    raw = prefix + b' ' * (limit - len(document)) + marker + suffix
    name = 'boundary.pdf'
    with TestClient(app) as client:
        accepted = client.post('/launcher/upload', params={'name': name}, content=raw)
        assert accepted.status_code == 200
        receipt = accepted.json()
        assert receipt['bytes'] == limit
        path = Path(receipt['path'])
        assert hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(raw).digest()
        documents = [{'filePath': str(path), 'fileName': name}]
        assert 'PDF boundary check' in _process_documents(documents, '')

        rejected = client.post('/launcher/upload', params={'name': name}, content=raw + b'\n')
        assert rejected.status_code == 413
        assert '50MiB' in rejected.json()['error']
        assert list(tmp_path.rglob('*.pdf')) == [path]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))


def test_instruments_offloads_and_serializes_cache_misses(monkeypatch):
    import asyncio
    import threading
    import api_launcher_web as api
    import vocabulary_state as vs

    revision = 1
    seen = []
    loop_thread = threading.get_ident()

    def derive(include_sleeping_apps=False):
        assert threading.get_ident() != loop_thread
        seen.append(include_sleeping_apps)
        return {'instruments': [{'id': 'all' if include_sleeping_apps else 'active'}]}

    monkeypatch.setattr(vs, 'revision', lambda: revision)
    monkeypatch.setattr(api, '_instruments_mtime', lambda: 1)
    monkeypatch.setattr(api, '_derive_instruments', derive)
    monkeypatch.setattr(api, '_instruments_cache', {'mtime': None, 'payload': None})

    async def fetch():
        return await asyncio.gather(api.get_instruments(), api.get_instruments())

    first, second = asyncio.run(fetch())
    assert seen == [False]
    assert first['instruments'][0]['id'] == second['instruments'][0]['id'] == 'active'
    assert 'principal' not in api._instruments_cache['payload']['instruments'][0]
    revision += 1
    asyncio.run(api.get_instruments())
    assert asyncio.run(api.get_instruments(True))['instruments'][0]['id'] == 'all'
    assert seen == [False, False, True]
