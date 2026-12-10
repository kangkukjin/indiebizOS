"""관용구 노출 지렛대 1~4 (2026-09-09) 관문.

1 자족형 서명 개정(--resign) · 2 '언제'=입력 모양(선정집 데이터) · 3 생산자별 용례(선정집 examples 검증) ·
4 어휘 목록 병기(잎 액션 줄 아래 `↳ 관용구`)와 expose_idioms=False 가 둘 다 지우는 스위치.
"""
import json
import sys
from pathlib import Path

import pytest
import boot_paths  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

OLD = ('$대상 = [table:take]{n: "${개수}"}\n'
       '$return = $대상 >> [table:each]{keep: ["파일", "줄번호"], limit: "${개수}", collect: true, on_error: "keep"} {\n'
       "  [self:read]{path: '$it.파일', start_line: $it.줄번호, limit: ${줄수}}\n}")
NEW = OLD.replace('$대상 = [table:take]', '$대상 = $위치 >> [table:take]')
WHEN = "파일·줄번호 열이 있는 위치 목록의 앞 개수곳을 각 줄번호부터 줄수만큼 읽어 위치·본문·실패를 모을 때."


def test_anchor_is_last_leaf_action_and_ignores_fn_and_blocks():
    from ibl_access import _anchor_action
    assert _anchor_action(NEW) == "self:read"
    assert _anchor_action('$합 = $a & $b >> [table:union] >> [table:dedup]{by: "k"}; '
                          '$return = $합 >> [self:write]{path: "x", format: "json"}') == "self:write"
    assert _anchor_action('[fn:다른것]{} >> [if: empty($items)]{[self:grep]{pattern: "x"}}') == "self:grep"
    assert _anchor_action("") == ""


def _fixture_idiom(tmp_path, alias="위치마다읽기", topic="찾기"):
    from test_function_support import current_source, publish_fixture
    body = current_source(alias)
    (tmp_path / "data/idioms").mkdir(parents=True)
    catalog = {"version": 1, "demote": {}, "idioms": [{
        "name": alias, "when": WHEN, "topic": topic, "body": body, "always_on": True,
        "inputs": "위치: 파일·줄번호 items. 개수·줄수: 정수.",
        "example": '$위치 = [self:read]{path:"a.json"}; [fn:위치마다읽기]{위치:$위치,개수:3,줄수:5}'}]}
    (tmp_path / "data/idioms/curated.json").write_text(json.dumps(catalog, ensure_ascii=False))
    publish_fixture(alias, body, WHEN, topic=topic, introduce=True)


def test_catalog_line_stands_under_anchor_and_switch_strips_both(tmp_path, monkeypatch):
    import ibl_v2_adapters
    current_registry=ibl_v2_adapters.load_registry()
    monkeypatch.setattr(ibl_v2_adapters,'load_registry',lambda *a,**k:current_registry)
    import ibl_access
    import runtime_utils
    monkeypatch.setattr(runtime_utils, "get_base_path", lambda: tmp_path)
    _fixture_idiom(tmp_path)     # 원장 폴더가 이 몸의 자리를 따르므로 자리를 바꾼 뒤에 낸다
    monkeypatch.setattr(ibl_access, "_get_nodes_path", lambda: ROOT / "data/ibl_nodes.yaml")   # 어휘는 실물
    monkeypatch.setattr(ibl_access, "_idioms_cache", {"text": None, "t": 0, "key": None, "anchors": {}})
    import ibl_registry
    monkeypatch.setattr(ibl_registry, "code_is_own", lambda code: True)
    env = ibl_access.build_environment()
    lines = env.splitlines()
    i = next(k for k, l in enumerate(lines) if l.strip().startswith('self:script ::'))
    # 관용구 표지는 그 낱말의 op 줄(`.op`) 묶음 바로 아래에 선다 — 계약을 가진 낱말도 op 줄을 싣는다(2026-12-10).
    j = next(k for k in range(i + 1, len(lines)) if not lines[k].strip().startswith("."))
    assert lines[j].strip().startswith("↳ 관용구 [fn:위치마다읽기] (호출·용도: ibl_idioms)"), lines[j]
    assert "<ibl_idioms" in env and env.count("↳ 관용구") == 1     # 다른 잎 액션 옆에는 서지 않는다
    hidden = ibl_access.build_environment(expose_idioms=False)
    assert "↳ 관용구" not in hidden and "<ibl_idioms" not in hidden
    assert "self:read ::" in hidden and "self:write ::" in hidden   # 어휘 목록 자체는 그대로




if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
