"""확정(apply)한 변경의 세대 교체 결과를 그 대화에 한 번 알린다.

설계 정본: docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md §4.4.

에이전트 턴이 봉인 세대의 원천을 확정하면 턴 기록에 "교체를 기다린다"는 한 줄이 남는다(turn_changes 의 swap).
교체는 제어자가 평소대로 한다(감시 → 봉인 → 배출 → 교체, 실패하면 직전 세대 복구). 새로 뜬(또는 그대로인)
워커가 ACTIVE 에서 그 한 줄을 읽어 결말을 정한다.

  올랐다        현역 세대의 바이트가 확정한 내용과 같다 → 대화에 통지.
  실패했다      지금 정본이 제어자의 failed_sources 에 있다(봉인 전 검사 실패·교체 뒤 부팅 실패).
                현역 세대와 정본의 차이가 기다리는 턴들의 확정 변경뿐이면 정본을 턴 전 내용으로 되돌리고
                되돌림을 각인한다(시도본은 보관). 바깥 변경이 섞였으면 정본을 건드리지 않고 사실만 알린다.
  아직이다      둘 다 아니다(다른 턴이 쥐고 있거나 배출 대기) → 다음에 다시 본다.
  교체가 없다    기다리는 경로가 어느 세대에도 실리지 않는다(시험 파일·무시되는 파일 — carried) → 그렇다고 알린다.
  덮였다        확정 뒤에 정본에서 다시 바뀌었고 그 뒤의 내용이 운영에 올랐다(superseded) → 그렇다고 알린다.

통지는 대화의 늦은 결과로 간다(late_results) — 화면에 뜨고, 다음 턴의 실행자가 읽는다. 자동으로 이어 도는
턴은 없다. 다시 고치려면 주인의 다음 말이 필요하다.
"""
import importlib.util
import threading
import time
from pathlib import Path

_lock = threading.Lock()
_last_scan = 0.0
SCAN_INTERVAL_S = 5.0


def _short(paths, limit=6):
    paths = sorted(paths)
    return ', '.join(paths[:limit]) + (f' 외 {len(paths) - limit}건' if len(paths) > limit else '')


def commit_revert(repo, record, paths):
    """되돌린 경로를 각인한다. 반환: (커밋 id 또는 None, 실패 사유 또는 '')."""
    from tool_loader import get_tools_path
    source = Path(get_tools_path()) / 'system_essentials' / 'body_ops.py'
    spec = importlib.util.spec_from_file_location('swap_notice_body_ops', source)
    body_ops = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(body_ops)
    original = ((record.get('swap') or {}).get('commit') or '')[:12]
    message = '되돌림: 세대 교체 실패' + (f' — {original} 의 변경을 턴 전 내용으로' if original else '')
    done = body_ops.op_commit({'message': message, 'paths': list(paths)}, trusted_root=str(repo))
    if not done.get('success'):
        return None, str(done.get('message') or done.get('error') or '')[:400]
    return (done.get('items') or [{}])[0].get('커밋'), ''


def live_files():
    """현역 세대의 파일 지문 {상대 경로: sha256}. 읽지 못하면 빈 사전."""
    import generation_store as gens
    from restart_protocol import control_dir, read_json
    from runtime_utils import get_base_path
    try:
        state = read_json(control_dir(get_base_path()) / 'state.json') or {}
        manifest = gens.read_manifest(state['generation_dir']) if state.get('generation_dir') else None
    except Exception:
        return {}
    return (manifest or {}).get('files') or {}


def carried(repo, relatives, live=None):
    """경로들 가운데 세대 교체로만 운영에 오르는 것 — 세대의 실행 입력(지금 정본의 재고)이거나 현역 세대에 든 경로.

    봉인 나무 안에 있어도 세대에 실리지 않는 파일이 있다(시험 파일·git 이 무시하는 파일 — generation_store 의 재고가
    정한다). 그런 경로는 어느 세대에도 오르지 않으므로 교체를 기다리면 끝이 없다. 확정(apply)이 기다림을 적을 때와
    settle 이 결말을 정할 때 같은 이 함수를 쓴다. 재고를 읽지 못하면 전부 기다린다(옛 동작).
    """
    import generation_store as gens
    relatives = list(relatives)
    if not relatives:
        return []
    try:
        inputs = gens.code_files(repo)
    except Exception:
        return relatives
    live = live_files() if live is None else live
    return [rel for rel in relatives if rel in inputs or rel in live]


def _source_sha(repo, rel):
    """지금 정본에 있는 그 경로의 지문. 없으면 None."""
    import generation_store as gens
    try:
        return gens._sha(Path(repo) / rel)
    except (FileNotFoundError, IsADirectoryError):
        return None


def deliver(record, text):
    """그 턴의 대화에 늦은 결과로 전달한다. 대화가 없는 턴(직접 표면 등)은 로그로만 남는다."""
    target = record.get('conversation')
    if not target:
        print('[교체 통지] 대화 없는 턴 ' + str(record.get('turn')) + ': ' + text)
        return False
    from late_results import deliver as late
    late(target, 'swap:' + str(record['turn']), text, kind='swap')
    return True


def settle(repo, state, *, notify=deliver, commit=commit_revert, inventory=None):
    """교체를 기다리는 턴들의 결말을 정한다. 반환: [(턴, 결말)]. 아직인 턴은 건드리지 않는다."""
    import generation_store as gens
    import turn_changes
    waiting = turn_changes.awaiting_swap(repo)
    manifest = gens.read_manifest(state.get('generation_dir')) if state.get('generation_dir') else None
    if not waiting or not manifest:
        return []
    live, done, pending = manifest['files'], [], []
    for record in waiting:
        paths = (record.get('swap') or {}).get('paths') or {}
        if record['swap'].get('state') == 'reverting':   # 되돌리다 끊긴 턴 — 남은 절반(각인·결말·통지)을 마친다
            done.append(_revert(repo, record, record['swap'].get('failure') or '', notify, commit))
            continue
        if not all(live.get(rel) == sha for rel, sha in paths.items()):
            # 세대에 실리지 않는 경로는 기다릴 것이 아니다 — 실리는 경로만으로 다시 본다.
            wanted = set(carried(repo, paths, live))
            paths = {rel: sha for rel, sha in paths.items() if rel in wanted}
            if not paths:
                outside = sorted((record['swap'].get('paths') or {}))
                turn_changes.settle_swap(repo, record['turn'], 'not_needed', outside=outside)
                _notify(notify, record, (
                    f"[세대 교체 없음] 이 대화의 턴이 교체를 기다린다고 적은 경로({_short(outside)})는 세대에 실리지 않는 "
                    '파일(시험 파일 등)입니다. 세대 교체는 일어나지 않고 더 올 통지도 없습니다. 확정한 변경은 정본에 '
                    '쓰인 그대로이며, 봉인 나무 밖의 변경은 쓴 때부터 반영돼 있습니다.'))
                done.append((record['turn'], 'not_needed'))
                continue
            # 확정 뒤에 정본에서 다시 바뀌었고 그 뒤의 내용이 이미 운영에 오른 경로 — 이 턴이 확정한 바이트는
            # 어느 세대에도 실리지 않는다. 기다리면 끝이 없다(2026-12-09 의 턴이 8일을 기다리며 5초마다 재고를 셌고,
            # 끝내 남의 부팅 실패를 제 실패로 통지받았다). 열린 턴이 잠깐 고친 것은 후보가 되지 않으므로 여기 들지 않는다.
            moved = sorted(rel for rel, sha in paths.items() if live.get(rel) != sha and live.get(rel) == _source_sha(repo, rel))
            if moved:
                rest = {rel: sha for rel, sha in paths.items() if rel not in moved}
                if all(live.get(rel) == sha for rel, sha in rest.items()):
                    turn_changes.settle_swap(repo, record['turn'], 'superseded', superseded=moved,
                                             generation=state.get('generation'))
                    _notify(notify, record, (
                        f"[세대 교체 — 이후 변경에 덮임] 이 대화의 턴이 확정한 변경 가운데 {_short(moved)} 은(는) 확정 뒤에 "
                        '정본에서 다시 바뀌었고, 지금 운영에는 그 뒤의 내용이 올라 있습니다. 이 턴이 확정한 내용 그대로는 '
                        '오르지 않으며 더 올 통지도 없습니다.'
                        + (f" 나머지 {len(rest)}건은 확정한 내용대로 운영에 올랐습니다: {_short(rest)}." if rest else '')))
                    done.append((record['turn'], 'superseded'))
                    continue
            if not all(live.get(rel) == sha for rel, sha in paths.items()):
                pending.append(record)
                continue
        swap = record['swap']
        turn_changes.settle_swap(repo, record['turn'], 'active', generation=state.get('generation'))
        _notify(notify, record, (
            f"[세대 교체 완료] 이 대화의 턴이 확정한 변경 {len(paths)}건이 운영에 올랐습니다: {_short(paths)}"
            + (f" (커밋 {str(swap.get('commit'))[:12]})" if swap.get('commit') else '')
            + '. 운영에서의 동작 확인은 아직 하지 않았습니다.'))
        done.append((record['turn'], 'active'))
    if not pending:
        return done
    inventory = inventory or gens.execution_inventory(repo)
    failed = (state.get('failed_sources') or {}).get(inventory['digest'])
    if not failed:
        return done   # 아직 교체 전이다
    why = f"{failed.get('outcome')}: {str(failed.get('note') or '')[:300]}"
    changed = {rel for rel in live.keys() | inventory['files'].keys() if live.get(rel) != inventory['files'].get(rel)}
    owned = set().union(*((record['swap'].get('paths') or {}) for record in pending))
    if not changed <= owned:
        # 누구의 변경이 실패의 원인인지 알 수 없다 — 남의 변경을 되돌리지 않는다.
        for record in pending:
            turn_changes.settle_swap(repo, record['turn'], 'failed', failure=why, outside=sorted(changed - owned)[:20])
            _notify(notify, record, (
                f"[세대 교체 실패] 확정한 변경이 든 후보가 실패했습니다({why}). 운영은 직전 세대 그대로입니다. "
                f"현역 세대와 정본의 차이에 이 턴의 확정 밖 변경이 섞여 있어({_short(changed - owned)}) 정본은 되돌리지 "
                '않았습니다. 같은 원천은 다시 시도되지 않습니다 — 정본을 고치면 다음 후보가 됩니다.'))
            done.append((record['turn'], 'failed'))
        return done
    for record in sorted(pending, key=lambda row: -((row.get('swap') or {}).get('at') or 0)):   # 나중 턴부터
        turn_changes.settle_swap(repo, record['turn'], 'reverting', failure=why)
        done.append(_revert(repo, record, why, notify, commit))
    return done


def _revert(repo, record, why, notify, commit):
    """실패한 확정을 정본에서 되돌리고 결말을 적고 알린다. 도중에 끊겨도 다음 판정이 여기서 마저 한다."""
    import turn_changes
    result = turn_changes.undo_applied(repo, record['turn'])
    undone = (turn_changes.read(repo, record['turn']) or {}).get('undone') or {}
    restored = sorted(set(result['restored']) | (set((record['swap'].get('paths') or {})) & set(undone)))
    commit_id, commit_error = None, ''
    if restored:
        try:
            commit_id, commit_error = commit(repo, record, restored)
        except Exception as exc:   # 각인이 깨져도 되돌린 사실은 적고 알린다 — 정본은 이미 턴 전 내용이다
            commit_error = f'{type(exc).__name__}: {exc}'[:400]
    turn_changes.settle_swap(repo, record['turn'], 'reverted', failure=why, restored=restored,
                             skipped=result['skipped'], revert_commit=commit_id)
    parts = [f"[세대 교체 실패 — 되돌림] 확정한 변경이 든 후보가 실패했습니다({why}). 운영은 직전 세대 그대로입니다.",
             f"정본의 변경 {len(restored)}건을 턴 전 내용으로 되돌렸습니다: {_short(restored)}."
             if restored else '정본에서 되돌린 경로는 없습니다.']
    if commit_id:
        parts.append(f'되돌림 커밋 {str(commit_id)[:12]}.')
    elif restored:
        parts.append('되돌린 내용은 아직 커밋되지 않았습니다' + (f'({commit_error})' if commit_error else '') + '.')
    if result['skipped']:
        parts.append('다른 변경이 얹혀 건드리지 않은 경로: ' + _short(result['skipped']) + '.')
    parts.append(f'시도본은 보관돼 있어 주인의 턴이 [self:patch]{{op:"apply", key:"{record["turn"]}"}} 로 다시 꺼내 고칠 수 있습니다.')
    _notify(notify, record, ' '.join(parts))
    return record['turn'], 'reverted'


def _notify(notify, record, text):
    try:
        notify(record, text)
    except Exception as exc:   # 결말 기록은 끝났다. 전달 실패는 로그로 남긴다
        print(f"[교체 통지] 전달 실패 turn={record.get('turn')}: {type(exc).__name__}: {exc} / {text}")


def kick():
    """activate 는 반복된다. ACTIVE 에서, 기다리는 턴이 있을 때만 뒤에서 한 번씩 본다."""
    import runtime_work
    import turn_changes
    from restart_protocol import control_dir, read_json
    from runtime_utils import get_base_path, get_source_root
    global _last_scan
    work = runtime_work.registry()
    if not work or work.phase != 'ACTIVE' or time.monotonic() - _last_scan < SCAN_INTERVAL_S:
        return
    if not _lock.acquire(False):
        return
    started = False
    try:
        _last_scan = time.monotonic()
        repo = get_source_root()
        if not turn_changes.awaiting_swap(repo):
            return
        state = read_json(control_dir(get_base_path()) / 'state.json') or {}

        def worker():
            try:
                for turn, outcome in settle(repo, state):
                    print(f'[교체 통지] turn={turn} → {outcome}')
            except Exception as exc:
                print(f'[교체 통지] 판정 실패: {type(exc).__name__}: {exc}')
            finally:
                _lock.release()

        with runtime_work.service_scope():
            callback = runtime_work.bind_lease(worker, 'swap-notice')
            try:
                threading.Thread(target=callback, daemon=True, name='swap-notice').start()
                started = True
            except Exception:
                callback.release()
                raise
    finally:
        if not started:
            _lock.release()
