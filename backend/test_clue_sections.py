"""본체의 긴 자료 선별 및 근거 연결. 실제 개인 원장이나 네트워크를 사용하지 않는다."""
import json

import pytest

import boot_paths  # noqa: F401
import clue_experience
import clue_learning
import clue_reading
import episode_logger
import execution_turn
import principal
import runtime_utils
from clue_events import digest
from clue_sections import MAX_CALLS, MAX_SOURCES, merge_batches, reading_batches, sections
from test_clue_memory import turn


@pytest.mark.parametrize("n", [4200, 4201, 11964, 21000, 39999, 40000, 98000])
def test_no_hidden_middle(n):
    body = ("문단입니다. " * (n // 7 + 1))[:n]
    middle = "한가운데 중요한 독서 판단입니다"
    body = body[:n//2] + middle + body[n//2+len(middle):]
    parts = sections(body)
    assert 1 <= len(parts) <= MAX_CALLS and all(p in body for p in parts)
    assert any("한가운데 중요한 독서 판단입니다" in p for p in parts)
    if len(body) <= 40000:
        assert sum(map(len, parts)) >= len(body)
        assert parts[0] == body[:len(parts[0])] and body.endswith(parts[-1])


def test_early_document_middle_survives_later_reads(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    monkeypatch.setattr(runtime_utils, "in_test_process", lambda: False)
    monkeypatch.setattr(episode_logger, "current_trajectory_identity", lambda: dict(episode_id=123))
    monkeypatch.setattr(episode_logger, "record_trajectory_event", lambda *args: None)
    proof = "지방 기록관에서 양피지의 이중 필기 흔적이 발견됐다."
    claim = "기록관의 양피지는 두 번 쓰인 문서이므로 이전 글씨도 대조해야 한다."
    answer = ("# 소개\n" + "대조 순서입니다. " * 380 + "\n# 지방 기록관\n" + claim
              + "\n# 요약\n" + "문헌 목록입니다. " * 510)
    requests = []

    def select(binding, passages, section):
        requests.append(section)
        if claim not in section:
            return "invalid"
        source = next(i for i, p in enumerate(passages, 1) if proof in p.text)
        return json.dumps(dict(facts=[dict(title="양피지", scope="기록관", text="겹쳐 쓴 자국이 있다.",
            cues=["이중 필기"], source=source, quote=proof)],
            judgments=[dict(basis="synthesis", title="문헌 대조", scope="겹친 사본",
            text="하층 필기도 판독 대상이다.", cues=["하층 글씨"], premises=[1],
            reason="기존 문장이 남아 있을 수 있다.", answer_quote=claim[:20])]))

    monkeypatch.setattr(clue_learning, "_select", select)
    monkeypatch.setattr(clue_learning, "_background", lambda *args: '{"accepted":[1]}')
    with turn(tmp_path, principal.OWNER, "long"):
        padding = "다른 문단입니다. " * 8000
        clue_reading.collect("document", {"path": "책.pdf"},
                             {"items": [{"text": padding}] * 2 + [{"text": proof}] + [{"text": padding}]})
        for i in range(18):
            clue_reading.collect("full", {"url": f"https://example.org/{i}"}, "다른 주제의 도서 목록입니다. " * 3)
        rows = clue_learning.learn_from_reading(dict(content=answer), "", [])
        assert 2 <= len(requests) <= MAX_CALLS
        assert rows and len(rows) == 2
        graph = clue_experience.store()
        assert graph.call(dict(op="read", id=rows[1]["id"]))["status"] == "unavailable"
        result = graph.call(dict(op="expand", id=rows[1]["id"]), reader="owner")
        assert result["items"][0]["id"] == rows[0]["id"]
        with graph.transaction() as db:
            ids = list(db.execute("SELECT episode_id,answer_hash FROM reading_episode"))
            assert len(ids) == 2 and all(tuple(row) == (123, digest(answer.encode())) for row in ids)
        assert proof.encode() not in graph.path.read_bytes()
        assert not getattr(execution_turn.current(), "clue_passages", None)


def test_table_and_headings_get_separate_evidence():
    titles = ["산사태 위험지도", "국립공원 실시간 날씨", "지질공원 정보"]
    answer = "# 산행 계획\n" + "\n".join(f"| [{t}](url) | 자료 |" for t in titles)
    passages = [clue_reading.passage_for(str(i), "산행 계획에 필요한 일반적인 자료를 모은 도서 목록입니다.",
                                         "full", False) for i in range(16)]
    extra = "둘러보기. " * 1800
    passages.append(clue_reading.passage_for("catalog", extra.join(titles) + extra, "full", False))
    [(windows, section)] = reading_batches(passages, answer)
    assert len(windows) <= MAX_SOURCES and section == answer
    assert all(any(t in w.text for w in windows) for t in titles)


def test_dedup_and_remap_local_premises():
    a = dict(source="A", text="첫 사례", scope="과거")
    b = dict(source="B", text="두 번째", scope="현재")
    entry = dict(title="변화")
    facts, judgments = merge_batches([([a], []), ([b, a], [(entry, [0, 1])]),
                                      ([a, b], [(entry, [0, 1])])])
    assert facts == [a, b]
    assert judgments == [(entry, [1, 0])]


def test_cancel_between_sections_drops_pending_learning(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_utils, "in_test_process", lambda: False)
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    calls = []

    def stop(binding, passages, answer):
        calls.append(answer)
        binding.cancel_check = lambda: True
        return json.dumps({"facts": [dict(source=1, title="기록", text="서로 다른 자료",
            scope="조사", quote=passages[0].text[:14], cues=["대조"])], "judgments": []})

    monkeypatch.setattr(clue_learning, "_select", stop)
    with turn(tmp_path, principal.OWNER, "cancel"):
        clue_reading.collect("full", {"url": "https://example.org"}, "우리의 원본 자료에 나타난 두 가지 관측은 서로 달랐다.")
        assert not clue_learning.learn_from_reading(dict(content="이전 연구와 비교합니다. " * 800), "", [])
        assert len(calls) == 1 and not clue_experience.store().path.exists()


def test_research_prioritizes_relevant_reads_without_losing_source_diversity():
    from clue_sections import research_rows
    late = dict(source_id="A", quote="마지막으로 읽은 연락처")
    first = dict(source_id="A", quote="제조업체 일본 거래처")
    second = dict(source_id="B", quote="해외 조사 가격")
    rows = research_rows([late, first, second], "제조업체 일본 거래처 조사", 2)
    assert rows == [first, second, late]


def test_redacted_table_and_research_document_diversity():
    passages = [clue_reading.passage_for(str(i), "조사 가격 산정 목록에 대한 설명을 포함하는 긴 안내서입니다.",
                                        "full", False, source_group="same") for i in range(20)]
    passages.append(clue_reading.passage_for("last", "별도 문서는 필수 구비서류를 신청서와 함께 제출하라고 명시합니다.",
                                               "full", False, source_group="other"))
    [(windows, _)] = reading_batches(passages, "조사 가격 산정 목록에 대한 설명을 찾아봅니다.")
    assert windows[1].source == "last"
    answer = clue_reading.redact("| [필수 구비서류](https://example.org) | 근거 |")
    [(windows, _)] = reading_batches(passages, answer)
    assert any(w.source == "last" for w in windows)


def test_foreign_release_notes_survive_similar_local_articles():
    answer = "위젯을 사용하는 조건과 갱신 시점을 확인했다. Orbis 26.4를 쓰는 Plus·Ultra에서 앱을 갱신하면 된다."
    docs = [clue_reading.Passage(str(i), "위젯을 사용하는 조건과 갱신 시점을 확인했다. 비슷한 기사다.",
                                "full", False) for i in range(20)]
    docs.append(clue_reading.Passage("release", "Widgets require Orbis 26.4 on Plus or Ultra.", "full", False))
    windows, _ = next(reading_batches(docs, answer))
    assert len(windows) == MAX_SOURCES and docs[-1] in windows
