# 해마 임베딩 재학습 가이드

해마(`data/models/ibl_embedding/`)는 "자연어 → 과거 IBL 용례"를 연상하는 fine-tuned
임베딩 모델이다. 새 어휘를 만들면 코퍼스에는 바로 들어가지만 **모델 가중치는 재학습
전까지 그 어휘를 모른다** — 그래서 새 액션 작업의 끝에 늘 "⏳재학습 대기열"이 붙는다.
학습 후보를 만들고 기존 모델과 비교할 때 이 절차를 쓴다.

새 액션의 용례 시딩은 [new_action_checklist.md](new_action_checklist.md), 어휘를 제거한 뒤 코퍼스를 정리하는 일은 [action_removal.md](action_removal.md)를 연다.

## 입력을 고정하고 후보를 학습할 때

2026-10-21 회차는 실제 저장 용례의 회상이 떨어져 후보를 기각했다. 같은 비교를 할 수 있도록 학습 입력과 기존 모델을 보존하고 별도 폴더에 후보를 만든다. 과거 측정값과 채택 이유는 [hippocampus_retraining_history.md](hippocampus_retraining_history.md)에서 확인한다.

1. `data/_backups/YYYY-MM-DD_이름/`에 SQLite backup API로 `ibl_usage.db`의 일관된 사본을 만들고, 같은 회차의 `training/` JSON과 `ibl_nodes.yaml`, 직전 모델을 보존한다.
2. `backend/ibl_embedding_trainer.py`의 `DATA_DIR`에는 그 회차의 데이터 사본, `DB_PATH`에는 복사한 DB, `MODEL_OUTPUT_DIR`에는 새 후보 디렉터리를 지정한 뒤 `main()`을 호출한다. 기본 출력은 실행 중인 모델의 경로이므로 후보 경로를 먼저 확인한다. 해당 회차의 실행 예시는 `outputs/hippocampus_20261021/train.py`에 있다. 재실행 시에는 새 회차의 경로를 사용한다.
3. 학습기는 DB와 `training/*.json`에서 현행 판본의 용례를 고른다. 임시 JSON은 입력 폴더 밖에 둔다. 배치 크기·분할·조기 종료·액션별 상한의 실제 값은 트레이너에서 확인한다.
4. 로컬 MPS로 학습한 기기는 M4 Pro 맥미니였다(2026-07-21·08-04·09-18). 다른 기기는 사용 가능한 메모리와 가속기를 먼저 확인한다. 클라우드를 사용할 때는 `cloud_training/README.md`의 해당 실행 경로를 따른다.

## 모델을 채택할 때

- 직전 모델과 후보 모델에 동일한 코퍼스·분할·프로브를 사용한다. `cloud_training/compare_models.py`는 코드·설명문 기준의 검색 품질을 잰다. 실제 저장 용례 회상은 `cloud_training/runtime_ab.py`의 평가 방식을 참고해 같은 고정 입력으로 비교한다. 두 스크립트가 읽을 입력 경로를 먼저 확인한다.
- 최근 추가한 어휘와 혼동하기 쉬운 이웃 어휘를 함께 질의한다. 두 모델이 모두 놓치면 프로브가 가리키는 액션이 현행 사전에 있는지 확인한다. 같은 의도 문자열을 제외한 보류 분할과 새 질의 결과도 남긴다.
- 실제 회상에서 회귀가 확인되면 후보를 별도로 보관한다. 2026-10-21에는 기존 프로브 점수가 올랐지만 보류 분할의 상위 5개 적중이 252건에서 243건으로 줄어 직전 모델을 유지했다.

## 채택 후 재색인과 복구

채택한 모델을 배치한 뒤 새 모델로 `IBLUsageDB().rebuild_index()`를 실행한다. 재색인이 성공하고 대상 행과 벡터 수가 일치하는지 확인한 뒤 `cloud_training/README.md`의 모델 교체 절차에 따라 재시작 제어자를 사용한다. `/ibl/translate`에서 새 어휘와 경계 질의를 함께 확인한다. 2026-08-04에는 재시작이 앞서 새 모델의 질의가 옛 벡터와 비교됐다. 롤백 때도 보존한 직전 모델을 복원하고 그 모델로 재색인한 뒤 같은 순서로 확인한다.

## 용례를 시딩할 때

재학습 전에 용례를 심을 때:

```python
db = IBLUsageDB()
db._load_model_sync()          # ★이게 먼저
db.add_examples_batch(SEEDS)   # source='manual_seed'
```

`_load_model_sync()` 없이 `add_examples_batch` 를 부르면 임베딩 모델이 **백그라운드
로딩 중**이라 **벡터가 조용히 안 붙는다**(FTS 로만 걸려 회상되는 척한다). 신호는
`export_hippo_index` 의 "누락 N" 또는 행 수 ≠ 벡터 수.

트레이너는 현행 DB 용례와 학습 JSON을 함께 읽는다. 새로 시딩한 용례가 고정 입력의 현재 판본 선택에 포함됐는지 확인한다.

## 재학습 전 코퍼스 점검

재학습은 코퍼스를 가중치에 굳힌다 — 굳히기 전에 한 번 돈다.

- `python3 scripts/iblbuild_example_review.py` — 계약이 바뀐 액션의 용례 재검토 대기 0 인지(ibl.md §용례는 계약에 기대어 있다).
- `python3 scripts/build_ibl_nodes.py --check` — 코퍼스 구문·인자(액션 선언 기준)·어휘 생존.
- 현행 판본은 `ibl_v2_learning.check_source`로 검사한다. 2026-10-21 회차에서는 DB와 학습 JSON에 같은 검사기를 적용했다.
- 새로 심은 행이 회상 색인에 들어갔는지 대상 행 수와 벡터 수를 대조한다.
