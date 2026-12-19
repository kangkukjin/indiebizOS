"""Read exact runtime evidence edges; vocabulary and business-value names are not interpreted."""
import time
import uuid

from execution_situation import current, emit, optional_observation
from runtime_utils import file_resource_identity
from ibl_v2_completion import selected_events


def _identity(runtime):
    if not hasattr(runtime, '_situation_id'):
        runtime._situation_id = runtime.journal.run_id if runtime.journal else uuid.uuid4().hex
    return runtime._situation_id


def _sources(events):
    from source_observation import device_identity
    device = device_identity()
    found = {}
    for event in events:
        if event.get('incomplete'):
            continue
        for row in event.get('source_snapshot', []):
            if len(row) > 3 and row[3]:
                subject = {'kind': 'file', 'device': device, 'address': file_resource_identity(row[0])}
                found[(subject['address'], row[3])] = {'subject': subject, 'revision': row[3]}
    return list(found.values())


@optional_observation
def observe_event(runtime, eid):
    if not current():
        return
    event = runtime.trace[eid - 1]
    ref = {'ibl_run': _identity(runtime), 'event_id': eid}
    if event['kind'] == 'tool_evidence':
        for source in _sources([event]):
            emit(source['subject'], 'version', {'stable': True, 'scope': 'runtime_read'},
                 source='file_io', subject_revision=source['revision'], source_ref=ref,
                 observed_at=time.time())
    elif event['kind'] == 'assertion':
        dependencies = _sources(selected_events(runtime.trace, event['parents']))
        emit({'kind': 'ibl_assertion', **ref}, 'validation',
             {'passed': event['passed'], 'coverage': 'declared_predicate',
              'predicate_hash': event['predicate_hash'], 'dependencies_known': bool(dependencies)},
             source='ibl_runtime', source_ref=ref, relation=dependencies)


def _follow_used_file(situation, dependency):
    """실제로 사용한 파일의 관리 저장만 듣는다. 파일 감시기나 주기적인 조회는 만들지 않는다."""
    import principal
    if not principal.is_owner():
        return
    subject = dependency['subject']
    path = subject['address']
    key = ('file', path)

    def refresh():
        from ibl_signal_control import file_revision
        from execution_situation import fingerprint
        record_key = fingerprint([subject, 'version', 'file_io'])
        with situation.lock:
            observed = situation.records.get(record_key)
        if not observed:
            return
        try:
            revision = file_revision(path)
        except OSError:
            revision = None
        with situation.lock:
            # 다시 읽는 도중 더 새로운 주체 내 관측이 있었다면 그 관측을 유지한다.
            if situation.closed or situation.records.get(record_key) is not observed:
                return
            if observed['latest']['subject_revision'] != revision:
                situation.observe(subject, 'version', {'stable': revision is not None, 'scope': 'managed_change'},
                                  source='file_io', subject_revision=revision, observed_at=time.time())

    situation.watch(key, refresh, signal=key, push_only=True)


@optional_observation
def observe_result(runtime, binding):
    situation = current()
    if not situation or binding is None:
        return
    dependencies = _sources(selected_events(runtime.trace, binding.evidence))
    if dependencies:
        for dependency in dependencies[:128]:
            _follow_used_file(situation, dependency)
        emit({'kind': 'ibl_result', 'run': _identity(runtime)}, 'derived_result',
             {'plan_hash': runtime.plan.fingerprint, 'dependencies_known': True},
             source='ibl_runtime', relation=dependencies,
             source_ref={'ibl_run': _identity(runtime), 'roots': sorted(binding.evidence)})
