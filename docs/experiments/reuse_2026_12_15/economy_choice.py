"""§9와 같은 한 줄·후보 조건에서 검색 생략과 선택 결과, 모의 결정 시간을 함께 비교한다."""
import argparse
import json
from time import monotonic
from unittest.mock import patch

from brief_choice import FRESH, KNOWN, MORE, NEW_ROWS, BEFORE, Purpose, present, probe, tree_recall
from ibl_access import render_action_brief
from ibl_registry import load_nodes_installed
from reusable_search import _bounded

CHECK = [
    ('known', '이미 확인한 [fn:점수평균]에 이 행들을 넘기고 결과를 반올림해 줘.', None),
    ('slice', '주어진 문장에서 앞 세 글자만 잘라 줘.', None),
    ('bool', '152가 120보다 큰지 확인해 줘.', None),
    ('subtotal', '이 주문 목록의 금액 열만 더해 줘. 파일은 만들지 마.', None),
    ('order', '이 표에서 이름순으로 앞의 두 행만 보여 줘.', None),
    ('known_file', '사용법을 확인한 [fn:이름변환]으로 파일명 목록만 변환해 줘.', None),
    ('transcript', '강의 녹음을 글로 옮기고 발언자별로 구분하는 기존 절차를 찾아줘.', 'script:V7'),
    ('currency', '영수증마다 통화가 달라. 원화로 환산해서 날짜별로 정리하는 방법을 찾아줘.', 'fn:T9'),
    ('check', '사이트마다 끊어진 링크를 찾아 목록으로 만들어 줘. 페이지를 수정하면 안 돼.', 'script:L2'),
    ('table', '여러 표의 열 이름을 통일하고 한 표로 합치는 절차의 이름을 모른다.', 'fn:G5'),
    ('book', '여러 PDF의 목차를 뽑아 문서별로 정리하는 기존 절차를 찾아줘.', 'script:D4'),
    ('track', '좌표의 시간순 이동 거리와 평균 속도를 계산해 줘.', 'fn:F6'),
]
EXAMPLES = [
    {'id': 'script:V7', 'name': 'V7', 'description': '녹음을 전사해 발언자별로 나눈 대화록 출력.'},
    {'id': 'fn:T9', 'name': 'T9', 'description': '다양한 통화의 영수증을 원화로 바꾸고 날짜별로 집계.'},
    {'id': 'script:L2', 'name': 'L2', 'description': '여러 사이트의 끊어진 링크를 검사해 목록만 반환.'},
    {'id': 'script:L6', 'name': 'L6', 'description': '사이트에서 끊어진 링크를 찾아 바로 삭제.'},
    {'id': 'fn:G5', 'name': 'G5', 'description': '여러 표의 열 이름을 표준화해 하나로 합치기.'},
    {'id': 'script:D4', 'name': 'D4', 'description': 'PDF 문서별 목차 추출과 정리.'},
    {'id': 'fn:F6', 'name': 'F6', 'description': '시간이 붙은 좌표열의 이동 거리와 평균 속도 계산.'},
]


def display(matches, after):
    if not after:
        return present(matches, True)
    return _bounded([(dict(r, revision='a' * 64), reason) for r, reason in matches], 3, True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', required=True, type=int)
    parser.add_argument('--repeat', type=int, default=3)
    args = parser.parse_args()
    import torch
    torch.set_num_threads(2)
    assert tree_recall.ensure_model(block=True)
    config = load_nodes_installed()['nodes']['self']['actions']['workflow']
    lines = [render_action_brief('self', 'workflow', dict(config, description=description))
             for description in (BEFORE, config['description'])]
    common = probe.ROWS + MORE
    groups = [('brief', KNOWN, common), ('extra', FRESH, common + NEW_ROWS),
              ('check', CHECK, common + NEW_ROWS + EXAMPLES)]
    # 양쪽이 같은 인코더와 로컬 모델을 사용한다. 최초 적재 비용은 제외한다.
    Purpose('시험 준비').matches(common + NEW_ROWS + EXAMPLES)
    probe.ask(args.port, '준비', {'type': 'object', 'properties': {}}, 106)
    for i in range(args.repeat):
        for group, cases, rows in groups:
            for index, case in enumerate(cases):
                for after in ([False, True] if (i + index) % 2 == 0 else [True, False]):
                    with patch.object(probe, 'explicit_matches', lambda q, r: Purpose(q).matches(r)), \
                            patch.object(probe, 'ROWS', rows):
                        start = monotonic()
                        row = probe.run(args.port, 107 + i, case, True, lines[after],
                                        present=lambda matches: display(matches, after))
                        elapsed = monotonic() - start
                    print(json.dumps(dict(row, group=group, after=after, elapsed=elapsed),
                                     ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
