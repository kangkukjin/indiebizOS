"""기간 — 행에 `날짜`가 있는 명사는 정의가 적지 않아도 `부터`·`까지`로 물을 수 있다 (설계 §13)."""
import json
from pathlib import Path

import pytest

import boot_paths  # noqa: F401
from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime

REGISTRY = {k: v for k, v in load_registry().items() if k.startswith('table:')}
ROOT = Path(__file__).resolve().parents[1]
WORLD = '''
[noun:기록]($누구:"사람"=null) {
  return map([["가","2026-12-01"],["가","2026-12-10T09:00:00"],["나","2026-12-10"],["다",null]], ($r)=>{누구:thing("사람",$r[0]),날짜:$r[1]})
}
[noun:때없음]($누구:"사람"=null) { return [{누구:thing("사람","가"),나이:3}] }
[noun:사물만]($누구:"사람"=null) { return [thing("사람","가")] }
[noun:덜읽기]($누구:"사람"=null, $부터="") {
  return [r for r in [noun:기록]{}.items if $부터 == "" or r.날짜 != null and r.날짜[0:4] == $부터[0:4]]
}
'''


def run(code, whole=False):
    plan = compile_program(WORLD + code, REGISTRY, definitions={})
    if plan.issues:
        return plan.issues[0]['code']
    out = Runtime(plan).run()
    return out if whole else out['value'] if out['success'] else out['diagnostic']['code']


def who(code):
    out = run(f'return {code}.누구')
    return out if isinstance(out, str) else sorted(t['id'] for t in out['items'])


@pytest.mark.parametrize('given,expected', [
    ('부터:"2026-12-10"', ['가', '나']),                      # 그날을 넣는다
    ('까지:"2026-12-10"', ['가']),                            # 그날을 뺀다. 시각이 붙은 행도 날로 견준다
    ('부터:"2026-12-02",까지:"2026-12-11",누구:thing("사람","나")', ['나']),
    ('부터:"2026-12",까지:"2027"', ['가', '나']),
    ('부터:"",까지:"9999"', ['가', '나', '다']),              # 끝없는 기간은 거르지 않는다
    ('부터:null', ['가', '나', '다']),
])
def test_a_noun_with_dates_takes_a_period_it_never_declared(given, expected):
    assert who(f'[noun:기록]{{{given}}}') == expected


def test_a_noun_that_reads_less_answers_the_same():
    """정의가 받은 `부터`로 해만 맞춰 읽어도, 날까지 맞추는 것은 엔진이 한다."""
    for given in ('부터:"2026-12-10"', '까지:"2026-12-10"', '부터:"2026-12-02",까지:"2026-12-11"'):
        assert who(f'[noun:기록]{{{given}}}') == who(f'[noun:덜읽기]{{{given}}}')


def test_rows_without_a_date_are_left_out_loudly():
    out = run('return [noun:기록]{부터:"2026-12-01"}', whole=True)
    assert out['value']['source_complete'] is False
    assert out['left_out']['items'] == [{'at': '기록.날짜', 'used': 3, 'left_out': {'날짜를 모르는 행': 1}}]
    assert 'left_out' not in run('return [noun:기록]{}', whole=True)


@pytest.mark.parametrize('code,refusal', [
    ('[noun:때없음]{부터:"2026-12-01"}', 'NO_DATE'), ('[noun:사물만]{까지:"2026-12-01"}', 'NO_DATE'),
    ('[noun:기록]{부터:"작년"}', 'PERIOD'), ('[noun:덜읽기]{부터:"작년"}', 'PERIOD'), ('[noun:기록]{까지:3}', 'TYPE'), ('[noun:기록]{시작:"2026-12-01"}', 'UNKNOWN_ROLE'),
])
def test_a_period_that_cannot_be_answered_is_refused(code, refusal):
    assert run('return ' + code) == refusal


def test_supposed_rows_obey_the_period_too():
    for noun in ('기록', '덜읽기'):
        assert run(f'''return [suppose:{{{noun}:{{rows:[{{누구:thing("사람","옛"),날짜:"2020-01-01"}},{{누구:thing("사람","새"),날짜:"2026-12-05"}}]}}}}]{{
            return map([noun:{noun}]{{부터:"2026-12-01"}}.items, ($r)=>$r.누구.id) }}''') == ['새']


def test_shipped_nouns_keep_the_promise():
    """배포 명사: 기간 인자는 이 이름뿐이고, 때가 있는 행은 `날짜`를 가진다."""
    from function_install import installed_sources
    seen, registry = {}, load_registry()
    sources = {e['name']: e['source'] for e in installed_sources(ROOT)}
    for path in (ROOT / 'data/idioms').glob('noun_*.ibl'):          # 가이드가 이름을 대는 업무 명사도 같다
        text = path.read_text()
        sources.setdefault(text.split('[', 1)[1].split(']')[0], text)
    for name in [n for n in sources if n.startswith('noun:')]:
        plan = compile_program(sources[name], registry, definitions={k: v for k, v in sources.items() if k != name})
        assert not plan.issues, (name, plan.issues)
        contract = next(c for c in plan.function_contracts.values() if c.get('noun') and c['name'] in (name, name[5:]))
        fields = contract['result_contract']['fields']['items']['item'].get('fields') or {}
        params = set(contract['params'])
        dated = '날짜' in fields or '날짜:' in sources[name].split(']} {')[-1]     # 갈래마다 칸이 다르면 형에는 역할만 남는다
        seen[name[5:]] = dated
        assert dated or not {'부터', '까지'} & params or name == 'noun:저자신작', name
    assert {n for n, dated in seen.items() if dated} == {
        '열람', '조사열람', '연락', '접속', '논문', '저작', '매물', '판매', '공고', '소원해진이웃'}


def test_what_stopped_is_judged_by_its_own_pace():
    source = (ROOT / 'data/idioms/stopped_things.ibl').read_text().split('\n', 1)[1]
    rows = {'꾸준': ['2026-10-01', '2026-10-21', '2026-11-10', '2026-12-20'], '끊김': ['2026-09-01', '2026-09-11', '2026-09-21', '2026-10-05'],
            '몰아봄': ['2026-09-01', '2026-09-02', '2026-09-03'], '기준뒤': ['2026-12-24']}
    text = ','.join(f'{{누구:thing("사람","{k}"),날짜:"{d}T08:00:00"}}' for k, days in rows.items() for d in days)
    out = run(source + f'\nreturn [fn:끊긴것]{{행:[{text},{{누구:null,날짜:"2026-12-01"}},{{누구:thing("사람","모름"),날짜:null}}],누구:"누구",기준일:"2026-12-23"}}')
    assert [(r['사물']['id'], r['평소'], r['멈춘날'], r['배']) for r in out['끊긴것']] == [('끊김', 10, 79, 7.9)], json.dumps(out, ensure_ascii=False)
    assert out['뺀행'] == 2     # 못 본 행은 말없이 버리지 않는다
    assert (out['이어지는수'], out['모름'], out['본것']) == (1, 1, 3)
