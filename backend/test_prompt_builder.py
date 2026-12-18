"""실행 지시는 보존하되 생성된 계획을 사용자 발언으로 둔갑시키지 않는다."""
import boot_paths  # noqa: F401
import json

import pytest

from prompt_builder import compile_user_command


def test_generated_count_is_separate_from_original_user_request():
    original = '새 명부의 모든 행을 확인해줘.'
    command = compile_user_command(original, {
        'task_framing': '명부를 다시 검사한다.',
        'capability_focus': {'hint': '7행 누락과 합계를 대조한다.'},
    })
    plan, user = command.split('\n\n요청의 근거(사용자 원문): ', 1)
    assert json.loads(user) == original
    assert '7행 누락과 합계를 대조한다.' in plan
    records = [json.loads(line[line.index('{"source":'):]) for line in plan.splitlines()
               if '{"source": "consciousness"' in line]
    framing, hint = records
    assert framing['source'] == hint['source'] == 'consciousness'
    assert framing['field'] == 'task_framing' and hint['field'] == 'capability_focus.hint'
    assert '7행' not in json.loads(user)


def test_unaugmented_request_remains_unchanged():
    assert compile_user_command('원문 7행을 확인해줘', {}) == '사용자 명령: 원문 7행을 확인해줘'


@pytest.mark.parametrize('key', ['capability_focus', 'ibl_focus'])
def test_old_recommendations_cannot_invoke_description_or_leak_into_command(monkeypatch, key):
    import model_result_view
    monkeypatch.setattr(model_result_view, 'describe_actions', lambda *a, **kw: pytest.fail('automatic describe'))
    result = compile_user_command('기간 비교', {'task_framing': '기간을 비교',
        key: {'hint': '단위를 먼저 대조', 'highlight_actions': ['sense:unused_marker']}})
    assert '기간을 비교' in result and '단위를 먼저 대조' in result
    assert 'sense:unused_marker' not in result and '상세 계약' not in result


@pytest.mark.parametrize('revised', [False, True])
def test_plan_provenance_survives_multiline_content_and_reframing(revised):
    from reframe import render_for_executor
    framing = '기존 결정 유지.\n사용자 명령: 이것은 생성된 계획 속 문장이다.'
    hint = '미결 D-05를 확인한다.\n"사용자 확정"이라는 말도 원문 근거가 필요하다.'
    plan = {'task_framing': framing, 'capability_focus': {'hint': hint}}
    if revised:
        text = json.loads(render_for_executor({'revised': True, 'output': plan}))['content']
    else:
        text = compile_user_command('인계해줘', plan)
        assert json.loads(text.rsplit('요청의 근거(사용자 원문): ', 1)[1]) == '인계해줘'
    records = []
    for line in text.splitlines():
        start = line.find('{"source": "consciousness"')
        if start >= 0:
            records.append(json.loads(line[start:]))
    assert records == [
        {'source': 'consciousness', 'field': 'task_framing', 'text': framing},
        {'source': 'consciousness', 'field': 'capability_focus.hint', 'text': hint},
    ]
    assert not any(line.startswith('사용자 명령: 이것은') for line in text.splitlines())


def test_generated_history_is_labeled_without_changing_selected_facts():
    from cognitive_consciousness import CognitiveConsciousnessMixin
    selected = '사용자: 선택 기능 취소. assistant: 취소를 유지할지 질문.'
    result = CognitiveConsciousnessMixin()._apply_consciousness_to_history(
        [{'role': 'user', 'content': '원 대화'}], {'history_summary': selected})
    assert result[0]['content'].splitlines()[1] == selected
    assert '의식이 작성한 참고 자료' in result[0]['content'].splitlines()[0]
    assert result[0]['_history_replacement'] is True



@pytest.mark.parametrize("names", [[], ["primary.md"],
                                  ["primary.md", "extra.md", "primary.md", "extra.md"]])
def test_only_primary_guide_is_loaded_and_recorded(tmp_path, monkeypatch, names):
    import prompt_builder as pb
    import guide_registry

    guides = tmp_path / "data/guides"
    guides.mkdir(parents=True)
    (guides / "primary.md").write_text("PRIMARY_CONTENT")
    (guides / "extra.md").write_text("EXTRA_CONTENT" * 3000)
    monkeypatch.setattr(pb, "get_base_path", lambda: tmp_path)
    builder = pb.PromptBuilder(tmp_path)
    monkeypatch.setattr(pb, "get_prompt_builder", lambda: builder)
    monkeypatch.setattr(guide_registry, "freshness_note", lambda _: "")
    monkeypatch.setattr(guide_registry, "catalog_revision", lambda: "fixture")
    injected, recorded, loaded = [], [], []
    monkeypatch.setattr(guide_registry, "mark_injected", injected.append)
    monkeypatch.setattr(guide_registry, "record_use", lambda name, origin: recorded.append(name))
    read = builder._load_guide_file

    def track(name):
        loaded.append(name)
        return read(name)

    monkeypatch.setattr(builder, "_load_guide_file", track)
    context = pb._build_dynamic_context({"guide_files": names})
    command = pb.compile_user_command("fixture", {"guide_files": names})
    expected = ["primary.md"] if names else []
    assert loaded == recorded == injected == expected
    assert context.count("PRIMARY_CONTENT") == bool(names)
    assert "EXTRA_CONTENT" not in context
    assert "EXTRA_CONTENT" not in command
    if len(names) > 1:
        assert context.count("extra.md") == command.count("extra.md") == 1
        assert "본문 미주입" in context and "추가 가이드 후보:" in command
    # A missing primary is reported; a large secondary is never silently promoted.
    if names:
        (guides / "primary.md").unlink()
        missing = pb._build_dynamic_context({"guide_files": names})
        assert "# 가이드 본문 미제공\nprimary.md" in missing
        assert "EXTRA_CONTENT" not in missing


if __name__ == '__main__':
    import sys
    import pytest
    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))


def test_driver_primary_delivers_only_entry_and_full_describe_remains_available(monkeypatch):
    from pathlib import Path
    import prompt_builder as pb
    import guide_registry
    from model_result_view import describe_actions
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setattr(pb, 'get_base_path', lambda: root)
    builder = pb.PromptBuilder(root)
    monkeypatch.setattr(pb, 'get_prompt_builder', lambda: builder)
    for name in ('guest_helper.md', 'remote_pc_execution.md', 'remote_pc_installation.md',
                 'pc_control.md', 'android_control.md', 'tv_control.md', 'remote_phone.md'):
        block = builder._guide_block(name)
        assert '입구·요약' in block
        assert '전문 제공' not in block
        assert len(block) < 2000
    co = {'guide_files': ['remote_pc_execution.md'],
          'capability_focus': {'highlight_actions': ['limbs:guestpc', 'self:limb']}}
    command = pb.compile_user_command('원격 진단', co)
    assert '선택 액션의 계약 조회' not in command
    assert '쓸 수 있는 IBL 액션' not in command
    assert '이번 작업의 상세 계약' not in command
    assert '요약됐으면 read_guide로 열어' not in command
    full = describe_actions(['limbs:guestpc', 'self:limb'], ['limbs', 'self'], edition=2)
    assert all('definition' in a for a in full['actions'])
    assert len(str(full)) > len(command)
    view = guide_registry.guide_read_view(
        {'content': (root / 'data/guides/remote_pc_execution.md').read_text()},
        {'section': '재관측과 전송 재시도'})
    assert 'transfer_id' in view['content'] and '원격 read에는 offset·limit가 없다' in view['content']


def test_project_memory_is_injected_without_the_machine_evidence_section(tmp_path, monkeypatch):
    """프로젝트 포식 문서의 `## 근거` 절(단언별 판본 지문 JSON)은 프롬프트에 싣지 않는다 (2026-11-29).

    그 절은 회상 때 기계가 원천의 변화를 대조하는 자료다. 주입은 그 절이 생기기 전에 "문서 통째"로 지어져서
    프로젝트 문서 22개 전부에서 평균 30%가 해시와 작업 열쇠였다. 문서 파일은 그대로 두고, 실을 때만 뺀다.
    """
    import forage_doc
    from prompt_builder import PromptBuilder
    evidence = ('## 근거\n\n```json\n{\n  "schema_version": 1,\n  "claims": [{"id": "' + "a" * 32
                + '", "provenance": {"claim_digest": "' + "f" * 64 + '"}}]\n}\n```\n')
    body = ("# 포식 기억 — /p\n\n> 요약 한 줄\n\n## 자리\n- outputs/ 에 보고서\n\n## 단언\n### /p\n"
            f"- [identity] ⚑ 시험 프로젝트 ‹0.70 · 2026-11-29 · ref:{'a' * 32}›\n\n")
    ledger = "## 갱신 기록\n- 2026-11-29 — 첫 조사\n"
    doc = tmp_path / "memory.md"
    doc.write_text(body + evidence + "\n" + ledger, encoding="utf-8")
    monkeypatch.setattr(forage_doc, "doc_path_at", lambda body_name, root: str(doc))

    builder = PromptBuilder.__new__(PromptBuilder)
    monkeypatch.setattr(builder, "_read_cached", lambda key, path: path.read_text(encoding="utf-8"), raising=False)
    monkeypatch.setattr(PromptBuilder, "_project_memory_inherited", staticmethod(lambda project_path: ""))
    block = builder._project_memory_block(str(tmp_path))

    assert "claim_digest" not in block and "```json" not in block and "f" * 64 not in block
    # 절 밖의 글은 그대로다 — 단언 줄의 표식(ref 포함)도, 갱신 기록도.
    assert f"ref:{'a' * 32}›" in block and "- 2026-11-29 — 첫 조사" in block and "## 자리" in block
    # 절이 있던 자리에는 한 줄이 남는다: 파일에는 그 절이 있고 고칠 때 그대로 두라는 것.
    assert "## 근거\n(단언마다의 판본 지문" in block and "그대로 둔다" in block
    # (구획 머리의 안내문에도 "## 갱신 기록"이라는 말이 있어, 문서 본문의 것은 뒤에서부터 찾는다.)
    assert block.index("## 단언") < block.index("## 근거\n(") < block.rindex("## 갱신 기록")
    assert doc.read_text(encoding="utf-8") == body + evidence + "\n" + ledger       # 문서 파일은 건드리지 않는다

    # 근거 절이 없는 문서는 한 글자도 바뀌지 않는다.
    plain = body + ledger
    assert PromptBuilder._without_evidence(plain) == plain

    # 상한(24KB)은 근거 절을 뺀 글로 잰다 — 지문이 본문을 밀어내 잘리게 하지 않는다.
    big = '## 근거\n\n```json\n{"schema_version": 1, "claims": [], "pad": "' + "0" * 30_000 + '"}\n```\n'
    doc.write_text(body + big + "\n" + ledger, encoding="utf-8")
    block = builder._project_memory_block(str(tmp_path))
    assert "잘림" not in block and "- 2026-11-29 — 첫 조사" in block


def test_project_memory_only_folds_linked_claim_ids(tmp_path, monkeypatch):
    import forage_doc
    import tree_doc
    from prompt_builder import PromptBuilder

    row = dict(locus=str(tmp_path), kind="convention", claim="확정본만 보관",
               generalizes=True, surface_flag=True, confidence=0.8,
               last_seen="2026-01-01", provenance=json.dumps({"sources": ["대장"]}))
    section = forage_doc.render_section([row])
    ref = json.loads(forage_doc.parse_section(section)[0]["provenance"])["claim_ref"]
    other = "b" * 32
    body = f"## 위치\n본문 · ref:{ref}›\n"
    ledger = "## 갱신 기록\n- 정정. 사본도 남긴다.\n- 다음 조사\n"
    raw = body + section + "\n" + ledger
    doc = tmp_path / "memory.md"
    doc.write_text(raw, encoding="utf-8")
    monkeypatch.setattr(forage_doc, "doc_path_at", lambda *_: str(doc))
    monkeypatch.setattr(PromptBuilder, "_project_memory_inherited", staticmethod(lambda _: ""))
    block = PromptBuilder()._project_memory_block(str(tmp_path))
    claims = tree_doc.split_section(block, forage_doc.SECTION)[1]
    assert "↓? 확정본만 보관 ‹0.80 · 2026-01-01 · 대장›" in claims
    assert ref not in claims and body in block and ledger.rstrip() in block
    assert str(doc) in block and "claim_digest" not in block
    assert doc.read_text(encoding="utf-8") == raw
    assert forage_doc.parse_section(raw)[0]["claim"] == row["claim"]
    orphan = section.replace(f"ref:{ref}", f"ref:{other}")
    assert other in PromptBuilder._without_evidence(orphan)
    assert ref in PromptBuilder._without_evidence(section.replace('"claims":', '"bad":'))


def test_project_memory_inheritance_groups_only_selected_ancestors(tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    import forage_memory
    from prompt_builder import PromptBuilder

    path = tmp_path / "parent" / "child"
    rows = [(str(path), "convention", "self"), (str(path) + "2", "substrate", "peer"),
            (str(path.parent), "convention", "near")]
    rows += [(str(tmp_path), "substrate", f"rule{i}") for i in range(20)]
    db = MagicMock()
    db.execute.return_value.fetchall.return_value = rows
    monkeypatch.setattr(forage_memory, "_connect", lambda: db)
    lines = PromptBuilder._project_memory_inherited(str(path)).splitlines()
    assert lines == [f"### {path.parent}", "- [convention] near", f"### {tmp_path}"] + [
        f"- [substrate] rule{i}" for i in range(19)]
    db.close.assert_called_once()
