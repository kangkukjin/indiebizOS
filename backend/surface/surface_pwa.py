"""각 웹앱의 현재 문서에만 설치 동작을 붙인다. 새 공개 경로나 앱 목록은 없다."""
from html import escape

from surface_assets import read_asset


def with_install(html: str, target: str, *, compact: str = "") -> str:
    """등록·로그인 화면과 (자동 로그인 시) 상단 도구막대에 같은 설치 동작을 제공한다."""
    if 'rel="manifest"' not in html:
        return html
    try:
        widget = read_asset("shared/pwa-install.html")
    except KeyError:
        # 서버 갱신 후 이전 화면 판본이 아직 활성화되어 있을 수 있다.
        return html
    widget = widget.replace("@@target@@", escape(target)).replace("@@compact@@", escape(compact))
    return html.replace("</head>", widget + "</head>", 1)
