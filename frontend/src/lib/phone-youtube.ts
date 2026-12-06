import { iblExecuteApp } from './instrument';

/**
 * 고른 폰에서 유튜브음악을 검색·재생·정지한다.
 * 폰은 IndieBiz OS 몸이므로 [limbs:guestpc]{op:"ibl"} 로 그 몸의 [limbs:youtube] 를 부른다
 * (폰의 search/play/stop 은 폰의 yt-dlp·MediaPlayer 로 폰에서 직접 실행 — youtube_relay.md '폰 단독 재생').
 * 저장(download)은 넣지 않는다.
 */
export interface PhoneVideo { video_id: string; title: string; channel?: string; duration?: string; thumb?: string }
export interface PhonePlayback { success: boolean; title?: string; channel?: string; message?: string; playback_id?: string;
  observation?: { status?: string; actual?: { playing?: boolean; title?: string | null } } }
export type PhoneYoutubeOp = 'search' | 'play' | 'stop';
type RecordValue = Record<string, unknown>;
const record = (value: unknown): RecordValue => value && typeof value === 'object' && !Array.isArray(value) ? value as RecordValue : {};

export function phoneYoutubeCode(target: string, op: PhoneYoutubeOp, args: RecordValue = {}): string {
  if (!target.trim()) throw new Error('재생할 폰을 선택해 주세요.');
  const inner = '#!ibl edition=2\nreturn [limbs:youtube]' + JSON.stringify({ op, ...args });
  return '#!ibl edition=2\nreturn [limbs:guestpc]' + JSON.stringify({ op: 'ibl', limb: target, code: inner });
}

/** 폰 몸의 응답에서 업무 값을 꺼낸다. 다른 폰의 응답이나 실패는 예외로 알린다. */
export function phoneYoutubeValue(target: string, value: unknown): RecordValue {
  const envelope = record(value);
  if (envelope.limb !== target) throw new Error('요청과 다른 폰의 응답입니다.');
  const result = record(envelope.result);
  if (result.success === false) throw new Error(String(result.error || result.message || '폰에서 실행하지 못했습니다.'));
  const body = record(result.value);
  if (body.success === false) throw new Error(String(body.error || body.message || '폰에서 실행하지 못했습니다.'));
  if (!Object.keys(body).length) throw new Error('폰의 응답을 확인할 수 없습니다.');
  return body;
}

async function run(target: string, op: PhoneYoutubeOp, args: RecordValue = {}): Promise<RecordValue> {
  return phoneYoutubeValue(target, await iblExecuteApp(phoneYoutubeCode(target, op, args)));
}

export async function searchOnPhone(target: string, query: string): Promise<PhoneVideo[]> {
  const body = await run(target, 'search', { query, limit: 15 });
  return Array.isArray(body.items) ? body.items as PhoneVideo[] : [];
}

export async function playOnPhone(target: string, videoId: string): Promise<PhonePlayback> {
  return await run(target, 'play', { query: `https://www.youtube.com/watch?v=${videoId}`, limit: 1, if_playing: 'replace' }) as unknown as PhonePlayback;
}

export async function stopOnPhone(target: string): Promise<PhonePlayback> {
  return await run(target, 'stop') as unknown as PhonePlayback;
}
