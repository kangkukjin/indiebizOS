"""발신 요청의 접수. 수신자와 번호를 사용자의 말과 주소록으로 확정하고, 확정된 통화만 워커에 넘긴다.

확정 전에는 외부 호출이 없다. 번호는 주소록에 있는 것이거나 사용자가 이 세션의 보이는 발화에서 직접 말한 것만 받는다 —
도구 결과나 통화 상대의 말에서 나온 번호로는 걸지 않는다.
"""
import hashlib
import json
import re
import sqlite3
from pathlib import Path

import outbound_calls as ledger
import outbound_call_worker as worker
import outbound_sip as sip
from conversation_sessions import connection


class Refused(Exception):
    """요청을 받지 않는다. 사유는 에이전트가 사용자에게 그대로 전할 수 있는 말이다."""


def book():
    from business_manager import BusinessManager
    return BusinessManager()


def options(name):
    from person_resolver import resolve_person
    result = resolve_person(book(), name, 'phone')
    rows = [{**row, 'number': row['value'], 'hint': row['hints']} for row in result['candidates']]
    return rows, result['status']


def digits(text):
    return re.sub(r'\D', '', str(text or ''))


def spoken_number(binding, value):
    """사용자가 이 세션에서 직접 말한 번호인지 확인하고 E.164 로 돌려준다."""
    try:
        number = sip.e164(value)
    except ValueError as exc:
        raise Refused('국내 전화번호를 확인해 주세요.') from exc
    forms = ('0' + number[3:], number[1:])
    if not any(form in digits(text) for text in ledger.user_text(binding) for form in forms):
        raise Refused('주소록에 없는 번호는 사용자가 이 대화에서 직접 말한 번호만 걸 수 있습니다. 번호를 사용자에게 받아 주세요.')
    return number


def request_key(binding):
    """원 요청 키: 클라이언트가 보낸 요청 키가 있으면 그것, 없으면 그 턴."""
    try:
        with connection(binding.db_path) as conn:
            row = conn.execute('SELECT request_id FROM chat_request_keys WHERE sid=? AND tid=?',
                               (binding.session_id, binding.turn_id)).fetchone()
    except sqlite3.OperationalError:
        row = None
    return 'request:' + row[0] if row else 'turn:' + binding.turn_id


def executor(binding):
    """후속 일을 수행할 실행 경로와 주체 — 요청한 대화의 에이전트 자신."""
    if ledger.table_for(binding.owner) == 'conversations':
        from runtime_utils import get_base_path
        return str(get_base_path() / 'data'), 'system_ai'
    project = Path(binding.db_path).parent
    _, a, b = binding.owner.split(':')
    with connection(binding.db_path) as conn:
        names = [r[0] for r in conn.execute('SELECT name FROM agents WHERE id IN (?,?)', (a, b)) if r[0] != 'user']
    name = names[0] if names else ''
    try:
        import yaml
        agents = (yaml.safe_load((project / 'agents.yaml').read_text(encoding='utf-8')) or {}).get('agents', [])
        return str(project), str(next(x['id'] for x in agents if x.get('name') == name))
    except (OSError, StopIteration, KeyError, ValueError):
        return str(project), name


def receipt(call, note='', transcript=False):
    """에이전트에게 돌려주는 접수증. 번호 전체는 싣지 않는다."""
    job = call['job']
    value = {'call_id': call['call_id'], 'state': call['state'], 'recipient': redact_numbers(job['recipient']),
             'number': sip.masked(call['number']) if call.get('number') else None}
    value.update(task_ref={'kind':'outbound_call', 'task_id':call['call_id'], 'owner':call['session_id']},
                 message_length=len(job['message']), question_count=len(job.get('questions') or []))
    if call['state'] == 'choosing':
        value['candidates'] = [{'option': i, 'name': redact_numbers(c['name']), 'hint': redact_numbers(c['hint']) if isinstance(c.get('hint'), dict) else {}, 'number': sip.masked(c['number']) if c['number'] else None}
                               for i, c in enumerate(job.get('candidates') or [])]
        value['next'] = note or ('주소록에 같은 이름이나 번호가 여럿입니다. 이 구별 정보만으로 사용자에게 누구에게 걸지 묻고, '
                                 '사용자가 고른 option 으로 select 하세요.' if value['candidates'] else
                                 '주소록에 걸 수 있는 번호가 없습니다. 사용자에게 번호를 받아 select 의 number 로 주세요.')
    elif call['state'] in ledger.TERMINAL:
        rows = ledger.effects(call['db_path'], call['call_id'])
        report = next((r['receipt'] for r in rows if r['sequence'] == ledger.REPORT), None)
        if report and 'content' not in report and report.get('message_id'):
            with connection(call['db_path']) as conn:
                table = ledger.table_for(call['owner'])
                row = conn.execute(f"SELECT content FROM {table} WHERE id=? AND session_id=? AND request_turn_id=?",
                                   (report['message_id'], call['session_id'], call['turn_id'])).fetchone()
                report = {**report, 'content': row['content'] if row else None}
        by_index = {r['spec'].get('index', r['sequence'] - 1): r for r in rows if r['sequence'] != ledger.REPORT}
        effects = []
        for index, spec in enumerate(job.get('followups', [])):
            row = by_index.get(index, {})
            effects.append({'description': spec.get('description'), 'state': row.get('state', 'skipped'),
                            'receipt': row.get('receipt')})
        value.update(outcome=call['outcome'], effects=effects, report=report)
        if transcript:
            value['transcript'] = worker.lines(ledger.transcript(call['db_path'], call['call_id']))
        value['next'] = note or ('결과를 원래 대화에 남겼습니다.' if report else '최종 보고를 저장하고 있습니다.')
        for key in ('outcome', 'effects', 'report', 'transcript'):
            if key in value:
                value[key] = redact_numbers(value[key])
    else:
        value['next'] = note or ('발신을 접수했습니다. 통화가 끝나면 허브가 결과를 이 대화에 남깁니다. 사용자에게는 '
                                 '접수했다고만 알리고, 통화 결과를 지어내지 마세요.')
    return value


def redact_numbers(value):
    if isinstance(value, dict):
        return {k: redact_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_numbers(v) for v in value]
    if isinstance(value, str):
        return re.sub(r'(?<![0-9])(?:\+82[- .]?|0)[1-9][0-9]?[- .]?[0-9]{3,4}[- .]?[0-9]{4}(?![0-9])',
                      lambda m: sip.masked(digits(m[0])), value)
    return value


def request(binding, args):
    recipient, message = str(args.get('recipient') or '').strip(), str(args.get('message') or '').strip()
    caller = str(args.get('caller_name') or '').strip()
    if not recipient or not message:
        raise Refused('받는 사람(recipient)과 전할 말(message)이 필요합니다.')
    if not caller:
        raise Refused('상대에게 소개할 사용자의 호칭(caller_name)이 필요합니다. 사용자가 허용한 호칭을 넣어 주세요.')
    for key in ('questions', 'followups'):
        if key in args and not isinstance(args[key], list):
            raise Refused(key + ' 인자는 목록이어야 합니다')
    followups = []
    for item in (args.get('followups') or []):
        if not isinstance(item, dict) or not str(item.get('code') or '').strip():
            raise Refused('후속 일(followups)은 {description, code} 이고 code 는 통화 뒤 실행할 IBL 프로그램입니다.')
        followups.append({'description': str(item.get('description') or '맡기신 일'), 'code': str(item['code'])})
    order = args.get('order', 1)
    if type(order) is not int or order < 1:
        raise Refused('order는 양의 정수여야 합니다')
    job = {'recipient': recipient, 'introduction': caller + '님의', 'message': message,
           'questions': [str(q).strip() for q in (args.get('questions') or []) if str(q).strip()],
           'followups': followups}
    job['run_path'], job['agent_id'] = executor(binding)
    digest = hashlib.sha256(json.dumps([job, args.get('number')], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    key = request_key(binding)
    with connection(binding.db_path) as conn:
        ledger.schema(conn)
        old = conn.execute("""SELECT call_id,digest FROM outbound_calls WHERE owner=? AND session_id=?
            AND request_key=? AND sequence=?""", (binding.owner, binding.session_id, key, order)).fetchone()
    if old:
        if old['digest'] != digest:
            raise ValueError('같은 통화 순번으로 다른 전화를 요청했습니다. 새 전화면 순번(order)을 올리세요')
        return receipt(ledger.get(binding.db_path, old['call_id']), '이미 접수한 통화입니다.')
    from ibl_v2_entry import handle_request
    for spec in followups:
        inputs = {'answer': '답', 'report': '보고', 'recipient': recipient,
                  'answers': [{'question': '질문', 'answer': '답', 'settled': True}]}
        checked = handle_request({'code':spec['code'], 'edition':2, 'check':True, 'inputs':inputs},
                                 job['run_path'], job['agent_id'])
        if not checked.get('ok'):
            raise Refused(f"후속 일 {spec['description']} 컴파일 실패: {checked.get('issues') or checked.get('error')}")
        spec['function_refs'] = checked.get('function_refs', [])
    number, state = None, 'choosing'
    if args.get('number'):
        number, state = spoken_number(binding, args['number']), 'ready'
        job['chosen'] = {'source': 'user'}
    else:
        found, status = options(recipient)
        if status == 'resolved':
            number, state = found[0]['number'], 'ready'
            job['chosen'] = {k: found[0][k] for k in ('neighbor_id', 'contact_id', 'name')}
            job['recipient'] = found[0]['name']
        else:
            job['candidates'] = found
    call, created = ledger.create(binding, key, order, digest, job, state=state, number=number)
    import conversation_sessions as sessions
    import task_receipts
    with sessions.effect_scope(binding):
        task_receipts.receipt('outbound_call', call['call_id'], owner=binding.session_id)
    if created and call['state'] == 'ready':
        worker.start(binding.db_path, call['call_id'])
    return receipt(call, '' if created else '이미 접수한 통화입니다(같은 요청). 새로 걸지 않았습니다.')


def owned(binding, call_id):
    call = ledger.get(binding.db_path, call_id)
    if not call or call['owner'] != binding.owner or call['session_id'] != binding.session_id:
        raise Refused('이 대화가 접수한 통화가 아닙니다.')
    return call


def select(binding, call_id, option=None, number=None):
    """사용자가 고른 사람·번호로 확정한다. 고른 뒤 주소록이 바뀌었으면 다시 묻는다."""
    call = owned(binding, call_id)
    if call['state'] != 'choosing':
        return receipt(call, '이미 확정한 통화입니다.')
    job = call['job']
    if number:
        chosen, final = {'source': 'user'}, spoken_number(binding, number)
    else:
        try:
            if type(option) is bool or not str(option).isdigit():
                raise ValueError('option')
            picked = job['candidates'][int(option)]
        except (TypeError, ValueError, IndexError, KeyError) as exc:
            raise Refused('고를 수 있는 option 이 아닙니다.') from exc
        if not picked.get('number'):
            raise Refused('이 후보는 전화번호가 없습니다. 사용자에게 번호를 받아 주세요.')
        current, _ = options(job['recipient'])
        same = next((c for c in current if c['contact_id'] == picked['contact_id']), None)
        if not same or same['neighbor_id'] != picked['neighbor_id'] or same['number'] != picked['number'] or same['name'] != picked['name']:
            job['candidates'] = current
            refreshed = ledger.advance(binding.db_path, call_id, 'choosing', 'choosing', job=job)
            note = '고르신 뒤에 주소록이 바뀌었습니다. 새 후보로 사용자에게 다시 물어 주세요.' if refreshed else ''
            return receipt(ledger.get(binding.db_path, call_id), note)
        chosen, final = {k: picked[k] for k in ('neighbor_id', 'contact_id', 'name')}, picked['number']
        job['recipient'] = picked['name']
    job['chosen'] = chosen
    job.pop('candidates', None)
    if ledger.advance(binding.db_path, call_id, 'choosing', 'ready', number=final, job=job,
                      selection_turn_id=binding.turn_id):
        worker.start(binding.db_path, call_id)
    return receipt(ledger.get(binding.db_path, call_id))


async def cancel(path, call_id):
    """발신 전이면 닫고, 발신 뒤면 끊어 달라고 표시한다(종료는 워커가 관측한다)."""
    call = ledger.get(path, call_id)
    if not call:
        raise Refused('통화를 찾을 수 없습니다.')
    if call['state'] in ('choosing', 'ready'):
        if ledger.close(path, call_id, ('choosing', 'ready'), 'cancelled',
                        {'reached':'not_called', 'reason':'요청하신 대로 걸지 않았어요'}, []):
            await worker.settle(path, call_id)
            return receipt(ledger.get(path, call_id))
    if ledger.get(path, call_id)['state'] in ('submitting',) + ledger.LIVE:
        ledger.note(path, call_id, cancel_requested=1)
    return receipt(ledger.get(path, call_id))


def stores():
    """통화 원장이 있을 수 있는 대화 DB 전부 — 시스템 AI 와 각 프로젝트."""
    import system_ai_memory
    paths = [Path(system_ai_memory.MEMORY_DB_PATH)]
    try:
        from project_manager import ProjectManager
        manager = ProjectManager()
        paths += [manager.get_project_path(p['name']) / 'conversations.db' for p in manager.list_projects() if p.get('name')]
    except Exception:
        pass
    return [p for p in paths if p.is_file()]


def task_call(ref):
    import conversation_sessions as sessions
    import principal
    binding = sessions.effect_current()
    if not principal.is_owner() or not binding or ref.get('owner') != binding.session_id:
        return None
    try:
        return owned(binding, ref['task_id'])
    except Refused:
        return None


def task_status(ref):
    import task_receipts as tasks
    call = task_call(ref)
    if not call:
        return tasks.view(ref, tasks.UNKNOWN)
    state = call['state']
    result = receipt(call) if state in ledger.TERMINAL else None
    if state in ('choosing', 'ready', 'submitting'):
        phase = tasks.QUEUED
    elif state not in ledger.TERMINAL or not result.get('report'):
        phase = tasks.RUNNING
    else:
        phase = {'ended': tasks.SUCCEEDED, 'failed': tasks.FAILED, 'cancelled': tasks.CANCELLED,
                 'unknown': tasks.INTERRUPTED}[state]
    return tasks.view(ref, phase, result=result, progress=call['progress'],
                      error=(call['outcome'] or {}).get('reason') if phase in tasks.TERMINAL - {tasks.SUCCEEDED} else None,
                      accepted_at=call['created_at'], ended_at=call['updated_at'])


def task_cancel(ref):
    call = task_call(ref)
    if call and call['state'] not in ledger.TERMINAL:
        import asyncio
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(cancel(call['db_path'], call['call_id']))
        else:
            worker.spawn(cancel(call['db_path'], call['call_id']), call['call_id'])
    return task_status(ref)
