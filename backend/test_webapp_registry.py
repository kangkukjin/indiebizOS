"""웹앱 목록은 현재 외부사용자 접속 설정에서 회원용 웹앱 링크를 읽는다."""
from pathlib import Path

import boot_paths  # noqa: F401
import face_config


def test_member_link_follows_direct_host(tmp_path, monkeypatch):
    package = Path(__file__).resolve().parents[1] / 'data/packages/installed/tools/system_essentials'
    monkeypatch.syspath_prepend(str(package))
    import webapp_registry as registry

    monkeypatch.setattr(registry, '_DATA', tmp_path)
    monkeypatch.setattr(registry, '_ROOT', tmp_path)
    monkeypatch.setattr(registry, '_MANUAL_PATH', tmp_path / 'webapps.json')
    monkeypatch.setattr(registry, '_origin_base', lambda: '')
    config = {'public_base': 'https://cdn.example', 'direct_hosts': []}
    monkeypatch.setattr(face_config, 'load_config', lambda: config)

    def member_card():
        card, = (row for row in registry.op_list({})['items'] if row['title'] == '회원용 웹앱')
        return card

    card = member_card()
    assert card['url'] == ''
    assert card['summary'] == face_config.member_address()['warning']
    config['direct_hosts'] = ['member.example']
    assert member_card()['url'] == 'https://member.example/m/talk'
