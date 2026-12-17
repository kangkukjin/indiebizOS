"""호스트 상태와 포식 기억 도구."""
import json


def execute(tool_input: dict, context) -> str:
    """도구 실행 (ToolContext 기반 신규 시그니처)."""
    tool_name = context.tool_name
    try:
        # open_file_explorer([limbs:explorer])는 2026-08-15 은퇴 — [limbs:open_window]{app:"files"} 로 흡수.
        # op 보유 도구 — forage/host
        # (_OP_DISPATCHERS 는 함수 정의 뒤, 파일 하단)
        if tool_name in _OP_DISPATCHERS:
            op = (tool_input.get("op") or _OP_DEFAULTS.get(tool_name, "")).strip()
            fn = _OP_DISPATCHERS[tool_name].get(op)
            if fn is None:
                return _unknown_op(tool_name, op)
            # 상대 경로의 기준 = 호출한 프로젝트(system_essentials 의 _project_path 배관과 같은 규약).
            return fn({**tool_input, "_project_path": getattr(context, "project_path", None)})

        return json.dumps({"success": False, "error": f"알 수 없는 도구: {tool_name}"}, ensure_ascii=False)

    except Exception as e:
        return json.dumps({"success": False, "error": str(e)}, ensure_ascii=False)


def _unknown_op(tool_name: str, op: str) -> str:
    """옛 if/elif 체인의 도구별 '알 수 없는 op' 응답 문구 그대로."""
    if tool_name == "forage_op":
        return json.dumps({"success": False, "error": f"알 수 없는 op: {op}"}, ensure_ascii=False)
    return json.dumps({"success": False,
                       "error": f"알 수 없는 op '{op}'. 사용 가능: {list(_OP_DISPATCHERS[tool_name])}"},
                      ensure_ascii=False)


# ── [self:forage] 포식 기억 — 냄새지도 (backend/forage_memory 위임) ──────────
def _detect_body() -> str:
    try:
        import runtime_utils
        return (runtime_utils.detect_body().get("profile") or "pc")
    except Exception:
        return "pc"


def _forage_recall(tool_input: dict) -> str:
    """[self:forage]{op:recall} — 냄새지도 회상.

    기본 = 전 공간(body 미지정 → None) — 주입 경로(cognitive_recall 의
    recall_xml(body=None))와 같은 축이다. 하드웨어 감지는 게이트지 회상 파티션이
    아니다(FORAGER_MULTIBODY_DESIGN §1 두 축 분리). 한 몸의 부피가 limit 을
    독점하는 회귀는 forage_memory 의 몸별 공정 인터리브가 막는다.
    body 명시 지정은 여전히 그 몸으로 좁힌다."""
    import forage_memory as FM
    body = tool_input.get("body") or None
    query = tool_input.get("query") or tool_input.get("q")
    locus = tool_input.get("locus") or tool_input.get("path") or tool_input.get("folder_path") or None
    try:
        limit = int(tool_input.get("limit") or 20)
    except (TypeError, ValueError):
        limit = 20
    res = FM.recall(body=body, query=query, limit=limit, locus=locus,
                    evidence_check=tool_input.get("evidence_check") or "metadata")
    res["xml"] = FM.recall_xml(result=res)
    return json.dumps(res, ensure_ascii=False)


def _forage_flag(raw, default=False):
    """쓰기 옵션: 문자열 false를 파이썬 truthiness로 켜지 않는다."""
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and raw.strip().lower() in ("true", "false"):
        return raw.strip().lower() == "true"
    raise ValueError("포식 쓰기 옵션은 true 또는 false여야 합니다.")


def _forage_note(tool_input: dict) -> str:
    """[self:forage]{op:note} — 장소에 붙는 단언을 기록한다."""
    import forage_memory as FM
    prior = tool_input.get("prior_class")
    conf = tool_input.get("confidence")
    prov = tool_input.get("provenance")
    if isinstance(prov, str):
        try:
            prov = json.loads(prov)
        except (ValueError, TypeError):
            prov = {"observed": [prov]}
    locus = tool_input.get("locus") or tool_input.get("folder_path")
    kind = tool_input.get("kind")
    claim = tool_input.get("claim") or tool_input.get("note")
    if not locus or not kind or not claim:
        return json.dumps({"success": False,
                           "error": "map note 는 locus + kind + claim 필요"}, ensure_ascii=False)
    r = FM.note_map(body=tool_input.get("body") or _detect_body(),
                    locus=locus, kind=kind, claim=claim,
                    prior_class=prior or "structural",
                    confidence=conf if conf is not None else 0.7,
                    provenance=prov,
                    prune_reason=tool_input.get("prune_reason"),
                    generalizes=_forage_flag(tool_input.get("generalizes")),
                    surface_flag=_forage_flag(tool_input.get("surface_flag")),
                    territory=_forage_flag(tool_input.get("territory")))  # 조사 루트 앵커(2026-09-03)
    return json.dumps(r, ensure_ascii=False)


def _forage_sync(tool_input: dict) -> str:
    """[self:forage]{op:sync, locus} — 문서(정본)의 `## 단언` 절을 색인(forage_map)에 맞춘다. 판·편집기에서 문서를 고친 뒤."""
    import forage_doc
    locus = tool_input.get("locus") or tool_input.get("path") or tool_input.get("folder_path")
    if not locus:
        return json.dumps({"success": False, "error": "sync 는 locus(폴더 경로) 필요"}, ensure_ascii=False)
    return json.dumps(forage_doc.sync_for_locus(str(locus), tool_input.get("body") or None), ensure_ascii=False)


def _forage_reconcile(tool_input: dict) -> str:
    """[self:forage]{op:reconcile, locus?, body?, apply?} — 실제 트리와 기억 트리 대조(이사/삭제/보류)."""
    import forage_doc
    apply = tool_input.get("apply")
    return json.dumps(forage_doc.reconcile(tool_input.get("body") or None, tool_input.get("locus") or tool_input.get("path") or None,
                                           apply=_forage_flag(apply, default=True)), ensure_ascii=False)


def _forage_forget(tool_input: dict) -> str:
    """[self:forage]{op:forget} — 항목 폐기."""
    import forage_memory as FM
    entry_id = tool_input.get("id")
    if entry_id is None:
        return json.dumps({"success": False, "error": "forget 은 id 필요"}, ensure_ascii=False)
    try:
        return json.dumps(FM.forget(entry_id=int(entry_id)), ensure_ascii=False)
    except (TypeError, ValueError):
        return json.dumps({"success": False, "error": "id 는 정수"}, ensure_ascii=False)


# ── [sense:host] 호스트 자기수용감각 (이 기계 자신의 운영 상태) ───────────
def _host_frontmost_app() -> str:
    """현재 전면(frontmost) 앱 이름 — 권한 프롬프트 없는 best-effort (lsappinfo)."""
    try:
        import subprocess
        out = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=3)
        asn = (out.stdout or "").strip()
        if asn:
            info = subprocess.run(["lsappinfo", "info", "-only", "name", asn],
                                  capture_output=True, text=True, timeout=3)
            # 형식: "LSDisplayName"="Safari"
            line = (info.stdout or "").strip()
            if '"' in line:
                return line.rsplit('=', 1)[-1].strip().strip('"')
    except Exception:
        pass
    return ""


def _host_body_name() -> str:
    """이 몸(하드웨어) 이름 — runtime_utils.detect_body() best-effort."""
    try:
        import runtime_utils
        b = runtime_utils.detect_body()
        if isinstance(b, dict):
            return b.get("name") or b.get("model") or ""
        return str(b or "")
    except Exception:
        return ""


def _host_status(tool_input: dict) -> str:
    """[sense:host]{op:status} — 이 기계의 운영 상태 한 눈에 (자기수용감각 1샷)."""
    import psutil, time
    try:
        vm = psutil.virtual_memory()
        du = psutil.disk_usage("/")
        try:
            la = list(psutil.getloadavg())
        except Exception:
            la = None
        bat = None
        try:
            b = psutil.sensors_battery()
            if b is not None:
                bat = {"percent": round(b.percent), "plugged": bool(b.power_plugged)}
        except Exception:
            bat = None
        uptime_h = round((time.time() - psutil.boot_time()) / 3600.0, 1)
        result = {
            "success": True,
            "body": _host_body_name() or "Mac",
            "frontmost_app": _host_frontmost_app() or None,
            "cpu_percent": psutil.cpu_percent(interval=0.3),
            "memory": {"used_gb": round(vm.used / 1e9, 1), "total_gb": round(vm.total / 1e9, 1),
                       "percent": vm.percent},
            "disk_root": {"free_gb": round(du.free / 1e9, 1), "total_gb": round(du.total / 1e9, 1),
                          "percent": du.percent},
            "battery": bat,
            "uptime_hours": uptime_h,
            "load_avg": [round(x, 2) for x in la] if la else None,
            "process_count": len(psutil.pids()),
        }
        # F8-host (2026-08-16 5회차): 스냅샷 1행 items 병기(quote 선례 동형) — 없으면
        # `[sense:host] & [sense:stock]…>> union` 류 병렬 결합이 통화 층에서 막힌다.
        # 중첩(memory/disk)은 평평한 수치 칸으로 펴서 행에 담는다(파이프가 물 수 있게).
        result["items"] = [{
            "title": result["body"],                      # 칸 규약 1
            "cpu_percent": result["cpu_percent"],
            "memory_percent": vm.percent,
            "memory_used_gb": round(vm.used / 1e9, 1),
            "disk_percent": du.percent,
            "disk_free_gb": round(du.free / 1e9, 1),
            "battery_percent": (bat or {}).get("percent"),
            "uptime_hours": uptime_h,
            "process_count": result["process_count"],
        }]
        return json.dumps(result, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"success": False, "error": f"host status 실패: {e}"}, ensure_ascii=False)


def _host_apps(tool_input: dict) -> str:
    """[sense:host]{op:apps} — 자원을 많이 쓰는 프로세스 상위 N (몸을 점유하는 것)."""
    import psutil
    import time
    limit = int(tool_input.get("limit") or 12)
    try:
        samples = []
        for p in psutil.process_iter(["pid", "name", "memory_percent"]):
            try:
                p.cpu_percent(None)
                samples.append((p, dict(p.info)))
            except (psutil.Error, OSError):
                continue
        time.sleep(0.2)  # 전체 프로세스의 두 표본 사이 한 번만 기다린다.
        procs = []
        for p, info in samples:
            try:
                info["cpu_percent"] = p.cpu_percent(None)
                procs.append(info)
            except (psutil.NoSuchProcess, psutil.ZombieProcess):
                continue
            except (psutil.AccessDenied, OSError):
                info["cpu_percent"] = None
                procs.append(info)
        procs.sort(key=lambda x: (x.get("memory_percent") or 0), reverse=True)
        top = [{
            "pid": x.get("pid"), "name": x.get("name"),
            "mem_percent": round(x.get("memory_percent") or 0, 1),
            "cpu_percent": (round(x["cpu_percent"], 1)
                            if x.get("cpu_percent") is not None else None),
        } for x in procs[:limit]]
        # 통화 병기 (V13-1 스윕, 2026-08-19): top=주 페이로드 목록 — items 병기로
        # table 변환자 접속 개통(title=칸 규약, 원 필드·top 키 보존).
        items = [{"title": x.get("name"), **x} for x in top]
        return json.dumps({"success": True, "count": len(procs), "top": top,
                           "items": items}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"success": False, "error": f"host apps 실패: {e}"}, ensure_ascii=False)


def _host_resources(tool_input: dict) -> str:
    """[sense:host]{op:resources} — 상세 지표 (per-CPU·메모리·스왑·디스크 파티션·네트워크·배터리)."""
    import psutil, time
    try:
        parts = []
        for part in psutil.disk_partitions(all=False):
            try:
                u = psutil.disk_usage(part.mountpoint)
                parts.append({"mount": part.mountpoint, "fs": part.fstype,
                              "free_gb": round(u.free / 1e9, 1), "total_gb": round(u.total / 1e9, 1),
                              "percent": u.percent})
            except Exception:
                continue
        sw = psutil.swap_memory()
        vm = psutil.virtual_memory()
        net = psutil.net_io_counters()
        bat = None
        try:
            b = psutil.sensors_battery()
            if b is not None:
                bat = {"percent": round(b.percent), "plugged": bool(b.power_plugged),
                       "secs_left": (b.secsleft if b.secsleft and b.secsleft > 0 else None)}
        except Exception:
            bat = None
        result = {
            "success": True,
            "cpu": {"percent_overall": psutil.cpu_percent(interval=0.3),
                    "per_core": psutil.cpu_percent(interval=0.0, percpu=True),
                    "logical_cores": psutil.cpu_count()},
            "memory": {"used_gb": round(vm.used / 1e9, 1), "total_gb": round(vm.total / 1e9, 1),
                       "percent": vm.percent},
            "swap": {"used_gb": round(sw.used / 1e9, 1), "total_gb": round(sw.total / 1e9, 1),
                     "percent": sw.percent},
            "disks": parts,
            # ★V15-1 판정(2026-08-20 사용자): 봉투의 통화 = 디스크 파티션 행들 — "디스크
            # 여유공간"은 분석된 볼륨(storage 도메인)이 아니라 지금 마운트된 파일시스템의
            # 현재 상태(host 영토)다. disks 와 같은 객체를 병기해 파이프가 흐르게 한다
            # ([sense:host]{op:"resources"} >> [table:filter]{where:"percent > 90"}) —
            # 변환 시 disks 는 동일성 재투영(_mirrored)이 자동 동행, CPU·메모리 축은
            # dict 라 자백 대상도 아니어서 봉투 의미 불변.
            "items": parts,
            "network": {"sent_gb": round(net.bytes_sent / 1e9, 2), "recv_gb": round(net.bytes_recv / 1e9, 2)},
            "battery": bat,
            "uptime_hours": round((time.time() - psutil.boot_time()) / 3600.0, 1),
        }
        return json.dumps(result, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"success": False, "error": f"host resources 실패: {e}"}, ensure_ascii=False)


# ── op 디스패처 (2026-06-03 #29 storage/folder 통합 → 2026-08-05 진짜 함수 참조) ──
# --check 가 이 dict 키로 src.ops.values 와 정확 비교.
_OP_DISPATCHERS = {
    "host_op": {"status": _host_status, "apps": _host_apps,
                "resources": _host_resources},
    "forage_op": {"recall": _forage_recall, "note": _forage_note,
                  "forget": _forage_forget, "sync": _forage_sync,
                  "reconcile": _forage_reconcile},
}
_OP_DEFAULTS = {"host_op": "status",
                "forage_op": "recall"}
