"""기존 공개 단서만 읽는다. 제목·본문·ID·검색 결과를 출력하거나 저장하지 않는다."""
import boot_paths  # noqa: F401
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from time import perf_counter, sleep

from compare import ClueStore, args, model


class ReadOnly(ClueStore):
    @contextmanager
    def transaction(self, write=False, *, deadline=None):
        assert not write
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            yield db


# 원장의 첫 공개 조사 묶음에서 분야별 목표를 먼저 지정했다.
PAIRS = [
    ("에이전트 맵", "한국에서 쓸 수 있는 AI 업무 도구를 얼마나 조사했나"),
    ("개발 주체", "공식 제작과 이용자 제작 서버가 몇 개씩인가"),
    ("후기의 공백", "써본 사람들의 평가가 아예 없는 조합 수"),
    ("국민비서", "채팅으로 증명서를 발급받는 서비스"),
    ("플레이스", "지도에서 식당을 골라도 예약이 안 되는 조건"),
    ("메타 뮤즈", "한국 출시 여부를 서로 다르게 알린 서비스"),
    ("서비스별 편차", "장을 볼 때 로그인 때문에 실패한 사례"),
    ("닷츠의", "옷이나 화장품을 대신 골라 담는 비서"),
    ("kordoc", "기존 한글 양식의 빈칸만 채우기"),
    ("사업자등록", "폐업 여부랑 진짜 등록된 업체인지는 같은 조회인가"),
    ("korea-benefits", "복지 신청자의 소득이나 재산을 자동으로 판별할 수 있나"),
    ("철도 시간표", "기차가 늦는지와 표가 몇 장 남았는지 알 수 있을까"),
    ("korean-law", "법령을 잘못 인용한 부분을 찾으려면"),
    ("홈택스", "세금 신고의 마지막 단계는 누가 해야 하나"),
]


def run():
    store = ReadOnly(Path("data/task_memory/단서/graph.sqlite3"))
    with store.transaction() as db:
        store._audience(db, "")
        known = list(db.execute("""SELECT n.title,n.id FROM node n JOIN event e ON e.node=n.id
                WHERE n.identity GLOB 'reading/*' AND e.state='active' ORDER BY e.seq"""))
        print("visible", db.execute("SELECT count(*) FROM node").fetchone()[0])
    if args.mode in ("all", "auto"):
        from clue_vectors import VectorSearch
        encoder = model()
        store.semantic = VectorSearch(lambda: encoder)
    total = 0
    for index, (label, question) in enumerate(PAIRS):
        goal = next(n for title, n in known if label in title)
        start = perf_counter()
        for _ in range(1 if args.cold else 40):
            if args.mode == "auto":
                answer = store.call(dict(op="search", query=question), automatic=True)
            else:
                answer = store.call(dict(op="search", query=question, mode="hybrid" if store.semantic else "lexical"))
            if args.cold or answer["semantic_status"] in ("off", "ok"):
                break
            sleep(.1)
        assert answer["status"] == "ok"
        assert args.cold or answer["semantic_status"] in ("off", "ok")
        rank = next((k for k, item in enumerate(answer["items"], 1) if item["id"] == goal), None)
        if args.cold:
            print(index+1, rank, answer["semantic_status"], round((perf_counter()-start)*1000, 2))
            sleep(.25)
        else:
            print(index+1, rank)
        total += int(bool(rank))
    print(args.mode, total, len(PAIRS))


if __name__ == "__main__":
    run()
