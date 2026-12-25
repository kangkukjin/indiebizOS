"""system_essentials 내용 검색(grep) 층 (2026-08-08 분리 — 1500줄 규칙)

handler.py 에서 verbatim 이동: [self:grep] 2층 검색(rg --json 고속 경로 + 파이썬
인코딩-인지 폴백) + 전수 계수(_rg_count) + grep_files 분기 본체(run).
handler 가 fs_meta 선례(_load_sibling)로 위임한다.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from common.pkg_utils import load_sibling
from runtime_utils import expand_body_path  # 경로 펼침 단일 해소점 (~workspace/·~)

_fs_find = load_sibling(__file__, "fs_find")
_DEADLINE_S = _fs_find.FIND_DEADLINE_S  # 엔진 타임아웃 전에 부분결과라도 반환

# === grep_files 내용 검색 2층 =====================================================
# ripgrep(rg) 있으면 --json 고속 경로, 없으면 파이썬 줄 스캔 폴백(윈도우 등 rg 미보장).
# ★한글(비ASCII) 패턴은 cp949 파일과 바이트 표현이 달라 rg 로는 원리적으로 못 찾으므로
#   항상 파이썬 경로(인코딩 폴백)를 탄다. ASCII 패턴은 cp949 파일에서도 바이트가 같아 rg 안전.
_GREP_SKIP_DIRS = {'.git', '.svn', '__pycache__', 'node_modules', '.venv', 'venv', '.tox', '.mypy_cache',
                   # 잡음 폴더(2026-09-05, ep2836): 일회성 백업·수리 격리 사본(라이브의 중복)·스필 — 검색 모집단이 아니다
                   '_backups', '.worktrees', 'spill'}
# 로그는 기본 제외(2026-09-05, ep2836 실측: data/ 루트 grep 이 backend_keeper.log 에 걸려 다른 에피소드의 15.6K자
# 프로그램을 컨텍스트로 끌어왔다). include_logs:true 로 되살린다. 회전본(.log.1)도 같은 부류.
_GREP_LOG_RE = re.compile(r'\.log(\.\d+)?$', re.IGNORECASE)
_GREP_LOG_GLOBS = ('!*.log', '!*.log.[0-9]*')
_GREP_SKIP_EXTS = {'.pyc', '.pyo', '.so', '.dylib', '.dll', '.exe', '.bin',
                   '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.ico', '.webp', '.svg',
                   '.mp3', '.mp4', '.wav', '.avi', '.mov', '.mkv',
                   '.zip', '.gz', '.tar', '.rar', '.7z', '.bz2',
                   '.woff', '.woff2', '.ttf', '.eot', '.otf',
                   '.pdf', '.doc', '.docx', '.xls', '.xlsx',
                   '.db', '.sqlite', '.sqlite3'}
# utf-8 실패 시 cp949 재시도, 그래도 실패 시 utf-8(replace) — 옛 한글(cp949) 문서가
# UnicodeDecodeError 로 파일째 조용히 탈락하던 침묵 실패 부류 봉합(음악 태그 모지바케와 같은 계열).
_GREP_ENCODINGS = (("utf-8", "strict"), ("cp949", "strict"), ("utf-8", "replace"))


def _find_rg():
    """rg 바이너리 탐색 — 백엔드 프로세스 PATH 에 brew 경로가 없을 수 있어 관용 후보도 본다."""
    p = shutil.which("rg")
    if p:
        return p
    for cand in ("/opt/homebrew/bin/rg", "/usr/local/bin/rg", "/usr/bin/rg"):
        if os.path.exists(cand):
            return cand
    return None


_RG_BIN = _find_rg()


def _context_windows(abs_fp, line_nums, context, cache):
    """매칭 줄 앞뒤 context 줄 — {줄번호: [(n, text), …]} (2026-09-05, grep -A/-B/-C 의 자리).
    필요한 줄만 보존하고 마지막 창 뒤는 읽지 않는다. 인코딩 재시도는 부분 결과를 버린다."""
    key = (abs_fp, tuple(sorted(set(line_nums))), context)
    if key in cache:
        return cache[key]
    wanted = {n for ln in line_nums for n in range(max(1, ln - context), ln + context + 1)}
    if not wanted:
        return {}
    last = max(wanted)
    lines = {}
    for enc, err in _GREP_ENCODINGS:
        lines = {}
        try:
            with open(abs_fp, 'r', encoding=enc, errors=err) as f:
                for n, line in enumerate(f, 1):
                    if n in wanted:
                        lines[n] = line.rstrip("\r\n")
                    if n >= last:
                        break
            break
        except UnicodeDecodeError:
            continue
        except (PermissionError, OSError):
            break
    out = {ln: [(n, lines[n]) for n in range(max(1, ln - context), ln + context + 1)
                if n in lines] for ln in line_nums}
    cache[key] = out
    return out


def _match_window(line, finder, width):
    """긴 줄에서 일치한 곳 둘레 width 자. 줄 머리부터 자르면 일치한 곳이 보이지 않을 수 있다."""
    found = finder.search(line) if finder is not None else None
    start = 0 if found is None else max(0, min(found.start() - width // 3, len(line) - width))
    return ("… " if start else "") + line[start:start + width] + (" …(줄 잘림)" if start + width < len(line) else "")


def _rg_line_text(value):
    """rg JSON은 UTF-8이 아닌 일치 줄을 base64 bytes로 보낸다."""
    if isinstance(value.get("text"), str):
        return value["text"]
    raw = base64.b64decode(value["bytes"])
    for enc, err in _GREP_ENCODINGS:
        try:
            return raw.decode(enc, errors=err)
        except UnicodeDecodeError:
            continue


def _rg_scope(root, file_pattern, include_logs, include_ignored):
    """rg 의 검색 모집단 인자 — 계수와 내용 검색이 같은 파일을 보게 한 벌만 둔다."""
    args = ["--no-ignore", "--hidden"] if include_ignored else []
    if not os.path.isfile(root) and file_pattern and file_pattern != "**/*":
        # 파일명이 NFD 로 저장됐을 수 있다 — rg 글롭은 바이트 비교라 두 표기를 다 준다.
        for form in dict.fromkeys(unicodedata.normalize(f, file_pattern) for f in ("NFC", "NFD")):
            args += ["--glob", form]
    for d in _GREP_SKIP_DIRS:
        args += ["--glob", f"!**/{d}/**"]
    for g in (() if include_logs else _GREP_LOG_GLOBS):
        args += ["--glob", g]
    # svg 는 텍스트라 rg 가 검색해버림 — 파이썬 경로의 SKIP_EXTS 와 의미 정렬(나머지는 바이너리 자동 스킵)
    return args + ["--glob", "!*.svg"]


_RG_IGNORED_RE = re.compile(r"ignoring (.+?): Ignore\(IgnoreMatch\((Gitignore|Hidden)")


def _note_rg_ignored(log, cwd, file_pattern, skips):
    """rg 가 .gitignore·숨김 때문에 건너뛴 자리를 적는다. 어차피 안 맞을 파일은 세지 않는다."""
    names = [p.rsplit("/", 1)[-1] for p in _fs_find.expand_braces(file_pattern or "*")]
    for line in log.splitlines():
        found = _RG_IGNORED_RE.search(line)
        if not found:
            continue
        path = os.path.normpath(os.path.join(cwd, found[1]))
        name = os.path.basename(path)
        folder = os.path.isdir(path)
        if name in _GREP_SKIP_DIRS or not folder and (
                os.path.splitext(name)[1].lower() in _GREP_SKIP_EXTS
                or not any(_fs_find.match_basename(name, n) for n in names)):
            continue
        skips.add(("숨김 " if found[2] == "Hidden" else ".gitignore 대상 ") + ("폴더" if folder else "파일"), path)


def _rg_grep(pattern, root, file_pattern, use_regex, max_results, max_line_chars, max_total_chars, include_logs=False, ignore_case=False, include_ignored=False):
    """ripgrep --json 위임(고속 경로). 성공 시 (rows, search_done, hit_size_cap) —
    rows=[(절대경로, 줄번호, 내용)]. 매칭 0 은 정상 결과([], False, False).
    rg 실행 실패·패턴 문법 오류(exit 2)면 None 반환 → 호출부가 파이썬 경로로 폴백.
    바이너리는 rg 가 자동 스킵, .gitignore·숨김 파일 기본 스킵(include_ignored 로 포함).
    """
    # --sort path: 병렬 walk 의 도착 순서 복권을 제거(2026-08-08 실측 — 같은 질의 2연속이
    # 다른 100건을 반환·같은 파일 개수마저 상이). 단일 스레드가 되지만 스코프 검색엔 충분히
    # 빠르고, 상한 절단이 "임의 표본"이 아니라 "경로순 앞 N건"이라는 결정적 의미를 얻는다.
    cmd = [_RG_BIN, "--json", "--no-messages", "--sort", "path", "--max-count", str(max_results)]
    if not use_regex:
        cmd.append("-F")
    if ignore_case:
        cmd.append("-i")
    cmd += _rg_scope(root, file_pattern, include_logs, include_ignored)
    cwd = root if os.path.isdir(root) else os.path.dirname(os.path.abspath(root))
    cmd += ["--regexp", pattern, "." if os.path.isdir(root) else os.path.basename(root)]
    rows, total_chars = [], 0
    search_done = hit_size_cap = False
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace", cwd=cwd)
    except OSError:
        return None
    # 일치가 드문 검색은 한 줄도 안 내며 오래 돈다 — 줄을 받을 때만 시계를 보면 예산이 안 걸린다.
    expired = threading.Event()
    timer = threading.Timer(_DEADLINE_S, lambda: (expired.set(), proc.kill()))
    timer.start()
    try:
        for raw in proc.stdout:
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if ev.get("type") != "match":
                continue
            d = ev.get("data") or {}
            fp = (d.get("path") or {}).get("text")
            if not fp:
                continue  # 비-utf8 파일명(base64 통보)은 드묾 — 생략
            snippet = _rg_line_text(d["lines"]).rstrip("\r\n")
            rows.append((os.path.abspath(os.path.join(cwd, fp)), d.get("line_number") or 0, snippet))
            total_chars += min(len(snippet), max_line_chars)
            if len(rows) >= max_results or total_chars >= max_total_chars:
                search_done = True
                hit_size_cap = total_chars >= max_total_chars
                break
    finally:
        timer.cancel()
        try:
            proc.stdout.close()
        except Exception:
            pass
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
    search_done = search_done or expired.is_set()
    if not rows and proc.returncode == 2:
        return None  # 패턴 문법 등 rg 오류 — 파이썬 경로가 컴파일 폴백까지 처리
    return rows, search_done, hit_size_cap


def _rg_count(pattern, root, file_pattern, use_regex, include_logs=False, ignore_case=False,
              include_ignored=False, skips=None):
    """rg --count 전수 계수(2026-08-08, ⑥′ 수리의 핵).

    내용을 반환하지 않으므로 토큰 상한이 필요 없다 — 표본이 아니라 **전수**.
    count/files_with_matches 모드의 정답 소스이자, content 모드의 진짜 total 공급원.
    반환: {절대경로: 매칭수} (경로 정렬 = 결정적) 또는 None(실행 실패 → 호출부 폴백).
    """
    # --with-filename: 단일 파일 대상이면 rg 가 "path:N" 대신 "N" 만 내 아래 파싱이 빈 dict 를
    # 만들고, {} 는 None(미가용) 이 아니라 "전수 0건" 으로 읽혀 "매칭 0건 중 2건만 표시"
    # 같은 거짓 신고가 났다(2026-08-21 라이브 실측). 항상 파일명 접두를 강제.
    cmd = [_RG_BIN, "--count", "--with-filename", "--no-messages"]
    if not use_regex:
        cmd.append("-F")
    if ignore_case:
        cmd.append("-i")
    cmd += _rg_scope(root, file_pattern, include_logs, include_ignored)
    if skips is not None and not include_ignored:
        cmd.append("--debug")   # 건너뛴 자리를 같은 한 번의 훑기에서 받는다(stderr)
    cwd = root if os.path.isdir(root) else os.path.dirname(os.path.abspath(root))
    cmd += ["--regexp", pattern, "." if os.path.isdir(root) else os.path.basename(root)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=_DEADLINE_S, cwd=cwd)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode == 2:  # 패턴 오류 등 — 폴백 (1=매칭 없음, 정상)
        return None
    if skips is not None:
        _note_rg_ignored(proc.stderr or "", cwd, file_pattern, skips)
    counts = {}
    for line in (proc.stdout or "").splitlines():
        p, _, c = line.rpartition(":")
        if p and c.isdigit():
            counts[os.path.abspath(os.path.join(cwd, p))] = int(c)
    return dict(sorted(counts.items()))


# 두 정규식 방언이 같은 글을 다르게 읽는 꼴 — 이때는 후보를 좁히지 않고 전부 훑는다.
_RE_DIALECT_GAP = re.compile(r"\\[<>]|\[[^\]]*(?:\[|&&|--|~~)")


def _rg_candidates(pattern, root, file_pattern, use_regex, ignore_case, include_logs, include_ignored, deadline):
    """한글 패턴이 들어 있을 수 있는 파일만 rg 로 추린다(UTF-8 로 한 번, cp949 로 한 번). 판정은 파이썬이 한다.

    7만 파일을 파이썬으로 다 여는 데 49초가 걸려 시간 예산 안에 끝나지 않았다(2026-12-23 projects/ 실측).
    None 은 '추리지 못함' — 호출부가 전부 훑는다.
    """
    if not _RG_BIN or not os.path.isdir(root) or (use_regex and _RE_DIALECT_GAP.search(pattern)):
        return None
    base = [_RG_BIN, "-l", "-0", "-a", "--crlf", "--no-messages", "--no-ignore", "--hidden",
            *([] if use_regex else ["-F"]), *(["-i"] if ignore_case else []),
            *_rg_scope(root, file_pattern, include_logs, include_ignored),
            *(f"--glob=!*{ext}" for ext in sorted(_GREP_SKIP_EXTS)), "--regexp", pattern]
    procs, found = [], set()
    try:
        for encoding in ([], ["--encoding", "euc-kr"]):
            procs.append(subprocess.Popen([*base, *encoding, "."], stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, cwd=root))
        for proc in procs:
            out, err = proc.communicate(timeout=max(0.1, deadline - time.time()))
            if proc.returncode == 2 and err.strip():    # 못 읽은 파일은 침묵(--no-messages), 남은 것은 문법 오류
                return None
            found.update(os.path.normpath(os.path.join(root, os.fsdecode(name))) for name in out.split(b"\0") if name)
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    return found


def _py_grep(pattern, root, file_pattern, use_regex, max_results, max_line_chars, max_total_chars, include_logs=False, ignore_case=False,
             include_ignored=False, skips=None):
    """파이썬 스캔 경로 — rg 없거나 한글(비ASCII) 패턴일 때.
    파일별로 _GREP_ENCODINGS 순서로 처음부터 재시도(부분 커밋 없음=중복 방지).
    반환 (rows, search_done, hit_size_cap, regex_error) — rows=[(절대경로, 줄번호, 내용)].
    max_results=None 은 계수용 전수(내용은 싣지 않는다). search_done 은 정말 남은 것이 있을 때만 참이다.
    """
    regex_pattern, regex_error = None, None
    if use_regex:
        # 잘못된 정규식(짝 안 맞는 괄호 등)은 크래시 대신 리터럴 검색으로 폴백한다 —
        # 절대 크래시도 침묵 실패도 만들지 않는다. 폴백 시 결과에 안내를 덧붙인다.
        try:
            regex_pattern = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
        except re.error as e:
            regex_error = str(e)
            use_regex = False
    lit = pattern.lower() if ignore_case else pattern
    # 검색할 파일 목록 (불필요 파일 필터링). root 가 단일 파일이면 그 파일만 검색한다 —
    # file_pattern 기본값 '**/*' 를 파일 경로에 join 하면 빈 목록 → 조용한 No matches 버그.
    # 사용자가 직접 지정한 파일이므로 SKIP 필터도 적용하지 않는다.
    skips = skips if skips is not None else _fs_find.Skips(root)
    deadline = time.time() + _DEADLINE_S

    def _files():
        if os.path.isfile(root):
            yield root
            return
        # ★글롭 방언 정렬(2026-08-21): rg --glob 은 gitignore 방언이라 '*.py'(구분자 없는 글롭)가
        # 전 깊이에서 매칭된다. 구분자 없는 패턴은 '**/' 접두로 정렬하고, 있는 패턴('sub/*.py')은
        # 앵커 의미를 보존한다. 중괄호는 rg 가 펼치므로 여기서도 펼친다.
        seen = set()
        # 흔한 말의 앞 N건은 바로 열어 보는 편이 빠르다. 전수 계수이거나 3초를 넘기면 후보부터 추린다.
        narrowed, likely = pattern.isascii(), None
        narrow_at = 0 if max_results is None else time.time() + 3
        for one in _fs_find.expand_braces(file_pattern or "**/*"):
            for f in _fs_find.walk_matches(
                    root, one if "/" in one else "**/" + one, skips, deadline=deadline, fold=False,
                    prune=lambda path, scope, named: os.path.basename(path) in _GREP_SKIP_DIRS,
                    dot_files=include_ignored, dot_dirs=include_ignored):
                if not narrowed and time.time() > narrow_at:
                    narrowed, likely = True, _rg_candidates(
                        pattern, root, file_pattern, use_regex, ignore_case, include_logs, include_ignored, deadline)
                if likely is not None and os.path.normpath(f) not in likely:
                    continue
                if (f not in seen and os.path.isfile(f)
                        and os.path.splitext(f)[1].lower() not in _GREP_SKIP_EXTS
                        and (include_logs or not _GREP_LOG_RE.search(os.path.basename(f)))):
                    seen.add(f)
                    yield f

    def _scan_one(fp):
        """한 파일 → [(줄번호, 내용)] (파일당 상한은 max_results 보다 하나 많게 — 남은 것이 있는지 안다)."""
        for enc, err in _GREP_ENCODINGS:
            found = []
            try:
                with open(fp, 'r', encoding=enc, errors=err) as f:
                    for ln, line in enumerate(f, 1):
                        if ln % 10_000 == 0 and time.time() > deadline:   # 큰 파일 하나가 예산을 넘기지 않게
                            skips.timed_out = True
                            break
                        # vj-ok: grep 의 -i 는 값 판정이 아니라 검색 옵션(정규식 IGNORECASE 와 같은 층) — 기본은 대소문자 구분 검색
                        matched = regex_pattern.search(line) if use_regex else (lit in (line.lower() if ignore_case else line))
                        if matched:
                            found.append((ln, line.rstrip("\r\n") if max_results is not None else ""))
                            if max_results is not None and len(found) > max_results:
                                break
                return found
            except UnicodeDecodeError:
                continue
            except OSError:
                skips.add("읽지 못한 파일", fp)
                return []
        return []

    rows, total_chars = [], 0
    search_done = hit_size_cap = False
    for fp in _files():
        if time.time() > deadline:
            skips.timed_out = True
            break
        for ln, snippet in _scan_one(fp):
            if max_results is not None and (len(rows) >= max_results or total_chars >= max_total_chars):
                search_done = True
                hit_size_cap = total_chars >= max_total_chars
                break
            rows.append((os.path.abspath(fp), ln, snippet))
            total_chars += min(len(snippet), max_line_chars)
        if search_done or skips.timed_out:
            break
    return rows, search_done or skips.timed_out, hit_size_cap, regex_error


_TIME_CUT = {"scope": "source", "reason": f"시간 예산 {int(_DEADLINE_S)}초"}
_TIME_NOTE = "시간 안에 다 훑지 못했습니다. path 를 더 깊은 폴더로 좁히거나 file_pattern(예: \"*.py\")으로 파일을 줄이세요."


def _exclusion_note(skips, include_logs, single_file):
    """검색 모집단에서 뺀 것. 이것이 없으면 '없음'과 '안 봄'이 구별되지 않는다."""
    if single_file:
        return None
    rules = ([] if include_logs else ["로그(*.log·회전본 — 보려면 include_logs:true)"]) + [
        "_backups·.worktrees·spill·node_modules·가상환경·캐시·.git 폴더", "바이너리(그림·pdf·오피스·DB 등)"]
    note = "기본 제외: " + ", ".join(rules)
    if skips.seen:
        note += f". 이번에 안 본 곳: {skips.text()}"
        if any(reason.startswith((".gitignore", "숨김")) for reason in skips.seen):
            note += " — .gitignore 대상·숨김까지 보려면 include_ignored:true, 한 폴더만이면 그 폴더를 path 로"
    return note


def run(tool_input: dict, project_path: str) -> str:
    """[self:grep] 분기 본체 — handler.execute 의 grep_files 에서 위임."""
    pattern = tool_input["pattern"]
    file_pattern = tool_input.get("file_pattern", "**/*")
    # 검색 루트: path > root_path > project_path (glob_files 와 동일 규칙).
    # ★과거엔 root_path 만 읽어 src 가 광고하는 path 가 조용히 무시됐다(param 불일치 버그).
    raw_root = tool_input.get("path") or tool_input.get("root_path") or "."
    expanded = expand_body_path(raw_root)
    root = expanded if os.path.isabs(expanded) else os.path.join(project_path, expanded)
    # ★존재하지 않는 경로 = 판정 불능(2026-08-21, ep1357): rg 도 파이썬 glob 도 없는 루트에서
    # 조용히 0건을 내 "패턴이 안 잡힘"과 "경로 자체가 없음"이 구분되지 않았다 — 시스템 AI 가
    # 경로를 잘못 추측하고도 침묵 0건을 받아 거짓 단정(B8 부류)으로 흘렀다. 두 검색 층보다
    # 앞에서 한 번 가드하므로 rg/파이썬 어느 층을 타든 같은 신고. 형제 op(read/move/delete)의
    # "경로가 존재하지 않습니다" 규약·P1~P20 시끄러운 실패 계약과 정렬(success:false + error).
    if not os.path.exists(root):
        msg = f"경로가 존재하지 않습니다: {raw_root}"
        if root != raw_root:
            msg += f" (해석된 절대경로: {root})"
        msg += " — path 를 확인하세요(파일 위치가 불확실하면 [self:file_find] 로 먼저 찾기)."
        return json.dumps({"success": False, "error": msg, "items": [], "total": 0,
                           "total_files": 0, "truncated": False, "text": msg},  # truncation-scope: bounded — 명시 limit 선택과 시간·크기 원천 상한을 별도 truncations로 신고
                          ensure_ascii=False)
    # 정규식이 기본이다(grep/ripgrep·Claude Grep 습관과 동일, src desc도 "정규식"으로 광고).
    # 과거엔 기본이 fixed-string('a|b' 를 리터럴로 취급)이라 alternation·메타문자가
    # 조용히 No matches 가 되는 silent-failure 함정이었다. regex=false 로 리터럴 강제 가능.
    use_regex = tool_input.get("regex", True)
    # output_mode (Claude Grep 습관): content(매칭 라인, 기본) / files_with_matches(파일 목록) /
    # count(파일별 매칭 수). 알 수 없는 값은 content 로 폴백.
    output_mode = (tool_input.get("output_mode") or "content").lower()
    if output_mode not in ("content", "files_with_matches", "count"):
        output_mode = "content"
    include_logs = bool(tool_input.get("include_logs", False))   # 로그·회전본은 기본 제외(2026-09-05)
    ignore_case = bool(tool_input.get("ignore_case", False))     # grep -i (2026-09-05 그림자 관문)
    try:
        context = int(tool_input.get("context", 0) or 0)          # grep -A/-B/-C — 매칭 앞뒤 N줄
    except (TypeError, ValueError):
        context = 0
    context = max(0, min(context, 10))  # clamp-ok: 문맥 상한 10줄 — 더 보려면 [self:read]{start_line,end_line}
    include_ignored = tool_input.get("include_ignored") is True  # .gitignore 대상·숨김까지 (grep -r 의 모집단)
    skips = _fs_find.Skips(root)
    # max_results: 파라미터화(2026-08-08 ⑥′ — 옛 100 하드코딩은 올릴 길이 없었다)
    try:
        # ★정본 limit(별칭 max_results — ibl_actions.yaml aliases). 관문이 정규화하지만
        #   직접 호출도 있으니 둘 다 읽는다.
        max_results = int(tool_input.get("limit", tool_input.get("max_results", 100)))
    except (TypeError, ValueError):
        max_results = 100
    max_results = max(1, min(max_results, 2000))  # clamp-ok: 표본 상한 2000 — 초과분은 total/truncated 로 이미 신고한다
    # 줄 수만으로는 토큰 폭발을 못 막는다 — 미니파이드/JSON 한 줄이 수만 자면
    # 100줄로도 수십만 자가 된다. 줄 길이·총량 상한을 함께 둔다.
    MAX_LINE_CHARS = 500       # 한 줄 매칭 내용 상한 (초과 시 잘라 표시)
    MAX_TOTAL_CHARS = 40_000   # content 누적 총량 상한 (초과 시 검색 중단 + 좁히기 안내)

    # === 전수 계수 패스(⑥′ 수리의 핵) — 내용 없이 매칭 수만: 상한 불요·전수·결정적 ===
    # count/files_with_matches 는 이걸로 **정답**이 되고(옛날엔 잘린 100건 위에서 세어
    # 실행마다 다른 답), content 는 표본이되 진짜 total 을 봉투에 실을 수 있게 된다.
    full_counts = None  # {절대경로: 매칭수} 전수, 경로순 — None 이면 미가용(폴백)
    if _RG_BIN and pattern.isascii():
        full_counts = _rg_count(pattern, root, file_pattern, use_regex, include_logs, ignore_case,
                                include_ignored, skips)

    # === 2층 검색: rg 고속 경로 → 파이썬 인코딩-인지 경로 (_rg_grep/_py_grep 참조) ===
    # 한글(비ASCII) 패턴은 cp949 파일을 rg 가 원리적으로 못 찾으므로 파이썬 경로로.
    raw_rows = None
    regex_error = None
    if full_counts is not None and (output_mode != "content" or not full_counts):
        raw_rows, search_done, hit_size_cap = [], False, False
    elif _RG_BIN and pattern.isascii() and output_mode == "content":
        rg_out = _rg_grep(pattern, root, file_pattern, use_regex,
                          max_results, MAX_LINE_CHARS, MAX_TOTAL_CHARS, include_logs, ignore_case, include_ignored)
        if rg_out is not None:
            raw_rows, search_done, hit_size_cap = rg_out
    if raw_rows is None:
        raw_rows, search_done, hit_size_cap, regex_error = _py_grep(
            pattern, root, file_pattern, use_regex,
            max_results if output_mode == "content" else None,   # 집계는 표본 위에서 세지 않는다
            MAX_LINE_CHARS, MAX_TOTAL_CHARS, include_logs, ignore_case, include_ignored, skips)
    _excl_note = _exclusion_note(skips, include_logs, os.path.isfile(root))

    results = []
    match_rows = []  # 공유 통화 table용 [파일, 줄번호, 내용]
    file_counts = {}  # output_mode=files_with_matches/count용 {파일: 매칭 수}
    file_order = []   # 파일 첫 등장 순서 보존
    try:
        finder = re.compile(pattern if use_regex else re.escape(pattern), re.IGNORECASE if ignore_case else 0)
    except re.error:
        finder = None       # rg 만 아는 문법이면 줄 머리부터 보인다
    long_rows = 0
    for abs_fp, line_num, snippet in raw_rows:
        rel_path = os.path.relpath(abs_fp, project_path)
        if len(snippet) > MAX_LINE_CHARS:
            snippet = _match_window(snippet, finder, MAX_LINE_CHARS)
            long_rows += 1
        results.append(f"{rel_path}:{line_num}: {snippet}")
        match_rows.append([rel_path, line_num, snippet])
        if rel_path not in file_counts:
            file_order.append(rel_path)
        file_counts[rel_path] = file_counts.get(rel_path, 0) + 1

    regex_note = ""
    if regex_error:
        regex_note = (f"\n(주의: 정규식 '{pattern}' 컴파일 실패 [{regex_error}] → "
                      f"리터럴 문자열로 검색했습니다. 의도가 정규식이면 패턴을 고치세요.)")

    if not results and not full_counts:
        # 0건도 통화 봉투로(2026-08-08 ⑯) — 맨 문자열은 ??(폴백)의 빈손 술어와
        # 변환자가 구조로 인식할 수 없다. 사람용 안내는 text 에 그대로.
        return json.dumps({"success": True, "items": [], "total": 0, "total_files": 0,
                           "total_matches": 0, "excluded": _excl_note,
                           "truncated": bool(search_done),  # truncation-scope: bounded — 명시 limit 선택과 시간·크기 원천 상한을 별도 truncations로 신고
                           "truncations": [_TIME_CUT] if search_done else [],
                           **({"warning": _TIME_NOTE} if search_done else {}),
                           "total_complete": full_counts is not None or not search_done,
                           "text": f"No matches found for: {pattern}{regex_note}"},
                          ensure_ascii=False)

    # 진짜 총량 — 전수 계수가 있으면 그것, 없으면 관측치(+truncated 신호)
    grand_total = sum(full_counts.values()) if full_counts is not None else len(match_rows)
    n_files = len(full_counts) if full_counts is not None else len(file_order)
    truncated_flag = grand_total > len(match_rows) if full_counts is not None else bool(search_done)

    if truncated_flag and hit_size_cap:
        truncated = ("\n... (결과가 너무 큽니다 — root_path/file_pattern 으로 범위를 좁히거나, "
                     "output_mode='files_with_matches'/'count' 로 먼저 분포를 보세요. 셸 grep 으로 갈아타지 말 것.)")
    elif truncated_flag and output_mode == "content":
        truncated = (f"\n... (매칭 {grand_total}건 중 {len(match_rows)}건만 표시 — limit 로 조절(별칭 max_results, 최대 2000), "
                     "집계는 output_mode='count' 가 전수. 이 낱말 안에서 좁힐 것 — 셸 grep 으로 갈아타지 말 것.)")
    else:
        truncated = ""
    truncated += regex_note

    if output_mode == "files_with_matches":
        # 매칭된 파일 목록. 전수 계수 가용 시 = 전 파일(표본 아님).
        if full_counts is not None:
            file_order = [os.path.relpath(p, project_path) for p in full_counts]
        text = "\n".join(file_order) + (regex_note if full_counts is not None else truncated)
        items = [{"파일": fp} for fp in file_order]
        return json.dumps({"text": text, "items": items, "total": n_files,
                           "total_matches": grand_total, "excluded": _excl_note,
                           "total_files": n_files,
                           "total_complete": full_counts is not None or not search_done,
                           "truncations": [_TIME_CUT] if full_counts is None and truncated_flag else [],
                           **({"warning": _TIME_NOTE} if full_counts is None and truncated_flag else {}),
                           "truncated": False if full_counts is not None else truncated_flag},  # truncation-scope: bounded — 파일 수와 일치 줄 수를 구분; 미완료 스캔은 source
                          ensure_ascii=False)

    if output_mode == "count":
        # 파일별 매칭 수 — 전수 계수 가용 시 **전수·결정적**(2026-08-08 이전엔 잘린
        # 100건 위에서 세어, 같은 질의가 실행마다 다른 답을 냈다).
        if full_counts is not None:
            pairs = [(os.path.relpath(p, project_path), c) for p, c in full_counts.items()]
        else:
            pairs = [(fp, file_counts[fp]) for fp in file_order]
        text = "\n".join(f"{fp}: {cnt}" for fp, cnt in pairs) + (regex_note if full_counts is not None else truncated)
        items = [{"파일": fp, "매칭 수": cnt} for fp, cnt in pairs]
        return json.dumps({"text": text, "items": items, "total": n_files,
                           "total_matches": grand_total, "excluded": _excl_note,
                           "total_files": n_files,
                           "total_complete": full_counts is not None or not search_done,
                           "truncations": [_TIME_CUT] if full_counts is None and truncated_flag else [],
                           **({"warning": _TIME_NOTE} if full_counts is None and truncated_flag else {}),
                           "truncated": False if full_counts is not None else truncated_flag},  # truncation-scope: bounded — 파일 수와 일치 줄 수를 구분; 미완료 스캔은 source
                          ensure_ascii=False)

    # output_mode == "content" (기본): 매칭 라인 (상한 내 표본, 경로순 결정적).
    # === 단일 통화 items(행 dict — 파일/줄번호/내용) + 정직한 절단 신고(⑥′) ===
    items = [{"파일": r[0], "줄번호": r[1], "내용": r[2]} for r in match_rows]
    if context > 0 and match_rows:
        # 문맥(2026-09-05): 매칭 앞뒤 N줄을 '문맥' 필드로 — grep -C 모양(매칭 줄 ':'·문맥 줄 '-')
        _cache = {}
        _by_file = {}
        for abs_fp, ln, _s in raw_rows:
            _by_file.setdefault(abs_fp, []).append(ln)
        _windows = {fp: _context_windows(fp, lns, context, _cache) for fp, lns in _by_file.items()}
        blocks = []
        for (abs_fp, ln, _s), it in zip(raw_rows, items):
            win = _windows.get(abs_fp, {}).get(ln, [])
            rel = it["파일"]
            # 일치한 줄은 위에서 고른 둘레를 그대로 쓴다(문맥 줄은 머리부터).
            win = [(n, it["내용"] if n == ln else t[:MAX_LINE_CHARS]) for n, t in win]
            it["문맥"] = "\n".join(f"{n}{'>' if n == ln else ' '} {t}" for n, t in win)
            blocks.append("\n".join(f"{rel}{':' if n == ln else '-'}{n}{':' if n == ln else '-'} {t}" for n, t in win))
        text = "\n--\n".join(blocks) + truncated
    else:
        text = "\n".join(results) + truncated
    # 요청한 앞 N건 선택과 시간·크기 때문에 못 읽은 원천을 구분한다.
    # 판본 2는 selection만 정상 값으로 받으며 source/unknown 절단은 계속 거절한다.
    truncations, warning = [], None
    if truncated_flag:
        from common.value_semantics import integer_value
        requested = integer_value(tool_input.get("limit", tool_input.get("max_results")))
        marker = {"scope": "source", "reason": "limit", "selected": len(items), "limit": max_results}
        # 까닭을 바로 적는다 — 건수에서 멈춘 것을 시간·크기로 적으면 limit 을 적으면 풀린다는 길이 가려진다.
        if hit_size_cap:
            marker.update(reason="결과 글자 상한", limit=MAX_TOTAL_CHARS)
            warning = "path·file_pattern 으로 좁히거나 limit 을 줄이세요. 분포만 볼 때는 output_mode:\"count\" 가 전수입니다."
        elif len(raw_rows) < max_results:
            marker = {**_TIME_CUT, "selected": len(items)}
            warning = _TIME_NOTE
        elif requested is None or requested == max_results:
            # 적은 개수도, 적지 않았을 때의 선언된 기본 개수도 이 낱말이 약속한 표본이다(전체 수는 total 이 말한다).
            marker["scope"] = "selection"
        elif requested is not None:
            marker["reason"] = "limit 최댓값"
            warning = "limit 은 2000까지입니다. path·file_pattern 으로 나눠 찾거나 output_mode:\"count\"(전수)를 쓰세요."
        if full_counts is not None:
            marker["total"] = grand_total
        truncations.append(marker)
    if long_rows:
        # 찾은 줄은 빠짐없이 있고 긴 줄의 글만 일치한 곳 둘레로 줄였다 — 못 읽은 원천이 아니라 보일 부분을 고른 것이다.
        # source 로 적으면 판본 2 가 결과 전체를 거절하는데 호출자가 풀 인자가 없었다(2026-12-23, 낱장처럼 줄이 긴 파일은 매번 걸렸다).
        truncations.append({"scope": "selection", "unit": "line_chars", "reason": "긴 줄은 일치한 곳 둘레만",
                            "limit": MAX_LINE_CHARS, "rows": long_rows,
                            "full": "[self:read]{path:파일, offset:줄번호, limit:1}"})
    return json.dumps({"text": text, "items": items, "total": grand_total, "excluded": _excl_note,
                       "total_files": n_files, "truncated": bool(truncations),  # truncation-scope: bounded — 명시 limit 선택과 시간·크기 원천 상한을 별도 truncations로 신고
                       "truncations": truncations, **({"warning": warning} if warning else {}), "total_complete": full_counts is not None or not search_done},
                      ensure_ascii=False)
