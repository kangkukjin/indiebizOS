"""공개 예문 적용 전후의 목적 검색 순위. 원장 내용이나 사용자의 검색어는 출력하지 않는다."""
from collections import Counter

from purpose_probe import DEV, HOLD, EXTRA, NEGATIVE, Purpose, catalog, function_store
from reusable_lessons import add_examples

CASES = [
    ('판매 내역을 지역별로 묶어 매출 합계가 가장 큰 세 지역만 보여 줘.', 'fn:묶어순위내기'),
    ('같은 분류끼리 합산해서 액수가 큰 그룹부터 뽑아 줘.', 'fn:묶어순위내기'),
    ('부서별 출장비 총액 상위 다섯 부서를 알려 줘', 'fn:묶어순위내기'),
    ('종목별 훈련 시간을 합산해 오래 운동한 순서로 두 종목만 뽑아 줘', 'fn:묶어순위내기'),
    ('결과에서 중복 주소를 빼고 처음 세 건만 남겨 줘', 'fn:중복빼고추리기'),
    ('같은 주문 번호는 처음 것만 살려서 앞 열 줄만 뽑아 줘', 'fn:중복빼고추리기'),
    ('어제 읽은 기사를 제외하고 새로운 링크만 남겨 줘', 'fn:미처리만고르기'),
    ('이미 발송한 고객 번호를 제외하고 새 수신자만 골라 줘', 'fn:미처리만고르기'),
]
# 주제는 유사하나 해당 관용구를 그대로 적용할 수 없는 경우. 목표의 등장은 오탐으로 센다.
NEAR = [
    ('지역별 매출 평균을 구해 줘', 'fn:묶어순위내기'),
    ('매출 목록에서 상위 3행을 원래 순서대로 보여 줘', 'fn:묶어순위내기'),
    ('검색 결과의 URL을 모두 열어 줘', 'fn:중복빼고추리기'),
    ('이미 읽은 URL만 남겨 줘', 'fn:미처리만고르기'),
]

# 예문 점수의 기준을 결정한 뒤 추가한 질문이다. 같은 주제의 변형을 포함한다.
FRESH = [
    ('지역별 매출을 합산해서 상위 세 지역만 보여 줘.', 'fn:묶어순위내기'),
    ('매출 자료를 지점별로 묶어 합계가 높은 곳부터 다섯 곳 알려 줘.', 'fn:묶어순위내기'),
    ('학과별로 장학금 총액을 내서 가장 많은 두 학과만 알려 줘.', 'fn:묶어순위내기'),
    ('노선별 승객 수를 더해 많이 탄 순서대로 10개를 뽑아 줘.', 'fn:묶어순위내기'),
    ('검색 결과에서 같은 주소가 여러 번 나오면 한 번만 남겨서 앞 네 건을 보여 줘.', 'fn:중복빼고추리기'),
    ('수집한 상품 중 같은 품번은 처음 한 번만 남기고 첫 여섯 개를 골라 줘.', 'fn:중복빼고추리기'),
    ('이전 호에서 이미 읽은 주소를 빼고 새로운 글만 남겨 줘.', 'fn:미처리만고르기'),
    ('예전에 검수한 서류 번호는 빼고 새로 들어온 서류만 골라 줘.', 'fn:미처리만고르기'),
]


def main():
    import torch
    import tree_recall
    torch.set_num_threads(2)
    assert tree_recall.ensure_model(block=True)
    sources = {r['name']: r['source'] for r in function_store.snapshot()['records'].values()
               if r['state'] == 'active' and not r.get('problem')}
    before = catalog()
    after = [dict(row) for row in before]
    add_examples([r for r in after if r['id'].startswith('fn:')], sources)
    print('rows', len(before), 'examples', sum('example_intent' in r for r in after))
    for label, tasks in [('specific', CASES), ('previous', DEV + HOLD + EXTRA),
                         ('unrelated', [(q, None) for q in NEGATIVE]), ('near', NEAR), ('fresh', FRESH)]:
        found = Counter()
        for i, (query, target) in enumerate(tasks):
            ranks = []
            for j, rows in enumerate((before, after)):
                purpose = Purpose(query)
                top = [r['id'] for r, _ in purpose.matches(rows)[:3]]
                assert purpose.status == 'ok'
                rank = (top.index(target) + 1 if target in top else 0) if target else int(bool(top))
                ranks.append(rank)
                found[j] += bool(rank)
            if label in ('specific', 'near', 'fresh') or ranks[0] and not ranks[1]:
                print(label, i + 1, ranks)
        print(label, len(tasks), found[0], found[1])


if __name__ == '__main__':
    main()
