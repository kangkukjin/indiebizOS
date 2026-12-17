/** Registered PCs: screen sharing and the shared AI execution infrastructure. */
import { useCallback, useEffect, useState } from 'react';
import { Usb, Loader2, Check, Trash2, ChevronDown, ChevronRight, Copy, FolderOpen, RefreshCw, ArrowUpCircle } from 'lucide-react';
import { api } from '../../lib/api';
import { startExtension } from '../media/CallButtons';
import { PlaybackPicker } from '../media/PlaybackPicker';
import { NetworkHardwareRegistration } from './NetworkHardwareRegistration';

/** 장치가 신고한 미디어 세션 능력 — 버튼은 키마다 따로 연다(카메라만 되는 장치도 있다). */
type MediaCapability = { camera?: boolean; microphone?: boolean; speaker?: boolean; playback?: boolean; video_receive?: boolean };
type Registration = {
  state: 'active' | 'removal_pending' | 'removed';
  kind?: 'pc' | 'phone' | 'tv' | 'router';          // phone = IndieBiz OS 를 설치하며 등록한 폰(헬퍼 없음, 봉투=IBL) — 2026-10-13
  adapter?: string;
  paused?: boolean;
  capabilities?: { os?: string; hostname?: string; desktop_stream?: number; media_session?: MediaCapability; service_scope?: string };
};
type Helper = { state: string; rolled_back?: boolean };
type PhoneUpdate = { state: string; current_version?: number; latest_version?: number; current_version_name?: string; latest_version_name?: string; message?: string };
type DriverComponent = { id: string; location: string; drivers: string[]; generation?: string; installed?: string; approval?: string; binding?: Record<string, unknown>; update?: PhoneUpdate & Helper & { phase?: string; latest?: string; sha256?: string; target_sha256?: string; verification?: string } };
type Drivers = { items: { id: string; file: string; surfaces: string[] }[]; components: DriverComponent[]; conflicts: string[] };
// channels = 같은 PC 에 딸린 통로(Windows 관리 서비스). 손발 한 줄은 하드웨어 하나다.
type PC = { drivers?: Drivers; phone_update?: PhoneUpdate; alias: string; device_id: string; connected: boolean | null; revoked?: boolean; registration: Registration; helper?: Helper; channels?: PC[]; attach_candidate?: { device_id: string; alias: string } };
type USB = { folder: string; ready: boolean };
type PCList = { items: PC[]; usb: USB };

export function LimbSwitch() {
  const [desktopOpening, setDesktopOpening] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [pcs, setPCs] = useState<PC[]>([]);
  const [usb, setUSB] = useState<USB | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [mediaOpening, setMediaOpening] = useState<string | null>(null);
  const [playbackFor, setPlaybackFor] = useState<string | null>(null);

  // 확장 장치 미디어: 세션을 만들고 그 세션의 통화 창을 연다(엔진은 창이 소유). 등록·통화 초대와 같은 버튼이 아니다.
  const openMedia = async (pc: PC, purpose: 'camera' | 'microphone' | 'speaker' | 'playback') => {
    setMediaOpening(`${pc.device_id}:${purpose}`); setErr(null);
    try { await startExtension(purpose, pc.device_id); }
    catch (e) { setErr(e instanceof Error ? e.message : `${pc.alias} 미디어 세션을 열지 못했습니다.`); }
    finally { setMediaOpening(null); }
  };

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api.request<PCList>('/remote-pcs');
      const withUnit = (pc: PC): PC => {
        const unit = pc.drivers?.components.find((c) => c.location === 'device' && c.binding);
        const own = unit?.update ? { ...pc, ...(pc.registration.kind === 'phone'
          ? { phone_update: unit.update } : { helper: unit.update }) } : pc;
        return own.channels ? { ...own, channels: own.channels.map(withUnit) } : own;
      };
      setPCs(data.items.map(withUnit));
      setUSB(data.usb);
      setErr(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : '등록 기기 목록을 불러오지 못했습니다.');
    } finally { setLoading(false); }
  }, []);

  useEffect(() => {
    if (!open) return;
    void load();
    const timer = window.setInterval(() => { void load(); }, 15000);
    return () => window.clearInterval(timer);
  }, [open, load]);

  const prepare = async () => {
    setBusy('usb'); setErr(null);
    try { setUSB(await api.request<USB>('/remote-pcs/usb', { method: 'POST' })); }
    catch (e) { setErr(e instanceof Error ? e.message : 'USB 폴더 준비 실패'); }
    finally { setBusy(null); }
  };
  const openDesktop = async (pc: PC) => {
    if (!window.electron?.openRemoteDesktop) {
      window.open(`${window.location.pathname}#/remote-screen/${encodeURIComponent(pc.device_id)}`, '_blank', 'noopener');
      return;
    }
    setDesktopOpening(pc.device_id); setErr(null);
    try {
      await window.electron.openRemoteDesktop(pc.device_id, 'auto');
    } catch (error) {
      setErr(error instanceof Error ? error.message : `${pc.alias} 화면 공유를 열지 못했습니다.`);
    } finally { setDesktopOpening(null); }
  };
  const remove = async (pc: PC) => {
    setBusy(pc.device_id); setErr(null);
    try {
      await api.request('/remote-pcs/state', { method: 'POST', body: JSON.stringify({ target: pc.device_id, remove: true }) });
      await load();
    } catch (e) { setErr(e instanceof Error ? e.message : '등록 해제 실패'); }
    finally { setBusy(null); }
  };
  // 한 PC 의 사용자 세션 헬퍼와 관리 서비스는 설치본이 따로다 — 교체는 새 판이 있는 통로마다 접수한다.
  const units = (pc: PC) => [pc, ...(pc.channels || [])];
  const updateHelper = async (pc: PC) => {
    setBusy(pc.device_id); setErr(null);
    try {
      if (pc.registration.kind === 'phone') {
        await api.request('/remote-pcs/phone-update', { method: 'POST', body: JSON.stringify({ target: pc.device_id, expected: pc.drivers?.components.find((c) => c.binding)?.binding }) });
      } else {
        for (const unit of units(pc).filter((u) => u.helper?.state === 'available' && u.connected)) {
          await api.request('/remote-pcs/helper-update', { method: 'POST', body: JSON.stringify({ target: unit.device_id, expected: unit.drivers?.components.find((c) => c.binding)?.binding }) });
        }
      }
      await load();
    } catch (e) { setErr(e instanceof Error ? e.message : '기기 업데이트 요청 실패'); }
    finally { setBusy(null); }
  };
  const attach = async (pc: PC, primary: string | null) => {
    setBusy(pc.device_id); setErr(null);
    try {
      await api.request('/remote-pcs/attach', { method: 'POST', body: JSON.stringify({ target: pc.device_id, primary }) });
      await load();
    } catch (e) { setErr(e instanceof Error ? e.message : '기기 묶음 변경 실패'); }
    finally { setBusy(null); }
  };
  const revokeUSB = async () => {
    setBusy('usb'); setErr(null);
    try { setUSB(await api.request<USB>('/remote-pcs/usb/revoke', { method: 'POST' })); }
    catch (e) { setErr(e instanceof Error ? e.message : 'USB 등록 키 폐기 실패'); }
    finally { setBusy(null); }
  };
  const active = pcs.filter((pc) => !pc.revoked && pc.registration.state !== 'removed');
  const isNetwork = (pc: PC) => pc.registration.adapter === 'network-api';
  const isPhone = (pc: PC) => pc.registration.kind === 'phone';
  const status = (pc: PC) => pc.registration.state === 'removal_pending'
    ? (isPhone(pc) ? '해제 요청됨 · 폰이 연결되면 자격 삭제' : '해제 요청됨 · PC가 연결되면 헬퍼 제거')
    : pc.registration.paused ? '작업 중지됨' : isNetwork(pc) ? (pc.connected === null ? '응답 미확인' : pc.connected ? '최근 응답 확인' : '최근 응답 없음') : pc.connected ? '연결됨' : '오프라인';
  const phoneNote = (pc: PC) => {
    const u = pc.phone_update;
    if (!u) return '';
    const labels: Record<string, string> = {bootstrap: '업데이트 지원 APK 최초 설치 필요', unpublished: '중앙 APK 미발행', current: '앱 최신', ahead: '중앙 배포본보다 새 버전 설치됨', different_build: '같은 버전의 다른 APK 설치됨', available: '새 앱 있음', updating: 'APK 전송 중', staged: '설치 준비 중', installing: '설치·재접속 확인 중', awaiting_permission: '폰에서 앱 설치 권한 허용 필요', awaiting_confirmation: '폰에서 Android 설치 확인 필요', failed: '업데이트 실패', incompatible: 'APK 호환 확인 필요'};
    const installed = u.current_version_name || u.current_version;
    const published = u.latest_version_name || u.latest_version;
    return ` · ${labels[u.state] || u.state}${installed ? ` · 설치 ${installed}` : ''}${published ? ` · 중앙 배포 ${published}` : ''}${u.message ? ` · ${u.message}` : ''}`;
  };
  const updatePhase: Record<string, string> = { queued: '전달 대기', replacing: '교체 중', awaiting_reconnect: '재접속 확인 대기' };
  // 헬퍼 판 표시는 하드웨어 단위 — 통로 가운데 손이 가장 필요한 상태를 보인다.
  const helps =(pc: PC, state: string) => units(pc).some((u) => u.helper?.state === state);
  const helperNote = (pc: PC) => pc.registration.state !== 'active' ? ''
    : helps(pc, 'updating') ? ' · 헬퍼 교체 중'
    : helps(pc, 'available') ? (units(pc).some((u) => u.helper?.state === 'available' && u.helper.rolled_back) ? ' · 지난 교체가 되돌려짐' : ' · 새 헬퍼 있음')
    : helps(pc, 'manual') ? ' · 새 헬퍼 있음(이 PC는 직접 교체)'
    : helps(pc, 'current') ? ' · 헬퍼 최신' : '';
  const isService = (pc: PC) => pc.registration.capabilities?.service_scope === 'machine';
  const service = (pc: PC) => pc.channels?.find(isService);
  const serviceNote = (pc: PC) => isService(pc) ? ' · 관리 서비스 (화면 없음)'
    : !service(pc) ? ''
    : service(pc)?.registration.state !== 'active' ? ' · 관리 서비스 해제 중'
    : service(pc)?.connected ? ' · 관리 서비스 연결됨' : ' · 관리 서비스 오프라인';

  return (
    <div className="rounded-lg border border-stone-200 bg-white/60 text-[12px]">
      <button onClick={() => setOpen(!open)} className="flex w-full items-center gap-2 px-3 py-2 text-stone-600 hover:text-stone-800">
        {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        <Usb size={14} /><span className="font-medium">손발</span>
        {active.length > 0 && <span className="ml-auto text-[11px] text-stone-400">{active.length}대 등록됨</span>}
      </button>
      {open && <div className="border-t border-stone-100 px-3 py-3">
        <p className="mb-2 text-[11px] leading-relaxed text-stone-500">
          아래 폴더를 통째로 USB에 복사하고, 대상 PC에서 맞는 헬퍼를 실행하세요. PC 이름은 그곳에서 정합니다.
          같은 USB로 여러 PC를 등록할 수 있고, 등록 후에는 USB를 빼도 됩니다.
        </p>
        <div className="rounded border border-stone-200 bg-stone-50 px-2.5 py-2 text-stone-600">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">USB에 복사할 공용 헬퍼 폴더</span>
            <button onClick={prepare} disabled={busy !== null} className="ml-auto rounded bg-stone-800 px-2 py-1 text-[11px] text-white disabled:opacity-50">
              {busy === 'usb' ? '준비 중…' : usb?.ready ? '폴더 갱신' : '폴더 준비'}
            </button>
          </div>
          {usb && <div className="mt-2 flex flex-wrap items-center gap-2">
            <code className="min-w-0 flex-1 select-text break-all text-[11px]">{usb.folder}</code>
            <button title="경로 복사" onClick={async () => {
              try { await navigator.clipboard.writeText(usb.folder); setCopied(true); }
              catch { setErr('경로를 복사하지 못했습니다. 표시된 경로를 직접 복사하세요.'); }
            }} className="rounded border border-stone-200 p-1.5">{copied ? <Check size={13} /> : <Copy size={13} />}</button>
            {usb.ready && window.electron?.openPCManagerWindow && <button title="폴더 열기" onClick={async () => {
              try { await window.electron?.openPCManagerWindow(usb.folder); }
              catch { setErr('폴더를 열지 못했습니다. 표시된 경로를 확인하세요.'); }
            }} className="rounded border border-stone-200 p-1.5"><FolderOpen size={13} /></button>}
          </div>}
          <p className="mt-2 text-[11px] text-stone-500">Windows · Mac Intel · Mac Apple Silicon · Linux 실행파일과 연결 설정이 함께 들어 있습니다.</p>
          {usb && !usb.ready && <p className="mt-1 text-[11px] text-amber-700">폴더 준비를 누른 뒤 USB에 복사하세요.</p>}
        </div>
        <NetworkHardwareRegistration onSaved={load} />
        <div className="mt-3 flex items-center gap-2 font-medium text-stone-700">
          등록된 원격 기기
          <button title="목록 새로고침" onClick={() => void load()} disabled={loading} className="ml-auto p-1">
            {loading ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />}
          </button>
        </div>
        {!active.length && <p className="py-2 text-[11px] text-stone-400">아직 등록된 기기가 없습니다. PC·폰 또는 네트워크 기기를 등록하세요.</p>}
        <ul className="mt-1 space-y-1">
          {active.map((pc) => { const media = pc.registration.capabilities?.media_session; const mediaOk = pc.registration.state === 'active' && pc.connected && !pc.registration.paused; return <li key={pc.device_id} className="rounded border border-stone-100 bg-white px-2 py-2">
          <div className="flex items-center gap-2">
            <span className={`h-2 w-2 shrink-0 rounded-full ${pc.connected && pc.registration.state === 'active' ? 'bg-emerald-500' : 'bg-stone-300'}`} />
            <div className="min-w-0 flex-1">
              <div className="break-all font-medium text-stone-700">{pc.alias}</div>
              <div className="text-[10px] text-stone-400">{status(pc)}{isNetwork(pc) ? (pc.registration.kind === 'router' ? ' · 공유기' : ' · TV') : isPhone(pc) ? ' · 폰 (IndieBiz OS)' : ''}{pc.registration.capabilities?.os ? ` · ${pc.registration.capabilities.os}` : ''}{serviceNote(pc)}{isPhone(pc) ? phoneNote(pc) : helperNote(pc)}</div>
            </div>
            {pc.attach_candidate && pc.registration.state === 'active' &&
              <button onClick={() => void attach(pc, pc.attach_candidate!.device_id)} disabled={busy !== null}
                title="같은 PC의 관리 서비스입니다. 합치면 손발 하나로 보이고, 관리자 권한 작업은 그 PC 이름으로 보내면 이 통로가 맡습니다."
                className="flex items-center gap-1 rounded border border-stone-200 px-2 py-1 text-[11px] text-stone-700 disabled:opacity-50">
                {busy === pc.device_id ? <Loader2 size={12} className="animate-spin" /> : null}{`${pc.attach_candidate.alias}에 합치기`}
              </button>}
            {isPhone(pc) && pc.registration.state === 'active' && ['available', 'failed'].includes(pc.phone_update?.state || '') &&
              <button onClick={() => void updateHelper(pc)} disabled={busy !== null || !pc.connected || pc.registration.paused}
                title="중앙의 APK를 폰으로 전송하여 설치합니다. Android가 확인을 요구하면 폰에 표시됩니다."
                className="flex items-center gap-1 rounded border border-stone-200 px-2 py-1 text-[11px] text-stone-600 disabled:opacity-50">
                {busy === pc.device_id ? <Loader2 size={12} className="animate-spin" /> : <ArrowUpCircle size={12} />}앱 업데이트
              </button>}
            {pc.registration.state === 'active' && !isPhone(pc) && units(pc).some((u) => u.helper?.state === 'available' || u.helper?.state === 'updating') &&
              <button onClick={() => void updateHelper(pc)} disabled={busy !== null || !units(pc).some((u) => u.helper?.state === 'available' && u.connected)}
                title="중앙의 최신 헬퍼로 교체합니다. 다시 연결되지 않으면 이전 헬퍼로 되돌립니다."
                className="flex items-center gap-1 rounded border border-stone-200 px-2 py-1 text-[11px] text-stone-600 hover:text-emerald-700 disabled:opacity-50">
                {busy === pc.device_id || units(pc).some((u) => u.helper?.state === 'updating') ? <Loader2 size={12} className="animate-spin" /> : <ArrowUpCircle size={12} />}헬퍼 교체
              </button>}
            {!isService(pc) && (isPhone(pc) || ['darwin', 'windows', 'linux'].includes(pc.registration.capabilities?.os || '')) && <button onClick={() => void openDesktop(pc)} disabled={pc.registration.state !== 'active' || desktopOpening !== null} className="rounded border border-stone-200 px-2 py-1 text-[11px] text-stone-700 disabled:opacity-50">{desktopOpening === pc.device_id ? '연결 중…' : '화면 공유'}</button>}
            {isNetwork(pc) && <button disabled={busy !== null} onClick={async () => {
              setBusy(pc.device_id); setErr(null);
              try { await api.request('/remote-pcs/state', { method: 'POST', body: JSON.stringify({ target: pc.device_id, paused: !pc.registration.paused }) }); await load(); }
              catch (e) { setErr(e instanceof Error ? e.message : '제어 상태 변경 실패'); }
              finally { setBusy(null); }
            }} className="rounded border border-stone-200 px-2 py-1 text-[11px] text-stone-600 disabled:opacity-50">{pc.registration.paused ? '제어 허용' : '제어 중지'}</button>}
            <button onClick={() => void remove(pc)} disabled={busy !== null || pc.registration.state !== 'active'}
              title={isNetwork(pc) ? "등록 해제 — 저장된 연결 설정을 지웁니다" : isPhone(pc) ? "등록 해제 — 폰은 설치만 된 상태로 돌아갑니다" : "등록 해제 및 원격 헬퍼 제거"} className="flex items-center gap-1 rounded border border-stone-200 px-2 py-1 text-[11px] text-stone-500 hover:text-red-600 disabled:opacity-50">
              {busy === pc.device_id ? <Loader2 size={12} className="animate-spin" /> : <Trash2 size={12} />}해제
            </button>
          </div>
          {pc.drivers && <details className="mt-1.5 pl-4 text-[11px] text-stone-500">
            <summary className="cursor-pointer">드라이버 구성과 업데이트</summary>
            {(pc.channels || []).filter(isService).map((channel) => <div key={channel.device_id} className="mt-1 flex flex-wrap items-center gap-2">
              <span>관리 서비스 통로 · 로그인 없이 관리자 권한 작업을 맡습니다</span>
              <button onClick={() => void attach(channel, null)} disabled={busy !== null}
                title="묶음을 풀어 관리 서비스를 별도 손발로 되돌립니다. 설치는 그대로 둡니다."
                className="rounded border border-stone-200 px-1.5 py-0.5 text-stone-500 disabled:opacity-50">분리</button>
            </div>)}
            {units(pc).flatMap((u) => u.drivers?.components || []).map((c) => <div key={c.id} className="mt-1 break-all">
              {c.id} · {c.location === 'hub' ? '허브 실행' : '대상 기기 설치'} · {c.update?.phase ? (updatePhase[c.update.phase] || c.update.phase) : c.update?.state || '미확인'}
              {c.installed && <span title={c.installed}> · 판본 {c.installed.slice(0, 12)}</span>}
              {c.generation && <span title={c.generation}> · 설치 세대 {c.generation.slice(0, 8)}</span>}
              {(c.update?.target_sha256 || c.update?.latest || c.update?.sha256) && <div>
                배포 판본: {(c.update.target_sha256 || c.update.latest || c.update.sha256)?.slice(0, 12)}
              </div>}
              {c.update?.verification === 'version_reported' && <div>기기 판본 확인됨 · 실제 동작 확인은 별도</div>}
              <div>공유 드라이버: {c.drivers.join(', ')}</div>
              {c.approval && <div>승인 조건: {c.approval}</div>}
            </div>)}
            {pc.drivers.conflicts.length > 0 && <div role="alert">드라이버 등록 충돌: {pc.drivers.conflicts.join(', ')}</div>}
          </details>}
          {media && (media.camera || media.microphone || media.speaker || media.playback) && <div className="mt-1.5 flex flex-wrap items-center gap-1 pl-4">
            {media.camera && <button onClick={() => void openMedia(pc, 'camera')} disabled={!mediaOk || mediaOpening !== null}
              title="이 장치의 카메라 영상을 여기서 봅니다" className="rounded border border-stone-200 px-2 py-1 text-[11px] text-stone-700 disabled:opacity-50">
              {mediaOpening === `${pc.device_id}:camera` ? '여는 중…' : '카메라 보기'}</button>}
            {media.microphone && <button onClick={() => void openMedia(pc, 'microphone')} disabled={!mediaOk || mediaOpening !== null}
              title="이 장치의 마이크 소리를 여기서 듣습니다" className="rounded border border-stone-200 px-2 py-1 text-[11px] text-stone-700 disabled:opacity-50">
              {mediaOpening === `${pc.device_id}:microphone` ? '여는 중…' : '소리 듣기'}</button>}
            {media.speaker && <button onClick={() => void openMedia(pc, 'speaker')} disabled={!mediaOk || mediaOpening !== null}
              title="이 PC 의 재생음을 이 장치의 스피커로 보냅니다" className="rounded border border-stone-200 px-2 py-1 text-[11px] text-stone-700 disabled:opacity-50">
              {mediaOpening === `${pc.device_id}:speaker` ? '여는 중…' : '소리 보내기'}</button>}
            {media.video_receive && <button disabled={!mediaOk || mediaOpening !== null} onClick={() => void openMedia(pc, 'playback')}
              className="rounded border border-stone-200 px-2 py-1 text-[11px] text-stone-700 disabled:opacity-50">영상 보내기</button>}
            {media.playback && <button onClick={() => setPlaybackFor(playbackFor === pc.device_id ? null : pc.device_id)} disabled={!mediaOk}
              title="파일이나 주소를 넘겨 이 장치의 플레이어로 재생합니다" className="rounded border border-stone-200 px-2 py-1 text-[11px] text-stone-700 disabled:opacity-50">이 장치에서 재생</button>}
          </div>}
          {playbackFor === pc.device_id && <PlaybackPicker deviceId={pc.device_id} deviceName={pc.alias} onClose={() => setPlaybackFor(null)} onError={setErr} />}
          </li>; })}
        </ul>
        <p className="mt-3 text-[11px] leading-relaxed text-stone-500">해제하면 헬퍼와 자동 시작 설정이 제거되며 작업 파일은 남습니다. 폰은 자격만 지워져 설치만 된 상태로 돌아갑니다. 네트워크 기기는 연결 등록만 지워집니다. 공유기의 기존 기록과 인증 정보는 유지됩니다.</p>
        <details className="mt-2 text-[11px] text-stone-400">
          <summary className="cursor-pointer">USB를 분실했을 때</summary>
          <p className="my-1">USB 등록 키를 폐기하면 그 USB로 새 PC를 등록할 수 없습니다. 이미 등록된 PC는 계속 연결됩니다. 새 USB는 폴더를 다시 준비해 복사하세요.</p>
          <button onClick={() => void revokeUSB()} disabled={busy !== null || !usb} className="rounded border border-stone-200 px-2 py-1 text-stone-500 disabled:opacity-50">USB 등록 키 폐기</button>
        </details>
        {err && <div role="alert" className="mt-2 rounded bg-red-50 px-2 py-1 text-[11px] text-red-600">{err}</div>}
      </div>}
    </div>
  );
}
