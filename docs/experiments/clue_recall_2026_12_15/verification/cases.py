"""검색 비교 전 고정한 8개 분야. 앞 4개는 개발용, 뒤 4개는 평가용."""
import boot_paths  # noqa: F401
from unittest.mock import patch

from clue_store import Origin

# 두 전언, 판단, 표현 변경 두 개, 간접 근거 질문, 무관 질의 두 개.
CASES = [
    ("창고 습기", "바닥에 닿은 상자에 곰팡이가 생겼다", "포장 파손", "쌓아 놓은 짐의 아래쪽이 찌그러졌다",
     "보관 지침", "물건은 받침대 위에 두고 적재 높이를 제한한다", "종이 박스에 균이 피는 이유",
     "맨 밑에 깔아둔 물품이 눌렸어", "짐을 높이 쌓거나 땅에 놓으면 왜 안 되나", "월식 시간표", "재즈 화성학"),
    ("수업 출결", "지각한 학생이 결석으로 처리됐다", "과제 제출", "마감 직전 올린 파일의 도착 시간이 늦었다",
     "학사 이의신청", "출석과 제출 시각을 원기록으로 대조한다", "학교에 늦게 왔는데 안 왔다고 나와",
     "숙제는 기한 안에 냈는데 전송이 지연됐어", "학교 기록을 재검토할 두 사유", "가구용 왁스", "지질 탐사"),
    ("온실 관수", "흙이 젖은 채로 뿌리가 썩었다", "유리창 결로", "밤사이 잎에 물방울이 맺혔다",
     "재배 환경 관리", "급수량과 환기를 함께 조절한다", "물을 너무 줘서 작물이 상했어",
     "새벽에 식물에 이슬이 생겼어", "농장의 수분을 줄여야 하는 까닭", "대본 낭독", "공항 면세점"),
    ("악기 조율", "현이 느슨해져 음정이 낮아졌다", "공연장 반향", "벽에 부딪힌 소리가 뒤늦게 들렸다",
     "연주 전 점검", "현의 장력과 객석 음향을 확인한다", "기타 줄이 풀려서 키가 내려갔어",
     "홀 안에서 메아리가 울려", "무대에서 소리가 달라진 이유", "도서 반납일", "꿀벌 생태"),
    ("우편 반송", "동호수가 빠져 소포가 돌아왔다", "배달 지연", "폭설로 배송 차량이 멈췄다",
     "택배 사고 조사", "주소와 기상 상황을 확인한다", "아파트 몇 호인지 안 썼더니 물건이 되돌아왔어",
     "눈이 많이 와서 짐을 못 실어 나른 경우", "물건이 제때 도착하지 못한 두 이유", "배드민턴 규칙", "은하 회전"),
    ("발효 온도", "반죽이 차가워 부풀지 않았다", "오븐 열선", "윗면만 검게 탔다",
     "제빵 실패 분석", "숙성 조건과 위아래 열 분포를 살핀다", "추운 데 뒀더니 빵이 납작해",
     "구울 때 위쪽이 새까맣게 됐어", "빵을 만들다 망친 두 가지 원인", "조선왕조 계보", "철도 파업"),
    ("배터리 소모", "추위에 전지 사용 시간이 짧아졌다", "충전 단자", "먼지가 끼어 전원이 연결되지 않았다",
     "휴대기기 전력 진단", "주변 온도와 접촉 상태를 확인한다", "겨울에 휴대폰이 빨리 방전돼",
     "전기 꽂는 구멍에 이물질이 있어 작동하지 않아", "기계가 꺼졌을 때 점검할 두 원인", "박물관 입장료", "해초 양식"),
    ("주차 정산", "할인권이 만료되어 정상 요금이 청구됐다", "출차 인식", "번호판 오염으로 차단기가 열리지 않았다",
     "차량 출구 장애", "결제 내역과 등록 번호를 확인한다", "쿠폰 기한이 지나서 차 댄 값 다 냈어",
     "자동차 번호가 더러워서 문이 안 올라가", "주차장을 나갈 때 생긴 두 문제", "민요 채록", "야구 구종"),
]


def prepare(graph):
    rows = []
    for i, (a, x, b, y, title, desc, p, q, pair, n, m) in enumerate(CASES):
        scope = f"시범{i}호"
        code = f"REF{i:08d}"
        ids = [f"d{i}_{j}" for j in range(4)]
        refs = []
        for j, (name, text) in enumerate([(a, x), (b, y), (title, desc), (a + " 기록", "측정 장소를 바꿨다")]):
            entry = dict(title=name, text=text, scope=scope)
            if j == 2:
                entry.update(basis="synthesis", reason="현장 관찰 두 건", premises=refs[:2])
            else:
                entry.update(source="src")
            if not j:
                entry["cues"] = [code]
            with patch("clue_store.uid", return_value=ids[j]):
                saved = graph.call(dict(op="capture", entry=entry, key=ids[j]),
                                   origin=Origin("fixture", "worker"), verified={"src"})
            assert saved["saved"]
            refs.append({k: saved[k] for k in ("id", "revision", "event_key")})
        for version in ("초판", "개정판"):
            changed = graph.call(dict(op="append", id=ids[3], key=ids[3]+str(len(version)),
                                      expected_revision=refs[3]["revision"],
                                      entry=dict(kind="claim", source="src", scope=version,
                                                 text=version + (" 불합격" if version == "초판" else " 정상"))),
                                 origin=Origin("fixture", "worker"), verified={"src"})
            assert changed["saved"]
            refs[3]["revision"] = changed["revision"]
        rows.append([
            ("exact", a, ids[:1]), ("exact", code, ids[:1]),
            ("phrase", p, ids[:1]), ("phrase", q, ids[1:2]),
            ("pair", title, ids[:2]), ("pair", pair, ids[:2]),
            ("version", a + " 기록 초판", [ids[3], "초판"]),
            ("version", a + " 기록 개정판", [ids[3], "개정판"]),
            ("near", a + " 담당자 성명", []), ("near", b + " 예산액", []),
            ("empty", n, []), ("empty", m, []),
        ])
    return rows
