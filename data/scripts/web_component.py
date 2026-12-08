"""web-builder의 shadcn/ui 카탈로그 조회, 레지스트리 다운로드와 프로젝트 설치."""
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(os.environ.get("INDIEBIZ_CODE_ROOT") or ROOT) / "backend"))
import boot_paths  # noqa: F401
from runtime_utils import get_installed_packages_root

PACKAGE = get_installed_packages_root() / "tools/web-builder"
sys.path.insert(0, str(PACKAGE / "tools"))
import add_component
import fetch_component
import list_components
import list_sections
from snapshot import find_site


def catalog(kind, category, project_path):
    if kind == "sections":
        result = list_sections.run(category)
    elif kind == "components":
        result = list_components.run(project_path, category)
    else:
        raise ValueError("kind는 components 또는 sections입니다.")
    if result.get("success"):
        groups = result.get("categories") or {category: result.get("data", result)}
        rows = [{**row, "category": name}
                for name, group in groups.items() for row in group[kind]]
        result.update(items=rows, count=len(rows))
    return result


def run(args):
    project_path = args.get("project_path")
    if not project_path and args.get("site_id"):
        site = find_site(args["site_id"], PACKAGE)
        if not site or not site.get("local_path"):
            raise ValueError(f"등록된 사이트 경로를 찾을 수 없습니다: {args['site_id']}")
        project_path = site["local_path"]
    if project_path and not Path(project_path).is_absolute():
        base = os.environ.get("INDIEBIZOS_PROJECT_PATH") or ROOT
        project_path = str(Path(base) / project_path)

    op = args.get("op", "fetch")
    if op == "catalog":
        return catalog(args.get("kind", "components"), args.get("category", "all"), project_path)
    if op == "add":
        if not project_path:
            raise ValueError("설치할 project_path 또는 site_id가 필요합니다.")
        components = args.get("components") or args.get("component")
        if not components:
            raise ValueError("설치할 component 또는 components가 필요합니다.")
        if isinstance(components, str):
            components = [components]
        return add_component.run(project_path, components)
    if op == "fetch":
        if not args.get("component"):
            raise ValueError("가져올 component 이름이 필요합니다.")
        return fetch_component.run(args["component"], args.get("style", "new-york"),
                                   project_path, args.get("output_format", "code"))
    raise ValueError("op는 catalog, fetch 또는 add입니다.")


if __name__ == "__main__":
    try:
        with redirect_stdout(sys.stderr):
            result = run(json.load(sys.stdin))
    except Exception as exc:
        result = {"success": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(0 if result.get("success") else 1)
