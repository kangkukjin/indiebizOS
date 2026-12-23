"""묶음과 사물에는 순서가 있다(2026-12-23 언어 개정, 사용자 승인).

파이썬에서 튜플이 맡던 일(여러 값으로 정렬·묶기)을 목록이 맡고, IBL 의 기본 명사인 사물을 식에서 그대로
정렬하고 묶는다. 목록의 순서는 진짜 파이썬과 견준다 — 같은 값이거나 이유를 말하는 거절이다.
레코드의 키는 글자 그대로다: 사물·묶음·숫자 키는 대신 쓸 꼴을 말하며 거절한다.
"""
import boot_paths  # noqa: F401
import itertools  # noqa: F401 — 대조 식이 쓴다
import re

import pytest

from common.value_semantics import compare_order, sort_records, values_equal
from common.expression_things import Thing
from test_ibl_python_notation import Row, plain, run

ROWS = [{'a': 'x', 'b': 2, 'v': 10}, {'a': 'y', 'b': 1, 'v': 5}, {'a': 'x', 'b': 1, 'v': 30}, {'a': 'x', 'b': 2, 'v': 20},
        {'a': 'x', 'b': 10, 'v': 1}]
VALUES = {'f': ROWS, 'p': [[2, 'b'], [1, 'z'], [2, 'a'], [1]], 'w': [['b', [2, 1]], ['b', [1, 9]], ['a', [3]]],
          'm': [[1, True], [1, False]], 'q': [{'a': 1}, {'a': 2}]}
HEAD = ('$줄 = [{누구:thing("사람","B2","을"), n:2}, {누구:thing("사람","A1","갑"), n:1}, '
        '{누구:thing("기관","Z9","병"), n:4}, {누구:thing("사람","A1","다른 표시"), n:3}]\n')


def python_value(expression):
    names = {k: [Row(r) for r in v] if k == 'f' else v for k, v in VALUES.items()}
    return plain(eval(re.sub(r'\$(?=[a-z])', '', expression), {'itertools': itertools, **names}))


SAME = r'''
[1, 2] < [1, 3]
[1, 2] < [1, 2, 0]
[1, 2] <= [1, 2]
[2] > [1, 9, 9]
["a", 1] < ["b", 0]
[[1, 2], 3] < [[1, 3], 0]
[] < [0]
sorted($p)
sorted($p, reverse=True)
sorted($w)
min($p, key=lambda x: x)
max($p, key=lambda x: x)
[r.v for r in sorted($f, key=lambda r: [r.a, r.b])]
[r.v for r in sorted($f, key=lambda r: [r.a, r.b], reverse=True)]
[r.v for r in sorted($f, key=lambda r: [r.b, r.a])]
[r.v for r in sorted($f, key=lambda r: [-r.b, r.a])]
min($f, key=lambda r: [r.a, r.b]).v
max($f, key=lambda r: [r.a, r.b]).v
[[k, [r.v for r in g]] for k, g in itertools.groupby(sorted($f, key=lambda r: [r.a, r.b]), key=lambda r: [r.a, r.b])]
[[k, len(list(g))] for k, g in itertools.groupby(sorted([[r.a, r.b] for r in $f]))]
'''.strip().splitlines()


@pytest.mark.parametrize('expression', SAME)
def test_lists_order_the_way_python_orders_them(expression):
    result = run(f'return {expression}', VALUES)
    assert result['success'], result.get('error')
    assert plain(result['value']) == python_value(expression)


@pytest.mark.parametrize('expression, words', [
    ('[1, "a"] < [1, 2]', '같은 자리'),                 # 파이썬도 TypeError
    ('[1, null] < [1, 2]', '같은 자리'),
    ('sorted([[1, true], [1, false]])', 'Bool은'),       # 참거짓에는 순서가 없다(파이썬과 다른 값 대신 거절). 실행 전에 걸린다
    ('sorted(from_json("[[1,true],[1,false]]"))', '같은 자리'),                         # 형을 모르면 돌 때 걸린다
    ('[1] < 2', '묶음과 낱값'),
    ('sorted([{a:1}, {a:2}])', '견줄 칸'),
    ('sorted(from_json(\'[{"a":1},{"a":2}]\'))', '칸을 고르세요'),
    ('thing("사람","A1") < "A1"', '사물끼리만'),
])
def test_what_has_no_order_is_refused_with_the_way_out(expression, words):
    result = run(f'return {expression}', VALUES)
    assert not result['success'] and result['code'] == 'UNORDERED', result
    assert words in str(result.get('error') or result.get('diagnostic'))


def test_keyless_min_and_max_follow_the_same_order_as_sorted():
    """2026-12-23 개정(설계 16절) — 수 전용이던 키 없는 min·max 가 글자·묶음·사물도 순서 정본으로 고른다."""
    for values in ('$p', '["b", "a", "C"]', '[[2, "x"], [1, "y"], [1, "b"]]'):
        low, high, ordered = (run(f'return {code}', VALUES)['value']
                              for code in (f'min({values})', f'max({values})', f'sorted({values})'))
        assert low == ordered[0] and high == ordered[-1]
    things = HEAD + '$누구 = [r.누구 for r in $줄]\n'
    assert run(things + 'return min($누구) == sorted($누구)[0] and max($누구) == sorted($누구)[-1]')['value'] is True
    assert run('return min([1, "a"])')['code'] == 'UNORDERED'        # 견줄 수 없는 값은 sorted 와 같이 거절
    assert 'len($목록) == 0 ? 기본값' in run('return max($e)', {'e': []})['error']
    assert run('return sum(["a"])')['code'] == 'NUMBER_REQUIRED'     # sum 은 그대로 수 전용


def test_records_as_sort_keys_are_caught_before_running():
    result = run('return sorted($f, key=lambda r: {a: r.a})', VALUES)
    assert result['code'] == 'UNORDERED' and 'key=lambda r: [r.a, r.b]' in result['error']
    assert run('return sorted($f, key=lambda r: [r.a, r.b > 1])', VALUES)['code'] == 'UNORDERED'


def test_things_order_by_kind_then_identifier_not_by_label():
    assert run(HEAD + 'return [r.n for r in sorted($줄, key=lambda r: r.누구)]')['value'] == [4, 1, 3, 2]
    assert run(HEAD + 'return [r.n for r in sorted($줄, key=lambda r: r.누구, reverse=True)]')['value'] == [2, 1, 3, 4]
    assert run(HEAD + 'return [t.id for t in sorted([r.누구 for r in $줄])]')['value'] == ['Z9', 'A1', 'A1', 'B2']
    assert run(HEAD + 'return [thing("사람","A1") < thing("사람","B2"), thing("사람","A1","갑") <= thing("사람","A1","을"), '
                      'thing("사람","A1") > thing("기관","Z9")]')['value'] == [True, True, True]
    assert run(HEAD + 'return [min($줄, key=lambda r: r.누구).n, max($줄, key=lambda r: r.누구).n]')['value'] == [4, 2]
    assert run(HEAD + 'return [r.n for r in sorted($줄, key=lambda r: [r.누구, -r.n])]')['value'] == [4, 3, 1, 2]
    assert run(HEAD + 'return [r.n for r in sorted($줄, key=lambda r: r.누구.label)]')['value'] == [1, 3, 4, 2]


def test_rows_are_grouped_by_thing_the_way_python_groups():
    source = HEAD + ('return [{누구:k.id, 수:[r.n for r in g]} '
                     'for k, g in itertools.groupby(sorted($줄, key=lambda r: r.누구), key=lambda r: r.누구)]')
    assert run(source)['value'] == [{'누구': 'Z9', '수': [4]}, {'누구': 'A1', '수': [1, 3]}, {'누구': 'B2', '수': [2]}]
    counted = run(HEAD + 'return [[k.id, len(g)] for k, g in itertools.groupby(sorted([r.누구 for r in $줄]))]')
    assert counted['value'] == [['Z9', 1], ['A1', 2], ['B2', 1]]
    assert run(HEAD + 'return statistics.mode([r.누구 for r in $줄]).id')['value'] == 'A1'


def test_sorting_by_column_name_and_by_lambda_agree_for_things():
    things = [Thing('사람', 'b2'), Thing('사람', 'A10'), Thing('기관', 'z'), Thing('사람', 'A9', '표시'), Thing('사람', 'A10', '다른')]
    rows = [{'t': t, 'n': i} for i, t in enumerate(things)]
    by_name = [r['n'] for r in sort_records(rows, 't')]
    from functools import cmp_to_key
    by_order = [r['n'] for r in sorted(rows, key=cmp_to_key(lambda a, b: compare_order(a['t'], b['t'])))]
    assert by_name == by_order == [2, 1, 4, 3, 0]
    result = run('return [[r.n for r in sorted($rows, "t")], [r.n for r in sorted($rows, key=lambda r: r.t)]]', {'rows': rows})
    assert result['value'][0] == result['value'][1] == by_name


def test_order_agrees_with_equality_and_is_consistent():
    values = [[1, 'a'], [1, 'b'], [1], [2, 'a'], [], [1, 'a', 0], Thing('사람', 'A1'), Thing('사람', 'A1', '다른 표시'),
              Thing('사람', 'B2'), [Thing('사람', 'A1'), 2], [Thing('사람', 'A1', 'x'), 3]]
    for left in values:
        for right in values:
            forward, backward = compare_order(left, right), compare_order(right, left)
            assert (forward is None) == (backward is None)
            if forward is not None:
                assert forward == -backward
                assert (forward == 0) == values_equal(left, right)
    assert compare_order([1, 2], Thing('사람', 'A1')) is None and compare_order([1], 1) is None
    assert compare_order({'a': 1}, {'a': 2}) is None and compare_order([{'a': 1}], [{'a': 2}]) is None
    assert compare_order([{'a': 1}, 1], [{'a': 1}, 2]) == -1      # 같은 자리는 넘어간다


@pytest.mark.parametrize('source, words', [
    ('return {thing("사람","A1"): 1}', ('사물', '행 목록', 'itertools.groupby')),
    ('return {[r.a, r.b]: r.v for r in $f}', ('묶음', '행 목록')),
    ('return {r.b: r.v for r in $f}', ('글자', 'str(')),
    ('return collections.Counter([thing("사람","A1"), thing("사람","A1")])', ('사물', 'itertools.groupby(sorted(')),
    ('return collections.Counter([[1, 2], [1, 2]])', ('묶음', 'itertools.groupby(sorted(')),
])
def test_keys_stay_text_and_the_refusal_names_the_other_way(source, words):
    result = run(source, VALUES)
    assert not result['success'], result
    told = str(result.get('error') or '') + str(result.get('diagnostic') or '')
    assert all(word in told for word in words), told


def test_the_way_named_in_the_refusal_runs():
    counted = run('return [[k, len(g)] for k, g in itertools.groupby(sorted($목록))]', {'목록': [[1, 2], [0, 9], [1, 2]]})
    assert counted['value'] == [[[0, 9], 1], [[1, 2], 2]]
    kept = run('$f = lambda r: [r.a, r.b]\nreturn [{키:k, 행:len(list(g))} for k, g in itertools.groupby(sorted($행, key=$f), key=$f)]',
               {'행': ROWS})
    assert kept['success'], kept.get('error')
    assert kept['value'] == [{'키': ['x', 1], '행': 1}, {'키': ['x', 2], '행': 2}, {'키': ['x', 10], '행': 1}, {'키': ['y', 1], '행': 1}]
