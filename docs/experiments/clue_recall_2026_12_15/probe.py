"""재현 전용. 합성 단서만 임시 원장에 적고 로컬 캐시의 CPU 모델만 쓴다."""
import boot_paths  # noqa: F401
import json
import os
import tempfile
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from clue_store import ClueStore, Origin

# 각 묶음은 두 전언, 두 전언에서 도출한 판단, 같은 분야의 독립 사례다.
# 각 줄은 제목, 본문, 적용 범위, 찾는 말. 질문은 별도이며 색인에 넣지 않는다.
GROUPS = [
    [
        "내보내기 실험|병합 셀의 너비가 달라졌다|문서 변환기 구판|격자 폭",
        "단순 양식 실험|각 칸이 분리된 표는 모양을 유지했다|문서 변환기 구판|한글 서식",
        "양식 변환 주의|표의 구조에 따라 보존 여부를 따로 대조한다|사무 문서|변환 점검",
        "인쇄 배율|종이 여백이 달라졌다|문서 출력|페이지 크기",
    ], [
        "주문 응답|접수 뒤 재고 부족으로 취소됐다|결제 예약|주문번호",
        "등록 처리|일괄 등록 후 일부 품목이 노출되지 않았다|상품 관리|비공개 항목",
        "접수 후 완료 확인|각 항목의 최종 상태까지 조회한다|비동기 거래|요청 성공",
        "환불 처리|카드 승인 취소에 사흘이 걸렸다|결제 철회|반품",
    ], [
        "초록 수집|검색 목록에는 논문의 결론이 생략됐다|학술 조사|서지 정보",
        "문헌 대조|본문에서 표본의 연령 제한을 확인했다|학술 조사|연구 대상",
        "논문 인용 조건|요약만 읽고 적용 대상을 단정하지 않는다|근거 검토|표본 범위",
        "전자책 열람|도서관 외부에서는 인증이 필요했다|대출|논문 복사",
    ], [
        "카메라 전환|렌즈를 바꾼 직후 초점이 흔들렸다|모바일 촬영|접사",
        "야간 녹화|광량이 적어 노출 시간이 늘어났다|모바일 촬영|셔터",
        "촬영 품질 점검|어두운 곳에서는 화면이 안정된 뒤 찍는다|휴대전화|흔들림",
        "화면 공유|창 전환 뒤 검은 화면이 나타났다|화상 통화|발표",
    ], [
        "운행 변경|마지막 배의 출항이 취소됐다|해상 교통|여객선",
        "정류장 공지|휴일에는 오후 노선이 감편됐다|시외버스|공휴일",
        "귀가 일정 확인|돌아올 교통편을 당일 다시 확인한다|섬 여행|운항표",
        "예약 변경|숙박 날짜를 바꾸면 요금이 올랐다|여행 숙소|객실",
    ], [
        "녹취 대조|발화자가 바뀔 때 한 문장이 누락됐다|면담 음성|화자 분리",
        "중첩 구간|동시 발언이 한 사람의 말로 기록됐다|면담 음성|전사",
        "대화록 검수|발언 경계를 원본과 비교한다|구술 기록|녹음 확인",
        "자막 위치|앞부분의 무음만큼 시각이 밀렸다|영상 편집|시간 동기화",
    ], [
        "통계 개편|분류 기준이 바뀌어 이전 수치와 단절됐다|연간 고용률|시계열",
        "기준연도 수정|물가 지수의 가중치가 달라졌다|장기 통계|소비 바구니",
        "연도별 비교 조건|집계 방식의 일관성을 확인한다|경제 분석|기준 변경",
        "월별 증감|계절 요인으로 매출이 올랐다|매장 통계|성수기",
    ], [
        "저장 판본|옛 사본이 최신 원고를 덮었다|공동 편집|동시 저장",
        "이름 충돌|같은 이름의 첨부가 기존 파일을 대체했다|자료 정리|중복 경로",
        "원본 보호|기존 파일의 변경 여부를 대조한 뒤 반영한다|여러 작성자|버전 관리",
        "백업 주기|주말에는 사본이 생기지 않았다|예약 복사|누락",
    ],
]
# 첫 열은 각 묶음 첫 전언을 찾는 표현 변형, 둘째 열은 두 근거를 모두 찾는 질문.
QUESTIONS = [
    ("칸을 합치기만 하면 폭이 틀어져", "양식 변환 주의 판단의 근거는"),
    ("구매 신청이 됐는데 물건이 없다고 철회됐어", "접수 후 완료 확인 사례를 비교해 줘"),
    ("검색 결과만 보고 논문 결론까지 알 수 있나", "논문 인용 조건의 근거"),
    ("휴대폰으로 가까이 찍으니 갑자기 흐려졌어", "촬영 품질 점검 사례"),
    ("저녁에 섬에서 못 빠져나온 경우", "귀가 일정 확인에 필요한 두 사례"),
    ("인터뷰에서 다음 사람이 말할 때 글이 빠져", "대화록 검수 판단의 근거"),
    ("일자리 비율의 과거 숫자를 이어서 봐도 될까", "연도별 비교 조건 사례"),
    ("둘이 함께 쓰니 예전 글로 돌아갔어", "원본 보호에 관한 판단의 근거"),
]
NEGATIVE = ["선인장 물주기", "기타 악보 조옮김", "된장찌개 끓이는 법", "일식 관측 장소",
            "고양이 털갈이", "신발 끈 매듭", "지하 암반 굴착", "식빵 천연 효모"]
# 1차 실험 후 제목을 숨긴 질문과 분야는 가까우나 답이 없는 반례를 추가했다.
INDIRECT = ["왜 변환할 때 표를 따로 비교해야 할까", "서버가 받았다고 다 끝난 건 아닌 이유",
            "연구 결과를 누구에게 적용할지 주의할 이유", "밤에 휴대폰 사진을 찍기 전에 기다리는 이유",
            "섬에서 되돌아오는 길이 막히는 이유", "인터뷰 글에서 누가 말했는지 틀리는 이유",
            "작년과 올해 경제 지표를 견줄 때 생기는 문제", "다른 사람이 쓴 자료가 사라지는 두 원인"]
NEAR = ["내보내기 실험에 쓴 장비 가격", "주문 응답 서버의 IP 주소",
        "초록 수집에 쓴 API 요금", "카메라 전환 버튼의 색깔",
        "운행 변경 안내 방송 성우", "녹취 대조 프로그램 설치 용량",
        "통계 개편 담당자 전화번호", "저장 판본의 암호화 알고리즘"]
REV = "8fca7c9c98c26599be0e14b9916b11a756a26f19"


def fixture(graph):
    ids, plain, context, queries = [], [], [], []
    for i, group in enumerate(GROUPS):
        refs = []
        for j, line in enumerate(group):
            title, text, scope, cue = line.split("|")
            uid = f"g{i}n{j}"
            entry = dict(title=title, text=text, scope=scope, cues=[cue])
            if j == 2:
                entry.update(basis="synthesis", premises=refs[:2], reason="두 관측의 조건을 대조했다")
            else:
                entry.update(source="source")
            with patch("clue_store.uid", return_value=uid):
                row = graph.call(dict(op="capture", key=uid, entry=entry),
                                 origin=Origin("reader", "task"), verified={"source"})
            assert row["saved"] and row["id"] == uid
            refs.append({k: row[k] for k in ("id", "event_key", "revision")})
            ids.append(uid)
            plain.append(f"{title} {text}")
            context.append(f"{title} {text} {scope} {cue}")
        first, second = ids[-4:-2]
        queries += [("exact", group[0].split("|")[0], [first]),
                    ("indirect", INDIRECT[i], [first, second]),
                    ("phrase", QUESTIONS[i][0], [first]),
                    ("pair", QUESTIONS[i][1], [first, second])]
    return ids, plain, context, queries + [("empty", q, []) for q in NEGATIVE] + [("near", q, []) for q in NEAR]


def encode(texts):
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false")
    import torch
    import embedding_guard
    import sentence_transformers as st
    from tree_recall import MODEL_NAME
    torch.set_num_threads(2)
    model = embedding_guard.load(lambda: st.SentenceTransformer(
        MODEL_NAME, local_files_only=True, device="cpu", revision=REV))
    print("model", MODEL_NAME, REV, st.__version__, torch.__version__, model.max_seq_length)

    def vectorize(batch):
        return model.encode(batch, normalize_embeddings=True, show_progress_bar=False, batch_size=16)

    vectors = vectorize(texts)
    times = []
    for query in texts[-48:]:
        started = perf_counter()
        vectorize([query])
        times.append(1000 * (perf_counter() - started))
    print("warm_single_cpu_ms median_lower p95", round(sorted(times)[23], 2), round(sorted(times)[45], 2))
    return vectors


def first_with_dependencies(graph, ranked, query):
    if not ranked:
        return []
    neighbors = graph.call(dict(op="expand", id=ranked[0], query=query))
    parents = [r["id"] for r in neighbors["items"]
               if any(e["rel"] == "dependency" and e["direction"] == "out" for e in r["edges"])]
    return list(dict.fromkeys(ranked[:1] + parents[:2] + ranked[1:]))[:4]


class FixtureRanks:
    """이 합성 자료는 낱장 ID와 첫 사건 키가 같다. 실제 공개 범위와 판본으로 주입한다."""

    def __init__(self, ranked):
        self.ranked = ranked

    def lookup(self, graph, reader, query, exclude):
        with graph.transaction() as db:
            graph._audience(db, reader)
            revisions = dict(db.execute("SELECT id,revision FROM node"))
        return [(n, n, revisions[n]) for n in self.ranked if n in revisions and n != exclude], "ok"


def probe(graph):
    graph.relations = False  # 이 실험에서는 직접 전제 효과를 바깥에서 분리 비교한다.
    ids, plain, context, queries = fixture(graph)
    import numpy as np

    isolated = ["신청서 빈칸 표 모양 유지", "kordoc HWPX 문서 처리", "신청서 빈칸 채우기 표 모양 유지"]
    v = encode(plain + context + isolated + [q for _, q, _ in queries])
    extra = v[2 * len(ids):2 * len(ids) + 3]
    sims = extra[0] @ np.vstack([v[len(ids):2 * len(ids)], extra[1:]]).T
    print("isolated B then A", [(round(float(s), 3), int(sum(sims > s)) + 1) for s in sims[-2:]])
    size = len(ids)
    scores = v[-len(queries):] @ v[:2 * size].T
    all_rows = []
    for i, (group, q, wanted) in enumerate(queries):
        def dense(offset):
            values = scores[i, offset:offset + size]
            return sorted(ids, key=lambda n: (-values[ids.index(n)], n))[:4]

        lex = graph.call(dict(op="search", query=q))
        card, ctx = dense(0), dense(size)
        graph.semantic = FixtureRanks(ctx)
        fusion = graph.call(dict(op="search", query=q, mode="hybrid"))
        lexical = [r["id"] for r in lex["items"]]
        rrf = [r["id"] for r in fusion["items"]]
        # 비교용. RRF 1위의 직접 전제를 2개까지 먼저 배치하고 총 4장을 유지한다.
        # 진단용 문턱. 운영 기준이 아니며 첫 실험을 본 뒤 고른 값이다.
        kept = [n for n in ctx if scores[i, size + ids.index(n)] >= 0.4]
        graph.semantic = FixtureRanks(kept)
        filtered = graph.call(dict(op="search", query=q, mode="hybrid"))
        filtered = [r["id"] for r in filtered["items"]]
        ranks = dict(lex=lexical, lex_graph=first_with_dependencies(graph, lexical, q),
                     card=card, context=ctx, rrf=rrf, graph=first_with_dependencies(graph, rrf, q),
                     gated=first_with_dependencies(graph, filtered, q))
        best = float(scores[i, size:].max())
        all_rows.append((group, wanted, ranks, best))
        print(group, q, wanted, json.dumps(ranks), round(best, 3))
    for group in ("exact", "phrase", "pair", "indirect", "empty", "near"):
        rows = [(w, r, s) for g, w, r, s in all_rows if g == group]
        # near는 같은 주제의 후보라도 답이 없을 때의 유사도만 본다. 빈 목록을 요구하지 않는다.
        if group == 'near':
            print(group, 'top cosine', [round(s, 3) for _, _, s in rows])
            continue
        print(group, {k: sum(set(w) <= set(r[k]) if w else not r[k] for w, r, _ in rows)
                      for k in rows[0][1]}, "top cosine", [round(s, 3) for _, _, s in rows])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        probe(ClueStore(Path(tmp) / "test.sqlite3"))
