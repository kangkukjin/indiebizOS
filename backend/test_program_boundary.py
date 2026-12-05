"""쓰기 관문의 술어 하나 — 보호 목록은 턴이 못 고치고, 봉인 세대·화면 소스는 주인이 시킨 턴만 고친다."""
import re
from pathlib import Path

import boot_paths  # noqa: F401
import pytest
import program_boundary as pb
from program_boundary import owner_only, protected_reason, sealed, write_decision

ROOT = Path(__file__).resolve().parent.parent
OWNER = dict(in_turn=True, user_origin=True)      # 주인이 직접 시킨 턴
OTHER = dict(in_turn=True, user_origin=False)     # 예약·위임·외부 채널의 턴
OUTSIDE = dict(in_turn=False, user_origin=False)  # 턴 밖(직접 표면·바깥 세션이 부른 도구)


@pytest.mark.parametrize('path', [
    'backend/base/future_image_codec.py', 'backend/services/new_report.py',
    'data/packages/installed/tools/not-previously-known/handler.py',
    'data/packages/installed/tools/system_essentials/fs_find.py',
    'data/ibl_nodes_src/new_dictionary.yaml', 'scripts/new_tool.py',
    'data/packages/installed/tools/new/unknown.resource', 'mcp_server.py', 'data/ibl_nodes.yaml'])
def test_new_programs_need_no_allow_list_entry(path):
    """새 프로그램 파일은 목록에 올리지 않아도 주인의 턴이 고친다. 그 밖의 턴은 제안을 남긴다."""
    assert sealed(path) and owner_only(path)
    assert write_decision(path, **OWNER) is None
    assert write_decision(path, **OTHER) == {'why': 'origin', 'reason': 'owner turn required'}
    assert write_decision(path, **OUTSIDE)['why'] == 'origin'


@pytest.mark.parametrize('path', ['frontend/surfaces/new-app/app.js', 'frontend/src/App.tsx'])
def test_screen_source_is_owner_only_but_not_sealed(path):
    assert owner_only(path) and not sealed(path)
    assert write_decision(path, **OWNER) is None
    assert write_decision(path, **OTHER)['why'] == 'origin'


@pytest.mark.parametrize('path', [
    'data/scripts/new_script.py', 'data/scripts/cad/도면집계.py', 'data/guides/new_guide.md',
    'data/task_memory/하드웨어/지도.md', 'projects/창업/보고서.md', 'docs/NEW_DESIGN.md',
    'helper/shell_preflight.go', 'data/outputs/report.html', 'README.md'])
def test_ordinary_files_are_written_by_any_turn(path):
    """프로그램 나무 밖은 평소 파일이다 — 누구의 턴이든 쓰는 즉시 남는다(data/scripts 포함)."""
    assert not owner_only(path) and not sealed(path)
    for who in (OWNER, OTHER, OUTSIDE):
        assert write_decision(path, **who) is None


@pytest.mark.parametrize('path', [
    'backend/base/principal.py', 'backend/cognition/agent_pipeline.py', 'backend/base/program_boundary.py',
    'backend/base/write_gate.py', 'backend/base/turn_changes.py', 'backend/services/restart_controller.py',
    'backend/services/swap_notice.py', 'backend/surface/api_supervision.py',
    'scripts/iblbuild_derive.py', 'scripts/build_ibl_nodes.py', 'scripts/check_file_size.py',
    'scripts/write_safety_selftest.py', 'scripts/git-hooks/pre-commit',
    'data/vocabulary_policy.yaml', 'data/common_prompts/fragments/13_program_changes.md',
    'data/packages/installed/tools/system_essentials/handler.py',
    'data/packages/installed/tools/system_essentials/turn_patch.py',
    'data/packages/installed/tools/system_essentials/body_ops.py',
    'data/packages/installed/tools/web/runtime_components.json',
    'data/ibl_nodes_src/self.yaml', 'data/ibl_nodes_src/table.yaml', 'data/scripts/registry.yaml',
    'data/system_ai_state/turn_changes/x.json', 'data/restart_control/state.json',
    '.git/config', '.github/workflows/ci.yml', 'backend/conftest.py', 'pytest.ini'])
def test_a_turn_cannot_grant_itself_governance(path):
    """보호 목록은 주인의 턴도 못 고친다 — 되돌리기·교체·권한 판정이 여기에 기대기 때문이다."""
    assert protected_reason(path)
    assert write_decision(path, **OWNER)['why'] == 'protected'
    assert write_decision(path, **OTHER)['why'] == 'protected'


@pytest.mark.parametrize('path', ['projects/창업/AGENTS.md', 'projects/창업/CLAUDE.md', 'helper/.env',
                                'helper/.env.local', 'helper/conftest.py', 'phone-companion/pytest.ini'])
def test_ordinary_territory_cannot_shadow_protected_names(path):
    assert write_decision(path, **OWNER)['why'] == 'protected'


@pytest.mark.parametrize('path', ['backend/base/../base/not_core.py', '/etc/passwd', 'backend\\base\\x.py',
                                'backend//base/x.py', './backend/base/x.py', '', None])
def test_noncanonical_paths_are_refused_inside_a_turn(path):
    assert protected_reason(path) == 'noncanonical path'
    assert write_decision(path, **OWNER) == {'why': 'protected', 'reason': 'noncanonical path'}


def test_protection_binds_turns_not_the_outside_session():
    """보호 목록을 고치는 길은 턴 밖(바깥 세션)이다 — 술어는 턴 안의 쓰기만 보호 사유로 막는다."""
    assert write_decision('data/vocabulary_policy.yaml', in_turn=False, user_origin=False) is None
    assert write_decision('data/vocabulary_policy.yaml', in_turn=True, user_origin=True)['why'] == 'protected'


def test_sealed_lists_match_what_a_generation_seals():
    """봉인 목록이 세대 봉인과 어긋나면, 확정하지 않은 변경이 세대에 실리거나 실려야 할 변경이 빠진다."""
    import generation_store
    assert tuple(pb.SEALED_TREES) == tuple(generation_store.CODE_DIRS)
    assert tuple(pb.SEALED_FILES) == tuple(generation_store.CODE_FILES)
    assert set(pb.SEALED_TREES) < set(pb.PROGRAM_TREES)


def test_every_control_file_is_protected():
    """제어자가 도는 파일은 턴이 고칠 수 없다 — 고친 제어자가 자기 교체를 판정하게 두지 않는다."""
    import control_base
    sources = [entry if isinstance(entry, str) else entry[0] for entry in control_base.CONTROL_FILES]
    assert len(sources) >= 10
    assert [p for p in sources if not protected_reason(p)] == []
    assert [p for p in sources if not (ROOT / p).is_file()] == []


def test_every_gate_of_the_commit_is_protected():
    """각인(커밋)의 관문은 훅과 훅이 부르는 스크립트다. 확정이 자기 합격을 정하는 쪽을 고칠 수 없다."""
    hook = 'scripts/git-hooks/pre-commit'
    assert protected_reason(hook) == 'commit gate'
    called = sorted(set(re.findall(r'scripts/[\w\-/]+\.(?:py|sh)', (ROOT / hook).read_text())))
    assert len(called) > 20
    assert [p for p in called if (ROOT / p).exists() and not protected_reason(p)] == []


def test_protected_module_lists_name_real_files():
    """목록의 이름이 실제 파일을 가리키지 않으면 그 보호는 비어 있다(이름을 바꾸고 목록을 안 고친 경우)."""
    modules = {p.stem for p in (ROOT / 'backend').rglob('*.py')}
    assert sorted(set(pb.CORE_MODULES) - modules) == []
    essentials = ROOT / 'data/packages/installed/tools/system_essentials'
    assert sorted(n for n in pb.ESSENTIALS_CORE if not (essentials / (n + '.py')).is_file()) == []
    scripts = {p.stem for p in (ROOT / 'scripts').glob('*.py')}
    assert sorted(set(pb.ACCEPTANCE_SCRIPTS) - scripts) == []


def test_there_is_no_repair_mode_left_in_the_boundary():
    """수리 사본·모듈별 활성화 방식·소유자 영수증 같은 구분은 없다 — 판정은 위의 둘뿐이다."""
    for gone in ('eligible', 'describe', 'candidate_plan', 'path_status', 'refusal', 'change',
                 'repair_declined', 'host_bound', 'requires_restart', 'RESTART_MODULES', 'managed'):
        assert not hasattr(pb, gone), gone


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__]))
