"""명시 검색 순위만 비교한다. 부품을 실행하거나 개인 원장 내용을 출력하지 않는다."""
import hashlib
import json
from pathlib import Path
import sys
from time import monotonic

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'backend'))
import boot_paths  # noqa: E402,F401
import function_store  # noqa: E402
from reusable_catalog import explicit_matches  # noqa: E402
from reusable_purpose import Purpose  # noqa: E402
from script_mutation import registry_view  # noqa: E402

DEV = [
    ("여러 사이트에서 원하는 문구만 뽑아 표로 비교하기", "fn:주소별발췌"),
    ("웹 페이지들을 한 편씩 짧게 간추려 줘", "fn:각각읽고요약"),
    ("조회된 행에서 중복을 제거한 다음 상위 몇 개만", "fn:중복빼고추리기"),
    ("긴 자막을 쪼개서 요약본을 하나로 합치기", "fn:잘라각각종합"),
    ("항목별로 합산해서 순서대로 상위 그룹 구하기", "fn:묶어순위내기"),
    ("폴더 속 마지막에 수정된 파일을 읽기", "fn:최신파일읽기"),
    ("원격 컴퓨터에서 작업이 끝났는지 확인", "fn:외부PC작업확인"),
    ("시트에 수식 수정 제안 만들기", "fn:범위제안"),
    ("사진의 해상도를 줄이고 포맷 바꾸기", "script:이미지변환"),
    ("디렉터리 안에서 바뀐 파일 경로와 크기 보기", "script:폴더변화"),
    ("zip 안에 뭐가 들었는지 목록 확인", "script:압축"),
    ("브라우저로 페이지를 열어 오류가 있는지 검사", "script:웹화면확인"),
    ("에피소드별 사용량을 집계하고 싶다", "script:에피소드통계"),
    ("최근 모집 중인 위시켓 공고 가져오기", "script:일감공고수집"),
    ("도면에 적힌 글자와 위치 좌표 추출", "script:도면문자"),
    ("음성 파일을 글로 받아쓰기", "script:음성받아쓰기"),
]
HOLD = [
    ("중복을 걸러 기존 JSON 파일에 새 항목 덧붙이기", "fn:원장에누적"),
    ("표를 지정한 열 순으로 정돈해 일부 열만 남긴다", "fn:정렬해추리기"),
    ("보증금 범위 안에 드는 전세 매물 찾기", "fn:전세예산추리기"),
    ("문서에서 드래그한 부분만 고쳐 수정안을 보여주기", "fn:선택교정"),
    ("여러 검색어의 결과를 제목과 링크와 날짜로 묶기", "fn:검색묶음추리기"),
    ("원격 PC에 파일 전송 후 저장 확인", "fn:외부PC파일보내기"),
    ("이번 코드 변경사항 커밋", "fn:기록하기"),
    ("미국 이베이에서 최근 판매 수량과 실거래가 조사", "fn:이베이리서치"),
    ("밖으로 전화를 걸어서 상대방의 답변 받기", "script:전화걸기"),
    ("식약처에서 허가한 약품 정보 찾기", "script:의약품허가조회"),
    ("낙찰된 일본 야후 경매 상품 리스트 가져오기", "script:야후옥션낙찰"),
    ("폴더가 디스크 공간을 얼마나 차지하는지", "script:폴더용량"),
    ("동영상의 소리 크기를 맞추고 피크 검사", "script:영상음량정렬"),
    ("발표 자료를 장별 JSON에서 HTML 슬라이드로 만들기", "script:슬라이드틀적용"),
    ("스크린샷 대신 웹 화면 열고 오류 및 관측값 확인", "script:웹화면확인"),
    ("나라장터 용역 입찰 공고 최신 목록 수집", "script:일감공고수집"),
]
NEGATIVE = ["빵 반죽 발효 시간 환산", "행성 사이 공전 주기", "나무 나이테 세기", "고양이 털 무늬 분류",
            "화분 흙 산도 측정", "뜨개질 코 계산", "숲속 새 울음 종류 감별", "자전거 체인 길이 재기"]

# 순위 결합 방식을 결정한 다음 추가한 문항. 업무 승인과 최종 실행은 이 시험에 포함하지 않는다.
EXTRA = [
    ("프로젝트에서 지난주 이후 달라진 파일이 있을 때만 다시 조사", "fn:프로젝트재조사"),
    ("스프레드시트의 선택 영역을 읽고 수식을 바꿀 초안 만들기", "fn:범위제안"),
    ("외부 컴퓨터에서 만든 산출물을 중앙 컴퓨터로 복사", "fn:외부PC파일가져오기"),
    ("뉴스 제목과 날짜를 여러 출처에서 같은 형식으로 정리", "fn:검색묶음추리기"),
    ("zip 파일 속 자료를 풀기 전에 내용 확인", "script:압축"),
    ("약이 전문의약품인지 일반의약품인지 허가 자료에서 조사", "script:의약품허가조회"),
    ("웹페이지가 깨졌는지 실제로 열어 보고 오류 수집", "script:웹화면확인"),
    ("녹음 파일에서 사람이 말한 내용을 텍스트로 옮기기", "script:음성받아쓰기"),
]


def catalog():
    folder = ROOT / 'data/scripts'
    scripts = registry_view(folder / 'registry.yaml')
    rows = [dict(id="script:" + name, name=name, description=e.get("description", ""))
            for name, e in scripts.items() if not e.get('phone_app') and (folder / e['file']).is_file()]
    rows += [dict(id='fn:' + e['name'], name=e['name'], description=e.get('description', ''))
             for e in function_store.snapshot()['records'].values()
             if e.get('state') == 'active' and not e.get("problem")]
    return sorted(rows, key=lambda r: r["id"])


def compare(label, cases, rows):
    before = after = lost = unavailable = 0
    times = []
    for query, goal in cases:
        assert not goal or any(r['id'] == goal for r in rows), "원장 변경으로 평가 목표가 사라졌습니다"
        old = [r['id'] for r, _ in explicit_matches(query, rows)[:3]]
        start = monotonic()
        ranker = Purpose(query)
        current = [r['id'] for r, _ in ranker.matches(rows)[:3]]
        unavailable += ranker.status != 'ok'
        times.append(round(1000 * (monotonic() - start), 1))
        before += goal in old if goal else bool(old)
        after += goal in current if goal else bool(current)
        lost += bool(goal and goal in old and goal not in current)
    print(label, len(cases), 'before', before, 'after', after, 'lost', lost, 'not_ready', unavailable,
          'first_ms', times[0], 'median_ms', sorted(times)[len(times)//2])


def compose(rows):
    """미리 지정한 정답이 검색됐을 때만 격리된 표 연산으로 호출한다. 모델의 선택 시험과 별개다."""
    from tempfile import TemporaryDirectory
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    from ibl_v2_runtime import Runtime
    cases = [
        (DEV[2], '키:"id",개수:2', 'id', ['a', 'b']),
        (DEV[4], '묶음:"id",값열:"n",개수:2', '합계', [7, 5]),
        (HOLD[1], '기준:"n",내림차순:true,개수:2,열:["n","id"]', 'n', [5, 4]),
    ]
    sources = {e['name']: e['source'] for e in function_store.snapshot()['records'].values()
               if e['state'] == 'active' and not e.get('problem')}
    before = after = 0
    with TemporaryDirectory() as root:
        keys = {'table:' + key for key in ('dedup', 'take', 'sort', 'select', 'groupby')}
        registry = {k: v for k, v in load_registry(root).items() if k in keys}
        for (query, target), args, column, expected in cases:
            old = [r['id'] for r, _ in explicit_matches(query, rows)[:3]]
            found = [r['id'] for r, _ in Purpose(query).matches(rows)[:3]]
            if target not in old and target not in found:
                continue
            name = target.split(':')[1]
            code = ('$x=[{id:"a",n:4},{id:"a",n:3},{id:"b",n:5}]\n'
                    f'$r=[fn:{name}]{{목록:$x,{args}}}\n'
                    f'return map($r,($v)=>$v.{column})')
            plan = compile_program(code, registry, definitions={name: sources[name]})
            assert not plan.issues and not plan.effects - {'pure'}, plan.issues
            result = Runtime(plan).run()
            assert result['success'] and result['value'] == expected
            before += target in old
            after += target in found
    print('found_then_composed', len(cases), 'before', before, 'after', after)


def main():
    import torch
    import tree_recall
    torch.set_num_threads(2)
    if not tree_recall.ensure_model(block=True):
        raise RuntimeError('로컬 인코더 준비 실패')
    rows = catalog()
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    print('catalog', len(rows), digest[:16])
    for label, cases in [('dev', DEV), ('hold', HOLD), ('extra', EXTRA),
                         ('unrelated_hits', [(q, None) for q in NEGATIVE])]:
        compare(label, cases, rows)
    compose(rows)
    exact = sum(Purpose(r['id']).matches(rows)[0][0]['id'] == r['id'] for r in rows)
    print('exact', exact, '/', len(rows))


if __name__ == '__main__':
    main()
