"""고정된 가상 부품만 로컬 모델에 보여 준다. 업무 실행과 실제 사용자 자료 접근은 없다."""
import argparse
import json
import choice_probe as probe
from reusable_purpose import Purpose
import tree_recall
from unittest.mock import patch

BEFORE = '관용구 관리·실행. 아는 부품은 바로 조합. 반복 절차·파일 작업의 이름을 모르면 주인 직접 대화에서 search(query)에 핵심 명사를 띄어 써 관용구·스크립트를 찾는다.'
ALTERNATIVE = '관용구 관리·실행. 주인 직접 대화에서 낯선 절차를 짜기 전 search(query)에 목적과 필요한 결과를 써 관용구·스크립트 검색. 아는 부품은 바로 조합.'
EXTRA = [
    ('images', '여러 사진의 해상도를 낮춰서 다른 포맷으로 바꿔 줘.', 'script:W3'),
    ('fold', '같은 분류끼리 합산해서 액수가 큰 그룹부터 뽑아 줘.', 'fn:M6'),
    ('text', '길이가 긴 자막을 쪼개서 하나로 간추려 줘.', 'fn:U5'),
    ('other', '이 목록에서 날짜가 없는 행을 골라 줘. 사진 작업은 안 해도 돼.', None),
]
MORE = [
    {'id': 'script:W3', 'name': 'W3', 'description': '사진 정보 조회와 이미지 변환, 크기 조정. 새 파일에 저장.'},
    {'id': 'fn:M6', 'name': 'M6', 'description': '숫자 열이 있는 목록을 하나 또는 여러 열로 묶고 합계가 큰 그룹부터 개수만큼 선택.'},
    {'id': 'fn:U5', 'name': 'U5', 'description': '긴 원문과 자막을 여러 덩이로 나눠 각각 요약하고 종합.'},
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--alternative', action='store_true', help='채택하지 않은 안내로도 비교')
    parser.add_argument('--port', required=True, type=int)
    args = parser.parse_args()
    import torch
    torch.set_num_threads(2)
    assert tree_recall.ensure_model(block=True)
    cases = probe.CASES + EXTRA
    if not args.alternative:
        cases += [
            ('image_new', '기존 절차 이름은 모른다. 여러 사진의 해상도를 줄이고 포맷을 바꿀 방법을 찾아줘.', 'script:W3'),
            ('text_new', '자막을 쪼개서 하나로 간추리는 기존 절차를 찾아줘.', 'fn:U5'),
        ]
    for i in range(3):
        for case in cases:
            for improved in ([False, True] if i % 2 == 0 else [True, False]):
                match = (lambda q, rows: Purpose(q).matches(rows)) if improved else probe.explicit_matches
                guide = ALTERNATIVE if args.alternative and improved else BEFORE
                with patch.object(probe, 'explicit_matches', match), patch.object(probe, 'ROWS', probe.ROWS + MORE):
                    row = probe.run(args.port, 107 + i, case, True, guide)
                print(json.dumps(dict(row, improved=improved), ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
