"""명시적 스크립트 검색의 이름 일치 규칙만 비교한다. 실행기를 호출하지 않는다."""
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401
from reusable_catalog import ranked  # noqa: E402
from script_mutation import registry_view  # noqa: E402


def normalize(name):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", name).casefold())


def compare(query, rows):
    current = [row["id"] for row in ranked(query, rows, len(rows))]
    positions = {name: index for index, name in enumerate(current)}
    key = normalize(query)
    candidates = []
    for row in rows:
        name = row["id"]
        normalized = normalize(name)
        if query == name:
            group = 0
        elif normalized == key:
            group = 1
        elif len(key) >= 3 and normalized.startswith(key):
            group = 2
        elif name in positions:
            group = 3
        else:
            continue
        candidates.append((group, positions.get(name, len(rows)), name))
    return current[:10], [name for _, _, name in sorted(candidates)[:10]]


def main():
    registry = registry_view(ROOT / "data/scripts/registry.yaml")
    rows = [{"id": name, "description": registry[name].get("description", "")}
            for name in sorted(registry)]
    raw = json.dumps(rows, sort_keys=True, ensure_ascii=False).encode()
    print("등록 수와 이름·설명 지문", len(rows), hashlib.sha256(raw).hexdigest()[:16])
    for mode in ("전체 이름", "앞 절반"):
        counts = Counter()
        for name in registry:
            if len(name) < 4:
                continue
            query = name if mode == "전체 이름" else name[:(len(name) + 1) // 2]
            old, new = compare(query, rows)
            counts.update(total=1, old=name in old, new=name in new,
                          old_other=len(set(old) - {name}), new_other=len(set(new) - {name}),
                          lost=name in old and name not in new)
        print(mode, dict(counts))
    for query in ("블로그마을", "전화 걸기", "최신 논문"):
        old, new = compare(query, rows)
        print(query, len(old), len(new))


if __name__ == "__main__":
    main()
