"""단일 파일 등록: 후보 컴파일 → 잠든 보유 등록. 실패하면 해당 변경만 회수.

동봉 용례(examples.json)는 형식·판본만 검증한다 — 묶음 폴더에 문서로 남고 어디에도 적재하지 않는다."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from runtime_utils import get_base_path
from vocabulary_archive import unpack, digest
from vocabulary_state import (LOCK, inventory, read_state)


def _atomic_write(path: Path, content: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='.iblpack-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def import_package(content: bytes) -> dict:
    manifest, files, examples = unpack(content)
    from ibl_edition import require_current, source_edition
    for example in examples:
        edition = source_edition(example['ibl_code'], example.get('edition'))
        require_current(example['ibl_code'], edition)
    pid = manifest['id']
    root = Path(get_base_path())
    fingerprint = digest(json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode())
    from vocabulary_policy import required_packages
    if pid in required_packages():
        raise ValueError('외부 파일로 필수 묶음을 교체할 수 없습니다')
    from part_lifecycle import change_lock, transact
    from edition_parts import source_parts
    with LOCK, source_parts(), change_lock(root):
        read_state()
        existing = inventory()['packages'].get(pid)
        if existing:
            if existing['manifest'].get('content_sha256') == fingerprint:
                return {'success': True, 'status': 'already_owned', 'package_id': pid}
            raise ValueError('이미 보유한 ID입니다. 다른 내용/버전을 자동으로 덮어쓰지 않습니다')
        with tempfile.TemporaryDirectory(prefix='iblpack-import-') as work:
            incoming, output = Path(work) / 'incoming', Path(work) / 'catalog'
            incoming.mkdir()
            for name, data in files.items():
                target = incoming / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            manifest['content_sha256'] = fingerprint
            (incoming / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
            script = Path(__file__).resolve().parents[2] / 'scripts/iblbuild_catalog.py'
            from edition_parts import shelf
            from part_references import install_sources
            available = {**shelf(root), pid: incoming}
            sources = install_sources(pid, available, inventory(root)['packages'], root)
            dependencies = [arg for dep in sources if dep != pid for arg in ('--dependency', dep)]
            proc = subprocess.run([sys.executable, str(script), *dependencies, '--root', str(root),
                                   '--incoming', str(incoming), '--output', str(output)],
                                  capture_output=True, text=True, timeout=120)
            if proc.returncode:
                raise ValueError('어휘 검증 실패: ' + (proc.stderr or proc.stdout)[-4000:])
            if manifest.get('kind') != 'app':
                (incoming / 'tool.json').write_bytes((output / 'tool.json').read_bytes())
            transact(root, sources, active={pid: False})
            return {'success': True, 'status': 'sleeping', 'package_id': pid, 'active': False,
                    'message': '레고박스에 넣었습니다. 사용할 때 깨워 주세요.'}
