"""함수의 현재 정의를 설명·등록 표면이 읽는 한 모양으로 돌려준다.

정의의 임자는 function_store 하나다. 여기에는 두 번째 사본도 별도 저장도 없다 —
현재 판본의 본문·서명과 그 판본의 실행 실적(capability_history)을 합쳐 보여 줄 뿐이다.
"""
import function_store as store


def lookup(name):
    """이름 → 현재 활성 정의 한 건(없으면 None). 실행할 수 없는 상태면 ValueError."""
    current = store.memory_reference(name) if name else None
    if current is None:
        return None
    from ibl_signature_slot import signature_of
    from capability_history import function_statistics
    current['signature'] = signature_of(current['ibl_code'])
    current.update(function_statistics(current['function_ref']))
    return current
