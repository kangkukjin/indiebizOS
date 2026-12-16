"""가이드 신선도 원장 — 가이드는 '절차 기억'이고, 기억처럼 낡는다.

## 왜 있나

가이드(`data/guides/*.md`)는 "이 일을 제대로 하려면 이렇게 해야 한다"는 기억이다.
그런데 7종 기억 중 **정리 패스가 없는 유일한 기억**이었다 — 심층메모리·포식기억은
주간 번들이 정리하고, 액션 desc 는 의미 드리프트 점검을 받는데, 그 desc 의 10~30배
길이로 같은 액션을 설명하는 가이드는 순찰이 0이었다(2026-08-17 정리에서 79→67개,
81KB 를 걷어내며 드러남).

## 무엇을 재나 — 날짜 셋

- **작성**(born): 최초로 들어온 날
- **최종수정**(updated): 마지막으로 고친 날 = "이 날 *틀린 게 발견됐다*"
- **무수정 사용**(clean use): 최종수정 *이후*에 주입된 횟수 = "그 뒤로 실전에서 안 고쳐졌다"

두 번째와 세 번째의 순서가 판단을 만든다:

| 상태 | 읽는 법 |
|---|---|
| 무수정 사용 > 0 | 고친 뒤로 N번 쓰였는데 안 고쳐졌다 → 상대적으로 신뢰 |
| 최종수정 후 사용 0 | 고쳤지만 아직 실전 검증 전 → 미검증 |
| 오래됐고 사용 0 | 방치 → 강하게 의심 |

나이만으로는 못 정한다: 67일 된 가이드가 그동안 12번 무수정으로 쓰였다면 오히려
검증된 것이고, 0번이면 방치다.

## ★"무수정 사용"은 "맞았다"가 아니라 "안 고쳐졌다"이다

틀렸는데 아무도 안 고쳤을 수 있다. `sense:search_local` 이 계수 19를 기록하고도
결과를 낸 적이 없었던 것과 같은 부류다(2026-08-15 실측). 그래서 이 원장이 내는 것은
**깃발이지 판결이 아니고**, 표식 문구도 "검증됨"이 아니라 "무수정 사용"이라고
사실만 적는다. 판단은 읽는 쪽(AI·사람)이 한다.

## 파생 우선

날짜는 저장하지 않고 **git 에서 파생**한다(수동 날짜 필드는 그 자체가 낡는 기억이라,
지금 고치는 문제를 한 층 위에 복제한다). git 이 없는 몸(설치본)에서는 파일 mtime 으로
degrade — 정확도는 떨어져도 "언제쯤"은 남는다.
"""

import json
import hashlib
import logging
import os
import re
import sqlite3
import subprocess
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

DATA_PATH = Path(__file__).resolve().parents[2] / "data"
GUIDES_DIR = DATA_PATH / "guides"
DB_PATH = DATA_PATH / "guide_usage.db"
CACHE_PATH = DATA_PATH / "guide_dates_cache.json"

def read_guide_catalog(path):
    catalog = json.loads(path.read_text(encoding="utf-8"))
    local = path.with_suffix(".local.json")
    if local.exists():
        catalog["guides"].extend(json.loads(local.read_text(encoding="utf-8"))["guides"])
    return catalog


def execution_guides(names):
    return list(dict.fromkeys(names or []))


def execution_guide_map(text):
    return text


_lock = threading.Lock()
_date_cache: Optional[Dict[str, Dict]] = None

# 오래됐다고 볼 기준(일). 이 이상이면서 무수정 사용이 0이면 주의 문구를 붙인다.
STALE_DAYS = 60


def guide_reference_owners(entries: list) -> dict:
    """목차의 명시 이름 소유권. 별칭이 실제 참고 파일을 가리는 것은 허용한다."""
    owners = {}
    for index, entry in enumerate(entries):
        for name in [entry.get("file"), entry.get("id"), *entry.get("aliases", [])]:
            if isinstance(name, str) and name:
                owners.setdefault(name, set()).add(index)
    return owners


def safe_guide_path(directory: Path, filename: str) -> Optional[Path]:
    """basename 및 루트 경계 검사. 대소문자 보정 없이 실재 파일만 해소."""
    if (not isinstance(filename, str) or not filename.endswith(".md")
            or any(c in filename for c in ("/", "\\", "..", "\x00"))):
        return None
    path = directory / filename
    try:
        if (filename not in {p.name for p in directory.iterdir()}
                or not path.is_file() or not path.resolve().is_relative_to(directory.resolve())):
            return None
    except (OSError, ValueError, RuntimeError):
        return None
    return path


def resolve_guide_reference(query: str, entries: list, directory: Path,
                            read: bool = True) -> Optional[dict]:
    """명시 참조는 문서 또는 실패, 자연어는 None(검색 경로 계속)."""
    name = query.strip().strip("`")
    owners = guide_reference_owners(entries)
    matches = owners.get(name, set())
    if not name.lower().endswith(".md") and not matches:
        return None
    def failure(code, message):
        return {"error": message, "error_code": code, "requested": name,
                "guides": [], "count": 0}
    if len(matches) > 1:
        return failure("GUIDE_REFERENCE_AMBIGUOUS", f"가이드 참조 소유권 충돌: {name}")
    entry = entries[next(iter(matches))] if matches else None
    filename = entry["file"] if entry else name
    path = safe_guide_path(directory, filename)
    if path is None:
        return failure("GUIDE_TARGET_MISSING" if entry else "GUIDE_NOT_FOUND",
                       f"안전한 가이드 파일을 찾을 수 없습니다: {filename}")
    item = ({k: entry.get(k, "") for k in ("id", "name", "description", "file")}
            if entry else {"id": path.stem, "name": path.stem,
                           "description": "", "file": filename})
    out = {"guides": [item], "count": 1, "file": filename, "match": "filename",
           "reference_kind": "alias" if entry and name in entry.get("aliases", []) else "filename",
           "registered": entry is not None, "requested": name}
    if entry and entry.get("driver"):
        out["driver"] = entry["driver"]
    if read:
        try:
            out["content"] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return failure("GUIDE_READ_FAILED", f"가이드 파일을 읽을 수 없습니다: {filename}")
    return out


def driver_catalog() -> dict:
    """Read one ownership source; conflicts are explicit and never first-wins."""
    try:
        catalog = read_guide_catalog(DATA_PATH / "guide_db.json")
    except (OSError, ValueError):
        return {"drivers": [], "components": {}, "conflicts": ["catalog_unavailable"]}
    drivers, conflicts, owners, legacy_ids = [], [], {}, set()
    components = catalog.get("driver_components", {})
    for filename, entry in _control_entries(catalog):
        driver = entry.get("driver")
        legacy = not isinstance(driver, dict)
        if legacy:
            if not isinstance(entry.get("control_platforms"), list) or not entry["control_platforms"]:
                continue
            # Keep the old OS-guide entry discoverable through the same catalog.
            # It describes a guide, not an observed installation or supported updater.
            driver = {"id": entry.get("id") or Path(filename).stem,
                      "platforms": entry["control_platforms"], "surfaces": ["os"], "primary": True,
                      "brief_section": entry.get("control_brief_section"),
                      "callables": entry.get("control_callables", []), "components": []}
        driver = {**driver, "file": filename}
        identifier = driver.get("id")
        if not isinstance(identifier, str) or not identifier:
            conflicts.append(f"missing_driver_id:{filename}")
            continue
        if legacy:
            legacy_ids.add(identifier)
        owners.setdefault(identifier, []).append(filename)
        for old, new in (("control_platforms", "platforms"), ("control_callables", "callables"),
                         ("control_brief_section", "brief_section")):
            if old in entry and entry[old] != driver.get(new):
                conflicts.append(f"mapping_conflict:{identifier}:{old}")
        for ref in driver.get("components", []):
            if ref not in components:
                conflicts.append(f"missing_component:{identifier}:{ref}")
        drivers.append(driver)
    primary_owners = {}
    for driver in drivers:
        if driver.get("primary"):
            for platform in driver.get("platforms") or []:
                if isinstance(platform, str):
                    primary_owners.setdefault(platform.lower(), set()).add(driver["id"])
    for platform, identifiers in primary_owners.items():
        if len(identifiers) > 1 and identifiers & legacy_ids:
            conflicts.extend(f"legacy_platform_conflict:{identifier}:{platform}" for identifier in sorted(identifiers))
    duplicate = {key for key, files in owners.items() if len(files) != 1}
    conflicts.extend(f"driver_conflict:{key}" for key in sorted(duplicate))
    invalid = duplicate | {c.split(":")[1] for c in conflicts if c.startswith(
        ("mapping_conflict:", "missing_component:", "legacy_platform_conflict:"))}
    for message in conflicts:
        logger.warning("드라이버 등록 충돌: %s", message)
    return {"drivers": [d for d in drivers if d["id"] not in invalid],
            "components": components, "conflicts": conflicts}


def _binding(entry, legacy, field, default=None):
    driver = entry.get("driver")
    if not isinstance(driver, dict):
        return entry.get(legacy, default)
    value = driver.get(field, default)
    if legacy in entry and entry[legacy] != value:
        logger.warning("드라이버 호환 매핑 충돌: %s %s", entry.get("file"), legacy)
        return default
    return value


def guide_delivery(filename) -> dict:
    """Automatic delivery policy only. Explicit read_guide always retains full access."""
    try:
        catalog = read_guide_catalog(DATA_PATH / "guide_db.json")
        entries = [e for e in catalog.get("guides", []) if e.get("file") == filename]
        if len(entries) != 1:
            return {"mode": "reference" if entries else "full"}
        entry = entries[0]
        return {"mode": entry.get("delivery", "full"),
                "driver_owned": bool(entry.get("driver") or entry.get("driver_owned")),
                "section": _binding(entry, "control_brief_section", "brief_section"),
                "description": entry.get("description", "")}
    except (OSError, ValueError):
        return {"mode": "reference"}


def driver_matches(conditions, *, platform, adapter, service_scope="unknown") -> bool:
    values = {"platforms": platform.lower(), "adapters": adapter, "service_scopes": service_scope}
    return all(not conditions.get(key) or value in conditions[key] for key, value in values.items())


def device_drivers(platform, adapter, service_scope="unknown", *, surface=None) -> dict:
    """Offline/pre-install discovery does not assert current support or permission."""
    catalog = driver_catalog()
    selected, components = [], {}
    for driver in catalog["drivers"]:
        if not driver_matches(driver, platform=platform, adapter=adapter, service_scope=service_scope):
            continue
        if surface and surface not in driver.get("surfaces", []):
            continue
        refs = []
        for ref in driver.get("components", []):
            component = catalog["components"][ref]
            if driver_matches(component.get("conditions", {}), platform=platform,
                              adapter=adapter, service_scope=service_scope):
                refs.append(ref)
                components.setdefault(ref, {"id": ref, **component, "drivers": []})["drivers"].append(driver["id"])
        selected.append({**driver, "components": refs})
    return {"items": selected, "components": list(components.values()), "conflicts": catalog["conflicts"]}


def has_current_brief(filename, context):
    """Reuse only an actual, complete brief with matching file/section/content hash."""
    from xml.etree import ElementTree
    briefs = control_briefs([filename])
    if not briefs:
        return False
    current = briefs[0]
    for fragment in re.findall(r"<control_brief\b[^>]*>.*?</control_brief>", context or "", re.S):
        try:
            element = ElementTree.fromstring(fragment)
        except ElementTree.ParseError:
            continue
        if (all(element.get(key) == current[key] for key in ("file", "section", "content_hash"))
                and (element.text or "").strip() == current["text"]):
            return True
    return False


def device_control_guides() -> Dict[str, str]:
    """장치 소개용 OS→가이드 포인터. 본문 없이 등록 데이터만 읽는다."""
    try:
        catalog = read_guide_catalog(DATA_PATH / "guide_db.json")
        result = {}
        for entry in catalog.get("guides", []):
            filename = entry.get("file", "")
            platforms = _binding(entry, "control_platforms", "platforms", [])
            if entry.get("driver") and not entry["driver"].get("primary"):
                continue
            if (not isinstance(filename, str) or Path(filename).name != filename
                    or not filename.endswith(".md") or not (GUIDES_DIR / filename).is_file()
                    or not isinstance(platforms, list)):
                continue
            for platform in platforms:
                if isinstance(platform, str) and platform.strip():
                    key = platform.lower()
                    if key in result and result[key] != filename:
                        result[key] = None
                        logger.warning("OS 대표 가이드 충돌: %s", key)
                    elif key not in result:
                        result[key] = filename
        return {k: v for k, v in result.items() if v}
    except (OSError, ValueError, TypeError, AttributeError):
        logger.warning("장치 제어 가이드 목차를 읽지 못했습니다.")
        return {}


def control_briefs(filenames) -> list:
    """발견한 부품의 호출 요약만 가이드 정본에서 읽는다. 상태/권한 캐시가 아니다.

    등록 데이터가 정확한 절을 지정한다. 중복·누락·예산 초과는 요약을 생략하고
    기존 가이드 포인터를 유지한다. 절을 잘라 검증/복구 조건을 잃지 않는다.
    """
    wanted = set(filenames)
    if not wanted:
        return []
    try:
        catalog = read_guide_catalog(DATA_PATH / "guide_db.json")
        entries = catalog.get("guides", [])
        briefs, used = [], 0
        for filename in sorted(wanted):
            matches = [e for e in entries if e.get("file") == filename]
            if len(matches) != 1:
                continue
            section = _binding(matches[0], "control_brief_section", "brief_section")
            path = safe_guide_path(GUIDES_DIR, filename)
            if not isinstance(section, str) or not section or path is None:
                continue
            try:
                view = guide_read_view({"file": filename, "content": path.read_text(encoding="utf-8")},
                                       {"section": section})
            except (OSError, UnicodeError):
                continue
            text = view.get("content", "").strip()
            if not text or len(text) > 1800 or used + len(text) > 4000:
                continue
            briefs.append({"file": filename, "section": section,
                           "content_hash": view["content_hash"], "text": text})
            used += len(text)
        return briefs
    except (OSError, ValueError, TypeError, AttributeError):
        logger.warning("제어 호출 요약을 읽지 못했습니다.")
        return []


def callable_control_briefs(names) -> list:
    """이미 선택/허용된 호출명 → 같은 요약. 검색·허용 판정을 대신하지 않는다."""
    wanted = set(names)
    if not wanted:
        return []
    if not (DATA_PATH / "guide_db.json").exists():
        return []   # 가이드를 싣지 않는 몸(폰) — 읽을 연결이 없는 것은 오류가 아니다
    try:
        catalog = read_guide_catalog(DATA_PATH / "guide_db.json")
        owners = {}
        for filename, entry in _control_entries(catalog):
            names = _binding(entry, "control_callables", "callables", [])
            if not isinstance(names, list):
                continue
            for name in names:
                if isinstance(name, str) and name in wanted:
                    owners.setdefault(name, set()).add(filename)
        # 같은 호출의 가이드가 충돌하면 임의로 한쪽 계약을 가르치지 않는다.
        files = {next(iter(files)) for files in owners.values() if len(files) == 1}
        return control_briefs(files)
    except (OSError, ValueError, TypeError, AttributeError):
        logger.warning("제어 호출명 연결을 읽지 못했습니다.")
        return []


def _control_entries(catalog):
    """실존하는 .md 등록 항목만 — 경로 탈출·대소문자 보정 없이."""
    for entry in catalog.get("guides", []):
        filename = entry.get("file", "")
        if (not isinstance(filename, str) or Path(filename).name != filename
                or not filename.endswith(".md") or not (GUIDES_DIR / filename).is_file()):
            continue
        yield filename, entry


def surface_control_entries() -> Dict[str, Dict]:
    """조작면 식별자(`app:<bundle id>`·`site:<domain>`) → {file, supported_platforms}.

    `control_platforms` 는 OS 대표 가이드 전용이고 이 칸은 앱·사이트 드라이버 전용이다
    (CONTROL_DRIVER_DESIGN_2026_10_20 §5.2). 같은 식별자를 둘이 가지면 먼저 만난 것을
    고르지 않고 둘 다 제외한 뒤 경고로 신고한다 — 조용한 선택은 OS 가이드가 앱 가이드를
    가리던 setdefault 함정의 재판이다. 앱·사이트 목록은 세계의 명사라 데이터에만 있다.
    """
    try:
        catalog = read_guide_catalog(DATA_PATH / "guide_db.json")
        result, owners = {}, {}
        for filename, entry in _control_entries(catalog):
            surfaces = entry.get("control_surfaces")
            if not isinstance(surfaces, list):
                continue
            platforms = entry.get("supported_platforms")
            platforms = [str(x).lower() for x in platforms if isinstance(x, str) and x.strip()] \
                if isinstance(platforms, list) else []
            for surface in surfaces:
                if not isinstance(surface, str) or ":" not in surface or not surface.strip():
                    continue
                key = surface.strip().lower()
                owners.setdefault(key, []).append(filename)
                result[key] = {"file": filename, "supported_platforms": platforms}
        for key, files in owners.items():
            if len(set(files)) > 1:
                logger.warning("조작면 %s 의 제어 가이드가 둘 이상입니다: %s — 둘 다 결속하지 않습니다.", key, files)
                result.pop(key, None)
        return result
    except (OSError, ValueError, TypeError, AttributeError):
        logger.warning("조작면 제어 가이드 목차를 읽지 못했습니다.")
        return {}


def surface_control_guides() -> Dict[str, str]:
    """조작면 식별자 → 가이드 파일명. 장치 소개의 OS 포인터와 같은 모양의 앱·사이트 판."""
    return {key: value["file"] for key, value in surface_control_entries().items()}


def surface_control_guide(kind: str, identifier) -> Optional[Dict]:
    """탐색 도중 알림용 조회 — snapshot 의 bundle_id(`app`) 또는 URL 호스트(`site`).

    site 는 정확한 호스트부터 상위 도메인으로 올라가며 찾는다(`m.example.com` → `example.com`).
    찾으면 가이드·지원 OS·같은 호출 요약을 함께 돌려준다. 없으면 None. 모델 호출 없음.
    """
    if not isinstance(identifier, str) or not identifier.strip():
        return None
    entries = surface_control_entries()
    if not entries:
        return None
    candidates = [identifier.strip().lower()]
    if kind == "site":
        parts = candidates[0].split(".")  # path-ok: 문서 필드 경로가 아닌 호스트명의 상위 도메인 후보
        candidates = [".".join(parts[i:]) for i in range(len(parts) - 1)] or candidates
    for name in candidates:
        found = entries.get(f"{kind}:{name}")
        if found:
            result = {"surface": f"{kind}:{name}", "control_guide": found["file"],
                      "supported_platforms": found["supported_platforms"]}
            if briefs := control_briefs([found["file"]]):
                result["control_brief"] = briefs[0]
            return result
    return None


# ── 드라이버에 딸린 기억 (업무 기억 트리, 2026-11-30) ─────────────────────────
# 드라이버는 어느 기기에나 통하는 부르는 법이고, 이 집의 이 기기·이 앱이 실제로 어떻게 움직였는지는
# 기억 트리의 낱장에 있다(data/task_memory/<이름>/ — 저장소 밖). 트리의 이름은 가이드 등록부의 memory 칸이
# 정하고 코드에는 가지 이름만 있다.
TASK_MEMORY_PATH = DATA_PATH / "task_memory"
TASK_MEMORY_REF = "~workspace/data/task_memory"
DEVICE_BRANCH, SURFACE_BRANCHES = "기기", {"app": "앱"}   # 지도.md 의 가지 이름


def _is_control(entry):
    return any(entry.get(k) for k in (
        "driver", "control_platforms", "control_callables", "control_surfaces"))


def driver_memories() -> List[str]:
    """제어 가이드(기기·앱 드라이버)가 memory 칸에 적은 기억 폴더 이름. 선언만 본다 — 폴더는 일하는 쪽이 만든다."""
    try:
        catalog = read_guide_catalog(DATA_PATH / "guide_db.json")
    except (OSError, ValueError):
        return []
    names = []
    for _filename, entry in _control_entries(catalog):
        memory = entry.get("memory")
        if _is_control(entry) and isinstance(memory, str) and memory.strip() and Path(memory).name == memory:
            if memory not in names:
                names.append(memory)
    return names


def is_driver_document(path: Path) -> bool:
    """이미 제어 가이드나 그 기억 트리가 소유한 원문. 파일 이름이나 본문으로 추측하지 않는다."""
    if not path.is_absolute():
        return False
    source = path.resolve()
    root = TASK_MEMORY_PATH.resolve()
    if source.is_relative_to(root) and source != root:
        # macOS에서 같은 폴더의 한글 경로가 조합형·분해형으로 들어올 수 있다.
        branch = root / source.relative_to(root).parts[0]
        return any(branch == folder or (branch.is_dir() and folder.is_dir() and branch.samefile(folder))
                   for folder in (root / name for name in driver_memories()))
    if source.parent == GUIDES_DIR.resolve():
        catalog = read_guide_catalog(DATA_PATH / "guide_db.json")
        return any((_is_control(entry) or entry.get("driver_owned"))
                   and (GUIDES_DIR / filename).samefile(source)
                   for filename, entry in _control_entries(catalog))
    return False


def guide_memory(filename) -> str:
    """가이드 등록부의 memory 칸 — 그 가이드의 일이 사실을 쌓는 기억 폴더 이름. 없으면 빈 문자열."""
    try:
        catalog = read_guide_catalog(DATA_PATH / "guide_db.json")
    except (OSError, ValueError):
        return ""
    for entry in catalog.get("guides", []):
        if entry.get("file") == filename:
            memory = entry.get("memory")
            return memory if isinstance(memory, str) and memory.strip() and Path(memory).name == memory else ""
    return ""


def device_memory_leaf(name, memories=None) -> str:
    """기기 낱장이 있으면 기억 자리 기준 상대 경로(`하드웨어/기기/삼성0.md`), 없으면 빈 문자열."""
    if not isinstance(name, str) or not name.strip() or Path(name).name != name:
        return ""
    for memory in (driver_memories() if memories is None else memories):
        if (TASK_MEMORY_PATH / memory / DEVICE_BRANCH / f"{name}.md").is_file():
            return f"{memory}/{DEVICE_BRANCH}/{name}.md"
    return ""


def surface_memory_leaf(kind: str, identifier) -> str:
    """앱 낱장 — 머리 세 줄 안에 `app:<식별자>` 가 적힌 낱장의 상대 경로. 없으면 빈 문자열.

    낱장의 파일 이름은 사람이 부르는 이름(`앱/Chrome.md`)이고 식별자는 둘째 줄에 적는다(지도.md 의 규약).
    """
    branch = SURFACE_BRANCHES.get(kind)
    if not branch or not isinstance(identifier, str) or not identifier.strip():
        return ""
    key = f"{kind}:{identifier.strip().lower()}"
    for memory in driver_memories():
        folder = TASK_MEMORY_PATH / memory / branch
        try:
            leaves = sorted(folder.glob("*.md"))
        except OSError:
            continue
        for leaf in leaves:
            try:
                with leaf.open(encoding="utf-8") as handle:
                    head = "".join(handle.readline() for _ in range(3)).lower()
            except OSError:
                continue
            if re.search(re.escape(key) + r"(?![\w.-])", head):
                return f"{memory}/{branch}/{leaf.name}"
    return ""


def catalog_revision() -> str:
    """매 턴 목차와 읽기 응답이 공유하는 내용 지문. 재시작·같은 날 수정에도 바뀐다.

    파일별 지문을 상시 프롬프트에 늘어놓지 않는다. 하나라도 바뀌면 예전 본문은
    재확인이 필요하다는 보수적인 계약이며, 모델 호출이나 사용 기록은 만들지 않는다.
    """
    digest = hashlib.sha256()
    try:
        digest.update((DATA_PATH / "guide_db.json").read_bytes())
        local = DATA_PATH / "guide_db.local.json"
        if local.exists():
            digest.update(local.read_bytes())
    except OSError:
        digest.update(b"<catalog unavailable>")
    for path in sorted(GUIDES_DIR.glob('*.md')):
        name = path.name.encode('utf-8')
        try:
            content = path.read_bytes()
        except OSError:
            content = b'<unavailable>'
        digest.update(len(name).to_bytes(4, 'big') + name)
        digest.update(len(content).to_bytes(8, 'big') + content)
    return digest.hexdigest()[:16]


# ---------------------------------------------------------------- 가이드 목차
# 가이드 등록부(guide_db.json)의 `topic` 이 곧 목차의 가지다 — 등록이 노출이다. 가이드를 목차에서
# 내리는 길은 등록부의 `topic` 을 고치는 것 하나다.
TOPIC_MAX_DEPTH = 3
_topic_cache = (None, {})


def norm_topic(topic) -> str:
    """가지 이름 정규화 — 빈 마디·겹친 공백을 걷고 깊이를 TOPIC_MAX_DEPTH 로 자른다."""
    parts = []
    for segment in str(topic or "").replace("\\", "/").split("/"):
        segment = re.sub(r"\s+", " ", segment).strip().strip(".")
        if segment:
            parts.append(segment)
    return "/".join(parts[:TOPIC_MAX_DEPTH])


def topic_guides(index_path=None) -> Dict[str, List[str]]:
    """가지 → 그 가지에 등록된 가이드 파일명들(등록부에 적힌 순서)."""
    global _topic_cache
    path = Path(index_path) if index_path is not None else DATA_PATH / "guide_db.json"
    try:
        local = path.with_suffix(".local.json")
        key = (str(path), path.stat().st_mtime_ns, local.stat().st_mtime_ns if local.exists() else None)
    except OSError:
        return {}
    if _topic_cache[0] != key:
        index: Dict[str, List[str]] = {}
        try:
            for entry in (read_guide_catalog(path).get("guides") or []):
                topic = norm_topic(entry.get("topic"))
                if topic and entry.get("file"):
                    index.setdefault(topic, []).append(str(entry["file"]))
        except (OSError, ValueError, AttributeError):
            return {}
        _topic_cache = (key, index)
    from part_references import visible_guides
    visible = visible_guides(path.parent / "guides", [f for files in _topic_cache[1].values() for f in files])
    return {topic: selected for topic, files in _topic_cache[1].items()
            if (selected := [f for f in files if f in visible])}


def topic_map_text(index_path=None) -> str:
    """매 턴 올리는 가이드 목차 — `- 가지: a.md, b.md`. 얕은 가지부터, 같은 깊이는 이름순."""
    index = topic_guides(index_path)
    return "\n".join(f"- {topic}: {', '.join(index[topic])}"
                     for topic in sorted(index, key=lambda s: (s.count("/"), s)))


# ---------------------------------------------------------------- 사용 기록

def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS guide_use (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               guide TEXT NOT NULL,
               used_on TEXT NOT NULL,          -- YYYY-MM-DD
               origin TEXT NOT NULL DEFAULT 'agent',
               n INTEGER NOT NULL DEFAULT 1,
               UNIQUE(guide, used_on, origin)
           )"""
    )
    # 절 단위 사용 귀속(2026-09-02, 구성요소 생명주기·하향 정규화의 입력).
    # 가이드는 통째로 주입되므로 파일 단위 신호만 있었다 — 어느 절이 실제로 쓰였는지는
    # 그 턴의 실행 궤적에 그 절이 언급한 [node:action] 이 나타났는가로 귀속한다
    # section='*' 행은 "귀속이 관측할 기회가
    # 있었다"(실행된 액션이 1개 이상)는 표지 — 이게 없으면 '미사용'은 '못 봤음'이다.
    conn.execute(
        """CREATE TABLE IF NOT EXISTS guide_section_use (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               guide TEXT NOT NULL,
               section TEXT NOT NULL,
               used_on TEXT NOT NULL,
               n INTEGER NOT NULL DEFAULT 1,
               UNIQUE(guide, section, used_on)
           )"""
    )
    return conn


_injected = threading.local()

_ACTION_PAIR_RE = re.compile(r"\[([a-z_][a-z0-9_-]*):([a-z_][a-z0-9_-]*)\]")
_SECTION_RE = re.compile(r"^(#{2,3})\s+(.+?)\s*$", re.M)


def guide_sections(text: str) -> List[tuple]:
    """가이드 본문을 (절 제목, 절 본문) 목록으로 — `##`/`###` 헤더 단위. 머리(첫 헤더 전)는 '__head__'."""
    out: List[tuple] = []
    pos = 0
    title = "__head__"
    for m in _SECTION_RE.finditer(text):
        out.append((title, text[pos:m.start()]))
        title = m.group(2).strip()
        pos = m.end()
    out.append((title, text[pos:]))
    return out


def record_section_use(guide: str, executed_pairs) -> int:
    """이번 턴에 실행된 [node:action] 집합으로 가이드의 어느 절이 쓰였는지 귀속해 적는다.

    LLM 0·실패 무시. 반환 = 귀속된 절 수. executed_pairs 가 비면(도구 실행 없는 턴) 관측
    기회가 없었으므로 아무 것도 적지 않는다(section='*' 표지도 안 남긴다).
    """
    try:
        pairs = {tuple(p) for p in (executed_pairs or [])}
        if not guide or not pairs:
            return 0
        text = (GUIDES_DIR / guide).read_text(encoding="utf-8")
    except Exception:
        return 0
    hit = 0
    today = date.today().isoformat()
    try:
        with _lock, _conn() as conn:
            conn.execute(
                "INSERT INTO guide_section_use(guide, section, used_on, n) VALUES(?,?,?,1) "
                "ON CONFLICT(guide, section, used_on) DO UPDATE SET n = n + 1",
                (guide, "*", today),
            )
            for title, body in guide_sections(text):
                mentioned = set(_ACTION_PAIR_RE.findall(body))
                if mentioned & pairs:
                    conn.execute(
                        "INSERT INTO guide_section_use(guide, section, used_on, n) VALUES(?,?,?,1) "
                        "ON CONFLICT(guide, section, used_on) DO UPDATE SET n = n + 1",
                        (guide, title, today),
                    )
                    hit += 1
    except Exception as e:
        logger.debug(f"[guide_registry] 절 귀속 기록 실패 (무시): {e}")
    return hit


def section_uses(guide: str, days: int = 60) -> Dict[str, int]:
    """관찰창 안 절별 사용 합계 {절 제목: n}. '*' 키 = 관측 기회(턴) 수."""
    try:
        since = (date.today() - timedelta(days=days)).isoformat()
        with _conn() as conn:
            rows = conn.execute(
                "SELECT section, SUM(n) FROM guide_section_use "
                "WHERE guide=? AND used_on >= ? GROUP BY section",
                (guide, since),
            ).fetchall()
        return {r[0]: int(r[1] or 0) for r in rows}
    except Exception:
        return {}


def mark_injected(guide: str) -> None:
    """이번 턴에 주입된 가이드를 기억해 둔다 (증류 4단계가 회수).

    ★threading.local 이라 스레드에 자동 전파되지 않는다 — thread_context 와 같은 기질이고
    같은 함정이다. 증류가 백그라운드 스레드로 내려가므로, **메인 컨텍스트에서**
    take_injected() 로 스냅샷해 값으로 넘겨야 한다(cognitive_distill 이 그렇게 한다).
    """
    try:
        cur = getattr(_injected, "names", None)
        if cur is None:
            cur = _injected.names = []
        if guide not in cur:
            cur.append(guide)
    except Exception:
        pass


def take_injected() -> List[str]:
    """이번 턴 주입 목록을 회수하고 비운다(다음 턴으로 새지 않게)."""
    try:
        cur = getattr(_injected, "names", None) or []
        _injected.names = []
        return list(cur)
    except Exception:
        return []


def record_use(guide: str, origin: str = "agent") -> None:
    """가이드가 프롬프트에 주입됐음을 기록 (일 단위 집계).

    ★origin 을 반드시 남긴다 — 액션 사용계수가 자가점검 순찰에 55% 오염돼
    은퇴 판단을 왜곡했던 전례(2026-08-15)가 있다. 순찰이 부풀린 숫자를
    '신선하다'로 오독하면 안 된다. 신선도 계산은 origin='agent' 만 센다.
    """
    if not guide:
        return
    try:
        today = date.today().isoformat()
        with _lock, _conn() as conn:
            conn.execute(
                "INSERT INTO guide_use(guide, used_on, origin, n) VALUES(?,?,?,1) "
                "ON CONFLICT(guide, used_on, origin) DO UPDATE SET n = n + 1",
                (guide, today, origin or "agent"),
            )
    except Exception as e:  # 기록 실패가 프롬프트 조립을 막으면 안 된다
        logger.debug(f"[guide_registry] 사용 기록 실패 (무시): {e}")


def record_review(guide: str) -> None:
    """검토했음을 기록 — 고칠 게 없었어도 남긴다.

    ★"검토했고 고칠 게 없었다"가 **"아무도 안 봤다"와 구별되는 정보**다.
    이 기록이 쿨다운의 근거이자, 신선도 표식의 '무수정 사용'을 진짜 신호로 만든다.
    """
    try:
        with _lock, _conn() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS guide_review (
                       guide TEXT PRIMARY KEY, reviewed_on TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 1)"""
            )
            conn.execute(
                "INSERT INTO guide_review(guide, reviewed_on, n) VALUES(?,?,1) "
                "ON CONFLICT(guide) DO UPDATE SET reviewed_on=excluded.reviewed_on, n = n + 1",
                (guide, date.today().isoformat()),
            )
    except Exception as e:
        logger.debug(f"[guide_registry] 검토 기록 실패 (무시): {e}")


def last_review(guide: str) -> Optional[str]:
    """마지막 검토일(YYYY-MM-DD). 없으면 None."""
    try:
        with _conn() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS guide_review (
                       guide TEXT PRIMARY KEY, reviewed_on TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 1)"""
            )
            row = conn.execute(
                "SELECT reviewed_on FROM guide_review WHERE guide=?", (guide,)
            ).fetchone()
        return row[0] if row else None
    except Exception:
        return None


def _uses_since(guide: str, since: Optional[str]) -> Dict:
    """since(YYYY-MM-DD) *이후*의 origin='agent' 사용 집계."""
    try:
        with _conn() as conn:
            if since:
                rows = conn.execute(
                    "SELECT SUM(n), MAX(used_on) FROM guide_use "
                    "WHERE guide=? AND origin='agent' AND used_on > ?",
                    (guide, since),
                ).fetchone()
            else:
                rows = conn.execute(
                    "SELECT SUM(n), MAX(used_on) FROM guide_use "
                    "WHERE guide=? AND origin='agent'",
                    (guide,),
                ).fetchone()
        return {"count": int(rows[0] or 0), "last": rows[1]}
    except Exception:
        return {"count": 0, "last": None}


# ---------------------------------------------------------------- 날짜 파생

def _git_dates(rel_path: str) -> Optional[Dict[str, str]]:
    """git 에서 최초 추가일·최종 수정일. git 없는 몸이면 None."""
    try:
        born = subprocess.run(
            ["git", "log", "--diff-filter=A", "--format=%ad", "--date=short", "-1", "--", rel_path],
            capture_output=True, text=True, timeout=5, cwd=str(DATA_PATH.parent),
        ).stdout.strip()
        upd = subprocess.run(
            ["git", "log", "--format=%ad", "--date=short", "-1", "--", rel_path],
            capture_output=True, text=True, timeout=5, cwd=str(DATA_PATH.parent),
        ).stdout.strip()
        if born or upd:
            return {"born": born or upd, "updated": upd or born, "src": "git"}
    except Exception:
        pass
    return None


def _load_cache() -> Dict[str, Dict]:
    global _date_cache
    if _date_cache is not None:
        return _date_cache
    try:
        _date_cache = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        _date_cache = {}
    return _date_cache


def _save_cache() -> None:
    try:
        CACHE_PATH.write_text(
            json.dumps(_date_cache or {}, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    except Exception:
        pass


def dates_for(guide: str) -> Dict[str, str]:
    """가이드의 작성·최종수정일. mtime 을 캐시 무효화 키로 쓴다.

    git 이 진실 소스이고(파생 우선), 없으면 파일 mtime 으로 degrade 한다.
    """
    path = GUIDES_DIR / guide
    try:
        mtime = str(int(path.stat().st_mtime))
    except OSError:
        return {}
    cache = _load_cache()
    hit = cache.get(guide)
    if hit and hit.get("mtime") == mtime:
        return hit
    mdate = datetime.fromtimestamp(path.stat().st_mtime).date().isoformat()
    got = _git_dates(f"data/guides/{guide}")
    if not got:
        got = {"born": mdate, "updated": mdate, "src": "mtime"}
    elif mdate > (got.get("updated") or ""):
        # ★git 은 *커밋된* 것만 안다. 작업 트리에서 고쳐 놓고 아직 커밋 안 한 가이드는
        # git 날짜가 낡은 채로 남아, 방금 고친 것을 "몇 주 전 수정"으로 보고하게 된다
        # (실측: 오늘 고친 business.md 가 07-29 로 나왔다). 파일 mtime 이 더 최신이면
        # 그쪽이 진실 — 수정은 커밋이 아니라 편집 시점에 일어난다.
        got = {**got, "updated": mdate, "src": "git+worktree"}
    got["mtime"] = mtime
    with _lock:
        cache[guide] = got
        _save_cache()
    return got


# ---------------------------------------------------------------- 표식

def _days_ago(iso: Optional[str]) -> Optional[int]:
    if not iso:
        return None
    try:
        y, m, d = (int(x) for x in iso.split("-"))
        return (date.today() - date(y, m, d)).days
    except Exception:
        return None


def freshness_note(guide: str) -> str:
    """주입 시 가이드 머리에 붙일 한 줄. 실패하면 빈 문자열(주입은 계속된다)."""
    try:
        d = dates_for(guide)
        if not d:
            return ""
        upd = d.get("updated")
        age = _days_ago(upd)
        use = _uses_since(guide, upd)
        approx = " 추정" if d.get("src") == "mtime" else ""

        when = f"최종수정 {upd}"
        if age is not None:
            when += "(오늘)" if age == 0 else f"({age}일 전)"

        if use["count"]:
            tail = f"이후 무수정 사용 {use['count']}회(최근 {use['last']})"
        elif age == 0:
            tail = "이후 사용 0회 — 고친 직후라 실전 검증 전"
        else:
            tail = "이후 무수정 사용 0회"

        # 검토 이력 — '아무도 안 봤다'와 '봤고 고칠 게 없었다'는 전혀 다른 정보다.
        rev = last_review(guide)
        if rev:
            rd = _days_ago(rev)
            tail += f" · 마지막 검토 {rev}" + (f"({rd}일 전)" if rd else "(오늘)")

        note = f"<!-- 가이드 신선도{approx}: 작성 {d.get('born')} · {when} · {tail}"
        if age is not None and age >= STALE_DAYS and not use["count"]:
            note += (
                " ★오래됐고 그 뒤 사용 이력이 없다 — 현재 어휘·경로와 어긋날 수 있으니"
                " 그대로 믿지 말고 실행 전 확인할 것"
            )
        # '무수정 사용'은 '맞았다'가 아니라 '안 고쳐졌다'이다. 읽는 쪽이 오독하지 않게 명시.
        note += " (무수정 사용=고쳐지지 않았다는 뜻이지 옳음의 증명이 아님) -->"
        return note
    except Exception as e:
        logger.debug(f"[guide_registry] 신선도 표식 실패 (무시): {e}")
        return ""


def all_freshness() -> List[Dict]:
    """전 가이드의 신선도 — 주간 순찰이 '어느 것부터 볼지' 정하는 데 쓴다."""
    out: List[Dict] = []
    try:
        names = sorted(f.name for f in GUIDES_DIR.glob("*.md"))
    except OSError:
        return out
    for g in names:
        d = dates_for(g)
        if not d:
            continue
        upd = d.get("updated")
        use = _uses_since(g, upd)
        out.append({
            "guide": g,
            "born": d.get("born"),
            "updated": upd,
            "age_days": _days_ago(upd),
            "clean_uses": use["count"],
            "last_use": use["last"],
            "src": d.get("src"),
            "bytes": (GUIDES_DIR / g).stat().st_size,
        })
    # 오래됐고 안 쓰인 것이 앞으로 — 순찰 우선순위
    out.sort(key=lambda r: (r["clean_uses"], -(r["age_days"] or 0)))
    return out


# ---------------------------------------------------------------- 가이드 파일 표면 (런처 안경 메뉴 → 가이드 파일, 2026-09-13)

_LIFECYCLE_MARK_RE = re.compile(r"<!-- lifecycle: candidate since (\d{4}-\d{2}-\d{2})[^\n]*-->")


def resolve_guide(name: str) -> Optional[Path]:
    """'photo' / 'photo.md' → data/guides/photo.md (경로 탈출 차단). 없으면 None."""
    safe = Path(name or "").name
    if not safe:
        return None
    if not safe.endswith(".md"):
        safe += ".md"
    p = GUIDES_DIR / safe
    try:
        p.relative_to(GUIDES_DIR)
    except ValueError:
        return None
    return p


def guide_budget_bytes() -> int:
    """data/lifecycle_policy.yaml 의 guide_budget_bytes (check_file_size·guide_downscale 와 같은 정본)."""
    try:
        import yaml
        pol = yaml.safe_load((DATA_PATH / "lifecycle_policy.yaml").read_text(encoding="utf-8")) or {}
        return int(pol.get("guide_budget_bytes") or 36000)
    except Exception:
        return 36000


def guide_catalog() -> Dict:
    """전 가이드 목록 — 파일 실재(폴더) × 등록(guide_db.json) × 신선도(이 원장) × 표식.

    폴더가 정본이다: guide_db 에만 있고 파일이 없으면 'missing', 파일만 있고 등록이 없으면
    registered=False 로 드러낸다(둘 다 부패 신호 — 숨기지 않는다).
    """
    db_entries: Dict[str, Dict] = {}
    try:
        raw = read_guide_catalog(DATA_PATH / "guide_db.json")
        for g in raw.get("guides", []):
            f = g.get("file") or (g.get("id", "") + ".md")
            db_entries[f] = g
    except Exception as e:
        logger.debug(f"[guide_registry] guide_db 읽기 실패 (무시): {e}")

    fresh = {r["guide"]: r for r in all_freshness()}
    budget = guide_budget_bytes()
    items: List[Dict] = []
    files = sorted(f.name for f in GUIDES_DIR.glob("*.md")) if GUIDES_DIR.is_dir() else []
    from part_references import visible_guides
    visible = visible_guides(GUIDES_DIR, files)
    for f in files:
        p = GUIDES_DIR / f
        try:
            head = p.read_text(encoding="utf-8")[:4000]
        except OSError:
            head = ""
        m = _LIFECYCLE_MARK_RE.search(head)
        entry = db_entries.get(f, {})
        fr = fresh.get(f, {})
        size = p.stat().st_size
        items.append({
            "file": f,
            "id": entry.get("id") or f[:-3],
            "name": entry.get("name") or f[:-3],
            "description": entry.get("description") or "",
            "topic": entry.get("topic") or "",
            "keywords": entry.get("keywords") or [],
            "registered": f in db_entries,
            "available": f in visible,
            "bytes": size,
            "over_budget": size > budget,
            "born": fr.get("born"),
            "updated": fr.get("updated"),
            "age_days": fr.get("age_days"),
            "clean_uses": fr.get("clean_uses", 0),
            "last_use": fr.get("last_use"),
            "last_review": last_review(f),
            "lifecycle_candidate_since": m.group(1) if m else None,
        })
    missing = [{"file": f, "id": g.get("id"), "name": g.get("name")} for f, g in db_entries.items()
               if f not in set(files)]
    return {
        "guides": items,
        "missing_files": missing,
        "budget_bytes": budget,
        "total_bytes": sum(i["bytes"] for i in items),
        "dir": str(GUIDES_DIR),
    }


def read_guide_schema():
    """One provider-neutral schema; conditional reads never assume retained context."""
    return {"name": "read_guide",
            "execution": {"concurrency": "reentrant", "effects": ["read_external"]},
            "description":
            "가이드 파일명으로 엽니다. 이미 읽은 본문이 현재 문맥에 있으면 재독하지 마세요. "
            "변경 확인은 if_hash, 특정 절 재확인은 반환된 sections의 정확한 제목을 section에 사용합니다. "
            "절 제목을 모르면 section을 생략합니다. 문맥에서 사라졌으면 본문을 다시 읽습니다.",
            "input_schema": {"type": "object", "properties": {
                "query": {"type": "string", "description": "가이드 파일명 또는 검색어"},
                "read": {"type": "boolean", "description": "기본 true, false면 목록만"},
                "if_hash": {"type": "string", "description": "현재 보유한 본문의 content_hash. 같으면 본문 생략"},
                "section": {"type": "string", "description": "재확인할 절 제목(정확 일치). 생략하면 전문"}
            }, "required": ["query"]}}


def _markdown_headings(content):
    """Headings outside fenced examples, with original offsets for complete sections."""
    fence = None
    offset = 0
    for line in content.splitlines(keepends=True):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence is not None:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence):
                if not line[marker.end():].strip():
                    fence = None
        elif marker:
            fence = marker[1]
        else:
            match = re.compile(r"(?m)^(#{1,6}) +(.+?)[ \t]*$").match(content, offset)
            if match:
                yield match
        offset += len(line)


def guide_read_view(result, params):
    """Explicit version/section requests only; ordinary reads always return full text."""
    from hashlib import sha256
    from common.value_semantics import text_match
    import re
    key = 'content' if 'content' in result else 'guide_content'
    content = result.get(key)
    if not isinstance(content, str):
        return result
    out = dict(result)
    content_hash = sha256(content.encode()).hexdigest()
    headings = list(_markdown_headings(content))
    out.update(content_hash=content_hash, sections=[m[2] for m in headings],
               read_hint='현재 문맥에 본문이 있으면 재독하지 마세요. 변경 확인은 if_hash, 필요한 절만 다시 볼 때는 section. 본문을 잃었으면 둘 다 생략해 전문을 읽습니다.')
    section = params.get('section')
    if section:
        hits = [i for i, m in enumerate(headings) if m[2] == section]
        if len(hits) != 1:
            out.pop(key, None)
            out['success'] = False
            out['code'] = 'GUIDE_SECTION_AMBIGUOUS' if hits else 'GUIDE_SECTION_NOT_FOUND'
            out['error'] = '절 제목이 없거나 중복입니다. sections에서 유일한 제목을 선택하거나 전문을 읽으세요.'
            # 추측한 절로 이동하지 않는다. 조회 가능한 제목과 완전한 복구 인자를 준다.
            titles = out['sections']
            unique = [title for title in titles if titles.count(title) == 1]
            candidates = [title for title in unique if text_match('contains', title, section)]
            candidates = candidates or unique
            query = out.get('file') or params.get('query')
            if query:
                out['read_args'] = {'query': query, 'read': True}
                out['section_reads'] = [{'query': query, 'read': True, 'section': title}
                                        for title in candidates[:8]]
                out['section_reads_omitted'] = max(0, len(candidates) - 8)
            return out
        i = hits[0]; start = headings[i]
        end = next((m.start() for m in headings[i+1:] if len(m[1]) <= len(start[1])), len(content))
        out[key] = content[start.start():end]
        out['section'] = section
    elif params.get('if_hash') == content_hash:
        out.pop(key, None)
        out['unchanged'] = True
    return out
