"""pytest 부트스트랩 — 층 디렉토리를 sys.path 에 (2026-08-05 ⑦ 물리 이동).

pytest 는 testpaths=backend 의 테스트 파일 곁(backend 루트)만 sys.path 에 넣는다.
층 디렉토리로 이사한 평면 모듈들을 테스트가 그대로 import 하도록 boot_paths 를 건다.
"""
import os
import sys

# 시험 세션은 라이브 워커도, 에이전트 턴도 아니다(2026-12-18, 에피소드 7685).
# 에이전트가 턴 안에서 pytest 를 돌리면 워커·턴의 신원 환경변수를 물려받는다. INDIEBIZ_CODE_ROOT 하나로
# in_generation() 이 참이 되어 시험 대상(checkout) 대신 봉인 세대의 어휘·패키지를 읽고(실측: 같은 35건이
# 깨끗한 환경 전부 통과, 이 변수만 넣으면 20건 실패 — 전수 회귀 96실패 중 91건), INDIEBIZOS_SUPERVISED·
# SITUATION 은 시험 중의 감독 훅이 라이브 백엔드(8765)를 부르게 한다. 시험은 저장소 기본값에서 시작하고,
# 필요한 시험은 monkeypatch.setenv 로 스스로 준다. 목록은 주입하는 쪽(restart_process.spawn·
# cli_provider._identity_env)과 test_conftest_runtime_env.py 가 맞춰 본다 — 주입 키를 더하면 여기에도.
RUNTIME_IDENTITY_ENV = (
    # 봉인 세대 워커(restart_process.spawn)
    "INDIEBIZ_CODE_ROOT", "INDIEBIZ_SOURCE_ROOT", "INDIEBIZ_BASE_PATH", "INDIEBIZ_API_PORT",
    "INDIEBIZ_RUNTIME_GENERATION", "INDIEBIZ_RUNTIME_DIGEST", "INDIEBIZ_RUNTIME_CONTROL",
    "INDIEBIZ_MANAGED_WORKER",
    # 에이전트 턴의 CLI 신원(cli_provider._identity_env)
    "INDIEBIZ_RUNTIME_PARENT", "INDIEBIZOS_COMPLETION_CHANNEL", "INDIEBIZOS_PROJECT_PATH",
    "INDIEBIZOS_AGENT_ID", "INDIEBIZOS_TASK_ID", "INDIEBIZOS_SITUATION", "INDIEBIZOS_SUPERVISED",
    "INDIEBIZOS_TASK_ORIGIN", "INDIEBIZOS_EPISODE_ID", "INDIEBIZOS_PARENT_RUN_ID",
)
for _key in RUNTIME_IDENTITY_ENV:
    os.environ.pop(_key, None)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boot_paths  # noqa: E402,F401

import pytest
from pathlib import Path


@pytest.fixture
def launcher_auth(tmp_path, monkeypatch):
    """런처 로그인 시험은 인증 설정과 세션 DB 모두 임시 데이터에 둔다."""
    import api_launcher_web as auth
    import launcher_sessions

    monkeypatch.setattr(auth, "CONFIG_PATH", tmp_path / "data" / "launcher_web_config.json")
    monkeypatch.setattr(launcher_sessions, "get_data_path", lambda: tmp_path / "data")
    auth.save_config({"enabled": True, "password_hash": auth.hash_password("test-password")})
    return auth


@pytest.fixture
def launcher_token(launcher_auth):
    from fastapi import Response

    return launcher_auth.login(launcher_auth.LoginModel(password="test-password"), Response())["session_id"]


@pytest.fixture(autouse=True)
def isolated_episode_store(tmp_path, monkeypatch):
    """모든 회귀의 기본 주행·코퍼스 저장소를 격리한다. 개별 DB 대역은 계속 허용한다."""
    import sqlite3
    import episode_logger

    # 테스트 대상 폴더의 파일 목록·산출물 수에 DB가 섞이지 않도록 형제 저장소에 둔다.
    path = tmp_path.parent / "_episode_stores" / (tmp_path.name + ".db")
    path.parent.mkdir(exist_ok=True)

    member_path = path.with_name(path.stem + "_member.db")   # 회원 원장(2026-12-10 분리)도 격리

    def connect(p=path):
        conn = sqlite3.connect(str(p), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(episode_logger, "_get_db", lambda: connect(path))
    monkeypatch.setattr(episode_logger, "_member_db", lambda: connect(member_path))
    episode_logger._ensure_episode_tables()
    return path


def _tracked_modified(root):
    import subprocess
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=root,
                             capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return {line[3:].strip() for line in out.splitlines() if line.strip()}


def pytest_sessionstart(session):
    """추적 파일을 바꾸는 시험 관문(2026-10-04): 세션 전 git 상태를 기억한다. xdist 워커는 제외."""
    import runtime_work
    runtime_work.install_worker_tracking()
    if hasattr(session.config, "workerinput"):
        return
    session.config._live_store_before = _tracked_modified(Path(__file__).resolve().parents[1])


def pytest_sessionfinish(session, exitstatus):
    if hasattr(session.config, "workerinput"):
        return
    before = getattr(session.config, "_live_store_before", None)
    if before is None:
        return
    after = _tracked_modified(Path(__file__).resolve().parents[1])
    if after is None:
        return
    new = sorted(after - before)
    if new:
        rep = session.config.pluginmanager.get_plugin("terminalreporter")
        msg = ("[live-store] 이 세션이 추적 파일을 바꿨다 — 시험이 실 저장소를 쓰거나, 라이브 몸이 그 사이 썼다. "
               "docs/REGRESSION_TESTING.md '시험의 실 저장소 쓰기': " + ", ".join(new))
        if rep is not None:
            rep.write_line(msg, red=True)
        else:
            print(msg)
        if exitstatus == 0:
            session.exitstatus = 1


@pytest.fixture(autouse=True)
def clean_turn_state():
    """턴 상태 위생(2026-10-04): 앞 시험이 스레드-로컬에 남긴 목표 평가 결과가 뒤 시험의 과제 결속을
    바꿨다(test_pursuit_connection — 단독 통과·전수 실패, 워커 배정이 바뀌자 드러남). 시험마다 비운다."""
    import thread_context
    thread_context.clear_goal_eval_outcome()
    # 한 칸씩 비우면 다음 칸이 샌다(2026-12-23: 앞 시험이 남긴 출처 'user' 때문에 뒤 시험의 "출처 없는 턴"이
    # 주인 턴으로 읽혔다 — test_reusable_lessons, 단독 통과·전수 간헐 실패). 시험 앞의 문맥 전체를 떠 두었다가
    # 끝나면 그대로 되돌린다. restore 는 상태 전체의 복원이라 시험이 새로 세운 칸도 걷힌다.
    before = thread_context.snapshot()
    yield
    thread_context.restore(before)
    thread_context.clear_goal_eval_outcome()


@pytest.fixture(autouse=True)
def isolated_runtime_stores(tmp_path, monkeypatch):
    """라이브 몸의 런타임 저장소를 시험마다 tmp_path 로(2026-10-04 쓰기 스윕 결과).
    실 data/ 에 1회 회귀가 남기던 것: ibl_runs 수십 디렉터리(총 957MB·7,160개), completion_wait 18,
    script_runs 65 + scripts.json, workflows 25, recall_index 5. 각 저장소의 루트 시임 하나를 바꾼다.
    새 런타임 저장소를 만들면 루트 함수를 두고 여기에 한 줄 더한다 — 스윕(INDIEBIZ_TEST_WRITE_SWEEP)이 샌 것을 찾는다."""
    import ibl_run_journal
    import workflow_store
    import script_workspace
    import runtime_utils
    real_root = Path(__file__).resolve().parents[1]

    def follow(*sub):
        # 시험이 get_base_path 를 돌렸으면 그 아래 data/… (그 시험의 기대와 일치), 실 저장소를 가리키면 tmp.
        base = Path(runtime_utils.get_base_path()).resolve()
        return (base / "data").joinpath(*sub) if base != real_root else tmp_path.joinpath(*sub)
    monkeypatch.setattr(ibl_run_journal, "runs_root", lambda: follow("ibl_runs"))
    monkeypatch.setattr(runtime_utils, "system_ai_state_root", lambda: follow("system_ai_state"))
    monkeypatch.setattr(workflow_store, "_get_workflows_path", lambda: _mk(follow("workflows")))
    import research_planning
    research_root = research_planning._root

    def isolated_research_root(project_path=None):
        root = research_root(project_path)
        return tmp_path / "research_plans" if root.resolve().is_relative_to(real_root) else root

    monkeypatch.setattr(research_planning, "_root", isolated_research_root)
    # 시스템 문서(changelog.log·inventory.md 는 추적 파일): 프로젝트 생성·개명·삭제가 쓴다(2026-10-06 실측 1회 11줄).
    import system_docs
    monkeypatch.setattr(system_docs, "docs_root", lambda: follow("system_docs"))
    monkeypatch.setattr(script_workspace, "storage_root", lambda: follow("script_runs", "transient"))
    # 환경변수 시임은 시험 단위로 새 디렉터리(시험끼리 섞이지 않게) — 시험이 끝나면 monkeypatch 가
    # 세션(워커) 단위 값으로 되돌리므로, 늦게 쓰는 작업자 스레드도 실 저장소가 아니라 그리로 간다.
    monkeypatch.setenv("INDIEBIZ_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("INDIEBIZ_RECALL_INDEX_DIR", str(tmp_path / "recall_index"))
    yield


def _mk(p):
    p.mkdir(parents=True, exist_ok=True)
    return p


def pytest_configure(config):
    """워커(프로세스) 단위 런타임 상태 루트(2026-10-04). 환경변수 시임은 시험 단위가 아니라 세션 단위다:
    ① 자식 프로세스(MCP 대기자·스크립트 러너)가 상속해야 하고 ② 시험이 띄운 작업자 스레드(회상 색인 동기화
    등)가 시험이 끝난 뒤에 써도 실 저장소가 아니라 여기로 와야 한다. 덮는 저장소: completion_wait·
    script 실행 원장·ibl_runs·write_ledger·system_ai_state(각 모듈의 루트 함수가 읽는다)·회상 색인."""
    import tempfile
    if getattr(config, "_runtime_state_root", None):
        return
    # xdist 워커는 부모 환경을 상속한다. 부모의 표식을 자기 소유로 읽으면
    # 초기 SQLite 생성과 세션 정리가 같은 디렉터리에서 경쟁한다.
    root = tempfile.mkdtemp(prefix="indiebiz-test-state-")
    config._runtime_state_root = root
    os.environ["INDIEBIZ_RUNTIME_STATE_DIR"] = root
    os.environ["INDIEBIZ_RECALL_INDEX_DIR"] = os.path.join(root, "recall_index")
    os.environ["INDIEBIZ_RUNTIME_STATE_DIR_TEST_OWNED"] = root


def pytest_unconfigure(config):
    import shutil
    root = os.environ.pop("INDIEBIZ_RUNTIME_STATE_DIR_TEST_OWNED", None)
    if root and os.environ.get("INDIEBIZ_RUNTIME_STATE_DIR") == root:
        os.environ.pop("INDIEBIZ_RUNTIME_STATE_DIR", None)
        os.environ.pop("INDIEBIZ_RECALL_INDEX_DIR", None)
        shutil.rmtree(root, ignore_errors=True)


# ── 상설 쓰기 스윕: INDIEBIZ_TEST_WRITE_SWEEP=<로그파일> 이면 저장소 트리로 향하는 쓰기를 nodeid 와 기록
_SWEEP_LOG = os.environ.get("INDIEBIZ_TEST_WRITE_SWEEP")
if _SWEEP_LOG:
    import builtins as _builtins
    import io as _io
    _SWEEP_ROOT = Path(__file__).resolve().parents[1]
    _SWEEP_SKIP = (".venv", "__pycache__", ".pytest_cache", "node_modules", ".git", ".hypothesis")
    _sweep_current = {"id": "<no test>"}

    def _sweep_hit(kind, p):
        try:
            rp = Path(p).resolve()
            rel = rp.relative_to(_SWEEP_ROOT)
        except (OSError, ValueError, TypeError):
            return
        if any(part in _SWEEP_SKIP for part in rel.parts):
            return
        with open(_SWEEP_LOG, "a", opener=lambda f, fl: os.open(f, fl)) as f:
            f.write(f"{_sweep_current['id']}\t{kind}\t{rel}\n")

    _orig_open, _orig_replace, _orig_rename = _builtins.open, os.replace, os.rename

    def _sweep_open(file, mode="r", *a, **k):
        if isinstance(file, (str, os.PathLike)) and any(c in str(mode) for c in "wax+"):
            _sweep_hit("open", file)
        return _orig_open(file, mode, *a, **k)

    def _sweep_replace(src, dst, *a, **k):
        _sweep_hit("replace", dst)
        return _orig_replace(src, dst, *a, **k)

    def _sweep_rename(src, dst, *a, **k):
        _sweep_hit("rename", dst)
        return _orig_rename(src, dst, *a, **k)

    _builtins.open = _sweep_open
    _io.open = _sweep_open
    os.replace = _sweep_replace
    os.rename = _sweep_rename

    @pytest.fixture(autouse=True)
    def _sweep_track(request):
        _sweep_current["id"] = request.node.nodeid
        yield
        _sweep_current["id"] = "<between tests>"


@pytest.fixture(autouse=True)
def isolated_spill_root(tmp_path, monkeypatch):
    """스필(data/spill) 을 시험마다 tmp_path 로. 2026-10-04 실측: 기본 회귀 1회가 실 data/spill 에
    1,659 경로·46MB 를 남겼고(총 112K 파일·9.8GB 의 최근분 대부분이 시험 산물), 티켓·감독 증거가
    라이브 몸의 것과 섞였다. 시임은 common.spill._root 하나 — 직접 경로를 짓는 코드가 다시
    생기면 이 격리가 새므로, 새 스필 소비자는 spill_dir() 을 쓴다.
    ContextVar(_spill_root) 가 아니라 모듈 함수를 바꾸는 이유: 티켓 마무리 같은 작업자 스레드는
    ContextVar 를 물려받지 않아(T10 실측) 실 스필에 쓰고 시험은 tmp 를 읽는 반쪽 격리가 된다."""
    from common import spill
    import runtime_utils
    real_root = Path(__file__).resolve().parents[1]
    fallback = str(tmp_path / "spill")

    def _test_root():
        if spill._spill_root.get() is not None:          # 회원 몸의 사설 스필(member_runtime) 은 그대로
            return spill._spill_root.get()
        base = Path(runtime_utils.get_base_path()).resolve()   # 호출 시점 조회 — 시험의 monkeypatch 를 본다
        if base != real_root:                             # 시험이 base_path 를 돌렸으면 그 아래 data/spill
            return str(base / "data" / "spill")
        return fallback                                   # 실 저장소를 가리키면 tmp 로
    monkeypatch.setattr(spill, "_root", _test_root)
    yield


@pytest.fixture(autouse=True)
def deep_execution_off_unless_tested(monkeypatch):
    """심층실행은 운영 기본이 켜짐이다. 다른 기능의 검사가 그 때문에 실제 의식 모델을 부르거나
    호출 순서가 달라지지 않도록 여기서는 끈다. 심층실행의 검사는 자기 파일에서 다시 켠다
    (test_deep_execution.py 의 no_live_config). 운영 설정 파일의 값도 검사에 새지 않는다."""
    import deep_execution
    monkeypatch.setattr(deep_execution, "_file_settings", lambda: {"enabled": False})


@pytest.fixture(scope="session")
def _installed_function_seed(tmp_path_factory):
    """Certify shipped sources once per worker; retain only immutable file bytes.

    This is a fresh installation on every pytest invocation, never a disk cache
    from an earlier source revision. Installation tests still exercise publish
    themselves. Consumers receive independent writable clones of this catalog.
    """
    import function_store
    from function_install import installed_sources, prepare
    import workflow_store
    import ibl_registry

    root = Path(__file__).resolve().parents[1]
    seed = tmp_path_factory.mktemp("installed-functions")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(workflow_store, '_get_workflows_path', lambda: seed)
        patch.setenv('INDIEBIZ_RUNTIME_STATE_DIR', str(seed / 'runtime'))
        patch.setattr(ibl_registry, '_nodes_path', root / 'data/ibl_nodes.yaml')
        patch.setattr(ibl_registry, '_installed', None)
        plan = prepare(installed_sources(root), root=seed)
        function_store.publish(plan['changes'], root=seed)
    return tuple((path.relative_to(seed), path.read_bytes())
                 for path in sorted(seed.rglob('*'))
                 if path.is_file() and path.suffix in ('.json', '.yaml'))


@pytest.fixture
def installed_functions(_installed_function_seed, isolated_runtime_stores, monkeypatch):
    """Clone a validated installation without sharing mutable state across tests."""
    import function_store
    import ibl_registry
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setattr(ibl_registry, '_nodes_path', root / 'data/ibl_nodes.yaml')
    monkeypatch.setattr(ibl_registry, '_installed', None)
    target = function_store.storage_root(for_write=True)
    for relative, contents in _installed_function_seed:
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
    return target


@pytest.fixture
def live_registry(monkeypatch):
    import runtime_work
    registry = runtime_work.WorkRegistry('pytest')
    registry.gate('ACTIVE')
    monkeypatch.setattr(runtime_work, '_registry', registry)
    yield registry
    assert not registry.snapshot()['owners']


@pytest.fixture
def after_request(live_registry):
    import asyncio
    import runtime_work
    async def run(spawn):
        gate = asyncio.Event()
        with runtime_work.scope('request'):
            task = spawn(gate)
        gate.set()
        return await task
    return run


@pytest.fixture
def uvloop_runner():
    import asyncio
    import runtime_work
    uvloop = pytest.importorskip('uvloop')
    def run(coro):
        loop = uvloop.new_event_loop()
        try:
            runtime_work.install_task_factory(loop)
            return loop.run_until_complete(coro)
        finally:
            loop.run_until_complete(loop.shutdown_default_executor())
            loop.close()
    return run


@pytest.fixture
def live_turn(tmp_path, monkeypatch, live_registry):
    import conversation_db
    import conversation_sessions as sessions
    import runtime_work
    monkeypatch.setattr(sessions, '_task_bindings', {})
    monkeypatch.setattr(sessions, '_loaded_paths', set())
    monkeypatch.setattr(conversation_db, '_ckpt_schedule', None)
    monkeypatch.setattr(conversation_db, '_ckpt_apply', None)
    db = conversation_db.ConversationDB(str(tmp_path / 'chat.db'))
    user, agent = db.get_or_create_agent('user', 'human'), db.get_or_create_agent('agent')
    store = sessions.SessionStore(db.db_path, 'messages', sessions.pair_owner(user, agent))
    binding = store.begin(store.create()['id'])
    with runtime_work.scope('request'), sessions.scope(binding), sessions.effect_scope(binding):
        sessions.bind_task('script-repair')
        yield binding
    store.finish(binding)
