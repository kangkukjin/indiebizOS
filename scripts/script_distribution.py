"""추적된 .origin을 기준으로 설치본에서 제외할 개인 스크립트 폴더를 찾는다."""
from pathlib import Path


def user_script_dirs(root: Path, paths) -> set[Path]:
    return {
        path.parent for path in paths
        if path.name == ".origin" and path.parent != Path(".")
        and (root / path).read_text(encoding="utf-8").strip().lower() == "user"
    }


def user_script_files(registry: Path) -> set[str]:
    """data/scripts/registry.yaml 에서 `origin: user` 를 선언한 항목의 file 이름 집합.

    계기 yaml 의 `origin: user` 와 같은 규약(2026-09-02 개통). 의존성 없이 라인 스캔 —
    최상위 키(들여쓰기 0, 콜론 종료)가 항목, 그 아래 `file:` 과 `origin:` 을 읽는다.
    """
    if not registry.is_file():
        return set()
    out, cur_file, cur_user = set(), None, False
    indent = None

    def _flush():
        if cur_file and cur_user:
            out.add(cur_file)

    for raw in registry.read_text(encoding="utf-8").splitlines():
        if raw and raw[:1] not in (" ", "\t", "#") and raw.rstrip().endswith(":"):
            _flush()
            cur_file, cur_user, indent = None, False, None
            continue
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        depth = len(raw) - len(raw.lstrip(" "))
        if indent is None:
            indent = depth
        if depth != indent:
            continue
        if s.startswith("file:"):
            import unicodedata
            cur_file = unicodedata.normalize("NFC", s.split(":", 1)[1].strip().strip("'\""))
        elif s.startswith("origin:"):
            cur_user = s.split(":", 1)[1].strip().strip("'\"").lower() == "user"
    _flush()
    return out
