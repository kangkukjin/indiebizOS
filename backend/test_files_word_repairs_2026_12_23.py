"""파일 찾기·검색·읽기의 막힘 수리(2026-12-23): 끝나는 순회, 고른 일부와 못 읽은 원천의 구별, 길을 말하는 거절."""
import importlib.util
import json
import subprocess
import zipfile
from pathlib import Path

import boot_paths  # noqa: F401
import pytest
from ibl_v2_adapters import _partial_message, decode_envelope
from ibl_v2_ir import Fault
from tool_context import ToolContext

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'data/packages/installed/tools/system_essentials'


def load(name):
    spec = importlib.util.spec_from_file_location(f'_files_word_{name}', PKG / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HANDLER, GREP = load('handler'), load('fs_grep')
LIST_ADAPTER = {'protocol': 'legacy-envelope', 'value_path': '/items'}


def tree(root, *names):
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('x')


def find(root, pattern, **params):
    return json.loads(HANDLER.execute({'path': str(root), 'pattern': pattern, **params},
                                      ToolContext(str(root), 'glob_files')))


def names(root, out):
    return [str(Path(row['path']).relative_to(root)) for row in out['items']]


def refusal(out):
    with pytest.raises(Fault) as exc:
        decode_envelope(out, LIST_ADAPTER)
    assert exc.value.code == 'PARTIAL_SOURCE'
    return str(exc.value)


def grep(root, pattern, **params):
    return json.loads(GREP.run({'path': str(root), 'pattern': pattern, **params}, str(root)))


# ---- file_find

def test_recursive_glob_does_not_follow_symlinks_but_a_named_step_does(tmp_path):
    tree(tmp_path, 'a/task_memory/하드웨어1/깊이/x.md', 'real/하드웨어2/y.md')
    (tmp_path / 'a/loop').symlink_to(tmp_path)
    (tmp_path / 'b').mkdir()
    (tmp_path / 'b/task_memory').symlink_to(tmp_path / 'real')
    out = find(tmp_path, '**/task_memory/하드웨어*/**/*.md')
    assert names(tmp_path, out) == ['a/task_memory/하드웨어1/깊이/x.md', 'b/task_memory/하드웨어2/y.md']
    assert out['truncated'] is False and '심볼릭 링크 폴더' in out['excluded'] and 'a/loop' in out['excluded']


def test_step_pattern_stays_on_its_level_and_says_how_to_widen(tmp_path):
    tree(tmp_path, 'one/x.sqlite', 'one/two/x.sqlite')
    assert names(tmp_path, find(tmp_path, '*/x.sqlite')) == ['one/x.sqlite']
    assert names(tmp_path, find(tmp_path, '**/x.sqlite')) == ['one/two/x.sqlite', 'one/x.sqlite']
    assert names(tmp_path, find(tmp_path, 'one/**/*.sqlite')) == ['one/two/x.sqlite', 'one/x.sqlite']
    assert '`**/`' in find(tmp_path, 'two/x.sqlite')['warning']


@pytest.mark.parametrize('pattern', ['*.md', '**/*.md', 'd/*.md'])
def test_time_budget_is_an_honest_refusal_even_with_no_match(tmp_path, monkeypatch, pattern):
    tree(tmp_path, 'd/a.md')
    monkeypatch.setattr(HANDLER._fs_find, 'FIND_DEADLINE_S', -1)
    out = find(tmp_path, pattern)
    assert out['items'] == [] and out['truncated'] and not out['total_complete']
    assert '시간 예산' in refusal(out) and 'path 를 더 깊은 폴더로' in refusal(out)


def test_explicit_limit_is_a_selection_and_no_limit_is_every_match(tmp_path):
    tree(tmp_path, *(f'f{i:03}.md' for i in range(201)))
    chosen = find(tmp_path, '*.md', limit=5)
    rows, evidence = decode_envelope(chosen, LIST_ADAPTER)
    assert len(rows) == 5 and evidence['bounded'][0]['reason'] == 'limit'
    assert find(tmp_path, '*.md', limit=201)['truncated'] is False   # 딱 맞으면 잘린 것이 아니다
    whole = find(tmp_path, '*.md')      # 적지 않으면 맞는 것 전부다 — 옛 기본 200 은 여기서 거절했다(2026-12-24)
    assert len(whole['items']) == 201 and whole['truncated'] is False and whole['truncations'] == []


def test_pruned_folder_is_reported_and_opens_when_named(tmp_path):
    tree(tmp_path, 'pkg/__pycache__/m.pyc', 'node_modules/lib/m.pyc')
    out = find(tmp_path, '*.pyc')
    assert out['items'] == [] and '__pycache__' in out['warning'] and '__pycache__' in out['excluded']
    assert len(find(tmp_path / 'pkg/__pycache__', '*.pyc')['items']) == 1
    assert names(tmp_path, find(tmp_path, '**/__pycache__/*.pyc')) == ['pkg/__pycache__/m.pyc']


# ---- grep

@pytest.mark.parametrize('use_rg', [True, False])
@pytest.mark.parametrize('pattern', ['TODO', '할일'])
def test_grep_default_count_is_a_selection_and_exact_fit_is_complete(tmp_path, monkeypatch, use_rg, pattern):
    if not use_rg:
        monkeypatch.setattr(GREP, '_RG_BIN', None)
    (tmp_path / 'a.txt').write_text((pattern + '\n') * 101)
    default = grep(tmp_path, pattern)
    # 적지 않았을 때의 100건은 이 낱말이 약속한 표본이다. 더 있다는 것은 truncated 가 말한다(2026-12-24).
    assert default['truncations'][0]['scope'] == 'selection' and default['truncations'][0]['reason'] == 'limit'
    assert len(default['items']) == 100 and default['truncated'] is True
    assert grep(tmp_path, pattern, limit=100)['truncations'][0]['scope'] == 'selection'
    assert grep(tmp_path, pattern, limit=101)['truncated'] is False
    count = grep(tmp_path, pattern, output_mode='count')
    assert count['items'][0]['매칭 수'] == 101 and count['truncated'] is False


def test_grep_size_cap_keeps_its_own_reason(tmp_path):
    (tmp_path / 'a.txt').write_text(('TODO ' + 'x' * 480 + '\n') * 200)
    out = grep(tmp_path, 'TODO', limit=150)
    assert out['truncations'][0]['reason'] == '결과 글자 상한' and 'output_mode' in out['warning']


@pytest.mark.parametrize('pattern', ['TODO', '할일'])
def test_brace_file_pattern_works_for_korean_and_ascii(tmp_path, pattern):
    for name in ('a.md', 'd/b.html', 'c.txt'):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(pattern)
    out = grep(tmp_path, pattern, file_pattern='*.{md,html}')
    assert sorted(row['파일'] for row in out['items']) == ['a.md', 'd/b.html']


def test_ignored_and_hidden_places_are_named_and_can_be_included(tmp_path):
    if not GREP._RG_BIN:
        pytest.skip('ripgrep unavailable')
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    (tmp_path / '.gitignore').write_text('outputs/\n')
    for name in ('a.py', 'outputs/b.py', '.claude/c.py', 'node_modules/d.py'):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text('TODO')
    out = grep(tmp_path, 'TODO')
    assert [row['파일'] for row in out['items']] == ['a.py']
    assert all(word in out['excluded'] for word in ('.gitignore 대상 폴더', 'outputs', '.claude', 'include_ignored:true'))
    assert len(grep(tmp_path / 'outputs', 'TODO')['items']) == 1
    for pattern in ('TODO', 'TODO|할일'):   # 두 검색 길의 모집단이 같다
        whole = grep(tmp_path, pattern, include_ignored=True)
        assert sorted(row['파일'] for row in whole['items']) == ['.claude/c.py', 'a.py', 'outputs/b.py']


def test_korean_count_does_not_change_when_candidates_are_narrowed(tmp_path, monkeypatch):
    (tmp_path / 'u.txt').write_bytes('할일 하나\r\n둘 할일\r\n'.encode())
    (tmp_path / 'k.txt').write_bytes('옛 할일\n'.encode('cp949'))
    (tmp_path / 'n.txt').write_text('없음')
    for pattern in ('할일', '할일$', r'(?<=옛 )할일', '[[할]일'):
        fast = grep(tmp_path, pattern, output_mode='count')['items']
        with monkeypatch.context() as patch:
            patch.setattr(GREP, '_rg_candidates', lambda *args: None)
            assert fast == grep(tmp_path, pattern, output_mode='count')['items'], pattern


def test_korean_search_does_not_follow_symlink_loops(tmp_path):
    (tmp_path / 'd').mkdir()
    (tmp_path / 'd/a.txt').write_text('할일')
    (tmp_path / 'd/loop').symlink_to(tmp_path)
    assert len(grep(tmp_path, '할일')['items']) == 1


# ---- read

def read(root, name, **params):
    return json.loads(HANDLER.execute({'path': str(root / name), 'blocks': True, **params},
                                      ToolContext(str(root), 'read_op')))


def test_read_refusals_name_the_next_word(tmp_path):
    (tmp_path / 'bad.json').write_text('not json {')
    (tmp_path / 'a.jpg').write_bytes(b'\xff\xd8\xff\xe0')
    (tmp_path / 'old.txt').write_bytes('옛 글'.encode('cp949'))
    with zipfile.ZipFile(tmp_path / 'a.zip', 'w') as archive:
        archive.writestr('한글.txt', '가' * 50)
    (tmp_path / 'b.zip').write_bytes(b'PK\xff\xfe')
    assert '[self:list]' in read(tmp_path, '')['error']
    assert 'format:"text"' in read(tmp_path, 'bad.json')['error']
    assert read(tmp_path, 'bad.json', format='text')['message'] == 'not json {'
    assert '[engines:image_read]' in read(tmp_path, 'a.jpg')['error']
    assert '압축' in read(tmp_path, 'b.zip')['error']
    assert '[self:grep]' in read(tmp_path, 'old.txt')['error']
    assert grep(tmp_path / 'old.txt', '.')['items'][0]['내용'] == '옛 글'


def test_large_text_refusal_gives_the_range_that_returns_everything(tmp_path):
    (tmp_path / 'big.txt').write_text('abcdefghi\n' * 120_000)
    out = read(tmp_path, 'big.txt')
    assert 'offset:0, limit:120000' in _partial_message(out, {})
    whole = read(tmp_path, 'big.txt', offset=0, limit=120_000)
    assert len(whole['message']) == 1_200_000 and not whole.get('truncated')


def test_pdf_gap_note_gives_usable_pages_within_the_shown_length():
    note = load('office_ops')._pdf_gap_note
    shown = _partial_message({'warning': note([2, 4, 8, 10, 12, 24], range(1, 25))}, {})
    assert 'pages:"1,3,5-7,9,11,13-23"' in shown and '$error.partial.text' in shown
    assert 'pages:' not in note([1], [1])
    many = note(list(range(2, 200, 2)), range(1, 200))
    assert 'pages:' not in many and '$error.partial.text' in many[:200]


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))
