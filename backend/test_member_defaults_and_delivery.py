"""회원 기본 기능·앱 주체·기기 산출물 전달의 회귀 검사."""
import boot_paths  # noqa: F401

import pytest
import principal as P


def test_default_open_still_hides_owner_functions_and_unsupported_hardware(monkeypatch):
    import vocabulary_state as vs
    import member_profile as mp
    import member_bridge
    import limb_keys
    monkeypatch.setattr(vs, 'read_state', lambda root=None: {'active': {'pkg': True}})
    monkeypatch.setattr(vs, 'action_owner', lambda *args: 'pkg')
    monkeypatch.setattr(vs, 'inventory', lambda root=None: {'packages': {'pkg': {}}})
    monkeypatch.setattr(member_bridge, 'connected', lambda d: True)
    monkeypatch.setattr(limb_keys, 'get_by_device', lambda d: {'env': {'client': 'web'}})
    monkeypatch.setattr(mp, 'manifest', lambda root=None: {'actions': {
        'self:write': {'package': 'pkg', 'lands_on': 'body', 'limb_op': {'op': 'write'}},
        'sense:sensor': {'package': 'pkg', 'lands_on': 'body', 'limb_op': {'op': 'sensor'}},
    }})
    token = P.set_transport(P.OWNER)
    try:
        with P.narrow(P.member('a', 4, 'd')):
            assert mp.visible('self', 'write', {})
            assert mp.gate('self', 'write', {}) is None
            for node, action in [('others', 'delegate'), ('self', 'config'), ('sense', 'sensor')]:
                assert not mp.visible(node, action, {})
                assert mp.gate(node, action, {})
    finally:
        P.reset_transport(token)


def test_real_member_ibl_write_uses_member_device_and_rejects_hub_target(tmp_path, monkeypatch):
    import member_session
    import member_bridge
    import vocabulary_state
    from member_session import MemberSession, MemberSessionManager
    monkeypatch.setattr(member_session, '_base', lambda: tmp_path)
    monkeypatch.setattr(vocabulary_state, 'read_state', lambda root=None: {
        # 판본은 실제 원장과 겹치지 않아야 한다 — 어휘 캐시가 판본 번호로 갈린다.
        'version': 1, 'revision': 1_000_001, 'active': {'system_essentials': True}})
    monkeypatch.setattr(member_bridge, 'connected', lambda device: True)
    monkeypatch.setattr(MemberSession, '_ensure_runner', lambda self: pytest.fail('시스템/회원 모델 불필요'))
    files = {}
    def exchange(command, **kwargs):
        assert P.current() == P.member('member-a', 4, 'device-a')
        if command['op'] == 'memory_recall':
            return {'success': True, 'history': [], 'javascript_available': True}
        if command['op'] == 'write':
            files[command['path']] = command['content']
            return {'success': True, 'saved': True, 'path': command['path']}
        return {'success': True, 'saved': True}
    monkeypatch.setattr(member_bridge, 'request', exchange)
    token = P.set_transport(P.OWNER)
    try:
        out = MemberSessionManager(tmp_path).turn('member-a', 'device-a', 4, '회원', '보고서 저장',
            local_task_id='local-task', code='#!ibl edition=2\n[self:write]{path:"reports/mine.md",content:"회원 보고서"}')
    finally:
        P.reset_transport(token)
    assert out['success'], out
    assert files == {'reports/mine.md': '회원 보고서'}
    denied = MemberSessionManager(tmp_path).turn('member-a', 'device-a', 4, '회원', '금지된 노드',
        local_task_id='local-task', code='#!ibl edition=2\n[self:write]{path:"forbidden.md",content:"x"}@hub')
    assert not denied['success'] and '주인 전용' in denied['error']
    assert 'forbidden.md' not in files
    assert not list(tmp_path.rglob('mine.md'))
    assert not (tmp_path / 'outputs').exists()
