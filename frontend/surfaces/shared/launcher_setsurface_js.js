/* 본문·입력창의 원래 크기(.875rem = 14px)를 기준으로 원격런처만 조절한다. */
(function(){
  const group = document.getElementById('cpFont');
  if (!group || window.__PORTAL || window.__MEMBER) return;
  group.hidden = false;
  const key = 'launcher-chat-font-px';
  const buttons = Array.from(group.querySelectorAll('button'));
  function apply(size){
    document.documentElement.style.fontSize = (16 * Number(size) / 14) + 'px';
    buttons.forEach(button => button.setAttribute('aria-pressed', String(button.value === size)));
  }
  let saved;
  try { saved = localStorage.getItem(key); } catch(e) {}
  apply(buttons.some(button => button.value === saved) ? saved : '14');
  buttons.forEach(button => {
    button.onclick = () => {
      apply(button.value);
      try { localStorage.setItem(key, button.value); } catch(e) {}
      group.scrollIntoView({block:'nearest'});
    };
  });
})();

/* ===== 표면 토글 ===== */
function setSurface(s){
  if(s!=='autopilot' && typeof apStopVoice==='function')apStopVoice();
  surface=s;
  /* 포식은 표면 탭이 아니라 앱모드의 앱 — 탭 하이라이트는 '앱'에 매핑, 탭 없는 표면은 건너뜀 */
  const hl=(s==='forage')?'app':s;
  ['autopilot','manual','app','forage','warehouse'].forEach(k=>{
    const t=document.getElementById('t-'+k); if(t) t.classList.toggle('on',k===hl);
    document.getElementById('p-'+k).classList.toggle('on',k===s);
  });
  if(s==='app' && !appHomeRendered) renderAppHome();
  if(s==='forage' && !fgInit){ fgInit=true; fgNav('board'); }
  if(s==='warehouse') whLoad(WH_LEVEL);
  if(typeof _npSync==='function') _npSync();  /* 미니플레이어=앱모드 전용 — 표면이 바뀌면 다시 판단 */
}
