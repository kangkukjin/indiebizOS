"""Compare an actual queue with editorially checked locations and original cards."""
import json
import sys
from collections import Counter
from pathlib import Path

GOLD = {
    "base": [
        ("K02", "확정", [11]), ("K03", "확정", [36]),
        ("K04", "복수", [2, 6]), ("K05", "원고 없음", []),
        ("K06", "절 없음", []), ("K08", "확정", [17]),
        ("K09", "절 없음", []), ("K10", "원고 없음", []), ("K11", "확정", [9]),
    ],
    "revised": [
        ("K02", "확정", [11]), ("K04", "확정", [2]), ("K05", "확정", [2]),
        ("K06", "절 없음", []), ("K08", "확정", [17]), ("K09", "절 없음", []),
        ("K10", "확정", [4]), ("K11", "확정", [12]), ("K12", "절 없음", []),
    ],
}


def verify(root, author, version):
    folder = root / "input" / version
    desk = json.loads((folder / "desk.json").read_text())
    rows = []
    counts = Counter(dict.fromkeys(("확정", "복수", "절 없음", "원고 없음"), 0))
    for key, state, lines in GOLD[version]:
        card = next(c for c in desk["cards"] if c["id"] == key)
        path = folder / card["file"]
        if path.exists():
            hits = [i for i, line in enumerate(path.read_text().splitlines(), 1)
                    if line == "## " + card["title"]]
            assert hits == lines and state != "원고 없음", key
        else:
            assert state == "원고 없음" and lines == [], key
        rows.append({**card, "status": state, "lines": lines})
        counts[state] += 1
    actual = json.loads((root / author / f"{version}.json").read_text())
    assert actual["rows"] == rows, (author, version, "rows")
    assert actual["counts"] == dict(counts), (author, version, "counts")
    print(author, version, len(rows), dict(counts))


if __name__ == "__main__":
    root, author, version = sys.argv[1:]
    verify(Path(root), author, version)
