"""실제 kick 진입점에서 종결 작업의 통지만 재전달한다."""
from types import SimpleNamespace
from dataclasses import asdict

import pytest
import boot_paths  # noqa: F401
import api_repair_continuation as consumer
import repair_continuation as journal
import repair_root
import runtime_work


def test_repair_pause_reaches_named_project_session_once_without_new_turn(tmp_path, monkeypatch):
    import api_agents
    import conversation_sessions as sessions
    from conversation_db import ConversationDB
    monkeypatch.setattr(api_agents, 'project_manager', SimpleNamespace(get_project_path=lambda _: tmp_path))
    (tmp_path / 'agents.yaml').write_text("agents:\n  - id: agent_001\n    name: 연구\n")
    db = ConversationDB(str(tmp_path / 'conversations.db'))
    owner = sessions.pair_owner(db.get_or_create_agent('user', 'human'), db.get_or_create_agent('연구', 'ai_agent'))
    store = sessions.SessionStore(db.db_path, 'messages', owner)
    bound = store.begin(store.create()['id'])
    text = '수리 시간이 끝났습니다. 계속할까요?'
    row = {'task_id': 'component-parent-pause', 'root_task_id': 'component-parent-pause',
           'project_id': 'study', 'agent_id': 'agent_001', 'system_ai': False, 'status': 'blocked',
           'conversation': asdict(bound), 'awaiting_user': True, 'delivery_pending': {'text': text, 'completion': True}}
    journal.save(row, tmp_path)
    consumer.retry_deliveries(tmp_path)
    with db.get_connection() as conn:
        assert not conn.execute('SELECT 1 FROM messages').fetchone()
    store.finish(bound)
    consumer.retry_deliveries(tmp_path)
    journal.save(row, tmp_path)  # 전달 저장 직후 중단된 원장을 재생
    consumer.retry_deliveries(tmp_path)
    with db.get_connection() as conn:
        messages = conn.execute('SELECT session_id,request_turn_id,content FROM messages').fetchall()
        assert [tuple(m) for m in messages] == [(bound.session_id, bound.turn_id, text)]
        assert conn.execute('SELECT count(*) FROM conversation_turns').fetchone()[0] == 1


def test_kick_retries_terminal_delivery_without_reexecuting_repair(tmp_path, monkeypatch):
    monkeypatch.setenv('INDIEBIZ_BASE_PATH', str(tmp_path))
    work = SimpleNamespace(phase='ACTIVE', generation='g2', snapshot=lambda: {'active_roots': 0, 'active_children': 0})
    monkeypatch.setattr(runtime_work, 'registry', lambda: work)
    monkeypatch.setattr(runtime_work, 'bind_lease', lambda fn, label: fn)
    monkeypatch.setattr(consumer.threading, 'Thread', lambda target, **k: SimpleNamespace(start=target))
    monkeypatch.setattr(consumer, '_last_scan', 0)
    row = {'task_id': 'done', 'root_task_id': 'done', 'status': 'completed', 'authorized_origin': 'user'}
    journal.save(row, tmp_path)
    repair_root.close(tmp_path, 'done', complete=True, reason='verified')
    def failed(row):
        raise OSError('offline')
    monkeypatch.setattr(consumer, '_deliver_blocked', failed)
    assert not consumer._deliver(row, '완료', tmp_path, completion=True)
    calls = []
    monkeypatch.setattr(consumer, '_deliver_blocked', lambda row: calls.append(row['reason']))
    monkeypatch.setattr(consumer, '_receipt_completion', lambda *a: pytest.fail('completion rerun'))
    monkeypatch.setattr(consumer, 'outcome', lambda *a: pytest.fail('execution rerun'))
    consumer.kick()
    assert calls == ['완료']
    assert 'delivery_pending' not in journal.read('done', tmp_path)
    assert repair_root.projection(tmp_path, 'done')['complete']
    assert repair_root.projection(tmp_path, 'done')['delivery_status'] == 'delivered'
    monkeypatch.setattr(consumer, '_last_scan', 0)
    consumer.kick()
    assert calls == ['완료']


if __name__ == '__main__':
    import sys
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
