"""글·파일을 받는 범용 등록 스크립트(HTML뽑기·JSON훑기·글도구)가 함께 쓰는 입출력."""
import json
import os
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend" / "base"))
try:
    from runtime_utils import expand_body_path
except Exception:  # noqa: BLE001 — 몸 밖에서 단독으로 돌 때
    expand_body_path = os.path.expanduser


class InputError(ValueError):
    """호출자가 고칠 수 있는 입력 문제. 글이 그대로 거절문이 된다."""


def resolve(raw) -> Path:
    """상대 경로는 [self:read] 와 같은 자리(부른 프로젝트 폴더)에서 푼다."""
    raw = str(raw)
    if raw == "~turn" or raw.startswith(("~turn/", "~turn\\")):
        # 작업 폴더의 실제 자리는 부른 IBL 턴만 안다 — 자식 프로세스는 풀 수 없다.
        raise InputError("path: ~turn 은 스크립트 안에서 풀 수 없습니다. [self:write]·[self:list]가 돌려준 .path 를 넘기세요.")
    path = Path(expand_body_path(raw))
    if not path.is_absolute():
        path = Path(os.environ.get("INDIEBIZOS_PROJECT_PATH") or _REPO) / path
    if path.is_dir():
        raise InputError(f"path: 폴더입니다. 파일 하나를 주세요: {path}")
    if not path.is_file():
        raise InputError(f"path: 파일이 없습니다: {path}")
    return path


def run(work) -> int:
    """stdin 의 args 로 work 를 부르고 JSON 하나를 stdout 에 쓴다."""
    try:
        args = json.loads(sys.stdin.read() or "{}")
        result = work({k: v for k, v in args.items() if v is not None})
        out = json.dumps(result, ensure_ascii=False, allow_nan=False)
    except Exception as e:  # noqa: BLE001 — 까닭을 값으로 돌려준다
        why = str(e) if isinstance(e, InputError) else f"{type(e).__name__}: {e}"
        print(json.dumps({"success": False, "error": why}, ensure_ascii=False))
        return 1
    print(out)
    return 0
