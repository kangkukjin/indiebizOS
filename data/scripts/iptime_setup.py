"""최초 등록 또는 대상 교체. IBL 및 에이전트와 독립된 맥 터미널에서만 실행."""
import getpass
import sys
import warnings

from iptime_client import Router
from iptime_local import RouterError, origin, profile


def main():
    if not sys.stdin.isatty():
        raise RouterError("이 맥의 터미널에서 setup.command를 직접 실행하세요.")
    print("IndieBiz OS · ipTIME 연결\n.env에 IPTIME 설정이 있으면 키체인보다 우선합니다. 로그인과 상태 조회에 성공하면 키체인 등록값을 교체합니다.")
    address = origin(input("관리 주소 [http://192.168.0.1]  ").strip() or "http://192.168.0.1")
    if address.startswith("http:"):
        print("HTTP는 암호를 평문으로 보냅니다. 신뢰하는 내부망에서만 사용하세요.")
        if input(f"{address}에 HTTP로 연결할까요? [y/N]  ").strip().lower() != "y":
            return
    user = input("공유기 관리자 이름  ").strip()
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            password = getpass.getpass("공유기 관리자 암호 (표시되지 않음)  ")
        except getpass.GetPassWarning:
            raise RouterError("암호를 숨길 수 없어 등록을 중단했습니다.") from None
    if not user or not password:
        raise RouterError("관리자 이름과 암호가 필요합니다.")
    settings = dict(address=address, user=user, password=password)
    with Router(settings) as router:
        info = router.call("system/info")
        if not isinstance(info, dict) or not info:
            raise RouterError("상태 조회에 실패했습니다. 등록하지 않았습니다.")
    profile(save=settings)
    print("키체인에 저장했습니다. IndieBiz OS에서 ‘공유기 상태 보여줘’로 확인하세요.")


if __name__ == "__main__":
    try:
        main()
    except RouterError as exc:
        print(exc)
        sys.exit(1)
    except (KeyboardInterrupt, EOFError):
        sys.exit(1)
