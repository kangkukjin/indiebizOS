#!/usr/bin/env python3
"""검증된 관용구·호출 용례를 멱등 등록한다. 소개 선택은 명시한 시드만 바꾼다."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401

import argparse
import json
import sqlite3
from datetime import datetime


def insert_seeds(db, seeds, backup):
    """선행 관용구를 확정한 뒤 그 관용구를 호출하는 정의·용례를 등록한다."""
    added = 0
    for row in seeds:
        with db._get_connection() as conn:
            exists = conn.execute('SELECT 1 FROM ibl_examples WHERE intent=? AND ibl_code=?',
                                  (row['intent'], row['ibl_code'])).fetchone()
        if exists:
            continue
        inserted = db.add_examples_batch([row])
        if inserted != 1:
            raise RuntimeError(f'원장 입구 거절: {row.get("alias", row["intent"])}. 백업: {backup}')
        added += inserted
    return added


def register(apply=False, local_encoder=False, seed_file='webapp_seeds.json', revise_reason=''):
    from ibl_usage_db import IBLUsageDB
    from ibl_v2_store import definitions, definition_name
    from ibl_v2_learning import check_source
    db = IBLUsageDB()
    seed_path = ROOT / 'data/idioms' / seed_file
    seeds = json.loads(seed_path.read_text())
    for row in seeds:
        if 'always_on' in row and not isinstance(row['always_on'], bool):
            raise ValueError('상시 소개 선택은 bool이어야 합니다')
        if "source_file" in row:
            source = seed_path.parent / row.pop("source_file")
            if source.parent != seed_path.parent or source.suffix != ".ibl":
                raise ValueError("시드 원문 경로 오류")
            row["ibl_code"] = source.read_text().strip()
    functions = [row for row in seeds if row.get('alias')]
    calls = [row for row in seeds if not row.get('alias')]
    # This is a candidate source set. Stored interfaces certify the old bodies
    # and must not shadow a dependency revised earlier in this batch.
    library = dict(definitions())
    for row in functions:
        name = row['alias']
        if definition_name(row['ibl_code']) != name:
            raise ValueError('등록 이름과 정의가 다릅니다')
        old = db.find_phrase_by_alias(name)
        if old and old['ibl_code'].strip() != row['ibl_code'].strip() and not revise_reason.strip():
            raise ValueError(f'{name}: 이미 다른 정의가 있습니다. 명시적 개정이 필요합니다')
        library[name] = row['ibl_code']
        why = check_source(row['ibl_code'], True, library=library)
        if why:
            raise ValueError(f'{name}: 의존 함수부터 등록 입력에 배치하세요: {why}')
    for row in calls:
        why = check_source(row['ibl_code'], bool(row.get('alias')), library=library)
        if why:
            raise ValueError(why)
    if not apply:
        return {'validated': len(seeds), 'changed': False}
    label = {'android_control_seeds.json': 'Android제어관용구', 'code_read_seeds.json': '코드조사관용구',
             'housing_seeds.json': '부동산관용구',
             'ai_trend_seeds.json': 'AI동향관용구',
             'url_extract_seeds.json': '웹발췌관용구',
             'legacy_port_seeds.json': '판본2이식관용구',
             'workspace_seeds.json': '작업공간관용구',
             'guestpc_seeds.json': '외부PC관용구',
             'phone_execution_seeds.json': '폰범용실행용례',
             'work_market_seeds.json': '일감관용구',
             'resale_seeds.json': '매물찾기관용구'}.get(seed_file, '웹앱관용구')
    backup = ROOT / 'data/_backups' / (datetime.now().strftime('%Y-%m-%d_%H%M%S') + '_' + label)
    backup.mkdir(parents=True, exist_ok=False)
    with sqlite3.connect(ROOT / 'data/ibl_usage.db') as src, sqlite3.connect(backup / 'ibl_usage.db') as dst:
        src.backup(dst)
    if local_encoder:
        import urllib.request
        import numpy as np
        class RunningEncoder:
            def encode(self, texts, **kwargs):
                request = urllib.request.Request('http://127.0.0.1:8765/ibl/embed',
                    data=json.dumps({'texts': texts}).encode(), headers={'Content-Type': 'application/json'})
                with urllib.request.urlopen(request, timeout=60) as response:
                    return np.asarray(json.load(response)['vectors'], dtype='float32')
        encoder = RunningEncoder()
        encoder.encode(['관용구 등록'])
        IBLUsageDB._model = encoder
    elif not db._load_model_sync():
        raise RuntimeError('임베딩 모델을 준비하지 못했습니다')
    if not db._check_sqlite_vec():
        raise RuntimeError('sqlite_vec가 없습니다. .venv 파이썬으로 실행하세요')
    revised = []
    if revise_reason.strip():
        from register_idiom import update_idiom
        for row in functions:
            if db.find_phrase_by_alias(row['alias']):
                if update_idiom(db, row['alias'], row['ibl_code'], revise_reason,
                                when=row['intent'], resign=True):
                    revised.append(row['alias'])
    added = insert_seeds(db, functions + calls, backup)
    rows = []
    with db._get_connection() as conn:
        for seed in seeds:
            row = conn.execute('SELECT id,intent,ibl_code,alias,always_on FROM ibl_examples WHERE intent=? AND ibl_code=?',
                               (seed['intent'], seed['ibl_code'])).fetchone()
            rows.append(dict(row))
            if seed.get('alias') and 'always_on' in seed:
                conn.execute('UPDATE ibl_examples SET always_on=? WHERE alias=?',
                             (int(seed['always_on']), seed['alias']))
                rows[-1]['always_on'] = int(seed['always_on'])
        conn.commit()
    vec = db._get_vec_connection()
    try:
        missing = [r for r in rows if not vec.execute(
            'SELECT rowid FROM ibl_examples_vec WHERE rowid=?', (r['id'],)).fetchone()]
    finally:
        vec.close()
    if missing:
        db._index_batch([r['id'] for r in missing], missing)
    vec = db._get_vec_connection()
    try:
        if not all(vec.execute('SELECT rowid FROM ibl_examples_vec WHERE rowid=?', (r['id'],)).fetchone() for r in rows):
            raise RuntimeError('의미 검색 색인이 미완료입니다')
    finally:
        vec.close()
    return {'inserted': added, 'revised': revised, 'ids': {r['alias']: r['id'] for r in rows if r['alias']},
            'always_on': any(r['always_on'] for r in rows),
            'semantic_indexed': len(rows), 'backup': str(backup)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--local-encoder', action='store_true')
    parser.add_argument('--revise-reason', default='',
                        help='기존 정의를 개정할 명시적 이유. 백업 후 개정 원장에 옛 본문·통계를 보존한다.')
    parser.add_argument('--seed-file', default='webapp_seeds.json',
                        choices=['webapp_seeds.json', 'homepage_seeds.json', 'housing_seeds.json',
                                 'ai_trend_seeds.json', 'code_read_seeds.json', 'legacy_port_seeds.json',
                                 'workspace_seeds.json', 'guestpc_seeds.json', 'phone_execution_seeds.json', 'pc_control_seeds.json', 'android_control_seeds.json', 'url_extract_seeds.json',
                                 'work_market_seeds.json', 'resale_seeds.json'])
    args = parser.parse_args()
    print(json.dumps(register(args.apply, args.local_encoder, args.seed_file, args.revise_reason), ensure_ascii=False, indent=2))
