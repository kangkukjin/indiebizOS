"""기계 소유 파생물(어휘 사전·문서 마커 구간·폰 번들)을 턴의 변경과 함께 다룬다.

파생물은 원천의 결정적 함수이고 손으로 고치지 않는다. 그래서 턴이 빌더 입력을 고쳤으면
  - 확정(apply) 직전에 몸이 빌더를 돌리고, 바뀐 산출물을 그 턴의 변경으로 들인다(각인에 함께 실린다).
  - 되돌릴 때는 턴이 열린 뒤 바뀐 산출물도 함께 들여 같이 되돌린다(원천과 산출물이 같이 처음으로 돌아간다).
입력·산출 목록은 빌더가 선언한다(`--inputs-regex`·`--outputs-json`). 여기에 목록을 두지 않는다.
stdlib 과 turn_changes 만 쓴다 — 죽은 턴을 치우는 제어자 쪽에서도 돈다.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

import turn_changes

VOCABULARY = 'scripts/build_ibl_nodes.py'
BUNDLE = 'scripts/build_body_bundle.py'
BUNDLE_INPUTS = ('backend/', BUNDLE, 'scripts/check_backend_layers.py')
BUNDLE_OUTPUTS = ('data/bodies/android.engine.json',)
ASK_TIMEOUT_S = 120
BUILD_TIMEOUT_S = 600


def _run(repo, args, timeout, python=None, index=None):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
    if index:
        env['GIT_INDEX_FILE'] = index
    return subprocess.run([python or sys.executable, *args], cwd=str(repo), capture_output=True, text=True,
                          timeout=timeout, env=env)


@contextmanager
def _candidate_index(repo, paths):
    """각인에 실릴 경로를 얹은 임시 색인(정본 색인은 그대로). 빌더가 추적 파일을 세는 집합이 각인 때와 같아진다 —
    이 턴이 만든 새 파일은 아직 추적 전이라, 이것 없이는 문서 마커의 수치가 각인 관문의 검사와 어긋난다.
    만들지 못하면 None 을 준다(빌더는 정본 색인으로 돈다)."""
    handle, index = tempfile.mkstemp(prefix='derived-index-')
    os.close(handle)
    os.unlink(index)
    env = dict(os.environ, GIT_INDEX_FILE=index)
    ready = False
    try:
        head = subprocess.run(['git', '-C', str(repo), 'rev-parse', '-q', '--verify', 'HEAD'],
                              capture_output=True, env=env).returncode == 0
        seeded = subprocess.run(['git', '-C', str(repo), 'read-tree', 'HEAD' if head else '--empty'],
                                capture_output=True, env=env).returncode == 0
        ready = seeded and (not paths or subprocess.run(['git', '-C', str(repo), 'add', '-A', '--', *paths],
                                                        capture_output=True, env=env).returncode == 0)
    except OSError:
        ready = False
    try:
        yield index if ready else None
    finally:
        for leftover in (index, index + '.lock'):
            if os.path.exists(leftover):
                os.unlink(leftover)


def _vocabulary_inputs(repo, paths, python=None):
    """paths 가운데 어휘·문서 빌더의 입력이 있는가. 빌더에게 묻지 못하면 있다고 본다(건너뛰지 않는다)."""
    if not (Path(repo) / VOCABULARY).is_file():
        return False
    try:
        done = _run(repo, [VOCABULARY, '--inputs-regex'], ASK_TIMEOUT_S, python)
        pattern = re.compile(done.stdout.strip().splitlines()[-1]) if done.returncode == 0 and done.stdout.strip() else None
    except (OSError, re.error, subprocess.SubprocessError):
        pattern = None
    return True if pattern is None else any(pattern.match(path) for path in paths)


def _vocabulary_outputs(repo, python=None):
    try:
        done = _run(repo, [VOCABULARY, '--outputs-json'], ASK_TIMEOUT_S, python)
        declared = json.loads(done.stdout)
        return [*declared['files'], *sorted({row[0] for row in declared['documents']})]
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
        return []


def _bundle_inputs(repo, paths):
    return (Path(repo) / BUNDLE).is_file() and any(path.startswith(BUNDLE_INPUTS) for path in paths)


def _changed(repo, turn):
    record = turn_changes.read(repo, turn) or {}
    return sorted(rel for rel, entry in record.get('exact', {}).items() if entry['pre'] != entry['post'])


def fold(repo, turn, python=None):
    """턴의 변경에 빌더 입력이 있으면, 턴이 열린 뒤 바뀐 선언 산출물을 그 턴의 변경으로 들인다. 들인 경로 목록."""
    paths = _changed(repo, turn)
    outputs = []
    if paths and _vocabulary_inputs(repo, paths, python):
        outputs += _vocabulary_outputs(repo, python)
    if paths and _bundle_inputs(repo, paths):
        outputs += BUNDLE_OUTPUTS
    return turn_changes.adopt(repo, turn, outputs) if outputs else []


def build(repo, turn, python=None):
    """확정 직전. 턴이 빌더 입력을 고쳤으면 빌더를 돌리고 산출물을 들인다.

    반환: {'results': [{builder, passed, detail}], 'adopted': [경로]}. 빌더가 실패하면 그 말을 그대로 싣는다 —
    고칠 것은 원천이고, 각인 관문(커밋 훅)이 같은 검사를 다시 한다.
    """
    paths = _changed(repo, turn)
    results = []
    wanted = [(builder, args) for builder, needed, args in (
        (VOCABULARY, paths and _vocabulary_inputs(repo, paths, python), [VOCABULARY]),
        (BUNDLE, paths and _bundle_inputs(repo, paths), [BUNDLE, 'android'])) if needed]
    if wanted:
        # 각인에 실릴 경로만 얹는다 — 남의 변경이 깔려 각인에서 빠질 경로까지 세면 수치가 각인 관문과 어긋난다.
        with _candidate_index(repo, turn_changes.commit_split(repo, turn, paths)[0]) as index:
            for builder, args in wanted:
                try:
                    done = _run(repo, args, BUILD_TIMEOUT_S, python, index)
                    results.append({'builder': builder, 'passed': done.returncode == 0,
                                    'detail': ((done.stdout or '') + (done.stderr or '')).strip()[-1500:]})
                except (OSError, subprocess.SubprocessError) as exc:
                    results.append({'builder': builder, 'passed': False, 'detail': str(exc)})
    return {'results': results, 'adopted': fold(repo, turn, python)}
