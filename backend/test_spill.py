"""common.spill — 스필 루트 시임과 gc(최상위 24h·하위 트리 7일) 계약."""
import os
import time

import pytest

from common import spill


def _touch(path, age_s):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x")
    t = time.time() - age_s
    os.utime(path, (t, t))


def test_gc_is_top_level_only_and_gc_evidence_walks_subtrees_7d(tmp_path, monkeypatch):
    root = tmp_path / "spill"
    monkeypatch.setattr(spill, "_root", lambda: str(root))
    day = 24 * 3600
    _touch(root / "old_top.json", 2 * day)                                   # 최상위 24h 초과 → 삭제
    _touch(root / "new_top.json", 60)                                        # 최상위 신선 → 유지
    _touch(root / "tool_evidence" / "ns1" / "a.evidence.json", 8 * day)      # 하위 7일 초과 → 삭제, 빈 ns 제거
    _touch(root / "tool_evidence" / "ns2" / "b.evidence.json", 2 * day)      # 하위 7일 안 → 유지(최상위 24h 규칙 적용 안 됨)
    _touch(root / "supervision" / "turn1" / "events.jsonl", 9 * day)         # 삭제, 빈 턴 제거
    _touch(root / "supervision" / "turn2" / "events.jsonl", 60)              # 유지
    assert spill.gc() == 1                                                   # 티켓 경로의 gc 는 최상위만(싸게)
    assert not (root / "old_top.json").exists() and (root / "new_top.json").exists()
    assert (root / "tool_evidence" / "ns1" / "a.evidence.json").exists()
    assert spill.gc_evidence() == 2
    assert not (root / "tool_evidence" / "ns1").exists()
    assert (root / "tool_evidence" / "ns2" / "b.evidence.json").exists()
    assert not (root / "supervision" / "turn1").exists()
    assert (root / "supervision" / "turn2" / "events.jsonl").exists()
    assert (root / "tool_evidence").exists() and (root / "supervision").exists()   # 상위 디렉터리는 남긴다


def test_gc_evidence_leaves_the_files_it_is_told_to_keep(tmp_path, monkeypatch):
    """7일이 지나도 남길 파일은 부르는 쪽이 건넨다. 같은 폴더의 다른 파일은 그대로 지워지고 폴더는 남는다."""
    root = tmp_path / "spill"
    monkeypatch.setattr(spill, "_root", lambda: str(root))
    day = 24 * 3600
    turn = root / "supervision" / "turn1"
    for name in ("problem_chart.json", "problem_chart.md", "events.jsonl", "a.txt"):
        _touch(turn / name, 30 * day)
    _touch(root / "supervision" / "turn2" / "problem_chart.json", 30 * day)      # 건네지 않은 것은 이름이 같아도 지운다
    keep = {os.path.join(os.path.realpath(turn), name) for name in ("problem_chart.json", "problem_chart.md")}
    assert spill.gc_evidence(keep=keep) == 3
    assert sorted(os.listdir(turn)) == ["problem_chart.json", "problem_chart.md"]
    assert not (root / "supervision" / "turn2").exists()
    assert spill.gc_evidence(keep=keep) == 0                                      # 몇 번을 돌아도 남는다
    assert spill.gc_evidence() == 2 and not turn.exists()                         # 건네지 않으면 예전대로


def test_gc_keeps_running_ticket_whose_owner_is_alive(tmp_path, monkeypatch):
    root = tmp_path / "spill"
    monkeypatch.setattr(spill, "_root", lambda: str(root))
    import json
    p = root / "ticket_abc.json"
    _touch(p, 3 * 24 * 3600)
    monkeypatch.setattr("common.completion_contract.owner_alive", lambda owner: True)
    p.write_text(json.dumps({"status": "running", "owner": {"pid": os.getpid()}}))
    t = time.time() - 3 * 24 * 3600
    os.utime(p, (t, t))
    assert spill.gc() == 0 and p.exists()


def test_maintenance_bundle_wires_spill_gc_evidence():
    """일일 유지보수 번들이 spill.gc 를 부른다 — 번들 자체를 실행하지 않는다(실 포식·기억 정리가 돌아
    145초 걸리고 라이브 저장소를 만진다, 2026-10-04 실측). 배선은 소스로 확인한다."""
    import inspect
    from cognition import world_pulse_health as wph
    src = inspect.getsource(wph.run_maintenance_bundle)
    assert "spill.gc_evidence(" in src and "result['spill']" in src




def test_generation_code_uses_data_root_and_explicit_scope_precedence(tmp_path):
    # A real child import bypasses pytest's spill monkeypatch; the module's code
    # address simulates two retired generations without copying the repository.
    import json, subprocess, sys
    from pathlib import Path
    body = tmp_path / 'body'
    state = tmp_path / 'state'
    scope = tmp_path / 'private'
    script = """
import json, sys
from common import spill
body, state, scope = sys.argv[1:]
import os
os.environ['INDIEBIZ_BASE_PATH'] = body
os.environ.pop('INDIEBIZ_RUNTIME_STATE_DIR', None)
results=[]
for generation in ('first', 'second'):
    spill.__file__ = body + '/generations/' + generation + '/backend/common/spill.py'
    results.append(spill.spill_dir())
os.environ['INDIEBIZ_RUNTIME_STATE_DIR'] = state
results.append(spill.spill_dir())
token = spill._spill_root.set(scope)
results.append(spill.spill_dir())
spill._spill_root.reset(token)
print(json.dumps(results))
"""
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).parent)}
    completed = subprocess.run([sys.executable, '-c', script, str(body), str(state), str(scope)],
                               env=env, capture_output=True, text=True, check=True)
    assert json.loads(completed.stdout) == [str(body / 'data/spill')] * 2 + [str(state / 'spill'), str(scope)]
    assert not (body / 'generations').exists()


if __name__ == "__main__":                      # 러너는 하나 — pytest (2026-08-23 규약)
    import sys
    sys.exit(pytest.main([__file__, *sys.argv[1:]]))
