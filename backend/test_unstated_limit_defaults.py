"""개수를 적지 않은 호출은 거절로 끝나지 않는다 (2026-12-24).

기본 개수에 닿은 결과를 '덜 읽은 원천'으로 적던 낱말은 limit 없는 첫 호출을 모두 거절로 만들었다
(운영에서 `[sense:place]{query:"카페"}`·`[sense:sqlite]{query:"select …"}`·`[self:file_find]{pattern:"*.db"}` 가
그랬다). 셸의 sqlite3·find 에는 없는 문턱이라 실행자는 한 번 거절당하고 다시 부르거나 셸로 갔다.

- 검색, 최근·쪽 단위 목록: 선언한 기본 개수를 채운 것은 그 낱말이 약속한 선택이다.
- 열거(SQL 조회, 파일 찾기): 적지 않으면 전부다. 남는 경계는 자원 상한뿐이다.
- 통째를 물은 것(문서, 지명한 저자의 논문)과 자원 상한은 전처럼 덜 읽으면 거절한다.
"""
import ast
import importlib.util
import json
import sqlite3
from pathlib import Path

import boot_paths  # noqa: F401
import pytest
from common.currency import bounded_selection
from tool_context import ToolContext

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "data/packages/installed/tools"
ESS = TOOLS / "system_essentials"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"_unstated_{name}", ESS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _scope(marker):
    return marker["truncations"][0]["scope"]


def test_a_declared_default_count_is_a_selection_and_a_clamp_is_not():
    assert _scope(bounded_selection(None, 15, 15, True, declared_default=True)) == "selection"
    assert _scope(bounded_selection(15, 15, 15, True, declared_default=True)) == "selection"
    # 깎인 요청과 못 채운 결과는 선언이 있어도 덜 읽은 것이다.
    assert _scope(bounded_selection(500, 45, 45, True, declared_default=True)) == "source"
    assert _scope(bounded_selection(None, 15, 9, True, declared_default=True)) == "source"
    # 선언하지 않은 생산자의 기본 상한은 전처럼 덜 읽은 원천이다.
    assert _scope(bounded_selection(None, 200, 200, True)) == "source"
    assert bounded_selection(None, 15, 15, False, declared_default=True) == {}


def test_the_engine_takes_a_declared_default_and_still_refuses_an_unread_source():
    """실행기 경계까지: 선택 표식이 붙은 결과는 값이 되고, 덜 읽은 원천은 전처럼 거절된다."""
    from ibl_v2_adapters import decode_envelope
    from ibl_v2_ir import Fault
    adapter = {"protocol": "legacy-envelope", "value_path": "/items"}
    rows = [{"name": f"카페{i}"} for i in range(15)]
    searched = {"items": rows, "total": 45, "truncated": True,
                **bounded_selection(None, 15, 15, True, declared_default=True)}
    value, evidence = decode_envelope(searched, adapter)
    assert len(value) == 15 and evidence["bounded"][0]["reason"] == "limit"
    clamped = {"items": rows, "total": 45, "truncated": True,
               **bounded_selection(500, 15, 15, True, declared_default=True)}
    with pytest.raises(Fault) as refused:
        decode_envelope(clamped, adapter)
    assert refused.value.code == "PARTIAL_SOURCE"


# 생산자마다 (선언한 기본 개수로 부르는 곳, 그 밖). 새 생산자는 여기에 어느 쪽인지 적어야 한다 —
# 적지 않은 개수가 선택인지 덜 읽은 것인지는 낱말이 무엇을 약속하는지에 달려 있어 한곳에서 정할 수 없다.
PRODUCERS = {
    "blog/handler.py": (1, 0),                              # 글 목록의 한 쪽
    "finance-record/handler.py": (0, 1),                    # 적은 limit 만 이 길로 온다
    "freelance-services/tool_freelance.py": (2, 0),         # 서비스·전문가 검색
    "investment/handler.py": (0, 1),                        # 줄인 시세 표본 — 표본 위 계산은 틀린 답이 된다
    "location-services/tool_place.py": (1, 0),              # 장소 검색
    "location-services/tool_stay.py": (2, 0),               # 숙소 검색
    "media_producer/render_artifact.py": (0, 1),            # 문서의 쪽 — 통째를 물은 것
    "photo-manager/photo_db.py": (1, 0),                    # 사진 목록의 한 쪽
    "real-estate/realty_molit_common.py": (0, 1),           # 달마다의 자원 상한
    "shopping-assistant/tool_used.py": (1, 2),              # 당근 검색 / 번개·중고나라는 실효 개수를 넘긴다
    "study/handler.py": (0, 1),                             # 지명한 저자의 논문 전부
    "system_essentials/body_ops.py": (1, 1),                # 최근 종료 목록 / git·사건 조회의 상한
    "system_essentials/doc_read_extra.py": (0, 1),          # 문서의 블록 — 통째를 물은 것
    "system_essentials/docx_edit_ops.py": (0, 1),
    "system_essentials/office_ops.py": (0, 1),
    "system_essentials/sqlite_ops.py": (0, 1),              # 한 번에 읽는 행의 자원 상한
}


def test_every_producer_says_what_an_unstated_count_means():
    seen = {}
    for path in sorted(TOOLS.rglob("*.py")):
        if "bounded_selection" not in path.read_text(encoding="utf-8", errors="replace"):
            continue
        declared = other = 0
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            callee = getattr(node, "func", None)
            if isinstance(node, ast.Call) and getattr(callee, "id", getattr(callee, "attr", None)) == "bounded_selection":
                flag = next((k.value for k in node.keywords if k.arg == "declared_default"), None)
                if isinstance(flag, ast.Constant) and flag.value is True:
                    declared += 1
                else:
                    other += 1
        if declared or other:
            seen[str(path.relative_to(TOOLS))] = (declared, other)
    assert seen == PRODUCERS


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "rows.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE samples (t INTEGER, b INTEGER)")
    conn.executemany("INSERT INTO samples VALUES (?, ?)", [(i, i * 3) for i in range(1609)])
    conn.commit()
    conn.close()
    return str(path)


def test_a_query_without_a_limit_reads_every_row(db):
    S = _load("sqlite_ops")
    full = S.op_query({"path": db, "query": "select t, b from samples order by t"})
    assert full["success"] and full["count"] == 1609 and "truncations" not in full and "truncated" not in full
    # 적은 limit 은 앞에서 그만큼 고른 것이고, 그렇다고 말한다.
    part = S.op_query({"path": db, "query": "select t from samples order by t", "limit": 200})
    assert part["count"] == 200 and _scope(part) == "selection"


def test_the_row_ceiling_is_still_an_incomplete_read(db, monkeypatch):
    S = _load("sqlite_ops")
    monkeypatch.setattr(S, "LIMIT_MAX", 1000)
    out = S.op_query({"path": db, "query": "select t from samples"})
    assert out["count"] == 1000 and _scope(out) == "source"
    assert out["truncations"][0]["reason"] == "limit_max" and "OFFSET" in out["warning"]


def test_a_find_without_a_limit_returns_every_match(tmp_path):
    for i in range(260):
        (tmp_path / f"f{i:03d}.db").write_text("x")
    fs = _load("handler")
    call = lambda **args: json.loads(fs.execute({"path": str(tmp_path), "pattern": "*.db", **args},
                                                ToolContext(str(tmp_path), "glob_files")))
    full = call()
    assert full["total"] == 260 and len(full["items"]) == 260
    assert full["total_complete"] is True and full["truncated"] is False and full["truncations"] == []
    part = call(limit=10)
    assert len(part["items"]) == 10 and part["truncations"][0]["scope"] == "selection"


def test_a_grep_without_a_limit_gives_its_declared_sample(tmp_path):
    (tmp_path / "a.txt").write_text("".join(f"needle {i}\n" for i in range(150)), encoding="utf-8")
    grep = _load("fs_grep")
    out = json.loads(grep.run({"path": str(tmp_path), "pattern": "needle"}, str(tmp_path)))
    # 전체 수(total)는 전수 계수가 되는 경로에서만 정확하다. 더 있다는 것은 어느 경로에서나 truncated 가 말한다.
    assert len(out["items"]) == 100 and out["total"] >= 100 and out["truncated"] is True
    assert [cut["scope"] for cut in out["truncations"]] == ["selection"]
    # 최댓값을 넘긴 요청은 깎인 것이라 여전히 덜 읽은 원천이다.
    (tmp_path / "b.txt").write_text("".join(f"n{i}\n" for i in range(2100)), encoding="utf-8")
    over = json.loads(grep.run({"path": str(tmp_path / "b.txt"), "pattern": "^n", "limit": 5000}, str(tmp_path)))
    assert over["truncations"][0]["scope"] == "source"
