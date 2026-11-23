import { useEffect, useRef, useState } from 'react';
import { runIBL } from '../generic/manifest';
import { researchCall } from './api';

export type Source = {
  evidence_id: string; version_ref: string; extraction_revision: number; locator: string; quote: string;
};
type Pin = { question_id: string; revision: number; revision_digest: string };
export type SavedRevision = Pin & {
  project_ref: string; thread_ref: string;
  change?: { links: { from: string | Pin; to: string | Pin }[] };
};
type Entry = { label: string; text: string; sources: string[] };
type View = { entries: Entry[]; sources: Source[]; origin: string; missing: Pin[] };

const button = 'rounded border px-3 py-1 text-sm';
const pinKey = (p: Pin) => JSON.stringify([p.question_id, p.revision, p.revision_digest]);

async function loadView(row: SavedRevision, loaded: SavedRevision[], active: () => boolean) {
  const local = (q: SavedRevision) => q.project_ref === row.project_ref && q.thread_ref === row.thread_ref;
  const known = new Map(loaded.filter(local).map(q => [pinKey(q), q]));
  const selected = new Map([[pinKey(row), row]]);
  const wanted = new Map<string, Set<string>>();
  for (const link of row.change?.links || []) {
    for (const pin of [link.from, link.to]) {
      if (typeof pin === 'string') continue;
      const key = pinKey(pin);
      const saved = known.get(key);
      if (saved) selected.set(key, saved);
      else {
        const group = wanted.get(pin.question_id) || new Set<string>();
        group.add(key);
        wanted.set(pin.question_id, group);
      }
    }
  }
  for (const [id, keys] of wanted) {
    let cursor = '0';
    while (active() && keys.size) {
      const page = await researchCall(row.project_ref, 'thread_messages', {
        thread_ref: row.thread_ref, questions_only: true, question_history: true, question_id: id, cursor, limit: 10,
      });
      for (const q of page.items as SavedRevision[]) {
        const key = pinKey(q);
        if (local(q) && keys.delete(key)) selected.set(key, q);
      }
      if (!page.next_cursor) break;
      const next = String(page.next_cursor);
      if (!(Number(next) > Number(cursor))) throw new Error('질문 이력을 이어 읽을 수 없습니다.');
      cursor = next;
    }
  }
  if (!active()) return;
  const { project_ref, thread_ref, question_id, revision, revision_digest } = row;
  const selection = { selected: { project_ref, thread_ref, question_id, revision, revision_digest },
    history: [...selected.values()] };
  const result = await runIBL({ code: '[self:script]{op:"run",id:"연구판단보기",args:{selection:$selection}}',
    edition: 2, inputs: { selection }, declared_inputs: ['selection'] });
  if (result.error || !Array.isArray(result.entries)) throw new Error(String(result.error || '판단 변화를 읽지 못했습니다.'));
  return result as View;
}

export function JudgmentView({ row, history, readSource }: {
  row: SavedRevision; history: SavedRevision[]; readSource: (source: Source) => void;
}) {
  const [view, setView] = useState<View>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const generation = useRef(0);
  useEffect(() => () => { generation.current++; }, []);
  const open = async () => {
    const id = ++generation.current;
    const active = () => id === generation.current;
    setBusy(true); setError('');
    try {
      const result = await loadView(row, history, active);
      if (active()) setView(result);
    } catch (e) { if (active()) setError(String(e)); }
    finally { if (active()) setBusy(false); }
  };
  return <div className="my-2 break-words">
    <button type="button" className={button} disabled={busy} aria-expanded={!!view}
      onClick={() => view ? setView(undefined) : void open()}>{view ? '판단 변화 닫기' : '판단 변화 보기'}</button>
    {busy && <p role="status">저장 판본을 읽는 중…</p>}
    {error && <p role="alert">{error}</p>}
    {view && <section aria-label="저장된 판단 변화"><p>저장 판본 {row.revision} · 기록자 {view.origin === 'agent' ? 'AI' : '사용자'}</p>
      <dl>{view.entries.map((entry, i) => <div key={i} className="my-2"><dt className="font-medium">{entry.label}</dt>
        <dd className="whitespace-pre-wrap">{entry.text}
          {entry.sources.map((key, j) => {
            const ref = view.sources.find(r => r.evidence_id === key);
            return ref && <button key={j} className={button} onClick={() => readSource(ref)}>인용 · {ref.locator}</button>;
          })}</dd></div>)}</dl>
      {view.missing.map((pin, i) => <p key={i}>이전 판본 확인 필요 · {pin.question_id} · 판본 {pin.revision} · {pin.revision_digest}</p>)}
    </section>}
  </div>;
}
