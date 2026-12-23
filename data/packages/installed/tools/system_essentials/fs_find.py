"""파일 찾기 하부 — 바운드 순회 + 중괄호 확장. handler.execute 의 file_find 와 fs_grep 이 쓴다.

2026-08-29 분리: handler.py 가 1500줄 규칙을 넘겨(1526줄) 게이트가 커밋을 막았다.
파일 계열 형제(fs_grep·fs_edit·fs_meta)와 같은 자리에 찾기의 하부를 둔다 —
handler 에는 분기와 봉투만 남기고, "어떻게 훑는가"는 여기가 안다.
"""
import fnmatch
import hashlib
import os
import re
import stat as stat_mode
import time
import unicodedata
from datetime import datetime
from runtime_utils import expand_body_path

# 무경계 재귀 glob 방지 — 매 호출 홈 전체(node_modules·캐시)를 색인 없이 stat 하던 게
# 타임아웃 원인. 절대-dead 가지치기 + 시간 예산으로 바운드.
# ★ 절대-dead 목록은 file_index(포식 substrate)와 *공유* — fs_query 와 같은 단일 출처라
#   드리프트 없음. path-substring 판정이라 ~/Library 통째가 아니라 캐시류만 쳐냄(iCloud 보존).
try:
    from file_index import ABSOLUTE_DEAD_SUBSTR as DEAD_SUBSTR
except Exception:  # import 경로 미확보 시 폴백(동일 내용)
    DEAD_SUBSTR = (
        "/System/", "/Applications/", "/Library/Caches/",
        "/Library/Application Support/", "/Library/Containers/",
        "/Library/Group Containers/", "/node_modules/", "/.Trash", ".app/",
        "/__pycache__/", "/site-packages/", "/.venv/", "/venv/",
        "/.git/", "/DerivedData/", "/.gradle/", "/.cargo/", "/.npm/",
    )
FIND_DEADLINE_S = 25.0  # 엔진 타임아웃 전에 부분결과라도 반환


def is_dead_dir(path, scope=""):
    """절대-dead(설치트리·캐시) 디렉토리면 True — 훑기가 안 들어감.

    scope 는 호출자가 이름을 대고 들어온 폴더다. 그 폴더가 이미 가진 조각으로는 판정하지 않는다 —
    `path:".../__pycache__"` 처럼 스스로 고른 곳의 하위를 말없이 비우지 않기 위해서다.
    """
    p, inside = path.rstrip("/") + "/", scope.rstrip("/") + "/"
    return any(n in p and n not in inside for n in DEAD_SUBSTR)


def expand_braces(pat: str) -> list:
    """`**/*.{tsx,css}` → [`**/*.tsx`, `**/*.css`]. 중첩·복수 그룹은 재귀로 푼다.

    glob/fnmatch 는 중괄호를 리터럴로 취급해 0건이 됐다(2026-08-29 마찰 ①).
    """
    m = re.search(r"\{([^{}]*)\}", pat)
    if not m or "," not in m.group(1):
        return [pat]
    head, tail = pat[:m.start()], pat[m.end():]
    out = []
    for alt in m.group(1).split(","):
        out.extend(expand_braces(head + alt + tail))
    return out


class Skips:
    """들어가지 않은 자리의 기록 — 까닭별 개수와 보기 몇 개. 빼는 것은 되지만 말없이 빼지는 않는다."""

    def __init__(self, root):
        self.root, self.seen, self.timed_out = root, {}, False

    def add(self, reason, path):
        row = self.seen.setdefault(reason, [0, []])
        row[0] += 1
        if len(row[1]) < 3:
            name = os.path.relpath(path, self.root)
            row[1].append(name if len(name) <= 60 else "…/" + "/".join(name.split("/")[-2:])[-56:])

    def text(self):
        return " · ".join(f"{reason} {count}곳(예: {', '.join(names)})"
                          for reason, (count, names) in self.seen.items())


def walk_matches(root, pattern, skips, *, deadline, prune=None, fold=True,
                 dot_files=True, dot_dirs=False):
    """글롭 하나를 폴더마다 한 번씩만 훑어 맞는 경로를 낸다. file_find 와 grep 의 Python 길이 같이 쓴다.

    `**` 는 심볼릭 링크·숨김·prune 폴더로 들어가지 않는다(glob.glob 은 링크를 따라가 끝나지 않았다).
    패턴이 이름을 댄 단계(`task_memory/하드웨어*`)는 들어간다 — 단계 수가 유한하다.
    들어가지 않은 자리와 시간 초과는 skips 에 남는다.
    """
    prune = prune or (lambda path, scope, named: not named and is_dead_dir(path, scope))
    parts = [part for part in pattern.split("/") if part not in ("", ".")]
    base = "/" if pattern.startswith("/") else root
    while len(parts) > 1 and not re.search(r"[*?\[]", parts[0]):
        base = os.path.join(base, parts.pop(0))
    parts = [part for i, part in enumerate(parts) if part != "**" or parts[i - 1:i] != ["**"]]
    base = os.path.abspath(base)
    if not parts or not os.path.isdir(base):
        return
    last = len(parts) - 1

    def norm(name):
        name = unicodedata.normalize("NFC", name)   # macOS 파일명은 NFD 일 수 있다
        return name.lower() if fold else name

    tests = [None if part == "**" else re.compile(fnmatch.translate(norm(part))) for part in parts]

    def reach(i):   # `**` 는 0단계도 되므로 다음 조각까지 함께 기다린다
        return {i} | (reach(i + 1) if parts[i] == "**" and i < last else set())

    stack = [(base, reach(0), base)]
    while stack:
        folder, waiting, scope = stack.pop()
        if time.time() > deadline:
            skips.timed_out = True
            return
        try:
            with os.scandir(folder) as found:
                entries = sorted(found, key=lambda entry: entry.name)
        except FileNotFoundError:
            continue        # 훑는 사이 사라진 폴더
        except OSError:
            if folder == base:
                raise
            skips.add("읽지 못한 폴더", folder)
            continue
        below = []
        for entry in entries:
            name, path, dotted = norm(entry.name), entry.path, entry.name.startswith(".")
            try:
                is_dir = entry.is_dir()
            except OSError:
                is_dir = False
            hit, named, swept, stepped = False, False, set(), set()
            for i in waiting:
                if tests[i] is None:
                    swept |= reach(i)
                    hit = hit or i == last
                elif tests[i].match(name):
                    if dotted and not parts[i].startswith(".") and not (dot_dirs if is_dir else dot_files):
                        if not is_dir and i == last:
                            skips.add("숨김 파일", path)
                        continue
                    named = named or bool(parts[i].strip("*?"))
                    hit = hit or i == last
                    if i < last:
                        stepped |= reach(i + 1)
            if not is_dir:
                if hit and (dot_files or not dotted or named):
                    yield path
                continue
            closed = prune(path, scope, named)
            hidden = dotted and not dot_dirs
            if hit and not closed and (named or not hidden):
                yield path
            if closed:
                if swept or stepped:
                    skips.add("설치·캐시 등 제외 폴더", path)
                continue
            if swept and (hidden or entry.is_symlink()):
                skips.add("숨김 폴더" if hidden else "심볼릭 링크 폴더", path)
                swept = set()
            elif swept and prune(path, scope, False):
                skips.add("설치·캐시 등 제외 폴더", path)
                swept = set()
            if swept or stepped:
                below.append((path, swept | stepped, path if named else scope))
        stack.extend(reversed(below))


def find(root, pattern, limit):
    """file_find 의 글롭 길. (경로 목록, 잘린 까닭 None|'limit'|'time', Skips) — 중괄호 갈래가 시간 예산을 나눠 쓴다."""
    skips, deadline, found = Skips(root), time.time() + FIND_DEADLINE_S, {}
    for one in expand_braces(pattern):
        # `/` 없는 이름 패턴만 하위 전체로 넓힌다. 단계를 적은 패턴(`*/x.sqlite`)은 그 자리만 본다.
        one = expand_body_path(one) if one.startswith("~") else one
        for path in walk_matches(root, one if "/" in one else "**/" + one, skips, deadline=deadline):
            found[os.path.abspath(path)] = None
            if len(found) > limit > 0:      # 하나 더 찾아야 '더 있다'를 안다
                return sorted(found)[:limit], "limit", skips
        if skips.timed_out:
            return sorted(found), "time", skips
    return sorted(found), None, skips


def resolve_root(params, project_path):
    """glob과 메타 검색의 상대 경로는 같은 프로젝트를 기준으로 한다."""
    raw = params.get("path") or params.get("root_path") or "."
    return os.path.abspath(os.path.join(project_path, expand_body_path(raw)))


def match_basename(name, pattern):
    """파일명 표기만 정규화해 비교하고 원래 경로는 보존한다."""
    return fnmatch.fnmatchcase(unicodedata.normalize("NFC", name).lower(),
                              unicodedata.normalize("NFC", pattern).lower())


def hash_requested(params):
    value = params.get('hash', False)
    if type(value) is not bool:
        raise ValueError('hash는 Bool(true/false)입니다. true는 선택된 파일의 전체 바이트를 읽습니다.')
    return value


def _stat_identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _content_hash(path, before):
    """고정 크기 버퍼로 읽으며, 파일 교체·동시 쓰기는 성공 지문으로 내보내지 않는다."""
    if not stat_mode.S_ISREG(before.st_mode):
        raise OSError(f'내용 지문은 일반 파일만 지원합니다: {path}')
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0))
    with os.fdopen(fd, 'rb') as stream:
        opened = os.fstat(stream.fileno())
        if not stat_mode.S_ISREG(opened.st_mode) or _stat_identity(before) != _stat_identity(opened):
            raise OSError(f'내용 지문을 읽기 전에 파일이 변경됐습니다: {path}')
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if (_stat_identity(before) != _stat_identity(os.fstat(stream.fileno()))
                or _stat_identity(before) != _stat_identity(os.stat(path))):
            raise OSError(f'내용 지문을 읽는 동안 파일이 변경됐습니다: {path}')
    return digest


def file_views(path, metadata=None, *, hash_content=False):
    """list/file_find가 공유하는 파일 통화와 표시용 표 행. 필드는 두 입구에서 같다."""
    path = os.path.abspath(path)
    name = os.path.basename(path)
    metadata = metadata or {}
    info = None
    try:
        info = os.stat(path)
    except OSError:
        if hash_content:
            raise
    is_dir = stat_mode.S_ISDIR(info.st_mode) if info else bool(metadata.get('is_dir', False))
    size = None if is_dir else (info.st_size if info else metadata.get('size'))
    epoch = info.st_mtime if info else metadata.get('mtime')
    mtime_ns = info.st_mtime_ns if info else metadata.get('mtime_ns')
    # ns epoch는 JSON 안전 정수 범위를 넘는다. join 등 기존 도구 경계에서도 정확히 보존한다.
    mtime_ns = str(mtime_ns) if mtime_ns is not None else None
    mtime = datetime.fromtimestamp(epoch).strftime('%Y-%m-%d %H:%M') if epoch is not None else ''
    record = {
        "title": name + ("/" if is_dir else ""),
        "meta": " · ".join(x for x in [
            "디렉터리" if is_dir else (f"{size:,}B" if size is not None else None), mtime or None] if x),
        "summary": "", "url": path, "name": name, "size": size,
        "mtime": mtime, "mtime_ns": mtime_ns, "path": path, "dir": os.path.dirname(path), "is_dir": is_dir,
    }
    if hash_content:
        record['sha256'] = None if is_dir else _content_hash(path, info)
    return record, [name, size if size is not None else "", mtime, path]
