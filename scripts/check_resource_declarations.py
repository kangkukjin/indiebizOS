#!/usr/bin/env python3
"""자원 선언 가드 — 바깥을 읽거나 쓰는 낱말은 무엇을 건드리는지 선언한다.

배경(2026-12-05 실측): 병렬 가지(`&`·`[table:each]{parallel:N}`)는 가지끼리 건드리는 자원이 겹치지 않을 때만
돈다(`backend/ibl/ibl_v2_access.py`). 자원 선언(`read_resources`/`write_resources`)이 없는 낱말은 무엇을
건드리는지 몰라 쓰기가 낀 병렬에서 늘 거절된다. 10-01 이후 실행 기록의 병렬 프로그램 3,534개 가운데 106개가
이렇게 입장에서 거절됐고, 원인 낱말 대부분은 선언이 없었다(읽기 선언 5 / 쓰기 선언 8 — 낱말·op 585쌍 가운데).

검사: 낱말의 op 마다 고른 계약의 효과를 보고
  - `read_external` 인데 `read_resources` 가 없으면 **r**
  - `write_external` 인데 `write_resources` 가 없으면 **w**
  - 효과가 `unknown` 이면 **u** (무엇을 하는지조차 선언이 없다 — 병렬 가지 전체가 미상이 된다)
를 그 낱말의 부채로 센다.

정책(이 저장소의 다른 가드와 같다):
  - 신규 차단: BASELINE 에 없는 낱말에 부채가 있으면 실패 — 새 낱말은 선언과 함께 들어온다.
  - 래칫: BASELINE 낱말의 부채가 기록보다 늘면 실패. 줄었으면 BASELINE 을 줄이라고 실패로 알린다(재진입 봉인).

선언은 사실이다. 틀린 선언(같은 것을 건드리는데 다른 자원이라고 적은 것)은 경합을 허용하므로, 핸들러가
무엇을 읽고 쓰는지 확인한 뒤에만 적는다. 선언 없는 낱말은 순차로만 도는 안전한 기본이다 — 그래서 남은 부채를
한꺼번에 채우지 않고 동결한다. 문법: `data/guides/ibl_v2_adapter.md` '자원 선언'.

사용: .venv/bin/python scripts/check_resource_declarations.py [--list]
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 동결 부채(2026-12-05 실측). 값 = 그 낱말에 남은 부채 글자(r·w·u 의 조합).
# 선언을 붙여 부채가 줄면 여기서도 줄인다 — 가드가 알려 준다.
BASELINE = {
    "engines:newspaper": "w",
    "engines:tts": "w",
    "engines:web": "rw",
    "engines:web_component": "rw",
    "engines:web_site": "rw",
    "limbs:android": "rw",
    "limbs:cctv": "rw",
    "limbs:cloudflare_api": "w",
    "limbs:launch": "rw",
    "limbs:open_window": "w",
    "limbs:os_open": "w",
    "limbs:radio": "rw",
    "limbs:screen": "rw",
    "limbs:show_map": "w",
    "limbs:youtube": "w",
    "others:agents": "rw",
    "others:ask": "r",
    "others:auto_response": "rw",
    "others:board": "rw",
    "others:bulletin": "rw",
    "others:channel": "rw",
    "others:channel_read": "r",
    "others:channel_send": "w",
    "others:chat_room": "rw",
    "others:delegate": "w",
    "others:family_news": "rw",
    "others:feed": "rw",
    "others:follow": "rw",
    "others:messages": "r",
    "others:neighbor": "rw",
    "others:nostr": "rw",
    "others:portal": "rw",
    "others:publish": "w",
    "others:showcase": "rw",
    "others:warehouse": "rw",
    "self:blog": "rw",
    "self:body": "rw",
    "self:business": "rw",
    "self:deck": "w",
    "self:document": "rw",
    "self:file_find": "r",
    "self:finance": "rw",
    "self:folder": "rw",
    "self:folder_note": "rw",
    "self:forage": "w",
    "self:goal": "rw",
    "self:health": "rw",
    "self:lecture": "w",
    "self:ledger": "rw",
    "self:list": "r",
    "self:manage_events": "w",
    "self:material": "rw",
    "self:media": "rw",
    "self:memory": "rw",
    "self:move": "w",
    "self:music": "rw",
    "self:notebook": "rw",
    "self:notify_user": "w",
    "self:output": "w",
    "self:package": "rw",
    "self:patch": "w",
    "self:phone_sync": "w",
    "self:photo": "r",
    "self:project": "rw",
    "self:recent_chats": "r",
    "self:schedule": "w",
    "self:script": "u",
    "self:sheet": "rw",
    "self:slide": "w",
    "self:storage": "rw",
    "self:struct": "r",
    "self:switch": "rw",
    "self:time": "r",
    "self:trash": "rw",
    "self:trigger": "rw",
    "self:warehouse": "rw",
    "self:webapp": "rw",
    "self:workflow": "rw",
    "self:workspace": "rw",
    "sense:here": "w",
    "sense:paper": "w",
    "sense:see": "w",
    "sense:self_check": "w",
    "sense:sqlite": "r",
    "sense:world": "w",
    "table:document": "w",
    "table:each": "w",
    "table:since": "u",
    "table:spreadsheet": "w",
    "table:structure": "r",
}


def debts(registry) -> dict:
    """낱말 → 부채 글자 집합. op 별로 고른 계약의 효과와 선언을 대조한다."""
    from ibl_callable_contract import selected
    out = {}
    for key, spec in sorted(registry.items()):
        contract = spec.contract
        ops = (contract.get("enums") or {}).get("op") or [None]
        found = set()
        for op in ops:
            chosen = selected(contract, {"op": op} if op else {})
            effects = set(chosen.get("effects") or [])
            if "unknown" in effects:
                found.add("u")
                continue
            if "read_external" in effects and not chosen.get("read_resources"):
                found.add("r")
            if "write_external" in effects and not chosen.get("write_resources"):
                found.add("w")
        if found:
            out[key] = "".join(sorted(found))
    return out


def compare(current: dict, baseline: dict) -> list:
    issues = []
    for key, marks in sorted(current.items()):
        allowed = set(baseline.get(key, ""))
        extra = set(marks) - allowed
        if extra:
            what = {"r": "읽는 자원(read_resources)", "w": "쓰는 자원(write_resources)", "u": "효과(effects)"}
            issues.append(f"{key}: 선언 없음 — " + ", ".join(what[m] for m in sorted(extra)))
    for key, marks in sorted(baseline.items()):
        paid = set(marks) - set(current.get(key, ""))
        if paid:
            left = "".join(sorted(set(marks) - paid))
            issues.append(f"{key}: 부채가 줄었습니다 — BASELINE 을 " + (f'"{left}"' if left else "삭제") + " 로 고치세요")
    return issues


def load():
    sys.path.insert(0, os.path.join(ROOT, "backend"))
    import boot_paths  # noqa: F401
    from ibl_v2_adapters import load_registry
    return load_registry()


def main() -> int:
    current = debts(load())
    if "--list" in sys.argv:
        for key, marks in sorted(current.items()):
            print(f'    "{key}": "{marks}",')
        return 0
    issues = compare(current, BASELINE)
    if issues:
        print(f"✗ 자원 선언 가드 {len(issues)}건:")
        for issue in issues:
            print(f"  - {issue}")
        print("\n수리: 낱말 원천(ibl_nodes_src/*.yaml · 패키지 ibl_actions.yaml)의 callable_contract 에\n"
              "  read_resources / write_resources 를 적고 빌드한다. 핸들러가 실제로 건드리는 것을 확인한 뒤에만 —\n"
              "  문법과 판단 기준은 data/guides/ibl_v2_adapter.md '자원 선언'.")
        return 1
    print(f"✓ 자원 선언 OK (동결 부채 낱말 {len(BASELINE)}개)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
