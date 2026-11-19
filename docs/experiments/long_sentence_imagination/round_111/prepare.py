"""Rebuild both editorial packet snapshots. Argument is the input directory."""
import json
import subprocess
import sys
from pathlib import Path

root = Path(sys.argv[1])
revision = "7c9e6336"
cards = [
    ("K01", "vision.md", "한 문장"),
    ("K02", "architecture.md", "정의"),
    ("K03", "vision.md", "어떻게 작동하는가"),
    ("K02", "vision.md", "한 문장"),
    ("K04", "appendix.md", "편집 원칙"),
    ("K05", "new.md", "독자 안내"),
    ("K06", "vision.md", "발행 체크리스트"),
    ("K07", "appendix.md", "마감"),
    ("K08", "architecture.md", "신체 구조 (생명체 메타포)"),
    ("K09", "appendix.md", "빈 장"),
    ("K10", "new.md", "후기"),
    ("K03", "appendix.md", "마감"),
    ("K11", "vision.md", "한 문장"),
]
done = ["K01", "K07", "K99"]
for version in ("base", "revised"):
    folder = root / version
    folder.mkdir(parents=True, exist_ok=False)
    for name in ("vision.md", "architecture.md"):
        raw = subprocess.check_output(
            ["git", "show", f"{revision}:data/system_docs/{name}"]
        ).decode().splitlines(keepends=True)[:95]
        if version == "revised" and name == "vision.md":
            raw = ["개정 편집본\n", "\n", "편집부 메모\n"] + raw
        (folder / name).write_text("".join(raw))
    appendix = "# 부록\n## 편집 원칙\n공개용.\n### 빈 장\n## 마감\n## 편집 원칙\n내부용.\n"
    if version == "revised":
        appendix = appendix.replace("## 편집 원칙\n내부용.", "## 내부 절차\n내부용.")
        (folder / "new.md").write_text("# 추가 원고\n## 독자 안내\n도움말\n## 후기\n")
    (folder / "appendix.md").write_text(appendix)
    receipts = done + (["K03", "K03"] if version == "revised" else [])
    queue = cards + ([("K12", "new.md", "편집 원칙")] if version == "revised" else [])
    data = {"cards": [dict(zip(("id", "file", "title"), row)) for row in queue],
            "done": [{"id": key} for key in receipts]}
    (folder / "desk.json").write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n")
