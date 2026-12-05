"""재판정·표본·복구 정보가 생산자에서 소비자까지 뜻을 보존한다."""
import boot_paths  # noqa: F401
import asyncio
import json
import shutil
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from ibl_v2_adapters import decode_envelope
from ibl_v2_ir import Fault


@pytest.mark.parametrize("reverse", [False, True])
def test_mixed_pipeline_never_promotes_unjudged(reverse):
    from agent_pipeline import _quality_of_result
    steps = [
        {"criteria_verdict": "pass_after_retry", "criteria_feedback": "앞 단계"},
        {"criteria_verdict": "unjudged", "_criteria_retried": True,
         "criteria_feedback": "뒤 단계 근거 없음"},
    ]
    if reverse:
        steps.reverse()
    assert _quality_of_result({"criteria_steps": [{**row, "verdict": row["criteria_verdict"]} for row in steps]}) == ("unjudged", "뒤 단계 근거 없음")
    assert _quality_of_result({"_criteria_retried": True}) == (None, None)
    assert _quality_of_result({"final_result": json.dumps(steps)}) == (None, None)


@pytest.mark.parametrize("op,params", [
    ("changes", {}), ("log", {}), ("file", {"path": "backend/new/mod.py"}),
    ("diff", {}), ("writes", {}), ("trajectory", {"run_id": "fixture"}),
])
def test_body_limit_is_selection_through_adapter(monkeypatch, op, params):
    from test_body_vocab import _load, _make_repo
    import episode_logger
    body = _load()
    root = Path(_make_repo())
    monkeypatch.setattr(body, "_repo_root", lambda: str(root))
    monkeypatch.setattr(body, "_join_episode_requests", lambda *a: None)
    monkeypatch.setattr(episode_logger, "get_trajectory", lambda **kw: [
        {"event_seq": i} for i in range(4)
    ])
    try:
        (root / "readme.md").write_text("changed\n")
        (root / "backend/new/mod.py").write_text("changed\n")
        (root / "data").mkdir()
        (root / "data/write_ledger.jsonl").write_text("\n".join(
            json.dumps({"ts": datetime.now().isoformat(), "path": f"outputs/{i}"})
            for i in range(3)
        ))
        result = getattr(body, f"op_{op}")({**params, "limit": 1})
        assert result["success"] and result["truncated"]
        assert result["total"] > len(result["items"]) == 1
        value, evidence = decode_envelope(result, {"value_path": "/items"})
        assert value == result["items"]
        assert evidence["markers"]["truncations"][0]["scope"] == "selection"
        whole = getattr(body, f"op_{op}")({**params, "limit": 1000})
        assert not whole["truncated"]
        assert not whole.get("truncations")
    finally:
        shutil.rmtree(root)


@pytest.mark.parametrize("extra", [
    {}, {"truncations": [{"scope": "source"}]},
    {"truncations": [{"scope": "selection"}], "rows_dropped": 1},
])
def test_real_source_loss_still_fails(extra):
    with pytest.raises(Fault) as caught:
        decode_envelope({"success": True, "items": [1], "truncated": True, **extra}, {})
    assert caught.value.code == "PARTIAL_SOURCE"


def test_browser_recovery_survives_error_boundary(monkeypatch, tmp_path):
    from test_episode4023_repairs import load, PACKAGES
    monkeypatch.syspath_prepend(str(PACKAGES / "browser-action"))
    browser = load("browser-action/browser_interact.py")
    monkeypatch.setattr(browser, "check_stale_ref", lambda *a: None)
    monkeypatch.setattr(browser, "find_locator", AsyncMock(return_value=None))
    session = SimpleNamespace(get_ref=lambda ref: {"role": "button", "name": "closed menu"})
    locator, error = asyncio.run(browser._resolve_locator(session, object(), {"ref": "e55"}))
    assert locator is None
    with pytest.raises(Fault) as caught:
        decode_envelope(error, {})
    assert caught.value.code == "TOOL"
    assert caught.value.details["error_code"] == "REF_NOT_RESOLVED"
    assert caught.value.details["recovery"] == error["recovery"]
    import model_result_view as view
    from supervision_store import TurnStore
    monkeypatch.setattr(view, "evidence_store", lambda: TurnStore(tmp_path / "results"))
    displayed = view.project_v2_result({"edition": 2, "success": False, "error": caught.value.view()})
    assert displayed["error"]["details"]["recovery"] == error["recovery"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
