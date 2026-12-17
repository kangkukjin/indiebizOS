"""스캔 인덱스와 폴더 메모. PC와 Android에서 같은 경로 규약과 기존 DB를 쓴다."""
import json
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    root = Path(os.environ.get("INDIEBIZ_CODE_ROOT") or Path(__file__).resolve().parents[2])
    sys.path.insert(0, str(root / "backend"))
import boot_paths  # noqa: E402,F401


def _database():
    from runtime_utils import get_installed_packages_root
    from common.pkg_utils import load_singleton
    return load_singleton(str(get_installed_packages_root() / "tools/pc-manager/handler.py"), "storage_db")


def _scan_storage(tool_input: dict) -> str:
    """스토리지 스캔"""
    storage_db = _database()

    path = tool_input.get("path")
    if not path:
        return json.dumps({"success": False,
                           "error": "scan은 워크할 경로가 필요합니다 (예: 디스크관리 args에 op=scan, path=~/Documents). "
                                    "전체 볼륨 개요는 op:volumes, 용량 요약은 op:summary를 인자 없이 쓰세요."},
                          ensure_ascii=False)

    volume_name = tool_input.get("volume_name")
    result = storage_db.scan_directory(path, volume_name, base=tool_input.get("_project_path"))

    if result["success"]:
        # scan_directory 반환 키: name/file_count/total_size_mb/error_count
        return json.dumps({
            "success": True,
            "message": f"스캔 완료: {result.get('name', path)}",
            "file_count": result.get('file_count'),
            "total_size_mb": result.get('total_size_mb'),
            "error_count": result.get('error_count'),
            "errors": result.get("errors", []),
            "source_complete": result.get("source_complete", True),
        }, ensure_ascii=False)
    else:
        return json.dumps(result, ensure_ascii=False)


def _annotate_folder(tool_input: dict) -> str:
    """폴더 주석 추가"""
    storage_db = _database()

    # add_annotation(root_path, folder_path, note) — root_path 를 품은 가장 깊은 스캔 볼륨 DB 를 찾는다.
    # root_path 생략 = 폴더 자신으로 찾는다(storage_db._resolve_scan 이 하위 경로를 품은 스캔으로 해소).
    folder_path = tool_input.get("folder_path")
    root_path = tool_input.get("root_path") or tool_input.get("volume_name") or folder_path
    note = tool_input.get("note")

    if not folder_path or not note:
        return json.dumps({"success": False,
                           "error": "folder_path(메모 달 폴더)와 note가 필요합니다"},
                          ensure_ascii=False)

    result = storage_db.add_annotation(root_path, folder_path, note, base=tool_input.get("_project_path"))

    if result["success"]:
        # 응답은 저장된(해소된) 경로를 말한다 — 받은 토큰 원문을 되풀이하면 저장 키를 오해한다.
        return json.dumps({
            "success": True,
            "message": f"주석 추가됨: {result['folder_path']}",
            "folder_path": result["folder_path"],
            "note": note
        }, ensure_ascii=False)
    else:
        return json.dumps(result, ensure_ascii=False)


def _get_storage_summary(tool_input: dict) -> str:
    """볼륨 요약"""
    storage_db = _database()

    root_path = tool_input.get("root_path")
    volume_name = tool_input.get("volume_name")
    if not root_path and volume_name:
        from common.value_semantics import values_equal
        scans = storage_db.list_scans().get("scans", [])
        matches = [s for s in scans if values_equal(s.get("name"), volume_name)]
        if len(matches) > 1:
            return json.dumps({"success": False, "error": "같은 이름의 볼륨이 여러 개입니다. root_path를 지정하세요."}, ensure_ascii=False)
        root_path = matches[0]["root_path"] if matches else volume_name

    # root_path 생략 시 스캔된 전체 볼륨 통합 요약.
    if not root_path:
        result = storage_db.get_summary_all()
    else:
        result = storage_db.get_summary(root_path, base=tool_input.get("_project_path"))

    return json.dumps(result, ensure_ascii=False)


def _list_volumes(tool_input: dict) -> str:
    """볼륨 목록"""
    storage_db = _database()

    result = storage_db.list_volumes()
    # 통화 병기 (V13-1, 2026-08-19 상상훈련 13회차): volumes 키만으로는 어떤 table
    # 변환자도 뒤에 못 붙는다(sort/take 굶음 실측). title=칸 규약, 원 필드 보존.
    if isinstance(result, dict) and isinstance(result.get("volumes"), list):
        items = [{"title": v.get("name") or v.get("root_path"), **v}
                 for v in result["volumes"] if isinstance(v, dict)]
        result["items"] = items
        result["count"] = len(items)
    return json.dumps(result, ensure_ascii=False)


def _get_folder_annotations(tool_input: dict) -> str:
    """폴더 주석 조회"""
    storage_db = _database()

    root_path = tool_input.get("volume_name") or tool_input.get("root_path")

    # root_path 생략 시 전체 볼륨의 폴더 주석을 통합 조회.
    if not root_path:
        result = storage_db.get_annotations_all()
    else:
        result = storage_db.get_annotations(root_path, base=tool_input.get("_project_path"))

    return json.dumps(result, ensure_ascii=False)


def run(args, *, project_path=None):
    dispatch = {"volumes": _list_volumes, "scan": _scan_storage, "summary": _get_storage_summary,
                "set": _annotate_folder, "detail": _get_folder_annotations}
    op = args.get("op", "volumes")
    params = {**args, "_project_path": project_path}
    if op in {"set", "detail"} and args.get("path"):
        params.setdefault("folder_path" if op == "set" else "root_path", args["path"])
    if op not in dispatch:
        return {"success": False, "error": f"알 수 없는 디스크 작업: {op}"}
    return json.loads(dispatch[op](params))


if __name__ == "__main__":
    result = run(json.load(sys.stdin), project_path=os.environ.get("INDIEBIZOS_PROJECT_PATH"))
    print(json.dumps(result, ensure_ascii=False))
