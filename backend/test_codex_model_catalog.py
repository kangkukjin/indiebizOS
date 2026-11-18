"""Codex 카탈로그 → 설정 선택값 → CLI 인자의 연결을 검증한다."""
import boot_paths  # noqa: F401
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.mark.parametrize("root", ["/Applications", "/fixture-home/Applications"])
@pytest.mark.parametrize("relative", [
    "codex-cli/CodexCLI.app/Contents/MacOS/codex", "codex",
])
def test_gui_launch_finds_desktop_cli_without_shell_path(monkeypatch, root, relative):
    from pathlib import Path
    from common import platform_utils
    from providers.codex import find_codex_binary

    expected = f"{root}/ChatGPT.app/Contents/Resources/{relative}"
    monkeypatch.setattr(Path, "home", lambda: Path("/fixture-home"))
    monkeypatch.setattr(platform_utils.shutil, "which", lambda name: None)
    monkeypatch.setattr(platform_utils.os.path, "isfile", lambda path: path == expected)
    assert find_codex_binary() == expected


def test_codex_shell_path_takes_priority_and_missing_cli_returns_none(monkeypatch):
    from common import platform_utils
    from providers.codex import find_codex_binary

    monkeypatch.setattr(platform_utils.shutil, "which", lambda name: "/custom/codex")
    assert find_codex_binary() == "/custom/codex"
    monkeypatch.setattr(platform_utils.shutil, "which", lambda name: None)
    monkeypatch.setattr(platform_utils.os.path, "isfile", lambda path: False)
    assert find_codex_binary() is None


def test_catalog_selection_reaches_cli(monkeypatch, tmp_path):
    import api_config_tiers
    from providers.codex import CodexProvider

    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    cache = tmp_path / "models_cache.json"
    cache.write_text(json.dumps({"models": [
        {"slug": "gpt-6-astra", "display_name": "GPT-6-Astra", "visibility": "list",
         "supported_reasoning_levels": [{"effort": "high"}, {"effort": "ultra"}],
         "internal_instructions": "must not be returned"},
        {"slug": "hidden-model", "visibility": "hide"},
    ]}))
    app = FastAPI()
    app.include_router(api_config_tiers.router)
    with TestClient(app) as client:
        response = client.get("/codex/models")
        assert response.status_code == 200
        assert response.json() == {"items": [{"slug": "gpt-6-astra",
            "display_name": "GPT-6-Astra", "reasoning_efforts": ["high", "ultra"]}],
            "families": [{"alias": "astra", "slug": "gpt-6-astra",
            "display_name": "GPT-6-Astra", "reasoning_efforts": ["high", "ultra"]}]}
        item = response.json()["items"][0]
        for effort in item["reasoning_efforts"]:
            provider = CodexProvider(api_key="", model=f'{item["slug"]}:{effort}', system_prompt="")
            provider._binary_path = "/fake/codex"
            command = provider._build_command(stream=True)
            assert command[command.index("-m") + 1] == item["slug"]
            assert f'model_reasoning_effort="{effort}"' in command
        # 직접 입력한 표시명도 모델 ID로 전달한다. fresh/resume 모두 같은 경계다.
        for selector in ("GPT-6-Astra", " GPT-6-Astra : HIGH ", "gPt-6-AsTrA:ultra"):
            provider = CodexProvider(api_key="", model=selector, system_prompt="")
            provider._binary_path = "/fake/codex"
            for session in (None, "existing-session"):
                command = provider._build_command(stream=True, resume_session_id=session)
                assert command[command.index("-m") + 1] == item["slug"]
                if ":" in selector:
                    effort = selector.rsplit(":", 1)[1].strip().lower()
                    assert f'model_reasoning_effort="{effort}"' in command
        # 표시명과 ID가 대소문자 외에도 다른 모델, 미등록 사용자 ID를 구별한다.
        from providers.codex import canonical_model_slug
        assert canonical_model_slug("My-Custom-ID") == "My-Custom-ID"
        cache.write_text(json.dumps({"models": [{"slug": "model-id", "visibility": "list",
                                                 "display_name": "Friendly Model"}]}))
        assert canonical_model_slug("friendly model") == "model-id"
        # 다음 조회에서 새 카탈로그를 읽는다(서버 재기동 불필요).
        cache.write_text('{"models": []}')
        assert client.get("/codex/models").json() == {"items": [], "families": []}


@pytest.mark.parametrize("content", [None, "invalid", "null", "[]", '{"models": null}',
                                    '{"models": [null, {}, {"slug": "x", "visibility": "hide"}]}'])
def test_missing_or_invalid_catalog_keeps_manual_input_available(monkeypatch, tmp_path, content):
    from providers.codex import list_available_models

    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    if content is not None:
        (tmp_path / "models_cache.json").write_text(content)
    assert list_available_models() == []


def _family_catalog(*extra):
    return json.dumps({"models": [
        {"slug": "gpt-6-astra", "display_name": "GPT-6-Astra", "visibility": "list", "priority": 6,
         "supported_reasoning_levels": [{"effort": "medium"}], "input_modalities": ["text"]},
        {"slug": "gpt-6.2-sol", "display_name": "GPT-6.2-Sol", "visibility": "list", "priority": 1,
         "supported_reasoning_levels": [{"effort": "low"}]},
        {"slug": "gpt-6.2-astra", "display_name": "GPT-6.2-Astra", "visibility": "list", "priority": 2,
         "supported_reasoning_levels": [{"effort": "high"}], "input_modalities": ["text", "image"]},
        # 숨긴 모델은 순위가 앞서도 별칭의 대상이 아니다. 버전·날짜로 끝나는 이름은 계열이 아니다.
        {"slug": "gpt-9-astra", "visibility": "hide", "priority": 0},
        {"slug": "gpt-5.5", "display_name": "GPT-5.5", "visibility": "list", "priority": 9},
        *extra,
    ]})


def test_family_alias_follows_the_newest_model_of_the_family(monkeypatch, tmp_path):
    """`astra` 는 claude_code 의 `opus` 처럼 판 이름 없이 그 계열의 최신을 가리킨다."""
    import model_resolver as mr
    from providers import codex
    from providers.codex import CodexProvider, canonical_model_slug, list_model_families

    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    cache = tmp_path / "models_cache.json"
    cache.write_text(_family_catalog())

    def command_model(selector):
        provider = CodexProvider(api_key="", model=selector, system_prompt="")
        provider._binary_path = "/fake/codex"
        command = provider._build_command(stream=True)
        return command[command.index("-m") + 1], command

    assert [(f["alias"], f["slug"]) for f in list_model_families()] == [
        ("sol", "gpt-6.2-sol"), ("astra", "gpt-6.2-astra")]
    slug, command = command_model(" Astra : HIGH ")
    assert slug == "gpt-6.2-astra" and 'model_reasoning_effort="high"' in command
    assert command_model("astra")[0] == "gpt-6.2-astra"
    # 판 이름을 적으면 그 판에 고정된다. 모르는 이름은 건드리지 않는다.
    assert command_model("gpt-6-astra:medium")[0] == "gpt-6-astra"
    assert canonical_model_slug("nova") == "nova" and canonical_model_slug("5.5") == "5.5"
    # 능력 조회도 별칭이 가리키는 판을 본다 — 관측표에 없는 새 판이어도 Codex 공시를 따른다.
    assert mr.image_input_support({"provider": "codex", "model": "astra:high"}) is True
    assert mr.image_input_support({"provider": "codex", "model": "gpt-6-astra"}) is False

    # 새 판이 카탈로그에 오르면 설정·재기동 없이 다음 호출부터 따라간다.
    cache.write_text(_family_catalog(
        {"slug": "gpt-7-astra", "display_name": "GPT-7-Astra", "visibility": "list", "priority": 1.5}))
    assert command_model("astra:high")[0] == "gpt-7-astra"
    assert command_model("gpt-6.2-astra")[0] == "gpt-6.2-astra"

    # Codex 가 캐시를 다시 쓰는 순간에 읽혀도 별칭이 '없는 모델'로 흘러가지 않는다.
    cache.write_text('{"models": [{"slug": "gpt-7-as')
    assert command_model("astra")[0] == "gpt-7-astra"
    cache.unlink()
    assert command_model("astra")[0] == "gpt-7-astra"
    codex._LAST_GOOD_CATALOG.clear()
    assert command_model("astra")[0] == "astra"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
