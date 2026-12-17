"""public_pages.py — 공개 면 등록부와 관문 (2026-12-17, 공개 페이지 범용 경로 1단계).

설계 정본: docs/PUBLIC_PAGE_REMAINING_DESIGN_2026_12_17.md §2~3.

공개 면 하나 = 등록부(`data/public_pages.json`)의 한 줄이다. 줄이 가리키는 것은 선언형 앱 하나와 그 앱의 모드 몇 개 —
방문자는 그 모드에 선언된 문장의 원문만 부를 수 있다. 새 면에 코드는 없다.

  preview(app, modes)   이 모드들을 열면 방문자가 부를 수 있는 문장과, 열어 줘야 하는 자원. 못 여는 까닭도.
  open_page(...)        주인이 연다 — 그때의 문장 목록(지문)과 자원 목록(grant)을 줄에 굳힌다.
  authorize(...)        방문자의 요청 하나를 받아도 되는가 — 열림·지문·원문 일치·닿는 자원·한도.

굳히는 까닭: 주인이 승인한 것은 "그때의 문장들이 그 자원에 닿는 것"이다. 앱 선언이 바뀌어 문장이 달라지면 면은
닫히고(지문 어긋남) 주인이 다시 연다. 관용구 본문이 바뀌어 다른 자원에 닿으면 grant 밖이라 그 요청만 거절된다.

방문자는 익명이다(회원 신원·레벨은 포털의 일). 낱말 이름은 이 파일에 없다.
"""
import hashlib
import json
import os
import re
import secrets
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import surface_reach
from runtime_utils import get_base_path

# 방문자에게 기본으로 닫힌 노드 — 이 노드의 낱말에 닿는 문장은 주인이 그 자원을 열어 준 것만 돈다.
# 등록부의 `closed_nodes` 로 바꿀 수 있다(몸의 정책은 데이터).
DEFAULT_CLOSED_NODES = ("self", "others", "limbs")
DEFAULT_LIMITS = {"guest_daily": 30, "global_daily": 500, "guest_write_daily": 10, "write_interval_sec": 8}
PAGE_CAP = 50
AUDIT_MAX_BYTES = 5 * 1024 * 1024
_SLUG_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
_KEEP = ("id", "icon", "name", "edition")          # 앱 선언에서 방문자 화면으로 가는 머리 키

_LOCK = threading.RLock()
_LAST_WRITE: dict = {}  # (slug, mark) → monotonic seconds


class Denied(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status, self.msg = status, msg


def _data() -> Path:
    return Path(get_base_path()) / "data"


def _registry_path() -> Path:
    return _data() / "public_pages.json"


def _usage_path() -> Path:
    return _data() / "public_pages_usage.json"


def _audit_path() -> Path:
    return _data() / "public_pages_audit.jsonl"


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load() -> dict:
    state = _read(_registry_path(), {})
    if not isinstance(state, dict):
        state = {}
    state.setdefault("pages", [])
    state.setdefault("closed_nodes", list(DEFAULT_CLOSED_NODES))
    return state


def closed_nodes(state: dict = None) -> set:
    return set((state or load()).get("closed_nodes") or DEFAULT_CLOSED_NODES)


def page_by_slug(slug: str, state: dict = None):
    for page in (state or load())["pages"]:
        if page.get("slug") == slug:
            return page
    return None


def _project_path() -> str:
    """방문자의 문장이 도는 프로젝트 폴더(앱모드) — 파일 자원의 정체가 이 기준으로 잡힌다."""
    try:
        from project_manager import ProjectManager
        p = ProjectManager().get_project_path("앱모드")
        if p is not None:
            return str(p)
    except Exception:
        pass
    return str(Path(get_base_path()) / "projects" / "앱모드")


def _instruments() -> list:
    from api_launcher_web import _derive_instruments
    return _derive_instruments().get("instruments", [])


def _modes(inst: dict) -> list:
    """앱의 모드 목록 — 모드가 하나뿐인 앱은 선언이 납작하다(머리 키와 한 몸)."""
    modes = inst.get("modes")
    if isinstance(modes, list):
        return [m for m in modes if isinstance(m, dict)]
    return [{k: v for k, v in inst.items() if k not in _KEEP and k not in ("principal", "system", "web_app")}
            | {"name": inst.get("name", inst.get("id", ""))}]


def manifest(app_id: str, modes) -> dict:
    """방문자에게 나가는 앱 선언 — 고른 모드만. 모드 밖의 것(상단 버튼·웹 화면 주소·주체)은 싣지 않는다."""
    wanted = [str(m) for m in (modes or [])]
    for inst in _instruments():
        if inst.get("id") != app_id:
            continue
        kept = [m for m in _modes(inst) if m.get("name") in wanted]
        if not kept or len(kept) != len(set(wanted)):
            return None
        out = {k: inst[k] for k in _KEEP if k in inst}
        out["modes"] = json.loads(json.dumps(kept))
        return out
    return None


def _digest(sentences) -> str:
    raw = json.dumps(sorted(sentences), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def candidates() -> list:
    """열 수 있는 후보 — 앱과 그 모드 이름. (열 수 있는지는 preview 가 문장마다 판정한다.)"""
    out = []
    for inst in _instruments():
        names = [m.get("name") for m in _modes(inst) if m.get("name") and surface_reach.templates_of(m)]
        if names:
            out.append({"app": inst.get("id"), "name": inst.get("name"), "icon": inst.get("icon", ""),
                        "modes": names})
    return out


def preview(app_id: str, modes, *, images=False) -> dict:
    """이 모드들을 열면 무엇이 열리는가 — 주인의 승인 화면이 그대로 보여 줄 것.

    반환 {ok, error, app, name, modes, sentences:[{mode, text, openable, why, reads, writes}], grant, digest}
      · reads/writes : 그 문장이 닿는 자원 전부(열린 노드의 것 포함) — 보여 주기용.
      · grant        : 닫힌 노드의 자원만 — 주인이 열어 주는 것.
    """
    inst = manifest(app_id, modes)
    if inst is None:
        return {"ok": False, "error": "그런 앱이나 모드가 없습니다.", "sentences": []}
    closed = closed_nodes()
    project = _project_path()
    rows, grant = [], {"read": set(), "write": set()}
    for mode in inst["modes"]:
        for text in surface_reach.templates_of(mode):
            found = surface_reach.reach(text, project)
            need = surface_reach.grant_of(text, closed_nodes=closed, project_path=project)
            row = {"mode": mode.get("name"), "text": text, "openable": need is not None, "why": "",
                   "reads": sorted({f"{r[0]}:{r[1]}" for leaf in found["leaves"] if leaf["mode"] == "read"
                                    for r in (leaf["resources"] or [(leaf["action"], "?")])}),
                   "writes": sorted({f"{r[0]}:{r[1]}" for leaf in found["leaves"] if leaf["mode"] == "write"
                                     for r in (leaf["resources"] or [(leaf["action"], "?")])})}
            if need is None:
                if not found["ok"]:
                    row["why"] = "판정할 수 없는 문장입니다 (" + str(found["error"]) + ")"
                elif "model" in found["effects"]:
                    row["why"] = "AI 를 부르는 문장은 열 수 없습니다."
                else:
                    row["why"] = "닫힌 낱말이 어느 자원에 닿는지 글자로 정해지지 않습니다 (자원 선언이 없거나 방문자 입력에 달렸습니다)."
            else:
                ok, why = surface_reach.request_allowed(text, {}, [], [text], closed_nodes=closed, grant=need,
                                                        project_path=project)
                if not ok:
                    row["openable"], row["why"] = False, why
                else:
                    for mode_name in ("read", "write"):
                        grant[mode_name].update(tuple(r) for r in need[mode_name])
            rows.append(row)
    ok = bool(rows) and all(r["openable"] for r in rows)
    resources = {k: sorted(list(x) for x in v) for k, v in grant.items()}
    # 미리보기 뒤 관용구가 다른 파일을 건드리게 된 경우도 다시 묻는다.
    digest = _approval_digest([r["text"] for r in rows], resources, images)
    return {"ok": ok, "error": "" if ok else "열 수 없는 문장이 있습니다.", "app": app_id,
            "name": inst.get("name", app_id), "modes": [m.get("name") for m in inst["modes"]],
            "sentences": rows, "grant": resources, "images": images, "digest": digest}


def _approval_digest(texts, grant, images):
    payload = [sorted(texts), grant, bool(images)]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _approval(seen):
    return {key: seen[key] for key in ("digest", "grant", "sentences")}


def _new_slug(state: dict) -> str:
    taken = {p.get("slug") for p in state["pages"]}
    while True:
        slug = "".join(secrets.choice(_SLUG_ALPHABET) for _ in range(6))
        if slug not in taken:
            return slug


def open_page(app_id: str, modes, *, title: str = "", digest: str = "", images=False, **limits) -> dict:
    """주인이 면을 연다. digest = 주인이 본 미리보기의 지문 — 그 사이 문장이 바뀌었으면 열지 않는다.

    ★이 함수를 부르는 통로는 사람이 보는 화면 하나다(api_public_page 의 주인 라우트). 공개는 밖을 향한 행위다."""
    seen = preview(app_id, modes, images=images)
    if not seen["ok"]:
        raise Denied(400, seen["error"])
    if digest and digest != seen["digest"]:
        raise Denied(409, "미리보기 뒤에 앱의 문장이 바뀌었습니다. 다시 확인하세요.")
    with _LOCK:
        state = load()
        if len(state["pages"]) >= PAGE_CAP:
            raise Denied(400, f"공개 면은 {PAGE_CAP}개까지입니다.")
        page = {"slug": _new_slug(state), "app": app_id, "modes": seen["modes"],
                "title": (title or seen["name"])[:60], "enabled": True,
                **{k: _limit(limits.get(k), k) for k in DEFAULT_LIMITS},
                **_approval(seen), "salt": secrets.token_hex(24), "blocked": [], "images": images,
                "opened_at": datetime.now().astimezone().isoformat(timespec="seconds")}
        state["pages"].append(page)
        _write(_registry_path(), state)
    audit("owner", page["slug"], "open", True, note=f"{app_id} {seen['modes']}")
    return page


def _limit(value, key: str) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return DEFAULT_LIMITS[key]
    return max(0, min(n, 100000))


def _active(slug, state=None):
    page = page_by_slug(slug, state)
    if not page or not page.get("enabled"):
        raise Denied(404, "그런 면이 없습니다")
    return page


def review(slug):
    page = _active(slug)
    seen = preview(page["app"], page["modes"], images=page.get("images", False))
    old = {s["text"] for s in page.get("sentences", [])}
    new = {s["text"] for s in seen["sentences"]}
    seen["changes"] = {
        "added": sorted(new - old), "removed": sorted(old - new),
        "new_resources": {k: [r for r in rs if r not in page["grant"].get(k, [])]
                          for k, rs in seen.get("grant", {}).items()},
    }
    return seen


def reopen(slug, digest):
    with _LOCK:
        state = load()
        page = _active(slug, state)
        seen = review(slug)
        if not seen["ok"] or digest != seen["digest"]:
            raise Denied(409, seen["error"] or "다시 미리보기를 확인하세요.")
        page.update(_approval(seen), reopened_at=datetime.now().astimezone().isoformat(timespec="seconds"))
        page.setdefault("salt", secrets.token_hex(24))
        _write(_registry_path(), state)
    audit("owner", slug, "reopen", True)
    return {"page": page, "changes": seen["changes"]}


def configure(slug, *, mark=None, block=True, **limits):
    with _LOCK:
        state = load()
        page = _active(slug, state)
        for key, value in limits.items():
            if key in DEFAULT_LIMITS and value is not None:
                page[key] = _limit(value, key)
        if mark is not None:
            if not re.fullmatch(r"[0-9a-f]{12}", mark):
                raise Denied(400, "글쓴이 표식은 영문 소문자와 숫자로 된 12자리입니다.")
            blocked = set(page.get("blocked", []))
            (blocked.add if block else blocked.discard)(mark)
            page["blocked"] = sorted(blocked)
        _write(_registry_path(), state)
    audit("owner", slug, "limits" if mark is None else ("block" if block else "unblock"), True, mark or "")
    return page


def close_page(slug: str) -> bool:
    """면을 닫는다(줄을 지운다). 닫은 주소는 404 가 된다."""
    with _LOCK:
        state = load()
        kept = [p for p in state["pages"] if p.get("slug") != slug]
        if len(kept) == len(state["pages"]):
            return False
        state["pages"] = kept
        _write(_registry_path(), state)
    audit("owner", slug, "close", True)
    return True


def page_manifest(page: dict):
    """열린 면의 방문자용 앱 선언. 문장이 승인 때와 달라졌으면 None(면은 닫힌 것으로 취급)."""
    inst = manifest(page.get("app", ""), page.get("modes"))
    if inst is None:
        return None
    texts = surface_reach.templates_of(inst)
    if "sentences" in page:
        approved = [row["text"] for row in page["sentences"]]
        if sorted(texts) != sorted(approved):
            return None
    elif _digest(texts) != page.get("digest"):
        return None
    return inst


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def open_count():
    return sum(1 for page in load()["pages"] if page.get("enabled") and page_manifest(page) is not None)


def _rollover(usage, day):
    cutoff = (date.fromisoformat(day) - timedelta(days=13)).isoformat()
    for days in usage.values():
        for stamp in list(days):
            if stamp < cutoff:
                del days[stamp]
            elif stamp != day and isinstance(days[stamp], dict):
                days[stamp] = days[stamp]["total"]


def _charge(page, ip, writing):
    slug = page["slug"]
    with _LOCK:
        state = load()
        current = _active(slug, state)
        if current["digest"] != page["digest"]:
            raise Denied(409, "면이 변경됐습니다. 페이지를 새로고침하세요.")
        if "salt" not in current:  # 첫 판 등록부
            current["salt"] = secrets.token_hex(24)
            _write(_registry_path(), state)
        mark = hashlib.sha256((current["salt"] + (ip or "?")).encode()).hexdigest()[:12]
        limits = {**DEFAULT_LIMITS, **current}
        key, now = (slug, mark), time.monotonic()
        if writing:
            if mark in current.get("blocked", []):
                raise Denied(429, "이 면에 글을 쓸 수 없습니다.")
            if key in _LAST_WRITE and now - _LAST_WRITE[key] < limits["write_interval_sec"]:
                raise Denied(429, "조금 뒤에 다시 시도해 주세요.")
        day = _today()
        try:
            usage = json.loads(_usage_path().read_text(encoding="utf-8"))
        except FileNotFoundError:
            usage = {}
        except (OSError, ValueError):
            raise Denied(503, "사용량을 확인할 수 없습니다.")
        _rollover(usage, day)
        days = usage.setdefault(slug, {})
        bucket = days.get(day, 0)
        if isinstance(bucket, int):  # 첫 판은 합계만 저장했다
            bucket = days[day] = {"total": bucket, "guests": {}}
        guest = bucket["guests"].setdefault(mark, {"total": 0, "writes": 0})
        for name, value, msg in (
            ("global_daily", bucket["total"], "오늘은 이 면이 쉬는 시간이에요 (전체 한도 도달)"),
            ("guest_daily", guest["total"], "오늘 사용 한도에 도달했어요"),
            ("guest_write_daily", guest["writes"] if writing else 0, "오늘 쓰기 한도에 도달했어요"),
        ):
            if limits[name] and value >= limits[name]:
                raise Denied(429, msg)
        bucket["total"] += 1
        guest["total"] += 1
        guest["writes"] += int(writing)
        _write(_usage_path(), usage)
        if writing:
            for stale in [k for k, t in _LAST_WRITE.items() if now - t >= 100000]:
                del _LAST_WRITE[stale]
            _LAST_WRITE[key] = now
        return mark


def authorize(slug: str, code: str, inputs, declared, ip: str) -> dict:
    """검사 전에 외부 주체를 버린다. 실행할 봉투에는 관문이 확인한 주체만 들어간다."""
    state = load()
    page = _active(slug, state)
    inst = page_manifest(page)
    if inst is None:
        raise Denied(409, "지금은 닫혀 있습니다 (주인이 다시 열어야 합니다)")
    inputs.pop("principal", None)
    declared[:] = [k for k in declared if k != "principal"]
    if not all(isinstance(k, str) for k in declared):
        raise Denied(400, "잘못된 입력입니다.")
    project = _project_path()
    ok, why = surface_reach.request_allowed(code, inputs, declared, surface_reach.templates_of(inst),
                                            closed_nodes=closed_nodes(state), grant=page["grant"],
                                            project_path=project)
    if not ok:
        raise Denied(403, why)
    # 파일 칸에는 이 면에서 실제로 받은 id만 허용한다. 일반 문자열은 파일로 해석하지 않는다.
    for mode in inst["modes"]:
        if code.strip() not in surface_reach.templates_of(mode):
            continue
        for field in mode.get("inputs") or []:
            if field.get("type") != "file":
                continue
            value = inputs.get(field["key"])
            if value in (None, ""):
                continue
            if (not page.get("images") or not isinstance(value, str)
                    or not re.fullmatch("[a-f0-9]{32}", value) or not blob_path(slug, value).is_file()):
                raise Denied(400, "이 면에 올린 사진만 쓸 수 있습니다.")
    # 승인 때 읽기였던 관용구도 지금 쓰기 잎이 생겼다면 쓰기로 센다(판정 캐시 공유).
    writing = any(s["writes"] for s in page.get("sentences", []) if s["text"] == code.strip())
    writing = writing or any(leaf["mode"] == "write" for leaf in surface_reach.reach(code, project)["leaves"])
    mark = _charge(page, ip, writing)
    if re.search(r"\$\{?principal\b", code):
        inputs["principal"] = {"kind": "anonymous", "mark": mark}
        declared.append("principal")
    return {**page, "writing": writing}


def usage_today(slug: str) -> int:
    value = (_read(_usage_path(), {}).get(slug) or {}).get(_today(), 0)
    return value["total"] if isinstance(value, dict) else value


def audit(who: str, slug: str, what: str, ok: bool, note: str = "") -> None:
    """누가 어느 면에서 무엇을 했나 — 한 줄씩. 문장 원문은 길어서 앞부분만."""
    try:
        path = _audit_path()
        if path.exists() and path.stat().st_size > AUDIT_MAX_BYTES:
            os.replace(path, path.with_suffix(".jsonl.1"))
        row = {"at": datetime.now().astimezone().isoformat(timespec="seconds"), "who": who, "page": slug,
               "what": str(what)[:160], "ok": bool(ok), "note": str(note)[:160]}
        with _LOCK, open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def image_page(slug):
    face = _active(slug)
    if not face.get("images"):
        raise Denied(404, "사진을 받지 않는 면입니다.")
    if page_manifest(face) is None:
        raise Denied(409, "지금은 닫혀 있습니다.")
    return face


def blob_path(slug, blob_id):
    if not re.fullmatch("[a-z0-9]{6}", slug) or not re.fullmatch("[a-f0-9]{32}", blob_id):
        raise Denied(404, "없는 사진입니다.")
    return _data() / "public_pages_blobs" / slug / (blob_id + ".jpg")


def _prune_blobs(face, directory, now):
    """24시간 지난 미참조 사진만 치운다. 원장을 읽을 수 없으면 다음 업로드로 미룬다."""
    try:
        expired = [p for p in directory.glob("*.jpg") if p.stat().st_mtime < now - 86400
                   and re.fullmatch("[0-9a-f]{32}", p.stem)]
        if not expired:
            return
        used = set()
        for kind, name in face["grant"]["write"]:
            if kind == "file":
                try:
                    data = Path(name).read_bytes()
                except FileNotFoundError:
                    continue
                used.update(re.findall(rb"[0-9a-f]{32}", data))
        for path in expired:
            if path.stem.encode() not in used:
                path.unlink(missing_ok=True)
    except OSError:
        return


def save_blob(face, ip, data):
    from face_media import jpeg
    _charge(face, ip, True)
    try:
        clean = jpeg(data)
    except ValueError as exc:
        raise Denied(400, str(exc)) from exc
    blob_id = secrets.token_hex(16)
    path = blob_path(face["slug"], blob_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(clean)
    _prune_blobs(face, path.parent, time.time())
    return blob_id
