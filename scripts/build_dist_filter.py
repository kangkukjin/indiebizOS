#!/usr/bin/env python3
"""
build_dist_filter.py — 설치 파일(installer)을 코어 기준으로 만들기 위한
electron-builder 파일 필터의 *매니페스트 주도* 생성기.

문제: frontend/package.json 의 extraResources `data` 필터는 "전부 담고(**/*)
개인 파일을 이름으로 하나씩 빼는" ~60줄 손수 관리 제외 목록이다. 리포가 사용자의
개인 인스턴스이기도 해서, 커밋한 개인 앱·패키지와 온갖 런타임 크러프트
(.fuse_hidden*, 개인 .md/.html, *.bak …)가 필터를 새어 다른 사용자에게 배포된다.

해결: 경계를 core_manifest.json 하나로 몰기. 이 스크립트는 package.json 의 data
필터에서 두 sentinel(`!__GEN_START__` … `!__GEN_END__`) 사이 구간을 재생성한다:
  - 매니페스트에 없는 추적 패키지 → 제외 (installed·not_installed 양쪽, opt-out 포함)
  - 매니페스트에 없는 추적 계기(instruments/*.yaml) → 제외
  (목록은 git 추적 집합에서 뽑는다 — 같은 커밋이면 어느 체크아웃에서나 같은 결과. 2026-12-02)
  - 개인 크러프트 패턴 → 제외
기존 secret/런타임 제외(그 hard-won 손목록)는 **건드리지 않는다** — 순수 추가라
어떤 코어 파일도 떨어뜨리지 않는다(비-코어만 뺌). 크러프트도 안전한 패턴만.

★2026-09-06 전환 완료: data 항목의 원천이 `../data` 통째가 아니라 git 추적 스테이지
(`scripts/build_dist_stage.py` → frontend/.dist_stage/data)다. 이 필터는 그 위의 2차 관문.
미추적 자산(모델 data/models)은 첫 실행 다운로드라 빠지는 게 맞다. 되돌림은 --check 가 막는다.

사용:
    python3 scripts/build_dist_filter.py           # 필터 재생성
    python3 scripts/build_dist_filter.py --check    # stale 검사 (0=OK, 1=stale)
"""

import json
import sys
from pathlib import Path

# importlib로 개별 빌더를 불러 쓰는 검사에서도 형제 모듈을 찾는다.
_scripts_dir = str(Path(__file__).resolve().parent)
if _scripts_dir not in sys.path:
    sys.path.insert(0, _scripts_dir)
from script_distribution import user_script_dirs, user_script_files

# ★Windows CI 등 비-UTF-8 로케일(cp1252/cp949)에서 ✓·한글 출력이 UnicodeEncodeError 로
# 죽지 않도록 stdout/stderr 를 UTF-8 로 고정한다(audit_bundle_secrets.py 와 같은 처방).
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

REPO_ROOT = Path(__file__).resolve().parent.parent
PKG_JSON = REPO_ROOT / "frontend" / "package.json"
MANIFEST_PATH = REPO_ROOT / "data" / "core_manifest.json"

GEN_START = "!__GEN_START__"
GEN_END = "!__GEN_END__"

# 개인·런타임 크러프트 — 확장자/이름 패턴이 명백히 코어가 아닌 것만(안전).
# (개인 .md/.html/.png 은 data/ 최상위에만 두는 관습 — 코어 문서는 guides/·system_docs/
#  하위라 `*.ext` 최상위 매칭이 안 건드림.)
CRUFT_PATTERNS = [
    "!**/.fuse_hidden*",      # NAS 마운트 잔재
    "!**/.DS_Store",
    "!**/*.lock",             # 실행 잠금은 존재 여부와 무관하게 배포에서 제외
    "!**/*.bak",
    "!**/*.bak.*",
    "!**/*.bak_*",
    "!**/*.backup*",
    "!**/*.bak-*",
    "!*.md",                   # data/ 최상위 개인 메모(cheongju_restaurants.md 등)
    "!*.html",                 # data/ 최상위 개인 산출(regime_change_analysis.html 등)
    "!*.png",                  # data/ 최상위 테스트/개인 이미지(gomoku_board.png 등)
    "!*.sql",
    "!*.jsonl",
]


# 몸 전속 신원·상태·개인 콘텐츠 — 새 몸이 물려받으면 안 되는 것들.
#
# ★배경(2026-07-21): 윈도우 PC 가 맥의 원격 런처 주소를 그대로 보여준 사고를 쫓다가,
#   data 필터가 "이름으로 하나씩 빼는 denylist" 라서 *신원 파일 전체*가 빠져 있는 걸 발견.
#   지금 배포본은 CI(fresh checkout)에서 빌드돼 무사하지만, 개발 맥에서 로컬 빌드하면
#   showcase_state.json(창고 주소)·portal_state.json(회원 비번 해시·발급 키)·dms.db·
#   Gmail OAuth 토큰이 설치 파일에 그대로 실린다.
#
# 두 부류를 함께 막는다:
#   (a) 신원·상태 — 물려받으면 새 몸이 남의 주소·남의 회원 명부를 갖게 된다.
#   (b) 개인 콘텐츠·자격증명 — 애초에 남에게 가면 안 되는 것.
# 전부 각 모듈이 없으면 기본값으로 새로 만드는 파일이라, 빼도 새 설치가 깨지지 않는다.
PERSONAL_STATE_PATTERNS = [
    # (a) 이 몸의 공개 신원 — 주소는 몸마다 달라야 한다
    "!showcase_state.json",
    "!public_face.json",
    "!warehouse.json",
    "!warehouse_feed.db",
    "!warehouse_guestbook.json",
    "!warehouse_likes.json",
    "!device_registry.json",
    # (b) 개인 명부·대화·기억
    "!portal_state.json",          # 포털 회원 명부(비밀번호 해시·발급한 개인 링크 키)
    "!dms.db",                     # Nostr DM 캐시
    "!conversation.db",            # (복수형 conversations.db 는 위 손목록에 이미 있음)
    "!forage_*.db",                # 포식 기억 — 개인 디스크 지도
    "!hidden_dm_peers.json",
    "!auto_response_state.json",
    "!bulletin/**",                # 자유게시판 글·사진
    "!family_news/**",             # 가족신문 사진·방명록·업로드
    # (c) 자격증명 — ★`!tokens/**` 는 data/ 최상위만 매칭해서 패키지 안 토큰이 새어나갔다
    "!**/tokens/**",               # packages/installed/extensions/gmail/tokens/*.json 등
    "!packages/installed/extensions/gmail/config.yaml",
    "!*.log",                      # cloudflared.log 등 — 호스트명·경로가 찍힌다
    # (d) 개인 계기 — 주인만 쓰는 앱은 data/instruments/<이름>.local.yaml (git 제외, .gitignore).
    #     이름으로 나열하면 추적 package.json 에 개인 앱 이름이 새므로 패턴 한 줄로 막는다.
    "!instruments/*.local.yaml",
]


def _load_manifest_core() -> dict:
    m = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    core = m.get("core", {})
    pkgs = core.get("packages", {})
    return {
        "tools": set(pkgs.get("tools", [])),
        "extensions": set(pkgs.get("extensions", [])),
        "instruments": set(core.get("instruments", [])),
        # 매니페스트가 아직 scripts 범주를 모르면(옛 판) 제외하지 않는다 — 전부 빼는 사고 방지
        "scripts": None if core.get("scripts") is None else set(core["scripts"]),
    }


def _nfc(s: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFC", s)


def _tracked_files(rel: str) -> list[str] | None:
    """`data/<rel>` 아래 파일 경로 — git 이 추적하는 것만(2026-12-02).

    설치 파일의 원천은 git 추적 스테이지라 미추적 파일은 이 필터에 오기 전에 이미 빠진다.
    디스크를 훑으면 git 이 제외한 개인 파일
    이름까지 추적 파생물 package.json 에 구워져, 그 파일이 없는 수리 사본·클론에서 --check 가
    stale 을 냈다 — 수리 적용 관문이 이것으로 교착했다(에피소드 7090~7098). 같은 커밋이면 어느
    체크아웃에서도 같은 결과가 나와야 한다. git 저장소가 아니면(None) 호출부가 디스크를 본다.
    """
    import subprocess
    try:
        out = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files", "-z", "--", f"data/{rel}"],
                             capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    prefix = f"data/{rel}/"
    paths = (_nfc(raw.decode("utf-8", "surrogateescape")) for raw in out.split(b"\0"))
    return [path[len(prefix):] for path in paths if path.startswith(prefix)]


def _children(rel: str, *, dirs: bool) -> list[str] | None:
    paths = _tracked_files(rel)
    if paths is None:
        return None
    return sorted({path.split("/", 1)[0] for path in paths if ("/" in path) == dirs})


def _disk_children(rel: str, *, dirs: bool) -> list[str]:
    d = REPO_ROOT / "data" / rel
    if not d.is_dir():
        return []
    return sorted(_nfc(c.name) for c in d.iterdir() if (c.is_dir() if dirs else c.is_file()))


def _listing(rel: str, *, dirs: bool) -> list[str]:
    names = _children(rel, dirs=dirs)
    return _disk_children(rel, dirs=dirs) if names is None else names


def _noncore_package_excludes(core: dict) -> list[str]:
    """추적 패키지 중 매니페스트에 없는 것 → 제외 글롭 (배포 from=../data 기준 상대)."""
    out = []
    for state in ("installed", "not_installed"):
        for kind in ("tools", "extensions"):
            for name in _listing(f"packages/{state}/{kind}", dirs=True):
                if name.startswith("."):
                    continue
                marker = REPO_ROOT / "data/packages" / state / kind / name / ".origin"
                if state == "not_installed" and not (marker.is_file() and marker.read_text().strip() == "user"):
                    continue
                if name not in core[kind]:
                    out.append(f"!packages/{state}/{kind}/{name}/**")
    return out


def _noncore_instrument_excludes(core: dict) -> list[str]:
    out = []
    for name in _listing("instruments", dirs=False):
        if not name.endswith(".yaml"):
            continue
        if name.endswith(".local.yaml"):
            continue  # 개인 계기 — PERSONAL_STATE_PATTERNS 의 패턴 한 줄이 맡는다
        if name[:-len(".yaml")] not in core["instruments"]:
            out.append(f"!instruments/{name}")
    return out


def _noncore_script_excludes(core: dict) -> list[str]:
    """data/scripts/ 의 추적 스크립트 중 매니페스트 core.scripts 에 없는 것 → 제외 (2026-09-02).

    registry.yaml 은 항상 실린다(항목 단위로 쪼갤 수 없는 원장) — 빠진 파일의 항목은
    실행기가 '파일 없음'으로 정직하게 거절한다.
    """
    if core.get("scripts") is None:
        return []
    # ★한글 파일명: 맥 파일시스템은 NFD 로 돌려주고 git(매니페스트)은 NFC 다 — 정규화 없이
    #   비교하면 전부 불일치해 코어 스크립트 10개를 통째로 제외했다(2026-09-02 실측).
    core_scripts = {_nfc(x) for x in core["scripts"]}
    root = REPO_ROOT / "data/scripts"
    tracked = _tracked_files("scripts")
    paths = ([Path(_nfc(p.relative_to(root).as_posix())) for p in root.rglob("*") if p.is_file()]
             if tracked is None else list(map(Path, tracked)))
    folders = user_script_dirs(root, paths)
    user = user_script_files(root / "registry.yaml")
    out = []
    for path in sorted(paths):
        if not folders.isdisjoint(path.parents):
            continue
        name = path.as_posix()
        if name.startswith(".") or name == "registry.yaml" or name.endswith(".lock"):
            continue
        if name in user or (len(path.parts) == 1 and name not in core_scripts):
            out.append(f"!scripts/{name}")
    out.extend(f"!scripts/{folder.as_posix()}/**" for folder in sorted(folders))
    return out


def _generated_block() -> list[str]:
    core = _load_manifest_core()
    block = [GEN_START]
    block += CRUFT_PATTERNS
    block += PERSONAL_STATE_PATTERNS
    block += _noncore_package_excludes(core)
    block += _noncore_instrument_excludes(core)
    block += _noncore_script_excludes(core)
    block.append(GEN_END)
    return block


def _data_entry(build_cfg: dict) -> dict:
    for e in build_cfg.get("extraResources", []):
        if isinstance(e, dict) and e.get("to") == "data":
            return e
    raise RuntimeError("extraResources 에서 to=data 항목을 못 찾음")


def _with_generated_filter(existing: list[str], block: list[str]) -> list[str]:
    """기존 필터에서 이전 GEN 구간을 떼고 새 block 을 뒤에 붙인다(나머지 보존)."""
    kept, skipping = [], False
    for item in existing:
        if item == GEN_START:
            skipping = True
            continue
        if item == GEN_END:
            skipping = False
            continue
        if not skipping:
            kept.append(item)
    return kept + block


def main() -> int:
    check_only = "--check" in sys.argv
    pkg = json.loads(PKG_JSON.read_text(encoding="utf-8"))
    entry = _data_entry(pkg.get("build", {}))
    current = list(entry.get("filter", []))
    desired = _with_generated_filter(current, _generated_block())

    if check_only:
        if current != desired:
            print("[dist-filter] ✗ stale — package.json data 필터가 매니페스트와 불일치. "
                  "`python3 scripts/build_dist_filter.py` 재실행 필요", file=sys.stderr)
            return 1
        print("[dist-filter] ✓ 최신")
        return 0

    if current == desired:
        print("[dist-filter] 변경 없음 (이미 최신)")
        return 0

    entry["filter"] = desired
    PKG_JSON.write_text(json.dumps(pkg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    gen = _generated_block()
    n_pkg = sum(1 for x in gen if x.startswith("!packages/"))
    n_inst = sum(1 for x in gen if x.startswith("!instruments/"))
    n_scr = sum(1 for x in gen if x.startswith("!scripts/"))
    print(f"[dist-filter] ✓ 재생성: 크러프트 {len(CRUFT_PATTERNS)} · "
          f"몸 전속 신원·개인 {len(PERSONAL_STATE_PATTERNS)} · "
          f"비-코어 패키지 제외 {n_pkg} · 비-코어 계기 제외 {n_inst} · 비-코어 스크립트 제외 {n_scr}")
    print(f"[dist-filter]   → {PKG_JSON}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
