"""실물 매물 조사에서 글·품목·미확인 조건이 섞이지 않는지 확인한다."""
import boot_paths  # noqa: F401
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from ibl_callable_contract import checked_values
from ibl_v2_types import guard

DATA = Path(__file__).resolve().parents[1] / "data"
NAME = "매물대조"
ROW = {"시장": "가", "pid": 1, "title": "기기", "model_key": "X1"}


def run(**args):
    process = subprocess.run(
        [sys.executable, str(DATA / "scripts" / f"{NAME}.py")],
        input=json.dumps(args), capture_output=True, text=True, check=True,
    )
    return json.loads(process.stdout)


def test_listing_and_model_identity_and_guide():
    entry = yaml.safe_load((DATA / "scripts/registry.yaml").read_text(encoding="utf-8"))[NAME]
    assert entry["origin"] == "user" and entry["file"] == f"{NAME}.py"
    contract = entry["callable_contract"]
    args = {"이전": [ROW], "목록": [
        dict(ROW, pid="1"), ROW, dict(ROW, 시장="나"), dict(ROW, pid=2, model_key="X2"),
        dict(ROW, pid=3, model_key="X2"), dict(ROW, pid=4, model_key=None),
    ]}
    _, values = checked_values(contract, args)
    result = run(**values)
    guard(result, contract["result"], NAME)
    assert result["success"]
    assert [(r["새글"], r["새품목"]) for r in result["items"]] == [
        (False, False), (True, False), (True, True), (True, True), (True, None)]
    assert result["요약"]["새품목"] == 1 and result["요약"]["중복"] == 1
    assert result["요약"]["고유글"] == sum(result["요약"]["조사별글"].values()) == 5
    db = json.loads((DATA / "guide_db.json").read_text(encoding="utf-8"))
    guide = next(g for g in db["guides"] if g["id"] == "resale_survey")
    assert "script:" + NAME in guide["control_callables"]
    body = (DATA / "guides" / guide["file"]).read_text(encoding="utf-8")
    assert "## " + guide["control_brief_section"] in body


def test_latest_observation_changes_and_unknown_cost():
    first = run(목록=[dict(ROW, price=100)])
    changed = dict(ROW, price=90, 매입상한=100, 조사="접근실패", 근거="인증 화면", 다음확인="공개 목록")
    second = run(이전=first["items"], 목록=[changed])
    row = second["items"][0]
    assert row["상한여유"] is None and "price" in row["달라진칸"]
    assert second["요약"]["조사별글"]["접근실패"] == 1
    third = run(이전=first["items"] + second["items"], 목록=[dict(changed, 매입총액=110)])
    assert third["items"][0]["달라진칸"] == ["매입총액"]
    assert third["items"][0]["상한여유"] == -10


def test_reading_columns_are_kept_and_are_not_listing_changes():
    """명사 `동급`이 견주는 판독. 전에 안 읽은 글을 이번에 읽은 것은 글이 달라진 것이 아니다."""
    read = dict(ROW, 판본="A", 색="검정", 흠="쓴흔적", 부속="상자 없음")
    row = run(이전=[ROW], 목록=[read])["items"][0]
    assert [row[k] for k in ("판본", "색", "흠", "부속")] == ["A", "검정", "쓴흔적", "상자 없음"]
    assert row["달라진칸"] == [] and run(목록=[ROW])["items"][0]["판본"] == ""


@pytest.mark.parametrize("args", [
    {}, {"목록": [dict(ROW, 흠="조금 낡음")]}, {"목록": [], "오타": 1}, {"목록": [{}]}, {"목록": [ROW, dict(ROW, price=500)]},
    {"목록": [dict(ROW, 매입총액=True)]}, {"목록": [dict(ROW, 조사="거래확인")]},
    {"목록": [dict(ROW, 조사="조건부", 근거="상태 미확인")]},
])
def test_invalid_input_is_not_a_zero_count(args):
    result = run(**args)
    assert result["success"] is False and result["error"]
