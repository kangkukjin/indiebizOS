"""범용 등록 스크립트 HTML뽑기·JSON훑기·글도구 — 말없이 다른 값을 주지 않는지."""
import boot_paths  # noqa: F401
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

SCRIPTS = Path(__file__).resolve().parents[1] / 'data/scripts'
NAMES = ('HTML뽑기', 'JSON훑기', '글도구')


def call(name, ok=True, **args):
    done = subprocess.run([sys.executable, str(SCRIPTS / f'{name}.py')], input=json.dumps(args),
                          text=True, capture_output=True, check=False)
    out = json.loads(done.stdout)
    assert (done.returncode == 0) is ok and (out.get('success', True) is not False) is ok, (out, done.stderr)
    return out if ok else out['error']


# ---------------------------------------------------------------- HTML뽑기

PAGE = ('<title>제목</title><!-- 주석 --><h2 class="a b" id=x>가&amp;나&#x27; <b>다</b></h2>'
        '<template>{"숨은":1}</template><style>p{}</style><script>s("<b>")</script>'
        '<table><caption>표</caption><tr><th>a<th>b<tr><td>1<td>2<table><tr><td>안</table></table>'
        '<a href="/x?a=1&amp;b=2">링<i>크</i></a><a name=q>자리</a>')


def test_html_text_leaves_out_comment_template_script():
    assert call('HTML뽑기', html=PAGE, op='text')['text'] == "제목 가&나' 다 표 a b 1 2 안 링 크 자리"
    assert call('HTML뽑기', html=PAGE, op='text', selector='h2', sep='')['text'] == "가&나'다"


def test_html_unclosed_cells_are_siblings_and_nested_table_is_separate():
    outer, inner = call('HTML뽑기', html=PAGE, op='tables')['items']
    assert outer == {'caption': '표', 'columns': ['a', 'b'], 'rows': [['1', '2 안']], 'merged': False}
    assert inner['columns'] == [] and inner['rows'] == [['안']]
    assert call('HTML뽑기', html='<table><tr><td colspan=2>x</table>', op='tables')['items'][0]['merged'] is True


def test_html_links_and_select():
    assert call('HTML뽑기', html=PAGE, op='links')['items'] == [{'text': '링 크', 'href': '/x?a=1&b=2'}]
    got = call('HTML뽑기', html=PAGE, selector='h2', attrs=['id', 'class', '없음'])
    assert got['items'][0]['tag'] == 'h2' and got['items'][0]['attrs'] == {'id': 'x', 'class': 'a b', '없음': None}
    got = call('HTML뽑기', html='<p>1<p>2<p>3', selector='p', limit=2)
    assert [r['text'] for r in got['items']] == ['1', '2'] and got['total'] == 3


def test_html_cut_only_when_asked_and_marked():
    # 자른 html 을 다시 넘기면 행 수가 말없이 틀린다 — 기본은 온전해야 한다.
    page = '<table>' + '<tr><td>칸' * 3000 + '</table>'
    whole = call('HTML뽑기', html=page, selector='table')['items'][0]
    assert whole['cut'] == [] and len(call('HTML뽑기', html=whole['html'], selector='tr')['items']) == 3000
    row = call('HTML뽑기', html=f'<img src="{"A" * 9000}" alt=z>', selector='img', max_chars=100)['items'][0]
    assert len(row['attrs']['src']) == 100 and row['attrs']['alt'] == 'z' and row['cut'] == ['html', 'src']


def test_html_path_reads_korean_encoding(tmp_path):
    page = tmp_path / 'k.html'
    page.write_bytes('<meta charset="euc-kr"><p>한글 문서</p>'.encode('euc-kr'))
    assert call('HTML뽑기', path=str(page), selector='p')['items'][0]['text'] == '한글 문서'


def test_html_refusals_say_the_way():
    assert 'selector' in call('HTML뽑기', ok=False, html=PAGE)
    assert 'CSS' in call('HTML뽑기', ok=False, html=PAGE, selector='h2[')
    assert '하나' in call('HTML뽑기', ok=False, op='text')
    assert '.path' in call('HTML뽑기', ok=False, path='~turn/a.html', op='text')


# ---------------------------------------------------------------- JSON훑기

DATA = {'a': [{'b': 1}, {'b': '낱말', 'c': None}], '띄 움': {}, 'n': {'x.y': [True]}}


def test_json_shape_merges_list_elements():
    rows = {(r['path'], r['type']): r for r in call('JSON훑기', value=DATA)['items']}
    assert rows['a', 'list']['length'] == '2' and rows['a[]', 'object']['length'] == '1~2'
    assert rows['a[].b', 'number']['count'] == 1 and rows['a[].b', 'text']['sample'] == '낱말'
    assert rows['["띄 움"]', 'object']['length'] == '0'
    shallow = call('JSON훑기', value=DATA, depth=1)
    assert shallow['more'] is False and {r['path'] for r in shallow['items'] if r['more']} == {'a', 'n'}


def test_json_shape_groups_data_keys():
    rows = call('JSON훑기', value={str(i): {'v': i} for i in range(100)})['items']
    assert [(r['path'], r['count'], r['length']) for r in rows] == [
        ('', 1, '100'), ('.*', 100, '1'), ('.*.v', 100, None)]


def test_json_shape_groups_records_keyed_by_id_and_limits_from_the_top():
    users = {f'u{i}': {'name': 'x', 'age': i} for i in range(6)}
    got = call('JSON훑기', value={'users': users, 'box': {'a': {'x': 1}, 'b': {'y': 1}}})['items']
    assert [r['path'] for r in got if r['path'].startswith('users')] == ['users', 'users.*', 'users.*.name', 'users.*.age']
    assert got[1]['sample'] == 'u0, u1, u2, u3, u4, u5' and got[1]['length'] == '6'
    assert 'box.a.x' in [r['path'] for r in got]
    top = call('JSON훑기', value={'a': {'b': {'c': 1}}, 'z': 1}, limit=3)
    assert [r['path'] for r in top['items']] == ['', 'a', 'z'] and (top['total'], top['more']) == (5, True)


def test_json_leaves_keep_empty_containers_and_prefix():
    got = call('JSON훑기', value=DATA, op='leaves')
    assert [(r['path'], r['value']) for r in got['items']] == [
        ('a[0].b', 1), ('a[1].b', '낱말'), ('a[1].c', None), ('["띄 움"]', {}), ('n["x.y"][0]', True)]
    got = call('JSON훑기', value=DATA, op='leaves', prefix='a[1]')
    assert [r['path'] for r in got['items']] == ['a[1].b', 'a[1].c']
    got = call('JSON훑기', value=DATA, op='leaves', prefix='n["x.y"]')
    assert [r['path'] for r in got['items']] == ['n["x.y"][0]']
    got = call('JSON훑기', value=DATA, op='leaves', limit=2)
    assert len(got['items']) == 2 and got['total'] == 5 and got['more'] is True


def test_json_find_key_and_value():
    got = call('JSON훑기', value=DATA, op='find', pattern='^b$|낱')['items']
    assert [(r['path'], r['key'], r['hit']) for r in got] == [('a[0].b', 'b', 'key'), ('a[1].b', 'b', 'key')]
    got = call('JSON훑기', value=DATA, op='find', pattern='낱', on='value', max_chars=1)['items']
    assert (got[0]['value'], got[0]['cut'], got[0]['length']) == ('낱', True, 2)


def test_json_deep_and_jsonl(tmp_path):
    deep = 1
    for _ in range(400):
        deep = [deep]
    assert call('JSON훑기', value=deep, op='leaves')['items'][0]['path'] == '[0]' * 400
    lines = tmp_path / 'x.jsonl'
    lines.write_text('{"a":"줄\u2028바꿈"}\n\n{"a":2}\n', encoding='utf-8')
    assert [r['path'] for r in call('JSON훑기', path=str(lines), op='leaves')['items']] == ['[0].a', '[1].a']


def test_json_refusals():
    assert '자리가 없습니다' in call('JSON훑기', ok=False, value=DATA, prefix='a[9]')
    assert 'pattern' in call('JSON훑기', ok=False, value=DATA, op='find')


# ---------------------------------------------------------------- 글도구

@pytest.mark.parametrize('args, want', [
    ({'op': 'sha256', 'text': '가'}, hashlib.sha256('가'.encode()).hexdigest()),
    ({'op': 'md5', 'items': ['a', '']}, [hashlib.md5(b'a').hexdigest(), hashlib.md5(b'').hexdigest()]),
    ({'op': 'bytes', 'text': '가나'}, 6),
    ({'op': 'bytes', 'text': '가나', 'head': 5}, '가'),
    ({'op': 'quote', 'text': '가 /'}, '%EA%B0%80%20/'),
    ({'op': 'quote', 'text': 'a/b', 'safe': ''}, 'a%2Fb'),
    ({'op': 'unquote', 'text': '%EA%B0%80+'}, '가+'),
    ({'op': 'escape', 'text': '<a&'}, '&lt;a&amp;'),
    ({'op': 'unescape', 'items': ['&#x27;&nbsp;', '&amp;lt;']}, ["'\u00a0", '&lt;']),
    ({'op': 'b64encode', 'text': '가'}, '6rCA'),
    ({'op': 'b64decode', 'text': '6rCA'}, '가'),
    ({'op': 'b64decode', 'text': 'Pz8_'}, '???'),
    ({'op': 'normalize', 'text': '\u1100\u1161'}, '가'),
    ({'op': 'normalize', 'text': '가', 'form': 'NFD'}, '\u1100\u1161'),
    ({'op': 'int', 'text': 'ff', 'base': 16}, 255),
    ({'op': 'chr', 'code': 44032}, '가'),
    ({'op': 'chr', 'items': [65, 66]}, ['A', 'B']),
    ({'op': 'ord', 'text': '가'}, 44032),
    ({'op': 'yaml', 'text': 'd: 2026-01-02\nl: [1, x]\n1: k'}, {'d': '2026-01-02', 'l': [1, 'x'], '1': 'k'}),
])
def test_text_tools(args, want):
    assert call('글도구', **args) == {'value': want}


def test_text_tools_diff_and_path(tmp_path):
    got = call('글도구', op='diff', a='a\n- b\n', b='a\nc\nd\n')['value']
    assert (got['added'], got['removed'], got['same']) == (2, 1, False) and '-- b' in got['lines']
    assert call('글도구', op='diff', a='a', b='a')['value'] == {'lines': [], 'added': 0, 'removed': 0, 'same': True}
    blob = tmp_path / 'b.bin'
    blob.write_bytes(b'\xff\x00')
    assert call('글도구', op='bytes', path=str(blob)) == {'value': 2}
    assert 'UTF-8' in call('글도구', ok=False, op='yaml', path=str(blob))


def test_text_tools_refusals():
    assert 'items[1]' in call('글도구', ok=False, op='int', items=['1', 'x'])
    assert 'UTF-8' in call('글도구', ok=False, op='b64decode', text='/9j/')
    assert '하나' in call('글도구', ok=False, op='md5', text='a', items=['b'])


def test_token_counts_come_from_the_tokenizer():
    """글자 수 어림이 아니라 토크나이저의 수(2026-12-24). 어휘 파일이 없는 자리(새 복제본)에서는 받지 않고 건너뛴다."""
    pytest.importorskip('tiktoken')
    assert 'o200k_base' in call('글도구', ok=False, op='tokens', text='x', encoding='없는것')     # 받기 전에 이름부터 본다
    cache = SCRIPTS.parent / 'tiktoken_cache'
    if not cache.is_dir() or not any(cache.iterdir()):
        pytest.skip('어휘 파일이 아직 없다 — 처음 쓸 때 받는다')
    assert call('글도구', op='tokens', text='hello world')['value'] == 2
    many = call('글도구', op='tokens', items=['hello world', '', '<|endoftext|>'])['value']
    assert many[:2] == [2, 0] and many[2] > 1                # 표식 글자도 보통 글자로 센다


# ---------------------------------------------------------------- 등록 계약

@pytest.mark.parametrize('name', NAMES)
def test_registered_contract(name):
    from ibl_v2_adapters import validate_contract
    entry = yaml.safe_load((SCRIPTS / 'registry.yaml').read_text(encoding='utf-8'))[name]
    assert entry['file'] == f'{name}.py' and 'origin' not in entry
    validate_contract(entry['callable_contract'])
    assert entry['callable_contract']['effects'] == ['read_external']


@pytest.mark.parametrize('name, args, ok', [
    ('HTML뽑기', {'html': 'x', 'selector': 'p'}, True),
    ('HTML뽑기', {'html': 'x'}, False),
    ('HTML뽑기', {'html': 'x', 'path': 'y', 'op': 'text'}, False),
    ('JSON훑기', {'path': 'x'}, True),
    ('JSON훑기', {'path': 'x', 'op': 'find'}, False),
    ('글도구', {'op': 'chr', 'code': 1}, True),
    ('글도구', {'op': 'chr', 'text': '1'}, False),
    ('글도구', {'op': 'diff', 'a': '1'}, False),
    ('글도구', {'text': '1'}, False),
    ('글도구', {'op': 'tokens', 'text': '1', 'encoding': 'o200k_base'}, True),
    ('글도구', {'op': 'sha256', 'text': '1', 'encoding': 'o200k_base'}, False),
])
def test_contract_refuses_before_running(name, args, ok):
    from ibl_callable_contract import checked_values
    contract = yaml.safe_load((SCRIPTS / 'registry.yaml').read_text(encoding='utf-8'))[name]['callable_contract']
    if ok:
        checked_values(contract, args)
    else:
        with pytest.raises(ValueError):
            checked_values(contract, args)


# ---------------------------------------------------------------- 웹보내기

@pytest.fixture
def echo():
    """받은 요청을 JSON 으로 되돌려주는 임시 서버. /fail 은 422."""
    import http.server
    import threading

    class Echo(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get('Content-Length') or 0)).decode()
            seen = {'path': self.path, 'type': self.headers.get('Content-Type'), 'cookie': self.headers.get('Cookie'),
                    'key': self.headers.get('X-Key'), 'body': body}
            out = json.dumps(seen, ensure_ascii=False).encode() if self.path != '/plain' else ('가' * 50).encode()
            self.send_response(422 if self.path == '/fail' else 200)
            self.send_header('Content-Type', 'application/json; charset=utf-8' if self.path != '/plain' else 'text/plain; charset=utf-8')
            self.send_header('Set-Cookie', 'sid=abc; Path=/')
            self.send_header('Set-Cookie', 'lang=ko')
            self.send_header('Content-Length', str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Echo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{server.server_port}'
    server.shutdown()
    server.server_close()


def test_post_carries_one_body_headers_and_cookies(echo):
    sent = call('웹보내기', url=echo + '/검색?q=가 나', json={'q': '한글', 'n': [1, 2]}, headers={'X-Key': 'k'})
    assert sent['status'] == 200 and sent['ok'] and json.loads(sent['data']['body']) == {'q': '한글', 'n': [1, 2]}
    assert sent['data']['type'] == 'application/json' and sent['data']['key'] == 'k'
    assert sent['data']['path'] == '/%EA%B2%80%EC%83%89?q=%EA%B0%80%20%EB%82%98'
    # 같은 이름의 응답 머리말은 모두 남고, 받은 쿠키를 그대로 넘기면 세션이 이어진다.
    assert sent['cookies'] == {'sid': 'abc', 'lang': 'ko'} and sent['headers']['set-cookie'].count('\n') == 1
    form = call('웹보내기', url=echo + '/login', form={'id': '가', 'tag': ['a', 'b']}, cookies=sent['cookies'])
    assert form['data']['body'] == 'id=%EA%B0%80&tag=a&tag=b' and form['data']['cookie'] == 'sid=abc; lang=ko'
    assert form['data']['type'] == 'application/x-www-form-urlencoded'
    raw = call('웹보내기', url=echo + '/raw', text='query { a }', headers={'Content-Type': 'application/graphql'})
    assert raw['data']['body'] == 'query { a }' and raw['data']['type'] == 'application/graphql'


def test_post_reports_errors_and_cuts_without_hiding(echo):
    refused = call('웹보내기', url=echo + '/fail')
    assert refused['status'] == 422 and refused['ok'] is False                   # 4xx 는 관측이다
    cut = call('웹보내기', url=echo + '/plain', max_chars=10)
    assert cut['text'] == '가' * 10 and cut['text_chars'] == 50 and cut['truncated'] is True and cut['data'] is None
    assert cut['bytes'] == 150
    assert '하나만' in call('웹보내기', ok=False, url=echo + '/x', json=1, form={})
    assert 'http' in call('웹보내기', ok=False, url='ftp://x')
    assert '연결 실패' in call('웹보내기', ok=False, url='http://127.0.0.1:9/', timeout=2)
    assert '레코드' in call('웹보내기', ok=False, url=echo + '/x', headers='X: 1')


def test_post_is_registered_as_an_outward_write():
    from ibl_callable_contract import checked_values
    from ibl_v2_adapters import validate_contract
    entry = yaml.safe_load((SCRIPTS / 'registry.yaml').read_text(encoding='utf-8'))['웹보내기']
    assert entry['file'] == '웹보내기.py' and 'origin' not in entry
    contract = entry['callable_contract']
    validate_contract(contract)
    assert contract['effects'] == ['write_external']
    checked_values(contract, {'url': 'https://a.example/', 'json': {'a': 1}})
    for bad in ({'json': 1}, {'url': 'https://a.example/', 'json': 1, 'text': 'x'}, {'url': 'https://a.example/', 'timeout': 500}):
        with pytest.raises(ValueError):
            checked_values(contract, bad)
