"""Final result collection is independent of how a file was created."""
import json
import pytest
import boot_paths  # noqa: F401
from final_evaluator import prepare, snapshot_error, invoke
from supervisor_content import discover, result_paths
from test_conscious_supervisor import supervisor  # noqa: F401


@pytest.mark.parametrize('producer', ['shell', 'Write', 'apply_patch', 'unknown', None])
def test_final_report_reaches_model_without_producer_receipt(supervisor, tmp_path, monkeypatch, producer):
    report, source = tmp_path / '최종 보고서.md', tmp_path / 'source.json'
    source.write_text('검수에서 다시 조사하지 않는 원문' * 100000)
    body = '# 결과\r\n조건부 결론🙂\r\n[근거](source.json)\n한계: 일반화 미확인'
    report.write_bytes(body.encode())
    calls = ([{'name': producer, 'input': {'path': str(report)},
               'result': json.dumps({'report': str(report), 'characters': len(body)})}]
             if producer else [])
    supervisor.store.put_response(f'[보고서](<{report}>)')
    monkeypatch.setattr(supervisor.store, 'tool_index', lambda *a, **k: pytest.fail('execution trail read'))
    monkeypatch.setattr('research_context.citation_review', lambda *a, **k: pytest.fail('citation audit'))
    packet = prepare(supervisor, calls)
    assert [a['subject'] for a in packet['attachments']] == [str(report)]
    assert packet['attachments'][0]['text'] == body
    assert source.read_text() not in packet['files']
    assert snapshot_error(supervisor) is None
    seen = []
    def model(prompt, **kwargs):
        seen.append(prompt)
        assert body in prompt and '검수에서 다시 조사하지 않는 원문' not in prompt
        return 'UNKNOWN\n일반화 여부는 최종 결과에 미확인으로 명시되어 있습니다.'
    monkeypatch.setattr('consciousness_agent.system_ai_call', model)
    assert json.loads(invoke(supervisor))['status'] == 'UNKNOWN'
    assert len(seen) == 1
    report.write_text('검수 도중 다른 판본')
    assert snapshot_error(supervisor)


def test_files_without_final_reference_are_not_collected(supervisor, tmp_path):
    path = tmp_path / 'working.md'
    path.write_text('작업 중 임시 파일')
    assert discover(supervisor, '최종 답변은 이 문장입니다.', [
        {'name': 'Write', 'input': {'path': str(path)}, 'result': 'saved'}]) == []


def test_missing_final_report_is_reported_not_reconstructed_from_command(supervisor, tmp_path):
    path = tmp_path / 'missing.md'
    supervisor.store.put_response(f'[보고서]({path})')
    packet = prepare(supervisor, [{'name': 'shell', 'input': {'command': 'cat > report.md'},
                                   'result': '상상한 본문'}])
    assert packet['context']['artifact_errors'][0]['path'] == str(path)
    assert '최종 제출물을 읽지 못했습니다' in packet['files']
    assert '상상한 본문' not in packet['files']


def test_paths_preserve_unicode_spaces_and_project_boundary(supervisor, tmp_path):
    from urllib.parse import quote
    path = tmp_path / '한글 공백.py'
    path.write_text('print("final")')
    outside = tmp_path.parent / 'outside.md'
    outside.write_text('프로젝트 밖')
    response = f'[코드]({quote(str(path))}#L1) [중복](<{path}>) [외부]({outside})'
    found = discover(supervisor, response)
    assert found[0]['path'] == str(path) and 'evidence_id' in found[0]
    # 경계 밖은 본문을 읽지 않되 말없이 빼지도 않는다.
    assert [(a['path'], 'evidence_id' in a) for a in found[1:]] == [(str(outside), False)]
    link = tmp_path / 'escape.md'
    link.symlink_to(outside)
    escaped = discover(supervisor, '[링크](escape.md)')
    assert [a['path'] for a in escaped] == [str(link)] and '밖이라' in escaped[0]['error']
    assert discover(supervisor, '[홈](/index.html) [없음](/none/x.md)') == []


@pytest.fixture
def warehouse(tmp_path, monkeypatch):
    """프로젝트(tmp_path) 바깥에 선 창고."""
    base = tmp_path.parent / (tmp_path.name + '-body')
    monkeypatch.setattr('warehouse_paths.get_base_path', lambda: base)
    folder = base / '공유창고' / '4'
    folder.mkdir(parents=True)
    return folder


@pytest.mark.parametrize('mention', ['[보고서 열기](<{}>)', '[보고서 열기]({})', '`{}`'])
def test_warehouse_report_reaches_evaluator(supervisor, warehouse, monkeypatch, mention):
    """ep8018: 공유창고에만 놓은 보고서가 프로젝트 밖이라 말없이 빠져 제출물 0자로 달성이 났다."""
    report = warehouse / '비즈니스모델_찾기.html'
    report.write_text('<h1>빈 원룸 운영 대행</h1>')
    supervisor.store.put_response(mention.format(report))
    packet = prepare(supervisor)
    assert packet['context']['artifact_errors'] == []
    seen = []
    monkeypatch.setattr('consciousness_agent.system_ai_call', lambda prompt, **k: seen.append(prompt) or 'ACHIEVED')
    assert snapshot_error(supervisor) is None
    invoke(supervisor)
    assert '빈 원룸 운영 대행' in seen[0]
    report.write_text('다른 판본')
    assert snapshot_error(supervisor)


def test_warehouse_link_out_of_the_warehouse_is_not_read(supervisor, warehouse):
    secret = warehouse.parent.parent / 'secret.md'
    secret.write_text('창고 밖')
    (warehouse / 'escape.md').symlink_to(secret)
    found = discover(supervisor, f"[a]({warehouse / 'escape.md'}) [b]({warehouse}/../../secret.md)")
    assert len(found) == 2 and all('evidence_id' not in a and '밖이라' in a['error'] for a in found)


def test_other_principals_cannot_read_owner_warehouse(supervisor, warehouse):
    import principal
    report = warehouse / 'private.md'
    report.write_text('주인 자료')
    for who in (principal.member('7'), principal.body('7'), principal.ANONYMOUS):
        with principal.narrow(who, 'test'):
            assert discover(supervisor, f'[x]({report}) `{report}`') == []


def test_staged_publication_uses_current_draft(supervisor, tmp_path, monkeypatch):
    from test_supervision_delivery import prepare as stage
    target, artifact, _ = stage(supervisor, tmp_path, monkeypatch)
    supervisor.store.put_response(f'[최종 결과]({target})')
    packet = prepare(supervisor)
    assert 'new reviewed bytes' in packet['files'] and '14 tips' in packet['files']
    assert str(target) not in supervisor._evaluation_snapshot['files']
    assert artifact['staged'] in supervisor._evaluation_snapshot['files']


def test_collection_masks_secrets_but_checks_original_bytes(supervisor, tmp_path):
    secret = 'sk-' + 'Ab3' * 12
    path = tmp_path / 'report.md'
    path.write_text('최종 결과: ' + secret)
    supervisor.store.put_response(f'[결과]({path})')
    packet = prepare(supervisor)
    assert secret not in packet['files'] and '****' in packet['files']
    assert snapshot_error(supervisor) is None


def test_output_receipts_remain_available_to_visual_consumer(supervisor, tmp_path):
    from providers.codex import CodexProvider
    path = tmp_path / 'image.svg'
    path.write_text('<svg/>')
    result, error = CodexProvider._tool_result({'type': 'file_change', 'status': 'completed',
                                             'changes': [{'path': str(path), 'kind': 'add'}]})
    assert result_paths(supervisor, {'name': 'apply_patch', 'result': result, 'is_error': error}) == [str(path)]


@pytest.mark.parametrize("restored", [False, True])
def test_large_linked_viewer_keeps_frozen_bytes_and_sends_static_text(supervisor, tmp_path, monkeypatch, restored):
    from final_evaluator import SUBMISSION_CHARS
    from test_evaluation_input import provider
    viewer = tmp_path / "viewer.html"
    body = "<h1>구조 물량</h1><script>" + "좌표," * 500000 + "</script><p>미확정 구간</p>"
    viewer.write_text(body)
    table = tmp_path / "small.csv"
    table.write_bytes(b"floor,value\r\n11,120\r\n")
    supervisor.store.put_response(f"[입체보기]({viewer}) [검산표]({table})")
    packet = prepare(supervisor)
    if restored:
        packet["format_version"] = 4
        packet["files"] = "\n\n".join(f"### {a['subject']}\n{a['text']}" for a in packet["attachments"])
        packet["context"].pop("partial_submissions")
    def model(prompt, **kwargs):
        shown = prompt.prepare_request(provider(request_limits={"chars": SUBMISSION_CHARS + 20000}))
        assert "좌표," not in shown and "구조 물량" in shown and "미확정 구간" in shown
        assert "실행 화면은 검토 범위 밖" in shown and "floor,value\r\n11,120" in shown
        return "ACHIEVED"
    monkeypatch.setattr("consciousness_agent.system_ai_call", model)
    assert json.loads(invoke(supervisor))["status"] == "APPROVED"
    assert packet["context"]["partial_submissions"] and len(packet["files"]) <= SUBMISSION_CHARS
    ref = next(a["source_ref"] for a in packet["attachments"] if a["subject"] == str(viewer))
    assert supervisor.store.read_evidence(ref, 0, None)["text"] == body
    viewer.write_text(body.replace("좌표", "형상"))
    assert snapshot_error(supervisor)


def test_several_large_submissions_share_budget_and_keep_short_files():
    from final_evaluator import SUBMISSION_CHARS, submission_preview
    files = [{"subject": f"{i}.csv", "text": f"열{i}\n" + "123,456\n" * 10000 + f"합계{i}"} for i in range(8)]
    files.append({"subject": "small.txt", "text": "작은 결론"})
    shown, partial = submission_preview(files, [{"title": "전달", "body": "알림"}], [])
    assert partial and len(shown) <= SUBMISSION_CHARS
    assert "작은 결론" in shown and "전달\n알림" in shown and shown.count("발췌 밖") == 8
    assert all(f"열{i}\n" in shown and f"합계{i}" in shown for i in range(8))


def _pdf(path, *pages):
    import fitz
    doc = fitz.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), text)
    path.write_bytes(doc.tobytes())
    doc.close()


@pytest.mark.parametrize('mention', ['[paper](<{}>)', '`{}`'])
def test_pdf_submission_reaches_evaluator_as_text(supervisor, tmp_path, monkeypatch, mention):
    """ep8017: 논문 PDF 두 편이 말없이 빠져 평가자가 실행자의 설명만 보고 달성으로 판정했다."""
    paper = tmp_path / 'paper.pdf'
    _pdf(paper, 'Theorem 1.1 graceful', 'Appendix B threads')
    supervisor.store.put_response(mention.format(paper))
    packet = prepare(supervisor)
    assert packet['context']['artifact_errors'] == []
    seen = []
    monkeypatch.setattr('consciousness_agent.system_ai_call', lambda prompt, **k: seen.append(prompt) or 'ACHIEVED')
    assert snapshot_error(supervisor) is None  # 지문은 뽑은 글자가 아니라 파일 바이트의 것
    invoke(supervisor)
    assert 'Theorem 1.1 graceful' in seen[0] and 'Appendix B threads' in seen[0]
    assert '검토 범위 밖' in seen[0]
    _pdf(paper, 'another edition')
    assert snapshot_error(supervisor)


def test_unreadable_submissions_are_named_not_dropped(supervisor, tmp_path):
    scan, broken, sheet = tmp_path / 'scan.pdf', tmp_path / 'broken.pdf', tmp_path / 'data.xlsx'
    _pdf(scan, '', '')
    broken.write_bytes(b'not a pdf')
    sheet.write_bytes(b'PK')
    folder, image = tmp_path / 'paper.d', tmp_path / 'figure.png'
    folder.mkdir()
    image.write_bytes(b'x')
    supervisor.store.put_response(''.join(f'[f]({p}) ' for p in (scan, broken, sheet, folder, image)))
    packet = prepare(supervisor)
    errors = {e['path']: e['error'] for e in packet['context']['artifact_errors']}
    # 폴더는 제출물 본문이 아니고 그림은 시각 증거의 몫이다.
    assert set(errors) == {str(scan), str(broken), str(sheet)}
    assert '뽑을 글자가 없습니다' in errors[str(scan)]
    assert all('파일은 있으나' in e for e in errors.values())
    assert all(p.name in packet['files'] for p in (scan, broken, sheet))


def test_goal_document_may_be_a_pdf(supervisor, tmp_path):
    from final_evaluator import capture_goal_documents, goal_document_sections
    _pdf(tmp_path / 'design.pdf', 'first experiment only')
    capture_goal_documents(supervisor, {'goal_documents': ['design.pdf']})
    assert 'first experiment only' in goal_document_sections(supervisor)[0]['text']
