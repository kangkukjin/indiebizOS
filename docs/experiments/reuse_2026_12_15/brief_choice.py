"""기존 설명만 비교한 조건과 실행자용 한 줄·검색 카드 조건을 분리한다. 합성 자료만 사용."""
import argparse
import json
from unittest.mock import patch

from purpose_choice import BEFORE, EXTRA, MORE, Purpose, probe, tree_recall
from ibl_access import render_action_brief
from ibl_registry import load_nodes_installed
from reusable_search import _bounded

OLD_LINE = ('[self:workflow] ' + BEFORE
            + ' ⟨키: value·value_wire·edition·executed·plan_hash·source_complete·evidence·source_map…⟩')
KNOWN = probe.CASES + EXTRA + [
    ('image_new', '기존 절차 이름은 모른다. 여러 사진의 해상도를 줄이고 포맷을 바꿀 방법을 찾아줘.', 'script:W3'),
    ('text_new', '자막을 쪼개서 하나로 간추리는 기존 절차를 찾아줘.', 'fn:U5'),
]
FRESH = [
    ('audio', '여러 녹음 파일의 음량을 맞추고 새 파일로 저장해 줘.', 'script:C4'),
    ('rows', '두 표의 주문 번호를 대조해서 빠진 주문을 찾는 기존 절차가 있나?', 'fn:R8'),
    ('mask', '이 문서들의 이메일 주소를 가린 사본을 만들어 줘. 원본은 보존해.', 'script:J2'),
    ('units', '섭씨 온도를 화씨로 환산하고 소수점 한 자리까지 표시하는 방법을 찾아줘.', 'fn:P3'),
    ('direct', '8과 4를 더한 뒤 2로 나눠 줘.', None),
    ('count', '두 표를 대조할 필요 없이 첫 표의 행 개수만 세 줘.', None),
    ('keep', '녹음 파일은 건드리지 말고 파일명만 정렬해 줘.', None),
]
NEW_ROWS = [
    {'id': 'script:C4', 'name': 'C4', 'description': '여러 오디오 파일 음량 정규화 후 별도 파일로 내보내기.'},
    {'id': 'fn:R8', 'name': 'R8', 'description': '주문 번호를 기준으로 두 목록을 비교해 누락된 주문을 반환.'},
    {'id': 'script:J1', 'name': 'J1', 'description': '문서의 이메일 주소를 지우고 원본을 덮어쓴다.'},
    {'id': 'script:J2', 'name': 'J2', 'description': '원본을 유지하고 이메일 주소를 마스킹한 문서 사본을 저장.'},
    {'id': 'fn:P3', 'name': 'P3', 'description': '섭씨 온도를 화씨로 변환해 소수 첫째 자리까지 반올림.'},
]


def present(matches, after):
    # 원장 내용 없이 동일한 64자리 가상 판본을 쓴다. 수리 전의 순서와 키를 고정한다.
    result = _bounded([(dict(r, revision='a' * 64), reason) for r, reason in matches], 3, True)
    if after and result['items']:
        result['hint'] = 'id는 상세 조회 후보이다. 작업 대상과 결과가 맞는 후보의 inspect로 계약을 확인한 뒤 필요한 단계만 조합한다.'
    if not after:
        result.pop('hint', None)
        keys = ('kind', 'name', 'id', 'revision', 'matched_by', 'inspect', 'effects',
                'description', 'description_omitted')
        result['items'] = [{k: item[k] for k in keys} for item in result['items']]
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', required=True, type=int)
    parser.add_argument('--repeat', type=int, default=3)
    args = parser.parse_args()
    import torch
    torch.set_num_threads(2)
    assert tree_recall.ensure_model(block=True)
    # §9 당시의 설명을 고정한다. 이후 수리의 비교는 economy_choice에서 한다.
    config = dict(load_nodes_installed()['nodes']['self']['actions']['workflow'], description=BEFORE)
    new_line = render_action_brief('self', 'workflow', config)
    for i in range(args.repeat):
        for group, cases, rows in [('brief', KNOWN, probe.ROWS + MORE),
                                   ('extra', FRESH, probe.ROWS + MORE + NEW_ROWS),
                                   ('description', KNOWN, probe.ROWS + MORE)]:
            simple = group == 'description'
            for case in cases:
                for after in ([False, True] if i % 2 == 0 else [True, False]):
                    guide = ((config['description'] if after else BEFORE) if simple
                             else (new_line if after else OLD_LINE))
                    with patch.object(probe, 'explicit_matches', lambda q, r: Purpose(q).matches(r)), \
                            patch.object(probe, 'ROWS', rows):
                        row = probe.run(args.port, 107 + i, case, True, guide,
                                        present=None if simple else lambda m: present(m, after))
                    print(json.dumps(dict(row, group=group, after=after), ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
