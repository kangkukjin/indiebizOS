"""ep3176 실제 실패의 축소 재현과 대입·회상·파일 통화 불변식."""
import json
import sys
from pathlib import Path

import boot_paths  # noqa: F401
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from test_report_repair_contracts_2026_09_08 import load


def test_user_object_value_is_not_an_assignment_envelope():
    from common.currency import coerce_json_param
    obj = {'value': [1], 'assigned': 'user', 'success': True}
    assert coerce_json_param(obj) == obj


@pytest.mark.parametrize('name', ['note.txt', '한글.json', 'subdir'])
def test_list_and_find_share_file_fields(tmp_path, name):
    from tool_context import ToolContext
    root = Path(__file__).parents[1]
    fs = load('_ep3176_fs', root / 'data/packages/installed/tools/system_essentials/handler.py')
    p = tmp_path / name
    p.mkdir() if name == 'subdir' else p.write_text('value')
    outputs = [json.loads(fs.execute({'path': str(tmp_path), 'pattern': name}, ToolContext(str(tmp_path), tool)))
               for tool in ['list_directory', 'glob_files']]
    fields = ['name', 'path', 'size', 'mtime', 'dir', 'is_dir']
    assert {k: outputs[0]['items'][0][k] for k in fields} == {k: outputs[1]['items'][0][k] for k in fields}
    dataops = load('_ep3176_list_projection', root / 'data/packages/installed/tools/data-ops/handler.py')
    from types import SimpleNamespace
    result = dataops.execute({'_prev_result': outputs[0], 'columns': ['name']}, SimpleNamespace(tool_name='data_select'))
    assert result['success'] and result['items'] == [{'name': name}]


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
