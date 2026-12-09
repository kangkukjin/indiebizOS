"""폰에서 실패한 부작용 없는 액션은 허브(PC)에서 한 번 더 — 포기 대신 다른 몸(2026-12-09 폰 전수 실측)."""
import boot_paths  # noqa: F401
import ibl_engine


def _retry(monkeypatch, remote, *, side_effect=False, target=None, profile="phone"):
    monkeypatch.setenv("INDIEBIZ_PROFILE", profile)
    monkeypatch.setenv("INDIEBIZ_MAC_URL", "https://hub.test")
    sent = []
    monkeypatch.setattr(ibl_engine, "_forward_to_mac", lambda n, a, p, agent_id=None: sent.append((n, a)) or remote)
    out = ibl_engine._retry_on_hub_when_phone_failed(
        "sense", "stay", {"side_effect": side_effect}, {"query": "부산"}, "agent", target,
        {"success": False, "error": "curl_cffi 미설치"}, "curl_cffi 미설치")
    return out, sent


def test_failed_read_on_phone_is_answered_by_the_hub_and_says_so(monkeypatch):
    out, sent = _retry(monkeypatch, {"success": True, "items": [{"title": "숙소"}]})
    assert sent == [("sense", "stay")]
    assert out["items"] == [{"title": "숙소"}] and out["ran_on"] == "hub"
    assert "curl_cffi" in out["phone_error"]


def test_a_hub_that_ran_but_failed_answers_with_its_own_guidance(monkeypatch):
    out, _ = _retry(monkeypatch, {"success": False, "error": "limit 를 명시하세요", "diagnostic": {"partial": {"items": [1]}}})
    assert out["error"] == "limit 를 명시하세요" and out["ran_on"] == "hub" and "curl_cffi" in out["phone_error"]


def test_hub_failure_keeps_the_phone_error_and_reports_the_attempt(monkeypatch):
    out, _ = _retry(monkeypatch, {"error": "집 PC 위임 실패 (HTTP 530)", "mac_forward": True})
    assert out["error"] == "curl_cffi 미설치" and "530" in out["hub_retry"]["error"]


def test_the_phones_own_files_and_accounts_are_never_answered_by_the_hub(monkeypatch):
    monkeypatch.setenv("INDIEBIZ_PROFILE", "phone")
    monkeypatch.setenv("INDIEBIZ_MAC_URL", "https://hub.test")
    sent = []
    monkeypatch.setattr(ibl_engine, "_forward_to_mac", lambda *a, **k: sent.append(a) or {"success": True})
    for node in ("self", "others"):
        out = ibl_engine._retry_on_hub_when_phone_failed(
            node, "read", {}, {"path": "notes.txt"}, "agent", None, {"success": False, "error": "없음"}, "없음")
        assert out == {"success": False, "error": "없음"}
    assert sent == []


def test_no_second_run_for_side_effects_named_bodies_or_the_pc_itself(monkeypatch):
    for kwargs in ({"side_effect": True}, {"target": "폰2"}, {"profile": ""}):
        out, sent = _retry(monkeypatch, {"success": True}, **kwargs)
        assert sent == [] and out["error"] == "curl_cffi 미설치"


def test_hub_attempt_is_reported_even_when_the_phone_error_is_a_json_string(monkeypatch):
    import json
    monkeypatch.setenv("INDIEBIZ_PROFILE", "phone")
    monkeypatch.setenv("INDIEBIZ_MAC_URL", "https://hub.test")
    monkeypatch.setattr(ibl_engine, "_forward_to_mac", lambda *a, **k: {"error": "HTTP 530", "mac_forward": True})
    out = ibl_engine._retry_on_hub_when_phone_failed(
        "sense", "stay", {}, {}, "agent", None, json.dumps({"success": False, "error": "curl_cffi 미설치"}), "x")
    assert out["error"] == "curl_cffi 미설치" and out["hub_retry"]["error"] == "HTTP 530"



def test_the_hubs_execution_envelope_is_unwrapped_to_the_action_result(monkeypatch):
    out, _ = _retry(monkeypatch, {"success": True, "value": {"success": True, "items": [{"t": 1}]}})
    assert out["items"] == [{"t": 1}] and out["ran_on"] == "hub" and "value" not in out
