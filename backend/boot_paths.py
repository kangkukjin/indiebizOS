"""boot_paths.py — 층 디렉토리 sys.path 부트스트랩 (2026-08-05 감사 ⑦ 물리 이동).

backend 모듈은 층 디렉토리(base/datastore/ibl/cognition/services/surface)에 물리적으로
살지만, **모듈 이름은 평면을 유지**한다(`import ibl_engine` 그대로) — 41개 패키지의
bare import·폰 번들(zip 안 평면)이 평면 이름을 전제하기 때문. 디렉토리는
층 선언(check_backend_layers가 실제 경로에서 소속을 파생)이고, import 해석은 이 모듈이
층 디렉토리를 sys.path 에 올려 해결한다.

사용: backend 를 sys.path 에 넣는 진입점(api.py·스크립트·conftest)이 곧바로
`import boot_paths` — import 자체가 설치(멱등).
"""
import os
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))

# 층 디렉토리 (아래→위). ★"data" 는 런타임 데이터 폴더(backend/data)와 충돌해 datastore.
LAYER_DIRS = ["base", "datastore", "ibl", "cognition", "services", "surface"]


def install() -> None:
    """층 디렉토리를 sys.path 에 등록 (멱등)."""
    for d in LAYER_DIRS:
        p = os.path.join(_HERE, d)
        if os.path.isdir(p) and p not in sys.path:
            sys.path.insert(0, p)


install()


def wire_signature() -> None:
    """서명 슬롯(ibl_signature_slot)에 *서명 계산자* 를 꽂는다 — 조립 뿌리(composition root)의 배선.

    이름 붙은 프로그램의 서명은 실행기(`[fn:]` 의 인자 누락 판정)가 정본이다. 표시 쪽이
    `${…}` 정규식으로 따로 세면 갈라지고, 갈라진 서명을 가르치면 가르친 대로 부른 호출이
    거절된다(09-06 실측 10/45). 슬롯(datastore)은 파서(ibl 층)를 import 할 수 없고(상향 간선),
    파서 쪽 자기등록은 진입점마다 손으로 심어야 해 샌다 — 모든 진입점이 이미 지나는 이 모듈
    한 곳이 배선처다. 계산자 본체는 첫 사용 때 import 된다(부트 비용 0).
    """
    try:
        import ibl_signature_slot
    except Exception:
        return

    def _signature(ibl_code: str):
        from ibl_v2_learning import signature
        return signature(ibl_code)

    ibl_signature_slot.set_signature_computer(_signature)


wire_signature()


def member_folder():
    """지금 주체가 회원이면 허브에 있는 그 회원의 폴더, 아니면 None."""
    import principal
    who = principal.current()
    if who.kind != principal.KIND_MEMBER or not who.id:
        return None
    from member_home import root
    return root(who.id)


def wire_function_store():
    """All definition writers share the compiler gate without upward imports."""
    import function_store

    def root(for_write=False):
        from workflow_store import _get_workflows_path
        member = member_folder()
        if member is not None:      # 회원의 정의는 회원의 폴더에 — 장치는 주인과 같다.
            path = member / 'data' / 'workflows'
            path.mkdir(parents=True, exist_ok=True)
            return path
        # 정의는 프로세스 소유 원장이다. 시험은 INDIEBIZ_BASE_PATH 로 별도 원장을 쓴다.
        return _get_workflows_path()

    def validate(before, after, changed):
        from function_library import validate_changes
        return validate_changes(before, after, changed)

    def register(*args, **kwargs):
        from function_library import register
        return register(*args, **kwargs)

    function_store.wire(root, validate, register)

    try:
        import noun_observations
    except ModuleNotFoundError:     # 제어 기반은 이 모듈이 없던 앞 세대를 받침으로도 뜬다(control_base.verify).
        return

    def folder(member_id):
        from member_home import root as home
        return home(member_id)
    noun_observations.wire(folder)


wire_function_store()
