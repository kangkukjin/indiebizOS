"""묶음 조각의 회원·폰 선언을 기본 매니페스트와 같은 규칙으로 투영한다."""
from functools import lru_cache
from edition_parts import declarations, part_directories


def member_entry(action, package):
    flags = (action.get("ops") or {}).get("side_effect") or {}
    entry = {"lands_on": action["lands_on"], "package": package,
             "side_effect": (action.get("returns") == "effect" or action.get("side_effect") is True
                             or any(v is True for v in flags.values()))}
    for key in ("member_transform", "limb_op", "path_audited", "resource_scope"):
        if action.get(key) is not None:
            entry[key] = action[key]
    overrides = (action.get("ops") or {}).get("lands_on")
    if overrides:
        entry["op_lands_on"] = overrides
    return entry


def part_surfaces(root=None):
    files = []
    for package in part_directories(root):
        frag = package / "ibl_actions.yaml"
        if frag.is_file():
            files.append((package, frag.stat().st_mtime_ns, (package / "phone_verified.json").is_file()))
    return _surfaces(tuple(files))


@lru_cache(maxsize=4)
def _surfaces(files):
    member, phone = {}, set()
    for package, _, verified in files:
        for node, group in declarations(package).items():
            for name, cfg in group["actions"].items():
                word = f"{node}:{name}"
                if cfg.get("lands_on"):
                    member[word] = member_entry(cfg, package.name)
                runs_on = cfg.get("runs_on", "anywhere")
                if runs_on == "phone_only" or (verified and runs_on == "anywhere"):
                    phone.add(word)
    return member, phone
