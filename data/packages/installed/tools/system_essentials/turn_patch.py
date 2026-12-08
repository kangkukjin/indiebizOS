"""[self:patch] — 이 턴이 정본에 남긴 변경의 현황·확정·되돌리기와, 주인이 시키지 않은 턴의 제안.

설계 정본: docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md §4.4~§4.6.

에이전트는 정본을 직접 고친다(파일 도구·네이티브 편집). 몸은 그 쓰기의 앞·뒤 내용을 턴 기록에 남긴다
(backend/base/turn_changes.py). 이 낱말은 그 기록을 읽고 닫는 네 가지 일만 한다.

  status   이 턴이 바꾼 것(정확히 아는 경로 / 턴이 열린 뒤 바뀐 그 밖의 경로), 보관된 시도본, 제안, 경로의 소유.
  apply    확정. 빌더 산출물을 맞추고, 각인(커밋)하고, 봉인 세대의 원천이 들었으면 세대 교체를 기다린다고 적는다.
           proposal_id·key 를 주면 그 제안·시도본을 이 턴의 변경으로 가져온다(확정은 그 다음 apply).
  discard  이 턴의 확정하지 않은 변경을 되돌린다. proposal_id·key 를 주면 그 제안·시도본을 버린다.
  propose  주인이 시키지 않은 턴이 프로그램 변경을 제안으로 남긴다. 정본은 무변경.

사본·그랜트·검사 영수증은 없다. 확정의 관문은 바깥 세션과 같은 커밋 훅 하나이고, 훅이 막으면 그 출력이
그대로 돌아온다 — 같은 턴 안에서 고치고 다시 apply 한다.
"""
import difflib
import importlib.util
import json
import os
import time
import uuid
from pathlib import Path

import derived_outputs
import turn_changes

_spec = importlib.util.spec_from_file_location(
    "essentials_file_io", Path(__file__).with_name("essentials_file_io.py"))
_file_io = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_file_io)

PROPOSALS = turn_changes.HOME + '/proposals'
_NO_REPO = {"success": False, "error": "정본 저장소를 찾지 못했습니다."}


def _sealed(relative):
    from program_boundary import sealed
    return sealed(relative)


def _carried(repo, relatives):
    """봉인 나무의 경로 가운데 세대에 실제로 실리는 것. 교체 통지(swap_notice)가 결말을 정할 때와 같은 함수다."""
    import swap_notice
    return swap_notice.carried(repo, relatives)


def _relative(repo, raw):
    """정본 기준 상대 경로. 절대 경로는 정본 안이어야 하고, 상대 경로는 정본 루트 기준이다."""
    from runtime_utils import expand_body_path
    text = expand_body_path(str(raw or "").strip())
    if not text:
        return None
    path = Path(text) if os.path.isabs(text) else Path(repo) / text
    try:
        relative = Path(os.path.abspath(path)).relative_to(Path(repo).resolve()).as_posix()
    except ValueError:
        try:
            relative = Path(os.path.realpath(path)).relative_to(Path(repo).resolve()).as_posix()
        except ValueError:
            return None
    return relative if relative and relative != '.' else None


def _paths(repo, ti):
    raw = ti.get("paths")
    raw = [raw] if isinstance(raw, str) else (raw if isinstance(raw, list) else [])
    out = []
    for item in raw:
        relative = _relative(repo, item)
        if relative is None:
            raise ValueError(f"정본 안의 경로가 아닙니다: {item}")
        out.append(relative)
    return out


def _kind(entry):
    if entry["pre"] is None:
        return "created"
    return "deleted" if entry["post"] is None else "modified"


def _proposal_file(repo, proposal_id):
    safe = "".join(ch for ch in str(proposal_id) if ch.isalnum() or ch in "_-")
    return Path(repo) / PROPOSALS / (safe + ".json") if safe else None


def _proposals(repo):
    folder = Path(repo) / PROPOSALS
    rows = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        try:
            rows.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return rows


def _proposed_content(repo, proposal):
    """제안을 지금 정본 내용에 얹은 결과 글. 얹을 수 없으면 ValueError."""
    target = Path(repo) / proposal["path"]
    if proposal.get("content") is not None:
        return proposal["content"]
    if not target.is_file():
        raise ValueError(f"대상 파일이 없어 old_string 교체 불가: {proposal['path']} (새 파일은 content 로)")
    current = target.read_text(encoding="utf-8")
    count = current.count(proposal["old_string"])
    if count == 0:   # 왜 안 맞았는지는 [self:edit] 와 같은 진단이 말한다(공백 차이·이미 적용됨·갈린 줄)
        raise ValueError(_sibling("fs_edit").miss_diagnosis(current, proposal["old_string"], proposal["new_string"])
                         + " (대조한 것은 지금 정본의 내용입니다.)")
    if count > 1:
        raise ValueError(f"old_string 이 {count}번 나와 모호합니다 — 주변 맥락을 더 포함하세요.")
    return current.replace(proposal["old_string"], proposal["new_string"], 1)


# ── status ────────────────────────────────────────────────────────────────

def _ownership(ti, repo):
    relative = _relative(repo, ti["path"])
    if relative is None:
        return {"success": False, "error": "정본 안의 경로가 필요합니다: " + str(ti["path"])}
    from program_boundary import owner_only, protected_reason
    target = str(Path(repo) / relative)
    refused = ti["_refusal"](target)
    item = {"path": relative, "protected": protected_reason(relative), "sealed": _sealed(relative),
            "owner_turn_only": owner_only(relative), "writable_now": refused is None}
    if refused:
        item["refusal"] = refused.removeprefix("Error:").strip()
    return {"success": True, "items": [item],
            "message": ("보호 목록 — 에이전트 턴이 고치지 않는다." if item["protected"] and refused else
                        "봉인 세대의 원천 — 고친 뒤 이 턴 안에 apply 로 확정해야 남고, 세대 교체로 운영에 오른다."
                        if item["sealed"] else "평소 파일 — 쓰면 바로 반영된다.")}


def op_status(ti):
    repo, turn = ti.get("_repo_root"), ti.get("_turn")
    if not repo:
        return _NO_REPO
    if ti.get("path"):
        return _ownership(ti, repo)
    if ti.get("key"):
        record = turn_changes.read(repo, ti["key"])
        if not record:
            return {"success": False, "error": f"그런 턴 기록이 없습니다: {ti['key']}"}
        return {"success": True, "items": [{
            "key": record["turn"], "request": record.get("request", ""), "agent": record.get("agent"),
            "kept_attempt": sorted(record.get("undone") or {}), "applied": sorted(record.get("applied") or {}),
            "commits": record.get("commits") or [], "swap": (record.get("swap") or {}).get("state"),
            "closed": (record.get("closed") or {}).get("outcome")}]}
    items, summary = [], []
    if turn is not None:
        found = turn_changes.delta(repo, turn.task)
        record = turn_changes.read(repo, turn.task) or {"exact": {}, "applied": {}}
        for relative, entry in sorted(found["exact"].items()):
            done = turn_changes.is_applied(record, relative)
            items.append({"path": relative, "owner": "this_turn", "change": _kind(entry), "sealed": _sealed(relative),
                          "state": "applied" if done else "unapplied",
                          **({"mixed": True} if relative in found["mixed"] else {})})
        for relative, (before, after) in sorted(found["other"].items()):
            items.append({"path": relative, "owner": "unknown", "sealed": _sealed(relative),
                          "change": "created" if before is None else ("deleted" if after is None else "modified")})
        mine = [i for i in items if i["owner"] == "this_turn"]
        pending = [i for i in mine if i["state"] == "unapplied"]
        summary.append(f"이 턴이 쓴 경로 {len(mine)}건(미확정 {len(pending)}건)")
        if any(i["sealed"] for i in pending):
            summary.append("미확정 가운데 봉인 세대의 원천은 턴이 끝날 때 되돌려진다 — 남기려면 apply")
        unknown = len(items) - len(mine)
        if unknown:
            summary.append(f"턴이 열린 뒤 바뀐 그 밖의 경로 {unknown}건(owner: unknown — 셸이 썼거나 다른 세션이 썼다. "
                           "이 턴의 것이면 apply·discard 에 paths 로 고른다)")
    else:
        summary.append("지금 호출은 에이전트 턴 밖이라 턴 기록이 없다")
    kept = turn_changes.kept(repo, agent=turn.agent if turn is not None else None)
    proposals = [{"proposal_id": row["id"], "path": row["path"], "reason": row.get("reason", ""),
                  "agent": row.get("agent"), "created_at": row.get("created_at")} for row in _proposals(repo)]
    waiting = [{"key": row["turn"], "paths": sorted((row.get("swap") or {}).get("paths") or {})}
               for row in turn_changes.awaiting_swap(repo)]
    if kept:
        summary.append(f"보관된 시도본 {len(kept)}건(apply 에 key 로 다시 꺼낸다)")
    if proposals:
        summary.append(f"제안 {len(proposals)}건(주인의 턴이 apply 에 proposal_id 로 가져온다)")
    if waiting:
        summary.append(f"세대 교체를 기다리는 확정 {len(waiting)}건")
    return {"success": True, "items": items, "kept_attempts": kept, "proposals": proposals,
            "awaiting_swap": waiting, "message": " · ".join(summary)}


# ── apply ─────────────────────────────────────────────────────────────────

def _owner_turn(ti, what):
    """확정·가져오기는 주인이 시킨 턴만 한다. 아니면 거절 봉투."""
    if ti.get("_turn") is None:
        return {"success": False, "error": f"{what}은(는) 에이전트 턴 안에서만 합니다."}
    if not ti.get("_user_origin"):
        return {"success": False, "error": (
            f"이 턴은 주인이 직접 시킨 턴이 아니어서 {what}을(를) 하지 않습니다. 프로그램 변경은 "
            '[self:patch]{op:"propose", path, old_string+new_string 또는 content, reason} 으로 남기세요.')}
    return None


def _take_proposal(ti, repo, turn):
    source = _proposal_file(repo, ti["proposal_id"])
    try:
        proposal = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError):
        return {"success": False, "error": f"그런 제안이 없습니다: {ti['proposal_id']} (op:status 에 목록)"}
    target = str(Path(repo) / proposal["path"])
    refused = ti["_refusal"](target)
    if refused:
        return {"success": False, "error": refused.removeprefix("Error:").strip()}
    try:
        content = _proposed_content(repo, proposal)
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return {"success": False, "error": f"제안을 지금 정본에 얹을 수 없습니다: {exc}"}
    refused = ti["_content_refusal"](target, content)
    if refused:
        return {"success": False, "error": refused.removeprefix("Error:").strip()}
    ti["_note_write"](target)
    with _file_io.file_lock(target):
        _file_io.atomic_write_text(target, content)
    source.unlink()
    return {"success": True, "taken": [proposal["path"]], "reason": proposal.get("reason", ""),
            "message": (f"제안 {proposal['id']} 을 이 턴의 변경으로 가져왔습니다: {proposal['path']}. "
                        '확인한 뒤 [self:patch]{op:"apply"} 로 확정하세요 — 확정하지 않으면 턴이 끝날 때 되돌려집니다.')}


def _take_attempt(ti, repo, turn):
    record = turn_changes.read(repo, ti["key"])
    if not record or not record.get("undone"):
        return {"success": False, "error": f"보관된 시도본이 없습니다: {ti['key']} (op:status 에 목록)"}
    for relative in sorted(record["undone"]):
        refused = ti["_refusal"](str(Path(repo) / relative))
        if refused:
            return {"success": False, "error": refused.removeprefix("Error:").strip()}
    result = turn_changes.reapply(repo, ti["key"], turn.task)
    return {"success": bool(result["restored"]), "taken": result["restored"], "skipped": result["skipped"],
            "message": (f"시도본 {len(result['restored'])}건을 이 턴의 변경으로 다시 꺼냈습니다. "
                        '확인한 뒤 [self:patch]{op:"apply"} 로 확정하세요.' if result["restored"] else
                        "꺼낸 것이 없습니다 — 그 사이 내용이 바뀐 경로는 건드리지 않습니다.")}


def op_apply(ti):
    repo, turn = ti.get("_repo_root"), ti.get("_turn")
    if not repo:
        return _NO_REPO
    refused = _owner_turn(ti, "확정(apply)")
    if refused:
        return refused
    if ti.get("proposal_id"):
        return _take_proposal(ti, repo, turn)
    if ti.get("key"):
        return _take_attempt(ti, repo, turn)

    # 1) 셸로 만든 것 등, 고른 경로를 이 턴의 변경으로 들인다(쓰기 관문은 같다).
    chosen = _paths(repo, ti)
    for relative in chosen:
        blocked = ti["_refusal"](str(Path(repo) / relative))
        if blocked:
            return {"success": False, "error": blocked.removeprefix("Error:").strip()}
    adopted = turn_changes.adopt(repo, turn.task, chosen) if chosen else []
    missed = [rel for rel in chosen if rel not in adopted
              and rel not in (turn_changes.read(repo, turn.task) or {}).get("exact", {})]
    if missed:
        return {"success": False, "error": "이 턴이 열린 뒤 바뀐 경로가 아닙니다: " + ", ".join(missed)}

    # 2) 기계 소유 파생물을 맞춘다. 빌더가 실패하면 고칠 것은 원천이다.
    built = derived_outputs.build(repo, turn.task)
    failed = [row for row in built["results"] if not row["passed"]]
    if failed:
        return {"success": False, "stage": "build", "builders": failed,
                "error": "빌더가 실패했습니다 — 아래 출력대로 원천을 고친 뒤 다시 apply 하세요. 정본의 변경은 그대로 있습니다.\n"
                         + "\n".join(f"[{row['builder']}]\n{row['detail']}" for row in failed)}

    record = turn_changes.read(repo, turn.task) or {}
    changed = sorted(rel for rel, entry in record.get("exact", {}).items() if entry["pre"] != entry["post"])
    pending = [rel for rel in changed if not turn_changes.is_applied(record, rel)]
    if not pending:
        other = len(turn_changes.delta(repo, turn.task)["other"])
        return {"success": False, "error": "이 턴에 확정할 변경이 없습니다." + (
            f" 턴이 열린 뒤 바뀐 그 밖의 경로가 {other}건 있습니다 — 이 턴이 셸로 만든 것이면 paths 로 고르세요(op:status 에 목록)."
            if other else "")}

    # 3) 각인. 남의 변경이 깔려 있거나 섞인 경로는 싣지 않는다(정본에는 그대로 남는다).
    commit_paths, left = turn_changes.commit_split(repo, turn.task, pending)
    commit = None
    if commit_paths:
        message = (ti.get("reason") or "").strip() or ("턴 변경 확정: " + (record.get("request") or "").strip()[:80])
        body_ops = _sibling("body_ops")
        done = body_ops.op_commit({"message": message, "paths": commit_paths}, trusted_root=repo)
        if not done.get("success"):
            return {"success": False, "stage": "commit", "paths": commit_paths,
                    "error": ("각인 관문이 막았습니다 — 아래 출력대로 고친 뒤 다시 apply 하세요. 정본의 변경은 그대로 있고 "
                              "아직 확정되지 않았습니다.\n" + str(done.get("message") or done.get("error") or ""))}
        commit = (done.get("items") or [{}])[0].get("커밋")

    # 4) 확정을 적는다. 세대에 실리는 경로가 들었으면 교체를 기다리는 턴으로 남긴다.
    #    봉인 나무 안이어도 세대에 실리지 않는 파일(시험 파일 등)은 교체가 없으므로 기다리지 않는다.
    sealed = [rel for rel in pending if _sealed(rel)]
    waited = _carried(repo, sealed)
    swap = ({"paths": {rel: turn_changes.content_sha256(repo, rel) for rel in waited}, "commit": commit}
            if waited else None)
    turn_changes.mark_applied(repo, turn.task, pending, commit=commit, swap=swap)
    parts = [f"확정 {len(pending)}건" + (f", 각인 {commit}" if commit else ", 각인 없음")]
    if left:
        parts.append(f"각인에서 뺀 경로 {len(left)}건(정본에는 남아 있다)")
    if waited:
        parts.append("봉인 세대의 원천이 들어 있다 — 이 턴이 끝나면 제어자가 세대를 교체하고(대개 1~2분, 그동안 접수가 잠깐 닫힌다) "
                     "결과가 이 대화에 통지로 온다. 지금 운영은 아직 옛 세대이므로 운영에서의 확인은 통지 뒤에 한다. "
                     "할 일이 남았으면 마저 하고 턴을 닫는다")
    else:
        parts.append("세대에 실리는 경로가 없다 — 세대 교체도 통지도 없다. 봉인 나무 밖의 변경은 쓴 때부터 반영돼 있으므로 "
                     "운영에서의 확인은 지금 이 턴에서 한다")
    return {"success": True, "applied": pending, "commit": commit, "uncommitted": left,
            "derived": built["adopted"], "awaiting_swap": bool(waited), "message": " · ".join(parts)}


def _sibling(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── discard ───────────────────────────────────────────────────────────────

def op_discard(ti):
    repo, turn = ti.get("_repo_root"), ti.get("_turn")
    if not repo:
        return _NO_REPO
    agent = turn.agent if turn is not None else None
    if ti.get("proposal_id"):
        source = _proposal_file(repo, ti["proposal_id"])
        try:
            proposal = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, ValueError, AttributeError):
            return {"success": False, "error": f"그런 제안이 없습니다: {ti['proposal_id']}"}
        if not ti.get("_user_origin") and proposal.get("agent") != agent:
            return {"success": False, "error": "이 제안을 버릴 수 있는 것은 주인의 턴과 제안한 에이전트입니다."}
        source.unlink()
        return {"success": True, "message": f"제안 {proposal['id']} 을 버렸습니다. 정본은 원래 무변경입니다."}
    if ti.get("key"):
        record = turn_changes.read(repo, ti["key"])
        if not record or not record.get("undone"):
            return {"success": False, "error": f"보관된 시도본이 없습니다: {ti['key']}"}
        if not ti.get("_user_origin") and record.get("agent") != agent:
            return {"success": False, "error": "이 시도본을 버릴 수 있는 것은 주인의 턴과 그 에이전트입니다."}
        count = turn_changes.forget(repo, ti["key"])
        return {"success": True, "message": f"시도본 {count}건을 버렸습니다. 정본은 이미 되돌려져 있습니다."}
    if turn is None:
        return {"success": False, "error": "되돌리기(discard)는 에이전트 턴 안에서만 합니다."}
    chosen = _paths(repo, ti)
    derived_outputs.fold(repo, turn.task)
    result = turn_changes.undo(repo, turn.task, other=chosen, only_unapplied=True)
    record = turn_changes.read(repo, turn.task) or {}
    kept = sorted(rel for rel, entry in record.get("exact", {}).items() if entry["pre"] != entry["post"])
    parts = [f"되돌린 경로 {len(result['restored'])}건"]
    if result["skipped"]:
        parts.append(f"건드리지 않은 경로 {len(result['skipped'])}건(남의 변경이 있다 — skipped 에 이유)")
    if kept:
        parts.append(f"확정한 변경 {len(kept)}건은 그대로다(다시 고치고 apply 하면 그 위에 덮인다)")
    return {"success": True, "restored": result["restored"], "skipped": result["skipped"],
            "message": " · ".join(parts)}


# ── propose ───────────────────────────────────────────────────────────────

def op_propose(ti):
    """주인이 시키지 않은 턴(예약·위임·자가점검)이 프로그램 변경을 제안으로 남긴다. 정본은 무변경."""
    repo, turn = ti.get("_repo_root"), ti.get("_turn")
    if not repo:
        return _NO_REPO
    reason = (ti.get("reason") or "").strip()
    content, old, new = ti.get("content"), ti.get("old_string"), ti.get("new_string")
    if not ti.get("path"):
        return {"success": False, "error": "대상 파일 경로(path)가 필요합니다."}
    if not reason:
        return {"success": False, "error": "reason(변경 근거)이 필요합니다 — 제안을 읽을 주인의 턴이 판단할 근거입니다."}
    if content is None and not (old is not None and new is not None):
        return {"success": False, "error": "변경 내용이 필요합니다: content(전체 내용) 또는 old_string+new_string(부분 교체)."}
    relative = _relative(repo, ti["path"])
    if relative is None:
        return {"success": False, "error": f"정본 안의 경로가 아닙니다: {ti['path']}"}
    target = str(Path(repo) / relative)
    from program_boundary import protected_reason
    if protected_reason(relative):
        return {"success": False, "error": (
            f"보호 목록의 경로입니다: {relative} ({protected_reason(relative)}). 제안으로도 받지 않습니다 — "
            "바깥 개발 세션의 몫입니다. 필요한 변경과 근거를 보고에 적으세요.")}
    if ti["_refusal"](target) is None:
        return {"success": False, "error": (
            "이 경로는 지금 이 턴이 직접 고칠 수 있습니다 — propose 대신 [self:edit]/[self:write] 로 고치고, "
            '봉인 세대의 원천이면 [self:patch]{op:"apply"} 로 확정하세요.')}
    proposal = {"id": time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:8], "path": relative,
                "reason": reason, "agent": turn.agent if turn is not None else None,
                "task": turn.task if turn is not None else None, "created_at": time.time(),
                "content": content, "old_string": None if content is not None else old,
                "new_string": None if content is not None else new}
    try:
        after = _proposed_content(repo, proposal)
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return {"success": False, "error": f"propose 실패: {exc}"}
    refused = ti["_content_refusal"](target, after)
    if refused:
        return {"success": False, "error": refused.removeprefix("Error:").strip()}
    try:
        before = Path(target).read_text(encoding="utf-8") if Path(target).is_file() else ""
    except (OSError, UnicodeDecodeError):
        before = ""
    diff = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                        "a/" + relative, "b/" + relative, n=3))
    destination = _proposal_file(repo, proposal["id"])
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(".tmp")
    temp.write_text(json.dumps(proposal, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, destination)
    return {"success": True, "proposal_id": proposal["id"], "target": relative,
            "diff": diff[:4000] + ("\n…(diff 잘림)" if len(diff) > 4000 else ""),
            "message": (f"제안을 남겼습니다({proposal['id']}). 정본은 무변경입니다. 주인이 시킨 턴이 "
                        f'[self:patch]{{op:"apply", proposal_id:"{proposal["id"]}"}} 로 가져다 확인하고 확정합니다.')}
