"""회원 대화창 화면의 조립 — 틀 하나에 공유 음성 스크립트와 대화창 스크립트를 넣는다."""
import time

from surface_assets import asset_snapshot, read_asset, render_template
from surface_pwa import with_install


@asset_snapshot()
def talk_html():
    def inline(script):
        return script.replace('</script', '<\\/script')
    # 음성 연결은 원격런처·폰과 같은 스크립트를 쓴다(끝의 ESM export 만 뗀다).
    voice = read_asset('shared/chat-voice.js').split('/* --- ESM export', 1)[0]
    html = render_template('member/talk.html', style=read_asset('member/talk.css'),
                           now=str(int(time.time())), voice_js=inline(voice),
                           talk_js=inline(read_asset('member/talk.js')))
    return with_install(html, '#gate .talk-install', compact='#talk .talk-install')
