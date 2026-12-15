"""Fixed, installed Android controls. No caller-supplied code executes in the parent."""
import hashlib
import importlib.util
import json
import re
import threading
import time
from pathlib import Path

_cache = {}
_load_lock = threading.Lock()
SOURCES = ('phone_control.py', 'phone_device.py', 'phone_ui.py', 'phone_plan.py')


def _root():
    from runtime_utils import get_base_path
    return Path(get_base_path())


def _installed():
    root = _root()
    helper = root / 'data/scripts/android_control.py'
    paths = [helper, *(root / 'data/instruments' / name for name in SOURCES)]
    # Read known paths only. Cache executable definitions by actual bytes, not mtime.
    texts = [p.read_text(encoding='utf-8') for p in paths]
    hashes = tuple(hashlib.sha256(text.encode()).hexdigest() for text in texts)
    key = (str(root), hashes)
    with _load_lock:
        if key not in _cache:
            spec = importlib.util.spec_from_file_location('_installed_android_control', helper)
            driver = importlib.util.module_from_spec(spec)
            exec(compile(texts[0], str(helper), 'exec'), driver.__dict__)
            _cache.clear()
            _cache[key] = (driver, dict(zip(SOURCES, texts[1:])), {
                'contract': 1, 'helper_sha256': hashes[0], 'sources': dict(zip(SOURCES, hashes[1:]))})
        return _cache[key]


def capabilities():
    from phone_remote_execution import capabilities as execution_capabilities
    if execution_capabilities().get('native_control') != 1:
        return {}
    try:
        caps = dict(_installed()[2])
        if execution_capabilities().get('plan_control') == 1:
            caps.update(sequence=1, ui_query=1, ui_list=1, notification_reply=1)
        return {'android_control': caps}
    except (OSError, ValueError):
        return {}


def validate(command):
    if not isinstance(command, dict) or command.get('op') != 'control':
        raise ValueError('invalid_control_command')
    if set(command) - {'op', 'inputs', 'timeout', 'mode', 'origin', 'screen_context'}:
        raise ValueError('control_accepts_no_code_or_environment')
    inputs = command.get('inputs')
    fields = {'request', 'request_id', 'source_sha256', 'helper_sha256'}
    if isinstance(inputs, dict) and "plan_sha256" in inputs:
        fields |= {"sources", "device", "generation", "plan_sha256"}
    if not isinstance(inputs, dict) or set(inputs) != fields:
        raise ValueError('invalid_control_inputs')
    for key, length in [('request_id', 32), ('source_sha256', 64), ('helper_sha256', 64)]:
        if not isinstance(inputs[key], str) or not re.fullmatch('[a-f0-9]{%d}' % length, inputs[key]):
            raise ValueError('invalid_control_' + key)
    timeout = command.get('timeout', 20)
    if type(timeout) is not int or not 1 <= timeout <= 30 or command.get('mode', 'background') != 'background':
        raise ValueError('invalid_control_timeout_or_mode')
    driver, _, caps = _installed()
    request = driver.validate(inputs['request'])
    if driver.extended(request):
        if (inputs.get('plan_sha256') != driver.fingerprint(request) or
                inputs.get('source_sha256') != caps['sources']['phone_plan.py'] or
                inputs.get('helper_sha256') != caps['helper_sha256'] or
                inputs.get('sources') != {n: caps['sources'][n] for n in driver.plan_sources(request)} or
                not all(isinstance(inputs.get(k), str) and inputs[k] for k in ('device', 'generation'))):
            raise ValueError('CONTROL_PLAN_MISMATCH')
    elif 'plan_sha256' in inputs:
        raise ValueError('unexpected_control_plan')
    if len(json.dumps(command, ensure_ascii=False).encode()) > 64 * 1024:
        raise ValueError('control_request_too_large')
    return {**command, 'timeout': timeout, 'mode': 'background', 'inputs': {**inputs, 'request': request}}


def require_screen(command, context=None):
    import control_conditions
    driver, _, _ = _installed()
    request = command['inputs']['request']
    failure = control_conditions.refusal(request['action'], driver.condition(request['action'], request),
                                         context if context is not None else control_conditions.screen_context(),
                                         surface='Android')
    if failure:
        raise PermissionError(failure['error'])


def execute(job_id, command, cancelled):
    from phone_remote_execution import bridge, require_owner
    from thread_context import ISOLATED_ORIGINS, actor_context
    acquired = False
    dispatched = False
    result = None
    impl = None
    journal = None
    claimed = False
    policy = False
    start = time.monotonic()
    watcher_done = threading.Event()
    try:
        require_owner()
        generation = command.get("generation")
        command = {k: v for k, v in command.items() if k not in {'resident', 'generation'}}
        command = validate(command)
        driver, sources, caps = _installed()
        inputs = command['inputs']
        request = inputs['request']
        plan = driver.extended(request)
        if plan and inputs['generation'] != generation:
            raise ValueError('CONTROL_GENERATION_MISMATCH')
        filename = ('phone_plan.py' if plan else 'phone_ui.py' if request['action'] in driver.UI else
                    'phone_control.py' if request['action'] in driver.AUDIO else 'phone_device.py')
        if (inputs['helper_sha256'] != caps['helper_sha256'] or
                inputs['source_sha256'] != caps['sources'][filename]):
            raise ValueError('CONTROL_VERSION_MISMATCH: installed control differs; no dispatch')
        impl = bridge()
        if impl is None or json.loads(str(impl.capabilities())).get('native_control') != 1:
            raise ValueError('unsupported_native_control')
        deadline = start + command['timeout']
        screen = driver.condition(request['action'], request)['needs_front']
        if plan and json.loads(str(impl.capabilities())).get('plan_control') != 1:
            raise ValueError('CONTROL_UPDATE_REQUIRED')
        if screen:
            require_screen(command, command.get('screen_context') or {})
            if busy(command, claim=True):
                raise ValueError('SCREEN_BUSY')
            claimed = True

        def check():
            if cancelled.is_set() or time.monotonic() >= deadline:
                raise InterruptedError('control_cancelled_or_deadline')
            if policy and not impl.planActive(job_id):
                raise InterruptedError('CONTROL_PAUSED')
            if acquired and not impl.controlActive(job_id):
                raise InterruptedError('control_cancelled')

        def watch():
            while not watcher_done.wait(0.05):
                if cancelled.is_set() or time.monotonic() >= deadline:
                    impl.cancel(job_id)

        check()
        threading.Thread(target=watch, name='control-cancel', daemon=True).start()
        acquired = bool(impl.beginControl(job_id, command['timeout']))
        if not acquired:
            raise InterruptedError('control_busy_or_cancelled')
        check()
        from indiebiz_android import call

        def guarded_call(method, *args):
            check()
            return call(method, *args)

        origin = command.get('origin')
        with actor_context(agent_id='phone_control', origin=origin if origin in ISOLATED_ORIGINS else None):
            require_screen(command, command.get('screen_context') or {})
            check()
            if plan and screen and not hasattr(impl, 'beginPlan'):
                raise ValueError("CONTROL_UPDATE_REQUIRED")
            if screen and hasattr(impl, 'beginPlan'):
                decision = str(impl.beginPlan(job_id, json.dumps(request, ensure_ascii=False),
                                              inputs.get("plan_sha256", "")))
                if decision != "ok":
                    raise PermissionError(decision)
                policy = True
            if plan:
                namespace = {'__name__': 'installed_phone_plan'}
                exec(compile(sources[filename], filename, 'exec'), namespace)
                journal = Journal(job_id, inputs, check)
                runner = namespace['Runner'](driver, sources, guarded_call, check, journal, inputs)
                dispatched = True
                value = runner.run()
                check()
                result = journal.close(value)
                check()
            else:
                dispatched = True
                value = driver.run_device(request, sources[filename], inputs['request_id'],
                                          inputs['source_sha256'], bridge=guarded_call)
                check()
                result = {'success': True, 'value': value, 'execution_mode': 'native_control'}
    except Exception as error:
        result = {'success': False, 'error': str(error), 'unknown': dispatched,
                  'side_effects_possible': dispatched, 'execution_mode': 'native_control'}
    finally:
        watcher_done.set()
        if acquired:
            try:
                if not impl.endControl(job_id):
                    result = {'success': False, 'unknown': dispatched, 'side_effects_possible': dispatched,
                              'error': 'control_cancelled', 'execution_mode': 'native_control'}
            except Exception:
                result = {'success': False, 'unknown': True, 'side_effects_possible': dispatched,
                          'error': 'control_release_unconfirmed', 'execution_mode': 'native_control'}
        if claimed:
            release(command, result is not None and result.get('success') and result.get('value', {}).get('success'))
    if journal and not result.get('success'):
        result = interrupted(job_id, inputs, result.get('error'))
    return {**result, 'elapsed_ms': round((time.monotonic() - start) * 1000)}


# Shared with LimbClient's cancellation path. Do not hold during a device call.
permission_lock = threading.RLock()
_lease_lock = threading.Lock()
_lease = {"owner": "", "until": 0.0, "active": False}


def screen_owner(command):
    return (command.get("screen_context") or {}).get("owner_key") or command["inputs"]["request_id"]


def needs_screen(command):
    driver, _, _ = _installed()
    request = command["inputs"]["request"]
    return driver.condition(request["action"], request)["needs_front"]


def busy(command, claim=False):
    """A reservation across calls is distinct from the execution bridge's serial lock."""
    if not needs_screen(command):
        return False
    with _lease_lock:
        owner = screen_owner(command)
        if _lease["owner"] != owner and (_lease["active"] or _lease["until"] > time.monotonic()):
            return True
        if claim:
            _lease.update(owner=owner, active=True)
    return False


def release(command, success):
    with _lease_lock:
        if not _lease["active"] or _lease["owner"] != screen_owner(command):
            return
        ttl = 0
        if success and (command.get("screen_context") or {}).get("owner_key"):
            driver, _, _ = _installed()
            req = command["inputs"]["request"]
            ttl = 30 if driver.condition(req["action"], req)["shared_state"] else 10
        _lease.update(active=False, until=time.monotonic() + ttl)


def _directory(job_id):
    import os
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", job_id):
        raise ValueError("invalid_control_id")
    return Path(os.environ["INDIEBIZ_USERDATA"]) / "remote_runs" / job_id


def _write(path, value):
    import os
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    temp = path.with_suffix(".tmp")
    with temp.open("wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return {"path": str(path), "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def binding(inputs):
    return {k: inputs[k] for k in ("device", "generation", "request_id", "plan_sha256", "sources", "helper_sha256")}


class Journal:
    def __init__(self, job_id, inputs, check):
        self.directory = _directory(job_id)
        self.directory.mkdir(parents=True, exist_ok=False)
        # The directory entry must survive a crash before the first permission.
        import os
        parent = os.open(self.directory.parent, os.O_RDONLY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
        self.check = check
        self.state = {"binding": binding(inputs), "steps": [], "scrolls": []}
        self.save()

    def save(self):
        digest = hashlib.sha256(json.dumps(self.state, sort_keys=True).encode()).hexdigest()
        _write(self.directory / "plan.json", {"state": self.state, "sha256": digest})

    def start(self, index, row):
        with permission_lock:
            self.check()
            if index != len(self.state["steps"]) + 1 or self.state.get("started"):
                raise ValueError("invalid_step_order")
            self.state["started"] = dict(row)
            self.save()
            self.check()

    def scroll(self, index, number, phase, snapshot):
        with permission_lock:
            self.check()
            if self.state["started"]["step"] != index:
                raise ValueError("invalid_scroll_order")
            self.state["scrolls"].append([index, number, phase, snapshot])
            self.save()
            self.check()

    def finish(self, row):
        if self.state["started"]["step"] != row["step"]:
            raise ValueError("invalid_step_order")
        self.state.pop("started")
        # Persist the scope and hashes, not screen or message contents.
        self.state["steps"].append({k: v for k, v in row.items() if k != "observation"})
        self.save()

    def close(self, value):
        receipt = _write(self.directory / "completed.json", self.state)
        if len(json.dumps(value, ensure_ascii=False).encode()) > 62 * 1024:
            ref = _write(self.directory / "value.json", value)
            return {"success": True, "value_ref": ref, "steps": self.state["steps"],
                    "execution_mode": "native_control", "journal_sha256": receipt["sha256"]}
        return {"success": True, "value": value, "execution_mode": "native_control",
                "journal_sha256": receipt["sha256"]}


def interrupted(job_id, inputs, error):
    result = {"success": False, "unknown": True, "side_effects_possible": True,
              "execution_mode": "native_control", "error": str(error)}
    try:
        directory = _directory(job_id)
        record = json.loads((directory / "plan.json").read_bytes())
        state = record["state"]
        if (state["binding"] != binding(inputs) or
                record["sha256"] != hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()):
            return result
        count = len(state["steps"]) + int("started" in state)
        result.update(steps=state["steps"], started=state.get("started"), scrolls=state["scrolls"],
                      not_started_steps=list(range(count + 1, len(inputs["request"].get("steps", [None])) + 1)))
        _write(directory / "completed.json", {"interrupted": True})
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return result
