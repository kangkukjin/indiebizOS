"""주인용 AI 연락처의 명시적인 비교 기록을 개인 단서에서 다시 찾게 한다."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import boot_paths  # noqa: E402,F401
import principal
from clue_events import digest
from clue_store import ClueStore, Origin
from clue_experience import store


def link_review(agent_id, row, label, *, local_dir):
    # 개인 목록의 검토자가 내린 판정이다. 외부 답변을 사실이나 성능 측정값으로 승격하지 않는다.
    review = json.loads(row["info"])
    cue = review["cue"]
    if not principal.is_owner():
        raise PermissionError("주인용 AI 연락처입니다.")
    owner = principal.current().key()
    source = f'agent_{agent_id}_review_{row["seq"]}_' + digest(row["info"].encode())
    identity = f'private/{digest(owner.encode())}/agent/{agent_id}/' + digest(cue.encode())
    fact = {
        "title": f"{label} 비교 · {cue}",
        "text": (f'{cue} 업무에서 {label}의 개인 비교 기록은 {review["verdict"]}. '
                 f'AI에이전트목록 detail id={agent_id}의 경험 {row["seq"]}에서 '
                 '비교 조건과 현재 관계·요금을 확인한다. 기존 도구로 충분하면 직접 처리한다.'),
        "scope": f'{row["stamp"][:10]}에 기록한 조건에서만 적용. 수신은 품질 검증과 다르다.',
        "basis": "reported", "source": source, "cues": [cue, "외부 AI 업무 비교"],
    }
    # 별도 원장을 시험할 때는 개인 단서에도 쓰지 않는다.
    graph = store() if local_dir is None else ClueStore(local_dir / "graph.sqlite3")
    return graph.learn(identity, fact, origin=Origin(owner, "agent_directory"),
                       verified={source})["saved"]
