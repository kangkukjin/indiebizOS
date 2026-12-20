"""Large replay receipts stay recoverable without copying them onto the wire."""
import boot_paths  # noqa: F401
import json
from pathlib import Path

from ibl_result_transport import compact_recordings


def test_large_recordings_keep_lossless_reference_and_runtime_value():
    receipts = [{'action': 'limbs:screen', 'value': ['scalar', 'x' * 100_000]},
                {'error': {'code': 'TOOL', 'message': 'failure'}}]
    original = {'recordings': receipts, 'success': False, 'value': {'answer': 42}, 'diagnostic': {'code': 'TOOL'}}
    shown = compact_recordings(original)
    assert shown['recordings'] == [] and shown['recordings_count'] == 2
    assert shown['value'] == original['value'] and shown['diagnostic'] == original['diagnostic']
    path = shown['recordings_ref']['ref']['path']
    assert json.loads(Path(path).read_text()) == receipts
    assert original['recordings'] == receipts
    small = {'recordings': [{'error': 'small'}]}
    assert compact_recordings(small) is small


def test_large_read_preserves_advice_and_execution_state():
    from ibl_result_transport import fit_tool_result
    ref = {'scope': 'tool_result', 'id': 'a' * 64, 'read_args': {'id': 'a' * 64}}
    advice = {'id': 'notice', 'instruction': 'check pairing ' * 80}
    for size in (0, 30000):
        notice = {**advice, 'instruction': advice['instruction'] + 'x' * size}
        result = {'success': True, 'already_executed': True, 'value': 'x' * 45000,
                  'result_ref': ref, 'supervisor_instruction': notice}
        shown = json.loads(fit_tool_result(json.dumps(result), 16000))
        assert shown['already_executed'] and shown['success'] and shown['result_ref'] == ref
        delivered = shown['supervisor_instruction']
        if size:
            delivered = json.loads(Path(delivered['ref']['path']).read_text())
        assert delivered == notice


if __name__ == "__main__":
    import sys
    import pytest
    raise SystemExit(pytest.main([__file__] + sys.argv[1:]))
