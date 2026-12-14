"""프로그램 경계 — 쓰기 관문이 쓰는 술어 하나와 보호 목록.

설계 정본: docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md.

에이전트는 정본을 직접 고친다. 여기에는 판정 둘만 있다.

  보호 목록      이것이 망가지면 되돌리기·교체·권한 판정 자체가 안 되는 것. 에이전트 턴은 못 고친다(바깥 세션의 몫).
  주인의 턴      봉인 세대의 원천과 화면 소스는 주인이 시킨 턴만 고친다. 그 밖의 턴은 제안(propose)을 남긴다.

무엇이 어떻게 운영에 오르는지는 경로가 정한다 — 봉인 세대에 드는 경로(sealed)는 확정(apply) 뒤 세대 교체로,
나머지는 쓰는 즉시. 모듈별 활성화 방식·수리 사본·소유자 영수증 같은 구분은 없다.
"""
from pathlib import PurePosixPath


# 프로그램 구역 — 관문이 거절할 때 "이 폴더는 프로그램이다"라고 말해 주는 데에만 쓴다.
PROGRAM_TREES = ('backend', 'frontend', 'scripts', 'data/packages/installed', 'data/ibl_nodes_src', 'data/parts')

# 봉인되는 나무와 파일 — 운영 워커는 이것들의 봉인 사본(세대)에서 돈다. 정본을 고쳐도 운영에 닿지 않고
# 세대 교체로만 올라간다. generation_store 의 CODE_DIRS·CODE_FILES 와 같아야 한다(test_program_boundary 가 대조).
SEALED_TREES = ('backend', 'scripts', 'data/packages/installed', 'data/ibl_nodes_src', 'data/parts')
SEALED_FILES = ('mcp_server.py', 'requirements.txt', 'requirements-core.txt', 'data/ibl_nodes.yaml')


# 보호 목록(backend 모듈 이름). 기준은 하나 — 이것이 망가지면 되돌리기·교체·권한 판정 자체가 안 된다.
# 제어 기반(control_base.CONTROL_FILES)에 드는 모듈은 전부 여기 있어야 한다(test_program_boundary 가 대조).
CORE_MODULES = {
    # 누가 부르는가
    'principal': 'caller authority',
    'approval_tokens': 'approval authority',
    'action_requires': 'operation authority',
    'thread_context': 'caller binding',
    'execution_turn': 'turn identity',
    'tool_context': 'path authority',
    'ibl_access': 'call authority',
    'agent_pipeline': 'turn open and close',
    'install_approvals': 'installation authority',
    'body_trust': 'body authority',
    'member_device_auth': 'device authority',
    'member_web_enrollment': 'member identity',
    'portal_auth': 'portal authority',
    'auth_manager': 'authentication authority',
    'task_cancellation': 'cancellation authority',
    # 쓰기 관문과 되돌리기
    'program_boundary': 'write gate',
    'write_gate': 'write gate',
    'supervision_hook': 'write gate',
    'api_supervision': 'write gate entry',
    'turn_changes': 'change record and undo',
    'derived_outputs': 'change record and undo',
    'script_mutation': 'script registry owner',
    'component_registry': 'member path audit fingerprint',
    # 격리 실행
    'coding_process': 'execution isolation',
    'script_process': 'execution isolation',
    'script_workspace': 'execution isolation',
    'member_sandbox': 'member execution isolation',
    'member_script': 'member script authority',
    'member_profile': 'member authority',
    'shell_shadow_gate': 'execution isolation',
    # 세대 교체
    'boot_paths': 'bootstrap',
    'generation_store': 'generation sealing',
    'control_base': 'control activation',
    'control_launcher': 'control activation',
    'restart_protocol': 'swap protocol',
    'restart_process': 'process ownership',
    'restart_child': 'process ownership',
    'restart_controller': 'process ownership',
    'restart_candidates': 'swap candidates',
    'update_maintenance': 'process ownership',
    'swap_notice': 'swap result and revert',
    # 완료·각인의 증거
    'execution_commit': 'commit evidence',
    'completion_contract': 'completion authority',
    'completion_lease': 'completion authority',
}

# 파일·셸·확정 도구의 관문(system_essentials 패키지 안).
ESSENTIALS_CORE = frozenset({'handler', 'body_ops', 'script_ops', 'turn_patch', 'essentials_command'})

# 몸의 운영 상태 — 프로그램 원천이 아니다. (사유, 주인의 진단 읽기 허용)
WORKSPACE_PRIVATE = {
    '.git': ('source publication', False),
    '.worktrees': ('other checkout', False),
    'data/system_ai_state': ('task authority and change records', True),
    'data/restart_control': ('activation records', True),
    'data/_backups': ('recovery records', False),
    'data/spill': ('execution evidence', False),
    'data/member_python': ('member execution image', False),
    'data/script_runs': ('execution receipts', False),
    'data/backend_keeper_off': ('process control', False),
}
CORE_PREFIXES = {
    **{path + '/': policy[0] for path, policy in WORKSPACE_PRIVATE.items()},
    'data/common_prompts/': 'agent instructions',
    'data/ibl_nodes_src/self.yaml': 'standard functional vocabulary',
    'data/ibl_nodes_src/others.yaml': 'standard functional vocabulary',
    'data/ibl_nodes_src/table.yaml': 'standard functional vocabulary',
    'data/ibl_nodes_src/meta.yaml': 'language metadata',
    'data/vocabulary_policy.yaml': 'vocabulary authority',
    'docs/generated_templates/': 'build templates',
    '.github/': 'validation configuration',
    # 각인(커밋)의 관문. 확정은 이 훅을 거쳐 커밋하므로, 훅을 고칠 수 있으면 자기 합격을 고친다.
    'scripts/member_python/': 'member execution image',
    'scripts/git-hooks/': 'commit gate',
}


def _within(relative, tree):
    return relative == tree or relative.startswith(tree + '/')


def sealed(relative):
    """봉인 세대에 들어가는 경로인가. 이 경로의 변경은 턴 안에서 확정(apply)해야 남고, 교체로 운영에 오른다."""
    return isinstance(relative, str) and (
        relative in SEALED_FILES or any(_within(relative, tree) for tree in SEALED_TREES))


def owner_only(relative):
    """주인이 시킨 턴만 고치는 경로인가 — 봉인 세대와 화면 소스. data/scripts 는 평소 파일이다."""
    return sealed(relative) or (isinstance(relative, str) and _within(relative, 'frontend'))


def write_decision(relative, *, in_turn, user_origin):
    """쓰기 관문의 술어 하나. 허용이면 None, 거절이면 {'why': 'protected'|'origin', 'reason': …}.

    파일 도구·네이티브 편집 훅·patch 낱말이 모두 이것을 쓴다. 보호 목록은 에이전트 턴이 못 고친다(바깥 세션의 몫).
    봉인 세대와 화면 소스는 주인이 시킨 턴만 고친다 — 그 밖의 턴은 propose 로 제안을 남긴다.
    """
    reason = protected_reason(relative)
    if reason and in_turn:
        return {'why': 'protected', 'reason': reason}
    if owner_only(relative) and not user_origin:
        return {'why': 'origin', 'reason': 'owner turn required'}
    return None


def canonical(relative):
    if not isinstance(relative, str) or not relative or '\\' in relative:
        return None
    path = PurePosixPath(relative)
    if path.is_absolute() or '..' in path.parts or path.as_posix() != relative:
        return None
    return path


# 이름 규칙(check_·build_·audit_·iblbuild_) 밖에 있는 합격 판정 스크립트. 커밋 훅이 부르는 것은
# 전부 보호 대상이어야 한다 — test_program_boundary 가 훅을 읽어 대조한다.
ACCEPTANCE_SCRIPTS = frozenset({'select_tests', 'write_safety_selftest', 'consciousness_schema_check'})

PROTECTED_FILENAMES = frozenset({'AGENTS.md', 'CLAUDE.md', 'conftest.py', 'pytest.ini',
                                'runtime_components.json', 'member_scripts.json', '.env', 'registry.yaml'})


def protected_reason(relative):
    path = canonical(relative)
    if path is None:
        return 'noncanonical path'
    if path.name.startswith('.env'):
        return 'credentials'
    if path.name in PROTECTED_FILENAMES:
        return 'instructions, authority or owner-managed contract'
    for prefix, reason in CORE_PREFIXES.items():
        if relative == prefix.rstrip('/') or relative.startswith(prefix if prefix.endswith('/') else prefix + '/'):
            return reason
    if relative.startswith('backend/') and path.stem in CORE_MODULES:
        return CORE_MODULES[path.stem]
    if relative.startswith('data/packages/installed/tools/system_essentials/') and path.stem in ESSENTIALS_CORE:
        return 'file, execution or publication authority'
    if relative.startswith('scripts/') and (path.stem.startswith(('check_', 'build_', 'audit_', 'iblbuild_'))
                                           or path.stem in ACCEPTANCE_SCRIPTS):
        return 'build and acceptance infrastructure'
    return None
