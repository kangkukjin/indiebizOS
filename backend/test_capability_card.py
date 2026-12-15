"""느린 PC에서도 기능 명함 한 장이 백엔드 응답을 막지 않아야 한다."""
import asyncio
import hashlib
import json
import threading

import boot_paths  # noqa: F401
import api_nodes
import capability_card as card
import vocabulary_state as vs


def test_card_uses_one_inventory_and_one_decision_per_action(monkeypatch, tmp_path):
    nodes = {
        "self": {"always_on": True, "actions": {"core": {}}},
        "sense": {"actions": {
            "one": {"description": "읽기", "group": "g", "ops": {"values": {"a": {}, "b": {}}}},
            "two": {},
            "off": {"group": "g"},
        }},
        "limbs": {"actions": {"off": {}}},
    }
    scans, checks = [], []
    location = vs._location_root
    monkeypatch.setattr(vs, "_location_root", lambda r, k: scans.append(k) or location(r, k))
    monkeypatch.setattr(vs, "_SCOPE_WINDOW_S", 0.0)
    monkeypatch.setattr(card, "in_generation", lambda: False)
    monkeypatch.setattr(card, "_registry", lambda: {"nodes": nodes})

    def eligible(node, action, cfg):
        vs.inventory(tmp_path)
        checks.append((node, action))
        return action != "off"

    monkeypatch.setattr(card, "self_can_run", eligible)
    expected = [{"act": "sense:one", "desc": "읽기", "ops": ["a", "b"]},
                {"act": "sense:two", "desc": ""}]
    digest = hashlib.sha256(json.dumps(expected, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]
    for request, detail in enumerate(("summary", "full"), 1):
        checks.clear()
        result = card.build_card(detail)
        assert scans.count("installed") == request
        assert checks == [("sense", "one"), ("sense", "two"), ("sense", "off"), ("limbs", "off")]
        assert result["dictionary_hash"] == digest
        assert result["action_count"] == 2
        assert result["standard"]["core_nodes"] == ["self"]
        content = {"groups": {"g": 1, "-": 1}} if detail == "summary" else {"actions": expected}
        assert result["capabilities"] == [{"node": "sense", "desc": "", "count": 2, **content}]


def test_card_io_runs_off_event_loop(monkeypatch):
    def build(detail):
        return detail, threading.get_ident()

    monkeypatch.setattr(card, "build_card", build)
    detail, thread = asyncio.run(api_nodes.capability_card("summary"))
    assert detail == "summary"
    assert thread != threading.get_ident()


def test_sealed_card_rechecks_activation_without_rescanning_packages(monkeypatch, tmp_path):
    import ibl_registry as registry
    import runtime_utils

    path = tmp_path / "ibl_nodes.yaml"
    path.write_text(json.dumps({"nodes": {"sense": {"actions": {
        "one": {}, "two": {}, "secret": {"prompt_hidden": True},
        "stub": {"router": "stub"}, "mobile": {"runs_on": "phone_only"},
    }}}}))
    monkeypatch.setattr(card, "in_generation", lambda: True)
    monkeypatch.setattr(runtime_utils, "detect_body", lambda: {"profile": "pc"})
    monkeypatch.setattr(registry, "_nodes_path", path)
    monkeypatch.setattr(registry, "_nodes", None)
    monkeypatch.setattr(registry, "_nodes_revision", None)
    monkeypatch.setattr(registry, "_pruned_foreign", {})
    monkeypatch.setattr(vs, "_SCOPE_WINDOW_S", 0.0)
    scans = []
    location = vs._location_root
    monkeypatch.setattr(vs, "_location_root", lambda r, k: scans.append(k) or location(r, k))
    revision = 1
    monkeypatch.setattr(vs, "revision", lambda: revision)

    def installed(node, action, cfg):
        vs.inventory(tmp_path)
        if action == "two" and revision == 2:
            return "sleeping"

    monkeypatch.setattr(vs, "action_reason", installed)
    first = card.build_card("summary")
    assert first["action_count"] == 2
    assert card.build_card()["dictionary_hash"] == first["dictionary_hash"]
    assert scans == ["installed"]
    revision = 2
    second = card.build_card()
    assert second["capabilities"][0]["actions"] == [{"act": "sense:one", "desc": ""}]
    assert second["dictionary_hash"] != first["dictionary_hash"]
    assert scans == ["installed"] * 2
    revision = 3
    assert card.build_card("summary")["dictionary_hash"] == first["dictionary_hash"]
    assert scans == ["installed"] * 3
