import { useEffect, useRef, useState } from 'react';
import { Music, Play, Search, Square } from 'lucide-react';
import { playOnPhone, searchOnPhone, stopOnPhone, type PhoneVideo } from '../lib/phone-youtube';

const button = 'px-3 py-2 rounded-lg border border-stone-200 bg-white text-sm hover:bg-stone-50 disabled:opacity-40 disabled:cursor-not-allowed';

/** 폰 컨트롤에서 고른 폰으로 유튜브음악 검색·재생·정지. 저장 기능은 없다. */
export function PhoneYtMusic({ target, targetName, disabled, onBusy }: {
  target: string; targetName?: string; disabled: boolean; onBusy: (busy: boolean) => void;
}) {
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<PhoneVideo[]>([]);
  const [nowPlaying, setNowPlaying] = useState('');
  const [busy, setBusy] = useState<'' | 'search' | 'play' | 'stop'>('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const mounted = useRef(true), flight = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  const run = async (kind: 'search' | 'play' | 'stop', job: () => Promise<void>) => {
    if (!target || disabled || flight.current) return;
    flight.current = true; setBusy(kind); onBusy(true); setError(''); setNotice('');
    try { await job(); }
    catch (e) {
      if (!mounted.current) return;
      setError(e instanceof Error ? e.message : String(e));
      // 재생·정지는 응답을 못 받아도 폰에서 일어났을 수 있다. 자동 재전송하지 않는다.
      if (kind !== 'search') setNotice('폰의 실제 재생 상태를 확인한 뒤 다시 시도해 주세요.');
    } finally {
      flight.current = false;
      if (mounted.current) { setBusy(''); onBusy(false); }
    }
  };

  const search = () => {
    const q = query.trim();
    if (!q) return;
    void run('search', async () => {
      const items = await searchOnPhone(target, q);
      if (!mounted.current) return;
      setResults(items);
      if (!items.length) setNotice('검색 결과가 없습니다.');
    });
  };
  const play = (v: PhoneVideo) => void run('play', async () => {
    const r = await playOnPhone(target, v.video_id);
    if (!mounted.current) return;
    const confirmed = r.observation?.status === 'confirmed' && r.observation.actual?.playing === true;
    setNowPlaying(r.title || v.title);
    setNotice(confirmed ? `${targetName || '폰'}에서 재생 중입니다.` : `${targetName || '폰'}에 재생을 요청했습니다. 재생 확인은 되지 않았습니다.`);
  });
  const stop = () => void run('stop', async () => {
    const r = await stopOnPhone(target);
    if (!mounted.current) return;
    const confirmed = r.observation?.status === 'confirmed' && r.observation.actual?.playing === false;
    setNowPlaying('');
    setNotice(confirmed ? `${targetName || '폰'}의 재생을 멈췄습니다.` : (r.message || '정지를 요청했습니다.'));
  });

  const blocked = disabled || !!busy || !target;
  return <section className="rounded-2xl border border-stone-200 bg-white p-5 space-y-4" aria-busy={!!busy}>
    <div className="flex justify-between items-center gap-2">
      <h2 className="font-medium text-stone-900 flex items-center gap-2"><Music size={20} />유튜브음악</h2>
      <button className={`${button} flex items-center gap-1`} disabled={blocked} onClick={stop}><Square size={14} />정지</button>
    </div>
    {!target && <p className="text-sm text-stone-500">먼저 재생할 폰을 선택하세요.</p>}
    {nowPlaying && <p className="text-sm text-emerald-800 truncate">♪ {nowPlaying}</p>}
    <form className="flex gap-2" onSubmit={e => { e.preventDefault(); search(); }}>
      <input value={query} onChange={e => setQuery(e.target.value)} placeholder="곡·가수 검색" disabled={!target || disabled}
        className="min-w-0 flex-1 rounded-lg border border-stone-200 p-2 text-sm bg-white" />
      <button type="submit" className={`${button} flex items-center gap-1`} disabled={blocked || !query.trim()}><Search size={14} />검색</button>
    </form>
    {results.length > 0 && <ul className="divide-y divide-stone-100 max-h-96 overflow-auto">
      {results.map(v => <li key={v.video_id} className="flex items-center gap-3 py-2">
        {v.thumb && <img src={v.thumb} alt="" className="w-16 h-9 rounded object-cover shrink-0" loading="lazy" />}
        <div className="min-w-0 flex-1">
          <p className="text-sm text-stone-900 truncate">{v.title}</p>
          <p className="text-xs text-stone-500 truncate">{v.channel}{v.duration ? ` · ${v.duration}` : ''}</p>
        </div>
        <button className={`${button} flex items-center gap-1 shrink-0`} disabled={blocked} onClick={() => play(v)} aria-label={`${v.title} 재생`}><Play size={14} />재생</button>
      </li>)}
    </ul>}
    <div aria-live="polite" className="text-sm">
      {busy ? <p className="text-stone-600">{targetName || '폰'}에서 {busy === 'search' ? '검색' : busy === 'play' ? '재생 준비' : '정지'} 중… (검색·재생은 10~20초 걸릴 수 있습니다)</p>
        : error ? <p role="alert" className="text-red-700">{error}</p> : null}
      {!busy && notice && <p className="text-emerald-800">{notice}</p>}
    </div>
    <p className="text-xs text-stone-500">검색과 재생은 선택한 폰이 직접 처리하고, 소리는 그 폰에서 납니다.</p>
  </section>;
}
