#!/usr/bin/env python3
"""검증된 관용구 묶음을 함수 원장에 멱등 등록한다. 소개 선택은 명시한 시드만 바꾼다.

시드 파일(`data/idioms/*_seeds.json`)의 행 가운데 `alias` 가 있는 것이 관용구 정의다.
`alias` 없는 행은 그 관용구를 부르는 호출 예문이며, 지금 정의들로 컴파일되는지만 검사한다
(어디에도 적재하지 않는다).
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))
import boot_paths  # noqa: E402,F401

import argparse
import json

SEED_FILES = ['webapp_seeds.json', 'homepage_seeds.json', 'housing_seeds.json',
              'ai_trend_seeds.json', 'code_read_seeds.json', 'legacy_port_seeds.json',
              'workspace_seeds.json', 'guestpc_seeds.json', 'phone_execution_seeds.json',
              'pc_control_seeds.json', 'android_control_seeds.json', 'url_extract_seeds.json',
              'work_market_seeds.json', 'resale_seeds.json']


def load_seeds(seed_file):
    seed_path = ROOT / 'data/idioms' / seed_file
    seeds = json.loads(seed_path.read_text(encoding='utf-8'))
    for row in seeds:
        if 'always_on' in row and not isinstance(row['always_on'], bool):
            raise ValueError('상시 소개 선택은 bool이어야 합니다')
        if "source_file" in row:
            source = seed_path.parent / row.pop("source_file")
            if source.parent != seed_path.parent or source.suffix != ".ibl":
                raise ValueError("시드 원문 경로 오류")
            row["ibl_code"] = source.read_text(encoding='utf-8').strip()
    return seeds


def register(apply=False, seed_file='webapp_seeds.json', revise_reason=''):
    import function_store
    from ibl_v2_store import definitions, definition_name
    from ibl_v2_learning import check_source
    seeds = load_seeds(seed_file)
    functions = [row for row in seeds if row.get('alias')]
    calls = [row for row in seeds if not row.get('alias')]
    # 후보 집합으로 검사한다 — 같은 묶음 안에서 먼저 개정된 의존 정의를 옛 본문이 가리지 않게.
    library = dict(definitions())
    for row in functions:
        name = row['alias']
        if definition_name(row['ibl_code']) != name:
            raise ValueError('등록 이름과 정의가 다릅니다')
        old = function_store.resolve(name, include_inactive=True)
        if old and old['source'].strip() != row['ibl_code'].strip() and not revise_reason.strip():
            raise ValueError(f'{name}: 이미 다른 정의가 있습니다. 명시적 개정이 필요합니다')
        library[name] = row['ibl_code']
        why = check_source(row['ibl_code'], True, library=library)
        if why:
            raise ValueError(f'{name}: 의존 함수부터 등록 입력에 배치하세요: {why}')
    for row in calls:
        why = check_source(row['ibl_code'], False, library=library)
        if why:
            raise ValueError(why)
    if not apply:
        return {'validated': len(seeds), 'changed': False}
    import function_exposure
    import function_library
    from register_idiom import update_idiom
    added, revised = [], []
    for row in functions:
        name = row['alias']
        old = function_store.resolve(name, include_inactive=True)
        if old is None:
            function_library.register(name, row['ibl_code'], row['intent'], {'seed_file': seed_file})
            added.append(name)
        elif old['source'].strip() != row['ibl_code'].strip():
            if update_idiom(name, row['ibl_code'], revise_reason, when=row['intent'], resign=True):
                revised.append(name)
        if 'always_on' in row:
            if row['always_on']:
                function_exposure.introduce(name, topic=row.get('topic') or None, when=row['intent'])
            else:
                function_exposure.withdraw(name)
    exposed = function_exposure.names()
    return {'added': added, 'revised': revised,
            'introduced': sorted(row['alias'] for row in functions if row['alias'] in exposed)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--revise-reason', default='',
                        help='기존 정의를 개정할 명시적 이유. 옛 판본은 함수 원장에 남는다.')
    parser.add_argument('--seed-file', default='webapp_seeds.json', choices=SEED_FILES)
    args = parser.parse_args()
    print(json.dumps(register(args.apply, args.seed_file, args.revise_reason), ensure_ascii=False, indent=2))
