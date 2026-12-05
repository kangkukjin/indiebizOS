"""등록 스크립트(시험·빌드검증)가 함께 쓰는 검사 실행 부품.

검사는 정본에서 직접 돈다. 여기서 만드는 것은 그 실행의 관측(보고서·출력·대상 지문)이고, 통과 여부를 따로
저장하거나 다른 연산의 자격으로 쓰지 않는다 — 각인의 관문은 커밋 훅이다.
"""
import hashlib
import json
import os
import shlex
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
import boot_paths  # noqa: E402,F401
from logging_utils import mask_secrets
from python_environment_lock import fingerprint as environment_fingerprint
from check_results import invocation, summary


def save_output(root, text):
    text = mask_secrets(text)
    directory = Path(root) / 'data/spill/test_outputs'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (uuid.uuid4().hex + '.log')
    path.write_text(text, encoding='utf-8')
    excerpt = text if len(text) <= 6000 else text[:3000] + '\n… output_path에 전체 보존 …\n' + text[-3000:]
    return {'output': excerpt, 'output_path': str(path), 'truncated': len(text) > 6000}


def identity(root, files):
    hashes = {}
    for name in files:
        path = Path(root) / name.split('::', 1)[0]
        try:
            hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        except OSError:
            hashes[name] = None
    return {'workspace': str(Path(root).resolve()), 'selected_source_hashes': hashes,
            'environment_hash': environment_fingerprint(Path(root)),
            'scope': 'selected sources and environment'}


def independent_test(root, files, k, timeout):
    cmd = [sys.executable, '-m', 'pytest', '-p', 'no:warnings', '-rf', *files]
    if k:
        cmd += ['-k', k]
    command = shlex.join(cmd)
    spec = invocation(command, root)
    before = identity(root, files)
    env = {**os.environ, **spec['env'], **spec.get('observer_env', {})}
    failure_kind = None
    try:
        result = subprocess.run(spec['argv'], cwd=root, env=env, capture_output=True,
                                text=True, timeout=timeout)
        code, output = result.returncode, result.stdout + '\n' + result.stderr
    except subprocess.TimeoutExpired as exc:
        code, failure_kind = 124, 'timeout'
        output = '\n'.join(v.decode(errors='replace') if isinstance(v, bytes) else v
                           for v in (exc.stdout, exc.stderr, str(exc)) if v)
    except OSError as exc:
        code, failure_kind, output = 126, 'environment', str(exc)
    report = summary(spec, output, code)
    after = identity(root, files)
    if before != after:
        failure_kind = 'candidate_changed'
    scope = report.get('scope') or {}
    counts = {name: len(scope.get(name, [])) for name in ('passed', 'failed', 'skipped', 'not_run')}
    counts.update(errors=int(bool(report.get('error'))), collected=len(scope.get('collected', [])),
                  executed=len(scope.get('passed', [])) + len(scope.get('failed', [])),
                  test_report=report, command=command, evidence_kind='independent_execution',
                  before_identity=before, identity=after,
                  failure_kind=failure_kind, scope_observed=scope.get('observed', False))
    # Keep _run's established tuple interface for its consumers.
    return counts, scope.get('failed', []), code, output
