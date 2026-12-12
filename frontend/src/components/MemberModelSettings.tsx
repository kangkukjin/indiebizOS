import { UiSystemText } from '../i18n/ui';
import type { ModelGearState } from '../lib/api-system-ai';

export function MemberModelSettings({ gear }: { gear: ModelGearState }) {
  return <section className="rounded-xl border border-stone-200 bg-white p-5">
    <div className="flex flex-wrap items-center gap-2">
      <h2 className="font-semibold">회원앱 작업 모델</h2>
      <span className="rounded-full bg-stone-100 px-2 py-1 text-xs text-stone-600">
        <UiSystemText value={gear.current_gear} />
      </span>
    </div>
    <p className="mt-2 text-sm text-stone-500">중앙 PC의 모델과 기어를 따릅니다. 설정을 바꾸면 다음 회원 요청부터 적용됩니다.</p>
    <dl className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {Object.entries(gear.axes).map(([axis, info]) => (
        <div key={axis} className="min-w-0 rounded-lg bg-stone-50 px-3 py-2">
          <dt className="text-xs text-stone-500">
            <UiSystemText value={gear.axis_info?.[axis]?.label ?? axis} /> · <UiSystemText value={info.tier} />
          </dt>
          <dd className="mt-1 break-all text-sm font-medium" translate="no">{info.provider} / {info.model}</dd>
        </div>
      ))}
    </dl>
    {gear.consciousness_enabled === false && <p className="mt-3 text-xs text-stone-500">중앙 PC에서 최초 숙고를 껐습니다.</p>}
  </section>;
}
