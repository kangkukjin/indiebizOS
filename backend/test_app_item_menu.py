"""앱 항목의 '할 수 있는 일' — 어휘와 종류별 방법에서 만든다 (설계서 §7.3)."""
import pytest

import boot_paths  # noqa: F401
import app_item_menu
import ibl_v2_store
from ibl_v2_store import Library

DOC = {'kind': '웹문서', 'id': 'url', 'label': 'name'}


def test_the_menu_comes_from_the_words_that_take_the_thing():
    menu = {m['label']: m for m in app_item_menu.buttons(DOC)}
    assert menu['본문 보기']['action'] == '[sense:crawl]{url:thing("웹문서",$item.url,$item.name)}'
    assert menu['본문 보기']['view'] and 'confirm' not in menu['본문 보기']
    assert '실행할까요' in menu['내려받기']['confirm']          # 읽기가 아니면 먼저 묻는다


def test_a_saved_method_shows_up_only_for_its_own_kind(monkeypatch):
    known = Library({'보관@웹문서': '[def:보관]($문서:"웹문서"){return $문서.id}',
                     '켜기@티비': '[def:켜기]($기기:"티비"){return $기기.id}',
                     '묶기@웹문서': '[def:묶기]($문서:"웹문서",$이름){return $이름}'})
    monkeypatch.setattr(ibl_v2_store, '_definitions', lambda: known)
    import function_library
    monkeypatch.setattr(function_library, 'definitions', lambda *a: known)
    labels = [m['label'] for m in app_item_menu.buttons(DOC)]
    assert '보관' in labels and '켜기' not in labels and '묶기' not in labels   # 다른 인자가 더 필요한 것도 뺀다


def test_only_the_declared_rows_get_a_menu(monkeypatch):
    monkeypatch.setattr(app_item_menu, 'buttons', lambda thing: [{'label': 'x', 'action': 'y'}])
    view = [{'type': 'card_list', 'thing': DOC, 'card': {}, 'item_click': {'view': [{'type': 'card_list', 'card': {}}]}}]
    out = app_item_menu.expand(view)
    assert out[0]['menu'] and 'thing' not in out[0] and 'menu' not in out[0]['item_click']['view'][0]
    assert 'thing' in view[0]


def test_the_bookmark_app_offers_it():
    from api_launcher_web import _derive_instruments
    app = next(i for i in _derive_instruments()['instruments'] if i['name'] == '즐겨찾기')
    assert [m['label'] for m in app['view'][0]['menu']][:1] == ['본문 보기']
