/**
 * SettingsVoiceTab - 음성대화에 쓰는 실시간 음성모델 설정
 *
 * 원격런처·데스크톱 대화창의 '음성대화 시작'과 폰의 호출어 대화가 모두 이 설정을 따른다.
 * 공급자(OpenAI GPT-Live·Google Gemini Live)·모델·목소리를 고르고, 키는 `.env` 에 저장된다(값은 내려오지 않음).
 */
import { BACKEND_ORIGIN } from '../../../lib/backend-origin';

import { useCallback, useEffect, useState } from 'react';
import { Save, CheckCircle, AlertCircle, Loader2, RefreshCw, Eye, EyeOff } from 'lucide-react';
import { useRetryingLoad } from '../../../lib/use-retrying-load';

const API = BACKEND_ORIGIN;

interface ProviderInfo { id: string; label: string; default_voice: string; key_env: string; has_key: boolean }
interface VoiceSettings { provider: string; model: string; voice: string; providers: ProviderInfo[] }
interface Options { models: string[]; voices: { id: string; label: string }[]; error: string }

const field = 'w-full px-3 py-2 bg-white border border-gray-300 rounded-lg focus:border-[#D97706] focus:outline-none text-gray-900 placeholder:text-gray-500';

export function SettingsVoiceTab({ show }: { show: boolean }) {
  const [saved, setSaved] = useState<VoiceSettings | null>(null);
  const [provider, setProvider] = useState('openai');
  const [model, setModel] = useState('');
  const [voice, setVoice] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [reveal, setReveal] = useState(false);
  const [options, setOptions] = useState<Options | null>(null);
  const [loadingOptions, setLoadingOptions] = useState(false);
  const [saving, setSaving] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null);

  const load = useCallback(async () => {
    const res = await fetch(`${API}/voice-settings`);
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data: VoiceSettings = await res.json();
    setSaved(data); setProvider(data.provider); setModel(data.model); setVoice(data.voice);
  }, []);
  const { retry } = useRetryingLoad(load, { enabled: show });

  const loadOptions = useCallback(async (which: string) => {
    setLoadingOptions(true); setOptions(null);
    try {
      const res = await fetch(`${API}/voice-settings/options?provider=${encodeURIComponent(which)}`);
      setOptions(res.ok ? await res.json() : { models: [], voices: [], error: 'HTTP ' + res.status });
    } catch (e) {
      setOptions({ models: [], voices: [], error: e instanceof Error ? e.message : '목록을 불러오지 못했습니다.' });
    } finally {
      setLoadingOptions(false);
    }
  }, []);
  useEffect(() => { if (show && saved) void loadOptions(provider); }, [show, saved, provider, loadOptions]);

  const info = saved?.providers.find(p => p.id === provider);
  const changeProvider = (next: string) => {
    setProvider(next); setResult(null); setApiKey('');
    // 다른 공급자의 모델·목소리 이름은 의미가 없다 — 저장된 공급자로 돌아오면 저장값을 되살린다.
    setModel(next === saved?.provider ? saved.model : '');
    setVoice(next === saved?.provider ? saved.voice : '');
  };

  const save = async () => {
    setSaving(true); setResult(null);
    try {
      const res = await fetch(`${API}/voice-settings`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ provider, model, voice, api_key: apiKey }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'HTTP ' + res.status);
      setSaved(data); setApiKey('');
      setResult({ ok: true, message: '저장했습니다. 다음에 여는 음성대화부터 적용됩니다.' });
      if (apiKey) void loadOptions(provider);
    } catch (e) {
      setResult({ ok: false, message: e instanceof Error ? e.message : '저장하지 못했습니다.' });
    } finally {
      setSaving(false);
    }
  };

  if (!saved) {
    return <div className="flex items-center gap-2 text-sm text-gray-600">
      <Loader2 size={16} className="animate-spin" /> 음성 설정을 불러오는 중…
      <button onClick={retry} className="ml-2 text-[#B45309] hover:underline">다시 시도</button>
    </div>;
  }

  const voiceIds = new Set(options?.voices.map(v => v.id));
  return <section className="space-y-4">
    <div>
      <h2 className="text-base font-bold text-gray-900 mb-1">음성 대화 모델</h2>
      <p className="text-sm text-gray-700">
        대화창의 ‘음성대화 시작’과 폰의 호출어 대화에서 사람과 직접 이야기하는 실시간 음성모델입니다.
        실제 조회·실행은 이 음성모델이 그 대화의 에이전트에게 맡깁니다.
      </p>
    </div>
    <div className="bg-gray-50 rounded-lg p-5 space-y-4">
      <div>
        <label className="block text-sm font-semibold text-gray-900 mb-1">음성모델 공급자</label>
        <select value={provider} onChange={e => changeProvider(e.target.value)} className={field}>
          {saved.providers.map(p => <option key={p.id} value={p.id}>{p.label}</option>)}
        </select>
      </div>

      <div>
        <div className="flex items-center justify-between mb-1">
          <label className="block text-sm font-semibold text-gray-900">모델</label>
          <button onClick={() => loadOptions(provider)} disabled={loadingOptions}
            className="flex items-center gap-1 text-xs text-gray-600 hover:text-gray-900 disabled:opacity-50">
            <RefreshCw size={12} className={loadingOptions ? 'animate-spin' : ''} /> 목록 새로고침
          </button>
        </div>
        <select value={model} onChange={e => setModel(e.target.value)} className={field}>
          <option value="">자동 — 계정에서 쓸 수 있는 가장 새 모델</option>
          {model && !options?.models.includes(model) && <option value={model}>{model}</option>}
          {options?.models.map(m => <option key={m} value={m}>{m}</option>)}
        </select>
        {loadingOptions && <p className="text-xs text-gray-500 mt-1">공급자에게 모델 목록을 묻는 중…</p>}
        {options?.error && <p className="text-xs text-red-700 mt-1">{options.error}</p>}
      </div>

      <div>
        <label className="block text-sm font-semibold text-gray-900 mb-1">목소리</label>
        {provider === 'gemini' && options?.voices.length ? (
          <select value={voice} onChange={e => setVoice(e.target.value)} className={field}>
            <option value="">기본 ({info?.default_voice})</option>
            {voice && !voiceIds.has(voice) && <option value={voice}>{voice}</option>}
            {options.voices.map(v => <option key={v.id} value={v.id}>{v.label}</option>)}
          </select>
        ) : (
          <input value={voice} onChange={e => setVoice(e.target.value)} className={field}
            placeholder={`비워 두면 기본 목소리 (${info?.default_voice})`} />
        )}
        {provider === 'gemini' && <p className="text-xs text-gray-500 mt-1">
          ko-kr-로 시작하는 목소리는 한국어 전용입니다. 모델이 받지 않는 목소리면 연결할 때 그 이유가 표시됩니다.
        </p>}
      </div>

      <div>
        <label className="block text-sm font-semibold text-gray-900 mb-1">
          API 키 <span className="font-normal text-gray-600">({info?.key_env})</span>
        </label>
        <div className="flex gap-2">
          <input type={reveal ? 'text' : 'password'} value={apiKey} onChange={e => setApiKey(e.target.value)}
            className={'min-w-0 flex-1 ' + field}
            placeholder={info?.has_key ? '등록된 키 사용 중 — 새 키를 입력하면 교체됩니다' : 'API 키를 입력하세요'} />
          <button aria-label={reveal ? 'API 키 숨기기' : 'API 키 보기'} onClick={() => setReveal(!reveal)}
            className="px-3 py-2 bg-gray-200 rounded-lg hover:bg-gray-300 text-gray-700">
            {reveal ? <EyeOff size={18} /> : <Eye size={18} />}
          </button>
        </div>
        <p className="text-xs text-gray-500 mt-1">같은 키를 쓰는 다른 기능(모델 설정·API 키 탭)과 공유됩니다.</p>
      </div>
    </div>

    <div className="flex items-center gap-3">
      <button onClick={save} disabled={saving}
        className="flex items-center gap-2 px-4 py-2 bg-[#D97706] text-white rounded-lg hover:bg-[#B45309] disabled:opacity-50">
        {saving ? <Loader2 size={16} className="animate-spin" /> : <Save size={16} />} 음성 설정 저장
      </button>
      {result && <span className={'flex items-center gap-1 text-sm ' + (result.ok ? 'text-green-700' : 'text-red-700')}>
        {result.ok ? <CheckCircle size={16} /> : <AlertCircle size={16} />} {result.message}
      </span>}
    </div>
  </section>;
}
