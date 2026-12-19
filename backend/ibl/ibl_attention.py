"""실행 중인 주인 턴에서 실제 읽은 로컬 자료에만 주의를 기울인다."""
import os
import stat
import threading
import time
from dataclasses import replace

from execution_situation import current, fingerprint
from ibl_signal_control import file_sources, MAX_BYTES, RowSelection
from ibl_v2_completion import selected_events
from ibl_v2_ir import Fault


def _rule(entry):
    return {'action': entry} if isinstance(entry, str) else entry


def validate(names, registry=None):
    if names is None:
        return None

    def action(k):
        return (isinstance(k, str) and 0 < len(k) <= 128 and k.count(':') == 1
                and all(k.split(':')) and (registry is None or k in registry))

    def fields(keys, check):
        return (isinstance(keys, list) and 0 < len(keys) <= 8
                and all(check(k) for k in keys) and len(set(keys)) == len(keys))

    def name(k):
        return isinstance(k, str) and 0 < len(k) <= 80

    seen = set()
    allowed = {'action', 'before', 'match', 'fields'}
    if registry is not None:
        allowed |= {'rows', 'where'}
    if not isinstance(names, list) or len(names) > 8:
        raise Fault('ATTENTION', 'attention은 액션 또는 조건 0~8개입니다.', kind='compile')
    for entry in names:
        rule = _rule(entry)
        if (not isinstance(rule, dict) or rule.keys() - allowed or not action(rule.get('action'))
                or rule['action'] in seen or 'before' in rule and not fields(rule['before'], action)
                or 'fields' in rule and not fields(rule['fields'], name)
                or 'match' in rule and not (
                    isinstance(rule['match'], dict) and 0 < len(rule['match']) <= 8 and
                    all(name(k) and (type(v) in (int, float, bool) or isinstance(v, str) and len(v) <= 256)
                        for k, v in rule['match'].items()))
                or ('rows' in rule or 'where' in rule) and not (
                    name(rule.get('rows')) and isinstance(rule.get('where'), str) and len(rule['where']) <= 1024)):
            raise Fault('ATTENTION', '감각마다 현재 액션 하나와 선택 조건을 지정하세요. before는 영향받는 액션 목록입니다.',
                        kind='compile')
        seen.add(rule['action'])
    return sorted(names, key=lambda item: _rule(item)['action'])


def prepare_selection(names, plan, inputs, request):
    """명시된 읽기 전용 후보 반환에만 적용한다. 저장 인자·완료 검사·재개 결과를 바꾸지 않는다."""
    rules = [_rule(x) for x in names or () if 'where' in _rule(x)]
    if not rules:
        return None
    rule = rules[0]
    rows = inputs.get(rule['rows'])
    from ibl_v2_repair_graph import walk
    statements = plan.root.data.get('statements') or [plan.root]
    last = statements[-1]
    ref = last.data.get('value') if last.kind == 'return' else None
    if (len(rules) != 1 or not ref or ref.kind != 'ref' or ref.data['name'] != rule['rows']
            or any(request.get(k) for k in ('resume', 'repair', 'reuse', 'completion'))
            or any(n.kind in ('return', 'assert') for n in walk(statements[:-1]))
            or plan.effects - {'pure', 'read_external', 'unknown'}
            or not isinstance(rows, list) or not 0 < len(rows) <= 128
            or not all(isinstance(row, dict) and not row.get('_error') and row.get('success') is not False
                       for row in rows)):
        raise Fault('ATTENTION', '선별은 새 읽기 전용 실행에서 입력 1~128행을 return $입력명으로 반환할 때만 가능합니다.',
                    kind='compile')
    from ibl_function_control import replacement_plan
    try:
        predicate = replacement_plan(rule['where'], {'params': {'row': 'Unknown', 'current': 'Unknown'}})
    except ValueError as exc:
        raise Fault('ATTENTION', str(exc), kind='compile') from exc
    return rule['action'], rule['rows'], predicate


def _stamp(path):
    try:
        info = os.stat(path, follow_symlinks=False)
        if stat.S_ISREG(info.st_mode) and info.st_size <= MAX_BYTES:
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    except FileNotFoundError:
        return 'missing'
    except OSError:
        pass
    return None


def _focus(value, rule):
    from common.value_semantics import values_equal
    if 'match' not in rule and 'fields' not in rule:
        return value
    rows = value if isinstance(value, list) else [value]
    if not all(isinstance(row, dict) for row in rows):
        raise ValueError('레코드가 필요합니다')
    if 'match' in rule:
        rows = [r for r in rows if all(k in r and values_equal(r[k], v) for k, v in rule['match'].items())]
        if len(rows) != 1:
            raise ValueError('대상이 없거나 유일하지 않습니다')
    if 'fields' in rule:
        rows = [{k: r[k] for k in rule['fields']} for r in rows]
    return rows if isinstance(value, list) and 'match' not in rule else rows[0]


class Watch:
    """직접 사용한 값의 판본과 계획상 필요한 항목의 판본을 따로 비교한다."""
    def __init__(self, action, source, rule, file_state=None, selection=None):
        self.action, self.rule = action, rule
        # 같은 접수증을 발급한 액션과 상태를 조회한 액션의 기준은 서로 다를 수 있다.
        self.key = ('attention', action, source.key)
        self.source = replace(source, initial=None)
        self.signal = source.signal or source.key
        self.stamp = None
        self.lock = threading.Lock()
        self.selection = selection
        self.decision = None
        # 접수 사실과 상태 스냅샷을 구별한다. 선별식은 실제 값이 바뀌면 다시 평가해야 한다.
        self.progress = source.progress if not (selection or 'fields' in rule or 'match' in rule) else None
        self.stage = source.initial if self.progress else None
        self.interrupted = False
        self.full = source.revision
        self.base = self.latest = self.evaluate(source.initial, self.full)
        if source.path:
            stamp = _stamp(source.path)
            if isinstance(stamp, tuple) and (stamp[3], stamp[2]) == file_state:
                self.stamp = stamp
            from source_observation import device_identity
            self.subject = {'kind': 'file', 'device': device_identity(), 'address': source.path}
            self.producer = 'file_io'
        else:
            self.subject = {'kind': source.key[0], 'scope': source.label,
                            'id': fingerprint([self.key, rule.get('match'), rule.get('fields')])[:20]}
            self.producer = 'local_read'

    def evaluate(self, value, revision):
        if not (self.selection or 'fields' in self.rule or 'match' in self.rule):
            return revision
        self.decision = None
        try:
            if value is None:
                return None
            focused = _focus(value, self.rule)
            if self.selection:
                self.decision = self.selection.evaluate(focused)
            return fingerprint(focused)
        except (ValueError, KeyError, TypeError):
            return None

    def probe(self):
        return self.source.probe() if self.source.probe else _stamp(self.source.path or self.source.key[1])

    def refresh(self, turn, *, notified=False):
        with self.lock:
            try:
                before = self.probe()
                if not notified and before is not None and before == self.stamp:
                    return self.latest, self.full
                if before is None and not self.source.probe:
                    raise ValueError('대조 불가')
                if self.source.read_value:
                    value = self.source.read_value()
                    full = fingerprint(value) if value is not None else None
                else:
                    value, full = None, self.source.read()
                if before != self.probe():
                    raise ValueError('대조 중 변경')
                self.stamp = before
            except Exception:
                self.stamp = value = full = None
            advanced = False
            self.full = full
            revision = self.evaluate(value, full)
            if self.progress:
                # 진행은 접수 근거를 무효화하지 않는다. 실패·역행·소실은 새 조회까지 보존한다.
                advanced = value != self.stage
                if value is None or not self.progress(self.stage, value):
                    self.interrupted = True
                self.stage = value
                if self.interrupted:
                    revision = fingerprint(['interrupted', full]) if full else None
                else:
                    revision = self.base
            with turn.lock:
                if revision != self.latest or advanced:
                    self.latest = revision
                    if not turn.closed and turn.attention.items.get(self.key) is self:
                        self.report(turn)
            return revision, full

    def report(self, turn):
        note = {'stable': self.latest is not None, 'scope': 'managed_change',
                'action': self.action, 'changed': self.latest is None or self.latest != self.base}
        if self.progress:
            note.update(state=self.stage, transition='unexpected' if self.interrupted else 'expected')
        if self.rule.get('before'):
            note['before'] = self.rule['before']
        if self.decision:
            note['selection'] = self.decision
        turn.observe(self.subject, 'version', note, source=self.producer,
                     subject_revision=self.latest, observed_at=time.time())


class Attention:
    """계획은 기존 실행 턴이 소유한다. 읽기를 만들거나 권한을 부여하지 않는다."""
    def __init__(self):
        self.plan = None
        self.rules = {}
        self.items = {}
        self.automatic = False
        self.announced = ()

    def choose(self, turn, plan):
        if plan is not None:
            self.rules = {_rule(x)['action']: {k: v for k, v in _rule(x).items() if k not in ('rows', 'where')}
                          for x in plan}
            self.plan = sorted(self.rules)
            for key, watch in list(self.items.items()):
                rule = self.rules.get(watch.action)
                if not rule or any(rule.get(k) != watch.rule.get(k) for k in ('match', 'fields')):
                    turn.unwatch(key)
                    del self.items[key]
                else:
                    watch.rule = rule

    def accepts(self, action):
        return self.plan is None or action in self.rules

    def install(self, turn, watch):
        with turn.lock:
            if (turn.closed or not self.accepts(watch.action)
                    or watch.rule != self.rules.get(watch.action, {})):
                return False
            if not turn.watch(watch.key, lambda: watch.refresh(turn, notified=True),
                              signal=watch.signal, push_only=True):
                return False
            self.items[watch.key] = watch
            if not watch.source.path:
                key = fingerprint([watch.subject, 'version', watch.producer])
                old = turn.records.get(key)
                if watch.base is None or old and (old['latest']['value'].get('changed')
                                                 or old['latest']['subject_revision'] != watch.latest):
                    watch.report(turn)
        watch.refresh(turn)
        return True


def execute_guide():
    """일반 실행의 첫 판단을 기존 실행자에게 맡긴다. 분류·계획 호출을 늘리지 않는다."""
    import principal
    if not principal.is_owner():
        return ''
    turn = current()
    if not turn:
        return ''
    with turn.lock:
        if turn.closed:
            return ''
        if turn.attention is None:
            turn.attention = Attention()
        turn.attention.automatic = True
    return ('실제 조회·같은 턴의 $ref 근거는 자동 추적합니다. 바뀌면 다른 쓰기도 멈춰야 할 전제는 '
            '첫 조회 때 attention=[{action, before:[쓰기 액션]}]으로 직접 고르세요. '
            '단계별로 교체하고 []로 해제하세요. 감지용 추가 조회는 생략하세요.')


def apply_framing(output, agent=None, task=None):
    import principal
    if not output or 'attention' not in output or not principal.is_owner():
        return
    turn = current(agent, task)
    if turn:
        with turn.lock:
            if not turn.closed:
                if turn.attention is None:
                    turn.attention = Attention()
                turn.attention.choose(turn, validate(output['attention']))


class Program:
    def __init__(self, turn, runtime):
        self.turn = turn
        self.reads = {}
        self.references = {}
        self.count = 0
        self.skipped = 0
        selection = getattr(runtime, 'attention_selection', None)
        self.selection = (selection[0], RowSelection(runtime.inputs[selection[1]], selection[2])) if selection else None
        self.selected = None
        self.temporary = set()
        if turn.attention is None:
            turn.attention = Attention()
        self.state = turn.attention
        self.state.choose(turn, getattr(runtime, 'attention_plan', None))
        runtime.resources.callback(self.release)

    def release(self):
        with self.turn.lock:
            for watch in self.temporary:
                if self.state.items.get(watch.key) is watch:
                    self.turn.unwatch(watch.key)
                    del self.state.items[watch.key]
        if self.selection:
            for watches in self.reads.values():
                for watch in watches:
                    with watch.lock:
                        watch.selection = watch.decision = None

    def remember(self, eid, action, batch, files):
        sources = {}
        for source in (getattr(batch, 'ranges', None) or ()):
            # 접수증 wait가 한 호출 안에서 같은 작업을 여러 번 읽으면 최종 관측이 반환값의 기준이다.
            sources[source.key] = source
        for source in file_sources(files):
            sources[source.key] = source
        stamps = {path: (mtime, size) for path, mtime, size, _ in (files or ())}
        for source in sources.values():
            with self.turn.lock:
                if self.turn.closed or not self.state.accepts(action):
                    return
                if self.count >= 128:
                    self.skipped += 1
                    return
                self.count += 1
                rule = self.state.rules.get(action, {})
                selection = self.selection[1] if self.selection and self.selection[0] == action else None
                watch = Watch(action, source, rule, stamps.get(source.path), selection)
                self.reads.setdefault(eid, []).append(watch)
                if self.state.plan is None:
                    if watch.key in self.state.items:
                        continue
                    self.temporary.add(watch)
            if not self.state.install(self.turn, watch):
                with self.turn.lock:
                    self.skipped += 1

    def bind_references(self, events):
        """같은 턴의 검증된 입력 출처만 연결한다. 값이나 도구 본문에서 대상을 추측하지 않는다."""
        with self.turn.lock:
            if self.turn.closed or not self.state.items or self.state.plan == []:
                return
            active = {fingerprint(w.subject): w for w in self.state.items.values()}
            for event in events:
                if event['kind'] != 'input_ref':
                    continue
                note = event['origin']
                evidence = note.get('evidence') or {}
                run = evidence.get('run_id')
                if (not run or note.get('from_turn') or evidence.get('execution_success') is not True
                        or (note.get('path') or [])[:1] not in (['value'], ['value_wire'])):
                    continue
                key = fingerprint([{'kind': 'ibl_result', 'run': run}, 'derived_result', 'ibl_runtime'])
                record = self.turn.records.get(key)
                if not record or 'restored_from' in record or 'reference' in record:
                    continue
                for dep in record['latest']['relation']:
                    watch = active.get(fingerprint(dep['subject']))
                    if watch:
                        self.references.setdefault(event['id'], []).append((watch, dep['revision']))

    def referenced(self, events):
        return dict.fromkeys(pair for event in events for pair in self.references.get(event['id'], ()))

    def used(self, events):
        return [w for event in events for w in self.reads.get(event['id'], ())]

    def result(self, events):
        dependencies = [{'subject': w.subject, 'revision': rev} for w, rev in self.referenced(events)]
        for watch in self.used(events):
            self.temporary.discard(watch)
            if self.state.plan is None and self.state.items.get(watch.key) is not watch:
                if not self.state.install(self.turn, watch):
                    self.skipped += 1
            if not watch.source.path:
                revision = self.selected['revision'] if watch.selection and self.selected else watch.base
                dependencies.append({'subject': watch.subject, 'revision': revision})
        return dependencies

    def finish(self, runtime, binding):
        from common.expression_eval import Binding
        watches = [(eid, w) for eid, reads in self.reads.items() for w in reads if w.selection]
        if len(watches) == 1 and not self.skipped and binding.value is self.selection[1].rows:
            eid, watch = watches[0]
            watch.refresh(self.turn)
            with watch.lock, self.turn.lock:
                if not self.turn.closed and self.state.items.get(watch.key) is watch and watch.decision:
                    self.selected = watch.decision
        if not self.selected:
            raise Fault('ATTENTION_UNAVAILABLE', '후보를 선별할 최신 전제 하나를 확인할 수 없습니다.',
                        kind='protocol')
        marker = runtime.event(runtime.plan.root, 'attention_selection', binding.evidence | {eid}, **self.selected)
        return Binding.sequence([binding.select(i) for i in self.selected['indices']]).controlled({marker})

    def before_write(self, runtime, node, roots, action):
        with self.turn.lock:
            if self.turn.closed:
                raise Fault('ATTENTION_CLOSED', '작업이 끝나 새 쓰기를 시작하지 않습니다.', node, kind='protocol')
            required = {k for k, r in self.state.rules.items() if 'before' not in r or action in r['before']}
            watches = [w for w in self.state.items.values() if w.action in required]
            has_reads = bool((self.reads or self.references) and roots)
            missing = required - {w.action for w in watches}
            if missing or (self.skipped and required):
                raise Fault('ATTENTION_UNAVAILABLE', '선택한 전제를 확인할 수 없어 쓰기를 시작하지 않았습니다. '
                            '지원되는 자료를 새로 읽고 남은 작업에 필요한 대상만 선택하세요.',
                            node, kind='protocol', details={'missing': sorted(missing), 'skipped': self.skipped,
                                                           'pending': action})
        direct = []
        referenced = {}
        if has_reads:
            with runtime.lock:
                events = selected_events(runtime.trace, roots)
            direct = self.used(events)
            for watch, revision in self.referenced(events):
                referenced.setdefault(watch, set()).add(revision)
        if watches or direct or referenced:
            runtime.check_cancelled(force=True)
        for watch in dict.fromkeys([*watches, *direct, *referenced]):
            revision, full = watch.refresh(self.turn)
            if (revision is None or revision != watch.base
                    or watch in referenced and referenced[watch] != {revision}
                    or watch in direct and not watch.progress and full != watch.source.revision):
                raise Fault('ATTENTION_CHANGED', '전제가 바뀌어 이 호출을 시작하지 않았습니다. 앞선 효과를 보존하고 변경 자료만 '
                            '새로 조회한 뒤 남은 행동을 다시 판단하세요. 이전 영수증을 재사용하지 마세요.',
                            node, kind='protocol', details={'action': watch.action, 'source': watch.source.label,
                                'pending': action, 'reason': 'changed' if revision is not None else 'unavailable'})

    def summary(self, out, requested):
        if requested is None and not (self.reads or self.skipped or self.selected):
            return
        with self.turn.lock:
            automatic = self.state.automatic and self.state.plan is None
            actions = tuple(sorted({w.action for w in self.state.items.values() if w not in self.temporary}))
            changed = automatic and actions != self.state.announced
            if requested is not None or self.skipped or self.selected or (self.state.rules and self.reads) or changed:
                out['attention'] = {'active': sum(w not in self.temporary for w in self.state.items.values()),
                                    'skipped': self.skipped, 'actions': list(actions)}
                if changed:
                    self.state.announced = actions
                    out['attention']['mode'] = 'automatic'
                if self.selected:
                    out['attention']['selection'] = self.selected


def start(runtime):
    import principal
    if runtime.replay or not principal.is_owner():
        return None
    turn = current()
    if turn is not None:
        with turn.lock:
            if not turn.closed:
                return Program(turn, runtime)
    return None
