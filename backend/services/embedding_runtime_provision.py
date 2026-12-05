"""embedding_runtime_provision.py — 첫 실행 임베딩 런타임 공급.

심층기억 회상(tree_recall)·노트북·블로그 검색은 기본 인코더(ko-sroberta)와 벡터 표(sqlite-vec)를 쓴다.
소스 설치는 bootstrap.py 가 requirements-ml.txt 로 깔지만, 설치 파일로 깐 몸(특히 윈도우)에는 이 런타임이
번들돼 있지 않다. 이 모듈이 첫 실행에 userData/pylibs 로 설치한다(runtime_utils.install_python_dependency).

전부 백그라운드·멱등·시끄럽게(로그). 이미 갖춰졌으면 아무것도 안 한다. 실패해도 부팅·본체엔 영향 없이
각 검색이 낱말(키워드) 폴백으로 계속 돈다. 모델 가중치는 인코더를 처음 쓸 때 라이브러리가 받아 온다.
"""
import threading

import runtime_work

_RUNTIME_PACKAGES = ("sqlite-vec", "sentence-transformers")


def _libs_present() -> bool:
    try:
        import sentence_transformers  # noqa: F401
        return True
    except Exception:
        return False


def ensure_runtime_libs() -> bool:
    """sentence-transformers(+torch) · sqlite-vec 를 userData/pylibs 에 설치. 이미 있으면 즉시 True."""
    if _libs_present():
        return True
    print("[임베딩런타임] 설치 시작 — 최초 1회, 수백MB~수GB 다운로드(torch 포함) …")
    from runtime_utils import install_python_dependency
    ok = True
    for pkg in _RUNTIME_PACKAGES:
        r = install_python_dependency(pkg, timeout=1800)
        state = "OK" if r.get("success") else f"실패 — {r.get('message')}"
        print(f"[임베딩런타임] {pkg}: {state}")
        if not r.get("success") and pkg == "sentence-transformers":
            ok = False
    return ok and _libs_present()


def provision_async(enabled: bool = True):
    """첫 실행 임베딩 런타임 공급을 백그라운드로 수행. 이미 갖춰졌으면 조용히 끝난다.

    데스크탑 진입점(api.py)에서 호출한다 — 폰-자아는 대상이 아니다(호출 안 함).
    """
    if not enabled:
        return

    def _run():
        # ★완비 점검(_libs_present)은 import sentence_transformers(=torch)라 점검 자체가
        #   무겁다(2026-08-31 윈도우 실측: 14.0초 — 부팅 23.5초의 60%). 점검부터 스레드 안에서.
        if _libs_present():
            return
        try:
            if ensure_runtime_libs():
                print("[임베딩런타임] ✅ 설치 완료 — 다음 요청부터 시맨틱 검색 활성")
            else:
                print("[임베딩런타임] ⚠️ 설치 실패 — 낱말 검색 폴백으로 동작. 네트워크 확인 후 재시작하면 재시도.")
        except Exception as e:
            print(f"[임베딩런타임] 공급 중 예외(무시): {e}")

    threading.Thread(target=runtime_work.bind_boot(_run), daemon=True, name="embedding-runtime-provision").start()
