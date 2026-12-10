"""회원 완료 판정은 저장한 파일 유무와 한도 중단을 구별한다."""
import boot_paths  # noqa: F401
from types import SimpleNamespace

import pytest
import member_runtime
import member_session
import member_bridge
from providers import base


@pytest.mark.parametrize('delivered', [False, True])
def test_limit_is_not_user_cancel_or_success_even_after_partial_delivery(tmp_path, monkeypatch, delivered):
    monkeypatch.setattr(member_session, '_base', lambda: tmp_path)
    monkeypatch.setattr(member_bridge, 'connected', lambda device: False)
    reason = '설정된 전체 작업 토큰 한도에 도달했습니다'
    monkeypatch.setattr(base, 'turn_limit_reason', lambda: {'code': 'token_limit', 'reason': reason})
    def stream(*args, **kwargs):
        if delivered:
            member_runtime.current()['delivered_files'] = [{'path': 'partial.txt', 'saved': True}]
        yield {'type': '_turn_meta', 'turn_tokens': 64001}
        yield {'type': 'final', 'content': '사용자가 작업을 중단했습니다.'}
    def init(session):
        session.runner = SimpleNamespace(config={}, cognitive_stream=stream)
    monkeypatch.setattr(member_session.MemberSession, '_ensure_runner', init)
    result = member_session.MemberSessionManager(tmp_path).turn('member', 'device', 4, 'name', '대사 보고서')
    assert result['success'] is False
    assert result['error'] == reason
    assert result['response'] == reason
    assert len(result['files']) == int(delivered)
    assert result['tokens'] == 64001


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))


def test_default_budget_is_unlimited_and_usage_survives_failed_turn(tmp_path, monkeypatch):
    import json
    import time
    import member_activity
    monkeypatch.setattr(member_session, '_base', lambda: tmp_path)
    monkeypatch.setattr(member_bridge, 'connected', lambda device: False)
    manager = member_session.MemberSessionManager(tmp_path)
    assert all(manager.policy[k] is None for k in ('hard_token_limit', 'deadline_s', 'max_model_calls', 'max_jobs_per_turn', 'daily_turns', 'global_daily_turns'))
    day = time.strftime('%Y-%m-%d')
    (tmp_path / 'data').mkdir(exist_ok=True)
    (tmp_path / 'data/member_usage.json').write_text(json.dumps({'member': {day: {'turns': 500, 'tokens': 12}}}))
    def stream(*args, **kwargs):
        assert member_runtime.current()['deadline'] == float('inf')
        base.ProviderMetrics().record_usage(1, {'input_tokens': 70000, 'output_tokens': 14000})
        assert base.turn_limit_reason() is None
        raise RuntimeError('model disconnected')
        yield
    monkeypatch.setattr(member_session.MemberSession, '_ensure_runner', lambda session: setattr(session, 'runner', SimpleNamespace(config={}, cognitive_stream=stream)))
    result = manager.turn('member', 'device', 4, 'name', '월별 매출 비교')
    assert not result['success']
    assert manager._usage()['member'][day] == {'turns': 501, 'tokens': 84012}
    task = member_activity.recent(tmp_path, 'member')[0]
    assert task['status'] == 'failed' and task['tokens'] == 84000
    assert task['request'] == '월별 매출 비교'
    manager.policy['daily_turns'] = 1
    assert manager.turn('member', 'device', 4, 'name', '다음 작업')['error_type'] == 'limit'


@pytest.mark.parametrize('content', ['Mac12 standalone acceptance', '', '첫째 줄\n둘째 줄'])
def test_declarative_file_read_accepts_plain_text_result(tmp_path, monkeypatch, content):
    import base64
    import member_profile
    monkeypatch.setattr(member_session, '_base', lambda: tmp_path)
    monkeypatch.setattr(member_bridge, 'connected', lambda device: True)
    monkeypatch.setattr(member_profile, '_package_open', lambda *args, **kwargs: True)
    monkeypatch.setattr(member_session.MemberSession, '_ensure_runner',
                        lambda self: pytest.fail('선언형 앱에서 모델을 초기화하면 안 됩니다'))
    sent = []
    def exchange(command, **kwargs):
        sent.append(command)
        if command['op'] == 'memory_recall':
            return {'success': True, 'history': [], 'workspace': '/member/workspace'}
        if command['op'] == 'memory_save':
            return {'success': True, 'saved': True}
        assert command['op'] == 'read' and command['path'] == 'proof.txt'
        return {'success': True, 'content': base64.b64encode(content.encode()).decode()}
    monkeypatch.setattr(member_bridge, 'request', exchange)
    result = member_session.MemberSessionManager(tmp_path).turn(
        'member', 'device', 4, 'name', '파일 읽기', local_task_id='local-task',
        code='#!ibl edition=2\n[self:read]{path:"proof.txt"}',
    )
    assert result['success'], result
    assert result['app_result']['value']['text'] == content
    assert result['memory_saved']
    assert any(command['op'] == 'read' for command in sent)


def test_member_turn_hands_photos_to_the_executor(tmp_path, monkeypatch):
    """대화창이 붙인 사진(2026-12-10)은 회원 턴의 실행자에게 images 로 간다(member_cli 가 read_attached_image 로 연다)."""
    monkeypatch.setattr(member_session, '_base', lambda: tmp_path)
    monkeypatch.setattr(member_bridge, 'connected', lambda device: False)
    seen = {}

    def stream(*args, **kwargs):
        seen.update(kwargs)
        yield {'type': 'final', 'content': '고양이 사진이네요.'}
    monkeypatch.setattr(member_session.MemberSession, '_ensure_runner',
                        lambda session: setattr(session, 'runner', SimpleNamespace(config={}, cognitive_stream=stream)))
    photo = [{'base64': 'aGk=', 'media_type': 'image/jpeg'}]
    result = member_session.MemberSessionManager(tmp_path).turn('member', 'device', 4, '삼성0회원', '이거 뭐야?',
                                                                 local_task_id='talk-1', images=photo)
    assert result['success'] and seen['images'] == photo


def test_member_turn_leaves_an_episode_and_hub_log(tmp_path, monkeypatch):
    """회원 턴도 주인 턴처럼 에피소드와 허브 로그로 남는다(2026-12-10) — 실패한 턴과 접수 거절도."""
    import io
    import sys
    import episode_logger as el
    monkeypatch.setattr(member_session, '_base', lambda: tmp_path)
    monkeypatch.setattr(member_bridge, 'connected', lambda device: False)
    out = io.StringIO()
    monkeypatch.setattr(sys, 'stdout', el._TeeWriter(out))

    def stream(*args, **kwargs):
        print('[클라이언트 담당 에이전트] 검색 결과를 읽는다')
        yield {'type': 'final', 'content': '오늘 종가는 100입니다.'}
    monkeypatch.setattr(member_session.MemberSession, '_ensure_runner',
                        lambda session: setattr(session, 'runner', SimpleNamespace(config={}, cognitive_stream=stream)))
    manager = member_session.MemberSessionManager(tmp_path)
    result = manager.turn('member', 'device', 4, '삼성0회원', '오늘 종가가 얼마지?', local_task_id='talk-1')
    assert result['success'] and result['response'] == '오늘 종가는 100입니다.'
    assert el.get_episode_list(include_test=True) == []      # 본체 원장에는 없다(2026-12-10 원장 분리)
    rows = el.get_episode_list(include_test=True, member=True)
    assert [row['agent'] for row in rows] == ['회원/삼성0회원'] and rows[0]['user_message'] == '오늘 종가가 얼마지?'
    assert el.is_member_episode_id(rows[0]['id'])
    detail = el.get_episode_detail(rows[0]['id'])
    assert detail['ended_at'] and detail['task_id'] == result['task_id']
    for line in ('[회원턴] 시작 회원=삼성0회원', '대화=talk-1', '검색 결과를 읽는다', '[회원턴] 종료 상태=completed', '[Episode END]'):
        assert line in detail['log'], line
    assert '검색 결과를 읽는다' in out.getvalue()          # 허브 로그(표준 출력)에도 같은 줄이 간다

    def broken(*args, **kwargs):
        raise RuntimeError('model disconnected')
        yield
    manager.sessions.clear()
    monkeypatch.setattr(member_session.MemberSession, '_ensure_runner',
                        lambda session: setattr(session, 'runner', SimpleNamespace(config={}, cognitive_stream=broken)))
    failed = manager.turn('member', 'device', 4, '삼성0회원', '다시')
    assert not failed['success'] and 'model disconnected' not in failed['error']   # 회원에게는 원문을 보내지 않는다
    log = el.get_episode_detail(el.get_episode_list(include_test=True, member=True)[0]['id'])['log']
    assert '[회원턴] 종료 상태=failed' in log and 'model disconnected' in log
    manager.policy['daily_turns'] = 1
    assert manager.turn('member', 'device', 4, '삼성0회원', '또')['error_type'] == 'limit'
    assert '[회원턴] 접수 거절 limit' in out.getvalue()
