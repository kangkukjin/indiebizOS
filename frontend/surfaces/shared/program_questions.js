/* IBL answer surface shared by desktop, remote, phone and signed member chat.
   Field names, labels and evidence are data. Never evaluate templates or HTML. */
function questionElement(parent, tag, text, style) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (style) el.style.cssText = style;
  parent.append(el);
  return el;
}

function questionDialog(title) {
  const box = questionElement(document.body, 'dialog', null,
    'width:min(460px,92vw);max-height:85dvh;overflow:auto;padding:22px;border:1px solid #ddd6cb;border-radius:16px;margin:auto;background:#fffdf9;color:#332f29;box-shadow:0 18px 65px #211c1740;font:15px/1.5 system-ui;overflow-wrap:anywhere');
  box.setAttribute('aria-label', title);
  questionElement(box, 'h2', title, 'font-size:19px;line-height:1.4;margin:0 0 12px;font-weight:650');
  box.addEventListener('close', () => box.remove());
  return box;
}

function questionButton(parent, text, action, primary = false) {
  const button = questionElement(parent, 'button', text,
    'cursor:pointer;border-radius:9px;padding:9px 13px;font:inherit;white-space:pre-line;text-align:left;border:1px solid #d8d2c8;' +
    (primary ? 'background:#255b4f;color:white' : 'background:white;color:#443d35'));
  button.type = 'button';
  button.onclick = action;
  return button;
}

function questionField(form, f, recurrenceOptions, inputType) {
  const label = questionElement(form, 'label', (f.label || f.key) + (f.required ? ' *' : ''), 'display:block;margin:14px 0');
  const kind = f.type || 'text';
  const paths = kind === 'files' || kind === 'images';
  const options = kind === 'recurrence' ? recurrenceOptions.map(([value, label]) => ({value, label})) : f.options;
  const el = questionElement(label, options ? 'select' : (kind === 'textarea' || paths) ? 'textarea' : 'input', null,
    'display:block;box-sizing:border-box;width:100%;background:white;color:#302c28;border:1px solid #cbc4ba;border-radius:8px;margin-top:5px;font:inherit;padding:9px');
  if (options) {
    el.multiple = !!f.multiple;
    if (!el.multiple) el.add(new Option(f.placeholder || '선택하세요', ''));
    options.forEach((o, i) => el.add(new Option(o.label, String(i))));
  } else if (kind === 'toggle') {
    el.type = 'checkbox';
    el.style.cssText = 'width:20px;height:20px;vertical-align:middle;margin-left:10px';
  } else {
    if (el.tagName === 'INPUT') el.type = kind === 'folder' ? 'text' : inputType(kind);
    else el.rows = 3;
    el.placeholder = f.placeholder || (paths ? '경로를 한 줄에 하나씩 입력하세요' : '');
    const picker = kind === 'folder' ? window.electron?.selectFolder :
      kind === 'files' ? window.electron?.selectFiles : kind === 'images' ? window.electron?.selectImages : null;
    if (picker) questionButton(form, '경로 선택', async () => {
      const picked = await picker();
      if (picked) el.value = Array.isArray(picked) ? picked.join('\n') : picked;
    });
  }
  el.required = !!f.required && kind !== 'toggle';
  return () => {
    if (kind === 'toggle') return el.checked;
    if (el.multiple) return Array.from(el.selectedOptions, o => options[Number(o.value)].value);
    if (!el.value) return null;
    if (paths) return el.value.split('\n').map(v => v.trim()).filter(Boolean);
    return options ? options[Number(el.value)].value : el.value;
  };
}

function questionSummary(q) {
  const age = Math.max(0, Math.floor(q.elapsed_s / 60));
  return (age ? age + '분 전' : '방금') + (q.agent ? ' · ' + q.agent : '') +
    (q.run_id ? ' · 실행 ' + q.run_id.slice(0, 8) : '') +
    (q.deadline ? ' · 기한 ' + new Date(q.deadline).toLocaleString() : '');
}

function showProgramQuestion(q, submit, recurrenceOptions, inputType, refresh = null) {
  const box = questionDialog(q.title);
  box.dataset.question = q.task_ref.task_id;
  questionElement(box, 'div', questionSummary(q), 'color:#776e62;font-size:13px');
  if (q.context) {
    const context = questionElement(box, 'div', null, 'white-space:pre-wrap;max-height:23vh;overflow:auto;background:#f5f2ed;padding:10px;margin:10px 0;border-radius:8px');
    if (Array.isArray(q.context)) q.context.forEach(row => questionElement(context, 'div',
      Object.entries(row).map(([k,v]) => k + ' · ' + (typeof v === 'object' ? JSON.stringify(v) : v)).join('\n'),
      'padding:6px;border-bottom:1px solid #ddd5ca'));
    else context.textContent = q.context;
  }
  const form = questionElement(box, 'form');
  const closed = q.state && q.state !== 'running';
  if (closed) questionElement(form, 'p', '닫힌 질문입니다. 대기 중인 실행을 계속할 수 있습니다.');
  const readers = closed ? [] : q.fields.map(f => questionField(form, f, recurrenceOptions, inputType));
  const error = questionElement(form, 'div', '', 'color:#aa3925');
  error.setAttribute('role', 'alert');
  const actions = questionElement(form, 'div', null, 'display:flex;flex-wrap:wrap;justify-content:flex-end;gap:8px;margin-top:18px');
  let done = false, busy = false;
  const send = async decline => {
    if (busy) return;
    busy = true;
    const values = Object.fromEntries(readers.map((read, i) => [q.fields[i].key, read()]));
    for (const b of actions.children) b.disabled = true;
    try {
      await submit({task_ref:q.task_ref, ...(closed ? {resume_only:true} : decline ? {decline:true} : {values})});
      done = true;
      box.close();
    } catch (e) {
      error.textContent = e.message;
      for (const b of actions.children) b.disabled = false;
    } finally { busy = false; }
  };
  box.oncancel = e => { if (busy) e.preventDefault(); };
  if (!closed) questionButton(actions, '거절', () => send(true));
  questionButton(actions, '나중에', () => box.close());
  questionButton(actions, closed ? '이어서 실행' : '답변 보내기', null, true).type = 'submit';
  form.onsubmit = e => { e.preventDefault(); void send(false); };
  box.showModal();
  return new Promise(resolve => {
    const timer = refresh && setInterval(async () => {
      try {
        if (!busy && !(await refresh()).some(item => item.task_ref.task_id === q.task_ref.task_id) && !busy) {
          done = true;
          box.close();
        }
      } catch { /* keep the form and the draft on transient network failures */ }
    }, 3000);
    box.addEventListener('close', () => { if (timer) clearInterval(timer); resolve(done); });
  });
}

function programQuestions(base, recurrenceOptions, inputType) {
  const post = async (path, body) => {
    const response = await fetch(base + '/ibl/' + path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
    const data = await response.json();
    if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : '질문을 확인할 수 없습니다.');
    return data;
  };
  const list = async () => (await post('questions', {})).items;
  const show = q => showProgramQuestion(q, body => post('answer', body), recurrenceOptions, inputType, list);
  const answer = async ref => {
    const q = (await list()).find(item => item.task_ref.task_id === ref.task_id && item.task_ref.owner === ref.owner);
    return q ? show(q) : true;
  };
  async function inbox() {
    const box = questionDialog('물음함');
    const items = questionElement(box, 'div', null, 'display:grid;gap:10px;margin-bottom:18px');
    questionButton(box, '닫기', () => box.close());
    async function load() {
      try {
        const questions = await list();
        items.replaceChildren();
        if (!questions.length) items.textContent = '답변을 기다리는 질문이 없습니다.';
        for (const q of questions) questionButton(items, q.title + '\n' + questionSummary(q), async () => {
          await show(q);
          await load();
        }).title = q.run_id || '';
      } catch (e) { items.textContent = e.message; }
    }
    box.showModal();
    await load();
  }
  function watch(session) {
    const seen = new Set();
    let stopped = false;
    const check = async () => {
      const id = session();
      if (!id || document.hidden || document.querySelector('dialog[open]')) return;
      try {
        const q = (await list()).find(item => item.session_id === id && !seen.has(item.task_ref.task_id));
        if (q && !stopped && id === session() && !document.querySelector('dialog[open]')) {
          seen.add(q.task_ref.task_id);
          await show(q);
        }
      } catch { /* reconnect on the next visible interval */ }
    };
    void check();
    const timer = setInterval(check, 4000);
    return () => { stopped = true; clearInterval(timer); };
  }
  return {answer, inbox, watch};
}

/* --- ESM export */
export { programQuestions, showProgramQuestion };
