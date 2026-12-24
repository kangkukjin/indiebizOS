/* 회원 대화창 — 대화창 하나. 등록은 이 기기 안에서 만든 서명 열쇠와 관리자의 허락으로 한다(비밀번호 없음).
   음성 연결은 원격런처·폰과 같은 createChatVoice 를 쓴다. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const skew = SERVER_NOW - Date.now() / 1000;
const encoder = new TextEncoder();
const hex = buffer => Array.from(new Uint8Array(buffer), byte => byte.toString(16).padStart(2, '0')).join('');
const base64 = buffer => btoa(String.fromCharCode(...new Uint8Array(buffer)));
const IDLE_MS = 30000;
let device = null;

/* ---- 이 기기의 열쇠 (IndexedDB — 개인키는 꺼낼 수 없는 채로 브라우저가 보관한다) ---- */
function idb(mode, work) {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open('indiebiz-talk', 1);
    open.onupgradeneeded = () => open.result.createObjectStore('device');
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const database = open.result;
      const transaction = database.transaction('device', mode);
      const request = work(transaction.objectStore('device'));
      transaction.oncomplete = () => { database.close(); resolve(request.result); };
      transaction.onerror = transaction.onabort = () => { database.close(); reject(transaction.error); };
    };
  });
}
const saveDevice = () => idb('readwrite', store => store.put(device, 'self'));

async function signed(path, body) {
  const raw = JSON.stringify(body);
  const stamp = String(Math.round(Date.now() / 1000 + skew));
  const nonce = hex(crypto.getRandomValues(new Uint8Array(16)));
  const digest = hex(await crypto.subtle.digest('SHA-256', encoder.encode(raw)));
  const signature = await crypto.subtle.sign({name:'ECDSA', hash:'SHA-256'}, device.keys.privateKey,
    encoder.encode(['POST', path, digest, stamp, nonce].join('\n')));
  let response;
  try {
    response = await fetch(path, {method:'POST', cache:'no-store', body:raw, headers:{
      'content-type':'application/json', 'x-member-time':stamp, 'x-member-nonce':nonce,
      'x-member-signature':base64(signature)}});
  } catch { throw Error('서버에 연결하지 못했습니다. 네트워크를 확인해 주세요.'); }
  return response;
}
async function call(path, body) {
  if (path === '/m/talk/messages') body = {...pc.binding(), ...body};
  const response = await signed(path, body);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = Error(typeof data.detail === 'string' ? data.detail : '요청을 처리하지 못했습니다 (HTTP ' + response.status + ').');
    error.status = response.status;
    throw error;
  }
  return data;
}

/* ---- 등록 ---- */
let watchTimer, retry = null, approvals = 0;
function gate(title, text, options = {}) {
  clearTimeout(watchTimer);
  $('talk').hidden = true; $('gate').hidden = false;
  $('gateTitle').textContent = title; $('gateText').textContent = text;
  $('enrollForm').hidden = !options.form;
  $('gateCode').hidden = !options.code; $('gateCode').textContent = options.code || '';
  retry = options.retry || null; $('gateRetry').hidden = !retry;
  $('gateBack').hidden = !options.back;
}
const FORM_TEXT = '비밀번호는 없습니다.\n이름을 적어 요청하면 관리자가 허락한 뒤 이 기기에서 바로 열립니다.';

async function boot() {
  pc.disconnect();
  stopVoice();
  if (device.key) {
    try { return openTalk(await call('/m/talk/hello', {key:device.key})); }
    catch (error) {
      if (error.status !== 401) return gate('지금은 열 수 없습니다', error.message, {retry:boot});
      try { localStorage.removeItem(selectionKey()); } catch {}
      device.key = ''; delete device.conversation; await saveDevice();
    }
  }
  if (device.requestId) return watch();
  gate('이 기기를 등록합니다', FORM_TEXT, {form:true});
}
async function watch() {
  clearTimeout(watchTimer);
  let result;
  try { result = await call('/m/talk/enroll/status', {request_id:device.requestId, public_key:device.publicKey}); }
  catch (error) { return gate('등록을 확인하지 못했습니다', error.message, {retry:watch}); }
  if (result.state === 'approved') {
    if (++approvals > 2) return gate('지금은 열 수 없습니다', '등록은 되어 있지만 연결하지 못했습니다.', {retry:() => { approvals = 0; boot(); }});
    device.key = result.key; await saveDevice();
    return boot();
  }
  if (result.state === 'pending') {
    // 이 PC 에 먼저 등록된 앱(AI 에이전트 앱)이 받아 주는 요청 — 관리자를 다시 거치지 않고 그 앱의 회원에 이어진다.
    if (device.linking) gate('이 PC의 등록된 앱에서 이어 주세요', '이 PC의 AI 에이전트 앱에서 아래 번호로 이어 주세요.\nindiebiz-ask link ' + result.code
      + '\n이어지면 이 화면이 바로 열립니다. 번호는 15분 동안 씁니다.', {code:result.code, back:true});
    else gate('관리자의 허락을 기다립니다', '관리자에게 아래 확인 번호를 알려 주세요.\n허락되면 이 화면이 바로 열립니다.', {code:result.code});
    watchTimer = setTimeout(watch, 3000);
    return;
  }
  const expired = device.linking && result.state === 'unknown';
  device.requestId = ''; device.linking = false; await saveDevice();
  gate('이 기기를 등록합니다', (result.state === 'rejected' ? '관리자가 앞의 요청을 받지 않았습니다.\n'
    : result.state === 'revoked' ? '이 기기의 등록이 해제되었습니다. 다시 요청할 수 있습니다.\n'
    : expired ? '잇기 번호의 시간이 지났습니다. 다시 요청해 주세요.\n' : '') + FORM_TEXT, {form:true});
}
async function requestEnroll(kind) {
  const name = $('enrollName').value.trim() || (kind === 'link' ? '대화앱' : '');
  if (!name) return $('enrollName').reportValidity();
  $('enrollButton').disabled = $('enrollLink').disabled = true;
  try {
    const result = await call('/m/talk/enroll', {request_id:crypto.randomUUID(), public_key:device.publicKey, name, kind});
    device.requestId = result.request_id; device.name = name; device.linking = kind === 'link';
    await saveDevice();
    await watch();
  } catch (error) { gate('이 기기를 등록합니다', error.message + '\n' + FORM_TEXT, {form:true}); }
  finally { $('enrollButton').disabled = $('enrollLink').disabled = false; }
}
$('enrollLink').addEventListener('click', () => requestEnroll('link'));
$('gateBack').addEventListener('click', async () => {
  clearTimeout(watchTimer);
  device.requestId = ''; device.linking = false; await saveDevice();
  gate('이 기기를 등록합니다', FORM_TEXT, {form:true});
});
$('enrollForm').addEventListener('submit', event => { event.preventDefault(); void requestEnroll('owner'); });
$('gateRetry').addEventListener('click', () => { const again = retry; if (again) again(); });

/* ---- 대화 ---- */
let conversation = '', log = [], spoken = null, voice = null, standby = '';
let shown = new Set(), notes = new Map();

function scrollDown() { const box = $('log'); box.scrollTop = box.scrollHeight; }
function linked(text) {
  const fragment = document.createDocumentFragment();
  let last = 0;
  for (const match of text.matchAll(/https?:\/\/[^\s<>"'）)\]]+/g)) {
    fragment.append(text.slice(last, match.index));
    const anchor = document.createElement('a');
    anchor.href = match[0]; anchor.textContent = match[0]; anchor.target = '_blank'; anchor.rel = 'noopener noreferrer';
    fragment.append(anchor);
    last = match.index + match[0].length;
  }
  fragment.append(text.slice(last));
  return fragment;
}
function bubble(kind, text) {
  $('empty').hidden = true;
  const element = document.createElement('div');
  element.className = 'bubble ' + kind;
  if (kind === 'agent') {
    const media = chatMedia.split(text);
    element.append(linked(media.text));
    chatMedia.append(element, media, async path => {
      if (path.startsWith('/') || path.includes(':')) return null;
      const response = await signed('/m/talk/file', {key:device.key, path});
      if (response.ok) return response.blob();
    });
  } else element.textContent = text;
  $('log').append(element);
  scrollDown();
  return element;
}
function said(role, text) {
  // 음성 받아쓰기는 조각으로 온다 — 같은 사람의 말이 이어지면 한 말풍선에 붙인다.
  if (!spoken || spoken.role !== role) {
    spoken = {role, element:bubble(role === 'user' ? 'me' : 'voice', ''), entry:{role, text:''}};
    log.push(spoken.entry);
  }
  spoken.entry.text += text;
  spoken.element.textContent = spoken.entry.text;
  scrollDown();
}
function interimBubbles(status) {
  // 중간 답변은 읽을 수 있게만 남긴다. 음성의 최근 대화(log)에는 최종 답만 들어간다.
  const note = notes.get(status.turn_id);
  const parts = status.interim || [];
  const previous = note?.interim || [];
  if (previous.length === parts.length && previous.every((el,i)=>el.textContent === parts[i])) return;
  for (const element of previous) element.remove();
  const elements = parts.map(text=>bubble('agent interim',text));
  if (note) {
    note.before(...elements);
    note.interim = elements;
  }
}
function writeHistory(turn) {
  wrote('user','me',turn.user);
  interimBubbles(turn);
  wrote('assistant','agent',turn.assistant);
}
function wrote(role, kind, text) {
  spoken = null;
  log.push({role, text});
  return bubble(kind, text);
}
const recent = () => log.filter(item => item.text.trim()).slice(-4)
  .map(item => ({role:item.role, text:item.text.trim().length > 600 ? item.text.trim().slice(0,585)+' …(이하 생략)' : item.text.trim()}));

let modern = false, lastTask = '', draft = null, epoch = 0;
const tracking = new Set(), uploadPaths = new WeakMap();
let waitingBox, observedTask, awaitingReply;
/* ---- PC 작업 폴더. 핸들은 현재 페이지와 대화 안에만 둔다. ---- */
const pc = (() => {
  const button = $('pcFolder'), settings = $('folderSettings'), confirm = $('folderConfirm');
  const TEXT_MAX = 128 * 1024;
  let linked = null;
  const binding = () => linked ? {folder_id:linked.id} : {};
  function connect(root) {
    if (linked) void call('/m/talk/folder-close',{key:device.key, ...binding()}).catch(()=>{});
    linked = root ? {root, id:hex(crypto.getRandomValues(new Uint8Array(16)))} : null;
    button.textContent = root ? '연결됨 · ' + root.name : '작업 폴더 연결';
    button.classList.toggle('connected', Boolean(root));
    button.title = root ? root.name + ' · 작업 폴더 관리' : '작업 폴더 연결';
    settings.close();
    confirm.close('deny');
  }
  button.hidden = typeof window.showDirectoryPicker !== 'function';
  button.onclick = () => {
    $('folderStatus').textContent = linked ? '연결된 폴더 · ' + linked.root.name : '이 PC에서 작업할 폴더를 선택하세요.';
    $('folderDisconnect').hidden = !linked;
    $('folderChoose').textContent = linked ? '다른 폴더 선택' : '폴더 선택';
    settings.showModal();
  };
  $('folderClose').onclick = () => settings.close();
  $('folderDisconnect').onclick = () => connect(null);
  $('folderChoose').onclick = async () => {
    const ticket = epoch;
    try {
      const root = await window.showDirectoryPicker({mode:'readwrite', id:'member-work'});
      if (await root.queryPermission({mode:'readwrite'}) !== 'granted') throw Error();
      if (ticket === epoch && settings.open) connect(root);
    } catch (error) {
      if (error.name !== 'AbortError') $('folderStatus').textContent = '읽기·쓰기 권한을 확인하고 폴더를 다시 선택하세요.';
    }
  };
  $('folderDeny').onclick = () => confirm.close('deny');
  $('folderAllow').onclick = () => confirm.close('allow');

  function ask(title, path, summary, preview, timeout) {
    $('folderAction').textContent = title;
    $('folderPath').textContent = linked.root.name + '/' + path;
    $('folderSummary').textContent = summary;
    $('folderPreview').hidden = preview == null;
    $('folderPreview').textContent = preview ?? '';
    $('folderAllow').classList.toggle('danger', title === '파일 삭제');
    $('folderAllow').textContent = title;
    confirm.returnValue = 'deny';
    confirm.showModal();
    return new Promise(resolve => {
      const timer = setTimeout(() => confirm.close('deny'), timeout);
      confirm.onclose = () => {
        clearTimeout(timer);
        $('folderPreview').textContent = '';
        resolve(confirm.returnValue === 'allow');
      };
    });
  }

  function partsOf(path, listing) {
    if (listing && path === '.') return [];
    const parts = path.split('/');
    if (parts.some(p => !p || p === '.' || p === '..' || /[\\:*?"<>|\x00-\x1f\u202a-\u202e\u2066-\u2069]|[ .]$/.test(p)))
      throw Error('작업 폴더 안의 상대 경로만 사용하세요.');
    return parts;
  }
  const digest = async data => hex(await crypto.subtle.digest('SHA-256', data));
  async function snapshot(dir, name) {
    let handle;
    try { handle = await dir.getFileHandle(name); }
    catch (e) { if (e.name === 'NotFoundError') return {sha256:'missing'}; throw e; }
    const file = await handle.getFile();
    if (file.size > FILE_MAX) throw Error('20MiB를 넘는 파일은 지원하지 않습니다.');
    const data = await file.arrayBuffer();
    return {handle, file, data, sha256:await digest(data)};
  }
  function decode(data) {
    if (data.byteLength > TEXT_MAX) throw Error('128KiB 초과. import로 사본을 가져오세요.');
    try {
      const text = new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(data);
      if (!text.includes('\0')) return text;
    } catch {}
    throw Error('UTF-8 텍스트가 아닙니다. import로 사본을 가져오세요.');
  }

  async function execute(link, job, report) {
    const cmd = job.command, {action,path} = cmd;
    const until = performance.now() + job.remaining_ms;
    function active() {
      if (linked !== link || performance.now() >= until) throw Error('연결이 해제되었거나 시간이 지났습니다.');
    }
    async function approve(title, summary, preview) {
      active();
      if (!await ask(title,path,summary,preview,until-performance.now())) throw Error('회원이 거절했거나 확인 시간이 지났습니다.');
      active();
      if (!(await report()).accepted) throw Error('종료된 요청입니다.');
      active();
    }
    active();
    let dir = link.root;
    const parts = partsOf(path, action === 'list');
    const name = action === 'list' ? null : parts.pop();
    for (const part of parts) dir = await dir.getDirectoryHandle(part);
    active();
    if (action === 'list') {
      const entries = [], offset = cmd.offset || 0;
      let index = 0;
      for await (const entry of dir.values()) {
        active();
        if (index++ < offset) continue;
        if (entries.length === 100) return {entries,next_offset:offset+100};
        entries.push({name:entry.name,kind:entry.kind});
      }
      return {entries};
    }
    if (action === 'mkdir') {
      await approve('폴더 만들기','이 위치에 폴더를 만듭니다.');
      await dir.getDirectoryHandle(name,{create:true});
      return {};
    }
    const before = await snapshot(dir,name);
    const {file,sha256} = before;
    if (!file && !['write','export'].includes(action)) throw Error('파일을 찾지 못했습니다.');
    active();
    if (action === 'stat') return {size:file.size,sha256};
    if (action === 'read') return {content:decode(before.data),sha256};
    if (action === 'import') {
      if (!file.size) throw Error('빈 파일은 가져올 수 없습니다.');
      const data = await asBase64(file);
      await approve('사본 보내기',file.size + '바이트를 중앙 PC의 회원 전용 ‘내 파일’에 복사합니다.');
      const saved = await call('/m/talk/upload',{key:device.key,request_id:'pc-'+job.id,name:file.name,data});
      return {hub_path:saved.path,sha256,size:file.size};
    }
    const conflict = '파일이 바뀌었거나 이미 존재합니다. 다시 읽고 확인하세요.';
    if (sha256 !== cmd.expected_hash) throw Error(conflict);
    let bytes, preview, source = '';
    if (action === 'delete') {
      await approve('파일 삭제',file.size + '바이트 · 휴지통을 거치지 않을 수 있습니다. 삭제할까요?');
    } else {
      if (action === 'export') {
        const response = await signed('/m/talk/file',{key:device.key,path:cmd.hub_path});
        if (!response.ok) throw Error('내 파일에서 원본을 받지 못했습니다.');
        bytes = new Uint8Array(await response.arrayBuffer());
        if (bytes.length > FILE_MAX) throw Error('20MiB를 넘는 파일은 지원하지 않습니다.');
        source = '내 파일 · ' + cmd.hub_path + ' → ';
      } else if (action === 'write' || action === 'edit') {
        let text = cmd.content;
        if (action === 'edit') {
          const current = decode(before.data), old = cmd.old_string;
          const pos = current.indexOf(old);
          if (!old || pos < 0 || pos !== current.lastIndexOf(old)) throw Error('바꿀 문자열이 정확히 한 곳에 있어야 합니다.');
          text = current.slice(0,pos) + cmd.new_string + current.slice(pos+old.length);
          preview = '변경 전\n' + old + '\n\n변경 후\n' + cmd.new_string;
        } else {
          preview = text || '(빈 파일)';
        }
        bytes = encoder.encode(text);
        if (bytes.length > TEXT_MAX) throw Error('128KiB가 넘는 텍스트입니다.');
      } else throw Error('지원하지 않는 작업입니다.');
      await approve(file ? '덮어쓰기' : '파일 만들기',source +
        (file ? '기존 ' + file.size + '바이트 → ' : '') + bytes.length + '바이트',preview);
    }
    const fresh = await snapshot(dir,name);
    if (fresh.sha256 !== sha256) throw Error(conflict);
    active();
    if (action === 'delete') {
      await dir.removeEntry(name,{recursive:false});
      return {};
    }
    const handle = fresh.handle || await dir.getFileHandle(name,{create:true});
    const stream = await handle.createWritable({mode:'exclusive'});
    try {
      await stream.write(bytes);
      const current = await snapshot(dir,name);
      if (file ? current.sha256 !== sha256 : current.file?.size !== 0) throw Error(conflict);
      active();
      await stream.close();
    } catch (error) {
      await stream.abort().catch(()=>{});
      throw error;
    }
    const saved = await snapshot(dir,name);
    if (saved.sha256 !== await digest(bytes)) throw Error('저장한 파일을 확인하지 못했습니다. 직접 확인하세요.');
    return {sha256:saved.sha256,size:bytes.length};
  }

  function reporter(turn) {
    let lastId, outcome;
    return async (link, job) => {
      const report = result => call('/m/talk/folder-result',{
        key:device.key, folder_id:link.id, turn_id:turn, id:job.id, result
      });
      // 응답이 유실돼도 변경 작업은 반복하지 않고 같은 결과를 재전송한다.
      if (lastId !== job.id) {
        lastId = job.id;
        try {
          const value = await execute(link,job,report);
          outcome = linked === link ? {success:true,...value} : {success:false,error:'연결 해제. 작업 결과를 확인하세요.'};
        } catch (error) {
          outcome = {success:false,error:error.name === 'NotAllowedError'
            ? 'PC 폴더 권한을 다시 허용하세요.' : String(error.message || 'PC 파일 작업 실패').slice(0,480)};
        }
      }
      try { await report(outcome); }
      catch (error) { if (!lost(error)) await new Promise(resolve => setTimeout(resolve,1000)); }
    };
  }
  return {binding,reporter,link:()=>linked,disconnect:()=>connect(null)};
})();

const defaultPrompt = $('message').placeholder;
function markQuestion(element) {
  if (awaitingReply?.questionKey) {
    const box = awaitingReply;
    getConversation().questionPanel(box,null);
    box.append(linked(box.questionText));
  }
  awaitingReply?.classList.remove('question');
  awaitingReply = element;
  element?.classList.add('question');
  $('message').placeholder = element ? '질문에 답하기' : defaultPrompt;
  if (element) scrollDown();
}
function showQuestion(task, restored = false) {
  const text = task.response || task.detail;
  if (!text) return;
  const last = log[log.length - 1];
  const saved = restored && last?.role === 'assistant' && last.text === text
    && $('log').querySelector('.bubble.agent:last-of-type');
  const element = saved || wrote('assistant','agent',text);
  if (task.program_question) {
    const q = task.program_question, ticket = epoch;
    const open = () => showProgramQuestion(q, async body => {
      if (epoch !== ticket) throw Error('대화가 바뀌었습니다.');
      const message = body.decline ? '질문 거절' : body.resume_only ? '이어서 실행' : '질문에 답변';
      const result = await call('/m/talk/messages', {key:device.key, conversation, message,
        request_id:'answer-'+crypto.randomUUID(), program_answer:{run_id:q.run_id,...body}});
      button.remove();
      if (ticket === epoch) wrote('user','user',message);
      await accepted(result,ticket);
    }, RECURRENCE_OPTS, dateInputType);
    const button = questionButton(element, '질문 열기', open);
    if (task.turn_id === lastTask) void open();
    return;
  }
  if (task.turn_id !== lastTask || task.next_turn_id) return;
  markQuestion(element);
  if (!task.questions?.length) return;
  const ticket = epoch, turn = task.turn_id;
  element.questionText = text;
  getConversation().questionPanel(element, {
    status:'pending', created_at:turn, questions:task.questions
  }, false, async message => {
    if (ticket !== epoch || lastTask !== turn || element !== awaitingReply || sending) return;
    sending = $('sendButton').disabled = true;
    attachmentControls();
    element.refreshAnswer(true);
    try {
      const result = await call('/m/talk/messages', {key:device.key, conversation, message,
        request_id:'answer-'+turn, after_turn_id:turn});
      if (ticket !== epoch || lastTask !== turn) return;
      wrote('user','me',message);
      await accepted(result,ticket);
    } catch (error) {
      if (ticket === epoch && !lost(error)) bubble('note error',error.message);
    } finally {
      if (ticket === epoch) {
        sending = $('sendButton').disabled = false;
        attachmentControls();
        element.refreshAnswer?.(false);
      }
    }
  });
  scrollDown();
}
// 새 대화 직후 새로고침하면 비동기 IndexedDB 쓰기가 끝나지 않을 수 있다.
const selectionKey = () => 'talk-selection:' + device.requestId;
function pick(id) {
  conversation = id;
  try { localStorage.setItem(selectionKey(),id); } catch {}
  device.conversation = id;
  void saveDevice().catch(() => {});
}
function waiting(items = []) {
  waitingBox?.remove(); waitingBox = null;
  if (!items.length) return;
  waitingBox = bubble('note','');
  const selected = conversation;
  for (const item of items) {
    const cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.textContent = (item.state === 'held' ? '보류 ' : '대기 ') + item.position + ' · 취소';
    cancel.onclick = async () => {
      try {
        const result = await call('/m/talk/cancel',{key:device.key,conversation:selected,pending_id:item.request_id});
        if (result.cancelled) cancel.remove();
        else if (selected === conversation) bubble('note','이미 처리된 요청입니다.');
      } catch (e) { if (!lost(e)) bubble('note error',e.message); }
    };
    waitingBox.append(cancel);
  }
}
async function recover(id, initial) {
  const ticket = epoch;
  const task = await call('/m/talk/state',{key:device.key,conversation:id || '',restore:true});
  if (ticket !== epoch || !(task.conversation || id)) return;
  if (initial) {
    const target = task.conversation || id;
    const data = await call('/m/talk/history/open',{key:device.key,conversation:target});
    if (ticket !== epoch) return;
    pick(target);
    for (const turn of data.turns) writeHistory(turn);
  }
  if (!task.turn_id) return;
  lastTask = task.turn_id;
  if (task.state === 'running') {
    if (task.question) wrote('user','me',task.question);
    working(task.turn_id);
    interimBubbles(task);
    void follow(task.turn_id);
  } else if (task.state === 'completed' || task.state === 'waiting_input') {
    if (task.state === 'waiting_input') showQuestion(task,true);
    shown.add(task.turn_id);
  } else settle(task);
  waiting(task.pending);
}
async function accepted(result, ticket) {
  if (ticket !== epoch) return;
  if (result.replaced_turn_id) {
    const old = result.replaced_turn_id;
    shown.add(old);
    notes.get(old)?.remove();
    notes.delete(old);
    if (playingTurn === old) stopAudio();
    bubble('note','앞 작업에 중단을 요청하고 정정한 요청을 접수했습니다.');
  }
  if (result.state === 'queued' || result.state === 'held') {
    bubble('note','후속 요청을 저장했습니다. 현재 작업에는 아직 반영되지 않았습니다.');
    const latest = await call('/m/talk/state',{key:device.key,conversation,observe:true});
    if (ticket !== epoch) return;
    waiting(latest.pending);
    if (tracking.has(ticket + ':' + lastTask)) return;
    result = latest;
  }
  if (!result.turn_id) return;
  markQuestion(null);
  lastTask = result.turn_id;
  working(result.turn_id);
  void follow(result.turn_id);
}

function freshConversation(id = '') {
  pc.disconnect();
  markQuestion(null);
  epoch++; draft = null; lastTask = ''; waitingBox = null;
  photos = []; documents = []; preparing = null; sending = false; chips();
  $('sendButton').disabled = $('voice').disabled = false;
  pick(id || 'talk-' + crypto.randomUUID());
  log = []; spoken = null; shown = new Set(); notes = new Map();
  for (const element of Array.from($('log').querySelectorAll('.bubble'))) element.remove();
  $('empty').hidden = false;
}
function openTalk(me) {
  approvals = 0;
  clearTimeout(watchTimer);
  $('gate').hidden = true; $('talk').hidden = false;
  $('who').textContent = me.alias || '';
  $('notice').textContent = me.notice || '';
  modern = Boolean(me.continuity);
  let prior = device.conversation;
  try { prior = localStorage.getItem(selectionKey()) || prior; } catch {}
  freshConversation(prior);
  if (modern) {
    const ticket = epoch;
    $('sendButton').disabled = $('voice').disabled = true;
    void recover(prior,true).catch(e=>{if(ticket===epoch && !lost(e)) bubble('note error',e.message);})
      .finally(()=>{if(ticket===epoch) $('sendButton').disabled = $('voice').disabled = false;});
  }
  void prepareChatVoice(voiceRequest);
  voiceShown('off', '');
  resize();
}
/* ---- 내 파일 (허브에 있는 이 회원의 폴더) ---- */
function sized(bytes) {
  return bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + 'MB' : bytes >= 1024 ? Math.round(bytes / 1024) + 'KB' : bytes + 'B';
}
async function showFiles() {
  const list = $('fileList');
  list.textContent = ''; $('filesNote').textContent = '불러오는 중…';
  $('files').showModal();
  try {
    const data = await call('/m/talk/files', {key:device.key});
    $('filesNote').textContent = data.files.length
      ? '대화에서 받거나 만든 파일입니다. 누르면 이 기기로 내려받습니다. (' + data.count + '개 · ' + sized(data.usage_bytes) + ')'
      : '아직 파일이 없습니다. 대화에서 논문을 받거나 파일로 저장해 달라고 하면 여기에 쌓입니다.';
    for (const file of data.files) {
      const row = document.createElement('button');
      row.type = 'button';
      row.append(file.path, Object.assign(document.createElement('small'), {textContent:sized(file.bytes)}));
      row.onclick = () => saveFile(file.path, row);
      list.append(row);
    }
  } catch (error) { $('filesNote').textContent = error.message; }
}
async function saveFile(path, row) {
  row.disabled = true;
  try {
    const response = await signed('/m/talk/file', {key:device.key, path});
    if (!response.ok) throw Error('파일을 받지 못했습니다 (HTTP ' + response.status + ').');
    const url = URL.createObjectURL(await response.blob());
    const link = Object.assign(document.createElement('a'), {href:url, download:path.split('/').pop()});
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (error) { $('filesNote').textContent = error.message; }
  row.disabled = false;
}
/* ---- 지난 대화 (허브의 회원 폴더에 쌓인 질문과 답) ---- */
function when(seconds) {
  const date = new Date(seconds * 1000), now = new Date();
  const time = date.toLocaleTimeString('ko-KR', {hour:'2-digit', minute:'2-digit'});
  return date.toDateString() === now.toDateString() ? '오늘 ' + time
    : date.toLocaleDateString('ko-KR', {month:'long', day:'numeric'}) + ' ' + time;
}
async function showPast() {
  const list = $('pastList');
  list.textContent = ''; $('pastNote').textContent = '불러오는 중…';
  $('past').showModal();
  try {
    const data = await call('/m/talk/history', {key:device.key});
    $('pastNote').textContent = data.conversations.length
      ? '누르면 그 대화를 열고, 이어서 물어볼 수 있습니다. 답을 받은 질문만 남습니다.'
      : '아직 지난 대화가 없습니다. 에이전트에게 답을 받은 대화가 여기에 쌓입니다.';
    for (const item of data.conversations) {
      const row = document.createElement('button');
      row.type = 'button';
      if (item.id === conversation) row.className = 'current';
      row.append(item.title || '(질문 없음)', Object.assign(document.createElement('small'), {
        textContent:when(item.updated) + ' · 질문 ' + item.count + '개' + (item.id === conversation ? ' · 지금 대화' : '')}));
      row.onclick = () => openPast(item.id, row);
      list.append(row);
    }
  } catch (error) { if (!lost(error)) $('pastNote').textContent = error.message; }
}
async function openPast(id, row) {
  row.disabled = true;
  try {
    const data = await call('/m/talk/history/open', {key:device.key, conversation:id});
    stopVoice(); freshConversation(id); voiceShown('off', '');
    if (modern) void recover(id,false).catch(e=>{if(!lost(e)) bubble('note error',e.message);});     // 이어서 물으면 같은 대화로 간다 — 에이전트도 앞의 질문과 답을 기억한다
    spoken = null;
    if (data.turns.length) bubble('note', when(data.turns[0].created) + '에 시작한 대화');
    for (const turn of data.turns) writeHistory(turn);
    $('past').close();
  } catch (error) { if (!lost(error)) $('pastNote').textContent = error.message; }
  row.disabled = false;
}
function lost(error) {
  // 등록이 해제됐거나 열쇠가 바뀌었다 — 등록 확인부터 다시 한다.
  if (error.status === 401) { boot(); return true; }
  return false;
}

/* 에이전트에게 맡긴 요청 하나의 표시: 맡기는 동안의 줄 → 답 */
function working(turn) {
  if (notes.has(turn) || shown.has(turn)) return;
  spoken = null;
  const note = bubble('note', '에이전트에게 물어보는 중입니다…');
  const stop = document.createElement('button');
  stop.type = 'button'; stop.textContent = '중단';
  stop.addEventListener('click', () => {
    stop.disabled = true;
    call('/m/talk/cancel', {key:device.key, turn_id:turn}).catch(error => { if (!lost(error)) stop.disabled = false; });
  });
  note.append(stop);
  notes.set(turn, note);
}
function settle(status) {
  if (!status.turn_id || status.state === 'running' || status.state === 'idle' || shown.has(status.turn_id)) return;
  shown.add(status.turn_id);
  interimBubbles(status);
  notes.get(status.turn_id)?.remove();
  notes.delete(status.turn_id);
  if (status.state === 'waiting_input') showQuestion(status);
  else if (status.state === 'completed') wrote('assistant', 'agent', status.response || status.detail || '(답이 비어 있습니다)');
  else {
    spoken = null;
    bubble('note error', status.state === 'cancelled' ? '요청을 중단했습니다.' : (status.response || status.detail || '요청을 처리하지 못했습니다.'));
  }
}
// 맡긴 턴을 서버가 모르면(허브가 다시 떴다) 결과를 알 수 없다고 적는다.
const known = (turn, status) => status.state === 'idle'
  ? {turn_id:turn, state:'failed', response:'서버가 다시 시작되어 결과를 알 수 없습니다. 다시 물어봐 주세요.'} : status;
function readPosition() {
  if (!navigator.geolocation) return Promise.resolve({error:'unsupported'});
  return new Promise(resolve => {
    navigator.geolocation.getCurrentPosition(({coords}) => resolve({position:{
      lat:coords.latitude, lng:coords.longitude, accuracy_m:coords.accuracy
    }}), error => resolve({error:({1:'denied', 3:'timeout'})[error.code] || 'unavailable'}),
    {enableHighAccuracy:true, maximumAge:0, timeout:15000});
  }).catch(() => ({error:'unavailable'}));
}

// 위치 측정은 브라우저 권한을 따른다. 전송이 끊기면 같은 측정 결과만 다시 보낸다.
function locationReporter(turn) {
  let reading, sending = false, delivered = false;
  return async id => {
    if (!id || sending || delivered) return;
    sending = true;
    try {
      reading ??= readPosition();
      await call('/m/talk/location-result', {key:device.key, turn_id:turn, id, ...await reading});
      delivered = true;
      reading = null;
    } catch (error) {
      lost(error);
    } finally { sending = false; }
  };
}
async function follow(turn) {
  const ticket = epoch, tag = ticket + ':' + turn;
  if (tracking.has(tag)) return;
  tracking.add(tag);
  try {
  const reportLocation = locationReporter(turn);
  const reportFolder = pc.reporter(turn);
  let delay = 0, push = true;
  // 맡긴 요청은 글이든 음성이든 이 화면이 직접 결과를 기다린다. 음성 쪽도 상태를 묻지만, 음성은 화면이 꺼지거나
  // 연결이 한 번 끊기면 멈추고 그 턴을 놓는다 — 그때도 답은 화면에 와야 한다(2026-12-10 답이 사라진 일).
  for (;;) {
    if (delay) await new Promise(resolve => setTimeout(resolve, delay));
    if (ticket !== epoch || shown.has(turn)) return;
    let status;
    // 서버가 명령·상태 변경 즉시 응답한다. 옛 서버와 연결 오류 때만 주기 조회한다.
    delay = 1200;
    const link = pc.link();
    try { status = await call('/m/talk/state', {key:device.key, turn_id:turn, conversation, ...pc.binding(), ...(push ? {wait:true,interim_count:notes.get(turn)?.interim?.length || 0} : {})}); }
    catch (error) {
      if (push && error.status === 422) { push = false; delay = 0; continue; }
      if (lost(error)) return;
      continue;
    }
    if (ticket !== epoch) return;
    if (shown.has(turn)) return;
    if (status.push && !status.location_request) delay = 0;
    const {folder_request, ...observed} = status;
    observedTask = {turn,at:Date.now(),status:observed};
    if (status.state === 'cancelled' && playingTurn === turn) stopAudio();
    void playCommand(status.media);
    void reportLocation(status.location_request);
    waiting(status.pending);
    if (status.state === 'running') {
      interimBubbles(status);
      const note = notes.get(turn);
      if (note?.firstChild && (status.attachments || status.detail)) note.firstChild.textContent = taskNotice(status) + ' ';
      if (folder_request && link) await reportFolder(link,folder_request);
      continue;
    }
    settle(known(turn, status));
    if (modern && status.next_turn_id && !shown.has(status.next_turn_id)) {
      // 한 번의 화면 갱신 사이에 여러 건이 끝나도 직후 턴부터 순서대로 표시한다.
      await accepted({turn_id:status.next_turn_id},ticket);
    }
    return;
  }
  } catch (e) { if (!lost(e) && ticket===epoch) bubble('note error',e.message); }
  finally { tracking.delete(tag); }
}
/* ---- 재생기 — 회원이 "틀어 줘" 하면 턴이 맡긴 재생·정지를 이 페이지가 튼다(허브 member_player, 2026-12-10).
   라디오는 방송국 주소를 바로, 유튜브는 허브 중계(/m/talk/play/<열쇠>)를 튼다. 한국 방송은 HLS 라
   기본 재생이 안 되는 브라우저에서만 hls.js 를 그때 불러온다(원격런처와 같은 판). ---- */
const SILENCE = 'data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=';
let hls = null, audioUnlocked = false, playingTurn = '', playback = 0;
function unlockAudio() {
  // 아이폰은 사람이 누른 순간에 한 번 튼 <audio> 만 나중에 스스로 틀 수 있다 — 첫 손짓에 조용한 소리를 한 번 튼다.
  if (audioUnlocked) return;
  audioUnlocked = true;
  const a = $('playerAudio');
  if (a.getAttribute('src')) return;
  a.src = SILENCE;
  a.play().catch(() => {}).finally(() => {
    if (a.getAttribute('src') === SILENCE) { a.pause(); a.removeAttribute('src'); a.load(); }
  });
}
function loadHls() {
  if (window.Hls) return Promise.resolve(window.Hls);
  return new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = 'https://cdn.jsdelivr.net/npm/hls.js@1';
    script.onload = () => resolve(window.Hls);
    script.onerror = () => reject(Error('방송 재생기를 불러오지 못했습니다'));
    document.head.append(script);
  });
}
function stopAudio() {
  playback++;
  playingTurn = '';
  const a = $('playerAudio');
  if (hls) { try { hls.destroy(); } catch {} hls = null; }
  a.pause(); a.removeAttribute('src'); a.load();
  $('player').hidden = true;
}
async function playUrl(raw, name, volume, turn) {
  const a = $('playerAudio'), url = new URL(raw, location.href);
  if (!['http:', 'https:'].includes(url.protocol)) throw Error('스트림 주소 오류');
  stopAudio();
  playingTurn = turn;
  const ticket = playback;
  $('playerName').textContent = name || '라디오';
  $('player').hidden = false;
  if (volume !== undefined) a.volume = Math.max(0, Math.min(100, Number(volume))) / 100;
  if (/\.m3u8$/i.test(url.pathname) && !a.canPlayType('application/vnd.apple.mpegurl')) {
    const Hls = await loadHls();
    if (ticket !== playback) throw Error('중단된 재생 요청');
    if (!Hls?.isSupported()) throw Error('이 브라우저는 이 방송 형식을 틀지 못합니다');
    hls = new Hls();
    hls.loadSource(url.href);
    hls.attachMedia(a);
  } else {
    a.src = url.href;
  }
  await Promise.race([a.play(), new Promise((_, reject) => setTimeout(() => reject(Error('스트림 응답 시간 초과')), 20000))]);
}
async function playCommand(media) {
  if (!media?.id || (media.turn_id && shown.has(media.turn_id))) return;
  const ticket = playback + (media.action === 'play' ? 1 : 0);
  const a = $('playerAudio');
  let result;
  try {
    if (media.action === 'play') await playUrl(media.url, media.name, media.volume, media.turn_id);
    else if (media.action === 'stop') {
      if (!playingTurn || a.ended) throw Error('이 대화창에서 재생 중인 음악이 없습니다');
      stopAudio();
    } else if (['pause','resume','volume'].includes(media.action)) {
      if (!playingTurn || !a.currentSrc || a.ended) throw Error('재생 중인 소리가 없습니다');
      if (media.action === 'pause') a.pause();
      else if (media.action === 'resume') await a.play();
      else {
        if (a.paused) throw Error('재생 중인 소리가 없습니다');
        const volume = Math.max(0, Math.min(100, Number(media.volume))) / 100;
        a.volume = volume;
        if (Math.abs(a.volume - volume) > 0.01) throw Error('이 기기에서는 음량 버튼을 사용해 주세요');
      }
      if (ticket !== playback) throw Error('재생 대상이 바뀌었습니다');
    } else if (media.action !== 'status') throw Error('지원하지 않는 재생 동작');
    result = {success:true, playing:!a.paused && !!a.currentSrc};
  } catch (error) {
    if (ticket !== playback) {
      result = {success:false, error:'중단된 재생 요청'};
    } else if (error.name === 'NotAllowedError') {
      result = {success:false, error:'브라우저가 자동 재생을 막았습니다 — 대화창 아래 재생기의 ▶ 를 누르면 나옵니다'};
    } else {
      if (media.action === 'play') stopAudio();
      result = {success:false, error:'재생 실패: ' + error.message};
    }
  }
  call('/m/talk/media-result', {key:device.key, id:media.id, ...result}).catch(() => {});
}
$('playerStop').addEventListener('click', stopAudio);
document.addEventListener('click', unlockAudio, true);

/* ---- 사진·파일 첨부 — 사진은 긴 변 1600px JPEG 로 줄여 에이전트가 직접 보고, 파일은 회원 폴더 uploads/ 에 올린다 ---- */
let photos = [], documents = [];
let preparing = null, sending = false, attachmentVersion = 0;
const FILE_MAX = 20 * 1024 * 1024;
function shrink(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file), img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      const scale = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
      canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
      canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
      const dataUrl = canvas.toDataURL('image/jpeg', 0.85);
      resolve({b64:dataUrl.split(',')[1], dataUrl, name:file.name});
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(Error('사진을 열지 못했습니다: ' + file.name)); };
    img.src = url;
  });
}
function asBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1] || '');
    reader.onerror = () => reject(Error('파일을 읽지 못했습니다: ' + file.name));
    reader.readAsDataURL(file);
  });
}
function chips() {
  attachmentControls();
  const box = $('chips');
  box.textContent = '';
  box.hidden = !photos.length && !documents.length;
  const chip = (list, index, thumb, label) => {
    const span = document.createElement('span');
    if (thumb) span.append(Object.assign(document.createElement('img'), {src:thumb, alt:''}));
    span.append(Object.assign(document.createElement('b'), {textContent:label}));
    const remove = Object.assign(document.createElement('button'), {type:'button', textContent:'×', title:'빼기'});
    remove.onclick = () => {
      if (sending || preparing) return;
      list.splice(index, 1);
      attachmentVersion++;
      chips();
    };
    span.append(remove);
    box.append(span);
  };
  photos.forEach((photo, i) => chip(photos, i, photo.dataUrl, photo.name || '사진'));
  documents.forEach((file, i) => chip(documents, i, '', '📎 ' + file.name));
}
function attachmentControls() {
  $('attach').disabled = !!preparing || sending;
  $('chips').inert = !!preparing || sending;
  const hint = $('attachHint');
  hint.hidden = !preparing && !photos.length && !documents.length;
  hint.textContent = preparing ? '첨부를 준비하고 있습니다…' : sending ? '첨부를 보내고 있습니다…' :
    '다음 음성 질문이나 글에 함께 보냅니다.';
}
async function prepareFiles(files, ticket) {
  for (const file of files) {
    if (ticket !== epoch) return;
    if (/^image\/(jpeg|png|webp|heic|heif|gif|bmp)$/i.test(file.type) || /\.(heic|heif)$/i.test(file.name)) {
      if (photos.length >= 4) { bubble('note error', '사진은 한 번에 4장까지입니다.'); continue; }
      try {
        const photo = await shrink(file);
        if (ticket === epoch) photos.push(photo);
        continue;
      } catch { if (ticket !== epoch) return; } // 브라우저가 못 여는 사진은 파일로 올린다.
    }
    if (file.size > FILE_MAX) { bubble('note error', file.name + ' — 파일은 20MB까지 올릴 수 있습니다.'); continue; }
    if (documents.length >= 10) { bubble('note error', '파일은 한 번에 10개까지입니다.'); continue; }
    documents.push(file);
  }
}
async function chosen(event) {
  const files = Array.from(event.target.files || []);
  event.target.value = '';
  if (!files.length || preparing || sending) return;
  const ticket = epoch;
  attachmentVersion++;
  preparing = prepareFiles(files, ticket);
  attachmentControls();
  try { await preparing; }
  finally { if (ticket === epoch) { preparing = null; chips(); } }
}
function attachmentDraft() {
  // 변환 중에도 같은 선택을 가리킨다. 실제 파일은 이 화면에서만 다룬다.
  if (preparing || photos.length || documents.length) return attachmentVersion;
}
async function send(voiceBody = null) {
  const ticket = epoch, target = conversation, link = pc.link();
  if (preparing) await preparing;
  if (ticket !== epoch) return;
  if (voiceBody && voiceBody.attachmentDraft !== attachmentDraft())
    throw Error('첨부가 바뀌었습니다. 확인 후 다시 질문해 주세요.');
  const input = $('message'), text = voiceBody ? voiceBody.message : input.value.trim();
  if ($('sendButton').disabled) {
    if (voiceBody) throw Error('전송 중입니다. 잠시 후 다시 질문해 주세요.');
    return;
  }
  if (!text && !photos.length && !documents.length) return;
  const sendPhotos = photos.slice(), sendFiles = documents.slice(), files = [...sendPhotos,...sendFiles];
  const message = text || (sendFiles.length ? '첨부한 파일을 확인해 줘.' : '첨부한 사진을 봐줘.');
  if (!draft || draft.target !== target || draft.text !== text || draft.files.length !== files.length ||
      files.some((f,i) => draft.files[i] !== f)) draft = {target,text,files,key:voiceBody?.request_id || 'typed-'+crypto.randomUUID()};
  const current = draft;
  sending = $('sendButton').disabled = true;
  attachmentControls();
  let uploading;
  try {
    let notice;
    if (voiceBody) current.route = awaitingReply ? {} : {after_turn_id:voiceBody.after_turn_id};
    else if (!current.route && modern && lastTask && !awaitingReply) {
      current.route = await routeTaskText(voiceRequest,text,files.length,current.key,false,value=>{notice=value;}) || {};
    }
    if (epoch !== ticket) return;
    let result;
    if (!current.route?.handled) {
      const attachments = [];
      if (sendFiles.length) uploading = bubble('note','파일을 올리는 중…');
      for (const file of sendFiles) {
        if (epoch !== ticket) return;
        if (!uploadPaths.has(file)) {
          const data = await asBase64(file);
          if (epoch !== ticket) return;
          const stored = await call('/m/talk/upload',{key:device.key,name:file.name,data,
            ...(modern ? {request_id:current.key+'-'+attachments.length} : {})});
          uploadPaths.set(file,stored.path);
        }
        attachments.push(uploadPaths.get(file));
      }
      uploading?.remove();
      if (epoch !== ticket) return;
      if (pc.link() !== link) throw Error('작업 폴더가 바뀌었습니다. 확인 후 다시 보내세요.');
      result = await call('/m/talk/messages',{key:device.key,conversation:target,message,request_id:current.key,
        ...(current.route?.after_turn_id ? {after_turn_id:current.route.after_turn_id} : {}),
        images:sendPhotos.map(photo=>({base64:photo.b64,media_type:'image/jpeg'})),attachments});
      if (!result.turn_id && !['queued','held'].includes(result.state)) throw Error('요청 접수를 확인하지 못했습니다.');
    }
    if (epoch !== ticket) return result;
    draft = null;
    photos = photos.filter(f=>!files.includes(f)); documents = documents.filter(f=>!files.includes(f)); chips();
    if (!voiceBody && input.value.trim() === text) {input.value='';resize();}
    // 음성 원문은 전사 말풍선에 이미 있다. 글 초안은 그대로 둔다.
    const labels = sendFiles.map(file=>'📎 '+file.name);
    const mine = voiceBody ? bubble('me',labels.join('\n')) :
      wrote('user','me',[text,...labels].filter(Boolean).join('\n') || '(사진)');
    spoken = null;
    if (sendPhotos.length) {
      const shots = Object.assign(document.createElement('div'),{className:'shots'});
      for (const photo of sendPhotos) shots.append(Object.assign(document.createElement('img'),{src:photo.dataUrl,alt:'첨부한 사진'}));
      mine.append(shots);scrollDown();
    }
    if (notice) bubble('note',notice);
    if (result) await accepted(result,ticket);
    return result;
  } catch (error) {
    uploading?.remove();
    if (error.status === 409 && draft === current) draft = null;
    if (voiceBody) throw error;
    if (ticket === epoch && !lost(error)) bubble('note error',error.message);
  } finally {
    if (ticket === epoch) { sending = $('sendButton').disabled = false; attachmentControls(); }
  }
}
const menu = $('attachMenu');
$('attach').addEventListener('click', () => menu.showModal());
$('attachClose').addEventListener('click', () => menu.close());
for (const button of menu.querySelectorAll('[data-picker]')) {
  const picker = $(button.dataset.picker);
  picker.addEventListener('change', chosen);
  button.addEventListener('click', () => { menu.close(); picker.click(); });
}
function resize() {
  const box = $('message');
  box.style.height = 'auto';
  box.style.height = Math.min(box.scrollHeight, 140) + 'px';
  box.style.overflowY = box.scrollHeight > 140 ? 'auto' : 'hidden';
}
$('message').addEventListener('input', resize);
$('message').addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); void send(); }
});
$('send').addEventListener('submit', event => { event.preventDefault(); void send(); });
$('newTalk').addEventListener('click', () => { stopVoice(); freshConversation(); voiceShown('off', ''); });
$('myFiles').addEventListener('click', showFiles);
$('pastTalks').addEventListener('click', showPast);
$('pastClose').addEventListener('click', () => $('past').close());

/* ---- 이 PC의 다른 앱 잇기 (나중에 깐 AI 에이전트 앱을 이 회원에) ---- */
let linkFound = '';
$('linkApp').addEventListener('click', () => {
  linkFound = ''; $('linkCode').value = ''; $('linkCode').disabled = false;
  $('linkNote').textContent = ''; $('linkGo').textContent = '확인'; $('linkGo').hidden = false;
  $('linkDialog').showModal();
});
$('linkClose').addEventListener('click', () => $('linkDialog').close());
$('linkCode').addEventListener('input', () => {
  if (!linkFound) return;
  linkFound = ''; $('linkGo').textContent = '확인'; $('linkNote').textContent = '';
});
$('linkGo').addEventListener('click', async () => {
  const code = $('linkCode').value.trim();
  if (!/^\d{6}$/.test(code)) { $('linkNote').textContent = '잇기 번호는 숫자 6자리입니다.'; return; }
  const confirm = linkFound === code;
  $('linkGo').disabled = true;
  try {
    const found = await call('/m/talk/link', {key:device.key, code, confirm});
    const what = '‘' + found.name + '’' + (found.device ? ' (' + found.device + ')' : '');
    if (confirm) {
      $('linkNote').textContent = what + ' — 이었습니다. 그 앱이 곧 열립니다.';
      $('linkGo').hidden = true; $('linkCode').disabled = true;
    } else {
      linkFound = code; $('linkGo').textContent = '잇기';
      $('linkNote').textContent = what + ' — 이 회원에 잇습니다. 이 PC에서 방금 요청한 앱이 맞으면 잇기를 누르세요.';
    }
  } catch (e) { if (!lost(e)) $('linkNote').textContent = e.message; }
  finally { $('linkGo').disabled = false; }
});
$('filesClose').addEventListener('click', () => $('files').close());

/* ---- 음성 ---- */
function voiceShown(phase, message) {
  const button = $('voice');
  button.className = phase === 'off' ? '' : phase;
  button.textContent = phase === 'off' ? '대화 시작' : phase === 'starting' ? '연결 취소' : '대화 끝내기';
  button.setAttribute('aria-pressed', String(phase !== 'off'));
  $('voiceStatus').textContent = message || (phase === 'starting' ? '연결하는 중입니다…' : phase === 'on' ? '듣고 있습니다' : '');
}
function stopVoice() { voice?.stop(); }

// createChatVoice 가 쓰는 대화 요청을 회원 경로에 잇는다.
async function voiceRequest(path, method, body = {}) {
  const key = device.key, ticket = epoch;
  try {
    if (path === '/voice-config') return await call('/m/talk/voice-config', {key});
    if (path === '/voice' || path === '/voice-token') return await call('/m/talk/voice', {key, sdp:body.sdp || '', recent:recent(), ...(modern ? {conversation} : {})});
    // 음성으로 오간 말의 흔적(공용 음성 코드가 보낸다) — 허브 로그에 남는다.
    if (path === '/voice-said') return await call('/m/talk/voice-said', {key, role:body.role, text:body.text});
    // 누른 때부터 연결까지 구간별로 걸린 시간 — 허브 로그에 남는다.
    if (path === '/voice-ready') return await call('/m/talk/voice-ready', {key, took:body.took});
    if (path === '/voice-intent') return await call('/m/talk/voice-intent', {key, utterance:body.utterance,
      context:body.context || '', turn_id:body.turn_id || '', ...(body.voice_correction ? {voice_correction:true,conversation} : {})});
    // 일반 조건 추가는 대기한다. 명확한 음성 정정은 /messages에서 앞 요청과 교체한다.
    if (path === '/steer') return {accepted:false, after_turn:true};
    if (path === '/cancel') return await call('/m/talk/cancel', {key, turn_id:body.turn_id || ''});
    if (path === '/messages') {
      if (body.attachmentDraft) return await send(body);
      const result = await call('/m/talk/messages', {key, conversation, message:body.message, request_id:body.request_id,
        ...(body.replace_turn_id ? {replace_turn_id:body.replace_turn_id} : {}),
        ...(body.after_turn_id && !awaitingReply ? {after_turn_id:body.after_turn_id} : {}), ...(body.memory ? {memory:body.memory} : {})});
      await accepted(result,ticket);
      return result;
    }
    if (path === '/voice-state') {
      if (modern && body.watch && observedTask?.turn === body.turn_id &&
          Date.now()-observedTask.at < 3500) return observedTask.status;
      const status = await call('/m/talk/state', {key, turn_id:body.turn_id || (modern ? lastTask : ''), conversation, ...(modern ? {observe:true} : {})});
      if (ticket !== epoch) throw Error('대화가 바뀌었습니다.');
      if (modern && status.lookup === 'unavailable') throw Error('이전 작업을 확인하지 못했습니다.');
      if (!modern) {void playCommand(status.media);settle(body.turn_id ? known(body.turn_id, status) : status);}
      return status;
    }
  } catch (error) {
    if (ticket === epoch && body.attachmentDraft && error.status !== 401) bubble('note error',error.message);
    if (error.status === 401) setTimeout(boot, 0);
    throw error;
  }
  throw Error('지원하지 않는 요청입니다.');
}

function toggleVoice() {
  if (voice) { stopVoice(); return; }
  let lastActive = Date.now(), busy = false, idleTimer;
  standby = '';
  async function checkIdle() {
    if (voice !== current) return;
    try { if (await current.audioActive() || busy) lastActive = Date.now(); }
    catch { /* 통계를 못 읽어도 받아쓰기 활동은 센다 */ }
    if (voice !== current) return;
    if (!busy && Date.now() - lastActive >= IDLE_MS) {
      // 30초 동안 말이 없으면 연결을 닫고 기다린다. 대화 내용은 화면에 남고, 다시 시작하면 이어진다.
      standby = '대기 모드입니다. 대화 시작을 누르면 이어집니다.';
      current.stop();
      return;
    }
    idleTimer = setTimeout(checkIdle, 400);
  }
  const current = createChatVoice(voiceRequest, (phase, message) => {
    if (voice !== current) return;
    if (phase === 'off') {
      voice = null; clearTimeout(idleTimer); spoken = null;
      voiceShown('off', message || standby || (document.hidden ? '화면을 떠나 대화를 멈췄습니다. 대화 시작을 누르면 이어집니다.' : ''));
    } else if (phase === 'starting') voiceShown('starting', '');
    else {
      voiceShown('on', message);
      if (!idleTimer) { lastActive = Date.now(); idleTimer = setTimeout(checkIdle, 400); }
    }
  }, {
    attachmentDraft,
    inspect:text=>inspectTask(voiceRequest,text,lastTask),
    notice:text=>{if (voice === current) bubble('note',text);},
    busy(value) { busy = value; lastActive = Date.now(); if (voice === current && !value) voiceShown('on', ''); },
    transcript(fragment) { lastActive = Date.now(); said(fragment.user ? 'user' : 'assistant', fragment.text); },
  });
  voice = current;
  void current.start();
}
$('voice').addEventListener('click', toggleVoice);

/* ---- 앱으로 설치 ---- */
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/m/talk/sw.js', {scope:'/m/talk'}).catch(() => {});

/* ---- 시작 ---- */
(async () => {
  if (!window.isSecureContext || !window.crypto?.subtle || !window.indexedDB) {
    return gate('이 브라우저에서는 열 수 없습니다', 'https 주소로, 최신 브라우저에서 열어 주세요.');
  }
  try {
    device = await idb('readonly', store => store.get('self'));
    if (!device) {
      const keys = await crypto.subtle.generateKey({name:'ECDSA', namedCurve:'P-256'}, false, ['sign', 'verify']);
      device = {keys, publicKey:base64(await crypto.subtle.exportKey('raw', keys.publicKey)), requestId:'', key:'', name:''};
      await saveDevice();
      // 브라우저가 오래 안 쓴 사이트의 저장소를 비우면 등록도 사라진다 — 지우지 말아 달라고 청한다.
      navigator.storage?.persist?.().catch(() => {});
    }
  } catch {
    return gate('이 브라우저에서는 열 수 없습니다', '이 기기의 등록 정보를 보관할 수 없습니다. 사생활 보호 창이 아닌 보통 창에서 열어 주세요.');
  }
  $('enrollName').value = device.name || '';
  await boot();
})();
})();
