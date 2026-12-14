"""순수 부품의 등록 계약과 패키지 권한 코드의 지문.

부품의 판본은 봉인 세대가 정한다 — 세대에 든 소스가 곧 도는 소스다(따로 게시하는 원장은 없다).
"""
import hashlib
import json
from pathlib import Path


def strict_json(data):
    return json.loads(data)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def registry(code_root):
    """등록/검사 계약은 현재 봉인 세대가 소유한다."""
    root = Path(code_root).resolve()
    entries = {}
    for path in sorted((root / 'data/packages/installed/tools').glob('*/runtime_components.json')):
        for spec in strict_json(path.read_bytes()):
            source = spec['source']
            if (spec.get('protocol') != 'pure-json/1'
                    or Path(source).is_absolute() or '..' in Path(source).parts
                    or not source.startswith('data/packages/installed/tools/')
                    or not source.endswith('.py') or spec['id'] in entries):
                raise ValueError('잘못된 부품 등록')
            entries[spec['id']] = {**spec, 'contract_hash': sha(json.dumps(spec, sort_keys=True).encode()),
                                   'baseline_version': sha((root / source).read_bytes())}
    return entries


def handler_fingerprint(pkg_dir):
    """허브 권한 코드는 전수 해시. 제한 자식의 소스 대신 보호된 등록/검사 계약을 해시한다."""
    pkg = Path(pkg_dir)
    manifest = pkg / 'runtime_components.json'
    isolated = set()
    if manifest.exists():
        for spec in strict_json(manifest.read_bytes()):
            source = Path(spec['source'])
            prefix = Path('data/packages/installed/tools') / pkg.name
            if (spec.get('protocol') != 'pure-json/1' or not source.is_relative_to(prefix)
                    or '..' in source.parts or source.name == 'handler.py'):
                raise ValueError('순수 부품 등록 경계가 유효하지 않습니다')
            isolated.add(source.relative_to(prefix).as_posix())
    h = hashlib.sha256()
    for path in sorted(pkg.rglob('*.py')):
        rel = path.relative_to(pkg).as_posix()
        if '__pycache__' in path.parts or path.name.startswith('test_') or rel in isolated:
            continue
        h.update(rel.encode()); h.update(b'\0'); h.update(path.read_bytes()); h.update(b'\0')
    if manifest.exists():
        h.update(b'runtime_components.json\0'); h.update(manifest.read_bytes()); h.update(b'\0')
    # 회원 공개 목록도 실행할 코드를 선택하는 권한 계약이다. 실제 로드한 패키지와 함께 묶는다.
    published = pkg / 'member_scripts.json'
    if published.is_file():
        h.update(b'member_scripts.json\0')
        h.update(published.read_bytes())
        h.update(b'\0')
    return h.hexdigest()[:16]
