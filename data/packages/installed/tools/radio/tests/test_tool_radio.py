"""라디오 앱의 즐겨찾기 행 → 재생 인자 계약."""
from test_support import installed_radio  # noqa: F401
import boot_paths  # noqa: F401

import json
from types import SimpleNamespace
from common.pkg_utils import load_sibling
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from ibl_v2_adapters import load_registry
from ibl_v2_compile import compile_program
from ibl_v2_runtime import Runtime


PACKAGE = Path(__file__).resolve().parents[1]


def test_phone_radio_cannot_control_or_report_replacement_music(monkeypatch):
    import json
    from types import SimpleNamespace
    from common.pkg_utils import load_sibling
    radio = load_sibling(str(PACKAGE / 'handler.py'), 'tool_radio')
    monkeypatch.setenv('INDIEBIZ_PROFILE', 'phone')
    monkeypatch.setattr(radio, '_current_station', {'name': 'Radio', 'playback_id': 'old-radio'})
    calls = []
    def stop(pid):
        calls.append(pid)
        return json.dumps({'stopped': False})
    native = SimpleNamespace(
        streamStatus=lambda: json.dumps({'playing': True, 'playback_id': 'new-music'}),
        stopStreamIf=stop,
        setStreamVolumeIf=lambda pid, vol: json.dumps({'error': '재생 대상이 바뀌었습니다'}))
    monkeypatch.setattr(radio, '_phone_bridge', lambda: native)
    assert not json.loads(radio.radio_status())['playing']
    assert not json.loads(radio.set_radio_volume(20))['success']
    assert json.loads(radio.stop_radio())['success']
    assert calls == ['old-radio']


@pytest.mark.parametrize("row,expected", [
    ({"station_id": None, "stream_url": "https://example.test/live"},
     {"op": "play", "stream_url": "https://example.test/live"}),
    ({"station_id": "kbs_coolfm", "stream_url": None},
     {"op": "play", "station_id": "kbs_coolfm"}),
    ({"station_id": "kbs_coolfm", "stream_url": "https://example.test/old"},
     {"op": "play", "station_id": "kbs_coolfm"}),
])
def test_favorite_play_uses_only_available_identifier(row, expected):
    declaration = yaml.safe_load((PACKAGE / "ibl_actions.yaml").read_text())
    app = declaration["nodes"]["limbs"]["actions"]["radio"]["app"]
    favorites = next(mode for mode in app["modes"] if mode["name"] == "즐겨찾기")
    code = favorites["view"][0]["button"]["action"]
    registry = load_registry()
    calls = []

    def play(runtime, args, **kwargs):
        calls.append(args)
        return {"success": True}

    registry["limbs:radio"] = replace(registry["limbs:radio"], run=play, authorize=None)
    inputs = {"item": row}
    plan = compile_program(code, registry, inputs=inputs, declared_inputs=["item"])
    assert plan.report()["status"] != "invalid", plan.report()
    result = Runtime(plan, inputs=inputs).run()
    assert result["success"], result
    assert calls == [expected]


def test_stations_does_not_claim_unsupported_country(monkeypatch):
    from types import SimpleNamespace
    from common.pkg_utils import load_sibling
    h = load_sibling(str(PACKAGE / 'tool_radio.py'), 'handler')
    calls = []
    monkeypatch.setattr(h, 'load_tool_radio', lambda: SimpleNamespace(get_korean_radio=lambda **kw: calls.append(kw) or {'items': []}))
    ctx = SimpleNamespace(tool_name='radio_op')
    assert not h.execute({'op':'stations','country':'US'},ctx)['success']
    assert calls == []
    assert h.execute({'op':'stations','country':'KR','broadcaster':'KBS'},ctx) == {'items':[]}
    assert calls == [{'broadcaster':'KBS'}]


def test_favorite_op_reaches_existing_store(monkeypatch):
    from types import SimpleNamespace
    from common.pkg_utils import load_sibling
    h = load_sibling(str(PACKAGE / 'tool_radio.py'), 'handler')
    calls = []
    monkeypatch.setattr(h, 'load_tool_radio', lambda: SimpleNamespace(save_radio_favorite=lambda **kw: calls.append(kw) or {'success':True}))
    assert h.execute({'op':'favorite_add','station_id':'kbs_coolfm'}, SimpleNamespace(tool_name='radio_op'))['success']
    assert calls == [{'station_id':'kbs_coolfm','name':None,'stream_url':None}]


if __name__ == "__main__":
    import sys
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))


def test_radio_identity_only_when_catalog_supports_it(monkeypatch):
    mod = load_sibling(str(PACKAGE / 'handler.py'), 'tool_radio')
    known = mod._favorite_record({'name': 'KBS Cool FM'})
    assert known['station_id'] == 'kbs_coolfm' and known['broadcaster'] == 'KBS'
    known = mod._favorite_record({'name': 'My channel', 'stream_url': mod.TBS_URLS['fm']})
    assert known['station_id'] == 'tbs_fm'
    unknown = mod._favorite_record({'name': 'KBS fan mix', 'stream_url': 'https://example.invalid/radio'})
    assert unknown['station_id'] is None and unknown['broadcaster'] is None
    monkeypatch.setattr(mod, '_load_favorites', lambda: [{'name': 'KBS Cool FM'}])
    monkeypatch.setattr(mod, '_save_favorites', lambda _: pytest.fail('list must not write'))
    assert json.loads(mod.get_radio_favorites())['items'][0]['station_id'] == 'kbs_coolfm'
    assert 'stream_url' in json.loads(mod.get_korean_radio())['items'][0]


def test_radio_unknown_op_does_not_search(monkeypatch):
    mod = load_sibling(str(PACKAGE / 'tool_radio.py'), 'handler')
    monkeypatch.setattr(mod, 'load_tool_radio', lambda: SimpleNamespace(search_radio=lambda **kw: pytest.fail('unexpected search')))
    result = mod.execute({'op': 'typo'}, SimpleNamespace(tool_name='radio_op'))
    assert result['success'] is False


@pytest.mark.parametrize('data', ['<html>error</html>', {}, {'success': False}, [1]])
def test_radio_invalid_response_is_failure(monkeypatch, data):
    mod = load_sibling(str(PACKAGE / 'handler.py'), 'tool_radio')
    monkeypatch.setattr(mod, 'api_call_raw', lambda *a, **kw: data)
    assert json.loads(mod.search_radio(name='test'))['success'] is False


def test_handler_uses_shared_singleton():
    source = (PACKAGE / "handler.py").read_text(encoding="utf-8")
    assert "load_singleton" in source
    assert "sys.modules[" not in source.replace("sys.modules[_", "")
