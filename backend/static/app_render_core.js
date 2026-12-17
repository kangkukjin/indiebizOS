/**
 * app_render_core.js — 앱 표면 렌더 어휘의 "순수 로직" 단일 소스 (표면 공용)
 *
 * 왜 여기 있나: 같은 15 프리미티브를 데스크탑(React/TSX)과 원격·폰(파이썬 문자열 속 JS)이
 * 이중 구현하고 있었고, 그 둘의 *로직*은 글자 그대로 번역된 사본이었다(템플릿 엔진·액션
 * 빌더·스파크라인 좌표·달력 월 산식·compose 채널 선택·미디어 소스 결정…). 마크업은 두
 * 표면이 다를 수밖에 없지만(JSX vs HTML 문자열) 로직이 둘일 이유는 없다 — 여기가 그 하나다.
 *
 * 규칙:
 *  - **DOM·프레임워크 의존 0**. 이스케이프처럼 표면마다 다른 것은 *인자로 받는다*(esc, T).
 *  - 두 소비자:
 *      데스크탑 = Vite 가 ESM 으로 import (frontend/src/components/generic/manifest.ts)
 *      원격·폰   = backend/launcher_render_core.py 가 이 파일을 읽어 **맨 끝 export 블록만**
 *                 떼고 런처 <script> 안에 인라인 → 함수들이 전역이 된다(선언 호이스팅).
 *    그래서 파일 맨 끝의 ESM-export 마커 블록은 **파일의 마지막이어야 하고**, 그 위쪽에는
 *    `export` 키워드를 쓰지 않는다(고전 스크립트에선 SyntaxError).
 *  - 모듈 최상위 값은 `var`(고전 스크립트 인라인 시 TDZ 회피).
 *
 * 어휘 자체(어떤 프리미티브가 있는가)의 정본은 여전히 build_ibl_nodes.APP_VIEW_TYPES.
 */

/* ===== 경로·템플릿 엔진 ===== */

/** "a.b.c" 경로로 중첩 값 꺼내기 (없으면 undefined) */
function jget(o, path) {
  if (!path) return o;
  return String(path).split('.').reduce(function (a, k) { return a == null ? undefined : a[k]; }, o);
}

/** 표시 필터 — {값|round}, {값|opt:앞,뒤} 등 */
function applyFilter(v, f) {
  if (f === 'round') return v == null ? v : Math.round(Number(v));
  if (f === 'num') return v == null ? null : Number(v).toLocaleString();
  if (f === 'abs') return v == null ? v : Math.abs(Number(v));
  if (f === 'arrow') return (Number(v) || 0) >= 0 ? '▲' : '▼';
  if (f.indexOf('opt:') === 0) {
    var a = f.slice(4).split(',');
    return (v == null || v === '' || Number(v) === 0) ? '' : (a[0] || '') + String(v) + (a[1] || '');
  }
  if (f.indexOf('trunc:') === 0) {
    var n = parseInt(f.slice(6)) || 40;
    var s = String(v == null ? '' : v);
    return s.length > n ? s.slice(0, n) + '…' : s;
  }
  return v;
}

/**
 * "{path|filter|...}" → 문자열 치환.
 * esc = 치환된 *값* 에 적용할 함수. 원격(HTML 문자열)은 HTML 이스케이퍼를 넘기고,
 * 데스크탑(React 가 알아서 이스케이프)은 안 넘긴다(=String).
 */
function tplWith(t, data, esc) {
  if (t == null) return '';
  var e = esc || String;
  return String(t).replace(/\{([^{}]+)\}/g, function (_m, expr) {
    var parts = expr.split('|');
    var v = jget(data, parts[0].trim());
    for (var i = 1; i < parts.length; i++) v = applyFilter(v, parts[i].trim());
    return v == null ? '' : e(v);
  });
}

/* ===== 표면 바인딩 (2026-10-05 ①) =====
 * 템플릿을 치환하지 않는다. 원문 그대로 보내고 값은 inputs(타입 보존)로, 템플릿이 참조하는 이름 전부는
 * declared_inputs 로 간다. 빈 값('' / null)은 "미지정" — inputs 에 없고 declared 에만 있어 컴파일러가 그
 * 인자를 생략한다. 행·드릴 컨텍스트는 $item 한 레코드다. 구형 $key/{field} 문자열 치환은 모든 앱 블록이
 * edition 2 로 넘어간 뒤 은퇴했다(같은 날). */

/** 템플릿이 참조하는 입력 이름($name · f-문자열 ${name}) — $item(레코드)과 템플릿 안에서 묶이는 이름(`$x = …` 대입,
 *  `($a, $b) => …` 람다 인자)은 입력이 아니다(검증기 _template_input_names 와 같은 규칙). */
function templateNames(template) {
  var s = String(template), bound = { item: 1 }, m;
  var asg = /\$([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)/g;
  while ((m = asg.exec(s))) bound[m[1]] = 1;
  var lam = /\(([^()]*)\)\s*=>/g, inner = /\$([A-Za-z_][A-Za-z0-9_]*)/g, p;
  while ((m = lam.exec(s))) { while ((p = inner.exec(m[1]))) bound[p[1]] = 1; }
  var names = [], seen = {}, re = /\$\{?([A-Za-z_][A-Za-z0-9_]*)/g;
  while ((m = re.exec(s))) { if (!bound[m[1]] && !seen[m[1]]) { seen[m[1]] = 1; names.push(m[1]); } }
  return names;
}

/** @typedef {{code: string, edition: 2, inputs: Record<string, unknown>, declared_inputs: string[], function_refs?: Record<string, unknown>[]}} AppRequest */
/** 판본 2 요청 봉투 {code, edition:2, inputs, declared_inputs}
 *  @param {string} template @param {Record<string, unknown>|null|undefined} values @param {unknown} [item] @returns {AppRequest} */
function appRequest(template, values, item) {
  /** @type {Record<string, unknown>} */
  var inputs = {};
  var names = templateNames(template), declared = names.slice();
  names.forEach(function (k) { var v = values ? values[k] : undefined; if (v != null && v !== '') inputs[k] = v; });
  if (/\$\{?item\b/.test(String(template))) { declared.push('item'); if (item != null) inputs.item = item; }  // $item.x · f"${item.x}"
  return { code: String(template), edition: /** @type {2} */ (2), inputs: inputs, declared_inputs: declared };
}

/** 실행이 참조하는 필수 입력만 검사한다. 선택 전에는 서버에 불완전한 요청을 보내지 않는다.
 * @param {{inputs?: {key:string, required?:boolean, label?:string, placeholder?:string}[]}|null|undefined} block
 * @param {string} template @param {Record<string, unknown>|null|undefined} values @returns {string} */
function requiredInputMessage(block, template, values) {
  var names = templateNames(template || '');
  var missing = ((block && block.inputs) || []).find(function (inp) {
    var value = values && values[inp.key];
    return inp.required && names.indexOf(inp.key) >= 0 &&
      (value == null || (typeof value === 'string' && !value.trim()));
  });
  return missing ? (missing.label || missing.placeholder || missing.key) + ' 항목을 먼저 입력하거나 선택해 주세요.' : '';
}

/** 블록(모드·계기)의 실행 요청 — 항상 appRequest(원문+inputs). block 인자는 호출 자리의 형태 유지용(판본 상속 정보).
 *  @param {{edition?: number, function_refs?: Record<string, unknown>[]}|null|undefined} block @param {string} template
 *  @param {Record<string, unknown>|null|undefined} [values] @param {unknown} [item] @returns {AppRequest} */
function actionRequest(block, template, values, item) {
  var request = appRequest(template, values || {}, item);
  if (block && block.function_refs) request.function_refs = block.function_refs;
  return request;
}

/** 응답에서 사람 승인 도전(action_requires.gate 의 approval_required)을 찾는다 — 판본 1 봉투 최상위 또는 판본 2 diagnostic.details.
 *  있으면 {challenge, action, op, summary}, 없으면 null. 표면은 사람에게 묻고 /ibl/approve 로 토큰을 받아 같은 요청을 approval 과 함께 재전송한다. */
function approvalChallenge(d) {
  if (!d || typeof d !== 'object') return null;
  var a = d.approval_required || (d.diagnostic && d.diagnostic.details && d.diagnostic.details.approval_required);
  return a && typeof a === 'object' && typeof a.challenge === 'string' ? a : null;
}

/** Resume one journal across answers and independent one-use approvals. */
async function continueAppRequest(raw, post, answer, approve) {
  const seen = new Set();
  let reuse = null;
  while (raw) {
    const ref = raw.suspended && raw.waiting && raw.waiting.task_ref;
    const challenge = approvalChallenge(raw);
    const resume = raw.resume;
    if (ref && ref.kind === 'question' && resume && !seen.has(ref.task_id)) {
      seen.add(ref.task_id);
      if (!await answer(ref)) break;
      raw = await post({resume});
      if (!reuse && raw.diagnostic?.code === 'RESUME_CHANGED') {
        reuse = resume;
        raw = await post({reuse});
      }
    } else if (challenge && !seen.has(challenge.challenge)) {
      seen.add(challenge.challenge);
      const approval = await approve(challenge);
      if (!approval) break;
      raw = await post({approval, ...(resume ? {resume} : {})});
    } else break;
  }
  return raw;
}

/** 실행 요청(문자열 또는 봉투)의 코드 원문 — 로그·정규식 판정용 */
function requestCode(req) { return req && typeof req === 'object' ? String(req.code || '') : String(req == null ? '' : req); }

/** 화면이 작성한 단일 액션도 현재 판본을 명시한다. 기존 요청의 입력·참조·판본은 보존한다.
 * @param {string|AppRequest} req @returns {AppRequest|{code: string, edition: 2}} */
function executionRequest(req) {
  return typeof req === 'string' ? {code: req, edition: /** @type {2} */ (2)} : Object.assign({}, req);
}

/** view 통화 슬라이스 — from:'.' 은 응답 자체를 1행으로 */
function viewList(data, from) {
  if (from === '.') return [data];
  var a = jget(data, from);
  return Array.isArray(a) ? a : [];
}

/** 빈 결과 문구 (empty_from → empty → 기본) */
function emptyText(p, data) {
  return (p.empty_from ? jget(data, p.empty_from) : null) || p.empty || '결과가 없습니다';
}

/** 추세 방향 — p.trend 없으면 null(색 없음), 있으면 상승 여부. 색 어휘는 표면 몫. */
function trendUp(p, data) {
  if (!p.trend) return null;
  return (Number(jget(data, p.trend)) || 0) >= 0;
}

function statusGlyph(s) {
  return s === 'sent' ? '✓' : s === 'pending' ? '⏳' : s === 'failed' ? '⚠' : '';
}

/** Required completion duties belong to the envelope, never to business values. */
function completionGroup(c) {
  if (!c || c.protocol !== 'ibl-completion/1' || !Array.isArray(c.obligations)) return 'undetermined';
  if (c.obligations.some(function(o) { return !o || typeof o !== 'object' || Array.isArray(o) ||
      ('required' in o && typeof o.required !== 'boolean'); })) return 'undetermined';
  var required = c.obligations.filter(function(o) { return o.required !== false; });
  if (!required.length) return null;
  var state = required.some(function(o) { return o.status === 'unsatisfied'; }) ? 'unsatisfied'
    : required.every(function(o) { return o.status === 'satisfied'; }) ? 'satisfied' : 'undetermined';
  return c.status === state ? state : 'undetermined';
}

function completionStatus(env) {
  if (!env || env.edition !== 2) return null;
  var states = Object.prototype.hasOwnProperty.call(env, 'completion') ? [completionGroup(env.completion)] : [];
  if (Object.prototype.hasOwnProperty.call(env, 'component_completion')) {
    var c = env.component_completion;
    if (!c || c.protocol !== 'ibl-component-outcomes/1' || !Array.isArray(c.instances)) states.push('undetermined');
    else {
      var duties = [];
      c.instances.forEach(function(i) {
        states.push(completionGroup(i));
        if (i && Array.isArray(i.obligations)) duties = duties.concat(i.obligations);
      });
      states.push(completionGroup({protocol:'ibl-completion/1', obligations:duties, status:c.status}));
    }
  }
  return ['unsatisfied','undetermined','satisfied'].find(function(s) { return states.includes(s); }) || null;
}

function iblOutcomeError(env, allowIncomplete = false) {
  if (!env || typeof env !== 'object' || Array.isArray(env)) return '실행 응답이 없습니다.';
  if (env.success !== true) return String(env.error || '실행 실패');
  var state = completionStatus(env);
  if (state === 'unsatisfied' || state === 'undetermined') return '필수 완료 의무: ' + state;
  if (env.source_complete === false && state !== 'satisfied' && !allowIncomplete) return '실행 결과가 불완전합니다.';
  return null;
}

/** 합성(>>) 응답의 final_result(마지막 단계)를 펼쳐 단일 액션처럼 노출 */
function unwrapFinalResult(data) {
  var state = completionStatus(data);
  if (state === 'unsatisfied' || state === 'undetermined') {
    return Object.assign({}, data, {error: iblOutcomeError(data)});
  }
  if (data && data.edition === 2 && !iblOutcomeError(data) && Object.prototype.hasOwnProperty.call(data, 'value')) {
    return data.value;
  }
  if (data && typeof data === 'object' && 'final_result' in data) {
    var fr = data.final_result;
    if (typeof fr === 'string') {
      try { return JSON.parse(fr); } catch (_e) { return { message: fr }; }
    }
    if (fr && typeof fr === 'object') return fr;
  }
  return data;
}

/* ===== 프리미티브 모델 (마크업 없는 결정층) ===== */

/**
 * group 파티션 — from 리스트를 키로 나눈다(입력 순서 보존).
 * keyOf(item) 는 표면의 템플릿 함수(이스케이프 정책 포함)를 그대로 받는다.
 */
function groupPartition(arr, keyOf, maxGroups) {
  var order = [], groups = {};
  arr.forEach(function (it) {
    var key = keyOf(it);
    if (!(key in groups)) { groups[key] = []; order.push(key); }
    groups[key].push(it);
  });
  var keys = maxGroups ? order.slice(0, maxGroups) : order;
  return keys.map(function (k) { return { key: k, members: groups[k] }; });
}

/** 스파크라인 수치 포맷 — 큰 값(가격)은 정수·천단위, 작은 값(환율·코인)은 소수 */
function fmtSpark(n) {
  var a = Math.abs(n);
  var d = a >= 1000 ? 0 : a >= 1 ? 2 : 4;
  return Number(n).toLocaleString(undefined, { maximumFractionDigits: d });
}

/**
 * sparkline 좌표 모델 — 점이 2개 미만이면 null(그리지 않음).
 * x축 라벨 필드: p.x 우선, 없으면 흔한 시간 필드 자동 감지.
 */
function sparkModel(p, data) {
  var arr = viewList(data, p.from);
  var first = arr[0];
  var xkey = p.x || (first && typeof first === 'object'
    ? ['date', 'time', 'label', 'x'].filter(function (k) { return first[k] != null; })[0]
    : undefined);
  var rows = arr.map(function (x) {
    return { v: Number(p.y ? x[p.y] : x), x: xkey ? String(x[xkey] == null ? '' : x[xkey]) : '' };
  }).filter(function (r) { return !isNaN(r.v); });
  if (rows.length < 2) return null;
  var vals = rows.map(function (r) { return r.v; });
  var w = 280, h = 50;
  var mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals), rg = (mx - mn) || 1;
  var px = function (i) { return (i / (rows.length - 1)) * w; };
  var py = function (v) { return h - ((v - mn) / rg) * h; };
  var pts = rows.map(function (r, i) { return px(i).toFixed(1) + ',' + py(r.v).toFixed(1); }).join(' ');
  return { rows: rows, xkey: xkey, w: w, h: h, mn: mn, mx: mx, rg: rg, px: px, py: py, pts: pts };
}

/**
 * calendar 월 모델 — year/month(1-12) 기준.
 *  byDay: 날짜 명확 이벤트(none/monthly/yearly)를 일자 → 이벤트[] 로
 *  recurring: 정기(daily/weekly/interval) — 그리드 밖 목록
 *  cells: 앞 공백 + 1..말일 (7의 배수로 뒤 패딩)
 * ★그 달에 없는 날(2월 31일 등)은 버린다 — monthly 반복의 31일이 30일 달에 새지 않게.
 */
var CAL_PERIODIC = ['daily', 'weekly', 'interval'];
function calendarModel(events, year, month) {
  var byDay = {};
  var daysInMonth = new Date(year, month, 0).getDate();
  // 꺼진 반복 일정(정지된 정기 실행 등)은 더 일어나지 않으므로 달력에 그리지 않는다.
  // 1회 일정은 실행을 마치면 enabled:false 가 되므로(calendar_manager) 꺼져 있어도 그 날짜에 남긴다.
  events = (events || []).filter(function (e) { return e && (e.enabled !== false || (e.repeat || 'none') === 'none'); });
  events.forEach(function (e) {
    var rep = e.repeat || 'none';
    if (CAL_PERIODIC.indexOf(rep) >= 0) return;
    var ps = e.date ? String(e.date).split('-').map(Number) : null;
    if (!ps || ps.length < 3) return;
    var day = null;
    if (rep === 'monthly') day = ps[2];
    else if (rep === 'yearly') { if (ps[1] === month) day = ps[2]; }
    else if (ps[0] === year && ps[1] === month) day = ps[2];
    if (day && day >= 1 && day <= daysInMonth) (byDay[day] = byDay[day] || []).push(e);
  });
  var recurring = (events || []).filter(function (e) { return CAL_PERIODIC.indexOf(e.repeat || '') >= 0; });
  var firstWeekday = new Date(year, month - 1, 1).getDay();
  var cells = [];
  for (var i = 0; i < firstWeekday; i++) cells.push(null);
  for (var d = 1; d <= daysInMonth; d++) cells.push(d);
  while (cells.length % 7 !== 0) cells.push(null);
  return { byDay: byDay, recurring: recurring, cells: cells, firstWeekday: firstWeekday, daysInMonth: daysInMonth };
}

/** 월 이동 (1-12 유지) */
function calShift(year, month, delta) {
  var m = month + delta, y = year;
  if (m < 1) { m = 12; y--; }
  if (m > 12) { m = 1; y++; }
  return { year: y, month: m };
}

function pad2(n) { return (n < 10 ? '0' : '') + n; }

/**
 * compose 발신 채널 후보 — 드릴 데이터의 연락처 배열에서 발신 가능한 채널만.
 * 없으면 기본(primary) 채널로 폴백. 백엔드가 정한 data.channel 을 맨 앞으로 올린다
 * (작성바 기본 선택=opts[0] — 등록 순서와 무관하게 nostr 를 가진 이웃은 nostr 가 기본).
 */
function composeChannelOptions(cmp, data) {
  var ch = cmp && cmp.channels;
  if (!ch || !data || typeof data !== 'object') return [];
  var mk = function (ct, to, label) { return { key: ct + '|' + to, channel_type: ct, to: to, label: label }; };
  var str = function (o, k) { var v = jget(o, k); return v == null ? '' : String(v); };
  var opts = viewList(data, ch.from)
    .map(function (c) { return { ct: str(c, ch.type), to: str(c, ch.value) }; })
    .filter(function (o) { return o.to && (!ch.sendable || ch.sendable.indexOf(o.ct) >= 0); })
    .map(function (o) { return mk(o.ct, o.to, o.ct + ' · ' + o.to); });
  if (!opts.length) {
    var ct = str(data, 'channel'), to = str(data, 'to');
    if (to) opts = [mk(ct, to, ct || '기본')];
  }
  var seen = {};
  var uniq = opts.filter(function (o) { return seen[o.key] ? false : (seen[o.key] = 1, true); });
  var prefCt = str(data, 'channel');
  if (prefCt) {
    var i = uniq.findIndex(function (o) { return o.channel_type === prefCt; });
    if (i > 0) { var pick = uniq.splice(i, 1)[0]; uniq.unshift(pick); }
  }
  return uniq;
}

/**
 * 느린 회선 판정 — navigator.connection(크로미움 계열). 테슬라 실측 1.4Mbps/350ms 가 걸린다.
 * 참이면 media_player 가 src_low(저대역 판)를 자동 선택한다.
 */
function isSlowNet(conn) {
  return !!conn && ((!!conn.downlink && conn.downlink < 3) || (!!conn.rtt && conn.rtt > 250));
}

/** preload='metadata' 를 허용할 목록 길이 상한 — 이 위는 항목 수만큼 요청이 나가므로 'none'. */
var PRELOAD_LIST_MAX = 3;

/**
 * preload 결정 — lazy 선언이거나 **목록이 길면** 'none'(요청 자체가 서버 작업인 src).
 *
 * ★길이를 보는 이유(2026-09-05 실측). <audio preload="metadata"> 는 화면에 뜨는 것만으로
 *   항목마다 요청을 하나씩 낸다. 음악앱은 한 폴더가 최대 500곡이라(handler._PLAY_CAP)
 *   폴더를 여는 순간 500건이 동시에 서버를 친다. 그 소스가 곧 서버 작업이면(cue/ape →
 *   /music/stream 의 ffmpeg 변환) 정작 재생을 누른 곡의 버퍼 보충이 그 뒤에 줄을 서서
 *   굶는다 — 동시 60건에서 같은 Range 보충이 2.4ms → 13.8s 로 늘었다(=곡이 끊긴다).
 *   'lazy 를 선언하지 않은 매니페스트가 잘못'이 아니다: 목록이 몇 개인지는 매니페스트가
 *   아니라 **렌더러만** 안다(통화가 그때그때 다르다). 그러니 여기서 정한다.
 *   n 을 넘기지 않는 옛 호출은 종전대로 'metadata'.
 */
function preloadOf(p, n) {
  if (p.lazy) return 'none';
  return (typeof n === 'number' && n > PRELOAD_LIST_MAX) ? 'none' : 'metadata';
}

/**
 * 백엔드가 서빙하는 라우트 프리픽스 — 통화의 src·image·poster 에 실려 오는
 * *site-relative URL* 은 전부 이 중 하나로 시작한다(/music/stream?path=…, /yt/hls/…).
 *
 * ★왜 목록이 필요한가: 파일시스템 절대경로(/Users/…/brief.mp3 — self:file_find 의 url)도
 *   '/' 로 시작한다. "'/' 로 시작하면 site-relative" 라는 옛 규칙은 그 둘을 한 가지에 넣어
 *   절대경로를 그대로 <audio src> 에 박았고, 그건 백엔드에 없는 주소라 404 로 죽었다
 *   (오디오 브리핑 재생 불가). 절대경로는 /launcher/file 로 서빙해야 한다.
 *
 * ★왜 반대로 파일시스템 루트(/Users·/home·/Volumes…) 목록을 세지 않는가: OS 루트는
 *   사용자가 늘린다(마운트 지점은 아무 이름이나 된다) — 셀 수 없는 쪽이다. 백엔드 라우트는
 *   우리가 만들 때만 는다. 아는 쪽을 세고 나머지를 파일로 보는 게 유일하게 닫히는 방향이다.
 *
 * 새 미디어 라우트를 낼 땐 여기 한 줄 — scripts/check_render_core.py 가 통화에 실리는
 * 라우트 리터럴을 훑어 이 목록에 없는 것을 잡는다(손 유지보수에 기대지 않는다).
 */
var BACKEND_MEDIA_ROUTES = ['/music', '/photo', '/yt', '/nas', '/showcase', '/launcher', '/image'];

/**
 * raw 가 백엔드 라우트(site-relative URL)인가 — 아니면 파일시스템 절대경로다.
 * 경계는 세그먼트 단위: '/music' 은 '/music/…'·'/music?…'·'/music' 에만 맞고
 * '/musicbox/…'(있을 법한 딴 폴더)엔 안 맞는다.
 */
function isBackendRoute(raw) {
  if (!raw || String(raw).charAt(0) !== '/') return false;
  var s = String(raw);
  for (var i = 0; i < BACKEND_MEDIA_ROUTES.length; i++) {
    var p = BACKEND_MEDIA_ROUTES[i];
    if (s === p) return true;
    if (s.indexOf(p) === 0) {
      var c = s.charAt(p.length);
      if (c === '/' || c === '?') return true;
    }
  }
  return false;
}

/**
 * 미디어 소스 문자열 → 실제로 물릴 URL. base = 표면이 백엔드에 붙일 오리진
 * (데스크탑 = 'http://127.0.0.1:8765' — file://·5173 이라 origin 이 다르다 / 원격·폰 = '' 동일오리진).
 *
 * 절대 URL은 그대로 · 백엔드 라우트는 base 부착 · 그 밖(파일 절대/상대경로)은 /launcher/file 서빙.
 * 이미 해소된 URL 을 다시 넣어도 같은 값이 나온다(/launcher/file… 자체가 라우트라 멱등).
 */
function resolveMediaUrl(raw, base) {
  if (!raw) return '';
  var s = String(raw);
  if (/^(https?:|data:|blob:)/.test(s)) return s;
  var b = base || '';
  return isBackendRoute(s) ? b + s : b + '/launcher/file?path=' + encodeURIComponent(s);
}

/**
 * media_player 한 항목의 소스 결정 — T 는 표면의 템플릿 함수(이스케이프 정책 포함).
 * 고른 문자열을 URL 로 절대화하는 것은 resolveMediaUrl(표면이 base 를 넘긴다),
 * 여기선 *어떤 문자열을 고를지*만 정한다.
 *
 * n = 이 media_player 가 그리는 항목 수(표면이 arr.length 로 넘긴다) — preload 판정에 쓴다.
 */
function mediaModel(p, it, T, slowNet, n) {
  var lowRaw = (typeof p.src_low === 'string') ? T(p.src_low, it) : '';
  var src = (slowNet && lowRaw) ? lowRaw : (p.src ? T(p.src, it) : '');
  var isVideo = p.video === true || (typeof p.video === 'string' && /^(true|1)$/i.test(T(p.video, it)));
  return {
    src: src,
    hls: (typeof p.src_hls === 'string') ? T(p.src_hls, it) : '',
    isVideo: isVideo,
    poster: p.poster ? T(p.poster, it) : '',
    title: p.title ? T(p.title, it) : '',
    preload: preloadOf(p, n),
  };
}

/**
 * 셔플(랜덤 재생)의 다음 곡 — '섞은 자루': 이번 바퀴에 아직 안 나온 곡에서만 고르고,
 * 다 돌면 자루를 새로 채운다. 매번 균등하게 다시 뽑는 방식과 달리 한 바퀴 안에서는 같은 곡이
 * 두 번 나오지 않고(즉시 반복 없음) 목록 전체가 반드시 한 번씩 나온다(영영 안 나오는 곡 없음).
 *
 * count=곡 수 · current=지금 곡 인덱스(없으면 -1) · played=이번 바퀴에 이미 나온 인덱스들.
 * 상태를 안 들고 인자로 받는다 — 순수 함수라야 두 표면(데스크탑 TSX · 원격 JS)이 같은 규칙을 나눈다.
 * 반환 {index, played} — index<0 은 재생할 것이 없다는 뜻(곡 0개). rnd 는 시험용 주입구(생략=Math.random).
 */
function shuffleNext(count, current, played, rnd) {
  var n = Math.max(0, count | 0);
  if (!n) return { index: -1, played: [] };
  var R = rnd || Math.random;
  var prev = played || [];
  // 지금 듣고 있는 곡도 '이번 바퀴에 나온 곡'이다 — 자루를 열 때 넣어 두지 않으면
  // 출발한 곡이 같은 바퀴에 한 번 더 걸린다(바퀴가 목록보다 한 곡 짧아진다).
  if (!prev.length && current >= 0 && current < n) prev = [current];
  var seen = {}, i;
  for (i = 0; i < prev.length; i++) seen[prev[i]] = 1;
  var pool = [];
  for (i = 0; i < n; i++) if (!seen[i] && i !== current) pool.push(i);
  // 자루가 비었으면 새 바퀴 — 지금 곡만 빼고 다시 채운다(한 곡뿐이면 그 곡을 다시).
  if (!pool.length) {
    prev = [];
    for (i = 0; i < n; i++) if (i !== current) pool.push(i);
    if (!pool.length) pool = [current];
  }
  var pick = pool[Math.floor(R() * pool.length) % pool.length];
  return { index: pick, played: prev.concat([pick]) };
}

/* ===== 모드-레벨 결정 ===== */

/** master_detail card_list 가 있으면 2분할 레이아웃 */
function hasMasterDetail(view) {
  return (view || []).some(function (p) { return p && p.type === 'card_list' && !!p.master_detail; });
}

/** 동적 필터(filter.from_field) — 결과 필드의 distinct 값(칩 상한 12는 표면에서) */
function dynFilterCats(data, from, field) {
  if (!field || !data) return [];
  var seen = {}, cats = [];
  viewList(data, from || 'items').forEach(function (it) {
    var v = jget(it, field);
    if (v && !seen[v]) { seen[v] = 1; cats.push(String(v)); }
  });
  return cats;
}

/** 동적 필터 적용 — 고른 값의 행만 남긴 통화 사본(map 마커·card_list 동시 거름) */
function applyDynFilter(data, from, field, value) {
  if (!field || value == null || !data) return data;
  var key = from || 'items';
  var arr = viewList(data, key).filter(function (it) { return String(jget(it, field)) === String(value); });
  var nd = {};
  for (var k in data) nd[k] = data[k];
  nd[key] = arr;
  return nd;
}

/** attachment_path(JSON 배열 또는 레거시 단일 문자열) → 경로 배열 */
function parseImagePaths(v) {
  var s = String(v == null ? '' : v).trim();
  if (!s) return [];
  try { var a = JSON.parse(s); if (Array.isArray(a)) return a.map(String); } catch (_e) { /* 레거시 단일 */ }
  return [s];
}

/** card_list의 통화 대상은 명시된 데이터 필드에서만 읽는다(일반 연락처 폴백 금지). */
function mediaCallTarget(prim, item) {
  if (!prim.media_call) return '';
  var target = String(jget(item, prim.media_call) || '').trim();
  return /^(npub1[023456789acdefghjklmnpqrstuvwxyz]{58}|[0-9a-fA-F]{64})$/.test(target) ? target : '';
}

/* ===== 폼 필드 공용 어휘 ===== */

/** 반복 주기 표준 어휘 — recurrence 필드 타입의 baked 옵션(manage_events repeat 값과 일치) */
var RECURRENCE_OPTS = [['none', '한 번'], ['daily', '매일'], ['weekly', '매주'], ['monthly', '매월'], ['yearly', '매년']];

/** date/time 은 그대로, datetime → datetime-local */
function dateInputType(t) { return t === 'datetime' ? 'datetime-local' : t; }

/* --- ESM export (데스크탑 Vite 전용 — 원격 인라인 시 이 블록만 제거된다. 파일의 마지막) --- */
export {
  jget, applyFilter, tplWith, templateNames, appRequest, actionRequest, requiredInputMessage, requestCode, executionRequest, approvalChallenge, continueAppRequest, viewList,
  emptyText, trendUp, statusGlyph, unwrapFinalResult, completionStatus, iblOutcomeError,
  groupPartition, fmtSpark, sparkModel,
  CAL_PERIODIC, calendarModel, calShift, pad2,
  composeChannelOptions, isSlowNet, preloadOf, mediaModel, shuffleNext,
  BACKEND_MEDIA_ROUTES, isBackendRoute, resolveMediaUrl,
  hasMasterDetail, dynFilterCats, applyDynFilter, parseImagePaths,
  RECURRENCE_OPTS, dateInputType, mediaCallTarget,
};
