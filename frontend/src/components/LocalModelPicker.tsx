import { useEffect, useState } from 'react';
import { api } from '../lib/api';

interface LocalModel {
  id: string;
  label: string;
  running: boolean;
  auto_start: boolean;
  input_modalities: string[];
  note: string;
}

/** 이 컴퓨터에 등록된 로컬 모델(data/local_models.json) 중에서 고른다. */
export function LocalModelPicker({ value, onChange }: { value: string; onChange: (model: string) => void }) {
  const [models, setModels] = useState<LocalModel[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    api.request<{ items: LocalModel[] }>('/local-models')
      .then(({ items }) => { if (active) setModels(items); })
      .catch((e) => { if (active) setError(e instanceof Error ? e.message : String(e)); });
    return () => { active = false; };
  }, []);

  if (error) return <p role="alert" className="text-sm text-red-700">로컬 모델 목록을 불러오지 못했습니다: {error}</p>;
  if (!models) return <p className="text-sm text-gray-500">로컬 모델을 찾는 중…</p>;
  if (!models.length) return <p className="text-sm text-gray-500">등록된 로컬 모델이 없습니다.</p>;
  const selected = models.find((model) => model.id === value);
  return <>
    <select aria-label="로컬 모델 선택" value={selected ? value : ''} onChange={(e) => onChange(e.target.value)}
      className="w-full px-3 py-2 bg-white border border-gray-300 rounded-lg focus:border-[#D97706] focus:outline-none text-gray-900">
      <option value="" disabled>{value ? `등록되지 않은 모델: ${value}` : '로컬 모델을 고르세요'}</option>
      {models.map((model) => <option key={model.id} value={model.id}>
        {model.label}{model.input_modalities.includes('image') ? ' (이미지 입력 가능)' : ''}</option>)}
    </select>
    {selected && <p className="text-xs text-gray-500 mt-1">{selected.running ? '켜져 있습니다.'
      : selected.auto_start ? '꺼져 있습니다. 대화를 보내면 자동으로 켜집니다.' : '꺼져 있습니다. 서버를 먼저 켜 주세요.'} {selected.note}</p>}
  </>;
}
