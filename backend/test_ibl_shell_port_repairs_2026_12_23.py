"""지난 턴의 셸·Python 일 70건을 IBL로 옮겨 본 실험에서 드러난 식 쪽 결함의 수리(2026-12-23).

가장 무거운 둘은 **말없이 다른 값**이었다: 함수에 넘긴 `a & b`가 겹치는 원소가 아니라 두 값의 목록이 됐고,
자모가 풀린 한글(맥의 파일 이름)을 일부 메서드·정규식이 합쳐진 글자로 바꿔 돌려줬다.
"""
import boot_paths  # noqa: F401
import json
import re
import unicodedata

import pytest

from common.expression_ir import Fault
from test_ibl_python_notation import plain, run


def value(expression, inputs=None):
    try:
        result = run(f'return {expression}', inputs or {})
    except Fault as fault:
        return False, str(fault)
    if result.get('success'):
        return True, plain(result['value'])
    return False, str(result.get('error') or '') + str(result.get('diagnostic') or '')


# ── `&`는 실행을 나란히 돌린다 — 값끼리는 거절(2026-12-24 언어 개정) ──────

@pytest.mark.parametrize('expression', [
    'len($a.keys() & $b.keys())',       # 파이썬은 1(겹치는 키), 고치기 전에는 말없이 2
    '$a.keys() & $b.keys()',
    'set($xs) & set($ys)',
    'sorted($xs & $ys)',
    'len($xs & $ys)',
    '$xs & $ys',                        # 값 둘의 묶음 — 이제 [a, b]로 쓴다
    '[1, 2] & [2, 3]',
    'sorted($xs) & sorted($ys)',
    '1 & 2',
    '($n > 1) & ($n < 9)',
])
def test_parallel_with_nothing_to_run_is_refused_with_the_ways(expression):
    """값끼리의 `&`는 파이썬에서 뜻이 따로 있다(둘 다 참·비트·집합의 겹침). 그 꼴을 하나씩 골라 막던 규칙은
    새 꼴마다 샜고, 넓히면 멀쩡한 문장을 깼다 — 가지에 실행이 하나도 없으면 꼴을 묻지 않고 거절한다."""
    ok, got = value(expression, {'a': {'x': 1, 'y': 2}, 'b': {'x': 3, 'z': 4}, 'xs': [1, 2], 'ys': [2, 3], 'n': 5})
    assert not ok, got
    assert '[a, b]' in got and 'intersection(a, b)' in got and 'and' in got


def test_the_ways_the_refusal_names_stand():
    inputs = {'a': {'x': 1, 'y': 2}, 'b': {'x': 3, 'z': 4}, 'xs': [1, 2], 'ys': [2, 3], 'n': 5}
    assert value('[$xs, $ys]', inputs) == (True, [[1, 2], [2, 3]])
    assert value('intersection(list($a.keys()), list($b.keys()))', inputs) == (True, ['x'])
    assert value('$n > 1 and $n < 9', inputs) == (True, True)


# ── 원문 조각은 원문 그대로 ──────────────────────────────────────────

SAMPLES = ['한글 파일.txt\n둘째 줄\r\n셋째', '  가나 다라  마바 ', '값=하나;값=둘', 'a한b글c', '표.tar.gz', 'é와 ñ 그리고 한글']
CUTS = [
    '$s.splitlines()', '$s.partition("=")', '$s.rpartition(".")', '$s.rsplit(".", 1)', '$s.rsplit()',
    '$s.rsplit(None, 1)', '$s.removeprefix("한글")', '$s.removesuffix("gz")', '$s.title()', '$s.capitalize()',
    '$s.swapcase()', '$s.zfill(30)', '$s.center(40, "*")', '$s.ljust(30)', '$s.rjust(30, "-")',
    're.findall("[가-힣]+", $s)', 're.findall("(.)=(.)", $s)', 're.split("[ ;.]", $s)', 're.split("([ ;.])", $s, 1)',
    're.sub("[ ;]", "_", $s)', 're.sub("x*", "-", $s)', '[m[0] for m in re.finditer("[가-힣]+", $s)]',
    '[m.groups() for m in re.finditer("([가-힣]+)\\\\.(\\\\w+)", $s)]',
]


@pytest.mark.parametrize('expression', CUTS)
def test_decomposed_text_comes_back_as_it_was_stored(expression):
    for sample in SAMPLES:
        loose, tight = unicodedata.normalize('NFD', sample), unicodedata.normalize('NFC', sample)
        ok, got = value(expression, {'s': loose})
        assert ok, got
        assert value(expression, {'s': tight}) == (True, json.loads(unicodedata.normalize('NFC', json.dumps(got, ensure_ascii=False))))
        shown = json.dumps(got, ensure_ascii=False)
        assert unicodedata.normalize('NFD', shown) == shown, f'{expression}: 합쳐진 글자로 바뀌었다 {shown[:80]}'


@pytest.mark.parametrize('expression, python', [
    ('re.findall("(.)=(.)", $s)', lambda s: [list(x) for x in re.findall('(.)=(.)', s)]),
    ('re.split("([ ;.])", $s, 1)', lambda s: re.split('([ ;.])', s, maxsplit=1)),
    ('re.sub("x*", "-", $s)', lambda s: re.sub('x*', '-', s)),
    ('re.sub("(값)=", "\\\\1:", $s, 1)', lambda s: re.sub('(값)=', '\\1:', s, count=1)),
    ('re.split("", $s)', lambda s: re.split('', s)),
    ('$s.rsplit(None, 1)', lambda s: s.rsplit(None, 1)),
    ('$s.splitlines()', lambda s: s.splitlines()),
])
def test_decomposed_text_cuts_where_python_cuts(expression, python):
    for sample in SAMPLES:
        ok, got = value(expression, {'s': unicodedata.normalize('NFD', sample)})
        assert ok, got
        assert json.loads(unicodedata.normalize('NFC', json.dumps(got, ensure_ascii=False))) == \
            python(unicodedata.normalize('NFC', sample))


# ── 파이썬과 같은 꼴 ─────────────────────────────────────────────────

@pytest.mark.parametrize('expression, expected', [
    ('int("ff", 16)', 255), ('int("0b101", 0)', 5), ('int(" 12 ", 10)', 12),
    ('"abcabc".find("b", 2)', 4), ('"abcabc".rfind("b", 0, 3)', 1), ('"abcabc".find("z", 2)', -1),
    ('re.search("bc", "abcd").span()', [1, 3]),
    ('re.findall("^a.b", "a\\nb", re.M + re.S)', ['a\nb']),
])
def test_python_forms_give_python_values(expression, expected):
    assert value(expression) == (True, expected)


def test_text_that_is_not_a_number_in_that_base_is_refused():
    ok, got = value('int("zz", 16)')
    assert not ok and '16진수' in got


# ── 거절문이 길을 말한다 ─────────────────────────────────────────────

@pytest.mark.parametrize('expression, way', [
    ('[x for x in ["ab", "cd"] if re.search("a", x)]', 're.search(패턴, $글) != null'),
    ('filter(["ab", "cd"], lambda x: re.search("a", x))', 're.search(패턴, $글) != null'),
    ('[m[1].upper() for m in re.finditer("(a)|b", "ab")]', 'coalesce($값, 기본값)'),
    ('re.findall("a", "a", re.M|re.S)', 're.M + re.S'),
    ('$i = 1; f"{$i} {" ".join(["a"])}"', '안쪽은 작은따옴표'),
])
def test_refusal_names_the_form_that_works(expression, way):
    ok, got = value(expression) if ';' not in expression else _program(expression)
    assert not ok, got
    assert way in got


def _program(source):
    try:
        result = run(source.replace('; ', '\n', 1).rsplit('\n', 1)[0] + '\nreturn ' + source.rsplit('; ', 1)[1], {})
    except Fault as fault:
        return False, str(fault)
    return bool(result.get('success')), str(result.get('error') or '') + str(result.get('diagnostic') or '')


def test_cutting_the_head_of_every_line_does_not_spend_the_step_budget():
    """줄마다 앞 150자를 자르는 고리 — 자른 글자마다 한 걸음이면 7천 줄에서 100만 걸음을 넘겼다."""
    text = '\n'.join('가나다라마바사' * 30 for _ in range(8000))
    ok, got = value('len([line[:150] for line in $t.splitlines()])', {'t': text})
    assert (ok, got) == (True, 8000)


# ── 식에 쓴 파이썬 모듈 이름 → 등록 부품 ─────────────────────────────

def _script_forms():
    """거절문이 댄 `[self:script]{id:"이름",args:{…}}`를 전부 — (이름, 인자 글)."""
    from common.expression_modules import OTHER_MODULES
    found = set()
    for hint in OTHER_MODULES.values():
        for start in [m.end() for m in re.finditer(r'\[self:script\]\{id:"', hint)]:
            name = hint[start:hint.index('"', start)]
            if 'args:{' not in hint[start:start + len(name) + 8]:
                continue
            opened = hint.index('args:{', start) + 5
            depth, at = 0, opened
            while True:
                depth += {'{': 1, '}': -1}.get(hint[at], 0)
                at += 1
                if not depth:
                    break
            found.add((name, hint[opened:at]))
    return sorted(found)


@pytest.mark.parametrize('name, args', _script_forms())
def test_the_registered_part_a_refusal_names_runs(name, args, tmp_path):
    """hashlib·html·base64 … 를 식에 쓰면 거절문이 등록 스크립트를 댄다 — 그 이름·op·인자가 실제로 서야 한다."""
    import subprocess
    import sys
    import zipfile
    from pathlib import Path
    packed = tmp_path / 'a.zip'
    with zipfile.ZipFile(packed, 'w') as z:
        z.writestr('a.txt', 'a')
    sample = {'글': '<a href="/x">가&amp;나</a>', '앞': 'a\nb', '뒤': 'a\nc', '경로': str(packed)}
    as_json = re.sub(r'([{,])(\w+):', r'\1"\2":', args)
    as_json = re.sub(r'\$([가-힣]+)', lambda m: json.dumps(sample[m[1]]), as_json)
    script = Path(__file__).resolve().parents[1] / 'data/scripts' / f'{name}.py'
    done = subprocess.run([sys.executable, str(script)], input=as_json, text=True, capture_output=True, check=False)
    assert done.returncode == 0, (as_json, done.stdout[-300:], done.stderr[-300:])
    assert json.loads(done.stdout).get('success', True) is not False, done.stdout[-300:]


def test_a_python_module_name_gets_the_bridge_not_a_lookalike_builtin():
    """hashlib 에 '비슷한 내장 함수: has'를 권하던 자리 — 표에 없는 모듈은 라이브러리 호출 스크립트와 가이드를 댄다."""
    ok, got = value('shlex.split("a b")')
    assert not ok and 'python_libraries' in got and 'shell_to_ibl.md' in got and '비슷한' not in got
    ok, got = value('hashlib.sha256("a")')
    assert not ok and '글도구' in got


# ── 한글이 든 주소도 내려받는다 ──────────────────────────────────────

def test_download_sends_a_korean_address_and_keeps_the_korean_file_name(tmp_path):
    """[sense:http]는 열리는데 [self:download]는 'ascii' codec 오류로 실패하던 주소."""
    import functools
    import http.server
    import threading
    from ibl_exec_output import _output_download
    served = tmp_path / 'srv'
    served.mkdir()
    (served / '한글 파일.txt').write_text('안녕')
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(served))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        out = _output_download(f'http://127.0.0.1:{server.server_port}/한글 파일.txt', {'save_dir': str(tmp_path)}, '')
    finally:
        server.shutdown()
        server.server_close()
    assert out.get('ok'), out
    assert out['path'].endswith('한글 파일.txt') and (tmp_path / '한글 파일.txt').read_text() == '안녕'


def test_download_passes_headers_and_names_them_when_refused(tmp_path):
    """Referer 를 보고 내주는 그림 서버 — 머리말을 못 실어 셸의 curl -H 로 나갔다(2026-12-24)."""
    import http.server
    import threading
    from ibl_exec_output import _output_download

    class Gate(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            ok = self.headers.get('Referer') == 'https://shop.example/' and 'Mozilla' in self.headers.get('User-Agent', '')
            body = b'img' if ok else b'no'
            self.send_response(200 if ok else 403)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Gate)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{server.server_port}/a.jpg'
    try:
        bare = _output_download(url, {'path': str(tmp_path / 'bare.jpg')}, '')
        sent = _output_download(url, {'path': str(tmp_path / 'a.jpg'), 'headers': {'Referer': 'https://shop.example/'}}, '')
        wrong = _output_download(url, {'path': str(tmp_path / 'w.jpg'), 'headers': 'Referer: x'}, '')
    finally:
        server.shutdown()
        server.server_close()
    assert '403' in bare['error'] and 'headers' in bare['error'], bare
    assert not (tmp_path / 'bare.jpg').exists()
    assert sent.get('ok') and (tmp_path / 'a.jpg').read_bytes() == b'img', sent
    assert '레코드' in wrong['error'], wrong


def test_download_declares_the_headers_it_reads():
    from ibl_v2_adapters import load_registry
    from ibl_v2_compile import compile_program
    source = 'return [self:download]{url:"https://a.example/a.jpg", path:"~turn/a.jpg", headers:{Referer:"https://a.example/"}}'
    issues = compile_program(source, load_registry()).report()['issues']
    assert not [i for i in issues if i['code'] == 'UNKNOWN_ARGUMENT'], issues


def test_sendable_url_leaves_an_encoded_address_alone():
    from runtime_utils import sendable_url
    assert sendable_url('https://a.example/x%20y?q=%EA%B0%80') == 'https://a.example/x%20y?q=%EA%B0%80'
    assert sendable_url('https://a.example/가 나?q=다') == 'https://a.example/%EA%B0%80%20%EB%82%98?q=%EB%8B%A4'
