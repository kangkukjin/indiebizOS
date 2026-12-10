#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""반환 모양(열 이름) 관측 스윕 — 카탈로그가 "무엇을 돌려주는지"까지 말하게 한다 (2026-08-21).

왜: IBL 조합의 가장 큰 구조적 한계는 *뒷문장을 쓰려면 앞문장의 반환 모양을 봐야 한다*는 것이다.
`>> [table:filter]{where: "연도 == '2024'"}` 가 열 이름을 몰라 실패하면(ep1325) 모델은 한 번
돌려 보고 다시 쓴다 — 최소 2왕복. 카탈로그의 `returns: items` 는 "표다"까지만 말한다.
이 스윕은 부작용 없는 fixture 우주(data/ibl_fixtures.json)를 실행해 실측 열 이름을
`data/ibl_return_shapes.json` 에 적고, ibl_access 가 카탈로그 줄에 ⟨열: …⟩ 로 붙인다.

★변이 축(2026-08-22, F20-1): 색인 키는 `node:action[#op]` 인데 반환 열이 **param 으로**
갈리는 액션이 있다([sense:realty] 의 source=molit/naver/zigbang). 그런 액션은 자기
정의에 `shape_variants: {param=값: '<fixture 코드>'}` 를 선언하고, 여기서 함께 관측해
`node:action@param=값` 키로 적는다 — 카탈로그가 변이별로 열을 말한다.
열 이름은 세계의 명사(입력·외부 API 에 따라 변함)라 src yaml 에 손으로 적지 않고 **관측 데이터**로 둔다.

★스칼라·효과 축(2026-09-06, 55회차 F55-1): 옛 스윕은 items/table 만 적어 카탈로그가 122건 전부
items 였고 engines 는 0건이었다 — `$변수.경로` 로 스칼라 결과(arch_report 의 floors·grand_total,
write 의 path)를 뒷문장에 쓰려면 매번 한 번 돌려 눈으로 읽어야 했다. 이제 통화가 아닌 성공
봉투도 `kind: scalar` 로 **최상위 키(+dict 한 겹·배열 원소 한 겹)** 를 적고, 카탈로그는 ⟨키: …⟩ 로
싣는다(⟨열⟩은 통화, ⟨키⟩는 봉투 — 정적 검사기는 ⟨키⟩를 열로 쓰지 않는다).
fixture 가 없는(exempt) 액션은 합성 실행이 불가하므로 **실사용 원장**에서 수확한다 —
`action_health.keys`(엔진이 성공 봉투마다 공짜로 적는 키 목록)를 `--from-health` 가 읽어
fixture 관측이 없는 액션에 한해 `source: usage` 로 적는다(fixture 관측이 있으면 그것이 이긴다).
★op 축(2026-12-10): 원장이 호출의 op 와 items 행의 열 이름도 적는다 — fixture 를 둘 수 없는 op(인자가 실제 자료를
가리켜야 하는 read·search·detail 류)의 모양이 `node:action#op` 로 수확되어 카탈로그의 op 줄에 실린다.
사용: .venv/bin/python scripts/ibl_shape_sweep.py [--only node:action] [--from-health]   (백엔드 8765 필요; --from-health 만이면 불필요)
"""
import json, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: F401
OUT = ROOT / "data" / "ibl_return_shapes.json"
# 관측 열 상한 — 표시용 절단이 아니다(카탈로그 줄의 표시 상한은 ibl_access 렌더러가 따로 가진다).
# 옛 값 10 은 정적 검사기가 잘린 목록을 전체로 읽게 해 11번째 이후 열을 '없는 열'로 오신고했다(2026-09-18,
# place.distance·book.loan_count·performance.start_date). 넘겨서 잘리면 `more` 에 버린 수를 적고 검사기는 기권한다.
MAX_KEYS = 40
# 실사용 수확의 창(27회차 L27-1) — 옛 수확은 **가장 최근 한 줄**의 키만 적어, op·mode 로 반환이 갈리는 액션은 그 한 변이의
# 키만 '관측'이 됐고(usage 원천 42건 중 21건이 실제로 돌려준 키를 빠뜨림) 시험 대역이 돌려준 가짜 키까지 섞였다
# (others:delegate 가 접수증 task_ref 를 돌려주는데 검사는 "관측에 없는 이름"이라 경고). 최근 성공들의 합집합으로 적는다.
HEALTH_ROWS = 60          # 액션당 최근 실사용 성공 줄 수
HEALTH_ROW_KEYS = 16      # pulse_db.record_action_health 가 한 줄에 적는 키 상한


from ibl_check_client import execute as _execute, value_of as _final_envelope, item_rows


def _cut(keys):
    """(상한 안의 열, 버린 수)."""
    return keys[:MAX_KEYS], max(0, len(keys) - MAX_KEYS)


def _shape(env):
    """실측 모양 → (kind, keys, more). items=첫 dict 행들의 키 합집합(등장 순), table=columns. more=상한에 잘린 열 수."""
    items = item_rows(env)
    if isinstance(items, list):
        keys = []
        for it in items[:5]:
            if isinstance(it, dict):
                for k in it.keys():
                    if k not in keys and not str(k).startswith("_"):
                        keys.append(str(k))
        return ("items", *_cut(keys))
    if not isinstance(env, dict):
        return None, [], 0
    t = env.get("table")
    if isinstance(t, dict) and isinstance(t.get("columns"), list):
        return ("table", *_cut([str(c) for c in t["columns"]]))
    if isinstance(env.get("columns"), list) and isinstance(env.get("rows"), list):
        return ("table", *_cut([str(c) for c in env["columns"]]))
    keys = scalar_keys(env)
    return ("scalar", keys, 0) if keys else (None, [], 0)


def scalar_keys(env: dict, limit: int = 12) -> list:
    """통화가 아닌 성공 봉투의 키 — 최상위(내부 표지 `_…` 제외) + dict 값은 `k.sub` 한 겹,
    dict 배열은 `k[].sub` 한 겹. 순서 = 등장 순(모델이 읽는 순)."""
    out = []
    for k, v in env.items():
        k = str(k)
        if k.startswith("_"):
            continue
        out.append(k)
        if isinstance(v, dict):
            for sk in list(v.keys())[:4]:
                if not str(sk).startswith("_"):
                    out.append(f"{k}.{sk}")
        elif isinstance(v, list) and v and isinstance(v[0], dict):
            for sk in list(v[0].keys())[:4]:
                if not str(sk).startswith("_"):
                    out.append(f"{k}[].{sk}")
    return out[:limit]


def harvest_from_health(shapes: dict, root: Path = ROOT) -> int:
    """실사용 원장 action_health → fixture 관측이 없는 낱말·op 의 ⟨열⟩·⟨키⟩ (source: usage). 반환=적은 수.

    원장의 keys 는 shape 가 items 면 행의 열 이름, 그 밖엔 봉투의 최상위 키다. op 열(2026-12-10)이 있는 줄은
    `node:action#op` 로 적는다 — 기본 op 도 `#op` 키다(카탈로그의 액션 줄은 `node:action` 다음에 `#기본op` 를 읽는다).
    op 를 적기 전의 줄은 어느 op 의 봉투인지 모르므로, 그 낱말에 op 가 적힌 줄이 하나라도 생기면 쓰지 않고
    옛 합집합 항목(`node:action`, source usage)도 내린다."""
    import sqlite3
    db = root / "data" / "world_pulse.db"   # = datastore.pulse_db.CONSCIOUSNESS_DB_PATH
    if not db.exists():
        return 0
    try:
        conn = sqlite3.connect(str(db))
        cols = {r[1] for r in conn.execute("PRAGMA table_info(action_health)")}
        if "keys" not in cols:
            return 0
        # 시험·훈련 줄은 실사용이 아니다(pulse_db.ISOLATED_SOURCES) — 시험 대역의 가짜 반환이 관측이 되면 안 된다.
        from pulse_db import NOT_ISOLATED_SQL
        real = f" AND {NOT_ISOLATED_SQL}" if "source" in cols else ""
        op_col = "op" if "op" in cols else "NULL"
        rows = conn.execute(
            f"SELECT node, action, keys, shape, timestamp, {op_col} FROM action_health "
            f"WHERE success=1 AND keys IS NOT NULL AND keys != ''{real} ORDER BY timestamp DESC").fetchall()
    except Exception:
        return 0
    from ibl_access import document_shape, load_nodes_raw
    nodes = load_nodes_raw().get("nodes", {})

    def declared_ops(node, action):
        spec = nodes.get(node, {}).get("actions", {}).get(action, {})
        return ((spec.get("ops") or {}).get("values") or {}) if isinstance(spec, dict) else {}

    with_op = {f"{node}:{action}" for node, action, _k, _s, _t, op in rows
               if op and op in declared_ops(node, action)}
    merged = {}
    for node, action, keys_json, shape, ts, op in rows:
        base = f"{node}:{action}"
        if document_shape(base, nodes):
            shapes.pop(base, None)
            continue
        if base in with_op:
            if not op or op not in declared_ops(node, action):
                continue  # op 를 적기 전의 줄 — 어느 op 의 봉투인지 모른다
            key = f"{base}#{op}"
        else:
            key = base
        cur = shapes.get(key)
        if key not in merged and cur and cur.get("source", "fixture") == "fixture":
            continue  # fixture 관측이 정본
        try:
            keys = json.loads(keys_json)
        except Exception:
            continue
        if not isinstance(keys, list) or not keys:
            continue
        kind = "scalar" if shape not in ("items", "table") else shape
        m = merged.setdefault(key, {"kind": kind, "keys": [], "observed": str(ts)[:10], "rows": 0, "capped": False})
        if kind != m["kind"] or m["rows"] >= HEALTH_ROWS:
            continue  # 행의 열과 봉투의 키를 한 목록에 섞지 않는다(가장 최근 줄의 모양이 정한다)
        m["rows"] += 1
        m["capped"] = m["capped"] or len(keys) >= HEALTH_ROW_KEYS
        m["keys"] += [str(k) for k in keys if str(k) not in m["keys"]]
    for key, m in merged.items():
        # 원장이 한 줄을 16키에서 자르므로 꽉 찬 줄을 봤으면 목록은 전체가 아니다 — more 를 적어 검사기가 기권하게 한다.
        more = max(0, len(m["keys"]) - MAX_KEYS) + (1 if m["capped"] else 0)
        shapes[key] = {"kind": m["kind"], "keys": m["keys"][:MAX_KEYS], "observed": m["observed"], "source": "usage",
                       **({"more": more} if more else {})}
    for base in with_op:
        if (shapes.get(base) or {}).get("source") == "usage":
            shapes.pop(base)  # op 를 모르던 때의 합집합 — 이제 op 별 항목이 말한다
    return len(merged)


def observed_key(key: str, code: str, nodes: dict) -> str:
    """fixture 의 관측을 적을 키. 낱말 이름(`node:action`)으로 선언된 fixture 가 기본 op 가 아닌 op 를 부르면
    그 관측은 `node:action#op` 의 것이다 — 낱말 이름으로 적으면 카탈로그의 액션 줄(기본 op 의 자리)이
    다른 op 의 열을 말한다(2026-12-10: `self:notebook` 줄의 열이 list 의 것이라 read·ask 결과에 `.items` 를 붙였다)."""
    import re
    if "#" in key or "@" in key or ":" not in key:
        return key
    node, action = key.split(":", 1)
    spec = nodes.get(node, {}).get("actions", {}).get(action, {})
    ops = (spec.get("ops") or {}) if isinstance(spec, dict) else {}
    values = ops.get("values") or {}
    found = re.search(r"\[%s:%s\]\{[^}]*?\bop:\s*[\"']([A-Za-z_]+)[\"']" % (re.escape(node), re.escape(action)), code or "")
    op = found.group(1) if found else None
    return f"{key}#{op}" if op in values and op != ops.get("default") else key


def rekey_op_fixtures(shapes: dict, fixtures: dict, nodes: dict) -> int:
    """이미 적힌 fixture 관측 가운데 다른 op 의 것이 낱말 이름으로 적힌 항목을 제 op 키로 옮긴다(실행 없음). 반환=옮긴 수."""
    moved = 0
    for key, code in fixtures.items():
        target = observed_key(key, code, nodes)
        cur = shapes.get(key)
        if target == key or not cur or cur.get("source", "fixture") != "fixture":
            continue
        shapes.setdefault(target, cur)
        shapes.pop(key)
        moved += 1
    return moved


def main():
    if "--rekey" in sys.argv:
        # 어휘 이관 때 같은 구현의 관측만 새 op 키로 옮긴다.
        # 관측 날짜·원천·키를 새 실측처럼 다시 쓰지 않는다. null은 은퇴한 모양.
        mapping = json.loads(Path(sys.argv[sys.argv.index("--rekey") + 1]).read_text())
        rekey_catalog(mapping)
        print(f"관측 이름 이관 {len(mapping)}건 → {OUT}")
        return
    only = None
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1]
    fx = json.load(open(ROOT / "data" / "ibl_fixtures.json", encoding="utf-8"))
    # ★F20-1 (2026-08-22): 변이 축 합류 — 반환 열이 op 이 아니라 param 으로 갈리는
    # 액션(`shape_variants:` 선언)의 변이도 관측한다. 키 = `node:action@param=값`.
    # 건강검진·통화 스윕은 `fixtures` 만 읽으므로 그 측정 우주는 그대로다.
    fixtures = {**fx["fixtures"], **(fx.get("shape_variants") or {})}
    prev = {}
    if OUT.exists():
        try:
            prev = json.load(open(OUT, encoding="utf-8")).get("shapes", {})
        except Exception:
            prev = {}
    shapes = dict(prev)
    ok = fail = skip = harvested = 0
    from ibl_access import load_nodes_raw
    nodes = load_nodes_raw().get("nodes", {})
    moved = rekey_op_fixtures(shapes, fx["fixtures"], nodes)
    if moved:
        print(f"  다른 op 의 관측을 제 op 키로 옮김: {moved}건")
    if "--from-health" in sys.argv and "--only" not in sys.argv:
        harvested = harvest_from_health(shapes)
        print(f"  실사용 원장 수확: {harvested}건 (fixture 미관측 액션의 ⟨키⟩, source=usage)")
        if "--health-only" in sys.argv:
            fixtures = {}
    for key, code in sorted(fixtures.items()):
        if only and not key.startswith(only):
            continue
        try:
            env = _final_envelope(_execute(code))
        except Exception as e:
            fail += 1
            print(f"  ✗ {key}: 전송 실패 {e}")
            continue
        kind, keys, more = _shape(env)
        if not kind or not keys:
            skip += 1
            continue
        shapes[observed_key(key, code, nodes)] = {
            "kind": kind, "keys": keys, "observed": time.strftime("%Y-%m-%d"), "source": "fixture",
            **({"more": more} if more else {})}
        ok += 1
        print(f"  ✓ {key}: {kind} {keys}")
    OUT.write_text(json.dumps({
        "_comment": "GENERATED by scripts/ibl_shape_sweep.py — fixture 실측 반환 열(kind items/table=⟨열⟩) + "
                    "스칼라·효과 봉투의 키(kind scalar=⟨키⟩, 2026-09-06; source usage=실사용 원장 수확). 직접 수정 금지. "
                    "ibl_access 가 카탈로그 줄에 붙인다. 이름은 관측 데이터(세계의 명사).",
        "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "shapes": shapes,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n관측 {ok} · 통화 아님 {skip} · 실패 {fail} → {OUT} (총 {len(shapes)})")
    return 1 if fail or not (ok or harvested or moved) else 0


def rekey_observations(shapes, mapping):
    """명시 이관표로 관측을 이동한다. 대상 충돌은 데이터 손실 대신 거절한다."""
    result = dict(shapes)
    for old, new in mapping.items():
        if old not in result:
            continue
        if new is not None:
            if new in result and result[new] != result[old]:
                raise ValueError(f"관측 충돌: {old} → {new}")
            result[new] = result[old]
        if old != new:
            del result[old]
    return result


def rekey_catalog(mapping, path=OUT):
    document = json.loads(path.read_text())
    document["shapes"] = rekey_observations(document["shapes"], mapping)
    path.write_text(json.dumps(document, ensure_ascii=False, indent=1) + "\n")


if __name__ == "__main__":
    raise SystemExit(main() or 0)
