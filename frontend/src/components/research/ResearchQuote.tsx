import { useEffect, useState } from 'react';
import { runIBL } from '../generic/manifest';
import type { Source } from './JudgmentView';

export function ResearchQuote({ project, thread, source, close }: {
  project: string; thread: string; source: Source; close: () => void;
}) {
  const [passage, setPassage] = useState('');
  const [excluded, setExcluded] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    const read = async () => {
      let cursor = '0';
      let paragraph = -1;
      let tail = '';
      while (active) {
        const inputs = { project_ref: project, thread_ref: thread, version_ref: source.version_ref,
          extraction_revision: source.extraction_revision, locator: source.locator, cursor };
        const params = Object.keys(inputs).map(k => k + ':$' + k).join(',');
        const page = await runIBL({ code: '[self:notebook]{op:"read",max_chars:3000,' + params + '}',
          edition: 2, inputs, declared_inputs: Object.keys(inputs) });
        if (!active) return;
        if (page.error || page.version_ref !== source.version_ref || page.extraction_revision !== source.extraction_revision
            || Number(page.offset) !== Number(cursor) || !Array.isArray(page.locator_spans)) {
          throw new Error(String(page.error || '지정한 추출 판본의 위치를 회수하지 못했습니다.'));
        }
        const chars = Array.from(String(page.text));
        for (const span of page.locator_spans as {paragraph: number; start: number; end: number}[]) {
          if (span.paragraph !== paragraph) tail = '';
          paragraph = span.paragraph;
          const part = tail + chars.slice(span.start, span.end).join('');
          const match = part.indexOf(source.quote);
          if (match >= 0) {
            setPassage(part.slice(Math.max(0, match - 180), match + source.quote.length + 180));
            setExcluded(Boolean(page.excluded));
            return;
          }
          tail = part.slice(-Math.max(source.quote.length, 180));
        }
        if (!page.next_cursor || !(Number(page.next_cursor) > Number(cursor))) {
          throw new Error('해당 판본의 지정한 문단에서 인용을 찾지 못했습니다.');
        }
        cursor = String(page.next_cursor);
      }
    };
    void read().catch(e => { if (active) setError(String(e)); });
    return () => { active = false; };
  }, [project, thread, source]);
  const at = passage.indexOf(source.quote);
  return <section aria-label="보존 원문" className="my-3 rounded border p-3 break-words" aria-live="polite">
    <h3>보존 원문 · {source.locator} · 추출 판본 {source.extraction_revision}</h3>
    {excluded && <p>검색에서 제외된 자료</p>}
    {error ? <p role="alert">{error}</p> : passage ? <p className="whitespace-pre-wrap">
      {passage.slice(0, at)}<mark>{source.quote}</mark>{passage.slice(at + source.quote.length)}</p> : <p>인용 위치를 읽는 중…</p>}
    <button autoFocus onClick={close}>원문 닫기</button>
  </section>;
}
