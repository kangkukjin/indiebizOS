"""등록 스크립트 데모 — outputs/ 1단계 폴더 용량 요약을 items 통화로 출력."""
import json, os
from pathlib import Path

root = Path(__file__).resolve().parents[2] / "outputs"
if os.environ.get("INDIEBIZ_MEMBER_SCRIPT") == "1":
    # 넘겨받은 사본의 크기만 센다. 실행 코드와 산출물은 입력으로 받을 수 없는 폴더에 있다.
    totals = {}
    for file in Path.cwd().rglob("*"):
        parts = file.relative_to(Path.cwd()).parts
        if parts[0] in {"data", "out", "backend"} or not file.is_file():
            continue
        folder = parts[0] if len(parts) > 1 else "."
        totals[folder] = totals.get(folder, 0) + file.stat().st_size
    rows = [{"title": name, "bytes": size, "mb": round(size / 1048576, 3)}
            for name, size in sorted(totals.items(), key=lambda item: -item[1])]
    print(json.dumps({"items": rows, "scope": "args._files"}))
    raise SystemExit(0)

items = []
for p in sorted(root.iterdir()):
    if not p.is_dir():
        continue
    size = 0
    for dirpath, _, files in os.walk(p):
        for f in files:
            try:
                size += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    items.append({"title": p.name, "mb": round(size / 1048576, 1)})
items.sort(key=lambda x: -x["mb"])
print(json.dumps({"items": items}, ensure_ascii=False))
