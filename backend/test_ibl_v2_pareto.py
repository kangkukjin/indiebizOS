"""Compare specialized and multi-axis maxima with an exhaustive oracle."""
import random

import boot_paths  # noqa: F401
import pytest

from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime


@pytest.fixture(scope="module")
def run():
    registry = load_registry()

    def execute(points, code='$p >> [table:pareto]{score:($x)=>$x}', bad=False):
        inputs = {'p': points}
        plan = compile_program(code, registry, inputs)
        assert not plan.issues, plan.issues
        out = Runtime(plan, inputs).run()
        if bad:
            assert not out['success']
            assert out['diagnostic']['code'] in ('ARGUMENT_CONTRACT', 'TYPE_CONTRACT')
            return
        assert out['success'], out.get('diagnostic')
        return out['value']
    return execute


@pytest.mark.parametrize('axes', [2, 3, 4, 6])
def test_maxima(run, axes):
    rng = random.Random(axes)
    for _ in range(10):
        points = [[rng.randrange(-2, 3) for _ in range(axes)] for _ in range(24)]
        points += points[:5]
        expected = [p for p in points if not any(
            p != q and all(x <= y for x, y in zip(p, q)) for q in points)]
        assert run(points) == [{'candidate': p, 'score': p} for p in expected]


def test_business_and_limits(run):
    points = [[11, 6], [14, 3], [7, 8], [15, 5], [7, 8]]
    score = 'score:($x)=>[-$x[0],-$x[1]]'
    result = run(points, '$p >> [table:pareto]{' + score + '}')
    assert result == run(points, '[table:pareto]{items:$p,' + score + '}')
    assert [r['candidate'] for r in result] == points[:3] + points[4:]
    assert run([]) == []
    assert len(run([[i, 199-i] for i in range(200)])) == 200
    for bad in [[[1]], [[1, 2], [1, 2, 3]], [[1, None]], [[1, True]]]:
        run(bad, bad=True)
