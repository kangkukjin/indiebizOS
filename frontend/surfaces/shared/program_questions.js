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

/* 돌고 있는 반복의 한 행을 보고, 그 결과가 목록에 들어가는 것을 보류하고, 고친 결과를 넣는다(ibl_run_parts).
   나머지 행은 계속 돈다. 화면은 서버가 준 options 에 있는 행동만 내놓는다. */
const PART_STATE = {accepted:'보류 요청됨', held:'보류 중', selected:'결정됨 · 합류 대기', joined:'합류함', released:'보류 풀림'};
const PART_RUN = {in_progress:'도는 중', done:'끝남', failed:'실패', unknown:''};
const PART_REASON = {original_failed:'그 행이 실패해 보류가 풀렸습니다', run_ended:'실행이 끝났습니다',
  boundary_not_reached:'그 자리에 닿지 못했습니다', value_not_transportable:'옮길 수 없는 값입니다'};

function partText(value) {
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2);
}

function partBlock(parent, title, value) {
  questionElement(parent, 'div', title, 'color:#776e62;font-size:13px;margin-top:12px');
  return questionElement(parent, 'pre', partText(value),
    'white-space:pre-wrap;max-height:24vh;overflow:auto;background:#f5f2ed;padding:10px;margin:4px 0;border-radius:8px;font:13px/1.45 ui-monospace,monospace');
}

async function showProgramPart(post, run, partId) {
  const box = questionDialog('행 살펴보기');
  const body = questionElement(box, 'div');
  const error = questionElement(box, 'div', '', 'color:#aa3925;white-space:pre-wrap');
  error.setAttribute('role', 'alert');
  const act = async (op, extra) => {
    error.textContent = '';
    try {
      const out = await post('part', {task_ref:run.task_ref, op, part_id:partId, request_id:crypto.randomUUID(), ...extra});
      if (out.success === false) error.textContent = out.error || '접수되지 않았습니다.';
      await load(out);
    } catch (e) { error.textContent = e.message; }
  };
  async function load(last) {
    let part;
    try {
      part = (await post('part', {task_ref:run.task_ref, op:'view', part_id:partId, include:['inputs','original','sources','candidates']})).part;
    } catch (e) { body.replaceChildren(); questionElement(body, 'p', e.message); return; }
    body.replaceChildren();
    box.querySelector('h2').textContent = part.row + '번째 행' + (part.label ? ' · ' + part.label : '');
    questionElement(body, 'div', [PART_RUN[part.execution], PART_STATE[part.state] || '보류하지 않음',
      part.reason && PART_REASON[part.reason]].filter(Boolean).join(' · '), 'color:#776e62;font-size:13px');
    if ('item' in part) partBlock(body, '입력', part.item);
    if (part.original_ready) partBlock(body, '원안(이 행이 낸 결과)', part.original);
    else questionElement(body, 'p', part.execution === 'unknown'
      ? '이 행의 내용은 기록에 남아 있지 않습니다. 보류하면 실행이 이 자리까지 다시 돌아 이 행의 결과를 남기고 기다립니다.'
      : '이 행은 아직 끝나지 않았습니다. 지금 보류해 두면 끝난 뒤 결과가 목록에 들어가지 않고 기다립니다.');
    const sources = (part.evidence || []).filter(e => 'returned' in e);
    if (sources.length) partBlock(body, '이 행이 받은 자료 ' + sources.length + '건', sources.map(e =>
      (e.action || e.kind) + (e.line ? ' (' + e.line + '줄)' : '') + '\n' + partText(e.returned)).join('\n\n'));
    const options = part.options || [];
    if (options.includes('propose')) {
      questionElement(body, 'div', '고쳐서 넣기 — 원안을 고친 뒤 확인을 누르세요. 칸의 종류와 이름은 그대로여야 합니다.', 'color:#776e62;font-size:13px;margin-top:14px');
      const edit = questionElement(body, 'textarea', null,
        'display:block;box-sizing:border-box;width:100%;min-height:120px;background:white;color:#302c28;border:1px solid #cbc4ba;border-radius:8px;padding:9px;font:13px/1.45 ui-monospace,monospace');
      edit.value = partText(last?.value ?? part.original);
      const row = questionElement(body, 'div', null, 'display:flex;justify-content:flex-end;gap:8px;margin-top:8px');
      questionButton(row, '고친 값 확인', () => {
        let value;
        try { value = JSON.parse(edit.value); } catch { error.textContent = '값의 형식(JSON)이 올바르지 않습니다.'; return; }
        void act('propose', {revision:part.revision, value});
      });
    }
    for (const c of part.candidates || []) {
      partBlock(body, '수정본' + ((c.checks.find(k => k.check === 'changed')?.fields || []).length ?
        ' — 바뀐 칸: ' + c.checks.find(k => k.check === 'changed').fields.join(', ') : ' — 원안과 같음'), c.value);
      if (options.includes('resolve:candidate')) questionButton(questionElement(body, 'div', null, 'display:flex;justify-content:flex-end'),
        '이 수정본 넣기', () => act('resolve', {revision:part.revision, choice:'candidate', candidate_ref:c.candidate_ref}), true);
    }
    const actions = questionElement(body, 'div', null, 'display:flex;flex-wrap:wrap;justify-content:flex-end;gap:8px;margin-top:16px');
    if (options.includes('hold')) questionButton(actions, '결과 보류', () => act('hold', {revision:part.revision}), true);
    if (options.includes('resolve:original')) questionButton(actions, '원안으로 계속', () => act('resolve', {revision:part.revision, choice:'original'}));
    questionButton(actions, '닫기', () => box.close());
  }
  box.showModal();
  await load();
  return new Promise(resolve => box.addEventListener('close', resolve));
}

async function showProgramRun(post, run) {
  const box = questionDialog('행 고르기');
  questionElement(box, 'div', run.code, 'color:#776e62;font:12px/1.4 ui-monospace,monospace;max-height:4.4em;overflow:hidden');
  const items = questionElement(box, 'div', null, 'display:grid;gap:6px;margin:12px 0 18px');
  questionButton(box, '닫기', () => box.close());
  let open = false;
  async function load() {
    if (open) return;
    try {
      const fresh = (await post('parts', {})).items.find(r => r.task_ref.task_id === run.task_ref.task_id);
      const rows = [];
      for (const join of fresh ? fresh.parts.joins : []) {
        const page = (await post('part', {task_ref:run.task_ref, op:'view', join_id:join.join_id, limit:200})).rows;
        rows.push([join, page]);
      }
      items.replaceChildren();
      if (!rows.length) questionElement(items, 'p', '지금 고를 수 있는 행이 없습니다. 결과가 이미 다음 계산으로 넘어갔거나 실행이 끝났습니다.');
      for (const [join, page] of rows) {
        questionElement(items, 'div', page.note || page.total + '행 중 ' + join.done + '행 끝' + (join.failed ? ' · 실패 ' + join.failed : ''),
          'color:#776e62;font-size:13px');
        for (const r of page.items) questionButton(items, r.row + '. ' + (r.label || '') + '\n' +
          ([PART_RUN[r.execution], PART_STATE[r.state]].filter(Boolean).join(' · ') || '보류하지 않은 행'), async () => {
          open = true;
          try { await showProgramPart(post, run, r.part_id); } finally { open = false; }
          await load();
        }, r.state === 'accepted' || r.state === 'held');
        if (page.total > page.offset + page.items.length) questionElement(items, 'div', '앞의 ' + page.items.length + '행만 보입니다.', 'color:#776e62;font-size:13px');
      }
    } catch (e) { items.textContent = e.message; }
  }
  box.showModal();
  await load();
  const timer = setInterval(() => { if (!document.hidden) void load(); }, 3000);
  return new Promise(resolve => box.addEventListener('close', () => { clearInterval(timer); resolve(); }));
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
    questionElement(box, 'h2', '돌고 있는 반복', 'font-size:16px;line-height:1.4;margin:0 0 8px;font-weight:650');
    const runs = questionElement(box, 'div', null, 'display:grid;gap:10px;margin-bottom:18px');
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
      try {
        const live = (await post('parts', {})).items;
        runs.replaceChildren();
        if (!live.length) runs.textContent = '행을 고를 수 있는 실행이 없습니다. 여러 항목을 차례로 처리하는 실행이 도는 동안 여기에 나타납니다.';
        for (const run of live) {
          const rows = run.parts.joins.reduce((n, j) => n + (j.rows || 0), 0);
          questionButton(runs, (run.agent ? run.agent + ' · ' : '') + (run.state === 'running' ? '도는 중' : '보류 결정 대기') + ' · ' + rows + '행' +
            (run.parts.undecided ? ' · 보류 ' + run.parts.undecided : '') + '\n' + run.code.slice(0, 90), async () => {
            await showProgramRun(post, run);
            await load();
          }, run.state !== 'running');
        }
      } catch (e) { runs.textContent = e.message; }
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
export { programQuestions, showProgramQuestion, showProgramRun };
