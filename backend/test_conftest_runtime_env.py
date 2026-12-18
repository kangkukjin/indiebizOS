"""시험 세션이 라이브 워커·에이전트 턴의 신원 환경변수를 물려받지 않는지(2026-12-18, 에피소드 7685).

conftest 가 지우는 목록은 손으로 적은 것이라, 주입하는 쪽에 키가 늘면 새어 들어온다. 주입 자리 두 곳의
소스에서 키를 읽어 목록에 다 들었는지 맞춰 본다.
"""
import ast
import os
from pathlib import Path

BACKEND = Path(__file__).resolve().parent


def _function(path, name):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{path.name} 에 {name} 이 없다 — 주입 자리가 옮겨졌으면 이 시험도 옮길 것")


def _injected_keys(func):
    """env.update(KEY=…) 의 키워드와 env["KEY"] = … 의 첨자 가운데 INDIEBIZ 로 시작하는 이름."""
    keys = set()
    for node in ast.walk(func):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "update":
            keys.update(k.arg for k in node.keywords if k.arg and k.arg.startswith("INDIEBIZ"))
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            key = node.slice
            if isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value.startswith("INDIEBIZ"):
                keys.add(key.value)
    return keys


def _stripped():
    tree = ast.parse((BACKEND / "conftest.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "RUNTIME_IDENTITY_ENV" for t in node.targets):
            return set(ast.literal_eval(node.value))
    raise AssertionError("conftest.py 에 RUNTIME_IDENTITY_ENV 가 없다")


def test_every_injected_identity_key_is_stripped():
    injected = (_injected_keys(_function(BACKEND / "base" / "restart_process.py", "spawn"))
                | _injected_keys(_function(BACKEND / "providers" / "cli_provider.py", "_identity_env")))
    assert "INDIEBIZ_CODE_ROOT" in injected and "INDIEBIZOS_SITUATION" in injected  # 읽기 자체가 깨지지 않았는지
    assert injected - _stripped() == set()


def test_session_runs_outside_a_generation():
    import runtime_utils

    assert not any(key in os.environ for key in _stripped())
    assert not runtime_utils.in_generation()
    assert runtime_utils.get_code_root().resolve() == BACKEND.parent
