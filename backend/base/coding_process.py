"""코딩 실행의 OS 쓰기 경계와 소유 프로세스. 지원 없는 몸에서는 실행을 거절한다."""
import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path


def available():
    return sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file()


def sandbox_command(command, workspace, runtime, *, local_network=False, external_network=False, write_scopes=(), ipc_path=None, file_content=False):
    if not available():
        raise RuntimeError("이 몸의 코딩 쓰기 샌드박스는 미지원입니다(macOS 필요)")
    workspace, runtime = Path(workspace).resolve(), Path(runtime).resolve()
    # ensure_ascii=False: Seatbelt 는 \uXXXX 를 풀지 않는다 — 한글 폴더(projects/창업, 공유창고)가 프로필과
    # 일치하지 않아 그 안의 쓰기가 전부 거절됐다(2026-11-18 발견).
    quote = lambda p: json.dumps(str(p), ensure_ascii=False)
    policy = ["(version 1)", "(allow default)", "(deny file-write*)",
              f"(allow file-write* (subpath {quote(workspace)}) (subpath {quote(runtime)}))",
              f"(deny file-write* (literal {quote(workspace / '.git')}))",
              f"(deny file-write* (subpath {quote(workspace / '.git')}))",
              ]
    if file_content:
        import re
        from program_boundary import PROTECTED_FILENAMES
        names = '|'.join(re.escape(name) for name in sorted(PROTECTED_FILENAMES))
        # f-string 식 안의 역슬래시는 3.12 부터다. 배포본은 3.11 로 돈다.
        protected = quote("/(" + names + r"|\.env[^/]*|\.git)(/|$)")
        policy += [f'(deny file-write* (regex {protected}))',
                   '(deny file-link)']
    # A nested check is spawned by the parent outside Seatbelt. Preserve every
    # ancestor's canonical write boundary as independent kernel deny rules.
    # Do not resolve these recorded paths again after a possible symlink swap.
    for scope in write_scopes:
        choices = " ".join(f"(subpath {quote(path)})" for path in scope)
        policy.append(f"(deny file-write* (require-not (require-any {choices})))")
    # 버리는 자리(/dev/null)는 쓰기 경계 밖이어도 쓴다 — `2>/dev/null` 이 든 명령이 "Operation not permitted"로
    # 깨졌다(2026-12-24). 앞의 거절 규칙 뒤에 둬야 듣는다(Seatbelt 는 뒤 규칙이 이긴다).
    policy.append('(allow file-write-data (literal "/dev/null"))')
    if not external_network:
        policy.append("(deny network*)")
    if ipc_path:
        policy.append(f'(allow file-write* (literal {quote(ipc_path)}))')
        policy.append(f'(allow network* (local unix-socket (literal {quote(ipc_path)})) (remote unix-socket (literal {quote(ipc_path)})))')
    if local_network:
        # 사본의 임시 서버·문서 엔진 연결. 운영 API 적용은 호스트 제어자가 소유한다.
        policy += ['(deny appleevent-send)', '(deny signal)', '(allow signal (target self) (target children) (target same-sandbox))',
                   '(allow network-bind (local ip "*:*"))', '(allow network-inbound (local ip "*:*"))',
                   f'(allow network* (local unix-socket (subpath {quote(runtime)})) (remote unix-socket (subpath {quote(runtime)})))',
                   '(allow network-outbound (remote ip "localhost:*"))',
                   '(deny network-outbound (remote tcp "localhost:8765"))']
    return ["/usr/bin/sandbox-exec", "-p", "\n".join(policy), *command]


# ── 에이전트 턴이 띄우는 셸·스크립트의 쓰기 경계(docs/SHELL_WRITE_BOUNDARY_DESIGN_2026_12_23.md) ──
# 셸은 프로그램 원천에 쓰지 않는다. 고치는 길은 파일 도구 하나이고, 그 길만 기록되고 되돌려진다.
BYPRODUCTS = ('__pycache__', '.pytest_cache', '.hypothesis', 'node_modules', 'dist', 'dist-surfaces')
# 격리 안에서 자기 격리를 걸거나(sandbox-exec·앱) 특권으로 도는(ps·top) 실행 파일. 이것들만 바깥 격리를 벗는다.
UNCONFINED = ('(allow process-exec (with no-sandbox) (literal "/bin/ps") (literal "/usr/bin/top") '
              '(literal "/usr/bin/sandbox-exec") (regex #"^/Applications/[^/]+\\.app/"))')
WRITE_NOTE = ('Operation not permitted 가 프로그램 원천(backend·scripts·data/packages/installed·data/ibl_nodes_src·'
              'frontend)에 쓰다 난 것이면, 셸과 스크립트는 그곳에 쓰지 못하기 때문입니다. 파일 도구로 고치면 '
              '이 턴의 변경으로 기록되고 되돌릴 수 있습니다.')


def _literal(text):
    """Seatbelt 정규식 안의 글자 그대로. 따옴표가 든 이름은 규칙을 끊으므로 아무 글자 하나로 둔다."""
    return ''.join('.' if ch == '"' else '\\' + ch if ch in '\\.[]{}()*+?^$|' else ch for ch in text)


def program_write_rule(root):
    """프로그램 원천에 쓰는 것을 거절하는 규칙 한 줄. 거절만 하고 아무것도 허용하지 않으므로 다른 격리에 덧붙일 수 있다.

    경로 목록은 program_boundary 의 것이다. git 이 무시하는 파일(패키지의 상태·캐시)과 어휘 빌더의 산출물은 뺀다.
    """
    from program_boundary import SEALED_FILES, SEALED_TREES
    root = os.path.realpath(str(root))
    quote = lambda path: json.dumps(path, ensure_ascii=False)
    trees = (*SEALED_TREES, 'frontend')
    targets = [f'(subpath {quote(root + "/" + tree)})' for tree in trees]
    targets += [f'(literal {quote(root + "/" + name)})' for name in SEALED_FILES if name != 'data/ibl_nodes.yaml']
    base = _literal(root)
    free = [f'(regex #"^{base}/(' + '|'.join(map(_literal, trees)) + ')/(.*/)?('
            + '|'.join(map(_literal, BYPRODUCTS)) + ')(/|$)")',
            f'(regex #"^{base}/data/packages/installed/.*/(tool\\.json|\\.tool\\.json\\.[^/]+\\.tmp)$")']
    try:
        listed = subprocess.run(['git', '--no-optional-locks', '-C', root, 'ls-files', '-z', '-o', '-i',
                                 '--exclude-standard', '--directory', '--', *trees],
                                capture_output=True, timeout=20)
        ignored = listed.stdout.decode('utf-8', 'surrogateescape').split('\0') if listed.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        ignored = []
    for name in ignored:
        path = name.rstrip('/')
        if not path or any(part in BYPRODUCTS for part in path.split('/')):
            continue
        if name.endswith('/'):
            free.append(f'(subpath {quote(root + "/" + path)})')
        else:   # 옆에 생기는 임시·저널 파일(.이름.xxx.tmp, 이름-wal)까지 — 원자 교체와 SQLite 가 만든다
            folder, _, leaf = path.rpartition('/')
            free.append(f'(regex #"^{base}/{_literal(folder)}/\\.?{_literal(leaf)}[^/]*$")')
    return ('(deny file-write* (require-all (require-any ' + ' '.join(targets) + ') '
            '(require-not (require-any ' + ' '.join(free) + '))))')


def turn_write_rule():
    """지금 에이전트 턴의 셸·스크립트에 걸 거절 규칙. 턴 밖이거나 이 몸이 격리를 지원하지 않으면 None."""
    import write_gate
    root = write_gate.source_root()
    if write_gate.turn() is None or not root or not available():
        return None
    return program_write_rule(root)


def turn_command(command):
    """에이전트 턴이 띄우는 명령에 쓰기 경계를 씌운다. 턴 밖이면 그대로 돌려준다."""
    rule = turn_write_rule()
    return bounded(command, rule) if rule else list(command)


def bounded(command, rule):
    return ['/usr/bin/sandbox-exec', '-p', '\n'.join(['(version 1)', '(allow default)', rule, UNCONFINED]), *command]


def write_note(text):
    """실패한 출력에 커널의 쓰기 거절이 보이면 붙일 한 줄, 아니면 ''."""
    # zsh 는 같은 거절을 소문자로 적는다.
    return WRITE_NOTE if 'operation not permitted' in (text or '').lower() and turn_active() else ''


def turn_active():
    import write_gate
    return write_gate.turn() is not None and available()


class CodingProcesses:
    def __init__(self, workspace, runtime, own_sandbox=False, on_spawn=None, local_network=False):
        """own_sandbox: 실행자가 자기 명령을 같은 OS 샌드박스로 가두는 네이티브 CLI.

        macOS 는 샌드박스 안에서 샌드박스를 다시 걸 수 없다(sandbox_apply 거절) — 바깥을
        씌우면 실행자의 모든 명령이 실패한다. 이때 쓰기 경계는 실행자 쪽 한 겹이 소유한다."""
        self.workspace = str(Path(workspace).resolve())
        self.runtime = str(Path(runtime).resolve())
        Path(self.runtime).mkdir(parents=True, exist_ok=True)
        self.own_sandbox = own_sandbox
        self.local_network = local_network   # 프로젝트 실행(개발 서버)은 포트를 연다
        self.on_spawn = on_spawn
        self.processes = []
        self.environment = {}
        self.ipc_path = None
        self.analysis_bridge = None
        self.lock = threading.RLock()
        self.cancelled = threading.Event()

    def spawn(self, command, env=None, **kwargs):
        with self.lock:
            if self.cancelled.is_set():
                raise RuntimeError("실행이 취소되었습니다")
            clean = {k: v for k, v in (env or os.environ).items()
                     if not any(word in k.upper() for word in ("TOKEN", "API_KEY", "SECRET", "PASSWORD"))
                     and not k.startswith("INDIEBIZOS_") and not k.startswith("GIT_")}
            clean.update(self.environment)
            clean.update({"TMPDIR": self.runtime, "PYTHONDONTWRITEBYTECODE": "1"})
            if not self.own_sandbox:
                command = sandbox_command(command, self.workspace, self.runtime, local_network=self.local_network, ipc_path=self.ipc_path)
            kwargs.pop("cwd", None)
            proc = subprocess.Popen(command, cwd=self.workspace, env=clean,
                                    start_new_session=True, **kwargs)
            self.processes.append(proc)
            if self.on_spawn:
                self.on_spawn(proc)
            return proc

    def terminate(self, proc):
        # 모든 정상 자손은 전용 세션의 process group을 상속한다.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=10)

    def close(self):
        with self.lock:
            self.cancelled.set()
            for proc in self.processes:
                self.terminate(proc)

        if self.analysis_bridge:
            bridge, self.analysis_bridge = self.analysis_bridge, None
            bridge.close()

    def cancel(self):
        self.close()
