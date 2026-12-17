"""face_gate.py — 공개 서빙의 공용 관문: Worker 시크릿 검증과 방문자 IP.

세션 없이 도달하는 공개 라우트(공개파일·가족신문·게시판·정기보고·포털·공개 면)가 통과하는 근거는
`_check_secret` 하나다 — 공개 Worker(또는 직접 서빙 게이트웨이)만 가진 시크릿을 헤더로 받는다.
이 함수가 다섯 모듈에 복붙돼 있던 것을 여기 한 벌로 모았다(2026-12-17, 공개 페이지 범용 경로 1단계 —
docs/PUBLIC_PAGE_GENERAL_PATH_DESIGN_2026_12_17.md §3.1).

★`scripts/check_public_routes.py` 는 라우트마다 `_check_secret` 이라는 **이름의 호출**을 찾는다. 공개 라우트는
이 함수를 import 해서 직접 부른다 — 헬퍼로 한 겹 더 감싸면 그 가드가 못 따라갈 수 있다.
"""
import os
from pathlib import Path

from fastapi import HTTPException, Request

_ROOT = Path(__file__).resolve().parent.parent.parent


def _read_env(name: str) -> str:
    v = os.environ.get(name, "")
    if v:
        return v
    envp = _ROOT / ".env"
    if envp.exists():
        try:
            for line in envp.read_text(encoding="utf-8").splitlines():
                if line.strip().startswith(name + "="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
        except Exception:
            pass
    return ""


def _check_secret(secret_header: str) -> None:
    secret = _read_env("SHOWCASE_ORIGIN_SECRET")
    if not secret or secret_header != secret:
        raise HTTPException(status_code=403, detail="forbidden")


def _client_ip(request: Request, x_client_ip: str) -> str:
    """방문자 IP — Worker 가 실어 준 X-Client-Ip 우선(터널 뒤에서는 소켓 주소가 방문자가 아니다)."""
    return x_client_ip or (request.client.host if request.client else "")
