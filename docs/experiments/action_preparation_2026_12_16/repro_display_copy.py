"""정본을 건드리지 않고 collect 를 바꿔 끼워 전·후를 견준다(메모리 Situation)."""
import copy, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))
import boot_paths  # noqa
import operation_effects as oe
from execution_situation import Situation
from situation_evidence import observe_result

def obs(actual=3):
    return oe.make(driver='test_driver', implementation=__file__, resource={'kind': 'setting', 'id': 'volume'},
                   scope='os_setting', requested={'volume': 3}, actual={'volume': actual},
                   checks=[{'name': 'volume', 'matched': actual == 3}], request_id='request', step_id='step')

def bound(actual=3):
    return oe.bind({'value': {'play': {'observation': obs(actual)}}}, device='phone', generation='gen',
                   job_id='job', request_id='req', received_at=123)

orig = bound()
shown, _ = oe.summaries(orig, {'id': 'evidence'})
display = {'result': {'operation_observations': shown}}
both = {'value': {'result': {**orig, 'operation_observations': shown}}}
mismatch = bound(4)
cases = {'원문+원문': [orig, orig], '원문→사본': [orig, display], '사본→원문': [display, orig],
         '한 결과에 둘 다': [both], '사본만': [display], '원문+불일치 보고': [orig, mismatch]}

def run(inputs):
    s = Situation('owner', 'task', lambda *a, **kw: None, lambda v: {'id': 'e'})
    for i, value in enumerate(inputs):
        observe_result(s, copy.deepcopy(value), {'id': f'r{i}'}, f'call{i}')
    rows = [r for r in s.snapshot()['observations'] if r['latest']['facet'] == 'reported_effect']
    return [(r.get('availability'), 'conflict' in r, r['latest']['value'].get('status')) for r in rows]

original_collect = oe.collect
def strip(v):
    if isinstance(v, dict):
        return {k: strip(c) for k, c in v.items() if k != 'operation_observations'}
    if isinstance(v, list):
        return [strip(c) for c in v]
    return v
def patched(value, limit=16, *, deduplicate=True):
    return original_collect(strip(value), limit, deduplicate=deduplicate)

for label, fn in (('현행', original_collect), ('사본 가지 제외', patched)):
    oe.collect = fn
    print('##', label)
    for name, inputs in cases.items():
        print(f'  {name}: {run(inputs)}')
oe.collect = original_collect
# 표시 사본 생성(summaries)은 원래 collect 를 써야 하므로 영향 확인
oe.collect = patched
print('표시 사본 생성 유지:', len(oe.summaries(orig, {"id": "x"})[0]))
