import { CallButtons } from './media/CallButtons';
import { PlaybackHandoff } from './media/PlaybackHandoff';
/**
 * GenericInstrument — 매니페스트 해석 계기 (앱 표면 제네릭 렌더러의 데스크탑판)
 *
 * 진실 소스: ibl_nodes_src 액션의 app: 블록 → GET /launcher/instruments 자동 파생.
 * 원격 런처(api_launcher_web.py 웹앱)와 동일한 렌더 어휘를 React로 해석한다 —
 * 새 IBL 액션에 app: 블록만 달면 데스크탑·원격에 동시 등장.
 *
 * 2026-07-18 모듈화(1500줄 규칙): generic/ 하위로 분할 —
 *   generic/manifest.ts            타입·runIBL·템플릿 엔진·URL 헬퍼 (비-JSX 공용층)
 *   generic/prims-basic.tsx        Card·KvRow·Sparkline·linkify·DocBlock
 *   generic/prims-edit.tsx         FormPrim·EditableListPrim (+이미지/폴더/AI독 필드)
 *   generic/prims-map-calendar.tsx MapPrim(leaflet)·CalendarPrim
 * 이 파일에는 ViewPrim(★p.type 디스패치 정본 if-chain — build --check 뷰-어휘 가드가
 * 이 파일을 스캔한다)·ViewRenderer·계기 본체(ModePane·GenericInstrument)만 남는다.
 *
 * 어휘 명세: docs/REMOTE_APP_GENERIC_RENDERER_PLAN.md
 *  - view 프리미티브 목록의 정본 = build_ibl_nodes.APP_VIEW_TYPES (+ ibl.md 앱 절 어휘 줄,
 *    뷰-어휘 문서-동기 가드가 대조). 여기 주석에 열거하지 않는다 — 박제 방지.
 *  - compose: 하단 작성바 — $text=작성, {field}=드릴 데이터. 전송 후 새로고침.
 *  - item_click.tabs: 드릴 상세 탭(대화↔이웃정보) — 한 액션 데이터를 탭별 view 로.
 *  - form/editable_list: $field=입력값, {field}=드릴 데이터 → 저장/추가/삭제 후 새로고침(dispatch).
 *  - 표시 템플릿 "{path|filter}": round·num·abs·arrow·opt:앞,뒤·trunc:N
 *  - action 템플릿(edition 2): 치환 없이 원문+inputs 로 실행 — $key=사용자 입력(빈 값=미지정→인자 생략), $item.field=행·드릴 레코드,
 *    뷰-이벤트 페이로드는 $변수로 잔류. 구형 $key/{path} 문자열 치환은 은퇴(2026-10-05) — 공용 코어 actionRequest 는 항상 원문+inputs.
 *
 * 더 풍부한 데스크탑 전용 계기(도서·투자·라디오 등)는 ActionDesktop의
 * OVERRIDES(escape hatch)로 이 렌더러 대신 자기 컴포넌트를 쓴다.
 */
import './generic/project-presentation.css';
import { DocumentOpenRecovery } from './DocumentOpenRecovery';
import { useState, useEffect, useRef, useCallback, useMemo, useContext, type ReactNode } from 'react';
import { ui, useLocale } from '../i18n/ui';
import { StreamPlayer, loadHls } from './StreamPlayer';
import type { StreamData } from './chat/chatUtils';
import {
  type AppInput, type AppButton, type AppCompose, type AppMenuItem, type AppViewPrim, type AppMode,
  type AppInstrument, type Json, type Dispatch, type ViewEvent, type ActionReq,
  runIBL, jget, tpl, actionRequest, requiredInputMessage, templateNames, trendClass, asList,
  composeChannelOptions, mediaSrc, audioUrl, statusGlyph, IMAGE_BASE,
  mediaCallTarget, groupPartition, mediaModel, isSlowNet, shuffleNext, hasMasterDetail, dynFilterCats, applyDynFilter,
  InstrumentMenuContext, type InstrumentMenu,
} from './generic/manifest';
import { linkify, Card, EmptyMsg, KvRow, Sparkline, DocBlock } from './generic/prims-basic';
import { FormPrim, EditableListPrim } from './generic/prims-edit';
import { MapPrim, CalendarPrim } from './generic/prims-map-calendar';
import { EnginePrim } from './generic/prims-engine';

// 기존 import 경로 호환 재수출 — 다른 컴포넌트·계기 뷰가 './GenericInstrument' 에서 타입을 가져간다.
export type {
  AppInput, AppButton, AppCompose, AppComposeChannels, AppViewPrim, AppFormField,
  FormAction, AppFilter, AppMode, AppInstrument, Json, Dispatch, ViewEvent,
} from './generic/manifest';

/* 적응형(HLS) 비디오 — hls.js 가 조각마다 화질을 자동 전환(유튜브 시청 앱, 넷플릭스식).
   autoStartLoad:false + play 시 startLoad = lazy 계약 유지(목록에 떠도 안 받음).
   hls.js 로드 실패·미지원이면 프로그레시브 fallback src 로 조용히 강등. */
const VIDEO_CLS = 'w-full max-w-[880px] mx-auto block rounded-lg bg-black aspect-video';
function HlsVideo({ hlsUrl, fallback, poster, preload }: {
  hlsUrl: string; fallback: string; poster?: string; preload: 'none' | 'metadata';
}) {
  const ref = useRef<HTMLVideoElement>(null);
  const hlsRef = useRef<{ destroy?: () => void } | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let dead = false;
    const v = ref.current;
    if (!v) return;
    if (v.canPlayType('application/vnd.apple.mpegurl')) { v.src = hlsUrl; return; }  // 사파리 네이티브
    loadHls().then((Hls) => {
      if (dead || !Hls || !Hls.isSupported()) { setFailed(true); return; }
      const h = new Hls({ autoStartLoad: false });
      hlsRef.current = h;
      h.loadSource(hlsUrl);
      h.attachMedia(v);
      v.addEventListener('play', () => h.startLoad(), { once: true });
    }).catch(() => setFailed(true));
    return () => { dead = true; hlsRef.current?.destroy?.(); hlsRef.current = null; };
  }, [hlsUrl]);
  if (failed) return <video controls preload={preload} src={fallback} poster={poster} playsInline className={VIDEO_CLS} />;
  return <video ref={ref} controls preload={preload} poster={poster} playsInline className={VIDEO_CLS} />;
}

function ViewPrim({ p, data, onDrill, onRowAction, onStream, busyRow, dispatch, onViewEvent, vars, block }: {
  p: AppViewPrim; data: unknown;
  onDrill: (p: AppViewPrim, item: Json) => void;
  onRowAction: (action: string, item: Json, rowKey: string, refresh?: boolean) => void;
  onStream: (item: Json) => void;
  busyRow: string | null;
  dispatch: Dispatch;
  onViewEvent?: ViewEvent;
  vars?: Record<string, unknown>;  // 모드 입력값 + 뷰-이벤트가 남긴 $변수(selection → $sel 등) — ai_dock 이 읽는다
  block?: AppMode;  // 실행 블록(판본·입력 선언) — ai_dock 등 프리미티브 안의 직접 실행이 actionRequest 에 넘긴다
}) {
  if (p.type === 'map') return <MapPrim p={p} data={data} onViewEvent={onViewEvent} onStream={onStream} />;
  // engine — 외부 편집 엔진 표면을 작업 공간 자료(ref)로 바인딩. 선택·저장은 뷰-이벤트(selection/saved).
  if (p.type === 'engine') return <EnginePrim p={p} data={data} onViewEvent={onViewEvent} vars={vars} block={block} />;

  // group — 파티션 콤비네이터. from 리스트를 by 키로 나눠(입력 순서 보존) 그룹마다 헤더 + 내부 view 재귀 렌더.
  // 각 그룹은 단일통화 {items: 멤버}로 내부 view 에 전달 → 내부 프리미티브는 from:items 로 슬라이스 참조.
  // table:groupby(집계)와 달리 멤버 유지 = 뷰-계층의 groupby(신문 섹션 등). ★뷰-계층에 유일한 재귀 지점.
  if (p.type === 'group') {
    const arr = asList(data, p.from);
    if (!arr.length) return <EmptyMsg p={p} data={data} />;
    // 파티션은 공용 렌더 코어(groupPartition) — 원격 표면과 단일 소스
    const cap = typeof p.max_groups === 'number' ? p.max_groups : undefined;
    const parts = groupPartition(arr, (it: Json) => tpl(p.by, it), cap) as { key: string; members: Json[] }[];
    const inner = (p.view as AppViewPrim[]) || [];
    return (
      <>
        {parts.map(({ key, members }) => {
          const header = p.label ? tpl(p.label, members[0]) : key;
          const gdata = { items: members };
          return (
            <div key={key} className="mb-6">
              <h3 className="text-lg font-bold text-stone-800 border-b-2 border-stone-300 pb-1.5 mb-3">{header}</h3>
              {inner.map((ip, j) => (
                <ViewPrim key={j} p={ip} data={gdata} onDrill={onDrill} onRowAction={onRowAction}
                  onStream={onStream} busyRow={busyRow} dispatch={dispatch} onViewEvent={onViewEvent} vars={vars} block={block} />
              ))}
            </div>
          );
        })}
      </>
    );
  }

  if (p.type === 'metric') {
    const col = trendClass(p, data);
    return (
      <Card>
        {p.label != null && <div className="text-sm text-stone-500">{tpl(p.label, data)}</div>}
        <div className={`text-3xl font-bold ${col || 'text-stone-800'}`}>
          {tpl(p.big, data)}
          {p.unit != null && <span className="text-sm font-normal ml-1">{tpl(p.unit, data)}</span>}
        </div>
        {p.sub != null && <div className={`text-sm ${col ? `${col} font-semibold` : 'text-stone-500'}`}>{tpl(p.sub, data)}</div>}
      </Card>
    );
  }

  if (p.type === 'kv') {
    return (
      <Card className="instrument-kv">
        {p.title != null && <div className="text-xs font-semibold text-stone-400 uppercase mb-1">{String(p.title)}</div>}
        {((p.rows as { k: string; v: string }[]) || []).map((r, i) => (
          <KvRow key={i} k={tpl(r.k, data)} v={tpl(r.v, data)} />
        ))}
      </Card>
    );
  }

  if (p.type === 'kv_list') {
    const arr = asList(data, p.from);
    if (!arr.length) return <EmptyMsg p={p} data={data} />;
    return (
      <Card>
        {p.title != null && <div className="text-xs font-semibold text-stone-400 uppercase mb-1">{String(p.title)}</div>}
        {arr.map((it, i) => (
          <KvRow key={i} k={tpl(p.k, it)} v={tpl(p.v, it)} />
        ))}
      </Card>
    );
  }

  if (p.type === 'card_list') {
    const arr = asList(data, p.from);
    if (!arr.length) return <EmptyMsg p={p} data={data} />;
    const c = (p.card as Json) || {};
    const link = c.link as { href?: string; label?: string } | undefined;
    // wide 카드는 화면 폭에 반응하는 그리드 — 폰=1열, 넓으면 2~4열(유튜브 홈처럼).
    // 전폭 1열 고정이면 데스크탑에서 썸네일이 과하게 커진다.
    const Wrap = ({ children }: { children: ReactNode }) => c.wide
      ? <div className="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))' }}>{children}</div>
      : <>{children}</>;
    return (
      <Wrap>
        {arr.map((it, i) => {
          const img = c.image ? tpl(c.image, it) : '';
          const body = (
            <div className="min-w-0">
              <div className="font-semibold text-sm text-stone-800">{tpl(c.title, it)}</div>
              <div className="text-xs text-stone-500 leading-relaxed">
                {((c.lines as string[]) || []).map((l, j) => <div key={j}>{linkify(tpl(l, it))}</div>)}
              </div>
              {mediaCallTarget(p, it) && <CallButtons target={mediaCallTarget(p, it)} name={String(it.name || '')} compact={false} />}
              {link?.href && tpl(link.href, it) && (
                <a href={tpl(link.href, it)} target="_blank" rel="noreferrer"
                  onClick={(e) => e.stopPropagation()} className="text-xs text-blue-600 hover:underline">
                  {link.label || '상세 →'}
                </a>
              )}
              {(p.menu as AppMenuItem[] | undefined)?.length ? (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {(p.menu as AppMenuItem[]).map((m, mi) => {
                    const rowKey = `${p.type}-${i}-m${mi}`;
                    return (
                      <button key={mi} disabled={busyRow === rowKey}
                        onClick={(e) => {
                          e.stopPropagation();
                          if (m.confirm && !window.confirm(m.confirm)) return;
                          if (m.view) onDrill({ ...p, item_click: { action: m.action, view: m.view } }, it);
                          else onRowAction(m.action, it, rowKey);
                        }}
                        className="px-2.5 py-1 rounded-lg border border-stone-200 text-xs text-stone-700 hover:border-stone-400 disabled:opacity-40">
                        {busyRow === rowKey ? '…' : m.label}
                      </button>
                    );
                  })}
                </div>
              ) : null}
            </div>
          );
          return (
            <Card key={i} onClick={p.item_click ? () => onDrill(p, it) : undefined}>
              {c.image ? (
                // wide: 16:9 가로 썸네일을 위에 크게(유튜브 모바일 홈 카드) — 기본은 세로 썸네일 좌측
                c.wide ? (
                  <div>
                    {img ? <img src={mediaSrc(img)} loading="lazy" className="w-full aspect-video object-cover rounded-lg bg-stone-100" />
                         : <div className="w-full aspect-video rounded-lg bg-stone-100" />}
                    <div className="mt-2">{body}</div>
                  </div>
                ) : (
                <div className="flex gap-3">
                  {img ? <img src={mediaSrc(img)} loading="lazy" className="w-14 h-20 object-cover rounded-md bg-stone-100 shrink-0" />
                       : <div className="w-14 h-20 rounded-md bg-stone-100 shrink-0" />}
                  {body}
                </div>
                )
              ) : body}
            </Card>
          );
        })}
      </Wrap>
    );
  }

  if (p.type === 'image_grid') {
    const arr = asList(data, p.from);
    if (!arr.length) return <EmptyMsg p={p} data={data} />;
    const btn = p.button as AppButton | undefined;  // 행 버튼(사진 빼기 등) — list_action button 과 같은 어휘
    return (
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
        {arr.map((it, i) => {
          const img = p.image ? tpl(p.image, it) : '';
          const rowKey = `${p.type}-${i}`;
          return (
            <div key={i}>
              {img ? <img src={mediaSrc(img)} loading="lazy" className="w-full aspect-[3/4] object-cover rounded-lg bg-stone-100" />
                   : <div className="w-full aspect-[3/4] rounded-lg bg-stone-100" />}
              <div className="font-semibold text-xs text-stone-800 mt-1.5">{tpl(p.title, it)}</div>
              <div className="text-[11px] text-stone-500">
                {((p.lines as string[]) || []).map((l, j) => <div key={j}>{linkify(tpl(l, it))}</div>)}
              </div>
              {btn?.action && (
                <button disabled={busyRow === rowKey}
                  onClick={() => {
                    if (btn.confirm && !window.confirm(btn.confirm)) return;
                    onRowAction(btn.action!, it, rowKey, btn.refresh);
                  }}
                  className="mt-1 px-2.5 py-1 rounded-lg border border-stone-200 text-xs text-stone-700 hover:border-stone-400 disabled:opacity-40">
                  {busyRow === rowKey ? '…' : btn.label || '실행'}
                </button>
              )}
            </div>
          );
        })}
      </div>
    );
  }

  if (p.type === 'thread') {
    const rows = asList(data, p.from);
    const arr = p.reverse === true ? [...rows].reverse() : rows;
    if (!arr.length) return <EmptyMsg p={p} data={data} />;
    // 항목 버튼(item_button) — 본문이 match(정규식, i 플래그)와 일치하는 항목에만 붙는
    // 선언형 버튼 (2026-08-31 뷰 어휘 개정). 캡처 그룹은 {match1}..{matchN} 필드로 액션
    // 템플릿에 들어간다. 계약(정규식·라벨·액션)은 전부 매니페스트 데이터 — 렌더러는
    // 내용어(창고 등)를 모른다(표준/사전 경계).
    const ib = p.item_button as { match?: string; label?: string; action?: string; refresh?: boolean } | undefined;
    let ibRe: RegExp | null = null;
    try { ibRe = ib?.match && ib?.action ? new RegExp(ib.match, 'i') : null; } catch { ibRe = null; }
    return (
      <div className="instrument-thread flex flex-col gap-1.5 py-1">
        {arr.map((it, i) => {
          const mine = p.mine ? !!jget(it, p.mine as string) : false;
          const meta = p.meta ? tpl(p.meta, it) : '';
          const time = p.time ? tpl(p.time, it) : '';
          const status = p.status ? statusGlyph(String(jget(it, p.status as string) || '')) : '';
          const foot = [meta, time, status].filter(Boolean).join(' · ');
          const text = tpl(p.text, it);
          const m = ibRe ? text.match(ibRe) : null;
          const rowKey = `${p.type}-ib-${i}`;
          return (
            <div key={i} className={`flex flex-col ${mine ? 'items-end' : 'items-start'}`}>
              <div data-mine={mine} className={`instrument-bubble max-w-[78%] px-3.5 py-2 rounded-2xl text-sm leading-relaxed whitespace-pre-wrap break-words ${
                mine ? 'bg-stone-800 text-white rounded-br-sm' : 'bg-white border border-stone-200 text-stone-800 rounded-bl-sm'}`}>
                {text}
              </div>
              {m && (
                <button disabled={busyRow === rowKey}
                  onClick={() => {
                    const ext: Json = { ...it };
                    m.slice(1).forEach((g, gi) => { ext[`match${gi + 1}`] = g ?? ''; });
                    onRowAction(ib!.action!, ext, rowKey, ib!.refresh);
                  }}
                  className="mt-1 px-2.5 py-1 rounded-lg border border-stone-200 text-xs text-stone-600 hover:border-stone-400 disabled:opacity-40">
                  {busyRow === rowKey ? '…' : (ib!.label || '실행')}
                </button>
              )}
              {foot && <div className="text-[10px] text-stone-400 mt-0.5 px-1">{foot}</div>}
            </div>
          );
        })}
      </div>
    );
  }

  if (p.type === 'sparkline') return <Sparkline p={p} data={data} />;

  // blocks — 문서 IR 렌더. from 배열의 각 원소 = 블록 {type, ...}.
  if (p.type === 'blocks') {
    const arr = asList(data, p.from);
    if (!arr.length) return <EmptyMsg p={p} data={data} />;
    return (
      <div className="bg-white border border-stone-200 rounded-xl px-5 py-4">
        {arr.map((b, i) => <DocBlock key={i} b={b} />)}
      </div>
    );
  }

  if (p.type === 'media_player') {
    const arr = asList(data, p.from);
    if (!arr.length) return <EmptyMsg p={p} data={data} />;
    // continuous: 한 곡이 끝나면 같은 프리미티브의 다음 곡 자동 재생 (앨범·플레이리스트 연속 듣기).
    // 🔀 랜덤이 켜져 있으면 다음 순서 대신 셔플이 고른 곡 — 그 규칙(섞은 자루)은 공용 코어
    // shuffleNext 가 정본이라 원격 표면과 단일 소스다 — 여기선 DOM 만 만진다.
    type MpGroup = HTMLElement & { __mpPlayed?: number[] };
    const mpPlayAt = (all: HTMLAudioElement[], i: number) => {
      const a = all[i];
      if (a) { a.play().catch(() => {}); a.scrollIntoView({ block: 'nearest' }); }
    };
    const onEnded = p.continuous ? (e: { currentTarget: HTMLAudioElement }) => {
      const group = e.currentTarget.closest('[data-mp-group]') as MpGroup | null;
      if (!group) return;
      const all = Array.from(group.querySelectorAll('audio'));
      const cur = all.indexOf(e.currentTarget);
      if (group.dataset.mpShuffle === '1') {
        const r = shuffleNext(all.length, cur, group.__mpPlayed || []) as { index: number; played: number[] };
        group.__mpPlayed = r.played;
        if (r.index >= 0) mpPlayAt(all, r.index);
        return;
      }
      mpPlayAt(all, cur + 1);
    } : undefined;
    // 토글: 켜면 그 자리에서 무작위 한 곡으로 옮겨 재생하고, 끄면 순서 재생으로 돌아간다
    // (끄는 순간엔 듣던 곡을 건드리지 않는다).
    const onShuffle = (e: { currentTarget: HTMLButtonElement }) => {
      const btn = e.currentTarget;
      const group = btn.closest('[data-mp-group]') as MpGroup | null;
      if (!group) return;
      const on = group.dataset.mpShuffle !== '1';
      group.dataset.mpShuffle = on ? '1' : '0';
      btn.textContent = on ? '🔀 랜덤 켜짐' : '🔀 랜덤';
      if (!on) return;
      const all = Array.from(group.querySelectorAll('audio'));
      let cur = -1;
      all.forEach((a, i) => { if (!a.paused) cur = i; });
      const r = shuffleNext(all.length, cur, []) as { index: number; played: number[] };
      group.__mpPlayed = r.played;
      if (r.index >= 0) mpPlayAt(all, r.index);
    };
    // 소스 결정(lazy preload·src_low 저대역 선택·video 분기·HLS)은 공용 렌더 코어(mediaModel/
    // isSlowNet) — 원격 표면과 단일 소스. 여기선 그 결정을 데스크탑 URL(백엔드 origin 부착)과
    // 마크업으로 옮기기만 한다. navigator.connection 은 크로미움 계열에 존재(테슬라 실측).
    const slowNet = isSlowNet((navigator as unknown as { connection?: { downlink?: number; rtt?: number } }).connection);
    return (
      <div className="flex flex-col gap-3" data-mp-group={p.continuous ? '1' : undefined}>
        {!!p.continuous && arr.length > 1 && (
          <button type="button" onClick={onShuffle}
            className="self-start text-xs px-2 py-1 rounded border border-stone-300 text-stone-600 hover:bg-stone-50">🔀 랜덤</button>
        )}
        {arr.map((it, i) => {
          // arr.length 를 함께 넘긴다 — 긴 목록은 lazy 선언이 없어도 preload='none'(공용 코어 판정).
          const m = mediaModel(p, it, tpl, slowNet, arr.length) as
            { src: string; hls: string; isVideo: boolean; poster: string; title: string; preload: 'none' | 'metadata' };
          const src = audioUrl(m.src);
          // 플레이어의 세 소스(src·hls·poster)는 같은 규칙으로 푼다 — 원격 표면과 동형.
          const poster = m.poster ? audioUrl(m.poster) : undefined;
          return (
            <div key={i} className="bg-white border border-stone-200 rounded-xl px-4 py-3">
              {m.title && <div className="text-sm font-semibold text-stone-800 mb-2">{m.title}</div>}
              {src || (m.isVideo && m.hls) ? (m.isVideo
                       // 적응형(HLS) 우선 — 폴백=프로그레시브. max-w 캡(전폭 확대 금지)은 VIDEO_CLS.
                       ? (m.hls
                           ? <HlsVideo hlsUrl={audioUrl(m.hls)} fallback={src} poster={poster} preload={m.preload} />
                           : <video controls preload={m.preload} src={src} poster={poster} playsInline className={VIDEO_CLS} />)
                       : <audio controls preload={m.preload} src={src} className="w-full" onEnded={onEnded} />)
                   : <div className="text-xs text-stone-400">재생할 오디오가 없습니다.</div>}
              <PlaybackHandoff />
            </div>
          );
        })}
      </div>
    );
  }

  if (p.type === 'form') return <FormPrim p={p} data={data} dispatch={dispatch} vars={vars} block={block} />;
  if (p.type === 'editable_list') return <EditableListPrim p={p} data={data} dispatch={dispatch} />;
  if (p.type === 'calendar') return <CalendarPrim p={p} data={data} dispatch={dispatch} />;

  if (p.type === 'list_action') {
    const arr = asList(data, p.from);
    if (!arr.length) return <EmptyMsg p={p} data={data} />;
    const btn = p.button as AppButton | undefined;
    const btn2 = p.button2 as AppButton | undefined;
    // 행 드롭다운(select) — 선택 즉시 action 실행({sel}=고른 값). button 과 공존 가능.
    const sel = p.select as { value?: string; options?: { value: string; label: string }[]; action?: string; refresh?: boolean } | undefined;
    return (
      <>
        {arr.map((it, i) => {
          const rowKey = `${p.type}-${i}`;
          const rowKey2 = `${p.type}-${i}-2`;
          const rowKeyS = `${p.type}-${i}-sel`;
          return (
            <Card className="instrument-actions" key={i} onClick={p.item_click ? () => onDrill(p, it) : undefined}>
              <div className="flex items-center gap-3">
                {p.icon != null && <span className="text-lg">{String(p.icon)}</span>}
                <div className="flex-1 min-w-0">
                  <div className="font-semibold text-sm text-stone-800">{tpl(p.title, it)}</div>
                  <div className="text-xs text-stone-500 truncate">{tpl(p.sub, it)}</div>
                </div>
                {sel && sel.action && (
                  <select disabled={busyRow === rowKeyS} value={tpl(sel.value, it)}
                    onClick={(e) => e.stopPropagation()}
                    onChange={(e) => { e.stopPropagation(); onRowAction(sel.action!, { ...it, sel: e.target.value }, rowKeyS, sel.refresh); }}
                    className="px-2 py-1.5 rounded-lg border border-stone-200 text-sm text-stone-800 hover:border-stone-400 disabled:opacity-40 bg-white">
                    {(sel.options || []).map((o, j) => <option key={j} value={String(o.value)}>{o.label}</option>)}
                  </select>
                )}
                {btn && (
                  <button disabled={busyRow === rowKey}
                    onClick={(e) => { e.stopPropagation(); if (btn.confirm && !window.confirm(btn.confirm)) return; btn.stream ? onStream(it) : btn.action && onRowAction(btn.action, it, rowKey, btn.refresh); }}
                    className="px-3 py-1.5 rounded-lg border border-stone-200 text-sm text-stone-800 hover:border-stone-400 disabled:opacity-40">
                    {busyRow === rowKey ? '…' : btn.label || '▶'}
                  </button>
                )}
                {btn2 && (
                  <button disabled={busyRow === rowKey2}
                    onClick={(e) => { e.stopPropagation(); if (btn2.confirm && !window.confirm(btn2.confirm)) return; btn2.stream ? onStream(it) : btn2.action && onRowAction(btn2.action, it, rowKey2, btn2.refresh); }}
                    className="px-3 py-1.5 rounded-lg border border-stone-200 text-sm text-stone-800 hover:border-stone-400 disabled:opacity-40">
                    {busyRow === rowKey2 ? '…' : btn2.label || '⬇'}
                  </button>
                )}
              </div>
            </Card>
          );
        })}
      </>
    );
  }

  return null;
}

function ViewRenderer({ view, data, onDrill, onRowAction, onStream, busyRow, dispatch, onViewEvent, vars, block }: {
  view: AppViewPrim[]; data: Json;
  onDrill: (p: AppViewPrim, item: Json) => void;
  onRowAction: (action: string, item: Json, rowKey: string, refresh?: boolean) => void;
  onStream: (item: Json) => void;
  busyRow: string | null;
  dispatch: Dispatch;
  onViewEvent?: ViewEvent;
  vars?: Record<string, unknown>;
  block?: AppMode;
}) {
  if (data.error) return <p className="text-sm text-stone-400">{String(data.error)}</p>;
  if (data.success === false) return <p className="text-sm text-stone-400">{String(data.message || '실패')}</p>;
  return (
    <>
      {view.map((p, i) => (
        <ViewPrim key={i} p={p} data={data} onDrill={onDrill} onRowAction={onRowAction} onStream={onStream} busyRow={busyRow} dispatch={dispatch} onViewEvent={onViewEvent} vars={vars} block={block} />
      ))}
    </>
  );
}

// ===== 계기 본체 =====

// 대입·람다의 지역 변수는 입력이 아니다. 실제 외부 입력만 기다리고 원문은 보존한다.
function resolveOptionsAction(template: string, values: Record<string, string>): { code: string; missing: boolean } {
  return { code: template, missing: templateNames(template).some((key: string) => !values[key]) };
}
// 배열은 option_value/option_label로, 딕셔너리({이름:코드})는 entries로 정규화
function normalizeOptions(raw: unknown, inp: AppInput): { value: string; label: string }[] {
  if (Array.isArray(raw)) return raw.map((o) => ({
    value: String((o as Json)[inp.option_value || 'value'] ?? ''),
    label: String((o as Json)[inp.option_label || 'label'] ?? ''),
  }));
  if (raw && typeof raw === 'object') return Object.entries(raw as Json).map(([k, v]) => ({ value: String(v), label: k }));
  return [];
}

// file 입력 프리미티브 — 선택 즉시 /launcher/upload 에 raw body 로 올리고 값=서버 절대경로.
// 핸들러는 그 경로를 그대로 연다(ingest 층 분해 ①운반 — 도메인 무관 공용).
function FileInput({ inp, value, onChange }: { inp: AppInput; value: string; onChange: (v: string) => void }) {
  const [label, setLabel] = useState('');
  const [busy, setBusy] = useState(false);
  const [dragDepth, setDragDepth] = useState(0);
  const ref = useRef<HTMLInputElement>(null);
  const pick = async (f: File | undefined) => {
    if (!f) return;
    setBusy(true);
    try {
      const r = await fetch(`${IMAGE_BASE}/launcher/upload?name=${encodeURIComponent(f.name)}`, { method: 'POST', body: f });
      const d = await r.json();
      if (d?.success && d.path) { onChange(d.path); setLabel(f.name); }
      else { onChange(''); setLabel(''); alert(d?.error || '업로드 실패'); }
    } catch { onChange(''); setLabel(''); alert('업로드 실패 (네트워크)'); }
    setBusy(false);
  };
  // 드래그&드롭 — 이 입력이 있는 탭이 열려 있는 동안 창 어디에나 파일을 끌어다 놓으면 업로드
  const pickRef = useRef(pick);
  pickRef.current = pick;
  useEffect(() => {
    const hasFiles = (e: DragEvent) => !!e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files');
    const over = (e: DragEvent) => { if (hasFiles(e)) e.preventDefault(); };
    const enter = (e: DragEvent) => { if (hasFiles(e)) setDragDepth((d) => d + 1); };
    const leave = () => setDragDepth((d) => Math.max(0, d - 1));
    const drop = (e: DragEvent) => {
      setDragDepth(0);
      if (e.dataTransfer?.files?.length) { e.preventDefault(); pickRef.current(e.dataTransfer.files[0]); }
    };
    window.addEventListener('dragover', over);
    window.addEventListener('dragenter', enter);
    window.addEventListener('dragleave', leave);
    window.addEventListener('drop', drop);
    return () => {
      window.removeEventListener('dragover', over);
      window.removeEventListener('dragenter', enter);
      window.removeEventListener('dragleave', leave);
      window.removeEventListener('drop', drop);
    };
  }, []);
  return (
    <div className="flex items-center gap-2 min-w-0">
      {dragDepth > 0 && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-800/30 pointer-events-none">
          <div className="px-6 py-4 rounded-2xl bg-white shadow-lg border-2 border-dashed border-stone-400 text-stone-700 text-base">
            📎 여기에 파일을 놓으세요
          </div>
        </div>
      )}
      <input ref={ref} type="file" accept={inp.accept || ''} className="hidden"
        onChange={(e) => pick(e.target.files?.[0])} />
      <button onClick={() => ref.current?.click()} disabled={busy}
        className="px-3 py-2 rounded-lg border border-stone-200 bg-white text-sm text-stone-700 hover:bg-stone-50 whitespace-nowrap">
        {busy ? '올리는 중…' : `📎 ${inp.label || '파일'}`}
      </button>
      {value && label && (
        <span className="text-xs text-stone-500 truncate max-w-[160px]" title={label}>
          {label} <button className="text-stone-400 hover:text-stone-600" onClick={() => { onChange(''); setLabel(''); if (ref.current) ref.current.value = ''; }}>✕</button>
        </span>
      )}
    </div>
  );
}

function SelectInput({ inp, values, onChange, block }: { inp: AppInput; values: Record<string, string>; onChange: (v: string) => void; block?: AppMode }) {
  const staticOpts = inp.options ? inp.options.map((o) => ({ value: String(o.value), label: String(o.label) })) : null;
  const [options, setOptions] = useState<{ value: string; label: string }[]>(staticOpts || []);
  const value = values[inp.key] || '';

  // 종속 옵션: $형제 치환된 액션이 바뀌면 다시 불러온다 (cascade)
  const resolved = !staticOpts && inp.options_action ? resolveOptionsAction(inp.options_action, values) : null;
  // 판본 2 블록은 치환 없이 원문+inputs(형제 입력값). missing(종속 부모 미선택) 판정은 공통.
  const actionReq: ActionReq = resolved && !resolved.missing
    ? (block?.edition === 2 ? actionRequest(block, inp.options_action as string, values) : resolved.code) : '';
  const actionCode = typeof actionReq === 'string' ? actionReq : JSON.stringify(actionReq);
  useEffect(() => {
    if (staticOpts) return;
    if (!actionCode) { setOptions([]); return; }
    let alive = true;
    runIBL(actionReq).then((d) => { if (alive) setOptions(normalizeOptions(jget(d, inp.options_from), inp)); }).catch(() => {});
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [actionCode]);

  // 옵션이 갱신돼 현재 값이 더 이상 유효하지 않으면 자동 해제 (부모 변경 시 stale 정리)
  useEffect(() => {
    if (value && options.length && !options.some((o) => o.value === value)) onChange('');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [options]);

  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}
      className="px-3 py-2 rounded-lg border border-stone-200 bg-white text-sm text-stone-900">
      <option value="">{inp.label || '전체'}</option>
      {options.map((o, i) => <option key={i} value={o.value}>{o.label}</option>)}
    </select>
  );
}

type DrillTab = { name: string; view: AppViewPrim[]; compose?: AppCompose };
type DrillState = { poll?: { while: string; interval_ms?: number }; data: Json; action: ActionReq; item: Json; view?: AppViewPrim[]; compose?: AppCompose; tabs?: DrillTab[] };  // action: 재조회용 실행 요청(구형 문자열 또는 판본 2 봉투)

const isLanding = (m: AppMode) => !!m.auto_run && !(m.inputs || []).length && (m.view || []).some((v) => v.type === 'engine');
type ModePreset = { values: Record<string, string>; data: Json };
type Picker = { selectFile?: (opts?: { title?: string; defaultPath?: string }) => Promise<string | null>; selectFolder?: () => Promise<string | null> };
const picker = () => (window as unknown as { electron?: Picker }).electron;
const canBrowse = (inp: AppInput) => !!(inp.browse_kind === 'folder' ? picker()?.selectFolder : picker()?.selectFile);
/* 폴더는 OS 폴더 선택 창, 파일은 browse(작업 공간 기준 폴더)를 시작 위치로 쓴다. */
async function browsePath(block: AppMode, inp: AppInput): Promise<string | null> {
  if (inp.browse_kind === 'folder') return (await picker()?.selectFolder?.()) ?? null;
  let defaultPath: string | undefined;
  try {
    const parts = String(inp.browse || '').split('/').filter(Boolean);
    const name = parts.pop();
    const listed = await runIBL(actionRequest(block, '$안 = [self:list]{path: $p}\nreturn {items: $안}', { p: parts.join('/') || '.' }));
    const hit = asList(listed, 'items').find((r) => r && typeof r === 'object' && (r as Json).name === name && (r as Json).is_dir);
    if (hit) defaultPath = String((hit as Json).path || '') || undefined;
  } catch { /* 시작 폴더 없이 연다 */ }
  return (await picker()?.selectFile?.({ title: inp.placeholder || '파일 선택', defaultPath })) ?? null;
}
async function runMode(block: AppMode, values: Record<string, string>): Promise<{ data: Json; error?: string }> {
  try {
    const d = await runIBL(actionRequest(block, block.action || '', values));
    return d?.error || d?.success === false ? { data: d, error: String(d.error || d.message || '실패') } : { data: d };
  } catch (e) { return { data: null as unknown as Json, error: e instanceof Error ? e.message : String(e) }; }
}

/* 접힌 메뉴의 작은 창 — 그 모드의 입력을 받아 실행하고, 성공했을 때만 결과를 넘긴다(실패는 여기서 보여 주고 머문다). */
function ModeDialog({ mode, sourceMode, initial, error: firstError, autoRun, onCancel, onDone }: {
  mode: AppMode; sourceMode: AppMode; initial: Record<string, string>; error?: string; autoRun?: boolean;
  onCancel: () => void; onDone: (values: Record<string, string>, data: Json) => Promise<void>;
}) {
  const [values, setValues] = useState(initial);
  const [error, setError] = useState(firstError || '');
  const alive = useRef(true);
  const started = useRef(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const [busy, setBusy] = useState(false);
  const set = (key: string, v: string) => setValues((s) => ({ ...s, [key]: v }));
  const submit = async () => {
    if (busy) return;
    const missing = (sourceMode.inputs || []).find((inp) => inp.required && !values[inp.key]);
    if (missing) { setError(`${missing.placeholder || missing.key} — 비어 있습니다`); return; }
    setBusy(true); setError('');
    try {
      let r = await runMode(sourceMode, values);
      const until = Date.now() + 360000;
      while (alive.current && r.error?.includes('conversion_in_progress') && Date.now() < until) {
        await new Promise(resolve => setTimeout(resolve, 2000));
        if (!alive.current) return;
        r = await runMode(sourceMode, values);
      }
      if (!alive.current) return;
      if (r.error) setError(r.error); else await onDone(values, r.data);
    } catch (e) { if (alive.current) setError(e instanceof Error ? e.message : String(e)); }
    finally { if (alive.current) setBusy(false); }
  };
  useEffect(() => { if (autoRun && !started.current) { started.current = true; void submit(); } }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const cancel = () => { alive.current = false; onCancel(); };
  const field = 'w-full px-3 py-2 rounded-lg border border-stone-200 bg-white text-sm text-stone-900 placeholder:text-stone-400 focus:outline-none focus:border-stone-400';
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4" onClick={cancel}>
      <div role="dialog" aria-label={mode.name} className="w-full max-w-md rounded-2xl bg-white shadow-xl border border-stone-200 p-5 flex flex-col gap-2.5"
        onClick={(e) => e.stopPropagation()} onKeyDown={(e) => { if (e.key === 'Escape') cancel(); }}>
        <div className="font-semibold text-stone-800">{mode.name}</div>
        {mode.note && <div className="text-xs text-stone-500">{mode.note}</div>}
        {(mode.inputs || []).map((inp, i) => {
          const src = (sourceMode.inputs || [])[i] || inp;
          return inp.type === 'select' ? (
            <div key={inp.key} className="instrument-inputs flex"><SelectInput inp={inp} values={values} block={sourceMode} onChange={(v) => set(inp.key, v)} /></div>
          ) : (
            <div key={inp.key} className="flex gap-2">
              <input autoFocus={i === 0} value={values[inp.key] || ''} placeholder={inp.placeholder || ''} className={field}
                onChange={(e) => set(inp.key, e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) void submit(); }} />
              {src.browse && canBrowse(src) && (
                <button onClick={async () => { try { const f = await browsePath(sourceMode, src); if (f) set(inp.key, f); } catch { setError('파일 창을 열지 못했습니다 — 앱을 완전히 종료했다가 다시 시작하면 열립니다. 지금은 경로를 직접 적어 주세요.'); } }}
                  className="shrink-0 px-3 py-2 rounded-lg border border-stone-200 text-sm text-stone-700 hover:border-stone-400">찾아보기…</button>
              )}
            </div>
          );
        })}
        {busy && <p role="status" className="text-sm text-stone-600">문서를 여는 중… 필요한 형식 변환을 진행합니다.</p>}
        {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
        <DocumentOpenRecovery error={error} path={values.path} onError={setError} onReady={async d => {
          if (alive.current) await onDone(values, { resource: d.document.id, kind: 'document', title: d.document.title });
        }} />
        <div className="flex justify-end gap-2 pt-1">
          <button onClick={cancel} className="px-4 py-2 rounded-lg text-sm text-stone-600 hover:bg-stone-100">취소</button>
          <button disabled={busy} onClick={() => void submit()} className="px-4 py-2 rounded-lg bg-stone-800 text-white text-sm hover:bg-stone-700 disabled:opacity-40">{busy ? '…' : (mode.run_label || '실행')}</button>
        </div>
      </div>
    </div>
  );
}

function ModePane({ mode, sourceMode, preset, openNeighborId, onDeepLinkDone, sharedValues, onBusy, projectStyle = false }: {
  projectStyle?: boolean;
  sharedValues: Record<string, string>;
  onBusy: (busy: boolean) => void;
  preset?: ModePreset;  // 메뉴의 작은 창에서 이미 받은 입력과 실행 결과 — 그대로 세우고 다시 실행하지 않는다
  mode: AppMode;
  sourceMode: AppMode; // Execution identity is independent of display language.
  openNeighborId?: number | null;   // 딥링크 — 이 이웃 id 의 행으로 자동 드릴(메신저 DM 진입 등)
  onDeepLinkDone?: () => void;
}) {
  const initVals = useCallback(() => {
    const v: Record<string, string> = {};
    (sourceMode.inputs || []).forEach((inp) => { v[inp.key] = inp.default || ''; });
    if (sourceMode.filter?.items?.length) {
      const def = sourceMode.filter.items.find((x) => x.default) || sourceMode.filter.items[0];
      v[sourceMode.filter.key || 'filter'] = String(def.value);
    }
    return { ...v, ...sharedValues };
  }, [sourceMode, sharedValues]);

  const [values, setValues] = useState<Record<string, string>>(initVals);
  const [data, setData] = useState<Json | null>(null);
  const [drill, setDrill] = useState<DrillState | null>(null);
  const [catFilter, setCatFilter] = useState<string | null>(null);  // 동적 필터(from_field) 선택값 — 클라이언트 측 거르기
  const [tabIdx, setTabIdx] = useState(0);
  const [loading, setLoading] = useState(false);
  const [commandBusy, setCommandBusy] = useState(false);
  const commandFlight = useRef(false);
  useEffect(() => { onBusy(loading || commandBusy); }, [loading, commandBusy, onBusy]);
  const [error, setError] = useState<string | null>(null);
  const [busyRow, setBusyRow] = useState<string | null>(null);
  const [stream, setStream] = useState<Json | null>(null);  // 스트림 재생 오버레이(CCTV '▶ 보기' 등) — 행 데이터를 StreamPlayer 로
  const [notice, setNotice] = useState<string | null>(null);  // 행 액션 성공 메시지(즐겨찾기 추가 등) — 잠깐 표시
  const [composeText, setComposeText] = useState('');
  const [composeCh, setComposeCh] = useState('');  // 선택된 발신 채널 키 (빈값=첫 후보)
  const [sending, setSending] = useState(false);
  const composeRequest = useRef({ key: '', id: '' });
  const requestVersion = useRef(0);
  const conversationScroll = useRef<HTMLDivElement>(null);
  const followConversation = useRef(true);
  const valuesRef = useRef(values);
  valuesRef.current = values;
  // 뷰-이벤트가 남긴 $변수(keep 규약) — 타입 보존(좌표 Number·selection Record). 입력값(values)과 합쳐 요청에 실린다.
  const [eventVars, setEventVars] = useState<Record<string, unknown>>({});
  const eventVarsRef = useRef(eventVars);
  eventVarsRef.current = eventVars;
  // $principal — 보고 있는 주체(서버가 매니페스트에 요청마다 붙임). 읽기 전용 표시·분기용; 판정은 서버 문맥의 principal.
  const allVars = useCallback((): Record<string, unknown> => ({ principal: (sourceMode as AppInstrument).principal, ...valuesRef.current, ...eventVarsRef.current }), [sourceMode]);
  // onDrill 은 의존성 없이(정체성 고정) 만들어지므로 현재 드릴을 ref 로 본다 — recursive 드릴이
  // "지금 보고 있는 뷰"를 물려받아야 하는데, 클로저로 잡으면 첫 렌더 값에 박제된다.
  const drillRef = useRef<DrillState | null>(null);
  drillRef.current = drill;

  const run = useCallback(async (override?: Record<string, string>) => {
    if (!sourceMode.action) return;
    const vals = override || valuesRef.current;
    const missing = requiredInputMessage(sourceMode, sourceMode.action, vals);
    if (missing) { setError(missing); return; }
    const version = ++requestVersion.current;
    setLoading(true); setError(null); setDrill(null); setCatFilter(null);
    try {
      const next = await runIBL(actionRequest(sourceMode, sourceMode.action, { ...vals, ...eventVarsRef.current }));
      if (version === requestVersion.current) setData(next);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [sourceMode]);

  // 모드 진입 시 초기화 + auto_run
  useEffect(() => {
    ++requestVersion.current;
    const v = { ...initVals(), ...(preset?.values || {}) };
    setValues(v); setEventVars({}); setData(preset?.data ?? null); setDrill(null); setError(null); setComposeText(''); setComposeCh(''); setCatFilter(null);
    if (sourceMode.auto_run && !preset) run(v);
  }, [sourceMode, initVals, run, preset]);

  const onDrill = useCallback(async (p: AppViewPrim, item: Json) => {
    const dc = p.item_click as { action: string; poll?: { while: string; interval_ms?: number }; recursive?: boolean; view?: AppViewPrim[]; compose?: AppCompose; tabs?: DrillTab[] } | undefined;
    if (!dc) return;
    const version = ++requestVersion.current;
    followConversation.current = !dc.recursive;
    setLoading(true); setError(null); setComposeText(''); setComposeCh(''); setTabIdx(0);
    try {
      // 드릴 액션의 $입력(현재 다이얼 값) + {필드}(클릭 행) 둘 다 치환 — realty 추이처럼
      // "현재 지역·유형 + 클릭한 단지"를 합쳐 묻는 드릴을 지원.
      const code = actionRequest(sourceMode, dc.action, allVars(), item);
      const d = await runIBL(code);
      if (version !== requestVersion.current) return;
      if (d && typeof d === 'object') (d as Json)._item = item; // 드릴 뷰에서 클릭 행 참조용
      // recursive: 지금 보고 있는 드릴 화면(뷰 또는 탭)을 그대로 다시 쓴다 — 깊이를 모르는
      // 트리(폴더 등)를 한 벌 선언으로 무제한 탐색. 선언에 view/tabs 가 있으면 그것이 이긴다.
      const inh = dc.recursive ? drillRef.current : null;
      setDrill({
        data: d, action: code, item, compose: dc.compose, poll: dc.poll,
        view: dc.view ?? inh?.view,
        tabs: dc.tabs ?? inh?.tabs,
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [sourceMode, allVars]);

  // 딥링크 — 창을 "이 이웃의 대화"로 바로 연다(이웃찾기 DM 등). 목록 데이터가 도착한 뒤
  // 마스터 card_list 에서 id 일치 행을 찾아 자동 드릴. 못 찾으면(검색·레벨 필터에 가려짐 등)
  // 조용히 소비만 한다 — 목록은 이미 떠 있으니 사용자가 직접 고르면 된다.
  useEffect(() => {
    if (openNeighborId == null || !data) return;
    const p = (mode.view || []).find(
      (v) => v?.type === 'card_list' && (v as { item_click?: unknown }).item_click,
    );
    if (p) {
      const items = asList(data, (p as { from?: string }).from) as Json[];
      const target = items.find((it) => String(jget(it, 'id')) === String(openNeighborId));
      if (target) onDrill(p, target);
    }
    onDeepLinkDone?.();
  }, [openNeighborId, data, mode, onDrill, onDeepLinkDone]);

  // 현재 뷰 새로고침 (드릴이면 드릴 액션 재실행, 아니면 모드 액션)
  const refreshCurrent = useCallback(async () => {
    if (drill) {
      const nd = await runIBL(drill.action);
      if (nd && typeof nd === 'object') (nd as Json)._item = drill.item;
      setDrill((s) => (s?.action === drill.action ? { ...s, data: nd } : s));
      // ★마스터 목록도 함께 갱신 — 드릴 폼 저장이 바꾼 값(비즈니스 레벨 등)이 왼쪽 목록에
      //   바로 반영되게. run()은 setDrill(null)로 드릴을 닫아버리므로 데이터만 조용히 다시 당긴다.
      if (mode.action) {
        const vals = valuesRef.current;
        const ok = (mode.inputs || []).every((inp) => !inp.required || vals[inp.key]);
        if (ok) {
          try { setData(await runIBL(actionRequest(sourceMode, mode.action, { ...vals, ...eventVarsRef.current }))); } catch { /* 목록은 다음 조회가 진실 */ }
        }
      }
    } else {
      run();
    }
  }, [drill, run, mode, sourceMode]);

  const pollEnabled = drill?.poll ? !!jget(drill.data, drill.poll.while) : false;
  // 선언형 비동기 상세 조회: 이전 화면의 응답은 버리고, 작성 중인 입력은 유지한다.
  useEffect(() => {
    const target = drillRef.current;
    if (!target?.poll || !pollEnabled || target.tabs?.[tabIdx]?.view.some(v => v.type === 'form')) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const nd = await runIBL(target.action);
        if (stopped || drillRef.current?.action !== target.action) return;
        if (nd.error || nd.success === false) throw new Error(String(nd.error || nd.message));
        nd._item = target.item;
        setDrill(s => s?.action === target.action ? { ...s, data: nd } : s);
      } catch (e) { if (!stopped) setError(String(e)); }
      if (!stopped) timer = setTimeout(poll, Math.max(1000, target.poll?.interval_ms || 2000));
    };
    timer = setTimeout(poll, Math.max(1000, target.poll.interval_ms || 2000));
    return () => { stopped = true; clearTimeout(timer); };
  }, [drill?.action, drill?.poll, pollEnabled, tabIdx]);

  // 액션 실행기: $field 치환 + {path}(rowContext, 기본 드릴 데이터) 치환 → 실행 → 새로고침
  const dispatch = useCallback<Dispatch>(async (template, fieldValues, rowContext, opts) => {
    try {
      // 모드 입력값도 $key 치환에 합류 — form/행 액션이 상단 셀렉터(포털 선택 등)를 참조 가능.
      // 필드값이 우선이라 키 충돌 시 기존 동작 그대로. (원격 dispatchAction 과 파리티)
      const ctx = rowContext ?? (drill ? drill.data : undefined);
      const code = actionRequest(sourceMode, template, { ...allVars(), ...(fieldValues || {}) }, ctx);
      const d = await runIBL(code);
      if (d?.error || d?.success === false) { alert(String(d.error || d.message || '실패')); return false; }
      if (opts?.back && drill) {
        setDrill(null); setComposeText(''); setComposeCh('');
        // ★목록도 재조회 — 삭제된 행이 옛 목록에 남지 않게(원격 runMode() 파리티).
        //   refreshCurrent()는 방금 닫은 드릴 액션을 재실행하므로 목록만 조용히 당긴다.
        if (mode.action) {
          const vals = valuesRef.current;
          const filled = (mode.inputs || []).every((inp) => !inp.required || vals[inp.key]);
          if (filled) {
            try { setData(await runIBL(actionRequest(sourceMode, mode.action, { ...vals, ...eventVarsRef.current }))); } catch { /* 목록은 다음 조회가 진실 */ }
          }
        }
      } else await refreshCurrent();
      return true;
    } catch (e) {
      alert('실패: ' + (e instanceof Error ? e.message : String(e)));
      return false;
    }
  }, [drill, refreshCurrent, mode, sourceMode, allVars]);

  // 작성바 전송 — $text + {path}(드릴 데이터) 치환 → 실행 → 새로고침
  const composeSend = useCallback(async (cmp: AppCompose) => {
    const text = composeText.trim();
    if (!text || sending) return;
    followConversation.current = true;
    const destination = drill?.action;
    const key = JSON.stringify([destination, text]);
    if (composeRequest.current.key !== key) composeRequest.current = { key, id: crypto.randomUUID() };
    setSending(true);
    const opts = composeChannelOptions(cmp, drill?.data);
    const sel = opts.find((o) => o.key === composeCh) || opts[0];
    const extra: Record<string, string> = sel ? { channel_type: sel.channel_type, to: sel.to } : {};
    const ok = await dispatch(cmp.action, { text, request_id: composeRequest.current.id, ...extra });
    if (ok && drillRef.current?.action === destination) { setComposeText(''); composeRequest.current = { key: '', id: '' }; }
    setSending(false);
  }, [composeText, composeCh, drill, dispatch, sending]);

  const onRowAction = useCallback(async (action: string, item: Json, rowKey: string, refresh?: boolean) => {
    setBusyRow(rowKey);
    try {
      const d = await runIBL(actionRequest(sourceMode, action, null, item));
      if (d?.error || d?.success === false) alert(String(d.error || d.message || '실패'));
      else {
        if (d?.message) { setNotice(String(d.message)); setTimeout(() => setNotice(null), 2500); }
        if (refresh) await refreshCurrent();
      }
    } catch (e) {
      alert('실행 실패: ' + (e instanceof Error ? e.message : String(e)));
    } finally {
      setBusyRow(null);
    }
  }, [refreshCurrent, sourceMode]);

  // 스트림 재생 — 행 데이터(url/playable/name/lat/lng)를 클라이언트 StreamPlayer 로 연다(서버 호출 없음)
  const onStream = useCallback((item: Json) => setStream(item), []);

  // 뷰-이벤트(map moveend/marker_click) → 액션 재조회. ★loading 안 켬: 지도를 언마운트하지 않아야
  // viewport 가 보존되고(마커만 in-place 갱신) 재조회 피드백 루프가 안 생긴다(MapPrim didFit 가드와 짝).
  const onViewEvent = useCallback<ViewEvent>((template, payload) => {
    // 뷰-이벤트 페이로드는 이후 액션 템플릿의 $변수로 남는다(2026-10-05) — engine 의 selection 이 남긴
    // $sel/$start/$end/$text/$sheet/$range/$resource 를 ai_dock·버튼·폼이 쓴다. 'keep' = 남기기만(재조회 없음).
    setEventVars((v) => ({ ...v, ...payload }));
    if (!template || template === 'keep') return;
    (async () => {
      try {
        const code = actionRequest(sourceMode, template, { ...allVars(), ...payload });
        const d = await runIBL(code);
        if (d && !d.error) { setData(d); setCatFilter(null); }  // 지도 재조회=새 결과 → 동적 필터 초기화
      } catch { /* 재조회 실패는 현재 화면 유지 */ }
    })();
  }, [sourceMode, allVars]);

  const fireButton = useCallback(async (b: AppButton) => {
    if (!b.action || commandFlight.current) return;
    const missing = requiredInputMessage(sourceMode, b.action, allVars());
    if (missing) { setError(missing); return; }
    setError(null);
    commandFlight.current = true; setCommandBusy(true);
    const version = requestVersion.current;
    try {
      // $key=모드 입력값 치환(팔로우 $npub·보드 만들기 $name/$tag 등) — 빈 입력 파라미터는 제거됨
      const d = await runIBL(actionRequest(sourceMode, b.action, allVars()));
      // stop_in_client — "소리는 이 표면이 내고 있으니 네가 멈춰라"(라디오 client 모드 규약).
      // 음악 파일은 늘 표면의 <audio> 가 문다: 곡이 수백 개면 재생 중인 것을 찾아 누를 수가
      // 없으므로 라디오 '■ 정지'와 같은 자리·같은 규약으로 멈춘다.
      if (d?.stop_in_client) {
        document.querySelectorAll('audio').forEach((a) => { if (!a.paused) a.pause(); });
        return;
      }
      if (d?.error || d?.success === false) { alert(String(d.error || d.message || '실패')); return; }
      if (b.render_result && version === requestVersion.current) { setData(d); setCatFilter(null); }
      else if (b.refresh) run();  // 실행 후 현재 모드 재조회(토글/재생성 결과 즉시 반영)
    } catch (e) {
      alert('실행 실패: ' + (e instanceof Error ? e.message : String(e)));
    } finally { commandFlight.current = false; setCommandBusy(false); }
  }, [run, sourceMode, allVars]);

  // 편집 캔버스가 서 있으면 입력줄·안내는 걷는다 — 화면은 글 쓰는 자리의 것. 다시 쓰려면 캔버스 ⚙ 에서 그 탭을 고른다(탭이 새로 선다).
  const canvasUp = !!useContext(InstrumentMenuContext)?.claimed;
  const inputs = canvasUp ? [] : (mode.inputs || []).filter(inp => inp.scope !== 'instrument');
  // master_detail card_list → 반응형 2분할(PC: 리스트 좌+상세 우 동시 / 폰: 리스트→선택→상세→뒤로)
  const isSplit = !(mode as { modes?: AppMode[] }).modes && hasMasterDetail(mode.view);
  // engine 뷰(편집 캔버스)가 있는 모드는 넓게 — 글 쓰는 자리가 화면의 대부분이어야 한다(선언에 레이아웃 키를 두지 않는다).
  const isCanvas = [...(mode.view || []), ...(drill?.view || []), ...(drill?.tabs || []).flatMap((x) => x.view || [])].some((v) => v.type === 'engine');

  // 동적 필터(filter.from_field): 결과 items 의 그 필드 distinct 값으로 칩 + 클라이언트 측 거르기(재조회 없음).
  // distinct 수집·거르기는 공용 렌더 코어(dynFilterCats/applyDynFilter) — 원격 표면과 단일 소스.
  // viewData=필터 적용된 데이터(map 마커·card_list 동시 거름). 정적 필터(items)는 별개 경로(재조회).
  const dynField = mode.filter?.from_field;
  const dynFrom = (mode.filter?.from as string) || 'items';
  const dynCats: string[] = data ? dynFilterCats(data, dynFrom, dynField) : [];
  const activeCat = dynField && catFilter && dynCats.includes(catFilter) ? catFilter : null;
  const viewData: Json | null = (activeCat && data)
    ? (applyDynFilter(data, dynFrom, dynField, activeCat) as Json)
    : data;
  const drillTabs = drill?.tabs;
  const activeCompose = drill
    ? (drillTabs ? drillTabs[Math.min(tabIdx, drillTabs.length - 1)]?.compose : drill.compose)
    : mode.compose;

  // 대화를 다시 열면 최신 메시지를 보여주고, 과거를 읽는 동안에는 스크롤을 빼앗지 않는다.
  useEffect(() => {
    const el = conversationScroll.current;
    if (projectStyle && activeCompose && el && followConversation.current) el.scrollTop = el.scrollHeight;
  }, [projectStyle, activeCompose, drill?.data]);

  const composeBarEl = (cmp?: AppCompose) => {
    if (!cmp || loading) return null;
    const chOpts = composeChannelOptions(cmp, drill?.data);
    const selKey = chOpts.find((o) => o.key === composeCh) ? composeCh : (chOpts[0]?.key || '');
    return (
      // 두 줄 — 발신 채널(어디로 보내나)이 윗줄, 입력+전송이 아랫줄. 셋을 한 줄에 두면 채널 칩이
      // 바의 40%를 먹어 정작 쓸 자리가 좁다(실측 635px 바에서 채널 263 · 입력 291).
      // 원격 런처(.composebar chanrow/sendrow)와 같은 배치 — 좁은 패널에선 거기서 아예 넘쳤다.
      <div className="instrument-compose sticky bottom-0 mt-2 px-1 py-2.5 bg-stone-50/95 backdrop-blur border-t border-stone-200 flex flex-col gap-1.5 shrink-0">
        {/* 어디로 보내는지는 항상 보인다 — 후보가 하나뿐이어도 칩으로 표시(고를 게 없을 뿐 숨길 이유는 없음) */}
        {chOpts.length >= 2 ? (
          <select value={selKey} onChange={(e) => setComposeCh(e.target.value)}
            title="발신 채널"
            className="self-start max-w-full px-2 py-2 rounded-full border border-stone-200 bg-white text-xs text-stone-700 focus:outline-none focus:border-stone-400">
            {chOpts.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
          </select>
        ) : chOpts.length === 1 ? (
          <span title={`발신 채널 · ${chOpts[0].label}`}
            className="self-start max-w-full px-2.5 py-1.5 rounded-full border border-stone-200 bg-white text-xs text-stone-500 truncate">
            {chOpts[0].label}
          </span>
        ) : null}
        <div className="flex gap-2">
          {projectStyle ? <textarea value={composeText} rows={3} aria-label="메시지"
            onChange={(e) => setComposeText(e.target.value)} placeholder={cmp.placeholder || '메시지 입력…'}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); if (!sending) composeSend(cmp); } }}
            className="flex-1 min-w-0 resize-none px-3.5 py-3 rounded-lg border border-stone-200 bg-white text-base text-stone-900 focus:outline-none focus:border-amber-600" /> :
          <input value={composeText} onChange={(e) => setComposeText(e.target.value)}
            placeholder={cmp.placeholder || '메시지 입력…'}
            onKeyDown={(e) => { if (e.key === 'Enter' && !sending && !e.nativeEvent.isComposing) composeSend(cmp); }}
            className="flex-1 min-w-0 px-3.5 py-2 rounded-full border border-stone-200 bg-white text-sm text-stone-900 placeholder:text-stone-400 focus:outline-none focus:border-stone-400" />}
          <button disabled={sending || !composeText.trim()} onClick={() => composeSend(cmp)}
            className="px-4 py-2 rounded-full bg-stone-800 text-white text-sm hover:bg-stone-700 disabled:opacity-40 shrink-0">
            {sending ? '…' : (cmp.button || '전송')}
          </button>
        </div>
      </div>
    );
  };

  const drillTabsEl = drillTabs && drillTabs.length > 0 ? (
    <div className="instrument-detail-tabs flex flex-wrap gap-1.5 mb-3 shrink-0">
      {drillTabs.map((t, i) => (
        <button key={i} onClick={() => { setTabIdx(i); setComposeText(''); setComposeCh(''); }}
          className={`whitespace-nowrap px-3.5 py-1.5 rounded-lg text-sm border transition ${
            i === tabIdx ? 'bg-stone-800 text-white border-stone-800' : 'bg-white text-stone-500 border-stone-200 hover:border-stone-400'}`}>
          {t.name}
        </button>
      ))}
    </div>
  ) : null;

  const drillViewEl = drill ? (
    <ViewRenderer
      view={drillTabs ? (drillTabs[Math.min(tabIdx, drillTabs.length - 1)]?.view || []) : (drill.view || [])}
      data={drill.data} onDrill={onDrill} onRowAction={onRowAction} onStream={onStream} busyRow={busyRow} dispatch={dispatch} onViewEvent={onViewEvent} vars={{ ...values, ...eventVars }} block={sourceMode} />
  ) : null;

  const inputHint = requiredInputMessage(sourceMode, sourceMode.action || '', { ...values, ...eventVars });
  const inputsEl = (inputs.length > 0 || (Object.keys(sharedValues).length > 0 && !!mode.action)) && (
        <div className="instrument-inputs flex gap-2 mb-2">
          {inputs.map((inp) =>
            inp.type === 'select' ? (
              <SelectInput key={inp.key} inp={inp} values={values} block={sourceMode}
                onChange={(v) => setValues((s) => ({ ...s, [inp.key]: v }))} />
            ) : inp.type === 'file' ? (
              <FileInput key={inp.key} inp={inp} value={values[inp.key] || ''}
                onChange={(v) => setValues((s) => ({ ...s, [inp.key]: v }))} />
            ) : (
              <div key={inp.key} className="flex flex-1 min-w-0 gap-2">
                <input value={values[inp.key] || ''} placeholder={inp.placeholder || ''}
                  onChange={(e) => setValues((s) => ({ ...s, [inp.key]: e.target.value }))}
                  onKeyDown={(e) => e.key === 'Enter' && run()}
                  className="flex-1 min-w-0 px-3 py-2 rounded-lg border border-stone-200 bg-white text-sm text-stone-900 placeholder:text-stone-400 focus:outline-none focus:border-stone-400" />
                {inp.browse && canBrowse(inp) && (
                  <button onClick={async () => {
                    const src = sourceMode.inputs?.find((input) => input.key === inp.key) || inp;
                    try { const path = await browsePath(sourceMode, src); if (path) setValues((s) => ({ ...s, [inp.key]: path })); }
                    catch { setError('파일 창을 열지 못했습니다 — 앱을 완전히 종료했다가 다시 시작하면 열립니다. 지금은 경로를 직접 적어 주세요.'); }
                  }} className="shrink-0 px-3 py-2 rounded-lg border border-stone-200 text-sm text-stone-700 hover:border-stone-400">찾아보기…</button>
                )}
              </div>
            )
          )}
          <button disabled={loading || commandBusy || !!inputHint} title={inputHint || undefined} onClick={() => run()}
            className="px-4 py-2 rounded-lg bg-stone-800 text-white text-sm hover:bg-stone-700">{mode.run_label || '조회'}</button>
        </div>
      );

  return (
    <div className={projectStyle ? `instrument-pane ${isSplit ? 'instrument-pane-split' : ''}` : canvasUp ? 'px-3 pt-2' : `${isSplit || isCanvas ? 'max-w-5xl' : 'max-w-2xl'} mx-auto p-5`}>
      {mode.note && !canvasUp && (
        <div className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 mb-3">
          {mode.note}
        </div>
      )}

      {(!projectStyle || !isSplit) && inputsEl}

      {inputs.filter((i) => i.chips?.length).map((inp) => (
        <div key={inp.key} className="flex flex-wrap gap-1.5 mb-3">
          {inp.chips!.map((c) => (
            <button key={c}
              onClick={() => { const v = { ...valuesRef.current, [inp.key]: c }; setValues(v); run(v); }}
              className="px-3 py-1 rounded-full border border-stone-200 bg-white text-xs text-stone-800 hover:border-stone-400">
              {c}
            </button>
          ))}
        </div>
      ))}

      {mode.filter?.items?.length && (
        <div className="flex flex-wrap gap-1.5 mb-3">
          {mode.filter.items.map((x) => {
            const pk = mode.filter!.key || 'filter';
            const on = String(values[pk]) === String(x.value);
            return (
              <button key={String(x.value)}
                onClick={() => { const v = { ...valuesRef.current, [pk]: String(x.value) }; setValues(v); run(v); }}
                className={`px-3 py-1 rounded-full text-xs border transition ${
                  on ? 'bg-stone-800 text-white border-stone-800' : 'bg-white text-stone-500 border-stone-200 hover:border-stone-400'}`}>
                {x.label}
              </button>
            );
          })}
        </div>
      )}

      {/* 동적 필터(from_field) 칩 — 결과 필드 distinct 값. 클라이언트 측 거르기(재조회 없음). */}
      {dynField && !loading && !drill && dynCats.length > 0 && (
        <div className="flex flex-wrap gap-1.5 mb-3">
          <button onClick={() => setCatFilter(null)}
            className={`px-3 py-1 rounded-full text-xs border transition ${
              !activeCat ? 'bg-stone-800 text-white border-stone-800' : 'bg-white text-stone-500 border-stone-200 hover:border-stone-400'}`}>전체</button>
          {dynCats.slice(0, 12).map((c) => (
            <button key={c} onClick={() => setCatFilter(c)}
              className={`px-3 py-1 rounded-full text-xs border transition ${
                activeCat === c ? 'bg-stone-800 text-white border-stone-800' : 'bg-white text-stone-500 border-stone-200 hover:border-stone-400'}`}>
              {c}
            </button>
          ))}
        </div>
      )}

      {(() => {
        // 맥 데스크탑 전용 렌더러 — phone_only 버튼은 여기서 실행 불가라 숨긴다.
        const visibleButtons = (mode.buttons || []).filter((b) => !b.phone_only);
        return visibleButtons.length > 0 && (
          <div className="flex flex-wrap gap-2 mb-3">
            {visibleButtons.map((b, i) => (
              <button key={i} disabled={loading || commandBusy || !!requiredInputMessage(sourceMode, b.action || '', { ...values, ...eventVars })}
                title={requiredInputMessage(sourceMode, b.action || '', { ...values, ...eventVars }) || undefined} onClick={() => fireButton(b)}
                className="whitespace-nowrap px-3 py-1.5 rounded-lg border border-stone-200 bg-white text-sm text-stone-800 hover:border-stone-400">
                {b.label}
              </button>
            ))}
          </div>
        );
      })()}

      {inputHint && <p role="status" className="text-sm text-amber-700 mb-3">{inputHint}</p>}
      {loading && <div className="flex justify-center py-8"><div className="w-6 h-6 border-2 border-stone-200 border-t-stone-600 rounded-full animate-spin" /></div>}
      {error && <p className="text-sm text-stone-400">오류: {error}</p>}
      {/* 행 액션 성공 메시지 — 뜨는 토스트(원격 렌더러 toast 와 동형). 인라인(계기 상단)으로 두면
          긴 게시판을 스크롤한 상태에서 화면 밖이라, 버튼이 죽은 듯 보여 연타를 부른다
          (2026-08-31 실측: "이미 등록된 창고입니다" 6연타). */}
      {notice && (
        <div className="fixed bottom-8 left-1/2 -translate-x-1/2 z-50 px-4 py-2 rounded-full bg-stone-800 text-white text-sm shadow-lg max-w-[80%] text-center">
          {notice}
        </div>
      )}

      {/* === master-detail 반응형: PC=2분할(리스트+상세 동시) / 폰=드릴(선택→상세→뒤로) === */}
      {isSplit && !loading && data && (
        <div className="instrument-split flex flex-col md:flex-row gap-3 md:h-[calc(100vh-210px)]">
          <div className={`instrument-master md:w-72 md:shrink-0 md:overflow-y-auto md:pr-1 ${drill ? 'hidden md:block' : 'block'}`}>
            {projectStyle && <><div className="mb-3 text-sm font-semibold text-stone-600">{mode.name}</div>{inputsEl}</>}
            <ViewRenderer view={mode.view || []} data={data} onDrill={onDrill} onRowAction={onRowAction} onStream={onStream} busyRow={busyRow} dispatch={dispatch} onViewEvent={onViewEvent} vars={{ ...values, ...eventVars }} block={sourceMode} />
          </div>
          <div className={`instrument-detail flex-1 min-w-0 md:border-l md:border-stone-200 md:pl-4 ${drill ? 'flex flex-col min-h-0' : 'hidden md:flex md:flex-col'}`}>
            {drill ? (
              <>
                <button onClick={() => { setDrill(null); setComposeText(''); setComposeCh(''); }}
                  className="md:hidden self-start text-xs text-stone-500 hover:text-stone-800 mb-2">‹ 목록</button>
                {projectStyle && <div className="instrument-detail-title">{String(drill.item.title || '')}</div>}
                {drillTabsEl}
                <div ref={conversationScroll} onScroll={(e) => { const el = e.currentTarget; followConversation.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80; }} className="instrument-detail-body flex-1 min-h-0 md:overflow-y-auto">{drillViewEl}</div>
                {composeBarEl(activeCompose)}
              </>
            ) : (
              <div className="flex-1 flex items-center justify-center min-h-[280px] text-sm text-stone-400">← 목록에서 대화를 선택하세요</div>
            )}
          </div>
        </div>
      )}

      {!isSplit && !loading && drill && (
        <>
          <button onClick={() => { setDrill(null); setComposeText(''); setComposeCh(''); }}
            className="text-xs text-stone-500 hover:text-stone-800 mb-2">‹ 결과 목록으로</button>
          {drillTabsEl}
          {drillViewEl}
        </>
      )}
      {!isSplit && !loading && !drill && viewData && mode.view && (
        <ViewRenderer view={mode.view} data={viewData} onDrill={onDrill} onRowAction={onRowAction} onStream={onStream} busyRow={busyRow} dispatch={dispatch} onViewEvent={onViewEvent} vars={{ ...values, ...eventVars }} block={sourceMode} />
      )}
      {!isSplit && (() => {
        const cmp = drill ? activeCompose : mode.compose;
        if (!cmp || loading || (!drill && !data)) return null;
        return <div className="-mx-5 px-5">{composeBarEl(cmp)}</div>;
      })()}

      {/* 스트림 재생 오버레이 — CCTV '▶ 보기' 등. 행 데이터(url/playable)를 StreamPlayer 로 재생 */}
      {stream && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4"
          onClick={() => setStream(null)}>
          <div className="w-full max-w-2xl" onClick={(e) => e.stopPropagation()}>
            <div className="flex justify-end mb-1">
              <button onClick={() => setStream(null)}
                className="px-3 py-1 rounded-lg bg-white/90 text-stone-800 text-sm hover:bg-white">닫기 ✕</button>
            </div>
            <StreamPlayer data={stream as unknown as StreamData} />
          </div>
        </div>
      )}
    </div>
  );
}

export function GenericInstrument({ instrument: rawInstrument, openNeighborId, onDeepLinkDone, presentation, primaryModeCount }: {
  presentation?: 'project';
  primaryModeCount?: number;
  instrument: AppInstrument;
  openNeighborId?: number | null;
  onDeepLinkDone?: () => void;
}) {
  const locale = useLocale();
  const instrument = useMemo(() => ui.instrument(rawInstrument) as AppInstrument, [rawInstrument, locale]);
  const modes: AppMode[] = instrument.modes || [instrument];
  const sharedInputs = useMemo(() => {
    const found = new Map<string, AppInput>();
    (rawInstrument.modes || [rawInstrument]).forEach(m => (m.inputs || []).forEach(inp => {
      if (inp.scope === 'instrument' && inp.type === 'select' && !found.has(inp.key)) found.set(inp.key, inp);
    }));
    return [...found.values()];
  }, [rawInstrument]);
  const [sharedValues, setSharedValues] = useState<Record<string, string>>(() => Object.fromEntries(sharedInputs.map(inp => [inp.key, inp.default || ''])));
  const [sharedBusy, setSharedBusy] = useState(false);
  useEffect(() => { setSharedValues(Object.fromEntries(sharedInputs.map(inp => [inp.key, inp.default || '']))); }, [rawInstrument.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const [modeIdx, setModeIdx] = useState(0);
  const mode = modes[Math.min(modeIdx, modes.length - 1)];
  // 최상단 고정 버튼(탭 무관·항상 보임) — 데스크탑선 phone_only 숨김.
  const topButtons = (instrument.top_buttons || []).filter((b) => !b.phone_only);
  const [topBusy, setTopBusy] = useState(false);
  const [topMsg, setTopMsg] = useState('');
  const fireTop = async (b: AppButton) => {
    if (!b.action || topBusy) return;
    if (b.confirm && !window.confirm(b.confirm)) return;
    setTopBusy(true); setTopMsg('');
    try {
      const r = await runIBL(actionRequest(rawInstrument, b.action, {}));
      setTopMsg(String((r && (r.message as string)) || '완료'));
    } catch (e) {
      setTopMsg('오류: ' + String(e));
    } finally {
      setTopBusy(false);
    }
  };

  // 편집 캔버스(문서 엔진)가 서면 탭 줄은 캔버스의 ⚙ 안으로 접힌다(InstrumentMenuContext). 여는 즉시 캔버스로 가는
  // 모드(입력 없는 auto_run + engine 뷰)는 캔버스가 서기 전에도 탭 줄 대신 ⚙ 하나만 둔다 — 뜨는 동안 화면이 출렁이지 않게.
  const [claims, setClaims] = useState(0);
  const [nonce, setNonce] = useState(0);      // 같은 탭을 다시 골라도 그 모드를 새로 세운다(새 빈 페이지·다시 열기)
  const [menuOpen, setMenuOpen] = useState(false);
  const claim = useCallback(() => { setClaims((c) => c + 1); return () => setClaims((c) => c - 1); }, []);
  const [preset, setPreset] = useState<ModePreset | undefined>(undefined);
  const [asking, setAsking] = useState<{ idx: number; values: Record<string, string>; error?: string; autoRun?: boolean } | null>(null);
  const leaveGuards = useRef(new Set<() => Promise<unknown>>());
  const transition = useRef(0);
  useEffect(() => () => { transition.current++; }, []);
  const registerLeave = useCallback((fn: () => Promise<unknown>) => { leaveGuards.current.add(fn); return () => { leaveGuards.current.delete(fn); }; }, []);
  const enter = useCallback(async (i: number, p?: ModePreset) => {
    const ticket = transition.current;
    for (const guard of [...leaveGuards.current]) await guard();
    if (ticket !== transition.current) return;
    setModeIdx(i); setPreset(p); setNonce((n) => n + 1); setMenuOpen(false); setAsking(null);
  }, []);
  // 접힌 메뉴에서 탭을 고르면 화면을 옮기지 않는다 — 입력이 필요한 모드는 작은 창에서 받고(경로 입력은 데스크탑이면
  // 파일 창으로 바로), 실행이 성공했을 때만 그 결과로 화면을 바꾼다. 취소·실패는 지금 글을 그대로 둔다.
  const rawModes = rawInstrument.modes;
  const go = useCallback((i: number) => {
    const ticket = ++transition.current;
    const src = (rawModes || [])[i];
    const ins = src?.inputs || [];
    if (!src || !ins.length) { void enter(i).catch(e => setTopMsg(String(e))); return; }
    const values: Record<string, string> = {};
    ins.forEach((inp) => { values[inp.key] = inp.default || ''; });
    const browse = ins.find((inp) => inp.browse);
    const others = ins.filter((inp) => inp !== browse && inp.required);
    if (!browse || others.length || !canBrowse(browse)) { setMenuOpen(false); setAsking({ idx: i, values }); return; }
    (async () => {
      let chosen: string | null;
      // 파일 창을 못 띄우면(창만 새로 고쳐져 메인 프로세스에 아직 길이 없을 때 등) 조용히 죽지 않고 작은 창으로 받는다.
      try { chosen = await browsePath(src, browse); } catch { if (ticket !== transition.current) return; setMenuOpen(false); setAsking({ idx: i, values }); return; }
      if (!chosen || ticket !== transition.current) return;
      const v = { ...values, [browse.key]: chosen };
      setAsking({ idx: i, values: v, autoRun: true });
    })();
  }, [rawModes, enter]);
  // 여는 즉시 캔버스로 가는 모드(입력 없는 auto_run + engine 뷰)는 앱의 첫 화면이지 메뉴 항목이 아니다 — 이름을 비워 메뉴에서 뺀다.
  const modeNames = useMemo(() => (instrument.modes || []).map((m) => (isLanding(m) ? '' : m.name || '')), [instrument]);
  const menu = useMemo<InstrumentMenu>(() => ({ modes: modeNames, idx: modeIdx, go, claim, claimed: claims > 0, registerLeave }), [modeNames, modeIdx, go, claim, claims, registerLeave]);
  const bare = !!instrument.modes && isLanding(mode);
  const folded = topButtons.length === 0 && (claims > 0 || bare);

  if (instrument.web_app && /^\/[a-z][a-z0-9/_-]*$/.test(instrument.web_app)) {
    return <iframe title={instrument.name} src={`${IMAGE_BASE}${instrument.web_app}`}
      className="h-full w-full border-0" />;
  }

  return (
    <InstrumentMenuContext.Provider value={menu}>
    <div className={presentation === 'project' ? 'instrument-project h-full w-full flex flex-col overflow-hidden' : 'h-full w-full overflow-auto bg-stone-50'}>
      {folded && claims === 0 && (
        <div className="flex flex-wrap items-center gap-1.5 px-3 pt-2">
          <button onClick={() => setMenuOpen((v) => !v)}
            className={`px-2.5 py-1.5 rounded-lg text-sm hover:bg-stone-100 ${menuOpen ? 'bg-stone-100 text-stone-800' : 'text-stone-600'}`}>⚙ 도구</button>
          {menuOpen && modeNames.map((name, i) => name && (
            <button key={i} onClick={() => go(i)}
              className="px-3 py-1.5 rounded-lg text-sm border bg-white text-stone-600 border-stone-200 hover:border-stone-400">{name}</button>
          ))}
        </div>
      )}
      {sharedInputs.length > 0 && <fieldset disabled={sharedBusy} className="max-w-5xl mx-auto px-5 pt-4 flex flex-wrap gap-3">
        {sharedInputs.map(inp => <label key={inp.key} className="text-sm text-stone-700 flex items-center gap-2">{inp.label || inp.key}
          <SelectInput inp={inp} values={sharedValues} block={rawInstrument.modes?.[0] || rawInstrument}
            onChange={value => setSharedValues(previous => ({ ...previous, [inp.key]: value }))} />
        </label>)}
      </fieldset>}
      {!folded && (instrument.modes || topButtons.length > 0) && (
        <div className={presentation === 'project' ? 'instrument-navigation flex items-center gap-2 shrink-0' : 'flex flex-wrap items-center gap-1.5 max-w-5xl mx-auto px-5 pt-4'}>
          {(instrument.modes || []).slice(0, primaryModeCount).map((m, i) => (
            <button key={i} disabled={sharedInputs.length > 0 && sharedBusy} onClick={() => (rawModes?.[i]?.inputs || []).some((inp) => inp.browse && inp.browse_kind === 'folder') ? go(i) : setModeIdx(i)}
              className={`whitespace-nowrap px-3.5 py-1.5 rounded-lg text-sm border transition ${
                i === modeIdx ? 'bg-stone-800 text-white border-stone-800' : 'bg-white text-stone-500 border-stone-200 hover:border-stone-400'}`}>
              {m.name}
            </button>
          ))}
          {primaryModeCount !== undefined && modes.length > primaryModeCount && <details className="instrument-more relative ml-auto">
            <summary className="cursor-pointer px-3 py-1.5 rounded-lg text-sm text-stone-600 hover:bg-stone-200">
              {modeIdx >= primaryModeCount ? mode.name : '도구'} ▾
            </summary>
            <div className="absolute right-0 top-full mt-2 z-30 w-52 p-1.5 rounded-xl border border-stone-200 bg-white shadow-lg">
              {modes.slice(primaryModeCount).map((m, i) => <button key={i}
                onClick={(e) => { setModeIdx(i + primaryModeCount); e.currentTarget.closest('details')?.removeAttribute('open'); }}
                className="block w-full text-left px-3 py-2 rounded-lg text-sm text-stone-700 hover:bg-stone-100">{m.name}</button>)}
            </div>
          </details>}
          {topButtons.map((b, i) => (
            <button key={'t' + i} onClick={() => fireTop(b)} disabled={topBusy}
              className={`${i === 0 ? 'ml-auto' : ''} px-3.5 py-1.5 rounded-lg text-sm font-semibold border border-emerald-600 bg-emerald-600 text-white hover:bg-emerald-700 disabled:opacity-50 transition`}>
              {b.label}
            </button>
          ))}
        </div>
      )}
      {topMsg && <div className="max-w-2xl mx-auto px-5 pt-2 text-sm text-emerald-700">{topMsg}</div>}
      {asking && rawModes?.[asking.idx] && (
        <ModeDialog mode={modes[asking.idx]} sourceMode={rawModes[asking.idx]} key={transition.current} initial={asking.values} error={asking.error} autoRun={asking.autoRun}
          onCancel={() => { transition.current++; setAsking(null); }} onDone={(values, data) => enter(asking.idx, { values, data })} />
      )}
      <ModePane sharedValues={sharedValues} onBusy={setSharedBusy} projectStyle={presentation === 'project'} key={nonce} preset={preset} mode={mode} sourceMode={(rawInstrument.modes || [rawInstrument])[Math.min(modeIdx, modes.length - 1)]} openNeighborId={openNeighborId} onDeepLinkDone={onDeepLinkDone} />
    </div>
    </InstrumentMenuContext.Provider>
  );
}
