"""판단하는 자리에 놓는 두 구획 — 조회 내역과 여력의 사실.

설계: docs/EVIDENCE_AND_CAPACITY_AT_JUDGMENT_DESIGN_2026_12_06.md (4.2·4.3·4.5).

12-01 매물찾기 회차에서 실행자는 "검색어 5개, 판매완료 0건"이라고 적어 올렸고 의식은 그것을 사실로 받아 길을
닫았다. 가장 넓은 조회는 덜 받은 채 `??` 로 빈 목록이 됐고, 그 사실은 실행 기록에만 있었다. 여기서는 실행자가
적은 글을 거치지 않고, 턴 저장소에 남은 도구 결과에서 호출마다 무엇을 청해 무엇을 받았는지를 센다.

- 세기만 한다. 문턱("N건 미만이면 다시")도 해석("넓은 조회가 없다")도 두지 않는다 — 판정은 읽는 쪽이 한다.
- 어휘 이름을 모른다. 읽는 것은 실행기가 남긴 근거 사건(invoke·tool_failure·recovered)과 영수증뿐이다.
"""
import json
import re

HEAD = "[지난 되돌아보기 뒤 바깥을 본 호출 — 하네스가 도구 결과에서 센 것. 실행자가 적은 글이 아니다]"
CAPACITY_HEAD = "[이 턴의 여력 — 하네스가 적은 사실]"
BUDGET = 1200       # 조회 내역 구획의 글자 수
URL = re.compile(r"https?://[^\s\"'<>\\)\]}]+")
FETCH = re.compile(r"\b(curl|wget|urlopen|requests\.|httpx\.|fetch\()")   # 명령 글에서 바깥을 읽는 자리


def _clip(text, limit):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _core_nodes():
    try:
        from vocabulary_policy import load_policy
        return set(load_policy()["standard_nodes"])
    except Exception:
        return set()


def _unpacked(packed):
    try:
        from ibl_v2_ir import unpack
        return unpack(packed)
    except Exception:
        return None


def _rows(value):
    rows = value.get("items") if isinstance(value, dict) else value
    return len(rows) if isinstance(rows, list) else None


def _counts(value):
    """봉투가 스스로 적은 수(이름 그대로). 무엇을 뜻하는지는 풀지 않는다."""
    if not isinstance(value, dict):
        return {}
    found = {k: v for k, v in value.items() if type(v) is int and k != "items"}
    return dict(list(found.items())[:4])


def _urls(value, limit=400):
    found = []

    def walk(item, depth=0):
        if len(found) >= limit or depth > 6:
            return
        if isinstance(item, str):
            if item.startswith(("http://", "https://")) and len(item) < 600:
                found.append(item)
        elif isinstance(item, dict):
            for child in item.values():
                walk(child, depth + 1)
        elif isinstance(item, list):
            for child in item:
                walk(child, depth + 1)

    walk(value)
    return found


def call_rows(result, code=""):
    """실행된 판본 2 결과 하나에서 낱말 호출마다 한 줄씩. 순서는 실행 순서.

    각 줄: action, text(호출 원문 또는 낱말+대상), targets, read(바깥 읽기인가), acted(바깥에 작용했는가), failed,
    code, message, rows, counts, chars, reused, covered(None | {'by','kept','rows'}), urls.
    """
    events = result.get("evidence") if isinstance(result, dict) else None
    if not isinstance(events, list):
        return []
    by_id = {e.get("id"): e for e in events if isinstance(e, dict)}
    children = {}
    for event in by_id.values():
        for parent in event.get("parents") or ():
            children.setdefault(parent, []).append(event)
    receipts = {}
    for receipt in result.get("recordings") or ():
        if isinstance(receipt, dict):
            receipts.setdefault(receipt.get("request_hash"), []).append(receipt)
    # 대체값·catch 가 덮은 실패: recovered 사건에서 거슬러 올라가 닿는 tool_failure.
    covered = {}
    for event in by_id.values():
        if event.get("kind") != "recovered":
            continue
        pending, seen = list(event.get("parents") or ()), set()
        while pending:
            eid = pending.pop()
            if eid in seen:
                continue
            seen.add(eid)
            parent = by_id.get(eid) or {}
            if parent.get("kind") == "tool_failure":
                covered.setdefault(eid, event)
            elif parent.get("kind") in ("failure", "tool_failure"):
                pending.extend(parent.get("parents") or ())
            if parent.get("kind") == "failure":
                pending.extend(parent.get("parents") or ())
    rows = []
    for event in events:
        if not isinstance(event, dict) or event.get("kind") != "invoke":
            continue
        after = children.get(event["id"], [])
        failure = next((e for e in after if e.get("kind") == "tool_failure"), None)
        queue = receipts.get(event.get("request_hash")) or []
        receipt = queue.pop(0) if queue else {}
        effects = list(event.get("effects") or ())
        own = str(event.get("action", "")).split(":", 1)[0] in _core_nodes()
        row = {"action": event.get("action", ""), "targets": event.get("targets") or {},
               # 바깥 읽기 = 읽기 효과인데 몸 자신을 가리키는 표준 코어 노드(self·others·table)의 낱말이 아닌 것.
               "read": "read_external" in effects and not own,
               # 바깥에 작용 = 읽기로 선언되지 않았지만 바깥에 닿는 효과(다른 몸·기기·화면에 시킨 일). 돌려받은 것이
               # 있어도 조회로 세지 않는다 — 다만 '바깥에 닿지 않았다'고 적지도 않는다(에피소드 7285: 폰에 시킨 검색·재생).
               "acted": bool(effects) and "read_external" not in effects and effects != ["pure"] and not own,
               "pure": (event.get("effects") or []) == ["pure"],
               "failed": failure is not None, "reused": any(e.get("kind") == "receipt_reused" for e in after),
               "covered": None, "rows": None, "counts": {}, "chars": None, "urls": []}
        match = re.fullmatch(r"call:(\d+):(\d+)", str(event.get("node_id", "")))
        text = code[int(match.group(1)):int(match.group(2))] if match and code else ""
        if not (text.startswith("[" + row["action"] + "]") and len(text) <= 140) or "$" in text:   # 계산된 인자는 실제 값으로
            given = ", ".join(f'{k}:"{_clip(v, 60)}"' for k, v in list(row["targets"].items())[:4])
            text = f"[{row['action']}]{{{given}}}"
        row["text"] = _clip(text, 140)
        if failure is not None:
            error = receipt.get("error") if isinstance(receipt.get("error"), dict) else {}
            row["code"] = failure.get("code", "")
            row["message"] = _clip(error.get("message", ""), 60)
            partial = _unpacked(receipt.get("partial")) if "partial" in receipt else None
            row["rows"] = _rows(partial)
            cover = covered.get(failure["id"])
            if cover is not None:
                row["covered"] = {"by": "??" if str(cover.get("node_id", "")).startswith("fallback:") else "catch",
                                  "kept": cover.get("partial_kept") is True}
                if "projected_rows" in cover:
                    row["covered"]["projected_rows"] = cover["projected_rows"]
        elif "value" in receipt:
            value = _unpacked(receipt["value"])
            row["rows"], row["counts"] = _rows(value), _counts(value)
            row["urls"] = _urls(value)
            try:
                row["chars"] = len(json.dumps(value, ensure_ascii=False, default=str))
            except Exception:
                pass
        rows.append(row)
    return rows


def _load(store, ref):
    try:
        return json.loads(store.read_evidence(ref["id"], 0, None)["text"])
    except Exception:
        return None


def _full_result(store, shown):
    """모델에게 보인 사본이 가리키는 저장 원문(근거 사건·영수증이 든 것)."""
    ref = shown.get("result_ref") if isinstance(shown, dict) else None
    if isinstance(shown, dict) and isinstance(shown.get("evidence"), list):
        return shown
    if isinstance(ref, dict) and ref.get("id"):
        full = _load(store, ref)
        if isinstance(full, dict):
            return full
    return None


def turn_calls(store, limit=400, upto=None):
    """턴의 도구 호출마다 {index, name, elapsed, calls(낱말 호출 줄들), outside(바깥을 본 명령인가), text}."""
    out = []
    for index, row in enumerate(store.tool_index(limit=limit)[:upto], 1):
        name = str(row.get("name", "")).rsplit("__", 1)[-1]
        entry = {"index": index, "name": name, "elapsed": float(row.get("elapsed_s") or 0), "calls": [],
                 "outside": False, "text": "", "error": bool(row.get("is_error")),
                 "chars": (row.get("result") or {}).get("chars")}
        given = _load(store, row.get("input") or {}) if (row.get("input") or {}).get("id") else None
        given = given if isinstance(given, dict) else {}
        if isinstance(given.get("code"), str):
            shown = _load(store, row.get("result") or {})
            full = _full_result(store, shown)
            if full is not None:
                entry["calls"] = call_rows(full, given["code"])
            entry["text"] = given["code"]
        else:
            # 낱말이 아닌 도구: 주소를 인자로 받았거나, 명령 글이 주소를 받아 오는 것이면 바깥을 본 호출이다.
            entry["text"] = next((v for v in given.values() if isinstance(v, str) and (
                v.startswith(("http://", "https://")) or (URL.search(v) and FETCH.search(v)))), "")
            entry["outside"] = bool(entry["text"])
        out.append(entry)
    return out


def _projection_note(row):
    count = f"{row['rows']}행" if row["rows"] is not None else "부분 행"
    return f" ?? 왼쪽 함수가 받은 {count}을 가공해 {row['covered']['projected_rows']}행을 반환했다. 원천은 불완전하다."


def _call_line(row, later):
    """낱말 호출 한 줄. later = 이 호출 뒤에 온 낱말 호출들(같은 조회를 다시 불렀는지 본다)."""
    if row["failed"]:
        line = f"- {row['text']}: 실패({row.get('code', '')}" + (f" — {row['message']}" if row.get("message") else "") + ")."
        cover = row["covered"]
        if cover and "projected_rows" in cover:
            line += _projection_note(row)
        elif cover and cover["kept"]:
            line += f" 프로그램의 {cover['by']} 가 받은 {row['rows']}행을 그대로 넘겼다(부분)."
        elif cover and cover["by"] == "catch" and row["rows"]:
            # catch 블록이 실패에 실린 부분 값($error.partial)을 넘겼는지는 실행 기록에 없다 — 버렸다고 적지 않는다.
            line += f" 프로그램의 catch 가 받아 이어 갔다. 실패에 실린 {row['rows']}행을 넘겼는지 버렸는지는 여기서 알 수 없다."
        elif cover:
            line += f" 프로그램의 {cover['by']} 가 대체값으로 바꿨다."
            if row["rows"]:
                line += f" 받았던 {row['rows']}행은 버려졌다."
        elif row["rows"] is not None:
            line += f" 받은 것은 {row['rows']}행."
        again = [r for r in later if r["action"] == row["action"] and r["targets"] == row["targets"]]
        if not again:
            line += " 같은 조회를 다시 부르지 않았다."
        else:
            ok = [r for r in again if not r["failed"]]
            line += (f" 뒤에 다시 불러 {ok[-1]['rows']}행." if ok and ok[-1]["rows"] is not None
                     else " 뒤에 다시 불렀다." if ok else " 다시 불렀으나 또 실패.")
        return line
    got = f"{row['rows']}행" if row["rows"] is not None else f"{row['chars']}자" if row["chars"] is not None else "받음"
    counts = ", ".join(f"{k}={v}" for k, v in row["counts"].items())
    return f"- {row['text']}: {got}" + (f" ({counts})" if counts else "") + (" [앞선 실행의 결과를 다시 씀]" if row["reused"] else "")


def _grouped(rows):
    """실패와 0행이 아닌 줄을 같은 낱말끼리 묶어 건수 목록으로 줄인다."""
    lines, groups = [], {}
    for row in rows:
        if row["failed"] or row["rows"] == 0:
            continue
        groups.setdefault(row["action"], []).append(row)
    for action, members in groups.items():
        got = ", ".join(f"{r['rows']}행" if r["rows"] is not None else f"{r['chars']}자" for r in members[:12])
        lines.append(f"- [{action}] {len(members)}회: {got}" + (" …" if len(members) > 12 else ""))
    return lines


def _merged(lines):
    """글자까지 같은 줄은 한 줄로 — 같은 조회를 같은 결과로 되풀이한 것이다."""
    counts = {}
    for line in lines:
        counts[line] = counts.get(line, 0) + 1
    return [line + (f" (같은 줄 {n}번)" if n > 1 else "") for line, n in counts.items()]


def after(store, since=0, budget=BUDGET):
    """since 번째 도구 호출 뒤 — (도구 호출 수, 바깥을 본 호출 수, 바깥에 작용한 호출 수, 조회 내역 구획).

    마지막 되돌아보기 뒤의 구간을 닫는 점검과 끝 기록이 함께 읽는다(docs/LAST_LEG_END_DESIGN_2026_12_06.md 4.1·4.2).
    한 호출은 한쪽에만 든다 — 바깥을 읽었으면 '본' 호출, 읽지 않고 작용만 했으면 '작용한' 호출.
    """
    calls = turn_calls(store)
    recent = [c for c in calls if c["index"] > since]
    seen = [c for c in recent if _looked(c)]
    acted = [c for c in recent if not _looked(c) and _acted(c)]
    return len(recent), len(seen), len(acted), observed_since(store, since, budget, calls=calls)


def _looked(call):
    return call["outside"] or any(r["read"] for r in call["calls"])


def _acted(call):
    return any(r["acted"] for r in call["calls"])


def observed_since(store, since=0, budget=BUDGET, upto=None, calls=None):
    """조회 내역 구획. since = 지난 되돌아보기 때의 도구 호출 수. 바깥을 보거나 바깥에 작용한 호출이 없으면 빈 문자열.

    upto 는 저장된 턴을 어느 지점까지로 되감아 볼 때만 쓴다(시험). calls 는 이미 읽어 둔 호출 목록이 있을 때 건넨다.
    """
    calls = turn_calls(store, upto=upto) if calls is None else calls
    recent = [c for c in calls if c["index"] > since]
    flat = [r for c in calls for r in c["calls"]]
    order = {id(r): n for n, r in enumerate(flat)}
    reads = [(c, r) for c in recent for r in c["calls"] if r["read"]]
    outside = [c for c in recent if c["outside"]]
    acted = [c for c in recent if not _looked(c) and _acted(c)]
    if not reads and not outside and not acted:
        return ""
    tail = []
    # 결과에 실려 온 주소 가운데 뒤의 호출이 댄 것.
    urls = list(dict.fromkeys(u for _, r in reads for u in r["urls"]))
    if urls:
        later_text = "\n".join([json.dumps(r["targets"], ensure_ascii=False) for r in flat] + [c["text"] for c in calls])
        opened = sum(u in later_text for u in urls)
        tail.append(f"- 결과에 실려 온 주소 {len(urls)}개 가운데 뒤의 호출이 연 것: {opened}개")
    used = {c["index"] for c, _ in reads} | {c["index"] for c in outside}
    seconds = sum(c["elapsed"] for c in recent if c["index"] in used)
    got = {}
    for _, r in reads:
        if r["rows"] is not None and (not r["failed"] or (r["covered"] or {}).get("kept")):
            got[r["action"]] = got.get(r["action"], 0) + r["rows"]
    got = ", ".join(f"{action} {n}" for action, n in got.items()) or "없음"
    failed = sum(r["failed"] for _, r in reads)
    inner = len(recent) - len(used)
    tail.append(f"- 합계: 바깥을 본 도구 호출 {len(used)}회(도구 실행 {seconds:.0f}초), 그 안의 조회 {len(reads) + len(outside)}건"
                f"(실패 {failed}건). 낱말별 받은 행: {got}." + _rest(inner, acted))
    room = budget - sum(len(line) + 1 for line in tail)
    extra = [f"- {call['name']} {_clip(call['text'], 90)}: " + ("오류로 끝남" if call["error"] else f"결과 {call['chars']}자")
             for call in outside]
    lines = [_call_line(r, flat[order[id(r)] + 1:]) for _, r in reads] + extra
    if sum(len(line) + 1 for line in lines) > room:
        # 실패와 0행은 한 줄씩 남기고 나머지를 낱말별 건수로 묶는다. 그래도 넘치면 실패 사유 글을 뗀다.
        single = [r for _, r in reads if r["failed"] or r["rows"] == 0]
        rest = _grouped([r for _, r in reads]) + extra
        lines = _merged([_call_line(r, flat[order[id(r)] + 1:]) for r in single]) + rest
        if sum(len(line) + 1 for line in lines) > room:
            # 묶은 줄(짧다)을 앞에 두어 잘리지 않게 하고, 실패 사유 글을 뗀다.
            lines = rest + _merged([_call_line({**r, "message": ""}, flat[order[id(r)] + 1:]) for r in single])
    kept, size = [], 0
    for line in lines:
        if size + len(line) + 1 > room:
            kept.append(f"- (나머지 {len(lines) - len(kept)}줄 줄임)")
            break
        kept.append(line)
        size += len(line) + 1
    return "\n".join([HEAD, *kept, *tail])


def _rest(inner, acted):
    """합계 줄의 끝 — 바깥을 본 호출 말고 남은 호출이 무엇이었는가. 작용한 호출이 있으면 '보지 않았다'로 뭉치지 않는다."""
    if not inner:
        return ""
    if not acted:
        return f" 그 밖의 호출 {inner}회는 바깥을 보지 않았다."
    names = {}
    for call in acted:
        for row in call["calls"]:
            if row["acted"]:
                names[row["action"]] = names.get(row["action"], 0) + 1
    listed = ", ".join(f"[{action}] {n}건" for action, n in list(names.items())[:6])
    text = (f" 그 밖의 호출 {inner}회 가운데 {len(acted)}회는 바깥에 작용한 호출이다({listed} — 쓰기로 선언된 낱말이라 "
            "돌려받은 것은 위에 세지 않았다).")
    return text + (f" 나머지 {inner - len(acted)}회는 바깥에 닿지 않았다." if inner > len(acted) else "")


def capacity(store, elapsed_s, depth):
    """여력의 사실 구획. 첫 줄은 이 턴의 값, 나머지는 이 시스템에 대한 고정된 사실이다."""
    rows = store.tool_index(limit=400)
    tool_s = sum(float(r.get("elapsed_s") or 0) for r in rows)
    minutes = elapsed_s / 60
    return "\n".join([
        CAPACITY_HEAD,
        f"- 지금까지 {minutes:.0f}분이 지났고 도구 호출은 {len(rows)}회, 도구가 실제로 돈 시간은 {tool_s:.0f}초다.",
        f"- 되돌아보기 횟수({depth})는 의식이 돌아오는 횟수다. 실행자의 호출 수와 시간에는 상한이 없고, "
        "되돌아보기를 다 쓴 뒤에도 실행자는 계속 일할 수 있다.",
        "- 실행자는 조회를 묶어 한 호출로 여러 쪽·수백 행을 받을 수 있고, 필요한 수집 코드를 그 자리에서 짜서 돌릴 수 있다.",
    ])


def source_failure_count(store):
    """턴의 원천 실패 수(낱말 호출 단위). 호출 단위 오류 수와 다르다 — 12-01 회차는 2 대 16 이었다."""
    return sum(int(r.get("source_failures") or 0) for r in store.tool_index(limit=400))


def incomplete_sources(result, limit=8):
    """실행 결과 하나에서, 실패했거나 덜 받은 조회를 값보다 앞에 놓을 짧은 목록(4.5)."""
    out = []
    for row in call_rows(result):
        if not row["failed"]:
            continue
        item = {"action": row["action"], **({"targets": row["targets"]} if row["targets"] else {}),
                "code": row.get("code", "")}
        cover = row["covered"]
        if cover and "projected_rows" in cover:
            item["fallback"] = _projection_note(row).strip()
        elif cover and cover["kept"]:
            item["fallback"] = f"{cover['by']} 가 받은 {row['rows']}행을 그대로 넘겼다. 값은 부분 결과다."
        elif cover and cover["by"] == "catch" and row["rows"]:
            # 에피소드 7284(12-06): 읽기 관용구의 catch 는 `$error.partial` 을 그대로 넘기는데 "받았던 7행은 버려졌다"가
            # 붙었다(값에는 7행이 다 있었다). catch 블록이 부분 값을 썼는지는 회복 사건에 없다 — 아는 것만 적는다.
            item["fallback"] = (f"catch 가 이 실패를 받아 이어 갔다. 실패에는 덜 받은 {row['rows']}행이 실려 있었다 — "
                                "catch 가 그 행을 넘겼는지 버렸는지는 여기서 알 수 없다.")
        elif cover:
            item["fallback"] = (f"{cover['by']} 의 대체값이 이 실패를 덮었다. 값의 그 자리는 원천이 준 것이 아니다."
                                + (f" 받았던 {row['rows']}행은 버려졌다." if row["rows"] else ""))
        out.append(item)
    return out[:limit], max(0, len(out) - limit)
