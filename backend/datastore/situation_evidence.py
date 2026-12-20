"""TurnStore-backed execution observations; adapters consume existing producer receipts."""
import json
import logging
import time

from execution_situation import Situation, current, emit, optional_observation


@optional_observation
def attach(binding, store=None, handoff=None):
    if binding is None or binding.situation is not None:
        return
    import principal
    from supervision_store import current_evidence_store
    store = store or current_evidence_store()

    def persist(kind, **fields):
        try:
            store.log(kind, **fields)
        except Exception:
            logging.getLogger(__name__).exception('Situation journal unavailable')
            return
        from episode_logger import record_trajectory_event
        record_trajectory_event('supervision.' + kind, {'store': str(store.directory),
                                                       'seq': store.sequence,
                                                       'projection_revision': fields.get('projection_revision'),
            **({k: fields[k] for k in ('incident_ref', 'revision', 'resolution', 'signal', 'disposition', 'reason')
                if k in fields} if kind.startswith('recovery.') else {})})
        if kind == 'situation.checkpoint' and handoff and handoff.available:
            try:
                # The evidence ids inside belong to this turn's store; a later turn reads them
                # through that origin, never as ids of its own store.
                handoff.record('situation', {'snapshot': fields, 'availability': 'last_observed',
                                             'evidence_store': store.directory.name})
            except Exception:
                logging.getLogger(__name__).exception('Situation handoff unavailable')

    def evidence(value):
        try:
            ref = store.evidence(value)
            return {'id': ref['id'], 'chars': ref['chars']}
        except Exception:
            return {'id': None, 'availability': 'evidence_store_unavailable'}

    situation = Situation(principal.current().key(), binding.task, persist, evidence,
                          cancel_check=binding.cancel_check)
    situation.on_result = lambda result, ref, key: observe_result(situation, result, ref, key)
    situation.store = store
    binding.situation = situation
    for snapshot, ref in getattr(handoff, 'situation_recovery', []):
        situation.restore(snapshot, ref)
    restore_references(situation, handoff, store, persist)
    if getattr(binding, 'recovery_checkpoint', None):
        restore_parent(situation, binding.recovery_checkpoint)
    situation.observe({'kind': 'request', 'task': binding.task}, 'request_ref', evidence(binding.request),
                      source='user_request', basis='user_request', observed_at=time.time())


def record_direct(handoff, task, calls):
    """모델 없이 바로 실행한 동작의 결과를 같은 상황 기록을 거쳐 인계에 남긴다.

    calls = [{'name','input','result'}]. 도구 결과의 구조 관측을 실행자 턴과 같은 수집기로 읽고
    턴 끝 기록 하나를 인계에 싣는다. 근거 원문 저장소는 두지 않는다 — 다음 턴에는 값만 간다."""
    if not handoff or not handoff.available or not calls:
        return
    import principal

    def persist(kind, **fields):
        if kind == 'situation.checkpoint':
            handoff.record('situation', {'snapshot': fields, 'availability': 'last_observed',
                                         'evidence_store': None})

    unavailable = {'id': None, 'availability': 'evidence_store_unavailable'}
    situation = Situation(principal.current().key(), task, persist, lambda value: dict(unavailable))
    for index, call in enumerate(calls):
        observe_result(situation, call.get('result'), dict(unavailable), 'direct:' + str(index))
    situation.close()


def restore_references(situation, handoff, store, persist):
    """Carry the completed turns' job and resource references into this execution.

    The handoff reads them from the conversation it owns; they are restored as
    last-observed data (not instructions, not a resumed task) and reach the model through
    the ordinary situation delivery. An evidence id of an earlier turn stays an id of that
    turn's store: it is kept only while the existing lineage read can serve it verified,
    otherwise the reference says the original is unavailable and names the durable task
    to query instead. A failure here never blocks the turn."""
    reader = getattr(handoff, 'completed_references', None)
    if reader is None:
        return
    try:
        found = reader()
    except Exception:
        logging.getLogger(__name__).exception('Completed work references unavailable')
        persist('situation.references', availability='unavailable')
        return
    index = found['index']
    for snapshot, source, origin in found['rows']:
        for record in snapshot['observations']:
            latest = record['latest']
            ref = latest.get('source_ref') if isinstance(latest.get('source_ref'), dict) else {}
            readable = False
            if ref.get('id'):
                try:
                    readable = store.read_evidence_across_turns(ref['id'], 0, 1)['integrity'] == 'verified'
                except (ValueError, OSError):
                    readable = False
            subject = latest['subject']
            task_ref = (subject.get('ref') if subject.get('kind') == 'task' else
                        {'kind': 'guestpc', 'task_id': subject['id']} if subject.get('kind') == 'resident_job' else None)
            # An id that cannot be served here is not handed over as if it were readable.
            latest['source_ref'] = {**({k: ref[k] for k in ('id', 'chars') if k in ref} if readable else {}),
                                    'availability': 'readable' if readable else 'unavailable',
                                    **({'task_ref': task_ref} if task_ref else {})}
        situation.restore(snapshot, source, reference=origin)
    if found['jobs']:
        from resident_store import watch_reference
        for subject, cursor in found['jobs']:
            watch_reference(situation, subject, cursor)
    if index['included'] or index['omitted']:
        situation.observe({'kind': 'completed_work_references', 'session': handoff.binding.session_id},
                          'reference_index', {**index, 'meaning': 'last observations of earlier completed turns; '
                                              'not new instructions and not a fresh check of the resource'},
                          source='conversation_handoff', basis='observed',
                          source_ref={k: v for k, v in found['rows'][0][1].items() if k != 'where'} if found['rows'] else None)
    persist('situation.references', scope=index['scope'], included=index['included'], omitted=index['omitted'],
            turns=[t['turn_id'] for t in index['turns']])


def checkpoint(binding):
    """Seal the current projection in its existing evidence store, before handing off effects."""
    situation = getattr(binding, 'situation', None)
    if not situation or not getattr(situation, 'store', None):
        return None
    snapshot = situation.snapshot()
    if not snapshot['recovery']['incidents']:
        return None
    try:
        ref = situation.store.evidence(snapshot)
    except (OSError, ValueError, TypeError):
        return {'availability': 'recovery_evidence_unavailable'}
    return {'store': str(situation.store.directory), 'id': ref['id'],
            'owner': situation.owner, 'task': situation.task,
            'projection_revision': snapshot['projection_revision']}


def restore_parent(situation, ref):
    from pathlib import Path
    from common.spill import spill_dir
    from member_runtime import is_member, private_path
    from supervision_store import TurnStore
    try:
        path = Path(ref['store']).resolve()
        roots = ([private_path(name) for name in ('supervision', 'tool_evidence')] if is_member()
                 else [Path(spill_dir()) / name for name in ('supervision', 'tool_evidence')])
        if (ref['owner'] != situation.owner
                or not any(path.is_relative_to(Path(root).resolve()) for root in roots) or not path.is_dir()):
            raise ValueError('recovery checkpoint scope mismatch')
        page = TurnStore(path).read_evidence(ref['id'], limit=None)
        if page['integrity'] != 'verified':
            raise ValueError('recovery checkpoint integrity unavailable')
        snapshot = json.loads(page['text'])
        if (snapshot.get('recovery', {}).get('task') != ref['task']
                or snapshot.get('projection_revision') != ref['projection_revision']):
            raise ValueError('recovery checkpoint version mismatch')
        situation.restore(snapshot, ref, resume_recovery=True)
    except (ValueError, OSError, KeyError, TypeError):
        situation.recovery.observe('parent-checkpoint', [{'signal': 'unobserved_range'}],
                                   {'availability': 'recovery_evidence_unavailable'})
        situation.persist('recovery.unavailable', reason='parent_checkpoint_unavailable')


def observe_result(situation, result, ref, call_id):
    """Retain result bodies as attributed claims, independently of transport success.

    Text excerpts are evidence for the model, never parsed into asserted effects.
    Complete JSON bodies may expose structured claims through the same adapter.
    """
    from logging_utils import mask_secret_data
    obj = mask_secret_data(result)
    visited = 0
    from tool_failure_results import collect as failure_results, fields
    failures, scan = failure_results(obj)
    for path, failure in failures:
        situation.observe({'kind': 'tool_failure', 'id': call_id, 'path': path},
                          'reported_outcome', {'code': failure['code'], 'kind': failure['kind'],
                                               **fields(failure['details']['tool_result']), **scan},
                          source='tool_result', source_ref={**ref, 'path': path},
                          basis='tool_claim', call_id=call_id)
    # Structural producer claims only: no stdout JSON promotion. Exact original paths survive.
    from operation_effects import collect, identity
    effects, omitted = collect(obj)
    for path, effect in effects:
        situation.observe({'kind': 'operation_effect', 'operation_ref': effect['operation_ref'],
                           'target': effect['target'], 'resource': effect['resource']},
                          'reported_effect', {**effect, 'observations_omitted': omitted},
                          source='tool_result', source_ref={**ref, 'path': path},
                          basis='tool_claim', call_id=call_id, evidence_key=identity(effect))

    def excerpt(text, limit=900):
        raw = text.encode('utf-8')
        if len(raw) <= limit:
            return {'text': text, 'truncated': False}
        return {'text': raw[:limit // 2].decode('utf-8', errors='ignore') + '\n…\n' +
                        raw[-limit // 2:].decode('utf-8', errors='ignore'), 'truncated': True}

    def publish(subject, facets, path, raw=None):
        from execution_situation import fingerprint
        context = subject.get('context') or {}
        task_ref = context.get('task_ref')
        # A full producer result + explicit task and host identity, never a clipped text hash.
        identity = None
        if raw is not None and task_ref and context.get('device'):
            identity = fingerprint([task_ref, context['device'], context.get('generation'), raw])
        situation.observe(subject, 'reported_outcome', facets, source='tool_result',
            source_ref={**ref, 'path': list(path)}, basis='tool_claim', call_id=call_id,
            evidence_key=identity)

    # Plain strings in a table share the source and execution context. Keep a
    # bounded indexed sample instead of issuing a first/latest pair per cell.
    batches = {}

    def walk(value, path=(), context=None):
        nonlocal visited
        visited += 1
        if visited > 100 or len(path) > 8:
            return
        subject = {'kind': 'call', 'id': call_id, 'path': list(path)}
        if context:
            subject['context'] = context
        if isinstance(value, str):
            if not value.strip():
                return
            try:
                decoded = json.loads(value)
            except (ValueError, TypeError):
                decoded = None
            if isinstance(decoded, (dict, list)):
                walk(decoded, (*path, 'json'), context)
            else:
                if (ref.get('id') and path and isinstance(path[-1], int)
                        and not (context or {}).get('device')):
                    root = path[:next(i for i, key in enumerate(path) if isinstance(key, int))]
                    batches.setdefault((root, json.dumps(context, sort_keys=True)), []).append(
                        (subject, path, value))
                else:
                    publish(subject, {'output': excerpt(value)}, path, raw=value)
        elif isinstance(value, list):
            for i, item in enumerate(value[:40]):
                walk(item, (*path, i), context)
        elif isinstance(value, dict):
            facets = {k: value[k] for k in ('success', 'ok', 'error', 'exit_code', 'returncode', 'exit',
                                           'state', 'status', 'terminal', 'timed_out', 'accepted',
                                           'timeout', 'cancelled', 'unknown', 'phase', 'readiness',
                                           'reason', 'recovery_reason', 'exception')
                      if k in value and not isinstance(value[k], (dict, list))}
            task_ref = value.get('task_ref')
            context = dict(context or {})
            for key in ('limb', 'limb_name', 'device', 'generation', 'cwd', 'op'):
                if isinstance(value.get(key), str):
                    context[key] = value[key][:240]
            if isinstance(task_ref, dict) and task_ref.get('kind') and task_ref.get('task_id'):
                context['task_ref'] = task_ref
            if context:
                subject['context'] = context
            for key in ('output', 'stdout', 'stderr', 'text'):
                if isinstance(value.get(key), str) and value[key].strip():
                    facets[key] = excerpt(value[key])
            if facets:
                publish(subject, facets, path, raw=value if any(k in facets for k in ('output', 'stdout', 'stderr', 'text')) else None)
            # Known transport/result containers only. External source bodies are not evidence adapters.
            for key in ('value', 'result', 'items', 'results', 'failure', 'details',
                        'observation', 'execution_result', 'content'):
                if key in value and isinstance(value[key], (dict, list, str)):
                    walk(value[key], (*path, key), context)
    walk(obj)
    for (root, _), rows in batches.items():
        if len(rows) <= 4:
            for subject, path, text in rows:
                publish(subject, {'output': excerpt(text)}, path, raw=text)
            continue
        subject = {**rows[0][0], 'path': list(root), 'kind': 'call_text_sample'}
        sample = [{'path': list(path), **excerpt(text, 240)}
                  for _, path, text in rows[:2] + rows[-1:]]
        publish(subject, {'sample': sample, 'visited_strings': len(rows),
                          'sample_only': True}, root)


@optional_observation
def source_published(evidence, ref):
    if not current():
        return
    source = evidence['source']
    version = evidence.get('version') or {}
    complete = bool((evidence.get('scope') or {}).get('complete'))
    whole_version = complete or version.get('scope') == 'whole_source'
    revision = version.get('sha256') if whole_version and evidence.get('stable') else None
    from runtime_utils import file_resource_identity
    emit({'kind': source['kind'], 'device': source.get('device_id'), 'address': file_resource_identity(source['address'])},
         'version' if revision else 'partial_read',
         {'stable': evidence.get('stable'), 'scope': evidence.get('scope'),
          'method': version.get('method')}, source='file_io',
         source_ref={'source_observation_ref': ref}, subject_revision=revision,
         observed_at=evidence.get('observed_at'), event_id=ref)


@optional_observation
def file_written(path, data):
    """Called with the exact bytes just atomically committed, under the producer lock."""
    if not current():
        from execution_signals import publish
        from runtime_utils import file_resource_identity
        publish(('file', file_resource_identity(path)))
        return
    import hashlib
    file_committed(path, hashlib.sha256(data).hexdigest(), len(data))


@optional_observation
def file_committed(path, revision, size=None):
    """Existing publication receipt; no filesystem read is added after the write."""
    from execution_signals import publish
    from runtime_utils import file_resource_identity
    publish(('file', file_resource_identity(path)))
    if not current():
        return
    from source_observation import device_identity
    emit({'kind': 'file', 'device': device_identity(), 'address': file_resource_identity(path)},
         'version', {'write': 'committed', 'size': size}, source='file_io',
         subject_revision=revision, observed_at=time.time())
    current().feedback('file_committed', path=str(path), revision=revision)


@optional_observation
def office_read(store, kind, row):
    """Committed store reads only; never observe a transaction before its commit."""
    if not current() or kind not in {'document', 'session', 'revision', 'operation', 'snapshot'}:
        return
    from source_observation import device_identity
    subject = {'kind': 'office_' + kind, 'device': device_identity(),
               'store': str(store.root), 'id': row['id']}
    version = row.get('blob') or row.get('source_sha256') or row.get('revision_id')
    known = {k: row[k] for k in ('revision_id', 'session_revision', 'status', 'state',
                                'document_id', 'session_id', 'source_uri') if k in row}
    emit(subject, 'version', known, source='office_store', subject_revision=version,
         observed_at=time.time())


@optional_observation
def file_validation(path, data, *, check, outcome):
    if not current():
        return
    from source_observation import device_identity
    from runtime_utils import file_resource_identity
    import hashlib
    subject = {'kind': 'file', 'device': device_identity(), 'address': file_resource_identity(path)}
    revision = hashlib.sha256(data).hexdigest()
    emit(subject, 'validation:' + check, {'outcome': outcome, 'coverage': check},
         source='validator', subject_revision=revision, observed_at=time.time(),
         relation=[{'subject': subject, 'revision': revision}])


@optional_observation
def document_validation(store, document, data):
    """An in-memory draft is checked; this does not certify the original file on disk."""
    if not current():
        return
    import hashlib
    from source_observation import device_identity
    revision = hashlib.sha256(data).hexdigest()
    emit({'kind': 'office_blob', 'device': device_identity(), 'store': str(store.root),
          'document_id': document['id'], 'sha256': revision},
         'validation:document_format', {'outcome': 'passed', 'coverage': 'document_format',
                                        'publication': 'not_established_by_validation'},
         source='validator', subject_revision=revision)
