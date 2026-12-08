"""신문 앱의 등록, 출력 형식, 중복 발행과 실패 뒤 재시도."""
import json
from pathlib import Path

import pytest
import yaml
import boot_paths  # noqa: F401
from common.pkg_utils import load_sibling


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "data/scripts"


def test_newspaper_publication(tmp_path, monkeypatch):
    registration = yaml.safe_load((SCRIPTS / "registry.yaml").read_text())["신문발행"]
    paper = load_sibling(str(SCRIPTS / "registry.yaml"), Path(registration["file"]).stem)
    monkeypatch.setattr(paper, "_outputs_dir", lambda: tmp_path)
    (tmp_path / paper.CONFIG_FILE).write_text(json.dumps({
        "default": {"title": "동네 신문", "keywords": ["청주", "문화"]}}))
    edition_path = tmp_path / "newspaper_current.json"
    edition_path.write_text("이전 판")

    def fetch(params):
        assert params == {"queries": ["청주", "문화"], "headlines": True,
                          "curate": 7, "sources": "gnews,guardian"}
        with pytest.raises(RuntimeError, match="이미 발행 중"):
            paper.publish({}, fetch)
        return {"success": True, "perspective": True, "items": [
            {"query": "청주", "title": "지역 소식", "url": "https://example.org/news"},
            {"query": paper.HOT_QUERY, "title": "오늘의 소식"},
        ]}

    with pytest.raises(RuntimeError, match="취재 오류"):
        paper.publish({}, lambda params: {"success": False, "error": "취재 오류"})
    assert edition_path.read_text() == "이전 판"
    result = paper.publish({}, fetch)
    assert result["total_items"] == 2
    edition = json.loads(edition_path.read_text())
    assert edition["title"] == "동네 신문" and edition["perspective"]
    assert [s["keyword"] for s in edition["sections"]] == [paper.HOT_LABEL, "청주", "문화"]
    archive = tmp_path / "newspaper_archive" / f"newspaper_{edition['issuedAt'][:10]}.json"
    assert archive.read_bytes() == edition_path.read_bytes()
    for ext in ["md", "html"]:
        text = (tmp_path / f"newspaper_current.{ext}").read_text()
        assert "지역 소식" in text and "https://example.org/news" in text
