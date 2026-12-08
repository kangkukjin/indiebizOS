"""에피소드통계의 어휘 조합 집계 — 실행 영수증에서 어휘별 실제 호출·조합 참여·근거 실행을 센다.

why: "어떤 어휘가 실제로 조합되는가"는 되풀이해 나온 질문인데, 답할 때마다 실행 영수증을 찾아
     재사용 호출을 빼고 등록 함수 안쪽까지 펼치는 일을 손으로 다시 했다(2026-12-08 조합 보고서).
     무엇을 세는지가 관습이므로 어휘가 아니라 에피소드통계의 mode 하나로 얼린다.

무엇을 세나 (안 읽으면 오독한다):
  · 한 **프로그램** = 에이전트가 제출한 IBL 실행 하나(궤적 ibl.checkpoint 의 실행 ID 하나).
  · 한 **호출** = 그 실행의 영수증에 남은 `invoke` 한 건. 등록 함수 안쪽에서 일어난 호출도 여기에
    잡힌다(함수는 펼쳐진 채 실행된다). 앞 실행의 영수증을 되쓴 호출(`receipt_reused`)은 새 호출이
    아니므로 뺀다. 실행기 내장인 `table:each` 등은 invoke 를 남기지 않으므로, 끝난 호출 자리의
    원문 머리(`[노드:액션]`)를 읽어 센다 — 반복 본문이 아니라 each 자체가 끝난 횟수다.
  · **조합 안 호출** = 서로 다른 기본 어휘를 두 종류 이상 실제로 부른 프로그램 안의 호출.
    같은 프로그램에 있었다는 뜻이지 값이 오갔다는 뜻은 아니다.
  · **의존 참여** = 근거 이벤트의 부모(selected_parents, 없으면 parents)를 거슬러 가장 가까운
    다른 어휘 호출에 닿은 경우 양 끝을 한 번씩 센다. 값 전달·분기·반복 결과 모으기가 모두 잡힌다.
  · 완료된 실행의 영수증은 보관 한도(폴더당 512MB·30일)를 넘으면 지워진다. 그런 실행은
    감독 기록(data/spill/supervision)에 남은 **그 실행의 도구 결과 원본**에서 같은 근거 이벤트를
    되찾아 똑같이 센다(coverage 의 `감독기록복원`). 이때 내장 호출의 이름은 코퍼스의 원문과
    함수 원장의 당시 판본에서 읽는다.
  · 둘 다 없는 실행은 궤적에 남은 **원문의 어휘 목록**만 따로 센다(`원문등장`) — 함수 안쪽은
    펼쳐지지 않고 반복 횟수도 모르므로 호출 수에 합치지 않는다. 덮인 비율은 coverage 에 적는다.
"""
import json
import os
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

HEAD = re.compile(r"\[([a-z_]+:[^\]\s]+)\]")
NOT_VOCAB = ("fn:", "def:")
# 감독 기록의 관측 한 건: 실행 ID 와 그 실행이 돌려준 도구 결과 원본의 id.
SPILL_RESULT = re.compile(
    r'"subject": \{"kind": "call", "id": "[0-9a-f]+", "path": \[[^\]]*\], "context": \{"task_ref": '
    r'\{"kind": "ibl_run", "task_id": "([0-9a-f]{32})".{0,400}?"source": "tool_result", '
    r'"source_ref": \{"id": "([0-9a-f]{64})"')


def _receipt_index(root):
    """실행 ID → 영수증 파일. 프로젝트·주체별 폴더가 여럿이라 한 번 훑어 색인한다."""
    index = {}
    root = Path(root)
    if not root.is_dir():
        return index
    for folder in os.scandir(root):
        if not folder.is_dir(follow_symlinks=False):
            continue
        for entry in os.scandir(folder.path):
            if entry.name.endswith(".sqlite"):
                index[entry.name[:-7]] = entry.path
    return index


def _spill_index(root, wanted):
    """영수증이 지워진 실행 ID → 감독 기록에 남은 도구 결과 원본 파일."""
    index = {}
    root = Path(root)
    if not wanted or not root.is_dir():
        return index
    for folder in os.scandir(root):
        log = os.path.join(folder.path, "events.jsonl")
        if not os.path.isfile(log):
            continue
        with open(log, encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if '"ibl_run"' not in line or '"tool_result"' not in line:
                    continue
                for run_id, ref in SPILL_RESULT.findall(line):
                    if run_id in wanted and run_id not in index:
                        index[run_id] = os.path.join(folder.path, ref + ".txt")
    return index


def _read_spill(path, run_id, code, revision_source):
    """감독 기록의 도구 결과 원본 → (근거 이벤트, 원문 조각). 그 실행의 것이 아니면 None."""
    try:
        with open(path, encoding="utf-8") as handle:
            result = json.load(handle)
    except (OSError, ValueError):
        return None
    # 실행 결과가 통째로 원본인 경우와 한 겹 안(예: json 칸)에 든 경우가 있다.
    candidates = [result] + (list(result.values()) if isinstance(result, dict) else [])
    result = next((c for c in candidates if isinstance(c, dict) and isinstance(c.get("evidence"), list)
                   and (c.get("resume") or {}).get("run_id") == run_id), None)
    if result is None:
        return None
    events = result["evidence"]
    # 등록 함수 본문은 원문 뒤에 붙어 실행된다. 당시 판본의 정의가 놓였던 자리에 되놓는다.
    pieces = [(0, code or "")]
    for e in events:
        ref = e.get("function_ref") if e.get("kind") == "function_result" else None
        if not ref or not isinstance(e.get("definition_start"), int):
            continue
        text = revision_source(ref.get("function_id"), ref.get("revision"))
        at = text.find("[def:") if text else -1
        if at >= 0:
            pieces.append((e["definition_start"] - at, text))
    return events, pieces


def _head_at(pieces, start):
    for base, text in pieces:
        if 0 <= start - base < len(text):
            found = HEAD.match(text, start - base)
            if found:
                return found.group(1)
    return None


def _read_receipt(path):
    """영수증 → (근거 이벤트, 원문 조각). 못 읽으면 None."""
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            result = db.execute("SELECT result FROM continuation").fetchone()
            snapshot = db.execute("SELECT record FROM repair_snapshot").fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        return None
    if not result or not result[0]:
        return None
    try:
        events = json.loads(result[0]).get("evidence")
        record = json.loads(snapshot[0]) if snapshot and snapshot[0] else {}
    except (ValueError, TypeError):
        return None
    if not isinstance(events, list):
        return None
    return events, [(0, (record.get("source") or "") + (record.get("library_source") or ""))]


def program_calls(events, pieces):
    """실행 하나의 근거 이벤트 → 어휘 호출 목록과 의존 참여.

    반환: {"calls": [(event_id, action)], "linked": {event_id}, "functions": [name], "scripts": [id]}
    """
    reused = {p for e in events if e.get("kind") == "receipt_reused" for p in e.get("parents") or []}
    invoked_nodes = {e.get("node_id") for e in events if e.get("kind") == "invoke"}
    named_nodes = {e.get("node_id") for e in events
                   if e.get("kind") in ("function_result", "capability_result")}
    vocab = {}                       # event id → action
    functions, scripts = [], []
    for e in events:
        kind, node = e.get("kind"), e.get("node_id") or ""
        if kind == "invoke" and e.get("action") and e.get("id") not in reused:
            vocab[e["id"]] = e["action"]
        elif kind == "function_result" and e.get("name"):
            functions.append(e["name"])
        elif kind == "capability_result" and str(e.get("capability_id") or "").startswith("script:"):
            scripts.append(e["capability_id"][7:])
        elif (kind == "call" and node.startswith("call:")
              and node not in invoked_nodes and node not in named_nodes):
            # 실행기 내장 호출(each 등)은 invoke 가 없다. 끝난 자리의 원문 머리로 이름을 안다.
            try:
                start = int(node.split(":")[1])
            except (IndexError, ValueError):
                continue
            head = _head_at(pieces, start)
            if head and not head.startswith(NOT_VOCAB):
                vocab[e["id"]] = head
    # 가장 가까운 어휘 조상. 이벤트 id 는 부모보다 크므로 한 번 훑으면 된다.
    near, linked = {}, set()
    for e in events:
        eid = e.get("id")
        parents = e.get("selected_parents") or e.get("parents") or []
        found = set()
        for p in parents:
            if p in vocab:
                found.add(p)
            else:
                found |= near.get(p, frozenset())
        near[eid] = frozenset(found)
        if eid in vocab:
            for p in found:
                if vocab[p] != vocab[eid]:
                    linked.add(eid)
                    linked.add(p)
    return {"calls": sorted(vocab.items()), "linked": linked,
            "functions": functions, "scripts": scripts}


def _runs_of(conn, episode_ids):
    """에피소드 → [(실행 ID, 그 실행의 ibl.started 자료)]. 계약 조회·결과 열람은 checkpoint 가 없다."""
    runs = []
    for i in range(0, len(episode_ids), 500):
        chunk = episode_ids[i:i + 500]
        marks = ",".join("?" * len(chunk))
        started = {}
        for episode, kind, data in conn.execute(
                f"SELECT episode_id, kind, data FROM trajectory_event WHERE episode_id IN ({marks}) "
                f"AND kind IN ('ibl.started', 'ibl.checkpoint') ORDER BY episode_id, event_seq", chunk):
            try:
                payload = json.loads(data or "{}")
            except ValueError:
                continue
            if kind == "ibl.started":
                started[episode] = payload
                continue
            run_id = (payload.get("resume") or {}).get("run_id")
            if run_id:
                runs.append((episode, run_id, started.get(episode) or {}))
    return runs


def _row():
    return {"호출": 0, "조합안호출": 0, "의존참여호출": 0, "원문등장": 0,
            "_programs": set(), "_mixed": set(), "_episodes": set(), "_evidence": []}


def _revision_reader(workflows):
    cache = {}

    def read(function_id, revision):
        key = (function_id, revision)
        if key not in cache:
            cache[key] = ""
            try:
                import yaml
                path = Path(workflows) / "revisions" / str(function_id) / f"{revision}.yaml"
                cache[key] = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("source") or ""
            except Exception:
                pass
        return cache[key]
    return read


def vocab_mix(conn, episodes, runs_root, *, evidence=3, vocab=None, spill_root=None, workflows=None):
    """episodes = [(id, started_at)] → {"items": [...], "coverage": {...}, "message": "..."}"""
    ids = [e[0] for e in episodes]
    runs = _runs_of(conn, ids)
    index = _receipt_index(runs_root)
    spill = _spill_index(spill_root, {run for _, run, _ in runs if run not in index}) if spill_root else {}
    revision_source = _revision_reader(workflows) if workflows else (lambda *_: "")
    restored = 0
    table = defaultdict(_row)
    seen, counted, source_only, unreadable = set(), 0, 0, 0
    mixed_programs, programs = 0, 0
    for episode, run_id, started in runs:
        if run_id in seen:      # 같은 실행이 다시 이어져도 한 번만 센다
            continue
        seen.add(run_id)
        receipt = _read_receipt(index[run_id]) if run_id in index else None
        if receipt is None and run_id in spill:
            code = conn.execute("SELECT code FROM ibl_code_corpus WHERE code_sha256 = ?",
                                (started.get("code_sha256") or "",)).fetchone()
            receipt = _read_spill(spill[run_id], run_id, code[0] if code else "", revision_source)
            restored += receipt is not None
        if receipt is None:
            if run_id in index:
                unreadable += 1
            else:
                source_only += 1
            for action in started.get("actions") or []:
                if action.startswith("def:"):
                    continue
                table[("함수", action[3:]) if action.startswith("fn:") else ("기본", action)]["원문등장"] += 1
            continue
        counted += 1
        program = program_calls(*receipt)
        kinds = {action for _, action in program["calls"]}
        if not kinds:
            continue
        programs += 1
        mixed = len(kinds) >= 2
        mixed_programs += mixed
        used = defaultdict(int)
        for event_id, action in program["calls"]:
            row = table[("기본", action)]
            row["호출"] += 1
            row["조합안호출"] += mixed
            row["의존참여호출"] += event_id in program["linked"]
            used[("기본", action)] += 1
        for layer, names in (("함수", program["functions"]), ("스크립트", program["scripts"])):
            for name in names:
                row = table[(layer, name)]
                row["호출"] += 1
                row["조합안호출"] += mixed
                used[(layer, name)] += 1
        for key, count in used.items():
            row = table[key]
            row["_programs"].add(run_id)
            row["_episodes"].add(episode)
            if mixed:
                row["_mixed"].add(run_id)
            row["_evidence"].append((not mixed, -count, run_id, episode))
    items = []
    for (layer, name), row in table.items():
        if vocab and vocab not in name:
            continue
        proof = sorted(row["_evidence"])[:max(0, evidence)]
        items.append({
            "층": layer, "어휘": name, "호출": row["호출"], "조합안호출": row["조합안호출"],
            "조합참여율": round(row["조합안호출"] * 100 / row["호출"], 1) if row["호출"] else None,
            "의존참여호출": row["의존참여호출"] if layer == "기본" else None,
            "프로그램": len(row["_programs"]), "복수어휘프로그램": len(row["_mixed"]),
            "에피소드": len(row["_episodes"]), "원문등장": row["원문등장"],
            "근거실행": [{"run_id": run, "episode": episode} for _, _, run, episode in proof]})
    order = {"기본": 0, "함수": 1, "스크립트": 2}
    items.sort(key=lambda r: (order[r["층"]], -r["호출"], -r["원문등장"], r["어휘"]))
    total = len(seen)
    coverage = {"에피소드": len(ids), "IBL실행에피소드": len({e for e, _, _ in runs}),
                "실행": total, "영수증읽음": counted - restored, "감독기록복원": restored,
                "영수증없음": source_only, "영수증못읽음": unreadable,
                "어휘호출프로그램": programs, "복수어휘프로그램": mixed_programs,
                "기간": [episodes[-1][1], episodes[0][1]] if episodes else None}
    message = (f"에피소드 {len(ids)}개의 IBL 실행 {total}개 중 {counted}개를 근거 이벤트로 셌습니다"
               f"(영수증 {counted - restored}·감독 기록 복원 {restored}). "
               f"어휘를 부른 프로그램 {programs}개 가운데 {mixed_programs}개가 서로 다른 기본 어휘를 둘 이상 불렀습니다.")
    if source_only or unreadable:
        message += (f" 근거가 남지 않은 실행 {source_only}개·못 읽은 실행 {unreadable}개는 호출 수에 넣지 않고 "
                    "원문에 적힌 어휘만 `원문등장`에 셌습니다(함수 안쪽·반복 횟수 미상). 그만큼 호출 수는 하한입니다.")
    message += (" 조합안호출은 같은 프로그램에 있었다는 뜻이고, 의존참여호출은 다른 어휘와 실행 의존이 "
                "이어진 호출입니다. 함수·스크립트 행은 기본 어휘 호출과 겹치는 별도 층이라 더하면 중복입니다. "
                "근거실행의 run_id 는 [sense:sqlite] 나 실행 영수증에서 원문을 확인하는 열쇠입니다.")
    return {"items": items, "coverage": coverage, "message": message}
