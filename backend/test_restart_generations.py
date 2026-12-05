"""세대 기반 제어자(G1·G2·G6): 저장→후보→교체, 교체 후 실패→직전 세대 복구, 수리 반영은 현역을 살린다.

외부 송신 없음. 프로세스는 test_restart_controller.Adapter 대역. 실제 프로세스 시험은 test_restart_process.
"""
import json
import os
from pathlib import Path

import pytest
import boot_paths  # noqa: F401
import generation_store as gens
import restart_candidates
from restart_controller import Controller
from restart_protocol import atomic_json, control_dir, read_json, request
from test_restart_controller import Adapter, ticks


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.delenv("INDIEBIZ_PRODUCTION", raising=False)
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend/app.py").write_text("value = 1\n")
    adapter = Adapter()
    adapter.base = tmp_path
    clock = [100.0]
    ctl = Controller(tmp_path, tmp_path, adapter, clock=lambda: clock[0])
    # 첫 세대: 정본에서 봉인해 ACTIVE 로 둔다(제어자 start 와 같은 경로).
    candidate = ctl.prepare_candidate("fixture")
    ctl.save(phase="ACTIVE", generation="g1", worker={"pid": 11, "born": 1}, control_token="test",
             code_digest=candidate["generation"], generation_dir=candidate["generation_dir"],
             source_digest=candidate["source_digest"])
    return ctl, adapter, clock


def advance(clock, seconds):
    clock[0] += seconds


def settle(ctl, clock):
    """감시가 변경을 관측하고(1차 재고) 정착(2초)까지 기다린 뒤 후보를 준비하는 두 번의 재고 — 가짜 시계라 시간을 손으로 민다."""
    advance(clock, 3); ticks(ctl, 1)
    advance(clock, 3); ticks(ctl, 1)


def test_saved_edit_becomes_next_generation_without_commit(setup):
    """G1: 저장 → 정착 → 봉인 후보 → 교체. 활성 세대 바이트는 봉인 때 그대로."""
    ctl, adapter, clock = setup
    first = ctl.state["generation_dir"]
    (ctl.base / "backend/app.py").write_text("value = 2\n")
    ticks(ctl, 2)                       # 변경 관측(정착 대기 시작)
    assert ctl.state["watch"]["digest"] and not ctl.state.get("candidate")
    advance(clock, 3)                   # 정착
    ticks(ctl, 1)
    assert ctl.state["candidate"]["kind"] == "development"
    sealed = ctl.state["candidate"]["generation_dir"]
    assert (Path(sealed) / "backend/app.py").read_text() == "value = 2\n"
    ticks(ctl, 8)
    assert ctl.state["phase"] == "ACTIVE" and ctl.state["last_result"]["outcome"] == "restarted"
    assert ctl.state["generation_dir"] == sealed and adapter.spawns == 1
    assert ctl.state["previous"]["generation_dir"] == first
    assert ctl.state["source_digest"] == gens.execution_inventory(ctl.base)["digest"]
    gens.verify(sealed)
    gens.verify(first)                  # 직전 세대는 복구용으로 보존된다


def test_syntax_error_keeps_active_and_is_not_retried_until_source_changes(setup):
    """G2: 교체 전 실패(사전검사)는 현역 유지. 같은 입력은 다시 시도하지 않는다."""
    ctl, adapter, clock = setup
    (ctl.base / "backend/app.py").write_text("if broken\n")
    ticks(ctl, 2); advance(clock, 3); ticks(ctl, 3)
    failed = ctl.state["failed_sources"]
    assert len(failed) == 1 and next(iter(failed.values()))["outcome"] == "check_failed"
    assert adapter.spawns == 0 and adapter.stops == 0 and ctl.state["phase"] == "ACTIVE"
    advance(clock, 5); ticks(ctl, 3)
    assert adapter.spawns == 0 and not ctl.state.get("candidate")
    (ctl.base / "backend/app.py").write_text("value = 3\n")   # 고치면 다음 후보가 된다
    settle(ctl, clock); ticks(ctl, 10)
    assert adapter.spawns == 1 and ctl.state["last_result"]["outcome"] == "restarted"


def test_boot_failure_rolls_back_to_previous_generation_and_marks_source(setup):
    """G2: 교체 후 실패는 직전 정상 세대 복구. 실패한 원천은 변경 전까지 재시도하지 않는다."""
    ctl, adapter, clock = setup
    first = ctl.state["generation_dir"]
    (ctl.base / "backend/app.py").write_text("value = 2\n")
    ticks(ctl, 2); advance(clock, 3); ticks(ctl, 1)
    bad = ctl.state["candidate"]
    adapter.boot_failure = True
    spawned = []
    original = adapter.spawn
    def spawn(state):
        spawned.append(state["generation_dir"])
        adapter.boot_failure = state["generation_dir"] == bad["generation_dir"]
        original(state)
    adapter.spawn = spawn
    ticks(ctl, 14)
    assert ctl.state["phase"] == "ACTIVE", ctl.state["phase"]
    assert ctl.state["last_result"]["outcome"] == "rolled_back"
    assert ctl.state["generation_dir"] == first and spawned == [bad["generation_dir"], first]
    assert bad["source_digest"] in ctl.state["failed_sources"]
    assert ctl.state["failed_candidate"]["code_digest"] == bad["generation"]
    # 고장난 원천은 다시 후보가 되지 않는다; 정본이 바뀌어야 한다.
    advance(clock, 5); ticks(ctl, 4)
    assert not ctl.state.get("candidate") and len(spawned) == 2


def test_second_failure_after_rollback_is_failed_not_loop(setup):
    ctl, adapter, clock = setup
    (ctl.base / "backend/app.py").write_text("value = 2\n")
    ticks(ctl, 2); advance(clock, 3); ticks(ctl, 1)
    adapter.boot_failure = True
    ticks(ctl, 20)
    assert ctl.state["phase"] == "FAILED" and ctl.state["last_result"]["outcome"] == "recovery_unavailable"
    assert adapter.spawns == 2


def test_crash_relaunches_same_sealed_generation(setup):
    ctl, adapter, clock = setup
    gen = ctl.state["generation_dir"]
    (ctl.base / "backend/app.py").write_text("value = 2\n")   # 정본은 바뀌었지만
    adapter.running = False
    ticks(ctl, 8)
    assert ctl.state["phase"] == "ACTIVE" and ctl.state["generation_dir"] == gen
    assert (Path(gen) / "backend/app.py").read_text() == "value = 1\n"   # 크래시 복구는 검증된 같은 세대


def test_edits_during_swap_become_next_candidate_not_a_cancel(setup):
    ctl, adapter, clock = setup
    (ctl.base / "backend/app.py").write_text("value = 2\n")
    ticks(ctl, 2); advance(clock, 3); ticks(ctl, 3)
    assert ctl.state["phase"] in {"CHECKING", "DRAINING"}
    sealed = ctl.state["candidate"]["generation_dir"]
    (ctl.base / "backend/app.py").write_text("value = 3\n")       # 교체 중 또 저장
    ticks(ctl, 8)
    assert ctl.state["generation_dir"] == sealed and ctl.state["last_result"]["outcome"] == "restarted"
    settle(ctl, clock); ticks(ctl, 10)
    assert (Path(ctl.state["generation_dir"]) / "backend/app.py").read_text() == "value = 3\n"
    assert adapter.spawns == 2


def test_deferred_swap_resumes_when_the_worker_is_idle_and_not_before(setup):
    """배출 마감으로 미뤄진 교체는 붙들던 일이 끝나면 이어지고, 그 전에는 다시 배출을 시작하지 않는다.

    2026-11-19: 끝난 에이전트가 띄워 둔 앱이 배출을 붙들어 교체가 미뤄진 뒤, 앱이 사라져도 6시간 반 동안 옛 코드가
    돌았다. 감시자의 재요청 ID 가 이미 끝난(미뤄진) 요청과 같아 묻혔고, 그 뒤로는 '이미 준비한 후보'로 건너뛰었다.
    반대로 붙든 일이 남은 채 다시 배출하면 접수만 닫았다 열기를 되풀이한다 — 둘 다 막는다."""
    ctl, adapter, clock = setup
    adapter.busy = 1
    (ctl.base / "backend/app.py").write_text("value = 2\n")
    ticks(ctl, 2); advance(clock, 3); ticks(ctl, 3)
    assert ctl.state["phase"] == "DRAINING"
    ticks(ctl, 1)
    assert not adapter.accepting        # 배출 중에는 새 일을 받지 않는다
    advance(clock, 601); ticks(ctl, 3)
    assert ctl.state["phase"] == "ACTIVE" and ctl.state["last_result"]["outcome"] == "deferred"
    assert adapter.accepting and adapter.spawns == 0
    # 붙든 일이 남아 있는 동안: 다시 배출하지 않고 접수를 닫지 않는다. 그 사이의 새 저장도 같은 일을 기다린다.
    for value in (2, 2, 3, 3):
        (ctl.base / "backend/app.py").write_text(f"value = {value}\n")
        settle(ctl, clock); ticks(ctl, 3)
        assert ctl.state["phase"] == "ACTIVE" and adapter.accepting and adapter.spawns == 0
    # 일이 끝나면 지금 정본으로 교체가 이어진다.
    adapter.busy = 0
    settle(ctl, clock); ticks(ctl, 10)
    assert ctl.state["last_result"]["outcome"] == "restarted" and adapter.spawns == 1
    assert (Path(ctl.state["generation_dir"]) / "backend/app.py").read_text() == "value = 3\n"


def test_deferred_swap_of_the_same_source_resumes_with_a_new_request(setup):
    """정본이 그대로여도(후보 세대 ID 가 같아도) 미뤄진 교체는 이어진다 — 끝난 요청의 ID 를 다시 쓰지 않는다."""
    ctl, adapter, clock = setup
    adapter.busy = 1
    (ctl.base / "backend/app.py").write_text("value = 2\n")
    ticks(ctl, 2); advance(clock, 3); ticks(ctl, 3)
    first = ctl.state["request"]["request_id"]
    advance(clock, 601); ticks(ctl, 3)
    assert ctl.state["last_result"]["outcome"] == "deferred" and ctl.state["last_result"]["request_id"] == first
    adapter.busy = 0
    settle(ctl, clock); ticks(ctl, 10)
    done = ctl.state["last_result"]
    assert done["outcome"] == "restarted" and done["request_id"] != first and adapter.spawns == 1
    assert (Path(ctl.state["generation_dir"]) / "backend/app.py").read_text() == "value = 2\n"


def test_production_mode_does_not_watch_files(setup, monkeypatch):
    ctl, adapter, clock = setup
    monkeypatch.setenv("INDIEBIZ_PRODUCTION", "1")
    (ctl.base / "backend/app.py").write_text("value = 2\n")
    ticks(ctl, 2); advance(clock, 3); ticks(ctl, 5)
    assert adapter.spawns == 0 and not ctl.state.get("candidate")


def test_state_compact_and_results_carry_generation_identity(setup):
    ctl, adapter, clock = setup
    request(ctl.base, "cli", request_id="r1")
    ticks(ctl, 10)
    result = read_json(control_dir(ctl.base) / "results/r1.json")
    assert result["code_digest"] == ctl.state["code_digest"] and result["generation_dir"] == ctl.state["generation_dir"]
    from restart_controller import compact_status
    out = compact_status(ctl.state)
    assert "generation_dir" in out and isinstance(out.get("failed_sources", {}), dict)


def test_generation_prune_keeps_active_previous_and_pending(setup):
    ctl, adapter, clock = setup
    dirs = [ctl.state["generation_dir"]]
    for n in range(2, 7):
        (ctl.base / "backend/app.py").write_text(f"value = {n}\n")
        settle(ctl, clock); ticks(ctl, 12)
        assert ctl.state["phase"] == "ACTIVE" and ctl.state["last_result"]["outcome"] == "restarted"
        dirs.append(ctl.state["generation_dir"])
    store = restart_candidates.store_dir(ctl.base)
    existing = {p.name for p in store.iterdir() if p.is_dir()}
    assert Path(ctl.state["generation_dir"]).name in existing
    assert Path(ctl.state["previous"]["generation_dir"]).name in existing
    assert len(existing) <= 4


def test_generation_prune_removes_orphan_pycache(setup):
    """세대를 지우면 그 세대의 바이트코드 캐시(pycache/<code_digest>)도 거둔다 — 재기동마다 쌓이지 않는다."""
    from restart_protocol import pycache_dir
    ctl, adapter, clock = setup
    for n in range(2, 7):
        (ctl.base / "backend/app.py").write_text(f"value = {n}\n")
        settle(ctl, clock); ticks(ctl, 12)
        assert ctl.state["phase"] == "ACTIVE"
        (pycache_dir(ctl.base) / ctl.state["code_digest"]).mkdir(parents=True, exist_ok=True)
    (pycache_dir(ctl.base) / "unknown").mkdir(parents=True, exist_ok=True)
    restart_candidates.prune(ctl.base, ctl.code_root, {ctl.state["generation_dir"]})
    store = {p.name for p in restart_candidates.store_dir(ctl.base).iterdir() if p.is_dir()}
    caches = {p.name for p in pycache_dir(ctl.base).iterdir() if p.is_dir()}
    assert ctl.state["code_digest"] in caches
    assert caches <= store and len(caches) <= 4

def test_control_base_snapshot_verify_and_select(tmp_path):
    """G6: 정본의 제어 파일을 기반으로 봉인·검증하고, 실패한 기반은 이전 승인 기반으로 대신한다."""
    import control_base
    repo = Path(__file__).resolve().parents[1]
    base = tmp_path / "data"
    base.mkdir()
    cid, note = control_base.ensure(repo, tmp_path, support_root=repo)
    assert cid and note in {"promoted", "current"}
    chosen, chosen_id, _ = control_base.select(repo, tmp_path, support_root=repo)
    assert chosen_id == cid and (chosen / "VERIFIED").exists()
    assert (chosen / "backend/services/restart_controller.py").is_file()
    assert control_base.running_from(chosen / "backend/base/control_base.py") == cid
    # 실패 표시된 기반은 선택되지 않고 이전 기반이 남는다.
    control_base.mark_failed(tmp_path, cid, "boot failed")
    current = control_base.read_current(tmp_path)
    assert current["current"] is None and cid in current["failed"]


if __name__ == "__main__":
    import sys
    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))
