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
    from types import SimpleNamespace
    graph.semantic = SimpleNamespace(lookup=lambda *args: ([(latest["id"], "a", latest["revision"])], "ok"))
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


def test_match_uses_one_revision_and_paging_accepts_own_cursor(graph):
    old = graph.learn("doc", dict(title="변환기", text="구판 오류", scope="구판", source="report"),
                      verified=EVIDENCE, origin=A)
    last = old
    for i in range(5):
        last = save(graph, f"m{i}", dict(kind="claim", text="신판 성공" + "가" * 740, source="report"), last)
    found = graph.call(dict(op="search", query="구판"))["items"][0]
    assert found["match"]["text"] == "구판 오류" and found["match"]["event_key"] == old["event_key"]
    query = dict(op="read", id=old["id"], event_key=old["event_key"])
    cursor = graph.call(query)["next"]
    assert len(cursor) > 160
    assert graph.call(dict(query, cursor=cursor))["status"] == "ok"
    assert graph.call(dict(query, cursor=cursor.rsplit(".", 1)[0] + "." + "9"*19))["status"] == "stale_cursor"
    assert graph.call(dict(query, cursor=cursor, event_key="m2"))["status"] == "stale_cursor"


def test_search_groups_direct_premises_without_mixing_edges(graph):
    sources = [save(graph, f"paper{i}", note(f"근거{i}")) for i in range(7)]
    summary = save(graph, "judgment", dict(title="비교 결론", basis="synthesis", text="대조",
                                          scope="여러 사례", premises=list(map(ref, sources)), reason="공통점"))
    result = graph.call(dict(op="search", query="비교 결론"))
    first = result["items"][0]
    assert first["id"] == summary["id"] and len(first["evidence"]) == 2
    assert not result["complete"] and result["truncated"]
    assert {e["event_key"] for e in first["evidence"]} == {
        r["match"]["event_key"] for r in result["items"][1:]}
    direct = graph.call(dict(op="expand", id=summary["id"], event_key="judgment"))
    assert len({tuple(r["edges"][0]["path"]) for r in direct["items"]}) == 6
    assert direct["truncated"]
    back = graph.call(dict(op="expand", id=sources[0]["id"], event_key="paper0"))
    assert back["items"][0]["edges"][0]["direction"] == "in"


def test_large_response_preserves_status_and_conflict(graph):
    for i in range(5):
        row = save(graph, f"root{i}", dict(title="공통", text="복" * 760, source="report"))
        row = save(graph, f"fail{i}", dict(observation(), text="너비" * 380), row)
        save(graph, f"pass{i}", dict(observation(outcome="pass"), text="높이" * 380), row)
    answer = graph.call(dict(op="search", query="공통"))
    assert answer["truncated"] and not answer["complete"]
    assert answer["items"] and all(r["state"] == "conflict" for r in answer["items"])
    assert len(json.dumps(answer, ensure_ascii=False)) <= 6000


def test_two_premises_from_one_node_keep_both_keys_without_duplicate_cards(graph):
    first = save(graph, "report1", note())
    second = save(graph, "report2", observation(), first)
    premises = [dict(ref(second), event_key=first["event_key"]), ref(second)]
    saved = save(graph, "verdict", dict(title="시험 결론", basis="synthesis", text="조건부",
                                       scope="검수", premises=premises, reason="전언과 재현 결과 비교"))
    items = graph.call(dict(op="search", query="시험 결론"))["items"]
    assert [r["id"] for r in items] == [saved["id"], first["id"]]
    assert {e["event_key"] for e in items[0]["evidence"]} == {"report1", "report2"}


def test_long_context_needs_more_than_two_short_background_words(graph):
    for i, text in enumerate(("사용 조건", "실패 조건", "경험 제품", "제품 사용")):
        save(graph, f"noise-{i}", dict(title="개발 도구", source="report", text=text))
    query = "프라이팬 구매 제품 추천 코팅 인덕션 가스레인지 크기 예산 사용 경험 실패 조건"
    assert not graph.call(dict(op="search", query=query))["items"]
    useful = save(graph, "useful", dict(title="프라이팬", source="report", text="열원 선택"))
    exact = save(graph, "exact", dict(title=query, source="report", text="별도 조건"))
    found = graph.call(dict(op="search", query=query))["items"]
    assert [item["id"] for item in found] == [exact["id"], useful["id"]]
    assert graph.call(dict(op="search", query="사용 조건"))["items"]


def test_single_syllable_words_alone_do_not_admit_a_candidate(graph):
    save(graph, "order", dict(title="중복 실행 방지", source="report", text="완료 번호가 없을 때 기존 내역부터 본다."))
    wanted = save(graph, "law", dict(title="일본 판매 법규", source="copy", text="화장품은 품목별 규정을 확인한다."))
    found = graph.call(dict(op="search", query="일본에 화장품을 팔 때 주의할 점"))["items"]
    assert [item["id"] for item in found] == [wanted["id"]]
    assert not graph.call(dict(op="search", query="물건을 살 때"))["items"]
    # 한 글자뿐인 질의는 막지 않는다.
    assert graph.call(dict(op="search", query="때"))["items"]


def test_judgment_matched_only_by_background_words_is_not_the_subject(graph):
    class Semantic:
        calls = 0

        def lookup(self, *_):
            self.calls += 1
            return (), "ok"

    graph.semantic = Semantic()
    sources = [save(graph, f"case{i}", note(f"민원 사례{i}")) for i in range(2)]
    weak = save(graph, "guess", dict(title="민원 분담 가능성", basis="hypothesis", scope="공공 서비스",
                                    text="AI 화면을 직접 다루기보다 넘기는 편이 나을 수 있다고 부를 만하다.",
                                    premises=list(map(ref, sources)), check="같은 민원을 두 경로로 처리해 비교"))
    query = "국산 AI 모델을 API로 부를 수 있나"
    answer = graph.call(dict(op="search", query=query), automatic=True)
    assert graph.semantic.calls == 1 and answer["semantic_status"] == "ok"
    assert [item["id"] for item in answer["items"]] == [weak["id"]]
    assert "evidence" not in answer["items"][0]
    # 제목이 가리키는 주제를 물으면 전제를 묶어 바로 돌려준다.
    answer = graph.call(dict(op="search", query="민원 분담 가능성을 따져 보자"), automatic=True)
    assert graph.semantic.calls == 1 and answer["semantic_status"] == "off"
    assert len(answer["items"][0]["evidence"]) == 2 and len(answer["items"]) == 3


def test_rare_topic_pair_outweighs_common_task_words_in_a_long_query(graph):
    # 일을 설명하는 흔한 말(공개·연구·자료)은 여러 낱장에 있고, 주제어(정점·덮개)는 한 낱장에만 있다.
    for i in range(36):
        save(graph, f"filler-{i}", dict(title=f"기록 {i}", source="report",
                                        text=("공개 자료", "연구 자료", "공개 연구")[i % 3]))
    common = save(graph, "common", dict(title="모델 배포", source="report", text="공개 연구 자료"))
    topic = save(graph, "topic", dict(title="손실 문제", source="report", text="정점 덮개"))
    query = "독립적인 연구자 새로운 지식 연구 주제 발굴 공개 자료 예비 계산 정점 덮개"
    ids = [item["id"] for item in graph.call(dict(op="search", query=query))["items"]]
    assert ids[0] == topic["id"] and common["id"] in ids
    # 낱장이 몇 장뿐인 원장에서는 드문 정도를 가를 수 없으므로 두 낱말만으로는 올리지 않는다.
    small = ClueStore(graph.path.with_name("small.sqlite3"))
    save(small, "a", dict(title="손실 문제", source="report", text="정점 덮개"))
    save(small, "b", dict(title="다른 문제", source="report", text="정점 덮개"))
    assert not small.call(dict(op="search", query=query))["items"]


def test_one_matched_word_supports_one_query_word(graph):
    save(graph, "only", dict(title="기록", source="report", text="연구"))
    # '연구' 하나가 맞았다고 '연구자'까지 맞은 것으로 세어 두 낱말의 근거로 삼지 않는다.
    assert not graph.call(dict(op="search", query="연구 연구자 발굴 예비"))["items"]
    assert graph.call(dict(op="search", query="연구"))["items"]
