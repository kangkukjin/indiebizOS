"""제거를 확정하기 전, 새 몸의 실제 소개·런처·목차에서 남은 항목을 찾는다."""
import json
import re
import sys

from api_launcher_web import _derive_instruments
from guide_registry import topic_guides
from ibl_access import build_environment, idioms_map, load_nodes_raw
from ibl_registry import load_nodes_installed
from part_references import (CALL, functions, named_words, owned_app_sources, source_availability,
                             source_file, words)
from runtime_utils import get_base_path
from vocabulary_state import inventory, inventory_scope


@inventory_scope(pinned=True)
def residues(removed_words, removed_apps):
    root = get_base_path()
    definitions = functions(root)
    blocked_apps = removed_apps.copy()
    packages = {pid: entry["path"] for pid, entry in inventory(root)["packages"].items()}
    for _, _, name, app in owned_app_sources(root, packages):
        if words(app, definitions) & removed_words:
            blocked_apps.add(name)

    found = {}
    def record(surface, items):
        if items:
            found[surface] = sorted(items)

    catalog = {f"{node}:{name}" for document in (load_nodes_raw(), load_nodes_installed())
               for node, group in document["nodes"].items() for name in group.get("actions") or {}}
    record("사전", catalog & removed_words)
    for compact in (False, True):
        prompt = build_environment(compact=compact)
        # 활성 목표는 사용자의 기록이다. 소개하는 어휘·예제만 검사한다.
        prompt = re.sub(r"<goal_context>.*?</goal_context>", "", prompt, flags=re.S)
        taught = named_words(prompt) | words(prompt, definitions)
        record("짧은 소개" if compact else "소개", taught & removed_words)
    apps = _derive_instruments()["instruments"]
    record("앱 목록", ({app["id"] for app in apps} & blocked_apps) | (words(apps, definitions) & removed_words))
    idioms = idioms_map(None)
    names = {name for node, name in CALL.findall(idioms) if node in ("fn", "noun")
             and words(f"[{node}:{name}]", definitions) & removed_words}
    record("관용구 지도", names | (words(idioms, definitions) & removed_words))
    hidden = set()
    for files in topic_guides(root / "data/guide_db.json").values():
        for name in files:
            path = root / "data/guides" / name
            if path.is_file():
                refs, missing = source_availability(source_file(path))
                if refs & removed_words and refs <= (missing | removed_words):
                    hidden.add(name)
    record("가이드 목차", hidden)
    return found


def main():
    words_before, apps_before = json.load(sys.stdin)
    found = residues(set(words_before), set(apps_before))
    if found:
        sys.exit(json.dumps(found, ensure_ascii=False))
