"""폰 비밀값 — API 키와 Gmail OAuth 는 APK 밖 filesDir/secrets 에서, 재추출에도 남게(2026-12-09)."""
import importlib.util
import json
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / 'phone-companion/app/src/main/python/phone_secrets.py'


def _load():
    spec = importlib.util.spec_from_file_location('phone_secrets', MODULE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _layout(tmp_path):
    base = tmp_path / 'files' / 'indiebiz_base'
    gmail = tmp_path / 'files' / 'secrets' / 'gmail'
    (gmail / 'tokens').mkdir(parents=True)
    (gmail / 'config.yaml').write_text('gmail: {email: sys@example.com}\n')
    (gmail / 'tokens' / 'sys@example.com.json').write_text('{}')
    (base / 'data/packages/installed/extensions/gmail').mkdir(parents=True)
    (base / 'data/packages/installed/extensions/gmail/gmail.py').write_text('# code only')
    return base, gmail


def test_gmail_secrets_are_linked_file_by_file_and_survive_reextraction(tmp_path):
    mod = _load()
    base, gmail = _layout(tmp_path)
    ext = base / 'data/packages/installed/extensions/gmail'
    assert mod.link_gmail(str(base)) == ['config.yaml', 'tokens/sys@example.com.json']
    assert (ext / 'tokens').is_dir() and not (ext / 'tokens').is_symlink()   # 폴더는 링크하지 않는다
    assert (ext / 'config.yaml').read_text().startswith('gmail:')
    (ext / 'tokens' / 'sys@example.com.json').write_text('{"refreshed": true}')   # 토큰 갱신은 secrets 에 쓰인다
    assert json.loads((gmail / 'tokens' / 'sys@example.com.json').read_text()) == {'refreshed': True}
    assert mod.link_gmail(str(base)) == ['config.yaml', 'tokens/sys@example.com.json']   # 다시 불러도 같다


def test_wiping_the_bundle_even_by_following_links_leaves_the_secrets(tmp_path):
    """BaseBundle 의 옛 삭제(deleteRecursively)는 폴더 링크를 따라갔다 — 그래도 비밀이 남아야 한다."""
    mod = _load()
    base, gmail = _layout(tmp_path)
    mod.link_gmail(str(base))
    import os
    for root, dirs, files in os.walk(base, topdown=False, followlinks=True):
        for name in files:
            os.unlink(os.path.join(root, name))   # 파일 링크는 링크만 지워진다
    assert (gmail / 'config.yaml').exists() and (gmail / 'tokens' / 'sys@example.com.json').exists()


def test_an_old_directory_link_is_replaced_without_touching_its_target(tmp_path):
    mod = _load()
    base, gmail = _layout(tmp_path)
    ext = base / 'data/packages/installed/extensions/gmail'
    (ext / 'tokens').symlink_to(gmail / 'tokens')
    assert 'tokens/sys@example.com.json' in mod.link_gmail(str(base))
    assert not (ext / 'tokens').is_symlink() and (gmail / 'tokens' / 'sys@example.com.json').exists()


def test_no_gmail_secrets_means_nothing_is_linked_and_bundled_files_are_left_alone(tmp_path):
    mod = _load()
    base = tmp_path / 'files' / 'indiebiz_base'
    assert mod.link_gmail(str(base)) == []
    base2, _ = _layout(tmp_path / 'b')
    ext = base2 / 'data/packages/installed/extensions/gmail'
    (ext / 'config.yaml').write_text('bundled')
    assert mod.link_gmail(str(base2)) == ['tokens/sys@example.com.json']
    assert (ext / 'config.yaml').read_text() == 'bundled'


def test_keys_become_environment_without_overriding(tmp_path, monkeypatch):
    mod = _load()
    base = tmp_path / 'files' / 'indiebiz_base'
    (tmp_path / 'files' / 'secrets').mkdir(parents=True)
    (tmp_path / 'files' / 'secrets' / 'keys.json').write_text(json.dumps({'A_KEY': 'x', 'B_KEY': '', 'C_KEY': 'new'}))
    monkeypatch.delenv('A_KEY', raising=False)
    monkeypatch.setenv('C_KEY', 'kept')
    assert mod.inject_keys(str(base)) == 2
    import os
    assert os.environ['A_KEY'] == 'x' and os.environ['C_KEY'] == 'kept'
