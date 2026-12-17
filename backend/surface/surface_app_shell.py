"""공개 면과 포털 계기용 빌드. 런처의 앱 조각만 조립하며 개인별 자료는 포함하지 않는다."""
import hashlib
import html
import json

from launcher_render_core import load_core_js
from surface_assets import asset_snapshot, read_artifact, read_asset


def _before(text, marker):
    # 조립 경계가 이동하면 빌드에서 잡는다. 잘못된 조각을 조용히 싣지 않는다.
    return text[:text.index(marker)]


@asset_snapshot()
def build_shell():
    head = read_asset("remote/shell_head_html.html")
    style = head.split("<style>", 1)[1].split("</style>", 1)[0]
    css = (_before(style, "/* === 자율주행") +
           style[style.index("/* === 앱 ==="):style.index("/* === 포식")] +
           style[style.index("/* === 데스크탑"):style.index("/* 조종실 하단 정보")])
    common = read_asset("shared/launcher_common_js.js")
    render = read_asset("remote/launcher_render_js.js")
    display = read_asset("remote/display.js")
    return "\n".join((
        "const IS_PHONE=false;",
        "document.head.appendChild(document.createElement('style')).textContent=" + json.dumps(css, ensure_ascii=False) + ";",
        _before(common, "async function checkSession()"),
        load_core_js(),
        _before(read_asset("remote/launcher_appmode_head_js.js"), "document.addEventListener("),
        read_asset("remote/launcher_appmode_rest_js.js"),
        _before(render, "/* ================= 포식"),
        _before(display, "function cpAttr("),
    ))


def shell_asset():
    try:
        data = read_artifact("app-shell.js")
    except (FileNotFoundError, ValueError):
        # 첫 설치 또는 이 묶음이 없던 판본에서는 선택된 자산 스냅샷을 쓴다.
        data = build_shell().encode()
    return hashlib.sha256(data).hexdigest() + ".js", data


def app_html(payload):
    inst = payload["instrument"]
    title = html.escape(inst.get("name", ""))
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    name, _ = shell_asset()
    panel = read_asset("remote/shell_panel_app_html.html")
    dependencies = ""
    def views(value):
        if isinstance(value, dict):
            yield value.get("type")
            for child in value.values():
                yield from views(child)
        if isinstance(value, list):
            for child in value:
                yield from views(child)

    types = set(views(inst))
    for line in read_asset("remote/shell_head_html.html").splitlines():
        if line.startswith(("<script ", "<link ")) and (
                ("map" in types and "/leaflet@" in line) or
                (types.intersection({"media_player", "map"}) and "/hls.js@" in line)):
            dependencies += line
    return (f'<!doctype html><html lang="ko"><meta charset="utf-8"><title>{title}</title>'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'{dependencies}<script>window.__PORTAL={data}</script>'
            f'<script defer src="/p/_shell/{name}"></script>'
            f'<body><div id="login" hidden></div><div class="app" id="app">{panel}</div></body></html>')
