"""070 발신(등록 스크립트 전화걸기) 용례를 해마와 재학습 코퍼스에 멱등 시딩한다. 단일 경로 add_examples_batch."""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401

HEAD = "#!ibl edition=2\n"
SEEDS = [
    ("김서린에게 전화해서 오늘 저녁 늦는다고 전하고 들어갈 때 뭐 사 갈지 물어봐줘",
     '[self:script]{op:"run",id:"전화걸기",args:{recipient:"김서린",caller_name:"민수",message:"오늘 저녁에 늦는다",questions:["들어갈 때 사 갈 것이 있는지"]}}'),
    ("박 과장님한테 전화 걸어서 내일 회의가 3시로 바뀌었다고 알려줘",
     '[self:script]{op:"run",id:"전화걸기",args:{recipient:"박 과장",caller_name:"민수",message:"내일 회의가 3시로 바뀌었다"}}'),
    ("주소록에 없는 010-1234-5678 번호로 전화해서 택배를 경비실에 맡겨 달라고 전해줘",
     '[self:script]{op:"run",id:"전화걸기",args:{recipient:"택배 기사",caller_name:"민수",message:"택배를 경비실에 맡겨 달라",number:"010-1234-5678"}}'),
    ("전화걸기 접수증이 choosing 이고 사용자가 후보 가운데 첫 번째 사람을 골랐다. 그 사람에게 걸어줘",
     '[self:script]{op:"run",id:"전화걸기",args:{op:"select",call_id:"call_0f3a",option:0}}'),
    ("방금 접수한 전화 걸지 말고 취소해줘",
     '[self:script]{op:"run",id:"전화걸기",args:{op:"cancel",call_id:"call_0f3a"}}'),
    ("아까 걸어 달라고 한 전화가 지금 어떤 상태인지 확인해줘",
     '[self:script]{op:"run",id:"전화걸기",args:{op:"status",call_id:"call_0f3a"}}'),
    ("Call Kim Seorin, tell her I will be late tonight and ask what to buy on the way home",
     '[self:script]{op:"run",id:"전화걸기",args:{recipient:"김서린",caller_name:"민수",message:"오늘 저녁에 늦는다",questions:["들어갈 때 사 갈 것이 있는지"]}}'),
]


SEEDS.extend([
    ("가게 대표번호로 직접 걸어 오늘 영업 마감 시간을 물어봐 줘",
     '[self:script]{op:"run",id:"전화걸기",args:{recipient:"가게",caller_name:"민수",message:"오늘 영업시간을 확인합니다",questions:["몇 시에 닫나요?"]}}'),
    ("병원 접수처로 내 대신 통화해서 몇 시에 오면 되는지 확인해",
     '[self:script]{op:"run",id:"전화걸기",args:{recipient:"병원",caller_name:"민수",message:"예약 시각을 확인합니다",questions:["예약 시간이 언제인가요?"]}}'),
    ("주소록 친구의 앱을 울려서 영상으로 대화할래",
     '[self:script]{op:"run",id:"미디어세션",args:{op:"create",kind:"call",purpose:"video_call",target:"친구"}}'),
    ("내 연락처 친구한테 앱에서 음성 통화 초대를 보내",
     '[self:script]{op:"run",id:"미디어세션",args:{op:"create",kind:"call",purpose:"voice_call",target:"친구"}}'),
    ("손발로 등록한 거실 태블릿의 카메라 화면을 보여줘",
     '[self:script]{op:"run",id:"미디어세션",args:{op:"create",kind:"extension",purpose:"camera",target:"거실 태블릿"}}'),
    ("내 앱에서 연결 기기의 카메라를 열어서 거기 보이는 화면을 볼래",
     '[self:script]{op:"run",id:"미디어세션",args:{op:"create",kind:"extension",purpose:"camera",target:"연결 기기"}}'),
    ("등록한 폰 마이크 소리를 여기서 듣고 싶어",
     '[self:script]{op:"run",id:"미디어세션",args:{op:"create",kind:"extension",purpose:"microphone",target:"폰"}}'),
    ("이 노래 파일을 거실PC 스피커에서 재생해줘",
     '[self:script]{op:"run",id:"미디어세션",args:{op:"create",kind:"extension",purpose:"playback",target:"거실PC",content:{path:"~/Music/a.mp3"}}}'),
    ("지금 연결된 앱 통화 세션들을 보여줘",
     '[self:script]{op:"run",id:"미디어세션",args:{op:"list"}}'),
    ("이 미디어 통화 세션의 연결을 끊어줘",
     '[self:script]{op:"run",id:"미디어세션",args:{op:"end",session_id:"media_example",reason:"done"}}'),
])


def main():
    from ibl_usage_db import IBLUsageDB
    db = IBLUsageDB()
    assert db._load_model_sync(), "임베딩 모델 로드 실패"
    with sqlite3.connect(ROOT / "data/ibl_usage.db") as conn:
        have = {r[0] for r in conn.execute("SELECT intent FROM ibl_examples")}
    rows = [{"intent": intent, "ibl_code": HEAD + code, "nodes": "self", "source": "manual_seed", "category": "single",
             "tags": "media-session,미디어세션" if "미디어세션" in code else "outbound-call,전화걸기,070발신"} for intent, code in SEEDS if intent not in have]
    added = db.add_examples_batch(rows)
    assert added == len(rows), f"시드 일부가 거부되었습니다 ({added}/{len(rows)})"
    target = ROOT / "data/training/ibl_distilled.json"
    corpus = json.loads(target.read_text())
    known = {(r.get("intent"), r.get("ibl_code")) for r in corpus}
    for intent, code in SEEDS:
        if (intent, HEAD + code) not in known:
            corpus.append({"intent": intent, "ibl_code": HEAD + code, "source": "manual_seed"})
    target.write_text(json.dumps(corpus, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"outbound call: {added} examples added and indexed")
    evaluate(db)


QUERIES = {
    "전화걸기": [
        "어머니께 전화해서 주말에 가도 되는지 여쭤봐줘", "이 대리에게 전화 걸어서 자료 받았는지 물어봐",
        "아빠 휴대폰에 전화해서 주차 위치 물어봐 줘", "070 회선으로 식당에 몇 시까지 하는지 알아봐",
        "거래처 유선으로 전화해서 방문 일정 전해줘", "김 선생님 전화번호로 걸어서 오늘 늦는다고 알려줘",
        "앱 없는 택배 기사님께 전화로 경비실에 맡겨 달라고 해줘", "내 대신 치과에 전화해서 예약 시간 확인해줘",
        "방금 걸어 달라고 한 일반 전화는 취소해줘", "아까 070으로 건 전화에서 상대가 뭐랬어"],
    "미디어세션": [
        "상대 앱에 영상통화 요청 보내줘", "동료의 IndieBiz 앱으로 음성 통화 연결해줘",
        "등록한 기기의 카메라를 앱으로 열어줘", "상대가 수락하면 영상으로 이야기하고 싶어",
        "Nostr 연락처의 앱에 통화 벨을 울려줘", "연결된 폰의 마이크를 들어볼래",
        "영상통화 중인 미디어 세션을 끝내줘", "원격 스피커로 지금 음악 재생을 옮겨줘",
        "집 태블릿 카메라를 이 화면에 띄워줘", "앱끼리 하는 통화 연결 상태를 확인해줘"]}


def evaluate(db):
    for script, queries in QUERIES.items():
        ranks = []
        for query in queries:
            hits = db.search_hybrid(query, top_k=3)
            ranks.append(next((i for i, hit in enumerate(hits, 1) if script in hit.ibl_code), None))
        print(script, f"{sum(x is not None for x in ranks)}/{len(queries)}", ranks)


if __name__ == "__main__":
    if sys.argv[1:] == ["--evaluate"]:
        from ibl_usage_db import IBLUsageDB
        db = IBLUsageDB()
        if not db._load_model_sync():
            raise SystemExit("로컬 검색 모델을 열 수 없습니다")
        evaluate(db)
    else:
        main()
