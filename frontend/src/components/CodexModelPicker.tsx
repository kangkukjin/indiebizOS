import { useEffect, useState } from 'react';
import { api } from '../lib/api';

interface CodexModel {
  slug: string;
  display_name: string;
  reasoning_efforts: string[];
}

// 계열 별칭 — `astra` 처럼 버전 없는 이름. 백엔드가 호출 때마다 그 계열의 최신 모델로 푼다.
interface CodexFamily extends CodexModel {
  alias: string;
}

interface Choice {
  value: string;        // 설정에 저장되는 이름 (별칭 또는 슬러그)
  names: string[];      // 입력란의 값과 대조할 이름들
  label: string;
  efforts: string[];
}

/** 모델 이름을 복제하지 않고 설치된 Codex의 공개 카탈로그를 사용한다. */
export function CodexModelPicker({ provider, value, onChange }: {
  provider: string;
  value: string;
  onChange: (model: string) => void;
}) {
  const [models, setModels] = useState<CodexModel[]>([]);
  const [families, setFamilies] = useState<CodexFamily[]>([]);
  useEffect(() => {
    if (provider !== 'codex') return;
    let active = true;
    api.request<{ items: CodexModel[]; families?: CodexFamily[] }>('/codex/models')
      .then(({ items, families: latest }) => {
        if (active) { setModels(items); setFamilies(latest || []); }
      })
      .catch(() => { if (active) { setModels([]); setFamilies([]); } });
    return () => { active = false; };
  }, [provider]);

  if (provider !== 'codex') return null;
  if (!models.length) return (
    <p className="text-xs text-gray-500 mt-2">Codex 모델 목록이 없습니다. 위 입력란에 모델명을 직접 입력할 수 있습니다.</p>
  );
  const latestChoices: Choice[] = families.map((family) => ({
    value: family.alias, names: [family.alias],
    label: `${family.alias} — 지금 ${family.display_name}`, efforts: family.reasoning_efforts,
  }));
  const pinnedChoices: Choice[] = models.map((model) => ({
    value: model.slug, names: [model.slug, model.display_name],
    label: model.display_name, efforts: model.reasoning_efforts,
  }));
  const [slug, effort = ''] = value.split(':');
  const selected = [...latestChoices, ...pinnedChoices].find((choice) => choice.names
    .some((name) => name.toLowerCase() === slug.trim().toLowerCase()));
  const fieldClass = 'min-w-0 flex-1 px-2 py-2 bg-white border border-gray-300 rounded-lg text-sm text-gray-900';
  const option = (choice: Choice) => <option key={choice.value} value={choice.value}>{choice.label}</option>;
  return (
    <div className="flex gap-2 mt-2">
      <select aria-label="Codex 모델 선택" value={selected?.value || ''}
        className={fieldClass} onChange={(event) => {
          const next = [...latestChoices, ...pinnedChoices].find((choice) => choice.value === event.target.value);
          if (next) onChange(next.value + (next.efforts.includes(effort) ? `:${effort}` : ''));
        }}>
        <option value="" disabled>{value ? '직접 입력한 모델' : 'Codex 모델 선택'}</option>
        {latestChoices.length > 0 && <optgroup label="항상 최신 (새 모델이 나오면 따라감)">{latestChoices.map(option)}</optgroup>}
        <optgroup label="버전 고정">{pinnedChoices.map(option)}</optgroup>
      </select>
      {selected && <select aria-label="Codex 추론 강도" value={effort}
        className={fieldClass} onChange={(event) => onChange(selected.value + (event.target.value ? `:${event.target.value}` : ''))}>
        <option value="">추론 강도: Codex 설정 따름</option>
        {effort && !selected.efforts.includes(effort) && <option value={effort} disabled>{effort} (지원 목록에 없음)</option>}
        {selected.efforts.map((level) => <option key={level} value={level}>{level}</option>)}
      </select>}
    </div>
  );
}
