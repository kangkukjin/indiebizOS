"""역할과 무관한 지식 축적, 출처 대조와 근거의 국소 정정."""
from concurrent.futures import ThreadPoolExecutor
import json
import unicodedata

import boot_paths  # noqa: F401
import pytest
from clue_store import ClueStore, Origin

OWNER = Origin("owner", "research")
A = Origin("member:a", "talk")
B = Origin("member:b", "talk")
EVIDENCE = {"report", "copy", "f1", "f2", "test", "erratum"}


@pytest.fixture
def graph(tmp_path):
    return ClueStore(tmp_path / "graph.sqlite3")


def save(graph, key, entry, prior=None, origin=A):
    args = dict(key=key, entry=entry, op="capture")
    if prior:
        args.update(op="append", id=prior["id"], expected_revision=prior["revision"])
    return graph.call(args, verified=EVIDENCE, origin=origin)


def ref(row):
    return dict(id=row["id"], event_key=row["event_key"], revision=row["revision"])


def note(title="한글 문서", source="report"):
    return dict(title=title, source=source, text="표 입력을 지원한다고 소개", cues=["서식 보존"])


def observation(scope="v1 세로", outcome="fail", evidence="f1"):
    return dict(kind="observe", scope=scope, observed_at="2026-01-01T02:00:00Z",
                outcome=outcome, evidence=evidence, text="셀 너비 대조", predicate="너비 보존")


def test_one_body_many_discoverers(graph):
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda who: graph.learn("doc", note(), verified=EVIDENCE, origin=who),
                             [A, OWNER, A, B]))
    assert len({r["id"] for r in rows}) == 1
    assert len({r["revision"] for r in rows}) == 1
    row = rows[0]
    assert set(graph.origins(row["id"], row["event_key"])) == {OWNER, A, B}
    answer = graph.call(dict(op="read", id=row["id"]))
    assert len(answer["items"]) == 1
    assert "member:" not in json.dumps(answer)
    assert "owner" not in json.dumps(answer)
    assert graph.call(dict(op="search", query="member"))["items"] == []
    second = graph.learn("doc", note(source="copy"), verified=EVIDENCE, origin=B)
    assert second["id"] == row["id"]
    assert second["revision"] != row["revision"]
    assert len(graph.call(dict(op="read", id=row["id"]))["items"]) == 2


def test_person_is_not_implicitly_the_subject(graph):
    initial = save(graph, "first", note())
    failure = save(graph, "failure", observation(), initial)
    newer = save(graph, "newer", observation("v2", "pass", "f2"), failure, B)
    assert graph.call(dict(op="read", id=initial["id"]))["state"] == "active"
    clash = save(graph, "clash", observation(outcome="pass", evidence="test"), newer, OWNER)
    conflict = graph.call(dict(op="read", id=initial["id"]))
    assert conflict["state"] == "conflict"
    assert {e["key"] for e in conflict["items"] if e["state"] == "conflict"} == {"failure", "clash"}
    assert graph.origins(initial["id"], "failure") == [A]
    assert graph.origins(initial["id"], "clash") == [OWNER]
    correction = dict(kind="revise", target_key="failure", reason="판본 표기 오류", evidence="erratum",
                      replacement=observation("v0"))
    updated = save(graph, "fix", correction, clash, B)
    assert updated["saved"]
    answer = graph.call(dict(op="read", id=updated["id"]))
    assert answer["state"] == "active"
    assert graph.origins(initial["id"], "fix") == [B]
    assert graph.origins(initial["id"], "failure") == [A]


def test_different_people_and_relayed_claim(graph):
    a = Origin(A.creator, "talk", speaker=A.creator, subject=A.creator)
    b = Origin(B.creator, "talk", speaker=B.creator, subject=B.creator)
    relay = Origin(B.creator, "talk", speaker="", subject=A.creator)
    row = save(graph, "start", note())
    row = save(graph, "a", observation(), row, a)
    row = save(graph, "b", observation(outcome="pass"), row, b)
    row = save(graph, "relay", dict(kind="claim", text="전언", source="report"), row, relay)
    assert graph.call(dict(op="read", id=row["id"]))["state"] == "active"
    assert graph.origins(row["id"], "relay") == [relay]
    assert graph.rebuild() == "ok"
    assert graph.call(dict(op="read", id=row["id"]))["state"] == "active"


def test_derived_knowledge_and_reverse_links_follow_the_evidence(graph):
    one = save(graph, "article", note("첫 사례"))
    two = save(graph, "next", note("둘째 사례", "copy"))
    combined = save(graph, "lesson", dict(title="검증법", text="최종 노출 확인", basis="synthesis",
                    scope="대량 등록", premises=[ref(one), ref(two)], reason="두 사례 모두 접수 뒤 실패"), origin=B)
    hypothesis = save(graph, "why", dict(title="부하", text="백로그", basis="hypothesis",
                      scope="등록", premises=[ref(combined)], check="재시도", cues=["분산"]), origin=OWNER)
    assert graph.call(dict(op="expand", id=one["id"]))["items"][0]["id"] == combined["id"]
    link = save(graph, "check", dict(kind="link", rel="check_with", reason="대조", basis_key="next",
                to=combined["id"], to_key="lesson"), two)
    assert link["saved"]
    assert graph.call(dict(op="search", query="분산"))["items"]
    revision = save(graph, "withdraw", dict(kind="revise", target_key="article", reason="오류",
                                            evidence="erratum", withdraw=True), one)
    assert revision["saved"]
    for n in (combined, hypothesis):
        assert graph.call(dict(op="read", id=n["id"]))["state"] == "needs_review"
    assert graph.call(dict(op="search", query="분산"))["items"] == []
    assert graph.call(dict(op="expand", id=two["id"]))["items"] == []
    assert graph.call(dict(op="read", id=two["id"]))["state"] == "active"
    assert graph.rebuild() == "ok"
    assert graph.call(dict(op="search", query="최종"))["items"] == []


def test_idempotence_registration_and_cursors(graph):
    assert graph.call(dict(op="search", query="표"))["status"] == "uninitialized"
    assert not graph.path.exists()
    assert graph.call(dict(op="capture", key="a", entry=note()))["status"] == "unavailable"
    assert save(graph, "forged", dict(note(), creator="owner"))["status"] == "invalid"
    assert save(graph, "bad", note(source="fake"))["status"] == "unverified"
    row = save(graph, "a", note())
    assert save(graph, "a", note("다른 대상"))["status"] == "key_conflict"
    event = dict(kind="claim", source="report", text="긴" * 790)
    latest = save(graph, "b", event, row)
    assert save(graph, "b", event, row)["revision"] == latest["revision"]
    assert save(graph, "c", event, row)["status"] == "revision_conflict"
    for k in range(3):
        latest = save(graph, "e" + str(k), event, latest)
    answer = graph.call(dict(op="read", id=row["id"]))
    assert answer["next"]
    latest = save(graph, "more", event, latest)
    assert graph.call(dict(op="read", id=row["id"], cursor=answer["next"]))["status"] == "stale_cursor"
    assert graph.call(dict(op="receipt", operation="append", key="more", id=row["id"]))["status"] == "found"
    query = dict(op="search", query=unicodedata.normalize("NFD", "서식 보존"), mode="hybrid")
    found = graph.call(query)
    assert found["items"][0]["id"] == latest["id"] and not found["complete"]
    graph.semantic = lambda q, corpus: list(corpus)
    match = graph.call(dict(query, query="격자"))
    assert match["complete"] and match["items"][0]["semantic_rank"] == 1


def test_long_query_skips_unindexed_terms_and_prefers_topic(graph):
    save(graph, "other", dict(title="주변 내용", source="report", text="위키 검색 사례"))
    best = save(graph, "wiki", dict(title="위키 검색", source="copy", text="호출 누락", cues=["사례 분석"]))
    query = " ".join([f"unknown{i}" for i in range(14)] + ["위키", "검색", "사례"])
    answer = graph.call(dict(op="search", query=query))
    assert answer["items"][0]["id"] == best["id"]
    assert not answer["omitted_terms"] and answer["complete"]


def test_context_demands_more_than_a_single_common_word(graph):
    save(graph, "voice", dict(title="음성 예매", source="report", text="자체 방식으로 표를 예매했다."))
    save(graph, "guide", dict(title="업무 가이드", source="copy", text="사용 가이드를 공개했다."))
    for query in ("선베드 자체 렌더러 코딩 영상", "유튜브 모델링 이미지 가이드 자막"):
        assert not graph.call(dict(op="search", query=query))["items"]
    assert graph.call(dict(op="search", query="자체"))["items"]
    hit = save(graph, "draw", dict(title="공간 표시", source="test", text="3D 영상을 만든다.", cues=["3D", "영상"]))
    query = "image_to_3d 선베드 자체 렌더러 코딩 영상"
    assert [item["id"] for item in graph.call(dict(op="search", query=query))["items"]] == [hit["id"]]
