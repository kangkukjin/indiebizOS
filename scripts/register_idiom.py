#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""register_idiom.py — 관용구 **수동** 등록·승격 (2026-09-07 사용자 판정).

상시 프롬프트에 소개되는 관용구는 실질적으로 **어휘**다. 어휘는 자동으로 늘어나서는 안 되므로
(ibl.md §8 "작업보다 느리게 자란다") 등록의 방아쇠는 사람에게 있다.

두 층:
  · 상시 소개 — 시스템 프롬프트의 이름 지도(`<ibl_idioms>`)에 선다 = 어휘. 매 턴 세금을 문다.
                선정의 자리는 함수 원장 폴더의 `introduced.json`(function_exposure).
  · 등록만   — 이름으로 부를 수는 있으나 소개되지 않아 보통은 쓰이지 않는다
                (앱 버튼처럼 명시 호출이 있는 자리).

정의의 주인은 함수 원장(function_store) 하나다. 개정은 새 판본으로 서고 옛 판본은 원장에 남는다.
실적은 판본마다 따로 쌓인다 — 새 본문에 옛 실적을 옮기지 않는다.

현재 등록·개정·소개는 판본 2 본문(`#!ibl edition=2`)만 받는다.

쓰기:
  python3 scripts/register_idiom.py --list
  python3 scripts/register_idiom.py --add 이름 --when "언제 부르는가" --body 몸.ibl [--topic 가지] [--always-on]
  python3 scripts/register_idiom.py --update 이름 --body 수리.ibl --reason "재발 원인과 검증 결과"
  python3 scripts/register_idiom.py --refresh 이름  # 본문 그대로, 현재 관문을 다시 통과하는지 확인
  python3 scripts/register_idiom.py --promote 이름 [--when "…"] [--topic 가지] | --demote 이름
  python3 scripts/register_idiom.py --promote noun:이름 | --demote noun:이름   # 명사: 어느 일에서나 쓰는 것만 올린다
  python3 scripts/register_idiom.py --candidates [--days 3]     # 부정기 수동 수집 보조
"""
import argparse
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
import boot_paths  # noqa: E402,F401

from runtime_utils import get_base_path  # noqa: E402


def _edition(code: str) -> int:
    from ibl_edition import source_edition
    return source_edition(code or "", 2)


def _gates(name: str, when: str, code: str, *, metadata_only=False):
    """현재 함수 등록의 정적 관문. 소개 선정 정책은 promote가 따로 소유한다."""
    from ibl_v2_store import definition_name, definitions
    from ibl_v2_learning import check_source
    from ibl_v2_parser import parse
    try:
        if definition_name(code) != name:
            return None, f"정의 이름이 등록 이름과 다르다: [def:{definition_name(code)}] ≠ {name}"
    except Exception as e:
        return None, f"판본 2 정의가 아니다: {getattr(e, 'message', e)}"
    library = definitions()
    library[name] = code
    why = check_source(code, True, library=library)
    if why:
        return None, f"판본 2 검사 실패: {why}"
    params = parse(code).data["statements"][0].data["params"]
    return {"signature": list(params), "returns": "", "sentences": code.count("\n"), "edition": 2}, None


def _find(name: str):
    """이름이 가리키는 원장 기록(보류·은퇴 포함). 없으면 None."""
    import function_store
    return function_store.resolve(name, include_inactive=True)


def _body(arg: str) -> str:
    return open(arg, encoding="utf-8").read().strip() if os.path.exists(arg) else arg


def cmd_list(_a):
    import function_exposure
    import function_store
    from capability_history import function_statistics
    exposed = function_exposure.names() | {'noun:' + n for n in function_exposure.noun_names()}
    for row in sorted(function_store.snapshot()['records'].values(), key=lambda r: (r['name'], r['edition'])):
        stats = function_statistics(function_store.reference(row))
        label = '상시 소개 선정' if row['name'] in exposed else '등록'
        print(f"{row['name']:20} ed{row['edition']} · {row['state']} · {label} · "
              f"성공 {stats['success_count']} / 실패 {stats['fail_count']} · {row.get('description', '')[:60]}")


def cmd_add(a):
    code = _body(a.body)
    from ibl_edition import require_current
    try:
        require_current(code, _edition(code))
    except ValueError as exc:
        print(f"✗ 등록 거절 — {exc}")
        return 1
    info, why = _gates(a.add, a.when, code)
    if why:
        print(f"✗ 등록 거절 — {why}")
        return 1
    if _find(a.add):
        print(f"✗ 이름 '{a.add}' 의 정의가 이미 있다 — 본문 수리는 --update, 소개 층은 --promote/--demote로 바꾸라")
        return 1
    import function_library
    try:
        function_library.register(a.add, code, a.when, {'source': 'manual_registry'})
    except ValueError as exc:
        print(f"✗ 등록 거절 — {exc}")
        return 1
    print(f"✓ 등록  [fn:{a.add}]{{{', '.join(info['signature'])}}} · 문장 {info['sentences']}")
    if a.promote_too:
        return _promote(a.add, True, a.when, a.topic)
    print("  (상시 소개는 --promote 이름 또는 --always-on 으로 — 어휘가 되므로 따로 고른다)")
    return 0


def update_idiom(name, code, reason, when="", resign=False):
    """명시 개정: 같은 이름·호출 서명을 지키며 새 판본을 낸다. 옛 판본은 원장에 남는다.

    resign=True 는 **서명 개정**(슬롯이 달라지는 개정)을 명시 허용한다. 옛 서명으로 부르는 다른
    정의가 깨지면 원장의 발행 검사가 거절한다(새 이름 저장 → 호출자 전환 → 옛 정의 은퇴 순서)."""
    import function_library
    from ibl_edition import require_current
    require_current(code, _edition(code))
    old = _find(name)
    if not old:
        raise ValueError(f"'{name}' 의 정의가 없다(개정이 아니라 --add)")
    if not reason.strip():
        raise ValueError("--reason에 수리 이유와 검증 결과를 적으세요")
    intent = when or old.get('description', '')
    info, why = _gates(name, intent, code)
    if why:
        raise ValueError(f"개정 거절 — {why}")
    old_info, _ = _gates(name, intent, old['source'], metadata_only=True)
    if old_info and set(old_info["signature"]) != set(info["signature"]) and not resign:
        raise ValueError("호출 서명이 달라집니다 — 기존 인자를 유지해 수리하거나 --resign 으로 서명 개정을 명시하세요")
    if old['source'].strip() == code.strip() and old.get('description', '') == intent:
        return False
    function_library.register(name, code, intent, expected_revision=old['revision'], reason=reason)
    return True


def refresh_idiom_metadata(name):
    """서명·반환 표시는 현재 정의에서 그때그때 계산한다 — 따로 저장한 사본이 없다."""
    old = _find(name)
    if not old:
        raise ValueError(f"'{name}' 이 없다")
    _, why = _gates(name, old.get('description', ''), old['source'], metadata_only=True)
    if why:
        raise ValueError(f'계약 갱신 거절 — {why}')
    return False


def cmd_update(a):
    try:
        changed = update_idiom(a.update, _body(a.body), a.reason, a.when, resign=a.resign)
    except ValueError as exc:
        print(f"✗ {exc}")
        return 1
    print(f"✓ {a.update}: " + ("개정 완료 — 이전 판본은 함수 원장에 남는다" if changed else "변경 없음"))
    return 0


def _promote(name: str, on: bool, when: str = "", topic: str = "") -> int:
    import function_exposure
    row = _find(name)
    if not row:
        print(f"✗ '{name}' 이 없다")
        return 1
    if not on:
        function_exposure.withdraw(name)
        print(f"✓ {name} → 등록만")
        return 0
    known = function_exposure.load().get(name) or {}
    condition = (when or known.get('when') or row.get('description') or '').strip()
    if len(condition) < 10:
        print("✗ 승격에는 부를 조건을 --when으로 설명하세요(10자 이상). 관용구 등록과 소개 선정은 별개입니다.")
        return 1
    _, why = _gates(name, condition, row['source'])
    if why:
        print(f"✗ 승격 거절 — {why}")
        return 1
    function_exposure.introduce(name, topic=topic or None, when=when or None)
    print(f"✓ {name} → 상시 소개(어휘)")
    return 0


def cmd_candidates(a):
    """부정기 수동 수집 보조 — 실행 원장에서 되풀이된 여러 문장 프로그램을 보여준다. 고르는 것은 사람."""
    conn = sqlite3.connect(str(get_base_path() / "data" / "world_pulse.db"))
    rows = conn.execute(
        "SELECT code, seen_count, success_count FROM ibl_code_corpus "
        "WHERE seen_count >= ? AND last_seen >= date('now', ?) ORDER BY seen_count DESC LIMIT 40",
        (a.min_seen, f"-{a.days} day")).fetchall()
    conn.close()
    import re
    shown = 0
    for code, seen, ok in rows:
        if len(re.findall(r'\[[a-z_]+:[a-z_]+\]', code or "")) < 2:
            continue
        shown += 1
        print(f"\n── {seen}회 실행(성공 {ok})")
        print("   " + (code or "").replace("\n", "\n   ")[:400])
    print(f"\n{shown}건 — 되풀이될 모양이면 --add 로 등록하라(값은 $슬롯 으로 비우고).")


def main():
    p = argparse.ArgumentParser(description="관용구 수동 등록·승격")
    p.add_argument("--list", action="store_true")
    p.add_argument("--add", metavar="이름")
    p.add_argument("--update", metavar="이름", help="호출 서명을 유지하며 본문을 명시 개정")
    p.add_argument("--refresh", metavar="이름", help="본문 그대로, 현재 관문을 다시 통과하는지 확인")
    p.add_argument("--reason", default="", help="개정 이유와 검증 결과")
    p.add_argument("--resign", action="store_true", help="--update 와 함께 — 호출 서명(슬롯)이 달라지는 개정을 명시 허용")
    p.add_argument("--when", default="", help="언제 부르는가 — 지도에 실리는 조건")
    p.add_argument("--body", default="", help="몸(.ibl 파일 경로 또는 코드 문자열)")
    p.add_argument("--topic", default="", help="소개 블록에서 이름을 묶는 가지")
    p.add_argument("--promote", metavar="이름")
    p.add_argument("--demote", metavar="이름")
    p.add_argument("--always-on", dest="always_on", action="store_true",
                   help="--add 와 함께 — 등록하면서 곧바로 상시 소개(어휘)로 올린다")
    p.add_argument("--candidates", action="store_true")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--min-seen", type=int, default=2)
    a = p.parse_args()
    a.promote_too = bool(a.add and a.always_on)
    if a.refresh:
        try:
            refresh_idiom_metadata(a.refresh)
        except ValueError as exc:
            print(f"✗ {exc}")
            return 1
        print(f"✓ {a.refresh}: 현재 관문 통과")
        return 0
    if a.update:
        return cmd_update(a)
    if a.add:
        return cmd_add(a)
    if a.promote:
        return _promote(a.promote, True, a.when, a.topic)
    if a.demote:
        return _promote(a.demote, False)
    if a.candidates:
        return cmd_candidates(a)
    return cmd_list(a) or 0


if __name__ == "__main__":
    sys.exit(main() or 0)
