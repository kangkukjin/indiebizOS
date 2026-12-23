"""for·while 안의 바깥 호출은 [repeat:] 와 같은 영수증을 남기고 같은 자리에서 이어진다(2026-12-23)."""
import boot_paths  # noqa: F401
import pytest

from test_ibl_v2_repeat import execute, repair  # noqa: F401

LOOPS = {
    'repeat': '[repeat:3]{[t:send]{id:text($i)};$x=10/(1-$i+$n)};return 7',
    'for': 'for $k in [0,1,2]{[t:send]{id:text($k)};$x=10/(1-$k+$n)};return 7',
    'range': 'for k in range(3){[t:send]{id:str(k)};$x=10/(1-k+$n)};return 7',
    'while': '$k=0;while $k<3{[t:send]{id:text($k)};$x=10/(1-$k+$n);$k+=1};return 7',
}


@pytest.mark.parametrize('kind', LOOPS)
def test_failed_loop_resumes_without_repeating_finished_calls(execute, kind):  # noqa: F811
    run, calls, _ = execute
    first = run(LOOPS[kind])
    assert not first['success'] and calls == ['0', '1'], first
    again = run(LOOPS[kind], resume=first['resume'])
    assert not again['success'] and calls == ['0', '1'], (again, calls)


@pytest.mark.parametrize('kind', LOOPS)
def test_repaired_loop_keeps_finished_rounds(execute, kind):  # noqa: F811
    run, calls, _ = execute
    first = run(LOOPS[kind])
    out = repair(run, first, LOOPS[kind].replace('10/(1-', '10/(4-'))
    assert out['success'] and out['value'] == 7 and calls == ['0', '1', '2'], (out, calls)


def test_nested_loops_call_once_per_round(execute):  # noqa: F811
    run, calls, _ = execute
    out = run('for $a in ["x","y"]{for i, b in enumerate(["p","q"]){[t:send]{id:f"{$a}{b}{i}"}}};return 1')
    assert out['success'] and calls == ['xp0', 'xq1', 'yp0', 'yq1'], (out, calls)


if __name__ == '__main__':
    import sys
    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))
