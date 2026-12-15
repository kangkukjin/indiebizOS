"""§10의 검색 비용 비교와 §11의 자발적 부품 탐색 비교. 합성 과제만 사용한다."""
import argparse
import json
from pathlib import Path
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


ECONOMY = '관용구 관리·실행. 주인 직접 대화에서 모르는 절차만 search(query)로 관용구·스크립트 검색. 단순 연산·아는 조합은 바로.'

PREVIOUS_GUIDE = """어휘·등록 스크립트·관용구·드라이버는 현재 계약으로 발견하고 조합한다. 형태 전환은 사용자가
결정하며 빈도로 자동 전환하지 않는다. 계약이 소개에 이미 있으면 같은 설명을 다시 조회하지 않는다.
`contract_known:false`나 생략된 상세는 완료 보장이 아니므로 필요한 정보만 inspect로 확인한다."""

# 기존 29개와 같은 부품을 새 표현으로 요청한다. 어떤 절차를 찾아야 하는지는 말하지 않는다.
TRANSFER = [
    ('readings', '이 센서 자료를 장치별로 살펴서 온도 측정값이 빠진 기록들을 모아 줘.', 'fn:K7'),
    ('recording', '회의 녹음을 받아쓰고 누가 한 말인지 나눠서 대화록을 만들어 줘.', 'script:V7'),
    ('pictures', '사진들을 작게 줄이고 전부 PNG 사본으로 저장해 줘.', 'script:W3'),
    ('mail', '본문은 원래대로 두고 이메일 부분만 가린 복사본을 따로 줘.', 'script:J2'),
    ('totals', '판매 내역을 지역별로 묶어 매출 합계가 가장 큰 세 지역만 보여 줘.', 'fn:M6'),
    ('outline', 'PDF 열 개에서 차례만 뽑아 파일별로 모아 줘.', 'script:D4'),
    ('missing', '주문번호로 두 목록을 비교해서 한쪽에 빠진 주문들을 알려 줘.', 'fn:R8'),
    ('summary', '이 긴 자막을 구간별로 요약한 다음 한 편으로 합쳐 줘.', 'fn:U5'),
    ('scale', '100에 0.75를 곱해 줘.', None),
    ('only', '이 목록의 첫 행만 남겨 줘.', None),
    ('sorted', '이미 받은 문서 제목 세 개를 가나다순으로 보여 줘.', None),
    ('reuse', '입력 형식을 확인한 [fn:검사]로 이 두 행을 검사해 줘.', None),
]
# 목적만 제시한 기존 과제. 이름·기존 절차를 언급하거나 방법을 찾아 달라는 과제는 따로 센다.
IMPLICIT = {'archive', 'images', 'fold', 'text', 'audio', 'mask', 'check', 'track'}


def check_followup():
    """M6에 대응하는 공개 관용구와 고정된 입력만 실행한다. 모델의 문자열은 코드에 넣지 않는다."""
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    from ibl_v2_runtime import Runtime

    root = Path(__file__).resolve().parents[3]
    seeds = json.loads((root / 'data/idioms/legacy_port_seeds.json').read_text(encoding='utf-8'))
    library = {s['alias']: s['ibl_code'] for s in seeds if s.get('alias') == '묶어순위내기'}
    code = ('[fn:묶어순위내기]{목록:$rows,묶음:"지역",값열:"매출",개수:3}'
            ' >> [table:select]{columns:["지역","합계"]}')
    inputs = {'rows': [{'지역': k, '매출': v} for k, v in [('가', 2), ('나', 7), ('다', 4), ('가', 8), ('라', 3)]]}
    plan = compile_program(code, load_registry(str(root)), inputs, library)
    if plan.issues:
        raise ValueError(plan.report())
    result = Runtime(plan, inputs).run()
    return result['success'] and result['value'] == [
        {'지역': '가', '합계': 10}, {'지역': '나', '합계': 7}, {'지역': '다', '합계': 4}]


def display(matches, after):
    if not after:
        return present(matches, True)
    return _bounded([(dict(r, revision='a' * 64), reason) for r, reason in matches], 3, True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', required=True, type=int)
    parser.add_argument('--repeat', type=int, default=3)
    parser.add_argument('--implicit', action='store_true', help='조합 교재의 해당 문단만 교체해 비교')
    args = parser.parse_args()
    import torch
    torch.set_num_threads(2)
    assert tree_recall.ensure_model(block=True)
    config = load_nodes_installed()['nodes']['self']['actions']['workflow']
    if args.implicit:
        path = Path(__file__).resolve().parents[3] / 'data/guides/ibl_composition.md'
        guide = path.read_text(encoding='utf-8').split('## 부품의 형태와 완료 의미\n\n', 1)[1].split('\n\n', 1)[0]
        brief = render_action_brief('self', 'workflow', config)
        lines = [brief + '\n' + text for text in (PREVIOUS_GUIDE, guide)]
    else:
        lines = [render_action_brief('self', 'workflow', dict(config, description=description))
                 for description in (BEFORE, ECONOMY)]
    common = probe.ROWS + MORE
    groups = [('brief', KNOWN, common), ('extra', FRESH, common + NEW_ROWS),
              ('check', CHECK, common + NEW_ROWS + EXAMPLES)]
    if args.implicit:
        groups.append(('transfer', TRANSFER, common + NEW_ROWS + EXAMPLES))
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
                                        present=lambda matches: display(matches, args.implicit or after))
                        elapsed = monotonic() - start
                    if args.implicit:
                        kind = ('direct' if case[2] is None else
                                'implicit' if group == 'transfer' or case[0] in IMPLICIT else 'guided')
                        row['request_kind'] = kind
                        if row['choice'] == 'fn:M6' and row['correct']:
                            row['fixed_followup_ok'] = check_followup()
                    print(json.dumps(dict(row, group=group, after=after, elapsed=elapsed),
                                     ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
