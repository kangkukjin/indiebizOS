"""부품 시험은 개인 원장과 관계없이 임시 몸에 라디오를 보유한다."""
import sys
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1]
ROOT = next(p for p in PACKAGE.parents if (p / "backend/boot_paths.py").is_file())
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401


@pytest.fixture(autouse=True, scope="session")
def installed_radio(tmp_path_factory):
    import json
    from edition_parts import build_overlay
    from vocabulary_state import invalidate_inventory

    body = tmp_path_factory.mktemp("radio-body")
    data = body / "data"
    (data / "parts").mkdir(parents=True)
    for name in ("ibl_nodes.yaml", "api_registry.yaml", "member_manifest.json",
                 "vocabulary_policy.yaml", "packages", "ibl_nodes_src"):
        (data / name).symlink_to(ROOT / "data" / name)
    (data / "parts/radio").symlink_to(PACKAGE, target_is_directory=True)
    overlay = build_overlay(body, data / "ibl_nodes.yaml")
    (data / "parts/.catalog.json").write_text(json.dumps(overlay))
    (data / "vocabulary").mkdir()
    (data / "vocabulary/activation.json").write_text(json.dumps(
        {"version": 1, "revision": 1, "active": {"radio": True}}))
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("INDIEBIZ_BASE_PATH", str(body))
        patch.delenv("INDIEBIZ_CODE_ROOT", raising=False)
        # 회원 실행 시험은 이 몸의 경로를 명시적으로 넘긴다.
        invalidate_inventory()
        yield
        invalidate_inventory()
