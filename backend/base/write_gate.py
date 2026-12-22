"""쓰기 관문 — 지금 턴의 신원으로 '이 경로에 써도 되는가'를 묻는 한 자리.

설계 정본: docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md §4.2.

에이전트는 정본을 직접 고친다. 관문은 술어 하나(program_boundary.write_decision)이고 거절은 둘뿐이다 —
보호 목록 / 주인이 시킨 턴이 아님. 통과한 쓰기는 앞·뒤 내용을 턴 기록(turn_changes)에 남겨 그 턴의 변경만
되돌릴 수 있게 한다. 파일 도구(system_essentials)·대화 추적 쓰기(file_changes)·CLI 실행자의 네이티브 편집
훅(supervision_hook)이 모두 여기를 지난다. 셸은 경로를 미리 알 수 없어 이 관문을 지나지 않는다. 대신
에이전트 턴의 셸·스크립트가 프로그램 원천에 쓰면 커널이 거절한다(coding_process.turn_command, macOS). 셸이 그 밖의
정본에 남긴 것은 턴 기록의 other(주인 불확실)로만 보이고, 고를 때만 되돌리거나 확정한다.
"""
import os
import subprocess

# 사람 전용 승인 상태 파일 — 에이전트가 파일 쓰기로 자가승인하면 설치 승인 관문이 무의미해진다.
# ([self:install_lib] 공급망 방어. 승인 채널은 HTTP /install-approvals/* 뿐.)
PROTECTED_STATE_FILES = ('data/system_ai_state/install_approvals.json',)

FOLDER_REFUSAL = ('Error: 프로그램 나무(봉인 세대·화면 소스)에서는 폴더째 복사·이동·삭제를 받지 않습니다 — '
                  '턴의 변경을 파일 단위로 기록해 되돌리기 때문입니다. 파일 단위로 나눠서 하세요.')


def source_root():
    """편집·각인의 정본 root(없으면 None)."""
    try:
        from runtime_utils import get_source_root
        root = get_source_root()
        return str(root) if root and os.path.isdir(os.path.join(str(root), 'backend')) else None
    except Exception:
        return None


def turn():
    """지금 호출이 속한 에이전트 턴(없으면 None — 직접 표면·독립 호출)."""
    try:
        from execution_turn import current
        return current()
    except Exception:
        return None


def user_origin(binding=None):
    """주인이 직접 시킨 턴인가(헌법 2026-08-05 조건 1). 예약·위임·외부 채널·직접 표면은 아니다."""
    binding = binding or turn()
    if not binding or not binding.owner_turn:
        return False
    try:
        from principal import is_owner
        from thread_context import get_task_origin
        return bool(is_owner() and get_task_origin() == 'user')
    except Exception:
        return False


def _principal_root(root):
    """root 가 git 워크트리면 그 본체 루트, 아니면 자신."""
    try:
        marker = os.path.join(root, '.git')
        if os.path.isfile(marker):
            with open(marker, encoding='utf-8', errors='ignore') as handle:
                head = handle.read(4096).strip()
            if head.startswith('gitdir:'):
                gitdir = os.path.realpath(head.split(':', 1)[1].strip())
                worktrees = os.path.dirname(gitdir)
                dot_git = os.path.dirname(worktrees)
                if os.path.basename(worktrees) == 'worktrees' and os.path.basename(dot_git) == '.git':
                    return os.path.dirname(dot_git)
    except OSError:
        pass
    return root


def locate(path, home=None):
    """(과녁이 속한 이 몸의 루트, 루트 기준 상대 경로). 이 몸 밖이면 (None, None).

    경계는 호출자의 위치가 아니라 과녁이 속한 몸에서 판정한다(2026-08-27, ep2146). 본체와 그 git 워크트리는
    한 가족이다. 저장소 모양은 backend+frontend 동시 존재로 찾는다 — 이름만 같은 남의 저장소는 가족이 아니다.
    """
    home = home or source_root()
    if not home:
        return None, None
    home = os.path.realpath(str(home))
    real = os.path.realpath(str(path))
    folder = os.path.dirname(real)   # 쓰기 과녁은 항상 루트 아래 — 자신이 루트일 수 없다
    while not (os.path.isdir(os.path.join(folder, 'backend')) and os.path.isdir(os.path.join(folder, 'frontend'))):
        parent = os.path.dirname(folder)
        if parent == folder:
            return None, None
        folder = parent
    if folder != home and _principal_root(folder) != _principal_root(home):
        return None, None
    return folder, os.path.relpath(real, folder).replace(os.sep, '/')


def git_visible(root, relative):
    """git 이 보는 경로인가. 봉인 나무 안이라도 git 이 무시하는 파일(패키지의 상태·캐시)은 프로그램이 아니다."""
    try:
        done = subprocess.run(['git', '-C', str(root), 'check-ignore', '-q', '--', relative],
                              capture_output=True, timeout=20)
        return done.returncode != 0   # 1=보임. 그 밖(오류)은 프로그램으로 본다
    except (OSError, subprocess.SubprocessError):
        return True


def refusal(path, home=None):
    """쓰기 대상이 거절되면 그 문장, 허용이면 None. realpath 로 판정해 심볼릭·../ 우회를 잡는다."""
    root, relative = locate(path, home)
    if root is None:
        return None   # 이 몸 밖(남의 저장소·시스템 파일·임시 폴더) — 허용
    from script_workspace import owned_script_work_path
    if owned_script_work_path(os.path.realpath(str(path))) is not None:
        return None   # 이 턴의 ~turn 작업 파일은 몸의 실행 영수증이 아니다(에피소드 6756)
    if relative in PROTECTED_STATE_FILES:
        return (f'Error: 사람 전용 승인 상태 파일은 IBL 쓰기가 금지됩니다: {relative}\n'
                '이 파일은 [self:install_lib] 공급망 방어 게이트의 승인 원장입니다. '
                '승인·거부는 사용자가 HTTP 채널(/install-approvals/*)로만 합니다.')
    from program_boundary import write_decision
    binding = turn()
    decision = write_decision(relative, in_turn=binding is not None, user_origin=user_origin(binding))
    if decision is None:
        return None
    if decision['why'] == 'protected':
        return (f"Error: 보호 목록의 경로입니다: {relative} ({decision['reason']}). 에이전트 턴은 이 경로를 고치지 "
                '않습니다 — 바깥 개발 세션의 몫입니다. 필요한 변경과 근거를 보고에 적으세요.')
    if not git_visible(root, relative):
        return None
    return (f'Error: 이 턴은 주인이 직접 시킨 턴이 아니어서 프로그램({relative})을 고치지 않습니다. '
            '고칠 내용을 [self:patch]{op:"propose", path, old_string+new_string 또는 content, reason} 으로 '
            '남기면 주인의 턴이 가져다 씁니다. 지금 업무는 다른 낱말·스크립트로 계속할 수 있습니다.')


def owner_only_path(path, home=None):
    """주인의 턴만 고치는 프로그램 경로(봉인 세대·화면 소스)인가."""
    root, relative = locate(path, home)
    if root is None:
        return False
    from program_boundary import owner_only
    return owner_only(relative)


def program_folder(path, home=None):
    """프로그램 나무 안의 폴더이거나 그것을 품은 폴더인가. 턴 기록은 파일 단위라 이 범위의 폴더째 연산은 받지 않는다."""
    root, relative = locate(path, home)
    if root is None:
        return False
    from program_boundary import SEALED_TREES
    return any(relative == tree or relative.startswith(tree + '/') or tree.startswith(relative + '/')
               for tree in (*SEALED_TREES, 'frontend'))


def before(path, home=None):
    """관문을 지난 쓰기 직전. 앞 내용을 지금 턴의 기록에 남긴다. 기록했으면 True — 쓰기 뒤 after 를 부른다."""
    binding, home = turn(), home or source_root()
    if binding is None or not home:
        return False
    try:
        import turn_changes
        return bool(turn_changes.before_write(home, binding.task, os.path.abspath(str(path))))
    except Exception as exc:   # 기록 실패가 쓰기를 막지 않는다 — 그 경로는 status 의 other 로 보인다
        print(f'[턴 기록] 앞 내용 기록 실패: {exc}')
        return False


def after(paths, home=None):
    binding, home = turn(), home or source_root()
    if binding is None or not home:
        return
    import turn_changes
    for path in dict.fromkeys(paths or ()):
        try:
            turn_changes.after_write(home, binding.task, os.path.abspath(str(path)))
        except Exception as exc:
            print(f'[턴 기록] 뒤 내용 기록 실패: {exc}')


_native_refused = {}   # 턴 → 되돌린 네이티브 편집의 문장들. 턴이 닫힐 때 통지에 싣고 비운다.


def native_change(paths, home=None):
    """미리 잡을 수 없는 네이티브 편집(Codex apply_patch)이 끝난 직후 — 같은 관문으로 판정한다.

    허용되는 경로는 이 턴의 정확한 변경으로 들인다(뒤의 확정·되돌리기가 파일 도구로 쓴 것과 같아진다).
    거절되는 경로는 턴을 열 때의 내용으로 되돌리고 그 문장을 돌려준다(없으면 '').
    """
    binding, home = turn(), home or source_root()
    if binding is None or not home:
        return ''
    import turn_changes
    allowed, refused, notes = [], {}, []
    for path in dict.fromkeys(paths or ()):
        full = os.path.abspath(str(path))
        message = refusal(full, home)
        if message:
            refused[locate(full, home)[1]] = message
        else:
            allowed.append(full)
    try:
        if allowed:
            turn_changes.adopt(home, binding.task, allowed)
        if refused:
            # 거절된 경로만 되돌린다 — select 를 비우면 이 턴이 파일 도구로 쓴 것까지 전부 되돌려진다.
            result = turn_changes.undo(home, binding.task, select=lambda _relative: False, other=list(refused))
            for relative, message in refused.items():
                state = ('턴을 열 때의 내용으로 되돌렸습니다' if relative in result['restored'] else
                         '되돌리지 못했습니다(' + str(result['skipped'].get(relative, '기록 없음')) + ')')
                notes.append(f'{message} 이미 쓰인 변경은 {state}.')
    except Exception as exc:
        print(f'[턴 기록] 네이티브 편집 판정 실패: {type(exc).__name__}: {exc}')
    if notes:
        _native_refused.setdefault(binding.task, []).extend(notes)
    return '\n'.join(notes)


def content_refusal(path, content, home=None):
    """이 몸의 프로그램 .py 에 구문이 깨진 내용을 쓰려 하면 거절 문장. 파일은 무변경."""
    if not (str(path).endswith('.py') and isinstance(content, (str, bytes))):
        return None
    root, relative = locate(path, home)
    if root is None:
        return None
    from program_boundary import PROGRAM_TREES
    if not any(relative.startswith(tree + '/') for tree in PROGRAM_TREES):
        return None
    try:
        compile(content, os.path.realpath(str(path)), 'exec')
    except SyntaxError as exc:
        return (f'Error: 쓰기 거부 — 새 내용에 파이썬 구문 오류가 있습니다: line {exc.lineno}: {exc.msg}\n'
                '수정 후 다시 시도하세요(파일은 무변경).')
    except Exception:
        return None
    return None


def effect_note(path, home=None):
    """편집 결과에 붙는 반영 사실 한 줄 — 이 쓰기가 운영에 닿았는지, 닿으려면 무엇이 남았는지. 경로만 본다."""
    home = home or source_root()
    root, relative = locate(os.path.abspath(str(path or '')), home)
    if root is None or not home or os.path.realpath(root) != os.path.realpath(str(home)):
        return '파일에 반영됨.'
    from program_boundary import sealed
    if sealed(relative) and git_visible(root, relative):
        if turn() is None:
            return '정본에 반영됨. 봉인 세대의 원천이라 운영에는 다음 세대 교체에서 올라간다.'
        return ('정본에 반영됨. 봉인 세대의 원천이라 운영에는 아직 닿지 않았다 — 이 턴 안에 '
                '[self:patch]{op:"apply"} 로 확정하면 각인되고 턴이 끝난 뒤 세대 교체로 올라간다. '
                '확정하지 않으면 턴이 끝날 때 되돌려진다(시도본은 보관).')
    return '정본에 즉시 반영됨(봉인 세대 밖 — 교체 없음).'


def open_turn(binding):
    """턴 시작 — 이 턴의 변경 기록을 연다. 실패해도 턴은 간다(그 턴의 쓰기는 status 에 주인 불확실로 보인다)."""
    home = source_root()
    if binding is None or not home:
        return None
    try:
        import turn_changes
        from dataclasses import asdict, is_dataclass
        conversation = binding.conversation
        return turn_changes.open_turn(
            home, binding.task, agent=binding.agent, user_origin=user_origin(binding),
            conversation=asdict(conversation) if is_dataclass(conversation) else None, request=binding.request)
    except Exception as exc:
        print(f'[턴 기록] 열기 실패(턴은 진행): {type(exc).__name__}: {exc}')
        return None


def close_turn(binding, outcome='ended'):
    """턴 끝 — 확정하지 않은 봉인 세대 변경을 되돌리고 기록을 닫는다. 되돌린 사실이 있으면 그 한 줄, 없으면 ''.

    정상 종료·오류·중단 모두 여기를 지난다. 워커가 턴 도중 죽어 여기가 못 돌면 세대 감시자가 봉인 직전에
    같은 함수(turn_changes.sweep_dead)로 되돌린다.
    """
    home = source_root()
    if binding is None or not home:
        return ''
    refused = ' '.join(note.removeprefix('Error: ') for note in _native_refused.pop(binding.task, []))
    try:
        import derived_outputs
        import turn_changes
        from program_boundary import sealed
        record = turn_changes.read(home, binding.task)
        if not record or record.get('closed'):
            return refused
        if turn_changes.unapplied(record, sealed):
            derived_outputs.fold(home, binding.task)   # 이 턴이 셸로 돌린 빌더의 산출물도 원천과 함께 돌아간다
        result = turn_changes.close_turn(home, binding.task, sealed=sealed, outcome=outcome)
    except Exception as exc:
        print(f'[턴 기록] 닫기 실패: {type(exc).__name__}: {exc}')
        return refused
    parts = [refused] if refused else []
    if result['restored']:
        parts.append(f"확정(apply)하지 않은 프로그램 변경 {len(result['restored'])}건을 턴 전 내용으로 되돌렸습니다: "
                     + ', '.join(result['restored'][:8]) + (' …' if len(result['restored']) > 8 else '')
                     + f'. 시도본은 보관돼 있어 [self:patch]{{op:"apply", key:"{binding.task}"}} 로 다시 꺼낼 수 있습니다.')
    if result['skipped']:
        parts.append('다른 변경이 얹혀 되돌리지 않은 경로: '
                     + ', '.join(f'{path}({why})' for path, why in sorted(result['skipped'].items())[:8]))
    if parts:
        print('[턴 기록] ' + ' / '.join(parts))
    return ' '.join(parts)
