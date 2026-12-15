"""이음큐브 공개 웹 채팅. 화면의 질문과 연결된 최종 텍스트만 읽는다."""
from datetime import datetime, timedelta, timezone

from web_ai_chat import ChatError, Site, check_site

# 일반 innerText에는 답변이 없다. 열린 Shadow DOM의 본문에서 추천 질문을 제외한다.
_READ_TURN = r"""
({turn, prompt}) => {
    if (document.querySelector('[role="dialog"][aria-modal="true"]')) return {blocked: true};
    const messages = [...document.querySelectorAll(
        '[role="article"][aria-label="내 질문"],[role="article"][aria-label="AI 답변"]')];
    const questions = messages.filter(el => el.getAttribute('aria-label') === '내 질문');
    if (questions.length !== turn) return false;
    const question = questions.at(-1);
    if (question.querySelector('dds-chat-bubble')?.textContent.trim() !== prompt.trim()) return false;
    const reply = messages[messages.indexOf(question) + 1];
    if (!reply || reply.getAttribute('aria-label') !== 'AI 답변' ||
        reply.getAttribute('aria-busy') !== 'false') return false;
    const parts = [];
    for (const host of reply.querySelectorAll('aurora-ui')) {
        if (!host.shadowRoot) return false;
        // JSON은 본문 대신 코드 블록으로 올 수 있다. 언어명과 복사 버튼은 제외한다.
        const nodes = host.shadowRoot.querySelectorAll('aurora-text, aurora-code pre');
        for (const el of nodes) {
            if (el.closest('aurora-button, dds-chat-suggestion') ||
                el.parentElement?.closest('aurora-text, aurora-code pre')) continue;
            const body = el.matches('pre') ? (el.querySelector('code') || el) : el;
            if (body.innerText.trim()) parts.push(body.innerText.trim());
        }
    }
    if (parts.length) return {answer: parts.join('\n')};
    return reply.querySelector('[aria-label="복사하기"]') ? {unsupported: true} : false;
}
"""

SITE = Site("이음큐브", "https://ai.daum.net/moai?w=ai", "/moai", "질문 입력", "전송", _READ_TURN)


def trends(site, page):
    """질문을 전송하지 않고 순위표 자체를 한 시점에 읽는다."""
    page.set_default_timeout(15000)
    page.goto(site.home, wait_until="domcontentloaded")
    check_site(site, page)
    page.get_by_role("button", name="실시간 트렌드 전체 보기", exact=True).click()
    panel = page.locator(".aio-chat-trend-sheet__panel")
    panel.locator(".aio-chat-trend__keyword").first.wait_for()
    check_site(site, page)
    snapshot = panel.evaluate("""el => ({
        as_of: el.querySelector('.aio-chat-trend-sheet__update')?.innerText.trim(),
        items: [...el.querySelectorAll('.aio-chat-trend-sheet__list li')].map(row => ({
            rank: Number(row.querySelector('.aio-chat-trend__rank')?.firstChild?.textContent),
            keyword: row.querySelector('.aio-chat-trend__keyword')?.innerText.trim(),
            change: row.querySelector('[role="img"]')?.getAttribute('aria-label') || ''
        }))
    })""")
    if not snapshot.get("as_of") or not snapshot["items"] or any(
            r.get("rank") != n or not r.get("keyword") for n, r in enumerate(snapshot["items"], 1)):
        raise ChatError("INCOMPLETE_TABLE", "실시간 트렌드 기준 시각과 순위표를 확인하세요.")
    return dict(snapshot, success=True, verified=True, surface=site.surface,
                observed_at=datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds"))


if __name__ == "__main__":
    from agent_directory import direct_chat
    direct_chat(SITE, readers={"trends": trends})
