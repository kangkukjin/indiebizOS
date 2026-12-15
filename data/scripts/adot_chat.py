"""에이닷올 공개 웹 채팅."""
from web_ai_chat import Site

# 전역 '응답이 도착했어요' 표시는 다음 턴 도중에도 남는다. 이번 사용자 말풍선
# 뒤에 새로 붙은 답변과 완료 시각을 같은 DOM 판본에서 읽는다.
_READ_TURN = r"""
({turn, prompt}) => {
    if (document.querySelector('[role="dialog"][aria-modal="true"]')) return {blocked: true};
    const main = document.querySelector('main.modu-chat__body');
    if (!main) return false;
    const questions = main.querySelectorAll(':scope > .modu-user-bubble');
    if (questions.length !== turn) return false;
    const last = questions[turn - 1];
    const text = last.querySelector('.modu-user-bubble__text')?.textContent;
    if (text?.trim() !== prompt.trim()) return false;
    const parts = [];
    for (let el = last.nextElementSibling; el; el = el.nextElementSibling) {
        if (el.matches('.modu-message-list__time')) {
            if (!el.innerText.trim()) return false;
            const answer = parts.join('\n\n').trim();
            return answer ? {answer} : {unsupported: true};
        }
        if (el.matches('.modu-message-list__flow')) {
            for (const md of el.querySelectorAll('.modu-md')) {
                if (md.innerText.trim()) parts.push(md.innerText.trim());
            }
        }
    }
    return false;
}
"""


SITE = Site("에이닷올", "https://all.adot.ai/", "/modu", "메시지 입력창", "전송 버튼", _READ_TURN)


if __name__ == "__main__":
    from agent_directory import direct_chat
    direct_chat(SITE)
