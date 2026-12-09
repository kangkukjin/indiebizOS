"""설계 READ_REUSE_ACROSS_PROGRAMS_DESIGN_2026_12_09.md 6절 예행: 예행 대화(origin=training, 새 세션)로 과제를 보내고 끝까지 기다린다.

사용: indiebizOS 에서 .venv/bin/python3 docs/experiments/read_reuse_2026_12_09/run_rehearsal.py OUT.json [system|PROJECT/AGENT]
대상을 주지 않으면 시스템 AI, 예: 투자/agent_001 은 #7395 와 같은 투자컨설팅 에이전트(같은 에이전트는 턴이 겹치면 409 → 차례로 보낸다).
과제 문장에는 재사용을 넌지시 알리는 말을 넣지 않는다. 분석은 analyze_rehearsal.py.
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = "http://localhost:8765"
URLS = [
    "https://n.news.naver.com/mnews/article/008/0005452393?sid=101",
    "https://n.news.naver.com/mnews/article/081/0003707057?sid=101",
    "https://www.betanews.net/article/view/beta202612080098",
    "https://www.cnbc.com/2026/12/06/stock-market-today-live-updates.html",
    "https://finance.yahoo.com/markets/live/stock-market-today-monday-december-7-dow-sp-500-nasdaq-bitcoin-135138286.html",
]
TASKS = {
    "reuse": ("다음 다섯 기사를 근거로 2026년 12월 8일 코스피가 2% 넘게 하락 출발했다가 2% 상승 마감으로 돌아선 경위를 정리해줘. "
              "먼저 기사마다 무엇을 다루는지 확인하고, 장중 흐름을 다룬 기사들에서 시각·업종·수급이 적힌 문장을 찾아 근거로 인용해줘.\n"
              + "\n".join(URLS)),
    "fresh": "삼성전자 시세를 지금 조회하고, 30초 뒤에 다시 조회해서 그사이 값이 바뀌었는지 알려줘.",
}
PLAN = [("reuse", i) for i in range(6)] + [("fresh", i) for i in range(3)]


def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def get(path, timeout):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return json.load(r)


TARGET = "system"


def send(kind):
    if TARGET == "system":
        r = post("/system-ai/chat", {"message": TASKS[kind], "origin": "training", "session": "new", "background": True})
        return r["task_id"], f"/system-ai/tasks/{r['task_id']}", r.get("session_id")
    project, agent = TARGET.split("/")
    path = f"/projects/{urllib.parse.quote(project)}/agents/{agent}/command"
    while True:
        try:
            r = post(path, {"command": TASKS[kind], "origin": "training", "session": "new", "background": True})
            break
        except urllib.error.HTTPError as exc:
            if exc.code != 409:      # 같은 에이전트의 턴이 아직 돌고 있다 — 끝나기를 기다렸다 다시 보낸다
                raise
            time.sleep(20)
    return r["task_id"], urllib.parse.quote(r["status_url"], safe="/?=&"), r.get("session_id")


def one(item):
    kind, n = item
    started = time.time()
    task_id, url, session_id = send(kind)
    receipt = {"session_id": session_id}
    view = {}
    while time.time() - started < 1800:
        view = get(url + ("&" if "?" in url else "?") + "wait=60", 90)
        # 접수증의 state 는 queued→running→succeeded/failed/cancelled, status 는 completed 로 끝난다(2026-12-09 실측).
        if view.get("status") == "completed" or view.get("state") in ("succeeded", "failed", "cancelled"):
            break
    return {"kind": kind, "n": n, "task_id": task_id, "session_id": receipt.get("session_id"),
            "state": view.get("state"), "seconds": round(time.time() - started, 1),
            "result": view.get("result"), "error": view.get("error")}


if __name__ == "__main__":
    out = sys.argv[1]
    TARGET = sys.argv[2] if len(sys.argv) > 2 else "system"
    with ThreadPoolExecutor(len(PLAN) if TARGET == "system" else 1) as pool:
        rows = list(pool.map(one, PLAN))
    json.dump(rows, open(out, "w"), ensure_ascii=False, indent=2)
    print(json.dumps([{k: r[k] for k in ("kind", "n", "task_id", "state", "seconds")} for r in rows], ensure_ascii=False))
