"""실행 중단·부분 보완·검수 장애가 전체 과제와 증거를 지우지 않는지 검증한다."""
import json
from pathlib import Path
from types import SimpleNamespace

import boot_paths  # noqa: F401
import pytest


@pytest.mark.parametrize("shift", [-2, 2])
def test_clock_shift_does_not_cancel_live_completion_channel(tmp_path, monkeypatch, shift):
    import completion_lease as lease
    from common.completion_contract import owner_alive, process_identity
    from restart_process import identity
    import os
    osx = pytest.importorskip("psutil._psosx", exc_type=ImportError)
    if not hasattr(osx, "INIT_BOOT_TIME"):
        pytest.skip("시계 보정 없는 psutil")
    monkeypatch.setenv("INDIEBIZ_BASE_PATH", str(tmp_path))
    token = lease.create_channel()
    before = process_identity()
    monkeypatch.setattr(osx, "INIT_BOOT_TIME", osx.boot_time() + shift)
    assert owner_alive(before) is True
    assert identity(os.getpid()) == before
    assert not lease.channel_cancelled(token)
    assert owner_alive({**before, "born": before["born"] - 10}) is False
    lease.cancel_channel(token)
    assert lease.channel_cancelled(token)


def test_image_evaluation_keeps_ready_primary_and_rejects_unready_cache(monkeypatch):
    import model_resolver as mr
    mr.clear_provider_cache()
    primary = {"provider": "test", "model": "vision", "api_key": "", "input_modalities": ["image"]}
    unavailable = {"provider": "missing-cli", "model": "vision", "api_key": "", "input_modalities": ["image"]}
    monkeypatch.setattr(mr, "resolve", lambda *a: primary)
    monkeypatch.setattr(mr, "resolve_vision", lambda: unavailable)
    calls = []
    ready = SimpleNamespace(is_ready=True)
    def create(provider, **kw):
        calls.append(provider)
        return ready if provider == "test" else SimpleNamespace(is_ready=False)
    monkeypatch.setattr("providers.create_initialized_provider", create)
    try:
        assert mr.get_image_evaluation_provider()[0] is ready
        assert calls == ["test"]
        ready.is_ready = False
        assert mr.get_image_evaluation_provider()[0] is None
        assert not mr._provider_cache
    finally:
        mr.clear_provider_cache()


def test_visual_evaluation_never_falls_back_to_text_without_images(monkeypatch):
    import consciousness_agent as agent
    monkeypatch.setattr("model_resolver.get_image_evaluation_provider", lambda *a: (None, {}))
    monkeypatch.setattr(agent, "_resolve_oneshot_provider", lambda *a: pytest.fail("텍스트 폴백"))
    with pytest.raises(RuntimeError, match="이미지 평가"):
        agent.system_ai_call("judge", images=[{"base64": "abc"}], role="evaluate")


def test_test_helper_preserves_failure_details_and_timeout(tmp_path, monkeypatch, capsys):
    import importlib.util
    import subprocess
    spec = importlib.util.spec_from_file_location("test_helper_script", Path(__file__).parents[1] / "data/scripts/시험.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    (tmp_path / "test_failure.py").write_text("pass")
    monkeypatch.setattr(module, "_args", lambda: {"files": ["test_failure.py"]})
    output = "assert expected == actual\n" + "large output\n" * 1000 + "ACTUAL ERROR"
    monkeypatch.setattr(module, "_run", lambda *a: ({"failed": 1, "passed": 0, "errors": 0}, ["test_failure"], 1, output))
    module.main()
    item = json.loads(capsys.readouterr().out)["items"][0]
    assert not item["ok"] and "ACTUAL ERROR" in item["output"] and "assert expected" in item["output"]
    assert Path(item["output_path"]).read_text() == output
    def timeout(*a):
        raise subprocess.TimeoutExpired("pytest", 1, output=b"test diagnostic")
    monkeypatch.setattr(module, "_run", timeout)
    module.main()
    item = json.loads(capsys.readouterr().out)["items"][0]
    assert "test diagnostic" in Path(item["output_path"]).read_text()


def test_image_evaluation_falls_back_to_ready_visual_provider(monkeypatch):
    import model_resolver as mr
    primary = {"provider": "test", "model": "primary", "input_modalities": ["image"]}
    fallback = {"provider": "test", "model": "fallback", "input_modalities": ["image"]}
    monkeypatch.setattr(mr, "resolve", lambda *a: primary)
    monkeypatch.setattr(mr, "resolve_vision", lambda: fallback)
    calls = []
    provider = object()
    def create(descriptor, **kw):
        calls.append(descriptor["model"])
        return None if descriptor is primary else provider
    monkeypatch.setattr(mr, "_provider_from_desc", create)
    assert mr.get_image_evaluation_provider() == (provider, fallback)
    assert calls == ["primary", "fallback"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
