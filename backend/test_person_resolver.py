import json

import pytest

from business_manager import BusinessManager
from person_resolver import public_candidates, resolve_person


@pytest.fixture
def book(tmp_path, monkeypatch):
    book = BusinessManager(tmp_path / 'test.db')
    monkeypatch.setattr('business_manager.BusinessManager', lambda: book)
    return book


def test_candidates_count_people_before_contacts_and_recheck_choice(book):
    from channel_engine import _resolve_recipient
    a = book.create_neighbor('Kim', additional_info='PRIVATE')
    email = book.add_contact(a['id'], 'email', 'first@example.test')
    book.create_neighbor('kim')
    for name in ('KIM', 'Ki'):
        response = _resolve_recipient('email', name)
        assert 'value' not in response and len(response['candidates']) == 2
        assert 'first@example.test' not in json.dumps(response) and 'PRIVATE' not in json.dumps(response)
    option = response['candidates'][0]['to']
    assert _resolve_recipient('email', option)['value'] == 'first@example.test'
    book.update_contact(email['id'], contact_value='new@example.test')
    assert 'value' not in _resolve_recipient('email', option)


def test_shared_address_and_multiple_contacts_never_choose_first(book):
    a, b = book.create_neighbor('A'), book.create_neighbor('B')
    for who, address in [(a,'first@example.test'),(b,'FIRST@example.test'),(a,'another@example.test')]:
        book.add_contact(who['id'], 'email', address)
    assert len(book.get_neighbors_by_contact('email','first@example.test')) == 2
    assert book.get_neighbor_by_contact('email','first@example.test') is None
    result = resolve_person(book, 'A', 'email')
    assert result['status'] == 'ambiguous' and len(public_candidates(result)) == 2


def test_unsigned_warehouse_name_and_manifest_do_not_bind_existing_person(book, monkeypatch):
    import warehouse_feed as wh
    import nip17
    person = book.create_neighbor('동료', info_level=3)
    key = nip17.hex_to_npub('11'*32)
    book.add_contact(person['id'], 'nostr', key)
    monkeypatch.setattr(wh, '_bm', lambda: book)
    monkeypatch.setattr(wh, 'poll_warehouse', lambda *a, **kw: {'title':'동료', 'npub':key})
    result = wh.register_neighbor('https://example.test/notes')
    assert result['created_neighbor'] and result['neighbor']['id'] != person['id']
    assert book.get_neighbor_by_contact('nostr', key)['id'] == person['id']

    with pytest.raises(ValueError, match='다른 이웃'):
        wh.register_neighbor('https://example.test/notes', neighbor_id=person['id'])
    with pytest.raises(ValueError, match='다른 이웃'):
        wh.register_neighbor('https://example.test/notes', npub=key)
    assert wh.register_neighbor('https://example.test/notes')['already']
