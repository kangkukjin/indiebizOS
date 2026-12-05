"""정본의 변경(바깥 개발 저장·에이전트 턴의 확정)을 봉인 세대 후보로 바꾸는 준비 서비스. 현역 프로세스는 건드리지 않는다.

설계 정본: docs/SELF_REPAIR_SYSTEM_REDESIGN_2026_10_27.md §5.2 (자동 반영) · docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md §4.4
(에이전트 턴의 변경은 거래다 — 확정하지 않은 변경을 쥔 턴이 열려 있는 동안 후보를 준비하지 않는다).

흐름: 파일 저장 → 변경 회수(정착 대기) → 스냅샷 봉인 → 사전검사(바이트·구문) → 교체 요청.
실패는 종류별로 다르게 남는다:
  - 복사 중 변경(CandidateChanged): 후보를 게시하지 않고 다음 tick 에 다시 회수한다.
  - 사전검사 실패: 그 원천 지문을 failed_sources 에 적고 현역을 유지한다. 같은 입력은 다시 시도하지 않는다.
  - 배출 마감으로 미뤄짐(DRAIN_HELD): 실패가 아니다. 현역이 쥔 일이 끝나면 지금 정본으로 이어 간다. 그 전에는
    다시 배출하지 않는다 — 붙든 일이 남은 채 배출을 되풀이하면 접수만 닫았다 열게 된다.
"""
import shutil
import time
from pathlib import Path

import generation_store as gens
from restart_protocol import control_dir, pycache_dir, read_json

QUIET_S = 2.0            # 마지막 변경 관측 뒤 이만큼 조용해야 스냅샷한다(편집기의 다중 파일 저장 창)
WATCH_INTERVAL_S = 2.0   # 정본 재고 주기
MAX_SNAPSHOT_RETRIES = 10
DRAIN_HELD = "drain_deadline_or_unknown"   # 제어자가 배출 마감·관측 불능으로 교체를 미룰 때 결과에 적는 note


def held(result):
    """배출 마감으로 미뤄져 끝난 결과인가. 취소·검사 실패 같은 다른 결말은 같은 입력을 되풀이하지 않는다."""
    return bool(result) and result.get("outcome") == "deferred" and result.get("note") == DRAIN_HELD


def worker_holds_work(ctl):
    """현역이 지금 쥔 일이 있는가 — 같은 tick 에 제어자가 관측한 last_owners. 현역이 죽어 있으면 배출할 것이 없다."""
    state = ctl.state
    if not ctl.adapter.alive(state.get("worker")):
        return False
    snap = state.get("last_owners") or {}
    return any(snap.get(k) != 0 for k in ("active_roots", "active_children", "pending_finalizers"))


def store_dir(base):
    return control_dir(base) / "generations"


def prepare(base, source_root, *, reason, inventory=None, extra=None):
    """정본 작업 트리 → 봉인 세대 + 사전검사. 반환 후보 dict. 예외는 호출자가 종류별로 처리한다."""
    manifest = gens.snapshot(source_root, store_dir(base), source_inventory=inventory,
                             extra={"reason": reason, **(extra or {})})
    gen_dir = store_dir(base) / manifest["generation"]
    gens.syntax_check(gen_dir, manifest)
    return {"generation": manifest["generation"], "generation_dir": str(gen_dir),
            "source_digest": manifest["source_digest"], "reason": reason,
            "file_count": manifest.get("file_count"), "prepared_at": time.time(),
            "environment": (manifest.get("environment") or {}).get("isolation")}


def sweep_dead_turns(ctl):
    """주인(워커)이 죽은 턴의 확정하지 않은 봉인 세대 변경을 되돌린다 — 턴은 끝날 때 스스로 닫지만 워커가 죽으면 못 닫는다.

    반환: 아직 살아 있는 턴이 쥔 목록([] = 쥔 턴 없음). 방금 되돌렸거나 워커를 관측하지 못했으면 None.
    모든 후보 준비(감시·재기동·복구 기동)가 봉인 직전에 이것을 지난다.
    """
    import turn_changes
    from program_boundary import sealed
    rows = turn_changes.holding(ctl.code_root, sealed)
    if not rows:
        return []
    worker = ctl.state.get("worker")
    observed = ctl.adapter.alive(worker)
    if observed is None:
        return None   # 관측 실패는 죽음이 아니다
    pids = {worker["pid"], *(m.get("pid") for m in ctl.adapter.tree(worker))} if observed else set()
    swept = turn_changes.sweep_dead(ctl.code_root, sealed, lambda pid: pid in pids)
    for row in swept:
        ctl.log_line(f"주인이 죽은 턴의 확정하지 않은 변경을 되돌림 turn={row['turn']} "
                     f"되돌림={row['restored']} 건드리지 않음={sorted(row['skipped'])}")
    return None if swept else rows


def verify_candidate(candidate, *, files=None):
    """교체 직전·spawn 직전 사본 바이트가 봉인 때와 같은지 확인한다."""
    return gens.verify(candidate["generation_dir"], files=files)


class Watcher:
    """실행 중 또는 부팅 실패 뒤의 정본 변경 감시. 같은 실패 지문은 반복하지 않는다."""

    def __init__(self, controller):
        self.controller = controller
        self.last_scan = 0.0
        self.last_digest = None
        self.held_logged = None
        self.turns_logged = None

    def open_turns_hold(self):
        """확정(apply)하지 않은 봉인 세대 변경을 쥔 에이전트 턴이 살아 있으면 True — 후보에 반쪽 턴을 넣지 않는다."""
        ctl = self.controller
        rows = sweep_dead_turns(ctl)
        if rows is None:
            return True    # 방금 되돌렸거나 관측 실패 — 다음 tick 이 새 지문으로 다시 본다
        if not rows:
            self.turns_logged = None
            return False
        key = tuple(sorted(row["turn"] for row in rows))
        if self.turns_logged != key:
            self.turns_logged = key
            ctl.log_line("후보 보류 — 확정하지 않은 변경을 쥔 턴이 열려 있다: "
                         + ", ".join(f"{row['turn']}({len(row['paths'])}건)" for row in rows))
        return True

    def tick(self):
        """변경이 정착했으면 후보를 준비해 교체 요청을 발급한다. 반환: 발급한 요청 또는 None."""
        ctl = self.controller
        now = ctl.clock()
        if now - self.last_scan < WATCH_INTERVAL_S:
            return None
        self.last_scan = now
        state = ctl.state
        inventory = gens.execution_inventory(ctl.code_root)
        digest = inventory["digest"]
        watch = dict(state.get("watch") or {})
        if digest == state.get("source_digest"):
            if watch:
                ctl.save(watch={})
            return None
        active = gens.read_manifest(state.get("generation_dir")) if state.get("generation_dir") else None
        if active and not any(active['files'].get(rel) != inventory['files'].get(rel)
                              for rel in active['files'].keys() | inventory['files'].keys()):
            if watch:
                ctl.save(watch={})
            return None
        if ctl.control_base_id:
            import control_base
            accepted = control_base.manifest_of(control_base.base_dir(ctl.base, ctl.control_base_id))
            # The worker watcher must not race ahead of a pending or failed control handover.
            if not accepted or any(inventory["files"].get(src) != accepted["files"].get(src)
                                   for src, _ in control_base._entries()):
                return None
            active = gens.read_manifest(state.get("generation_dir")) if state.get("generation_dir") else None
            if active:
                files = active["files"]
                changed = {rel for rel in files.keys() | inventory["files"].keys()
                           if files.get(rel) != inventory["files"].get(rel)}
                if changed <= control_base.CONTROL_ONLY_FILES:
                    if watch:
                        ctl.save(watch={})
                    return None
        failed = (state.get("failed_sources") or {}).get(digest)
        candidate = state.get("candidate") or {}
        if failed or candidate.get("source_digest") == digest:
            return None  # 같은 입력의 실패를 반복하지 않는다 / 이미 준비한 후보다
        if self.open_turns_hold():
            return None
        last = state.get("last_result") or {}
        if held(last) and worker_holds_work(ctl):
            # 배출 마감으로 미뤄진 뒤다. 붙든 일이 남은 채 다시 배출하면 접수만 닫았다 열기를 되풀이한다 — 현역이
            # 한가해질 때까지 기다린다(그 사이 정본이 또 바뀌어도 같다). 명시 재기동 요청은 이 길을 지나지 않는다.
            if self.held_logged != last.get("request_id"):
                self.held_logged = last.get("request_id")
                owners = [(o.get("label"), o.get("pid")) for o in (state.get("last_owners") or {}).get("owners", [])]
                ctl.log_line(f"미뤄진 교체 대기 — 현역이 쥔 일이 끝나면 이어 간다: {owners}")
            return None
        if watch.get("digest") != digest:
            ctl.save(watch={"digest": digest, "since": now, "attempts": 0})
            return None
        if now - watch["since"] < QUIET_S:
            return None
        try:
            prepared = prepare(ctl.base, ctl.code_root, reason="development_files", inventory=inventory)
        except gens.CandidateChanged as exc:
            attempts = watch.get("attempts", 0) + 1
            ctl.save(watch={"digest": digest, "since": now, "attempts": attempts})
            ctl.log_line(f"후보 준비 재시도({attempts}): {exc}")
            if attempts >= MAX_SNAPSHOT_RETRIES:
                ctl.record_failed_source(digest, "candidate_unstable", str(exc))
                ctl.save(watch={})
            return None
        except Exception as exc:  # 구문 오류·복사 실패 — 현역 유지, 같은 입력 재시도 금지
            ctl.record_failed_source(digest, "check_failed", f"{type(exc).__name__}: {exc}")
            ctl.save(watch={})
            return None
        from restart_protocol import request
        base_id = "files-" + (state.get("generation") or "cold") + "-" + prepared["generation"][:24]
        rid, attempt = base_id, 0
        # 배출 마감으로 미뤄져 끝난 요청은 같은 후보로 이어 가는 것이 맞다. 끝난 요청의 ID 를 다시 쓰면 결과가 이미
        # 있어 묻히고, 그 뒤로는 '이미 준비한 후보'로 건너뛴다(2026-11-19, 6시간 반 옛 코드). 다른 결말로 끝난
        # 요청의 ID 는 그대로 둔다 — 같은 입력의 실패를 되풀이하지 않는다.
        while held(read_json(control_dir(ctl.base) / "results" / (rid + ".json"))):
            attempt += 1
            rid = f"{base_id}-r{attempt}"
        req = request(ctl.base, "development_files", request_id=rid,
                      artifact_digest=prepared["generation"],
                      payload={"generation_dir": prepared["generation_dir"],
                               "source_digest": prepared["source_digest"], "kind": "development"})
        ctl.save(candidate={**prepared, "kind": "development", "request_id": rid}, watch={})
        ctl.log_line(f"개발 후보 준비 완료 generation={prepared['generation']} 요청 {rid}")
        return req


def prune(base, source_root, keep, log=lambda m: None):
    removed = gens.prune(store_dir(base), keep, source_root=source_root, log=log)
    prune_pycache(base, log=log)
    return removed


def prune_pycache(base, log=lambda m: None):
    """남은 세대가 없는 바이트코드 캐시(pycache/<code_digest>)를 지운다.

    워커는 세대마다 PYTHONPYCACHEPREFIX=pycache/<code_digest> 로 뜨므로(restart_process.spawn),
    세대를 지울 때 캐시를 함께 거두지 않으면 재기동마다 한 벌(~120MB)씩 끝없이 쌓인다.
    보존 기준은 세대 저장소에 남은 이름 — 현역·직전·후보·참조 중 세대는 gens.prune 이 이미 남긴다.
    """
    root = pycache_dir(base)
    store = store_dir(base)
    if not root.is_dir() or not store.is_dir():
        return []
    alive = {p.name for p in store.iterdir() if p.is_dir() and not p.name.startswith(".building-")}
    removed, failed = [], []
    for entry in root.iterdir():
        if not entry.is_dir() or entry.name in alive:
            continue
        try:
            shutil.rmtree(entry)
            removed.append(entry.name)
        except OSError as exc:
            failed.append(f"{entry.name} ({type(exc).__name__}: {exc})")
    if removed:
        log(f"바이트코드 캐시 정리: {len(removed)}개")
    if failed:
        log(f"바이트코드 캐시 정리 실패: {failed}")
    return removed
