"""저장된 관용구 판본의 실제 호출과 업무 산출물을 대조하는 로컬 읽기 전용 조회."""
import argparse
from collections import defaultdict
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import boot_paths  # noqa: E402,F401
from supervision_store import digest, evidence_integrity
from ibl_v2_ir import unpack

HEX = re.compile(r'[0-9a-f]{64}')
LINK = re.compile(r'\[[^\]\n]*\]\(([^)\n]+)\)')
URL = re.compile(r'https?://[^\s<>\[\]()"\x27]+')
TEXT_FILES = {'.md', '.txt', '.html', '.csv', '.json'}


def read_json(path):
    return json.loads(path.read_bytes())


def original_text(path):
    return path.read_bytes().decode('utf-8')


@contextmanager
def open_db(path):
    path = path.resolve(strict=True)
    uri = path.as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        try:
            conn.execute('BEGIN')
            conn.execute('SELECT count(*) FROM sqlite_master').fetchone()
        except sqlite3.OperationalError as error:
            if getattr(error, 'sqlite_errorcode', None) != sqlite3.SQLITE_CANTOPEN:
                raise
        else:
            yield conn
            return
    # A read-only directory may prevent SQLite from creating WAL sidecars. Only
    # copy a checkpointed database, and reject changes made while copying it.
    def checkpoint_identity():
        if any(Path(str(path) + suffix).exists() for suffix in ('-wal', '-journal')):
            raise OSError(f'활성 저널이 있어 읽기 전용 스냅샷을 만들 수 없습니다: {path}')
        st = path.stat()
        return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns

    with tempfile.TemporaryDirectory() as temp:
        snapshot = Path(temp) / path.name
        before = checkpoint_identity()
        if sys.platform == 'darwin':
            subprocess.run(['/bin/cp', '-c', str(path), str(snapshot)], check=True)
        else:
            shutil.copyfile(path, snapshot)
        if before != checkpoint_identity():
            raise OSError(f'복사 도중 원장이 바뀌었습니다. 다시 조회하세요: {path}')
        with closing(sqlite3.connect(snapshot.as_uri() + '?mode=ro&immutable=1', uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            yield conn


def output_documents(root, store):
    """Only follow local outputs explicitly linked from the saved response."""
    notes, docs = [], {}
    try:
        manifest = read_json(store / 'response.json')
        version = manifest['version']
        if type(version) is not int or version < 1:
            raise ValueError('응답 판본 오류')
        response_path = store / f'response-v{version}.txt'
        response = original_text(response_path)
        if digest(response) != manifest['hash']:
            raise ValueError('응답 지문 불일치')
    except (OSError, ValueError, KeyError) as error:
        return docs, [str(error)]
    docs[str(response_path)] = response.splitlines()
    for raw in dict.fromkeys(LINK.findall(response)):
        url = urlsplit(raw.strip('<>'))
        if url.scheme or url.netloc:
            continue
        path = (root / unquote(url.path)).resolve()
        if not path.is_relative_to(root / 'outputs'):
            continue
        if path.suffix.lower() not in TEXT_FILES:
            notes.append(f'본문 대조 미지원: {path}')
            continue
        try:
            if path.stat().st_size > 8 * 1024 * 1024:
                raise ValueError(f'본문 크기 상한 초과: {path}')
            docs[str(path)] = original_text(path).splitlines()
        except (ValueError, OSError) as error:
            notes.append(str(error))
    return docs, notes


def ancestors(events, start):
    seen, pending = set(), list(start)
    while pending:
        eid = pending.pop()
        if eid not in seen and eid in events:
            seen.add(eid)
            pending.extend(events[eid].get('parents', []))
    return seen


def rows_in(value):
    if isinstance(value, dict):
        if isinstance(value.get('url'), str):
            yield value
        else:
            for part in value.values():
                yield from rows_in(part)
    elif isinstance(value, list):
        for part in value:
            yield from rows_in(part)


def cite(docs, urls, title):
    hits = []
    for path, lines in docs.items():
        for number, line in enumerate(lines, 1):
            exact = urls.intersection(URL.findall(line))
            mentions = [s for s in re.findall(r'\*\*([^*]+)\*\*', line) if len(s) >= 10 and s in title]
            if exact or mentions:
                hits.append({'path': path, 'line': number, 'excerpt': line[:900],
                             'basis': 'URL 일치' if exact else '제목 문구 일치',
                             'matched': sorted(exact) or mentions})
    return hits


def forwarded(events, call_id):
    """Only attribute the complete program value through identity-preserving steps."""
    node = next(reversed(events.values()), {})
    while node.get('id') != call_id:
        parents = node.get('selected_parents', [])
        if node.get('kind') not in {'sequence', 'selection', 'ref', 'return', 'call'} or len(parents) != 1:
            return False
        parent = events.get(parents[0], {})
        if node['kind'] == 'call' and parent.get('kind') != 'function_result':
            return False
        if not parent or parent['id'] >= node['id']:
            return False
        node = parent
    return True


def text_matches(value, docs):
    """Look for verbatim returned text and URLs in the final documents."""
    pending, phrases, urls = [value], set(), set()
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str):
            urls.update(URL.findall(item))
            phrases.update(s.strip() for s in item.splitlines() if 12 <= len(s.strip()) <= 500)
    hits = []
    for path, lines in docs.items():
        for number, line in enumerate(lines, 1):
            addresses = urls.intersection(URL.findall(line))
            quotes = [s for s in phrases if s in line and not URL.fullmatch(s)]
            if addresses or quotes:
                hits.append({'path': path, 'line': number, 'excerpt': line[:900],
                             'basis': '반환 URL 일치' if addresses else '반환 문구 일치',
                             'matched': sorted(addresses or quotes)})
    return hits


def inspect_call(payload, call, docs):
    events = {e['id']: e for e in payload.get('evidence', [])}
    event = events.get(int(call['call_id']), {})
    ref = event.get('function_ref') or {}
    if (event.get('kind') != 'function_result' or ref.get('revision') != call['revision']
            or ref.get('function_id') != call['function_id']):
        return None
    # Isolate the body of this invocation from events that produced its arguments.
    selected = event.get('selected_parents', [])
    body = ancestors(events, selected) - ancestors(events, set(event.get('parents', [])) - set(selected))
    records = {r.get('request_hash'): r for r in payload.get('recordings', [])}
    output_rows = defaultdict(list)
    for row in rows_in(payload.get('value')):
        output_rows[row['url']].append(row)
    sources = []
    for eid in sorted(body):
        invoke = events[eid]
        if invoke.get('action') != 'sense:crawl' or invoke.get('kind') != 'invoke':
            continue
        recording = records.get(invoke.get('request_hash'), {})
        raw = unpack(recording['value']) if 'value' in recording else {}
        if not isinstance(raw, dict):
            raw = {}
        requested = (invoke.get('targets') or {}).get('url') or raw.get('resolved_from') or raw.get('url')
        resolved = raw.get('resolved_url') or raw.get('url')
        urls = {u for u in (requested, resolved) if isinstance(u, str)}
        title = raw.get('title') or ''
        source = {'url': requested, 'resolved_url': resolved, 'title': title,
                  'chars': raw.get('length'), 'error': (recording.get('error') or {}).get('message'),
                  'recorded_success': raw.get('success'), 'matches': cite(docs, urls, title)}
        # A program may return several functions' values. Label rows as program output.
        row = next((r for u in (requested, resolved) for r in output_rows.get(u, []) if 'text' in r), None)
        if row:
            source['program_row'] = {'chars': row.get('chars'), 'excerpt': str(row['text'])[:300]}
        sources.append(source)
    value = payload.get('value')
    preview = json.dumps(value, ensure_ascii=False)
    direct = forwarded(events, event['id'])
    matches = text_matches(value, docs) if direct else []
    return {'function_ref': ref, 'direct_program_return': direct, 'return_matches': matches,
            'return_kind': event.get('returns_kind'),
            'return_keys': event.get('returns_keys'), 'program_value_preview': preview[:600],
            'preview_truncated': len(preview) > 600, 'sources': sources}


def detail(root, pulse, checkpoint, calls):
    episode = checkpoint['episode_id']
    trajectory = checkpoint['run_id']
    result = {'episode': episode, 'request': checkpoint['user_message'], 'calls': calls}
    store_row = pulse.execute("SELECT data FROM trajectory_event WHERE run_id=? AND kind='supervision.turn.opened' ORDER BY event_seq LIMIT 1", (trajectory,)).fetchone()
    if not store_row:
        return result
    sid = Path(json.loads(store_row[0]).get('store', '')).name
    if not re.fullmatch('[0-9a-f]{32}', sid):
        return result
    store = root / 'data/spill/supervision' / sid
    docs, notes = output_documents(root, store)
    result.update(documents=list(docs), notes=notes)
    # Candidate documents are bound again by the IBL run id, call id and immutable ref.
    refs = pulse.execute("SELECT data FROM trajectory_event WHERE run_id=? AND event_seq>? AND kind='context.result_projected' ORDER BY event_seq", (trajectory, checkpoint['event_seq']))
    for entry in refs:
        key = json.loads(entry[0]).get('evidence_id', '')
        if not HEX.fullmatch(key):
            continue
        file = store / (key + '.txt')
        try:
            raw = original_text(file)
            payload = json.loads(raw)
            if not isinstance(payload, dict) or (payload.get('resume') or {}).get('run_id') != calls[0]['run_id']:
                continue
            if digest(raw) != key and evidence_integrity(store, key, raw)[0] != 'verified':
                notes.append(f'결과 지문 미확인: {key}')
                continue
            for call in calls:
                observed = inspect_call(payload, call, docs)
                if observed:
                    call.update(observed, result_ref=key, result_path=str(file))
            if all(c.get('result_ref') for c in calls):
                break
        except (OSError, ValueError, KeyError, TypeError) as error:
            notes.append(f'{key}: {error}')
    return result


def review(root, history, pulse, revision, episode=None, limit=10, offset=0):
    by_run = defaultdict(list)
    for row in history.execute('SELECT * FROM function_calls WHERE revision=? ORDER BY rowid DESC', (revision,)):
        by_run[row['run_id']].append({k: row[k] for k in ('run_id', 'call_id', 'function_id', 'revision', 'success', 'source_complete')})
    query = '''SELECT t.run_id,t.episode_id,t.event_seq,t.data,e.user_message
               FROM trajectory_event t LEFT JOIN episode_log e ON e.id=t.episode_id AND e.run_id=t.run_id
               WHERE t.kind='ibl.checkpoint' '''
    params = ()
    if episode is not None:
        query += ' AND t.episode_id=?'
        params = (episode,)
    found, linked = [], set()
    for row in pulse.execute(query + ' ORDER BY t.episode_id DESC,t.event_seq DESC', params) if by_run else ():
        run = (json.loads(row['data']).get('resume') or {}).get('run_id')
        if run in by_run and run not in linked:
            found.append((row, by_run[run]))
            linked.add(run)
    if episode is None:
        found.extend((None, calls) for run, calls in by_run.items() if run not in linked)
    items = []
    for row, calls in found[offset:offset + limit]:
        item = detail(root, pulse, row, calls) if row else {'episode': None, 'calls': calls}
        for call in calls:
            matched = call.get('return_matches') or any(s['matches'] for s in call.get('sources', []))
            call['artifact_evidence'] = '대조 대목 있음' if matched else '미확인'
        items.append(item)
    return {'revision': revision, 'matching_runs': len(found), 'offset': offset,
            'next_offset': offset + limit if offset + limit < len(found) else None, 'items': items}


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog='결과에는 실행 당시 영수증, 프로그램 반환값 참조, 저장 응답과 그 응답이 연결한 outputs 텍스트 파일의 현재 대목이 포함됩니다. 주소·제목 일치는 인용 판단의 단서입니다.')
    parser.add_argument('revision', help='관용구 detail에 표시된 전체 revision')
    parser.add_argument('--episode', type=int, help='특정 업무만 조회')
    parser.add_argument('--limit', type=int, default=10, help='한 번에 자세히 볼 실행 수 (기본 10)')
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--root', type=Path, default=ROOT, help='기록이 보관된 개발용 저장소')
    args = parser.parse_args()
    if not HEX.fullmatch(args.revision) or args.limit < 1 or args.offset < 0:
        parser.error('전체 64자리 소문자 판본, 양수 limit, 0 이상 offset이 필요합니다.')
    root = args.root.resolve()
    try:
        with open_db(root / 'data/capability_history.db') as history, open_db(root / 'data/world_pulse.db') as pulse:
            result = review(root, history, pulse, args.revision, args.episode, args.limit, args.offset)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, sqlite3.Error) as error:
        parser.exit(1, f'기록을 읽을 수 없습니다: {error}\n')


if __name__ == '__main__':
    main()
