"""회원 대화창 화면의 조립 — 틀 하나에 공유 음성 스크립트와 대화창 스크립트를 넣는다."""
import time

from surface_assets import asset_snapshot, read_asset, render_template
from surface_pwa import with_install


@asset_snapshot()
def talk_html():
    def inline(script):
        return script.replace('</script', '<\\/script')
    from launcher_app_autopilot import load_chat_js
    from launcher_render_core import load_conversation_js, load_core_js
    html = render_template('member/talk.html', style=read_asset('member/talk.css'),
                           now=str(int(time.time())), voice_js=inline(load_chat_js()),
                           talk_js=inline(load_core_js() + load_conversation_js() + read_asset('member/talk.js')))
    return with_install(html, '#gate .talk-install', compact='#talk .talk-install')
