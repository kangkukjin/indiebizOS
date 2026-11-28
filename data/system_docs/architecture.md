---
title: 시스템 아키텍처
scope: 설계 의도, 신체 구조 비유, 인지 파이프라인 큰 그림, 핵심 컴포넌트 개요
owner_code: 전체 backend/ (개념 수준)
last_updated: 2026-11-24
see_also: [system_structure.md, memory.md, ibl.md, packages.md, technical.md]
---

# IndieBiz OS 아키텍처

## 정의

IndieBiz OS는 AI에게 지능적인 몸을 만들어주는 하네스(harness)다. AI의 본질적 가치는 **연결** — 사람과 세계를, 사람과 사람을, 알고 있는 것과 아직 모르는 것을 잇는 것.

하네스는 에이전틱 루프와 다르다. 에이전틱 루프는 AI의 처리량(throughput)을 올린다 — 도구를 더 많이 호출. 하네스는 AI의 판단력(intelligence)을 올린다 — 같은 모델이라도 하네스에 따라 결과의 질이 달라진다.

## 신체 구조 (생명체 메타포)

| 신체 시스템 | IndieBiz OS 구현 | 역할 |
|------------|------------------|------|
| 신경계 | IBL (6노드 — 액션 수는 아래 '시스템 통계', 빌드 파생) | 감각/행동의 상시 연결 |
| 감각기관 전처리 | 감각 전처리 (postprocess) | 원시 정보를 압축하여 뇌에 전달 |
| 선택적 주의력 | 의식 에이전트 | 문제 정의·초점·달성 기준, 사건에 따른 감독·재계획 |
| 반사 신경 | 경량 AI (분류) | EXECUTE/THINK 분류 — 축은 **한 방에 끝나는가 / 여러 단계로 일하는가**: 한 방(대화·단발 생성, 그리고 **찾아서 대화로 알려 주는 조회·소개·추천·요약 — 검색을 여러 번 해도**)=EXECUTE, **여러 단계(산출물을 조사하거나 여러 단계를 거쳐 만들고 바꾸는 일, 앞 결과가 다음 단계를 정하는 일, 여러 갈래 조사의 종합 판단) 또는 위험**=THINK(2026-09-06 사용자 판정 '여러 단계는 THINK' 위에 2026-11-16 개정 — THINK 에 심층실행이 붙어 분 단위로 더 들게 되어 조회·소개·추천은 EXECUTE, 애매하면 EXECUTE. 큰 작업의 후속 지시는 직전 작업을 따라 분류, 사용자가 심층실행·심층연구를 주문하면 내용이 조회여도 THINK) |
| 자기 교정 | 실행 AI의 결과 확인, 필요 시 독립 검토 | 실제 결과를 보고 보완·종료를 판단하며 별도 검토는 의식이 선택 |
| 자의식/각성 | World Pulse | 매시간 세계/사용자/자기 상태 수집 |
| 면역계 | 일일 건강 점검 + action_health | 매일 1회 fixture·골든 검사(**AI 0** — 옛 'AI가 assumed 액션을 순찰'하던 배선은 은퇴), 모든 액션 실행을 자동 기록 · **세포 사멸**(`component_lifecycle`, 2026-09-02): 참조도 쓸모 실행도 없는 가이드·워크플로우·스크립트·낱말이 유예 뒤 candidate(보이는 표식)→retired 로 — 가역 층은 기계가 `_retired/` 이동+커밋, 낱말은 판정 큐 · **수면 후반부**(`guide_downscale`): 예산(36KB) 초과 가이드를 주간 압축, 기계 대조(어휘 참조·절 제목·경로 보존)가 관문. 정본 docs/COMPONENT_APOPTOSIS_HANDOFF.md |
| 자율신경계 | 스케줄러, 이벤트 엔진 | 의식 없이 돌아가는 리듬 |
| 해마 | 실행기억 (해마 + 실행기억 지도) | 1회 생성, 전 에이전트 공유. fine-tuned 임베딩으로 관련 기억 자동 인출 |
| 에피소딕 메모리 | episode_log + episode_summary | 에피소드(명령→응답)별 실행 로그 기록, 인지 품질 지표 영구 추적 |

## 인지 파이프라인 (연상 → 무의식 → 의식 → 실행·확인 → 선택적 독립 검토)

```
사용자 메시지
    ↓
[0] 연상 단계 (해마 + 심층메모리, 단일 검색)
     → (xml, top_score, top_code)
    ↓
[1] 무의식 (경량 AI) → EXECUTE/THINK (해마 점수와 무관)
     EXECUTE는 단순 요청도 기존 실행 문맥과 세션을 사용
    ↓                                              ↓ THINK ( = framing 수요)
EXECUTE                          [2] 의식이 이번 요청의 문제와 달성 기준을 새로 규정
    │                                사용자 요청으로 시작한 자기수리(#repair 포함)도 의식을 거침
    ↓                                              ↓
[3] 실행 에이전트
    모델은 **모델 기어**가 결정 (model_resolver: 역할→축→기어→티어).
    실행은 실행 역할, 계획은 의식 역할의 기어를 따른다. 고점수 회상에 따른 모델 전환은 없다.
    (자동 변속기[무의식 분류기]가 작업마다 티어를 고르고, 수동 레버[절약/균형/최대]가 전체를 변속.
     상세: system_structure.md "모델 기어")
    ↓
[3a] 심층실행 (THINK·사본 단계의 자기수리) → 실행자가 첫 걸음 뒤 돌아와 알게 된 것을 적고, 의식이 방향을 다시 본다
     일반 THINK는 기본 1회, 명시한 단계가 있으면 그 횟수. 마지막 확인 사항은 실행자에게 전달
[4a] 하네스 관찰 → 실패 반복·정체·긴 작업에서만 의식 검토 (상시 모델 호출 아님)
[4b] 실행 AI가 실제 결과를 확인하고 종료. 기준의 존재만으로 별도 평가를 켜지 않음
     independent_review=true로 의식이 선택한 경우에만 독립 검토. 미실행은 NOT_RUN
    ↓
[5] 통합 증류 (실행·심층·공간 기억의 가치 선별 0/1회 → 종류별 저장)
```

**일반 실행의 문맥 연속성**: 단순 요청도 EXECUTE의 기존 문맥과 세션을 사용한다. 명시 태그는 `#repair > #think > #execute` 순이다. 공통 프롬프트·어휘·회상·모델 기어를 유지하며 별도 단기 세션으로 전환하지 않는다. 과거 별도 실행의 미전달 결과는 같은 대화·행위자의 일반 실행에서 회수하고 정상 응답 뒤 전달 완료를 기록한다. [문맥 정책](../../docs/MODEL_CONTEXT_POLICY.md#일반-실행의-문맥-연속성-2026-11-10-사용자-결정).

- **연상기억**: 파이프라인 최상단에서 1회 생성 — 공통 흐름 `associative_recall`(2026-09-18)이 정책 표대로 해마(`<execution_memory>`)·심층 지도/선택(`<memory_map>`/`<recalled_memory>`)·가이드 목차·손발·수리 결말·결정 원장을 한 묶음으로 조립하고 분류 뒤 `recall.presented` 로 제시를 기록한다. 네 호출 지점(파이프라인·에이전트 간 통신·조종실 검증창·스위치)은 같은 흐름을 쓴다
- **분류 실패 경계**: 분류 응답은 허용된 단일 토큰만 채택한다. API 오류·빈 응답·잘못된 출력은 실패로 기록하고 기존 기본 경로 `EXECUTE`로 간다. OpenAI SDK 계열 동기 호출은 스트림 오류와 부분 응답을 성공 텍스트로 반환하지 않는다. [ep3796 오류 전달 수리](../../docs/EPISODE_3796_CLASSIFICATION_FAILURE_2026_09_15.md).
- **단일 검색**: 검색 1회로 top_score까지 확보 (이전 3회 중복 호출 제거, 2026-05-17)
- **해마**: `ko-sroberta-multitask` 기반 fine-tuning과 저장 용례 회상. 라이브 모델은 2026-10-06 세대이며 10-21 후보는 동일 평가에서 저장 용례 회상이 떨어져 미채택했다. 과거의 약 99% 측정치를 현재 과제 전체의 정확도로 일반화하지 않는다. 세대·비교 지표는 [memory.md](memory.md), 재학습 절차는 `data/guides/hippocampus_retraining.md`를 따른다.
- **심층메모리**: 재학습하지 않는 기본 `ko-sroberta-multitask` 인코더로 검색한다. 2026-09-17 해마 인코더와 분리했으며, DB의 인코더 표식이 다르면 사용 전에 재색인한다.
- **점수 정규화**: 모든 검색 경로(시맨틱·하이브리드·FTS5 폴백)에서 0~1 보장
- **의식 감독 통합(2026-09-10)**: `conscious_supervisor`가 계획·재규정·중간 점검을 책임지고, `supervisor_runtime`이 공통 `AIAgent`의 의식 역할을 호출한다. 실행자의 별도 보고 없이 `supervision_bus`의 실제 도구 경계와 `supervision_watch`의 시계·로그 증분을 읽는다. `agent_id + task_id`로 턴을 격리한다. 에피소드는 시작부터 task를 가지며 HTTP·외부 채널은 시작 전에 발급한다. 공통 인지 진입은 에피소드 신원을 워커에 복원하고, 누락된 호출에는 새 ID를 부여한다. 시스템 AI와 프로젝트 에이전트 모두 의식 초안을 같은 턴 저장소에 인계한다. 최종평가는 `final_evaluator`가 사용자 원래 목표·명시 정정과 최종 응답·제출물 전문만 도구 없는 평가자에게 전달한다(2026-11-07 목표–결과 비교로 축소). 실행 원장·인용 원문·연구계획은 재감사하지 않는다. `supervision_store`의 버전·SHA-256으로 평가 중 응답·파일 변경을 차단하며 모델의 페이지 열람 영수증을 요구하지 않는다. 같은 결과 문자열과 비교 판정을 전송하며 최종 평가에서 실행자를 다시 호출하지 않는다. 자기수리는 저장된 완료 기준을 재기동 뒤에도 유지한다.
- **심층실행(2026-11-15)**: THINK 턴에서 실행자가 정해진 지점마다 `reframe(kind="checkpoint")`로 돌아오고, 의식이 그때까지 알게 된 것으로 방향을 다시 본다. 단계(되돌아보는 횟수)는 THINK·EXECUTE 분기와 사용자의 주문만 정한다. 자기수리 턴에도 돈다(2026-11-17) — 의식이 새로 규정한 수리가 사본에서 일하는 동안(정본 반영 전)에만이고, 사용자의 말로 이은 수리는 앞선 턴이 남긴 횟수만 잇는다(횟수와 작업 메모는 수리 인계 기록의 `deep` 칸으로 재기동을 넘는다). 하네스가 자동으로 잇는 수리 턴·업무 도중의 한정 수리·정본 반영 뒤에는 없다. 이 턴에 몇 번 도는지는 `turn_plan` 하나가 정해 감독과 실행자 안내가 같은 값을 쓰고, 사용자가 주문한 단계가 돌지 않으면 그 사실을 실행자에게 알리고 사건 `deep.not_applied`를 남긴다. `deep_execution.py`가 단계·되돌아보기·작업 메모를 맡고(끝에서는 의식을 따로 부르지 않는다 — 결과 확인은 선택된 독립 검토의 몫, 2026-11-16), 감독의 감시 주기·도구 경계·`reframe` 분기에 연결된다. 정본 `docs/DEEP_EXECUTION_DESIGN_2026_11_15.md`.
중간 검토의 촉발 조건도 전달 시 다시 확인한다. 실행 전 IBL 검사 실패의 연속이 끝났으면 해당 촉발 지적을 회수하고, 목표 자체에 대한 독립 지적은 현재 근거 재확인 표시와 함께 유지한다. 다른 조회의 성공으로 미해결 원천 오류를 지우지 않으며 과거 실패 원장도 보존한다.

- **문제공간차트**는 한 턴의 길 기록이다(`backend/cognition/problem_chart.py`, 설계 `docs/PROBLEM_SPACE_CHART_REDESIGN_2026_11_26.md`). 목적은 셋이다. 지나온 갈림을 순서대로 남기고, 가지 않은 길과 닫은 길을 이유·조건과 함께 간직하고, 막힌 자리에서 그 자료를 판단 앞에 놓는다. 기록은 쌓이고 덮어쓰지 않는다. 쌓이는 것은 실행자의 걸음(`reframe(kind="chart")`의 `chart={branch, judgment, state, reopen, others}`와 `evidence`·`progress`), 의식의 지도(되돌아보기에서 다시 꼽은 길과 판정의 원문), 재규정, 연구 질문에 저장한 판단의 영수증이다. 심층실행의 작업 메모가 곧 이 차트다. 길의 상태(가는 중·닫음·안 감)는 실행자가 칸으로 적은 것만으로 만들고, 의식의 글은 쪼개지 않는다. 크기를 넘는 걸음은 자르지 않고 거절하며 걸음 수에는 상한이 없다. 읽는 자리는 실행자(막혔을 때 차트를 읽는다), 되돌아보기, 실패·반복·정체 때의 감독 검토, 재규정이다. 판단 앞에 놓는 글이 설정값(`deep_execution.chart_chars`, 기본 12,000자)을 넘으면 앞선 기록을 한 줄씩으로 줄이고 빼지는 않는다. 막힌 자리에서 감독이 내린 판정(방아쇠·판정·이유·교정)도 그 자리에 쌓인다. 걸음·읽기·점검 거절은 감독 사건(`chart.step`·`chart.read`·`deep.checkpoint_rejected`)으로 남고, 차트 글은 되돌아볼 때와 턴을 닫을 때 저장돼(`chart.snapshot`) 주행기록의 원문 목록에 "문제공간차트"로 오른다. 턴을 닫을 때 최종 답변이 도착 기록으로 마지막에 실리고(앞 2,000자와 전체 길이), 끝난 턴의 차트는 열려 있던 길을 "끝날 때 가던 길"로 적는다 — 길의 끝은 몸이 아는 사실이라 실행자에게 따로 시키지 않는다. 연구 자료실이 붙은 턴의 길 상태에는 연구 질문에 적어 둔 다음 조사와 확인하지 못한 것(`gaps`)이 실린다. 길 상태는 의식이 마지막으로 다시 꼽은 길(닫힌 길·새로 열린 길)이 어느 기록에 있는지도 가리킨다 — 지도는 산문 그대로 두고 자리만 적는다. 되돌아보기는 막혀서 가지 못한 길도 닫힌 길로 적어 다시 열 조건을 붙이고, 차트에 번호가 붙은 길은 그 번호와 이름으로 가리키며 새로 꼽는 길에는 번호를 붙이지 않는다. 수리 인계 기록에 실려 재기동을 넘는다. 다른 턴으로 자동으로 넘기지는 않는다. 다른 턴은 일화 기억에 실린 실행 번호로 그 턴의 실행 기록을 열어 읽는다: `[self:body]{op:"trajectory",view:"trace",episode_id}` 응답의 첫 칸 `path`에 그 턴의 차트를 줄인 글(닿은 곳과 길의 상태를 먼저, 마지막 지도는 원문, 지나온 걸음은 기록마다 머리 한 줄)이 실린다. 일화 기억 구획은 번호가 무엇을 여는지와 여는 법을 스스로 말하고, 차트가 남은 실행의 줄에는 "길 기록 있음"이 붙는다. 턴 저장소의 다른 파일은 7일 뒤 지워지지만 차트(손잡이와 마지막 판본)는 그 실행의 일화가 남아 있는 동안 남는다(2026-11-27 판정). 손잡이가 자기 일(task_id)을 적어 두어, 사건 파일이 지워진 뒤에는 그것으로 저장소의 주인을 확인한다. 일화가 지워지면 차트도 다음 청소에서 지워진다. 연구에서 다음 턴까지 이어 갈 판단은 해당 대화의 연구 질문 판본에 저장하며, 그 실행에서 커밋된 판본은 차트의 걸음 자리에 영수증 한 줄로 실린다. 실행자가 점검할 때 이번 구간에 적은 걸음(연구 자료실이 붙은 턴은 저장한 연구 판단 판본) 또는 판단을 유지한 이유(`unchanged_reason`)가 있어야 회차를 사용한다. 빠뜨리면 같은 관측으로 보완한다. 연구 턴인지는 자료실이 붙어 있는가 하나로 정하고 안내와 점검이 같은 답을 쓴다. 차트가 막힌 자리의 다음 행동을 실제로 바꾸는지는 재지 않았다(설계 7절의 효과 시험은 2026-11-27 결정으로 하지 않는다). [연구 판단 기록](../guides/research_questions.md)
- **실행 상황과 복구 판단**: `Situation`은 실제 호출·판본·효과 미확인을 원장 참조로 전달하고, `recovery_projection`은 실패 사실과 소유자 해소 근거·감독의 의미 판단을 구분한다. 무관한 조회 성공은 원래 실패를 닫지 않는다. 복구 방법은 실행자가 같은 도구 루프 안에서 선택하고, 명시적으로 선택된 감독·검수는 목표와 근거를 판단한다. 미해소 사건의 존재만으로 종료 응답을 보류하거나 실행자를 재호출하지 않는다. `task_continuation`은 능력 교정의 추가 실행 소유권을 확인한다. 의식 없는 실행에 감독·최종평가를 새로 만들지 않는다. 수리의 성공과 원래 업무의 완료는 별도로 판정한다. [지원 범위와 검증](../../docs/FAILURE_RECOVERY_REPAIR_DESIGN_2026_11_04.md#13-2026-11-07-관측과-종료-판단의-책임-분리).
- **선택한 독립 검토의 입력**: 최종 응답의 로컬 파일과 전달 대기 초안·알림을 실제 바이트로 고정한다. 파일 생성 방식은 수집 조건이 아니며, 보고서 내부 링크는 따라가지 않는다. 전체 입력은 기존 모델·전송 한도를 통과해야 하고 조용히 발췌하지 않는다. 초과·전송 실패·판본 변경은 미완료로 남긴다. `method=goal_result`는 목표 부합성 비교를 뜻하며 외부 사실의 독립 검증이 아니다. 사용자가 요청에서 가리킨 문서(설계서·공고·양식)는 의식이 `goal_documents`로 경로를 적고, 감독이 규정이 선 시점의 원문을 떠 두었다가 목표 쪽 구획 "사용자가 가리킨 문서"로 싣는다(2026-11-20) — 의식의 규정·해석은 여전히 평가에 들어가지 않는다. [현재 책임과 검증](../../docs/FINAL_GOAL_RESULT_COMPARISON_2026_11_07.md).

- **비용과 호환 경로**: 정상 조회에는 의식 호출을 추가하지 않는다. 중간 검토는 기본 최대 2회·최소 240초 간격이다. 계획·중간 검토 몫과 최종 검수 여력을 나누되 소프트 배분 초과로 진행 중 판정을 폐기하지 않는다. 전체 작업의 명시적 한도는 실행·의식·내부 원샷의 공통 원장이 소유한다. 기본 IBL 입력은 짧은 능력 지도이며 상세 계약과 큰 결과는 기존 도구의 읽기 인자로 조회한다. 빈 평가 응답·오류·최종 제출물 읽기 실패·지문 불일치는 미완료로 남긴다. 최종평가는 한 번 비교하고 마치며 UNKNOWN·미달 뒤 증거 회수나 자동 재실행이 없다. GoalEval 호환 경로도 독립 검토가 선택되었을 때 사용자 목표를 비교하며 의식이 별도 완료 기준을 생성해야 한다는 조건은 없다. 기준 없는 자기반성 우회 호출은 없다. 의식 없는 EXECUTE는 실패·쓰기·반복·지연 때문에 감독·평가로 승격하지 않는다. 이 경로의 알림·스크립트 산출물은 검수 대기열 없이 전달하고, 과제 완료는 기존 실행자 원장 경로로 처리한다. 정상 에피소드가 task 누락으로 그 경로에 빠지지 않도록 공통 진입에서 보완한다. 에피소드의 `NULL`은 검수 미실행이며 실패를 뜻하지 않는다.
- **반복과 진척의 관측(2026-10-24·26)**: 공통 감독은 직전 호출 하나가 아니라 최근 24회 안의 최대 8호출 순환을 비교해 교대 재시도도 반복으로 잡고, 세 번 반복되면 기존 검토 예산으로 넘긴다. `advise`는 입력과 실제 결과 지문을 함께 받아 한 실행 수명 안에서 같은 입력·같은 결과의 연속 횟수만 알리며, MCP의 독립 체인은 퇴장했고 직결·MCP가 백엔드의 이번 실행 상태를 공유한다. 실제 진행이나 새 결과는 반복 이슈 세대를 닫아 오래된 지시를 폐기한다. 자동 재시도·행동 변경 명령은 붙이지 않으며, 감독기에 전달하는 작업 상태의 진행량도 축약하지 않는다. 감독 원장은 대화 DB·소유자·세션별로 격리해 독립 작업이 부모 참조를 끌어오지 않는다(2026-10-23). [관측 수리 5단계](../../docs/OBSERVATION_BASED_REPAIR_DESIGN_2026_10_26.md#12-구현관측-기록).
- 신규 증류는 최종 실행 모델·핀과 원문을 동결한 영속 작업이다. 가치가 불확실하면 저장하지 않고,
  빈 결과를 정상으로 둔다. 저장 오류는 판단을 재사용해 재개하며 후보 영수증으로 중복 효과를 막는다.
  포식 브라우저도 실제 관측을 가진 같은 큐를 사용한다. [구현과 한계](../../docs/UNIFIED_DISTILL_2026_09_21.md).
- **포식 의미와 근거**: 실제 읽기·목록 경계의 관측 영수증 → 통합 증류의 의미·범위 선택 →
  장소 문서의 단언·근거 보존 → 장소 검색 → 반환할 단언의 근거 대조로 연결한다.
  특정 파일의 의미도 저장하되 `generalizes:false`로 상속을 제한한다. 출처·범위 해소와
  판본 비교는 datastore 공통 모듈이 맡고, 추가 증류 모델이나 상시 재독 루프는 없다.
  문서가 정본이고 DB는 재생성 가능한 색인이다. 변경 여부와 해석의 타당성은 별개이며,
  미지원·미확인 근거는 unknown으로 남긴다. [저장·회상 계약](memory.md#포식-의미와-관측-판본-2026-10-18).
- 상세: `data/system_docs/memory.md`

## 사용자 표면 — 런처의 세 모드 (트릴레마)

위 인지 파이프라인은 **자율주행** 모드의 내부다. 같은 IBL 신경계 위에 사용자가 직접 모는 세 표면이 있고, 각각 {속도·표현력·주권} 중 둘을 갖고 하나를 내준다.

| 모드 | 무엇 | 비용 | 큐레이션 |
|------|------|------|----------|
| 자율주행 | 의도 → 플래그십 AI가 다단계 처리 (위 파이프라인). 구 '프로젝트' | 비쌈(Opus급) | AI |
| 조종실 (구 '수동'→'계기판', 2026-07-03 개명) | 경량 모델이 자연어→IBL 번역(해마 기반) → 효과 dry-run 검수 → 실행 → (승인 시) 해마 증류. 컴파일러 프론트엔드: 모델은 번역만, 지능은 IBL 어휘에 누적. 여기에 시스템 상태·모델 기어 레버·프레즌스·주행기록이 모여 **자율주행을 포함한 전체를 감독·개입하는 조종실**로 승격(내부 탭 키는 `manual` 유지) | 거의 0 | 인간+언어 |
| 앱 | 결정화된 sense 호출을 아이콘/GUI로 직접 조작 (부동산 실거래가·상권, 도서검색). 구 '액션' | 0(코드 실행) | 결정화된 워크플로 |

**생애주기**: 새 일은 자율주행이 탐색 → IBL 흔적이 조종실 초안으로 → 검증된 고빈도 워크플로가 앱으로 결정화. *굳히는 건 증명된 것만.*

**결정화는 사용 가능한 연결로 전달해야 한다.** 검증된 함수·스크립트와 현재 반환 계약을 가이드·회상에서 찾기 쉽게 제공한다. 사용률이나 셸 호출 감소를 성과로 삼지 않으며, 같은 품질에서 전체 왕복·시간·토큰이 줄었는지 판단한다. 셸을 막아 사용을 강제하는 대신 도구 사이의 값 전달·실패·재개를 IBL 조합이 줄이게 한다.

- 조종실: `backend/surface/api_ibl.py` (`/ibl/translate`·`/ibl/validate`(dry-run)·`/ibl/execute`·`/ibl/distill`) + `frontend/src/components/ManualMode.tsx`. 부작용 step은 명시적 확인 게이팅, 해마 증류는 사용자 승인 시에만.
- 앱: **선언 기반 단일소스**. 각 계기는 IBL 액션의 `app:` 블록(`data/ibl_nodes_src/`)이고 `/launcher/instruments`로 자동 파생 → **데스크탑(`GenericInstrument.tsx`)·원격 런처·폰이 같은 선언을 같은 어휘로 렌더**(app 블록 1개 = 전 표면 동시 등장). 어휘: modes 탭, view 프리미티브 12종(metric/kv/kv_list/card_list+드릴/image_grid/sparkline/list_action/thread/form/editable_list/map(인터랙티브 leaflet)/calendar), `on:` 뷰-이벤트(지도 moveend→재조회·marker_click→IBL 액션 또는 `{stream:true}`→HLS 영상), filter 필터칩(정적 단일선택 재조회 + 동적 `from_field`=결과-필드 distinct 칩, 클라이언트 측 거르기), 표시 템플릿 `{path|filter}`. 0토큰 IBL 직접 실행. escape hatch 2층: OVERRIDES(photo 풍부창·네이티브 창 등 손제작 풍부판) + STATIC_DOMAINS(부동산 실거래가·길찾기 등 렌더 어휘 밖 — 2026-06-29 상권은 인터랙티브 map+동적필터+드릴로 흡수돼 은퇴). `build_ibl_nodes --check`에 app 블록 정합성 합류.
- **작업 공간 앱**(2026-10-02~): 계기(`app:` 블록) 어휘 밖의 손제작 독립 창 둘과 선언형 계기 하나 — 문서(2026-10-06부터 선언형 계기 `data/instruments/document.yaml` + 뷰 `engine`; 빈노트와 옛 문서 창을 흡수, 단독 창 `#/documents` 는 같은 계기를 띄우는 `DocumentApp.tsx`, 엔진 I/O 는 `api_documents.py`)·스프레드시트(`SpreadsheetWorkspace.tsx`·`api_spreadsheets.py`)·코딩(`CodingWorkspace.tsx`·`api_coding.py`). 문서·시트는 공통 사무 기반(`datastore/office_store.py`, `services/office_sessions.py`·`office_resources.py`·`resource_links.py`) 위에서 **엔진 초안과 원본 저장을 분리**한다: 편집 엔진(로컬 ONLYOFFICE, HWP/HWPX 는 로컬 RHWP)의 콜백은 초안만 남기고, 원본 파일 교체는 앱의 명시적 저장이 원본 해시·세션 세대·작성 권한을 확인한 뒤 원자적으로 한다. AI 변경안은 모델이 실행 코드를 만들지 않고 공식 플러그인의 고정 명령으로 적용된다(문서=책갈피로 고정한 선택에 변경 추적, 시트=범위 값·수식 변경안과 적용 전후 대조). 코딩 앱은 과제마다 worktree 를 따로 두고 실행자를 교체 가능하게 연결하며(`providers/coding_profile.py`, `services/coding_{workspace,runs,git}.py`), 쓰기 경계는 OS 이음매 `base/coding_process.py` 가 진다 — macOS 밖에서는 경계를 보장할 수 없어 실행을 거절한다. IBL 연결은 `self:document`·`self:sheet` 의 세션 op(어휘 증식 없음). 설계·구현 상태: `docs/{DOCUMENT,SPREADSHEET,CODING}_APP_DESIGN_2026_10_02.md`.
- **UI 국제화**(2026-10-01~): 한국어 소스가 정본. Vite `uiCatalogPlugin` 이 dev/build 때 React·원격 셸·X-Ray 의 표시 문구를 수집해 카탈로그를 만들고, 번역은 몸의 모델 설정을 따르는 백그라운드 원샷 호출이 **빌드 시점에** 번역 메모리(`frontend/i18n/translations.json`)를 채운다. 런타임은 네트워크 번역을 하지 않는다. 미번역이 하나라도 남으면 빌드가 실패하고 마지막 정상 산출물을 덮지 않으며, 원격 셸은 원문 지문이 맞지 않으면 한국어 셸로 폴백한다. 언어 추가는 `languages.json` 한 줄이다. 계약·검사: `frontend/i18n/README.md`.
- `_raw: true` 파라미터는 `postprocess:compress`(액션 결과의 AI 요약)를 우회한다 — 다만 **현재 그 블록을 선언한 액션은 0개**다(2026-06-27, 검색계가 `records`/`items` 구조화 통화로 옮겨가며 compress 폐지 — 압축이 통화를 문자열로 파괴하던 결함). 엔진의 기계는 남아 있고 선언만 비었다.

## 시스템 구조
디렉토리 트리는 **system_structure.md** 참조 (의식·실행 프롬프트의 구조 정전. 평가자는 사용자 목표와 최종 결과를 받아 이 문서를 주입하지 않는다).

### 백엔드 층 구조 (2026-08-05 물리 이동)

backend 는 평면 폴더가 아니라 **층=디렉토리**다. 의존은 아래→위 **한 방향만** 흐른다:

```
base → datastore → ibl → cognition → services → surface
```
(층별 모듈 수는 아래 '시스템 통계'의 빌드 파생 구간 — 산문에 적으면 다음 커밋에 낡는다.)

- **왜 층인가**: 모듈이 평면으로 쌓이면(이동 당시 195개) "누가 누구를 부르는가"가 사람 머릿속에만 남는다. 층은 그 규율을 **디렉토리 위치로 강제**한다 — 물리 위치가 곧 선언이고, 일반 모듈은 소유 층의 직속 파일이어야 한다. 경로 이동이 곧 층 변경이며 별도 이름 등록표는 없다.
- **가드**: `scripts/check_backend_layers.py` — 층 미배정 모듈·역방향 간선·교차층 순환을 잡는다. 동결 부채 `BASELINE` 7간선(전부 한 방향 상향 읽기, 순환 0)은 **신규 추가 금지**이고, 위반이 사라지면 가드가 목록에서 지우라고 요구한다. pre-commit + 일일 건강 점검 양쪽에 합류.
- **모듈 이름은 평면 유지**(`import ibl_engine`) — `backend/boot_paths.py` 가 층 경로를 `sys.path` 에 얹는다. 그래서 이동이 import 를 깨지 않았고, **그래서 조용히 낡을 수 있다**(코드베이스 지도가 반년 가까이 평면 구조를 그리고 있었다).
- **새 backend 모듈 규약**: 소유 층 폴더 바로 아래에 두며 동명 파일은 금지 · 스크립트는 맨 위에 `import boot_paths`.
- ★층 가드가 실제로 잡은 것: `ibl_routing`(ibl 층)이 `api_pcmanager`·`api_photo`(surface 층)를 직접 부르던 역전 → 창 열기 pending-queue 를 `backend/base/window_requests.py` 단일 저장소로 **의존 역전**해 해소. 층은 장식이 아니라 설계 압력이다.

## 핵심 컴포넌트

### 통합 AI 아키텍처 (6-Node + 쉘)
시스템 AI와 프로젝트 에이전트가 **동일한 `AIAgent` 코어(ai_agent.py) + 동일한 최상위 도구 7개**를 공유. `_is_system_ai` 플래그가 IBL 접근 노드 범위만 분리 (시스템 AI: 전체 노드, 프로젝트: 허용 노드).

**최상위 도구 7개**: `execute_ibl` / `run_command` / `todo_write` / `ask_user_question` / `enter_plan_mode` / `exit_plan_mode` / `read_guide`.
- 코드 실행은 **write→run 패턴**: 멀티라인은 `[self:write]`로 파일에 쓴 뒤 `run_command`로 실행, 한 줄은 `run_command "python3 -c '...'"`. 별도 Python/Node.js 실행기 도구는 없다 (이스케이프 충돌과 traceback 손실을 피하기 위해 제거됨).
- 인지 도구(todo/ask/plan)는 IBL 경유 불가(파라미터 구조 불일치)하여 별도 최상위. 상세 도구 schema는 `tool_loader.build_execute_ibl_tool()` 등 참조.

IBL 노드/액션 정의는 **ibl.md** 참조. 프로바이더는 **technical.md** 참조.

### 프롬프트 빌더 (prompt_builder.py)
문맥 압축은 모델 한도 근처에서만 수행한다. Codex는 카탈로그의 최대 창,
Claude Code는 CLI 기본 정책, API는 모델별 입력 예산을 사용한다.
별도 저수위 CLI 세션 리셋은 기본 해제했다. 세션을 새로 여는 것은 사용자가 대화창의 "새 세션"으로 한다 — 대화창 머리에 그 대화 세션의 실행자 CLI 세션 크기(마지막 라운드의 문맥 토큰)를 숫자로 보인다(2026-11-17 사용자 결정. 문턱·경고·자동 판단 없음. `chat_session_service.context_size` → 세션 스냅숏의 `context`, 크기의 정본은 `data/<공급자>_session_sizes.json`). [정책·한도·검증](../../docs/MODEL_CONTEXT_POLICY.md).

시스템 AI와 프로젝트 에이전트는 같은 빌더로 조립되며, 프롬프트 캐시 prefix 를 지키기 위해 두 층으로 나뉜다:

- **안정부(system_prompt)** — 현재 날짜(일 단위) → `base_prompt_v7.md` → `<system_structure>` 정체성 코어 → 조건부 프래그먼트(`06_git`·`09_delegation`·`10_system_ai_delegation`) → IBL 환경(`ibl_access.build_environment`: 압축 문법서 + 허용 노드의 액션 카탈로그 + 상시 관용구) → 프로젝트 에이전트만 `<project_memory>`(폴더 포식 문서) → `# Role`(`system_ai_role.txt` / `agent_<이름>_role.txt`) → `# Notes` / `# 시스템 메모`.
- **가변부(`<turn_context>`, 사용자 메시지 앞)** — 분 단위 시각 → 실행기억(해마 회상 + 심층 지도 + 가이드 목차) → 모델명 → 의식이 고른 주 가이드 본문(첫 항목만)·추가 후보 이름 → 수리 턴 교리(RED 그랜트 때만).
- **현재 실행 요청** — `compile_user_command`가 의식의 `task_framing`을 중심 명령으로, 완료 기준·전제·유용한 방법을 그 아래 전달한다. 사용자 원문은 목적·명시 조건·권한의 근거로 보존하며 `source=consciousness`인 생성 내용을 사용자 직접 발화로 인용하지 않는다. 최초 인계와 재규정이 같은 표현을 사용한다.
- **전문가의 접근과 심층연구**: 의식은 일반 작업에서도 전문가라면 문제를 어떻게 구성·분해하고 어떤 증거·비교로 판단할지와 이유를 `capability_focus.hint`로 전달한다. 심층연구의 최초·중요 개정에서는 `deep_research.md`와 관련 맥락을 받아 그 접근에 기반한 계획 본문을 한 번 작성한다. 하네스가 저장·확인한 본문·경로·판본을 실행자에게 전달한다. 유효한 기존 계획은 작성 호출 없이 재사용하고, 실행자는 조사·세부 방법 조정·진행 갱신을 맡는다. 계획 재심사·JSON 정정 반복·keep/patch/revise 프로토콜·가이드 접근 금지는 없다. 문서 경계·활성 실행·판본 검사는 유지한다.

의식·의식 감독·무의식·최종 평가자·경험 증류·가이드 순찰·IBL 번역·자동응답은 각자 다른 조립을 갖는다. **어느 에이전트가 무엇을 어떤 순서로 읽는지는 런처 안경 메뉴 → 프롬프트 구성** 표면이 정본 빌더를 그대로 불러 조각별 분량과 본문으로 보여준다(`backend/cognition/prompt_composition.py`, `/prompt-composition/*`). 문서의 조립 순서 서술이 표면과 어긋나면 표면이 맞다. 안경 메뉴의 도구 창(프롬프트 구성·가이드 파일·내 어휘)은 Electron 에서 런처 안 모달이 아니라 **독립 OS 창**이다(`frontend/electron/windows.js` `createToolWindow(kind)` — kind 별 싱글턴, 내 어휘만 폴더별; IPC `open-tool-window`), 웹 표면은 같은 창의 해시 라우트(`#/prompt-composition`·`#/guides`·`#/vocabulary`). 가이드 파일 창은 `data/guides/*.md` 를 등록(guide_db)·신선도·예산과 함께 보여 주고 본문을 고쳐 저장한다(`/guides`, `guide_registry.guide_catalog` — 폴더가 정본이라 '등록만 있고 파일 없음'·'파일만 있고 미등록'을 숨기지 않는다). 정본 `docs/PROMPT_COMPOSITION_SURFACE_2026_09_13.md`.

### 프롬프트 XML 구조 / AI 프로바이더
모든 프롬프트의 XML 태그 구조와 지원 AI 프로바이더 목록은 **technical.md** 참조.
프로바이더는 모두 실시간 스트리밍 지원 (`process_message_stream()`, 이벤트: `text`/`tool_start`/`tool_result`/`thinking`/`final`/`error`).
생성·클라이언트 초기화·역할 옵션은 `providers.create_initialized_provider`가 맡고, 모델 선택과 원샷/변이형 세션의 캐시 분리는 `model_resolver`가 소유한다. 온보딩은 초기화 성공 여부·소요 시간을 검사하므로 원시 `get_provider`를 사용한다.

티어 설정의 조회·기본값·실행 디스크립터·명시적 저장도 `model_resolver`가 소유한다. `.env`의 제공자 키가 우선이며 같은 설정의 옛 키는 이행용 대체값이다. 키 불요 제공자는 옛 키를 전달하지 않는다. 옛 중급 getter의 고급 키 대체는 같은 제공자일 때만 가능하다. 설정 편집은 손상 파일을 덮지 않고, 키 저장 실패를 성공으로 표시하지 않는다. 옛 경량 파일은 새 파일이 없을 때만 읽으며 조회가 파일을 이전하지 않는다. 저장 시 키를 먼저 옮긴 뒤 설정을 원자적으로 교체하고 모델 캐시를 비운다. 티어·기어·별도 비전 파일의 물리 경계와 명시적 역할 핀은 유지한다.

### 위임 체인 시스템 (Delegation Chain)
에이전트 간 협업을 위한 핵심 메커니즘. 두 가지 위임 방식이 있고, 그 위에 **행위자 봉투**가 흐른다(상세=communication.md):

**1. 동기/비동기 위임** (기존)
- `[others:delegate]`/`[others:delegate]{scope: "cross"}`를 통해 작업을 위임하고 결과를 자동으로 보고받음
- 순차 위임: `completed[]` 사이클 병합으로 이전 결과 보존
- 병렬 위임: EXCLUSIVE 트랜잭션 내 원자적 `responses[]` 추가로 race condition 방지
- 시스템 AI 위임: 3-레이어 감지 (도구명 / IBL 결과 / DB pending)

**2. 스케줄 기반 위임** (Phase 27)
- 에이전트 소유 스케줄: 모든 스케줄 이벤트에 `owner_project_id`/`owner_agent_id` 부여
- 크로스 위임: `target_project_id`/`target_agent_id` 지정 시 대상 에이전트 소유로 등록
- `calendar_manager.py`가 실행 시 소유 에이전트의 컨텍스트로 파이프라인 실행

**행위자 3칸 봉투 (2026-08-21)** — 위임은 사람이 아니라 다른 실행 주체가 몸을 쓰는 자리라, 누가·무슨 과제로·어디서 왔는지가 따라다녀야 한다.
- `thread_context`는 실행 신원을 소유한다. `execution_workers`는 매 제출 때 thread-local 전체와 contextvars(비용 원장·궤적 포함)를 함께 캡처하고 종료/예외 때 워커의 이전 문맥을 복원한다. 각 역할의 풀 크기·수명은 호출자가 유지하며 중첩 each/parallel 풀을 하나로 합치지 않는다. 동기 핸들러 타임아웃은 별도 데몬 스레드에 같은 승계를 적용한다. `/ibl/execute`는 요청 봉투(env·헤더)에서 신원을 받는다(포털 경유는 `origin='portal'`).
- 무태스크 위임(스케줄러 하달·앱 버튼의 `[others:delegate]{scope:"system"}`)에는 러너가 태스크를 발급한다 — 그래야 그 런의 쓰기가 **3중 조인**(`write_ledger` → `episode_log` → `tasks`)에 닫힌다.
- 회상 어휘는 `[self:body]{op:"writes"}`(쓰기 관문 원장) + `{op:"changes"|"log"|"file"}`(git 원장).

**몸 대 몸은 위임이 아니다**: 이웃 *몸*에게 능력을 부탁하는 건 `[others:ask]`(자연어 → 상대 사전으로 컴파일 → 실행 → 통화 회신). 몸 사이 전용 특권 배관은 두지 않는다.

### IBL (IndieBiz Logic) 시스템
- 노드 기반 추상화: `[node:action]{params}` 문법
- execute_ibl + 범용 도구 + 인지 도구 (총 7개 최상위 도구 — 셸이 없는 몸(폰)에만 `execute_python` 이 추가로 붙는다)
- **6개 노드** — 총 액션 수·노드별 내역은 아래 '시스템 통계'(빌드 파생) 참조
  - **어휘는 작아지면서 세졌다** — 2026-08-05~17 개념중복 압축으로 163→144. 표준 수술 세 가지:
    ①**복합어를 지우고 보편어를 세운다**(`sense:pew_research`→`[sense:feed]{url}` — 사전은 −1+1 인데 차원은 늘고 중복 파서도 수렴)
    ②**같은 개념의 낱말을 축으로 접는다**(검색 5액션→`[sense:search]{source}` · 사업 4형제→`[self:ledger]{store, op}` · 연락처→`[others:neighbor]{op:"contact_*"}` · 라디오 재생제어→`[limbs:radio]{op}`)
    ③**절차는 낱말이 아니라 문장이다** — 오케스트레이션뿐인 것은 `[self:script]`(등록 스크립트)나 앱 인스턴스로 얼린다. "새 낱말 만들까?"의 기본 답이 "스크립트로 등록"인 것이 **반-어휘-증식 장치**다.
  - ★**계수만으로 생사를 판정하지 말 것**(2026-08-15 실측): `sense:search_local` 은 호출 계수 19였지만 결과를 낸 적이 없었다(후계 3건 vs 은퇴어 0건). 계수는 "호출됐다"이지 "쓸모 있었다"가 아니다 — **판별법은 핸들러를 열어 대체 경로를 실측하는 것**.
- **현재 작성 언어는 명시 값·함수 문법 한 벌**(2026-09-23 전환 완료)이다. 새 저장 원문은 `#!ibl edition=2`로 의미를 고정하고, 모델 도구는 별도 판본 선택 없이 이 문법을 기본으로 쓴다. 옛 저장본은 호환 어댑터가 원래 실행 의미를 보존한다.
  - 값은 List·Record·Text·Number·Bool·null·Unit·Result다. 목록에 가상 `.items`는 없고, 도구가 Record를 선언할 때만 실제 `.items`·`.text`를 고른다. 일반 문자열은 그대로이며 `f"${값}"`만 보간한다.
  - 함수는 `[def:이름]($첫인자,$선택=기본){...}` / `[fn:이름]{선택:값}`이다. 첫 인자가 파이프 자리이고 모든 외부 의존은 인자로 선언한다. 자유 변수·재귀는 거절하며 명시 `return`이 없으면 마지막 문장 값이 결과다.
  - `[table:each] { ... }`는 `$it`·`$i`를 제공한다. `mode`는 `map|flat_map|effect`, 실패 수집은 map의 `on_error:"collect"`만 허용하며 `Result`를 `is_ok/unwrap/error_of`로 다룬다. 순차 실패는 즉시 중단하고 계속할 곳은 `try/catch`로 명시한다.
  - `check:true`는 실행과 같은 컴파일러로 효과 없이 검사해 `valid|invalid|incomplete|failed`, 위치·호출 경로·기대/실제·AI 방문 상한을 돌려준다. 검사 결과는 실행 승인 토큰이 아니다.
  - 값·`source_complete`·증거는 분리한다. `value_wire`가 컨테이너 타입을 보존하고, `result_ref`로 큰 결과를 다시 읽으며, 중단 뒤에는 `resume:{run_id}`와 같은 code·inputs로 이어 완료한 외부 작업을 재실행하지 않는다.
  - 명세는 **ibl.md**, 주 작성 교재는 `data/guides/ibl_composition.md`, 상시 실행기 교재는 `data/common_prompts/fragments/12_ibl_only.md`, 과거 문법은 `docs/compatibility/`다.
- **액션 해석**: 직접 매칭만 사용 (verb 런타임 해석 제거)
- **구문과 실행의 단일 경로**: 현행 `ibl_v2_parser`·컴파일러·실행기를 사용한다. 표현식 파싱과 값 의미론은 `backend/common/`이 소유한다. 저장된 함수와 실행 용례도 같은 컴파일러로 검사하며, 이전 형식의 구현은 실행 번들에 포함하지 않는다.
- **값 의미론 단일 코어**(2026-08-25): `common/value_semantics.py`가 값 분류(null/bool/number/**datetime**/text/structure/other — datetime 은 2026-08-27 신설), JSON 구조 순회(dict=무순서 쌍·list=순서 열), 조건 동등성, 4상태 순서(작음/같음/큼/판정불능), 숫자 관측, 정렬 버킷(숫자→날짜→문자열→결측), groupby 엄격 식별자와 join/merge/dedup 관계 식별자를 한 벌로 소유한다. `table:filter/sort`·`[if]/[case]/repeat`·선언형 `response.sort`·집계·관계 연산은 의미를 재구현하지 않고 공통 결과를 자기 오류 봉투로 번역만 한다. `test_value_semantics_single_owner.py`가 대칭·추이·동등/순서/정렬 일치와 사적 정책 함수 재도입 금지를 지킨다.
- **프롬프트 가독성**: 액션에 category 태그 부여 → `<action-categories>`로 그룹 표시 (순수 표시용)
- **액션 라우팅**<!-- ROUTERS:START -->(액션 단위 실측, 합 171): handler 134 · system 27 · channel_engine 7 · driver 1 · workflow_engine 1 · trigger_engine 1<!-- ROUTERS:END -->
  - handler: 패키지 `handler.py` / system: 백엔드 내부 함수 직접 / channel_engine·driver: 채널·프로토콜 추상화 / workflow·trigger: 오케스트레이션 엔진
  - (`api_engine` 은 `api_registry.yaml` 실행 엔진 — 라우터 축이 아니라 별도 경로다.)
  - API 등록 여부·설정 조회·리로드는 `ibl_registry`가 소유한다. `system_tools`의 직접 등록 도구 호출과 `api_pipeline`의 YAML 선언 실행은 살아 있으며 `api_engine`이 실행한다.
- 공개 어휘는 코어·패키지 소스에서만 빌드한다. `api_registry.yaml`은 내부 API 연결 정의이며 `node`/`action_name` 등록은 빌드가 거절한다.
- 에이전트별 접근 제어: `allowed_nodes`로 노드 필터링
- 인프라 노드(`self`, `others`, `table`)는 모든 에이전트에 자동 허용 — 노드 yaml의 `always_on: true` 플래그가 단일 소스 (`ibl_access._always_allowed()`가 레지스트리에서 읽음)
→ 상세 문서: [ibl.md](ibl.md)

### $file:N 파라미터 시스템
IBL 파서 밖에서 코드나 긴 텍스트를 전달하기 위한 메커니즘:
- `execute_ibl`의 `files` 파라미터로 긴 콘텐츠를 별도 전달
- IBL 파라미터에서 `$file:0`, `$file:1` 등으로 참조
- IBL 파서가 파라미터 내부의 코드를 잘못 해석하는 문제 방지
- 코드 블록, 긴 텍스트, 멀티라인 콘텐츠에 적합

### 감각 피드백 (Sensory Feedback) 시스템
파이프라인으로 묶어도 AI가 각 단계의 결과를 전부 볼 수 있어야 한다는 원칙:

**Provider tool result 절삭 정책**
- 기본: 8KB → **16KB**로 확대
- 파이프라인 실행 시: `_action_count × 16KB`로 동적 확장 — 액션 수에 비례하여 결과 보존

**값·증거·표시의 분리**
- 현행 Runtime은 타입이 있는 값으로 계산하고 실행 원장에 호출·증거·영수증을 남긴다. 프로그램은 필요한 결과를 명시적으로 반환하며 실패 진단과 부분 자료는 `diagnostic`에 보존한다.
- 앱 응답은 `value`와 `value_wire`를 제공한다. 모델 경계는 원문을 먼저 저장하고 `value`의 제한된 표시 사본과 `result_ref`를 전달한다. 표시에서 생략한 wire와 본문은 원형 조회로 복원할 수 있으며, 페이지 실패를 완전한 값으로 처리하지 않는다.
- 중간 관측은 실행 증거와 원문 참조로 읽는다. `success`는 실행 상태이며 업무 자료의 `success`·`error` 키를 다시 실행 상태로 해석하지 않는다.
- 표시 한도와 전송 한도는 원문을 바꾸지 않는다. 이미지·실패 진단·재개 및 원문 참조를 유지하고, 제한에 따른 생략을 표시한다. 검증은 현재 결과 투영·원문 페이지 왕복·전송 한도 회귀가 맡는다.

**속도의 지렛대는 왕복 수가 아니라 '모델이 읽은 문자수'다**(2026-08-28 실측)
- 15일치 일간 보고서에서 벽시계가 IBL 조합 증가에도 접히지 않아 시간을 갈라 봤더니, 도구 실행은 총 시간의 한 자릿수 %이고 거의 전부가 모델 왕복인데 **왕복당 모델 시간이 읽는 양에 따라 20~28초로 움직였다**. 재는 계기가 없던 자리라 등록 스크립트 `에피소드통계` 에 **결과천자**를 신설했다 — `tool_result` 줄의 보이는 몫 + 절단 표식 `(+N자)` 의 숨긴 글자수를 더한 **정확값**(로그 절단은 기록을 자른 것이지 모델이 받은 결과를 자른 게 아니다). 옛 `...` 행은 하한 표지를 달고, 결과 줄이 없는 in-process 방언은 `None`(0 과 다름).
- 처방은 **읽기-접기**: 목록·후보는 표 꼬리로 얇게 흘리고 원문 정독은 선별 통과분에만. 경계 — 내용 판단에 필요한 정독까지 접지 말 것(두 단으로 나누는 것이 원리이지 깊이 제거가 아니다). 세 보고서 가이드 §0 에 조항으로 들어갔다.

**실패 규약**
- `>>`와 독립 문장은 기본적으로 **즉시 중단**한다. 빈 목록·빈 문자열·null은 실패가 아니며 `??`를 발동하지 않는다.
- 계속할 자리는 `[try] {…} [catch] {…} [finally] {…}`로 명시한다. 전건 실패를 값으로 보존할 때만 `[table:each]{on_error:"collect"}`를 쓰며, 권한 거절·취소·예산 고갈·프로토콜 미지원은 성공으로 바꾸지 않는다.

**검색 결과 후속 액션 안내**
- 검색 결과에 `_note` 필드로 후속 액션 안내 (crawl, video_transcript 등)
- AI가 다음 단계로 자연스럽게 이어갈 수 있도록 힌트 제공

### 감각 전처리 (Sensory Preprocessing)
액션 출력을 경량 AI로 압축해 컨텍스트 폭발을 막는 층. `data/ibl_nodes_src/<node>.yaml`의 `postprocess` 블록으로 액션별 선언한다 — 다만 **2026-06-27 이후 이 블록을 선언한 액션은 0개**다. 압축이 `records[]` 통화를 문자열로 파괴하던 결함이 드러나, 검색·여행계가 전부 **구조화 통화(`records`/`items`) + 사람용 `message`** 로 옮겨가면서 압축 자체가 필요 없어졌다(당시 은퇴한 액션명 `search_ddg`·`search_gnews`는 지금 `[sense:search]{source}` 로 접혔다).
엔진의 기계는 남아 있다(`ibl_engine.py`의 `_postprocess()`, 우회 플래그 `_raw`) — 되살릴 자리는 "통화가 아니라 산문을 내는 액션"뿐이다. 컨텍스트 폭발의 현행 대책은 압축이 아니라 **봉투 다이어트 + 스필**(위 감각 피드백 절).

### 연상기억 (해마 + 심층메모리)
fine-tuned 임베딩(768d)으로 과거 IBL 사례(해마)와 사용자 사실(심층메모리)을 단계 0에서 1회 검색해 모든 에이전트에 self-describing XML로 주입.
- 해마: 로컬 M4 Pro 재학습(라이브 세대·비교 지표 정본=memory.md). 성공 경험을 증류하되 학습 후보 채택은 동일 자료의 저장 용례 회상·경계 프로브를 비교해 결정한다.
- 심층메모리: 같은 모델 공유로 시맨틱 검색 (2026-05-16 도입)
- **장기 기억의 쓰기 입구는 하나**(2026-09-12): 최종 응답이 전달된 뒤 `distill_queue` → `cognitive_distill._after_response` 가 **사용자 원문**만 선별해 저장한다(이번 대화 밖의 지속 용도 `future_use` 를 대지 못하면 제외, 0건 저장이 정상, 출처에 최종 응답 SHA-256). `[self:memory]{op:"save"}` 는 저장도 대기열 적재도 하지 않고 `success:true, saved:false` 정책 안내(대화 중 `automatic_selection`)를 돌려주며, 사전에서 `side_effect:false` 라 이 호출만으로 최종 평가가 발동하지 않는다. 정본 `docs/MEMORY_FINAL_RETENTION_2026_09_12.md`.
- 상세 (단계별 흐름·증류 조건·DB 스키마·학습 절차): **memory.md**

### 몸 원장 (Body Ledger, 2026-08-21)
"몸이 언제 어떻게 바뀌었나"를 몸 스스로 회상하는 네 기둥. 계기는 `[self:grep]` 사건이었다 — 2026-08-05 층 분리 같은 **몸 개조가 회상 불가능**해서 낡은 가정이 6주간 잠복했다. 몸이 바뀌면 몸에 대한 가정이 깨지므로, 변화 자체가 연상 가능한 기억이어야 한다.
1. **소유 선언 레지스트리**(`backend/cognition/data_ownership.py`) — 데이터 가족마다 주인·수명·백업 계급을 선언. 새 데이터 가족을 만들면 `DECLARATIONS` 등재가 의무다.
   - **주간 감사 여섯**(`backend/cognition/weekly_audits.py`, 2026-09-07 넷·2026-11-14 둘 추가): 데이터 소유·문서 드리프트·**저장소 낭비**·어휘 개념중복·증류 고리의 생사(`distill_health`)·되풀이 실행 실패(`recurring_failure`). 정형(카덴스·self_checks 기록·개별 격리)을 이 모듈이 소유해 호출부가 감사 수만큼 자라지 않는다. 저장소 낭비 감사(`backend/datastore/store_waste_audit.py`, CLI `scripts/check_db_waste.py`)는 **살아있는 내용보다 껍데기가 큰 DB** 를 깃발한다 — 빈 vec0 청크(옛 sqlite-vec 이 회수 안 한 잔재)·미회수 프리페이지. 계기: `ibl_usage.db` 791MB 중 내용은 2.5MB, 698MB 가 유효 비트 전부 0인 빈 청크였다(같은 부류가 blog_insight.db 133MB). 청크 1개짜리는 **할당 단위**라 깃발하지 않는다(재구성해도 안 줄어든다). 보고만, 고치지 않음 — VACUUM·재구성은 백업이 앞서는 파괴적 작업.
2. **어휘**(`[self:body]{op}`) — 읽기 여섯: `changes`(최근 파일 변화, 미커밋 포함) / `log`(커밋) / `file`(한 파일의 일생, 이름변경·이동 관통) / `diff`(실제 바뀐 줄) / `writes`(관문 통과 쓰기) / `trajectory`(한 실행의 핵심 사건 순서 — hash·ref, 원문 아님). **쓰기 하나: `commit`(각인, 2026-08-27)** — 지정한 `paths` 만 원장에 기록한다(`message`·`paths` 필수, 관문 통과 필요). 명명 헌법 2조대로 `[self:commit]` 신조어가 아니라 몸 원장 낱말의 **굴절**로 들어왔고, 공유 인덱스 계약을 지킨다(남의 스테이징 생존 + 각인 후 인덱스 동기화). 부작용 op 라 fixture 를 두지 않는다(건강검진이 실행해 버린다) — 용례는 `data/guides/body.md`. 가드 `test_body_commit.py` C1~C8. 정본 = `docs/SELF_EVOLUTION_AUTOMATION_HANDOFF.md`.
3. **쓰기 관문 원장**(`backend/base/write_ledger.py`) — git 이 못 보는 런타임 쓰기(`data/`·`outputs/`)를 관문 통과 시 append-only 로 한 줄. 행위자(agent·task·origin)가 실려 episode·tasks 와 조인된다. ★**전수 감시 데몬은 두지 않는다**(관문 훅만) — 그래서 관문 밖 직접 쓰기는 원리적으로 미기록이고, `writes` op 는 그 **부분성을 정직하게 광고**한다. 폴링류(심장박동 가족)의 행위자 없는 쓰기는 6시간당 1건으로 압축.
4. **정본 서열** — git 커밋(사건) > `docs/`(설계) > `data/system_docs/`(장기기억). 하네스 뷰(`CLAUDE.md`)는 시스템 *바깥*이라, 바깥 뷰에만 있는 사실은 누출로 친다.

### 도구 패키지 시스템 (노드 구현체)
도구 패키지들이 IBL 노드의 실제 구현체로 동작(수는 아래 '시스템 통계'·목록은 packages.md — 둘 다 빌드 파생). 폴더 기반 탐지 + 동적 로딩. op 분기 패키지는 `_OP_DISPATCHERS` 표준 채택(2026-05-28~) — `build_ibl_nodes.py --check`가 AST 정확 비교로 src↔tool.json↔handler 일치 검증. 패키지 구조·설치·생성 절차는 **packages.md** 참조.

**보유 전체 사전집 vs 몸별 활성 원장 (어휘 레고박스, 2026-09-13)** — 사전집(`ibl_nodes.yaml`)은 `installed`·`not_installed` 양쪽 폴더의 **보유 전체**에서 빌드되고, 어느 묶음이 이 몸에서 깨어 있는지는 몸별 로컬 원장 `data/vocabulary/activation.json`(`backend/datastore/vocabulary_state.py`)이 유일한 정본이다 — 최초 이관 때 installed=활성·not_installed=잠듦으로 한 번 기록되고, 그 뒤 폴더 이름은 활성 의미를 갖지 않는다(PC·폰 선택은 동기화하지 않는다).
- **스위치는 빌드가 아니다**: 깨우기/잠재우기(`vocabulary_lifecycle.set_package_active` 하나)는 폴더를 옮기지도 파생물을 쓰지도 않고 원장 `revision` + 런타임 캐시(`ibl_routing.invalidate_runtime_caches`)만 바꾼다. 잠재우기는 파일·설정·용례·벡터를 **보존**한다 — 회상(`ibl_usage_rag`)·관용구·카탈로그 캐시가 `revision` 으로 활성 집합만 거른다. 새 묶음 등록·정의 변경은 보유 집합 변경이라 빌드가 따르며(가져오기 절차가 자동 수행) 둘을 구분한다.
- **호출 관문 두 층**: 잠든 묶음의 낱말은 로드 시 prune 되어 카탈로그·회상에서 빠지고(`ibl_registry` 의 `action_reason`), 직접 도구 호출도 `vocabulary_state.require_tool_active` 가 `tool_loader`·`api_engine`·`system_tools` 에서 거절한다("잠들어 있습니다 — 내 어휘에서 깨워 주세요").
- **필수어휘 보호는 선언 한 곳**: `data/vocabulary_policy.yaml`(`standard_nodes` + `required_packages`)을 잠재우기·제거·파일 가져오기·데스크톱 이동·`apply_edition`·빌드 검증이 전부 같은 곳에서 읽는다. 기능어 노드의 `always_on` 과 그 아래 사용자 묶음의 보호를 혼동하지 않는다. 사람 권한 게이트(`api_vocabulary.human_authority`) 밖의 AI 호출(`[self:package]{op}`)은 제안만 한다.
- **교환 단위 `.iblpack`**(ZIP: `manifest.json`+`ibl_actions.yaml`+`handler.py`+`examples.json`, `vocabulary_archive`/`vocabulary_import`): 가져온 묶음은 잠든 채 등록되고 용례는 해마에 시딩되며(`source=iblpack:<id>:<지문>`), 가져오기 중 핸들러를 import 하지 않는다 — 깨우기가 곧 코드 실행 허용이다. 옛 `===PACKAGE_START===` 텍스트 형식은 변환 입구로만 남았다. 정본 `docs/IBLPACK_FORMAT.md`.
- **저장고가 바뀌면 상주 AI 도 안다**(`18a5a1bc`): `agent_pipeline._refresh_execution_prompt` 가 매 턴 활성 사전으로 안정부를 다시 조립하고(같은 활성 집합이면 같은 prefix), 의식·순찰 경로도 `revision` 을 대조한다.
- **묶음 경계 = 실제 배포·활성 선택 단위**: 넓은 분류(학술·문화·쇼핑) 안에 함께 있던 독립 기능을 갈랐고(`docs/VOCAB_BUNDLE_SPLIT_2026_09_13.md`), 분리된 묶음은 정책의 `bundle_splits` 로 원본의 선택·배치를 한 번만 계승한다. 설계·구현 기록 `docs/VOCAB_LEGO_PLAN_2026_09_13.md`.

### 자동응답 서비스 V3
- Tool Use 기반 단일 AI 호출로 판단/검색/발송 통합
- `search_business_items`, `no_response_needed`, `send_response` 도구
- 응답 즉시 발송 (polling 대기 없음)
→ 상세 문서: [communication.md](communication.md)

### 다중채팅방 시스템
- 독립 창에서 여러 프로젝트의 에이전트를 소환하여 그룹 대화 수행

### 의식·평가 에이전트
인지 파이프라인의 전체 흐름과 단계별 디테일은 위 "인지 파이프라인" 섹션과 `memory.md` 참조.

- **의식 에이전트 (본격 AI)** — `backend/cognition/consciousness_agent.py`
  - 직접 문제를 풀지 않고 "지금 어떤 문제를 풀어야 하는가"를 자기 한계 인식 기반으로 정의
  - 핵심 철학: 문제는 **나의 한계** × **환경의 제약**이 만나는 곳에서 생긴다
  - 출력: task_framing, 필요한 history_summary·assumptions·criteria·capability_focus.hint·guide_files, needs_clarification·clarification_question·needs_repair·deep_research·independent_review·goal_documents(사용자가 요청에서 가리킨 문서의 경로 — 최종 평가자가 목표의 일부로 읽는다). hint에는 전문가의 접근과 이유를 담는다. 기존 연구계획의 전체 접근 재설계가 필요할 때만 일회성 revise_research_plan을 표시한다. 심층연구 계획은 의식이, 세부 실행과 검산은 실행자가 맡는다.
  - 프롬프트: `data/common_prompts/consciousness_prompt.md`
  - 현재 지시를 해석할 때 필요한 과거만 채택한 뒤 규정한다. 명시적 빈 history_summary는
    실행 히스토리를 비우고, 비어 있지 않은 선별 요약도 CLI 세션 재개로 우회하지 않는다.
    의식 미실행·누락·잘못된 타입은 빈 결정과 구분한다. 계약: `docs/HISTORY_RELEVANCE_REPAIR_2026_09_14.md`.
  - 베이스 프롬프트(`base_prompt_v7.md`)와 함께 내부 계획·실제 관측을 구분하고, 계획의 전제가 깨지면 접근을 수정한다.
- **현재 문제 규정과 실행 신원** — 일반 과제 원장 제거(2026-10-29)
  - THINK/REPAIR의 현재 문제·기준은 기존 의식 경로가 맡는다(THINK 는 매번 의식이 새로 규정한다).
  - `execution_turn`은 현재 task의 MCP 재진입 문맥을 유지하고 종료 때 폐기한다.
  - `execution_identity`는 주행기록 소유자·task·episode의 명시 연결만 저장한다. 과거 과제 원문은 `pursuit_history`로 읽는다.
  - 대화 이력·할일·연구 계획·자기수리 인계는 유지한다. [제거 기록](../../docs/PURSUIT_REMOVAL_PLAN_2026_10_29.md).

- **평가 에이전트 (경량 AI)** — `final_evaluator` → `cognitive_eval._evaluate_achievement()`
  - 의식이 `independent_review=true`로 선택하면 원래 요청·명시적 정정(과 사용자가 가리킨 문서의 원문)과 최종 답변·제출물을 한 번 대조한다. 미달이나 판정 불명의 사유는 검토 결과에 남긴다. [평가 입력과 판정](../../docs/FINAL_GOAL_RESULT_COMPARISON_2026_11_07.md)
  - 감독 없는 GoalEval도 같은 독립 검토 선택과 평가 프롬프트를 사용한다.
  - **독립 검토를 고르는 기준**(의식 지문 `independent_review`): 기본은 끔. 사용자가 검토를 요청했거나, 틀린 결과가 그대로 전달되면 비용이 크고 사용자가 스스로 알아채기 어려울 때만 켠다 — 본보기는 둘이다. ① 판단의 근거로 삼을, 여러 출처·수치를 종합한 최종 결과물 ② 남이 정한 기준(공고·규격·양식·과업 지시)에 맞춰 만들어 사용자가 내거나 그대로 쓸 완성 산출물(2026-11-18 추가 — 그 전 기준으로는 제작 과제가 한 번도 선택되지 않았다). 조회·대화·초안·중간 산출물·정기 반복 보고·쉽게 되돌릴 변경에는 켜지 않는다. 심층실행의 되돌아보기는 실행 도중에만 돌고 끝에서 결과와 최종 답변을 읽는 단계는 이 검토뿐이다.
  - **평가 경로의 경계**: 의식 규정이 있는 턴에는 조건부 감독을 적용하고, 독립 검토는 별도 선택으로 구분한다. 실행 중 실패·쓰기·알림·시간 경과가 독립 검토를 켜지 않는다. 미검토 정상 종료는 NOT_RUN이며 승인이나 실패가 아니다. 재기동 뒤에도 선택을 보존하고 도입 전 이미 접수된 수리의 예정 검토는 기존 계약으로 마친다. [실행 판단 단순화](../../docs/EXECUTION_JUDGMENT_SIMPLIFICATION_2026_11_07.md).
  - 검토 진행은 같은 대화 스트림으로 전달한다.
  - 프롬프트: `data/common_prompts/evaluator_prompt.md`

### 의식 시스템 (Consciousness Pulse & Self-Check)
시스템에 자기인식을 부여하는 주기적 상태 수집 및 자가 점검 시스템:

```
┌─────────────────────────────────────────────────────────┐
│              Consciousness Pulse (매 1시간)               │
├──────────────┬──────────────────┬────────────────────────┤
│  World Delta │   User State     │     Self State          │
│  경제 지표    │   최근 대화 수   │   서비스 alive 체크     │
│  날씨 (매시간)│   미처리 태스크   │   디스크/메모리         │
│  뉴스 (6시간) │   다가오는 일정   │   최근 자가점검 결과    │
└──────────────┴──────────────────┴────────────────────────┘
                           ↓
              world_pulse.db (SQLite)
                           ↓
              world_pulse.md 가이드 파일 갱신
```

**일일 건강 점검 (매일 1회, `run_daily_health_check` — AI 0)**: `scripts/ibl_health_check.py` 를 subprocess 로 한 번 돌린다. §1A 정적 정합성 + §1B 통화 무결성(fixture 전수 probe) + §1C 골든 파이프와 현행 연산자 계약을 확인한다. HTTP 표시 사본은 result_ref의 원형 값을 조회해 검사하며, 외부 조회 실패를 언어 검사와 구분한다.
- 파일만 읽는 정적 검사와 순차적인 기능 검사는 병행한다. 외부 fixture 호출 순서·횟수·안전 게이트는 유지하며, 두 검사 결과를 모두 받아 종합한다. 기계 요약의 `timings`는 정적·기능 구간 시간을 각각 기록하고 `elapsed_s`는 겹친 시간을 중복 합산하지 않는 전체 경과 시간이다.
- 정적 검사 자체는 최대 600초, 정적·fixture·계약·흐름을 합친 검사기는 최대 1200초다. 단계·항목·경과 시간을 즉시 출력하며, 전체 제한 초과 시 조종실은 마지막 진행 위치를 표시한다. 시간 초과는 검사 미완료의 증거이며 특정 외부 서비스나 백엔드 정체를 확정하지 않는다.
- 정적 검사의 코퍼스 컴파일은 한 검사 묶음에서 동일 원문·함수 정의 모드의 판정을 재사용한다. 각 행의 판본과 출처별 오류는 유지하며, 다음 점검에는 레지스트리·관용구와 판정을 새로 읽고 계산한다.
- **AI 순찰은 은퇴했다**: 옛 배선(`trigger_ai_health_check`, 6h)은 시스템 AI에게 assumed 액션을 훑게 했다. IBL 구조 건강이 변하는 건 *어휘를 쓸 때뿐*이고 그건 커밋 게이트가 막으므로, 정기 잡은 회귀 그물 한 벌이면 족하다.
- **파라미터의 출처**: 액션별 fixture(`data/ibl_fixtures.json`, `--check` 가 완전성 강제). 어느 액션을 돌려도 되는지는 `ibl_safety.py` 가 **선언에서 파생**한다(`returns:` + `side_effect:` 선언, op 단위 해소는 `ibl_ops`) — 옛 LLM 분류 캐시 `self_check_plan.json` 은 생성 경로가 2026-06-27 삭제된 뒤 3주간 유령 목록으로 판정을 대신하다 파생으로 교체됐다.
- 결과는 `self_checks` 에, 실사용 액션 건강은 `action_health` 에 기록(2026-08-21: `channel`·`error` 칸 추가 — 어느 통로에서 왜 실패했는지가 남는다). 부작용 op 는 fixture 금지이므로 `exempt` 로 선언한다.
- 3단계 상태: verified(**실사용** 최근 성공), failed(실사용 실패만), assumed(실사용 기록 없음 — 건강 체크 전용 실패는 failed 로 올리지 않는다). ★"assumed 가 많다"는 미검증이 아니라 *실사용이 없었다*는 뜻이다.
- 사용자가 "자기 점검해줘" 하면 시스템 AI가 이 데이터를 `self_inspection_guide.md` 절차(실패 액션 재시도 → transient/reproducible 분류 → 수정 난이도 평가)로 분석한다. RED 가 있으면 일일 잡이 알림 한 통을 사람에게 보낸다.

**정적 정합성 검증 합류 (2026-05-28 신설, 현행 배관은 2026-06-27 단순화)**: `build_ibl_nodes.py`의 삼각 검증(src ↔ tool.json ↔ handler.py `_OP_DISPATCHERS`)을 self-check 사이클이 실행 — 현행은 `world_pulse_health.run_ibl_health_check()`가 `scripts/ibl_health_check.py`를 subprocess로 돌려 §1A 결과를 `self_checks` 테이블에 `__static__:ibl_consistency` 식별자로 기록(옛 `run_static_ibl_check()`는 2026-06-27 은퇴). 정적 부채(누락된 등록, op 키 drift)와 런타임 부채(액션 실패)가 같은 사이클에서 잡힘. pre-commit 훅(commit 시점)과 일일 건강 점검(하루 1회)의 이중 검증 채널.

**의식 에이전트 메타 인지 가드 (2026-05-28, 2026-09-06 수리 턴 전용 조각으로 분리)**: 관리되는 정의·데이터와 실행 구현을 구분하고, 격리 편집·검사와 라이브 적용·재기동 인계를 분리한다. 첫 호출 성공 시 의심을 갱신하고, timeout/실패 후 환경 확인 없이 같은 코드를 즉시 재시도하지 않는다. 원래 consciousness_prompt 본문에 있었으나 수리 안전수칙과 함께 `fragments/14_consciousness_repair.md` 로 옮겨, REPAIR 분류·늦은 승격 턴에만 의식 입력의 `<repair_doctrine>` 블록으로 실린다(시스템 프롬프트 캐시 prefix 불변). 본문의 `task_framing`은 실행자에게 그대로 맡길 구체적인 요청이며 고정된 항목별 골격을 채우지 않는다. `assumptions`는 확인할 전제, `capability_focus.hint`는 필요한 참고 사항을 맡는다. 세부 방법은 실행자가 정한다.

**문제 재구성과 중간감사**: 의식은 사용자 요청·정정을 명료화하고 전문가의 접근을 검토한다. 심층연구 계획의 최초·중요 개정은 의식이, 세부 방법·검산·제작·진행 갱신은 실행자가 맡는다. 중간감사의 방향 수정은 `TurnChannel.current`를 통해 다음 실행 경계에서 채택한다. 실행 메모 `criteria`는 한 표현이며 사용자 조건으로 인증하지 않는다. 관측·규정·계획 판본이 달라진 늦은 판단과 종료 후 판단은 적용하지 않는다. [책임 분담과 검증](../../docs/CONSCIOUSNESS_EXECUTION_ROLES_2026_11_07.md).

**턴 안 재규정 (`cognition/reframe.py`, 감독 통합 2026-09-10)**: 실행자가 `reframe`으로 실제 반증을 제시하면 해당 agent+task의 감독이 같은 의식 역할·중간 검토 예산으로 규정을 바꾼다. 새 규정은 도구 결과로 실행자에게 돌아오며 이미 만든 산출물을 유지한다. 권한은 재규정으로 늘어나지 않는다. 감독 없는 실행도 `open_turn`의 명시 재규정을 사용한다. 검수 실패 횟수·심각도로 기준을 자동 교체하던 경로는 제거했다.

**THINK 는 의식이 새로 규정한다 — 규정 계승은 없앴다 (2026-11-17, 사용자 판정)**: 2026-10-07부터 같은 문장의 정기 실행(직전 목표 달성)이나 "같은 과제의 후속"으로 판정된 THINK 턴은 의식을 깨우지 않고, 직전 규정을 경량 모델이 고쳐 써서 실행자에게 넘겼다(의식 호출을 아끼려는 것). 에피소드 6192 에서 시제품 제작 요청이 직전 조사의 후속으로 판정돼 92분짜리 과제의 규정을 경량 모델이 새로 썼고, 사용자가 주문한 심층실행 10단계는 옮겨 적을 칸이 없어 1단계로 돌았다. 그래서 후속·정기 계승을 둘 다 걷어냈다 — 판정 `data/decisions.yaml` `think-always-fresh-framing`. 남은 세 가지는 2026-11-17 에 맡은 곳으로 나눴다(옛 모듈 `framing_inheritance` 는 없어졌다): ① 직전 규정의 기록 — `cognition/framing_record.py`, 저장소 `data/system_ai_state/framing_inherit/<자아>.json`(폴더 이름은 옛 이름 그대로. 턴 종료에 유효 규정을 적음 — 의식의 계획 작성이 같은 대화의 최근 연구계획을 후보로 읽고, 수리 재개가 미완료 작업을 찾는 데 읽는다. 권한·심층실행 단계·첫 걸음은 적지 않는다) ② 수리 재개 판정(`repair_resume.judge_resume`, 한 단어 CONTINUE/NEW, `data/common_prompts/repair_resume_relation_prompt.md`) — 수리 재개(`repair_resume.user_resume`)만 쓰고 규정을 고치지 않는다. 의식 축의 모델이 답한다(같은 날 사용자 판정 — CONTINUE 한 단어가 옛 완료 기준과 수리 권한을 되살리는데 그때까지는 분류 축의 경량 모델이 답했다) ③ 위임 완료 통지(`[task:…] 완료.`)를 분류기 앞 결정론 단서로 CONTEXT_UPDATE 로 보내는 판별(`cognitive_consciousness.is_delegation_report`). 계승을 알리던 사건 두 가지와 규정 출처의 계승 표식은 더 생기지 않는다(옛 운영 기록에는 남아 있다). 수리 턴은 `repair_continuation` 의 계승 경로 그대로.

**에피소딕 메모리**: 에피소드(사용자 명령→최종 응답)별 실행 로그 기록
- `episode_log` 테이블: 전체 로그 (최근 100개 보존)
- `episode_summary` 테이블: 인지 품질 지표 영구 보존 (해마 점수, 무의식 판정, 의식 소요시간, 실행 라운드, 평가 결과)
- 파일: `backend/base/episode_logger.py`, DB: `data/world_pulse.db`
- API: `/xray/episodes`, `/xray/episodes/{id}`, `/xray/episode-summaries`
- **실행 통합 조회**(2026-09-11, L0→L2 `e24e4ab4`·`ed59d00b`·`b927e2d7`): 흩어진 원장(episode/trajectory·쓰기 관문 JSONL·프로젝트/시스템 대화 DB·과제 원장·검수 작업대·런타임 관측)을 **물리 통합하지 않고** 읽기 시점에 합성한다. 각 원장의 주인이 strict 읽기 함수를 소유하고(`base/episode_trace_reader.py`·`write_ledger.read_trace_page`·`conversation_db`·`pursuit_history`·`supervision_store`, 공통 원시 연산 `base/trace_read.py` — SQLite `mode=ro`/`query_only`·예산·페이지), `services/execution_trace.py` 가 신원 범위(`execution_trace_scope`)·HMAC 커서·부분성(`missing`/`ambiguous`/`partial`)·비용(`model.usage` 중 `billable_usage` 만 합산)을 조합한다. ★신원 지도가 먼저였다(L0): `episode_log.owner` 는 자아가 아니라 프로세스 신원, `agent`·`delegated_to` 는 표시 이름, 메시지에는 task FK 가 없다 — 그래서 시간·이름으로 추정 조인하지 않고 `execution_identity`의 agent_key/task_id/episode_id 연결과 과거 `pursuit_turn.episode_id`·`pursuit.agent_key` 같은 명시 연결만 쓴다. 소비처는 조종실 주행기록의 행 펼치기(`ExecutionTraceDetail.tsx`), 원문은 명시적으로 여는 별도 페이지. 라우트·인증은 technical.md, 정본 `docs/EXECUTION_TRACE_VIEW_DESIGN_2026_09_11.md`.

**서버 시작 시**: 최근 1시간 내 펄스가 없으면 즉시 수집, 있으면 건너뜀

- 비용: 사용자/자신 상태는 DB 쿼리만 (비용 0), 세계 정보는 경량 API 호출
- 파일: `backend/cognition/world_pulse.py`, `backend/cognition/world_pulse_health.py`, `data/world_pulse.db`
- 설정: `data/world_pulse_config.json`
- API (`api_config.py` 내): `/world-pulse/config`, `/world-pulse/refresh`, `/world-pulse/today`, `/world-pulse/trend`, `/world-pulse/pulses`, `/world-pulse/self-checks`, `/world-pulse/health`

### 공유창고 (몸의 공개 얼굴, 2026-07-18~21)

공개 표면(포털·공개파일·가족신문·게시판)이 *만드는 목적지*라면, 창고는 **노드 자신이 주소를 갖는 것**이다.

- **발행 = 폴더에 파일 놓기**: `공유창고/0..4/` 가 노드의 맨 주소에서 그대로 서빙된다. 색인도 변환도 없고 파일시스템이 진실 — 바이트를 그대로 내주고(schema-on-read) 해석은 읽는 쪽 AI 몫.
- **레벨이 문**: 방문자 등급(0~4) = 이웃 CRM 등급과 **같은 자**. 보는 사람은 `0..자기 레벨`을 한 장의 평평한 목록으로 보고(같은 이름은 높은 레벨이 이김), 위 레벨 파일은 403 아닌 **404**(존재 자체가 정보). 유일한 의도적 누출은 `has_restricted` 한 비트(냄새).
- **기계 얼굴**: `GET /manifest`(제목·파일·크기·mtime·URL·`about`·`login` 블록) + `GET /f?path=` + 쿠키 로그인. **이게 계약의 전부** — IBL도 인지 파이프라인도 계약에 없다.
- **읽는 쪽(이웃 피드)**: `warehouse_feed.py` 폴러가 등록된 이웃 창고의 매니페스트를 30분마다 가져와 경로·mtime diff → `seed`/`new`/`changed` 타임라인. **AI·토큰 0의 순수 기계층**. 보존 스냅샷은 곧 동네 전체 파일명 색인(검색). 이웃이 indiebizOS 가 아니어도 된다 — `warehouse_adapters.py` 가 nginx/Apache 색인·RSS/Atom(HTML 자동발견)·Nextcloud 공개공유·일반 웹페이지를 같은 통화로 정규화(콜드 스타트 우회).
- **창고 주소 = 연락 방법**: 이웃의 `contacts`에 `contact_type='warehouse'` 행으로 저장(이메일·Nostr 키 옆). 리트윗은 내 창고에 떨어뜨린 `.url` 포인터 파일 — 구독자 클릭이 원본 창고로 직행(FOAF 발견이 프로토콜 아니라 파일).
- **둘러보기(2026-07-29)**: 어댑터가 생긴 뒤로 세상엔 이미 창고가 많은데 볼 방법이 없었다 → 이웃찾기가 두 갈래 — *소개글*(나를 알린 사람이 오는 수신면)과 *둘러보기*(`warehouse_directory.py`: Neocities 태그 브라우즈를 요청 1회로 파싱 + 사용자가 고칠 수 있는 시드 목록). 이웃 카드의 📣 **공개 추천**은 기계가 사실만 채운 초안을 사용자가 고쳐 발행하고(공개 발행이라 2단 확인), 본문이 `공유창고 Warehouse : <url>` 계약을 지켜 받는 쪽 이웃찾기에 '＋ 등록' 버튼이 그 자리에 붙는다. 방언에 **neocities** 어댑터가 합류(프로필의 update 이벤트=변화 피드, 루트 링크=파일 목록. 커스텀 도메인은 `api/info` 대조로만 채택 — 남의 사이트를 잘못 물지 않게).
- **AI 가 채우는 진열**: 비즈니스 아이템(나눔·판매·가능)이 창고 폴더로 물질화될 때 사람이 여는 표지 한 장(`<비즈니스> 카탈로그.html`, `warehouse_catalog.py`)이 함께 발행된다 — 사진을 data URI 로 실은 **자족 문서**(받아가서 열어도 그대로 산다)에 연락처 꼬리는 비즈니스 문서와 같은 소스(`api_portal._contact_pairs`). 매 공개 요청마다 도는 자리라 **지문 게이트**(첫 줄 `<!-- catalog:<sha1> -->`)로 내용이 같으면 재생성 0 — 괜히 다시 쓰면 mtime 이 흔들려 이웃 폴러가 `changed` 로 오독한다.
- **자격·평가 두 축**: 상대가 준 접근 **레벨**(가입/로그인 자격을 폴러가 그대로 사용, 만료 시 자가치유·실패 시 익명 폴백)과 내가 매기는 **창고 점수 0~3**(피드·검색 필터)은 독립.
- **주소는 파생**: 몸의 공개 주소는 흩어진 설정이 아니라 창고가 실제로 서빙하는 얼굴에서 파생(`origin_host()`, 권위=`public_face.provider`). Cloudflare 발급이 터널·Worker·R2 캐시까지 만들고(`cdn_provision.py`), 인증 게이트는 fail-closed(미등록 호스트=외부 취급, 프록시 신호를 `Host`보다 먼저).
→ 상세: [communication.md](communication.md)

### 몸 사이 소통 — 명함과 부탁 (2026-07-22)

여러 몸(맥·폰·낯선 PC)이 서로를 부리는 방식을, **공유 사전 RPC**(내 어휘로 남의 몸을 원격 호출)에서 **명함 + 자연어 부탁**으로 바꿨다.

- **명함** `GET /nodes/card` — 레지스트리에서 파생한 desc-프로젝션(표준 코어 제외·params 미포함·몸 인식 필터). 등록 시 상호 자동 교환·캐시(`peer_cards.py`), 프롬프트 냄새 ~70토큰/몸.
- **부탁** `POST /nodes/ask` (어휘 `[others:ask]`) — 받는 몸이 **자기 사전으로** 컴파일→실행→통화로 회신(1회 자가교정, 어휘 밖이면 정직한 거절). 컴파일러 능력 축은 *해마 유무*(용례 있으면 조종실 경로, 없으면 사전-동봉 경량 모델).
- **사전 물리 분리**: 배포물=전체 사전집, 설치=자기 어휘만(로더 필터 + 폰 번들 물리 필터). 카탈로그·해마 회상이 **소유-필터**를 지나 "남의 어휘를 학습하지 않는다".
- **사전 이음매 — 로더가 둘인 이유**(2026-08-24 계약화): 같은 `ibl_nodes.yaml` 을 읽는 로더가 둘인데 중복이 아니라 **의미가 다르다**. `ibl_access.load_nodes_raw` = *원본 사전집*(생 yaml, 배포물 전체), `ibl_registry.load_nodes_installed` = *이 몸의 설치본*(원본 + `detect_body` 기반 타몸 어휘 prune + 패키지 활성 필터). 설치는 몸의 의미론이라 언어(ibl 층)가 아니라 datastore 층에 산다 — "몸의 명사=코드"의 자리다. ibl 층이 소비하는 공개 표면은 `load_nodes_installed`·`invalidate_nodes`·`pruned_reason`·`self_can_run`·`foreign_actions`·`code_is_own` 이고, 그 밖의 언더스코어 심볼은 계약이 아니다(층-밖에서 찌르지 말 것). 두 로더 다 **부재≠파손** — 없는 파일은 조용한 빈 값, 깨진 파일은 재생성 안내를 단 오류다.
- **신뢰 = 이웃 등급**(`body_trust.py`): 특별함은 배관이 아니라 레벨. 낯선 몸의 부탁은 거절되고, 폰-맥도 "최고 레벨 이웃"일 뿐이다 — **몸 사이 특권 배관을 두지 않는다**가 설계 원칙.
- **표면 분리**: 원격 런처(PC의 일부)와 폰 네이티브(=독립 시스템, 3탭)를 조립 모듈로 가름(`backend/surface/launcher_surface_remote.py`·`backend/surface/launcher_surface_phone.py`). 폰 조종실은 로컬 완결(translate/validate/distill/catalog).

### 등록 손발 — PC 헬퍼와 폰 IBL 엔진

PC의 휴대 헬퍼는 `[self:limb]`로 발급하고, 상주 PC는 조종실 **손발 (USB) → 폴더 준비**로 만든 공용 USB에서 등록한다. 등록 뒤 장치별 자격을 사용하며 USB를 제거해도 사용자 로그인 범위에서 연결한다. 최소 연결과 선택 미디어 설치를 분리하고, 화면 공유·헬퍼 교체는 같은 조종실에서 수행한다.

PC에는 `[limbs:guestpc]`의 셸·파일·작업 명령을 보내고, Android 폰에는 `adapter:indiebiz-v1`의 `op:ibl`로 폰 사전의 프로그램을 보낸다. 폰은 `phone-companion/scripts/setup_phone.sh --limb <이름>`으로 최초 등록한다. 허브는 등록 PC와 폰에 `op:ibl`을 보낼 때 판본을 고정한다. 동기 IBL 실행의 업무 값은 `.result.value`다. 폰이 범용 실행 계약 1을 신고하면 소유자는 앱 UID로 셸·Python 작업을 실행하고 파일도 전송할 수 있다.

긴 작업은 접수증을 보존해 조회·대기하고, 연결 단절이나 대기 시간 초과를 새 실행의 근거로 삼지 않는다. `training`·`test` 출처는 지원 설치본에서 허브→폰 실행 문맥으로 전달·복원한다. 이는 기기 부작용을 차단하는 샌드박스가 아니다. [헬퍼](../../helper/README.md) · [원격폰](../guides/remote_phone.md) · [원격 실행의 연속성](../../docs/REMOTE_EXECUTION_CONTINUITY_2026_10_13.md).

### 조작면 제어 드라이버

하드웨어 드라이버의 가이드·호출·설치 부품 연결은 `guide_db.json`이 소유한다. 드라이버 입구는 짧은 절만 자동 전달하며, 기기별 판본·업데이트·설치 세대는 기존 원장과 업데이트 구현에서 읽는다. PC 공유 바이너리·관리 서비스·폰 APK·허브 실행 TV를 구분하고, 전송 후 설치 세대·배포 지문이 바뀌면 재조회한다. [소유 구조와 검증 범위](../../docs/HARDWARE_DRIVER_OWNERSHIP_REPAIR_2026_11_01.md#10-구현과-검증-기록-2026-11-01).


앱과 AI는 같은 등록 스크립트·저장 함수를 사용한다. AI는 대상과 목표를 고르고,
드라이버는 기기·권한·관측 판본을 확인한 뒤 실행하고 결과를 재조회한다.
새 IBL 낱말을 늘리지 않고 기존 `self:script`·`[fn:…]`·손발 연결을 조합한다.
장치 소개(`connected_limbs`)는 이름·ID, 종류·OS·어댑터, 기기가 신고한 몸(`body` — 그 기기에서 응답하는 IndieBiz OS)과
헬퍼 수준 실행 수단(`own` — 셸·재생기 등, 신고에 없으면 싣지 않는다), 사용자 배치/용도 설명과 드라이버 참조만 제공한다.
등록 기기에 IndieBiz OS가 있으면 그 몸에 IBL 문장을 보내는 것(`[limbs:guestpc]{op:"ibl"}`)이 기본 통로이고, 헬퍼 조작은 몸이
없는 기기의 길이자 그 몸이 못 하는 일(중앙과의 파일 전송, 그 몸의 설치·기동)의 길이다(2026-11-12). 폰은 설치본 자체가 손발이고,
PC는 헬퍼가 그 PC의 로컬 IndieBiz OS 응답을 `ibl:true`로 신고하고 받은 문장을 그 몸의 `/ibl/execute`에 건넨다. 본체 `__local__`과 기존 등록 제외 기준을 유지하며 설명은 자르지 않는다.
`guide_db.json`에서 대상별 참조를 파생하고, 같은 드라이버의 가이드 파일·조작면은 한 번만 싣는다.
소개는 원격 탐침·설치 상태 조립·관측 조회·가이드 본문 읽기를 하지 않는다. 접속·중지·권한·설치
세대·판본·충돌은 기존 `self:limb list`의 `limb` 상세 조회와 드라이버 실행에서 확인한다.
`target` 조회는 관측 목록이며 `limb`와 구분한다. [소개 축소와 검증](../../docs/CONNECTED_LIMBS_CONTEXT_REPAIR_2026_11_01.md#7-구현과-검증-2026-11-01).
선택한 부품의 `callable_control_briefs`와 앱/사이트의 `surface_control_guide`는 계속
가이드 정본의 현재 호출 요약·지문을 제공한다. 정확한 절이 없거나 중복·예산 초과이면
요약을 생략하고 가이드 포인터를 유지한다. 모든 기기의 요약을 소개에서 상시 제공하지 않는다.
같은 연결은 일반 Script에도 적용한다(`폴더변화`의 check·ack 호출과 결과 해석).
사용자가 직접 선택한 액션의 회상은 describe의 호출 예·관측 반환·가이드 요약을 함께 전달한다.
의식의 자동 액션 추천과 추천에 따른 상세 계약 선주입은 하지 않는다. 의식은 작업 구조 hint를
전달하고 실행자는 전체 허용 액션 요약에서 판단하며 필요한 계약을 명시적으로 조회한다. 부품 후보는
5,000자 JSON 예산 안에서 이름·정확한 `inspect` 경로를 먼저 보존하고 상세 계약·요약은
완결된 단위로 싣는다. `details_omitted`는 표시 생략이며 계약·현재 상태의 보장을 뜻하지 않는다.
이미 받은 설명으로 충분한 범위는 재조회하지 않는다. [수리 범위와 검증](../../docs/IBL_DISCOVERY_EXECUTION_REPAIR_DESIGN_2026_10_24.md#9-발견에서-호출까지의-최소-수리-2026-10-24).

| 대상 | 공용 진입점 | 실행·관측 범위 |
| --- | --- | --- |
| 본체·등록 macOS/Windows PC | `PC제어`·`PC제어확인` | 음량·화면·전원·앱·클립보드·네트워크 등. 본체는 `__local__` 명시 |
| 등록 Android | `Android제어`·`Android제어확인` | OS 설정·센서·접근성 UI. UI는 `ui_contract:1` APK와 접근성 권한 필요 |
| 본체 macOS Safari·Chrome | `Safari제어`·`Chrome제어` 등록 스크립트 | AppleScript로 창·탭 조회/열기/전환/닫기, 변경 전 판본 대조 |
| 등록 Windows Chrome | `PC제어`의 `chrome_*` | CDP 전용 프로필의 창·탭. 사용자의 일반 Chrome 프로필과 별도 |

`verified`는 결과의 `verification_scope` 안에서 확인했다는 뜻이다. 요청 접수만으로
재생·화면 표시·업무 완료를 주장하지 않는다. PC·Android의 실패 레코드와 Safari·Chrome의
예외 반환은 다르며, 후자는 `[try]/[catch]`로 다룬다. 접수 뒤 `unknown`이면 원 접수증을
조회하고 같은 변경을 다른 통로로 재전송하지 않는다. 연결·원격 상태는 새 실행마다 관측한다.
Android의 `needs_front` 동작은 화면 문맥이 없는 배경 실행에서 거절된다.

계약·인수 범위: [PC](../guides/pc_control.md) · [Android](../guides/android_control.md) ·
[Safari](../guides/safari_control.md) · [Chrome](../guides/chrome_control.md) ·
[제어 드라이버 설계](../../docs/CONTROL_DRIVER_DESIGN_2026_10_20.md).
Safari 응답 시간 초과, 폰 APK별 UI 실기, 기기별 미확인 기능은 설계·훈련 보고서의 잔여 항목을 따른다.

### 미디어 세션

일반 통화는 상대 수락, 확장관계는 등록 자격을 허가 근거로 사용한다. `media_sessions`가 세션·참가 자격·상태를, `session_lease`가 수명을, `media_signaling`이 협상·순번·재연결을 맡는다. 음성·영상은 WebRTC로 전달하며 IBL 결과나 AI 대화에 미디어 프레임을 싣지 않는다. 제어는 기존 등록 스크립트 `미디어세션`을 사용한다.

브라우저·폰·헬퍼 엔진의 구현과 실기기·외부망 인수 완료는 구분한다. 폰 영상 재생은 표시 화면과 실제 프레임 확인이 필요하며, 중앙 송신 상태만으로 성공을 기록하지 않는다. [통신 계약](communication.md) · [API](technical.md) · [구현·검증 범위](../../docs/MEDIA_COMMUNICATION_DESIGN_2026_10_13.md).

### 웹앱 등기부 (몸이 낳은 웹앱들, 2026-08-01)

이 시스템은 공개면·계기·외부 배포로 웹앱을 계속 낳는데, 정작 그것들의 목록을 갖고 있지 않았다. `[self:webapp]{op: list/status/register/remove}`(system_essentials, `webapp_registry.py`)가 그 등기부다.

- 포털·게시판·가족신문·공개파일·정기보고·web-builder 사이트·Worker는 각 배포 설정에서 매번 목록을 읽는다. 런처·NAS(경량판 포함)와 회원용 웹앱은 접속 설정에서 주소를 가져온다. 회원용 웹앱은 외부사용자 관리 화면과 같은 주소를 사용한다. 수동 등록한 항목은 `data/webapps.json`에서 보충한다.
- `status`=전 함대 **병렬 HTTP 생존 실측**(🟢/🔴·응답코드·지연). 🕸️ 계기 3탭(함대/생존/등록)이라 전 표면에 자동 등장.
- 판단 기준은 가이드 `webapp.md`: 웹앱 4부류 결정 트리(몸 공개면 / 포털 계기 대여 / 외부 서버리스 / 자족 단일 HTML)·몸 공개면 5조각 레시피·PWA 함정(★같은 origin 다중 PWA 는 알림 권한이 한쪽 WebAPK 로 위임된다 — 알림 권한은 앱이 아니라 **origin 단위**).

### 알림 도달 경로 (2026-07-28)

수신한 메시지(Nostr/Gmail)가 DB 에 저장만 되고 사용자에게 닿는 경로가 0이던 것을 봉합. 수신 단일 관문(`channel_poller._save_message_to_db`) 직후 `notify_dispatch.notify_user()` 하나로 모인다 — ①알림함 기록 ②**A: 런처 연결 시** WebSocket `show_notification` → Electron OS 네이티브 알림+배지+클릭=메신저 창 ③**B: 미연결 폴백** `desktop_notify.py`(의존성 0 — osascript / PowerShell WinRT 토스트 / notify-send). win·linux 트레이 상주로 창을 다 닫아도 수신·알림이 계속된다.
★**경로 C(웹 푸시)는 은퇴**: RFC 8291 구현까지 마쳤으나 실기기 도달 실패 — 같은 origin 의 PWA 둘 중 하나에만 알림 권한이 위임되는 안드로이드 동작이 진범이었다. 재활 조건(런처 서브도메인 분리로 origin 독점)만 주석에 남기고 코드는 전부 제거했다.

### 원격 접근 시스템
Cloudflare Tunnel을 통해 외부에서 IndieBiz OS를 제어합니다:

- **원격 Finder** (`api_nas.py`): 파일 탐색, 동영상 스트리밍, 다운로드 — 개인 NAS처럼 활용. 홈 화면 설치 시 별도 앱(**IBFind**).
- **원격 런처** (`api_launcher_web.py` + `launcher_surface_remote.py`): 자율주행·조종실·앱·공유창고 네 탭을 제공한다. 포식 브라우저는 앱 탭의 홈 타일에서 연다. 웹앱 매니페스트로 홈 화면 설치 가능(서비스워커는 캐시하지 않음 = 항상 라이브).
- **표면이 곧 착지점**: 결과가 어디로 떨어지는지는 *어느 표면이 물었나*로 정해진다(폰 브라우저에서 누른 재생은 폰에서 난다). ★클립보드 수신면(clipbox)은 2026-07-28 철회 — '폰으로'는 종전 푸시 큐를 그대로 쓴다.
- 세션 기반 인증 (기능별 별도 비밀번호)
- 모바일 반응형 다크 테마 UI
→ 상세 문서: [remote_access.md](remote_access.md)

### 브라우저 자동화 (browser-action 패키지)

기존 `[limbs:browser]`의 `driver`로 같은 도구 계약을 세 드라이버에 연결한다.

- **embedded**: Electron 포식 브라우저의 실제 탭·로그인 상태를 사용한다. 저장 계정은 로컬 금고에서 채우고 추가 인증·계정 선택은 사람에게 인계한다. 데스크톱 소유자 전용이며 HTML·임의 evaluate·쿠키 내보내기는 지원하지 않는다.
- **Chrome MCP**: 연결된 실제 Chrome을 제어한다. `op:chrome`의 connect·disconnect·status로 연결을 관리한다.
- **Playwright**: 별도 Chromium을 작업·주체별 세션으로 제어한다. 필요한 브라우저 실행 환경이 설치되어 있어야 한다.

`auto`는 연결된 내장 브라우저를 우선하고 없으면 Chrome MCP/Playwright 경로를 선택한다. 작업 시작 뒤 드라이버는 고정하며 미지원 동작을 다른 드라이버로 몰래 실행하지 않는다. DOM 이어 읽기에는 출처·범위·다음 cursor가 따른다. [브라우저 가이드](../guides/browser_action.md) · [내장 브라우저 설계](../../docs/EMBEDDED_BROWSER_AGENT_DESIGN_2026_10_12.md).

## 프로젝트 & 에이전트 (데스크탑 3오브젝트)

바탕화면 공간에 세 종류의 오브젝트를 배치한다 (구 overview.md 흡수):
- **프로젝트(Project)**: AI 에이전트들의 팀. 역할별 에이전트를 담고, 통째로 복사·템플릿화 가능. 대화DB·에이전트·심층메모리가 프로젝트별로 물리 격리(공간에 맥락 경계 위탁). 모델·API 키는 에이전트별이 아니라 시스템 전체 모델 기어가 결정.
- **스위치(Switch)**: 자연어 명령을 저장해 한 번의 클릭으로 실행하는 자동화 오브젝트.
- **폴더(Folder)**: 프로젝트·스위치를 정리하는 컨테이너(중첩 가능).

**연구 프로젝트**는 주제별 독립 대화와 자료실을 제공한다. 대화마다 안정된 실행 신원을 갖고 현재 기어의 API·CLI 에이전트를 사용한다. 실제로 확보한 자료·첨부의 원문과 판본은 프로젝트의 `conversations.db`와 `research/objects`에 보존하며 검색 색인은 재생성할 수 있다. 지속 질문·잠정 답변·지지/반박·남은 확인은 별도 판본으로 남기고 다음 턴에 작은 요약을 회수한다. 저장 자료만 모드와 다른 대화 자료 접근 차단은 자원 경계에서 적용한다. [연구 사용법](../guides/research_project.md) · [질문·근거 계약](../../docs/RESEARCH_QUESTION_EVIDENCE_CONTRACT_2026_10_13.md).

에이전트 유형:
- **외부 에이전트(External)**: Nostr/Gmail/Telegram 채널을 가져 원격에서 명령을 받고 IndieNet으로 타 노드와 소통.
- **내부 에이전트(Internal)**: 채널 없이 OS 내부에서만 동작(프로젝트 내 협업·보안 작업).

동작·접근:
- 프로젝트 단위로 독립된 작업 공간. 각 프로젝트에 역할별 에이전트 배치
- 에이전트 간 위임: 단일/순차/병렬 (`[others:delegate]{scope: "cross"}`) — 상세: communication.md
- 시스템 AI: 전체 노드 접근, 프로젝트 에이전트에 위임 가능
- 프로젝트 에이전트: 허용된 노드만 접근 (allowed_nodes)

## 외부 연동

- **통신**: Gmail, Nostr (DM은 NIP-17 gift-wrap, 구 NIP-04 호환 수신), Telegram
- **NAS**: 음악 스트리밍, 자막 관리, 웹앱 호스팅
- **안드로이드 (양방향)**: 제어=ADB 기반 `[limbs:android]{op}` (snapshot→요소 탭) / 감각=폰 컴패니언 앱(NotificationListener)이 알림·위치·걸음을 NIP-17 한방향 피드로 전송 → `[sense:phone]{op}` + `/phone/*` API.
- **폰 네이티브 (두 번째 독립 자아)**: phone-companion/ (Kotlin+Chaquopy) 네이티브 앱이 **폰에서 온디바이스 Python 백엔드**를 띄워 앱모드 슈퍼앱을 서빙하고 **실제 IBL 엔진**이 폰 안전 패키지(`build_ibl_nodes.PHONE_VERIFIED_PACKAGES`)를 로컬 실행한다. **두뇌도 폰-로컬**: 빌린 맥 두뇌(claude_code 원격 렌트)에서 **폰 인-프로세스 Gemini**(경량 3.1-flash-lite / 본격 3.5-flash)로 전환 — 빌린 두뇌는 자기 몸(맥)을 데려오지만 Gemini API는 폰서 직접 호출하므로, away-case 역방향 장치(WS/remote_turn)를 통째 은퇴하고 outbound(/embed·_forward_to_mac)만 유지. 모델은 `runtime_utils.detect_body()`로 **자기 하드웨어를 감지**(맥=sysctl 칩명, 폰=Build jclass)해 자신을 맥 아닌 "폰"으로 인식 → 두 HW = 두 정체성(정체성은 하네스=프롬프트+기억에 있지 모델 위치 무관). 빌드가 정본 트리(엔진+패키지+`ibl_nodes.yaml`)+하네스(prompt_builder/agent)를 `indiebiz_base.zip` 에셋으로 번들→filesDir 추출(BaseBundle은 APK 업그레이드 때만 wipe). `runs_on` 능력 태그(`anywhere`/`pc_only`/`phone_only`)와 `data/phone_manifest.json`이 폰 못 도는 계기/액션을 숨기거나 허브(데스크톱)에 단건 위임. 온디맨드 감각=`sense:here`(위치)·`sense:listen`(마이크)·`sense:see`(카메라)·`sense:phone`(알림), 조작=네이티브 AccessibilityService(`limbs:android`, USB 불필요). 폰서 Python 인-프로세스 실행(`execute_python`)도 가능 — 기기 프로그래밍 에이전트. 라디오는 stream URL을 WebView(hls.js)로 돌려 **폰 스피커** 재생. **기억 두 부류**: 사용자 세계-데이터(연락처·비즈니스·일정·의료기록)=공유·CRDT 동기화 / 각 자아의 주관적 기억(대화·해마·자기상태)=자아별 사적·비동기화. 폰=리모컨 아닌 두 번째 독립 자아.
- **원격**: Cloudflare Tunnel (Finder + 런처). 원격 런처=집 PC 리모컨 의미론(라디오 재생은 집 PC 스피커).
- **브라우저**: Playwright 기반 자동화

## 자기수정 — REPAIR 경로 (2026-08-05 헌법 개정)

시스템이 **자기 코드(RED 구역: `backend/`·`data/packages/`)를 직접 고치는** 경로. 옛 설계의 '사람 승인 게이트'는 폐기됐다 — *"어차피 AI가 하는 걸 사람이 일일이 승인할 거라면 사람이 하는 것과 다름없다"*. 대신 **한도 3 + 기계 안전판**:

- **한도 ①사람 명령**: `thread_context.task_origin == 'user'` 인 태스크에서만(WS 채팅·`/system-ai/chat`·에이전트 명령 HTTP 4곳만 세팅). `/system-ai/chat`에 `origin:"training"`을 실은 리허설 턴은 'user'가 아니므로 그랜트를 받지 못한다. 스케줄러·자가점검·위임 사슬·외부 채널은 **미세팅 = fail-closed** → 자율 태스크는 종전대로 `[self:patch]` 제안만. ★자격은 *채팅창을 탔다*가 아니라 **누가 말했는가**다(2026-09-18): 예약 주입문은 WS 채팅 핸들러를 그대로 타므로(`calendar_actions._inject_message_via_ws`, `utterance_author:"schedule"`) 핸들러가 무조건 `'user'` 를 찍으면 예약 턴이 그랜트 자격을 얻는다 — WS 세 자리는 `set_task_origin_for_author(utterance_author)` 로 출처를 **파생**한다(owner 만 `'user'`, 그 밖은 미세팅·옛 값 소거). 회귀 `test_schedule_origin_fail_closed_2026_09_18`. **새 진입점을 만들면 `set_task_origin("user")` 를 붙일 것** — 그리고 그 표면이 `cognitive_stream` 에 닿는지는 관문(`backend/test_user_surface_pipeline.py`)이 묻는다. 묻는 것은 **누가 명령했나** 하나뿐이다. 시스템 AI 냐 프로젝트 에이전트냐(=누가 실행하나)는 한도가 아니다.
- **한도 ②최고 모델 고정**: 기어가 절약이어도 REPAIR 실행 모델은 고급으로 승격(`model_resolver`).
- **한도 ③의식 각성**: 의식 토글 OFF 여도 REPAIR 는 THINK(의식 framing) 경로를 강제.
- **실행 소유권(2026-10-04 사용자 개정)**: 그랜트 발급·조회는 실행 ID(`task_id`)에 묶인다. 공통 인지 진입점이 ID를 확보하고 MCP·HTTP 경계가 전달·복원한다. ID 없는 발급은 오류, 누락·다른 실행의 조회는 거부한다. agent 이름만으로 권한을 공유하는 슬롯·폴백은 없다. 사용자 자격·모델·의식 조건과 재기동 인계는 유지하며, 사용자의 추가 승인이나 ID 입력은 요구하지 않는다.
- **사본에서 끝내고 묶음으로 반영(2026-10-03)**: 실행 구현의 코드 수리는 같은 작업 사본(`.worktrees/repair-*`)에서 편집·검사한다. 관리 연산으로 개정하는 정의·데이터는 해당 원장의 판본·충돌 검사와 새 호출로 확인하며 코드 사본으로 옮기지 않는다. 실행자가 그 사본에서 조사·수정·관련 검사를 끝내면 신뢰된 적용 서비스가 **검사한 그 바이트 묶음만** 정본에 반영하고, 활성 확인·커밋·각인으로 닫는다. 격리·예약이 실패했을 때 정본에 직접 쓰는 폴백은 없다. 모든 수리에 붙던 의무 AI 계획·포괄 적용 심사는 없앴다 — 기계로 확인되는 조건은 실제 pytest/Node 보고서와 후보·환경 지문으로 판정하고, 의미 판단이 필요한 조건만 기존 평가자가 본다. 사본은 *실행 중인 자신을 고치는 수명 문제*를 푸는 작업 대상일 뿐이라 모델·인증·외부 네트워크·일반 IBL 능력은 그대로 이어 쓰고(`repair_execution_scope`·`repair_process.prepare`), 정본 코드·Git·적용 원장에 대한 자식 프로세스 쓰기만 막는다. 패키지·어휘 소스의 구현 변경도 해당 코드 적용 계약을 따른다. 등록 순수 부품은 지원되는 부분 게시로, 워커 구현은 세대 교체로 활성화한다. 정의 개정과 구현 교체의 구분은 [변경 대상과 자기수리 경계](../../docs/SELF_REPAIR_BOUNDARIES_2026_10_31.md)를 따른다. 정본: `docs/SELF_REPAIR_WORKSPACE_COMPLETION_DESIGN_2026_10_03.md`.
- **기계 안전판**: 사전 구문검증(`compile` — 깨진 `.py` 는 라이브에 닿기 전 거부) → 원본 백업(파일당 최초 1회) → backend `.py` 면 **분리 워치독**(`red_watchdog.py`, `start_new_session` — 서버가 죽어도 생존)이 리로드 후 `/health` 확인, 죽어 있으면 백업 복원 + 재기동 + OS 알림으로 **자동 롤백**. **2026-09-11 R1 이후 재기동 자체는 재기동 제어자의 몫**이다 — 분리 수행자 `red_apply` 는 예약 턴의 종료·증류를 기다린 뒤 `restart_controller` 에 `red_apply` 요청을 넘길 뿐 스스로 게이트·drain·적용을 하지 않고, 제어자가 접수 차단→종료 대기→종료 뒤 `restart_red`(적용·부팅 후 검증·실패 시 검증된 백업 복원·재부팅)를 돌린다. 워치독은 백업·헬스 확인·안전 셀프테스트를, `red_report` 는 결말 회수를 그대로 맡는다(아래 원칙 1·3 의 2026-09-11 주석).

### ★일반 원칙 둘 (이 경로가 가르쳐 준 것)

1. **자기 죽음 이후에 실행돼야 하는 단계는, 죽음을 넘는 프로세스가 소유한다.**
   옛 keeper 규약("작업 전 표식 세우고, 작업 후 지운다")은 자기수리에서 **원리적으로 완주 불가**였다 — backend 를 고치는 시스템 AI 는 그 backend 안에서 살아서, 편집이 부른 리로드가 회수 단계를 실행할 턴을 죽인다(실측: 표식이 남아 감시가 몇 시간 멎음). 2026-08-17 개정에서 표식은 **기계 소유**가 됐다: 쓰기 직전 자동으로 서고(내용이 소유자 표시이자 심장박동), 회수는 워치독이 어느 결말에서든 하고, 놓쳐도 keeper 가 `PAUSE_TTL` 900초 만료로 감시를 재개한다. → 평범한 `backend/*.py` 편집엔 **이제 아무 의례도 필요 없다**.
   **2026-09-11 R0/R1(`6c07cdbc`·`b32e563a`) — 죽음을 넘는 프로세스가 하나로 모였다.** keeper 의 감시 루프·부팅 유예·`PAUSE_TTL` 은 은퇴했고(`scripts/backend_keeper.sh` 는 `api.py serve` 를 exec 하는 호환 입구일 뿐 아무것도 이를 띄우지 않는다), uvicorn 자동 리로드도 껐다(`reload=False`). 접수 차단·종료 대기·preflight·재기동·RED 복구를 **한 현역 제어자**(`backend/services/restart_controller.py`)가 소유하고, 진입점(`backend/api.py` CLI `start|serve|restart|shutdown|status|wait` · `start.sh` · Electron `backend-process.js` · keeper 셸)은 전부 같은 계약으로 합류한다. 실제 일의 접수·해제는 `runtime_work.WorkRegistry` 한 RLock 안에서 이루어지고(파일 표식 TTL 이 차단을 풀지 않는다), 사망 판정은 `restart_process` 의 **PID+출생 신원**으로만 한다 — macOS 는 NTP 보정 전 커널 출생값을 써야 한다, `psutil` 표시값으로 판정하면 시계 보정 뒤 살아 있는 워커가 종료 대상에서 빠진다(`8bdab5b2`, `docs/RESTART_CLOCK_IDENTITY_2026_09_12.md`). 상주 서비스(AnyIO 풀·tqdm 모니터·Playwright 드라이버·자동 종료 타이머의 대기)는 미완료 작업으로 세지 않되 프로세스 영수증은 남긴다(`dc23d304`, `docs/RUNTIME_SERVICE_LIFETIME_2026_09_12.md`). 제어 상태는 `data/restart_control/`(원자 교체+fsync·커널 파일 잠금·비밀 포함이라 git 제외). 정본 `docs/RESTART_COORDINATION_DESIGN_2026_09_11.md` §9, 진입점 지도·운영 명령은 technical.md.
   **2026-10-27 세대 전환(docs/SELF_REPAIR_SYSTEM_REDESIGN_2026_10_27.md) — 죽음을 넘는 프로세스가 *불변 판본*을 띄운다.** 워커는 가변 checkout 이 아니라 봉인 세대(`generation_store`)에서 돌고, 편집은 현역 바이트를 바꾸지 못한 채 다음 후보가 된다. 교체 전 실패는 현역 유지, 교체 후 실패는 직전 세대 복구, 자기수리 반영은 현역을 살려 둔 채 정본 반영·각인 뒤 그 정본의 세대로 교체(`PUBLISHING`). 제어자도 검증된 기반 사본(`control_base`)에서 돌아 자기 갱신에 복구 경로가 남고, 수리 한 건의 단계·소유자·다음 행동은 root 원장(`repair_root`) 하나가 쓴다.
2. **죽음을 넘긴 판정은 다음 턴의 입이 닫는다.**
   수리의 성패는 자기 턴이 죽은 뒤에 난다 — 워치독이 `result.json` 에 적지만 읽는 쪽이 없어서 "성공한 수리"와 "그냥 멎은 수리"가 사용자 자리에서 구별되지 않았다. `red_report.py` 가 미보고 판정을 회수해 다음 턴 0단계 연상에 `<repair_outcome>` 으로 얹는다(없으면 0토큰·한 번만). **누구의 입이 닫는가 = 수리한 그 에이전트**(2026-08-25 사용자 확정) — 주인 열쇠(`red_report.owner_key`, 시스템 AI 는 예약 id 하나로 접는다)를 쓰기 시점에 원장(manifest·session)에 박고 회상이 자기 것만 줍는다. 회수는 한 번뿐이라, 남이 먼저 주우면 표식만 찍히고 명령한 창에서는 영영 안 보인다.
3. **'누가 도는가'는 원장 한 벌에만 묻지 않는다 — 그 한 벌은 지워질 수 있다.**
   지연 적용은 "열린 주행기록(`ended_at IS NULL`)이 곧 도는 턴"이라는 표식 하나에 기대고 있었다. 그런데 그 표식을 세우는 고아 회수가 *시간 순서*로 판정했다 — "나보다 먼저 시작된 미종료 행은 죽은 턴". 그 전제는 서버 진입점에서만 참이라, 살아 있는 몸 곁에서 뜬 임시 프로세스(라이브 데이터 경로를 물려받은 프로브·스크립트)가 같은 배선을 부르자 **도는 턴의 표식을 지웠고**, 적용은 "열린 턴 없음"으로 읽고 그 턴 위에 썼다 — 리로드가 그 턴을 끊었다.
   ⇒ ①회수 판정을 추정(시간)에서 실측(**행의 주인이 살아 있는가**, `episode_log.owner`=pid:시작시각)으로 옮기고, ②적용은 원장이 침묵할 때 **몸에게 직접 묻는다**(`/health` 의 `live_turns` — 그 워커가 지금 열어 둔 턴). ③되돌릴 수 없는 부팅 부작용(완료 task 정리)은 **부팅 주체만** 한다(이미 도는 백엔드가 있으면 건너뛰고, 건너뛴 사실을 말한다).
   판정 불능은 어느 층에서도 '없음'으로 뭉개지 않는다 — 도장을 못 읽으면 살아 있다고 보고, 몸이 `live_turns` 를 모르면 다시 묻는다. **틀린 대기가 틀린 쓰기보다 언제나 싸다.**
   R0(`6c07cdbc`)가 여기에 **관측 불능**을 값으로 새겼다: `/health` 의 `live_turns` 곁에 `live_turns_observation=known|unknown` 을 더해, 관측 예외로 비어 버린 목록을 '턴 없음'으로 못 읽게 했다(리로드·RED 프로브는 unknown 을 UNKNOWN 으로 읽고 보류). R1 의 `/runtime/status` 는 원장에 활성 에피소드가 있는데 등록된 실행 소유자가 없으면 UNKNOWN 이고, 관측 실패로 산 프로세스를 죽이지 않으며 강제 정책은 명시 요청에만 있다 — 이 원칙의 기계 집행.

4. **선언에 없는 조건은 조건이 아니다 — 그리고 표면이 하나 갈라지면 선언 전체가 그 표면에서 무효다.**
   헌법은 한도를 셋으로 선언했는데(사람 명령·최고 모델·의식 각성) 같은 커밋의 코드는 넷을 걸었다 — `is_system_ai and origin == 'user'`. 넷째는 어디에도 선언된 적이 없고, 하필 헌법이 **정당한 진입점으로 이름 붙인** "에이전트 명령 HTTP"(폰 원격런처 → 프로젝트 에이전트)를 배제했다. 사람이 명령했느냐(`origin`)와 누가 실행하느냐(`is_system_ai`)는 다른 축인데 코드만 축을 하나 더 갖고 있었다.
   그 위에 표면 하나가 파이프라인을 우회했다: `api_agents._run_agent_command` 만 `cognitive_stream` 을 건너뛰고 AI 를 직접 불러, **분류·의식·모델 승격·그랜트가 통째로 없는 턴**을 만들었다. 실측(ep1915, 2026-08-24): 사용자가 `#repair` 를 붙였는데 그 턴의 로그에 `[무의식] 분류` 가 0줄이고 RED 가 "REPAIR 경로로 발급된 적이 없습니다"로 거절했다 — 사용자는 태그를 붙였고, 그 표면에는 태그를 읽는 코드가 없었다.
   ⇒ 조건은 정본(커밋·이 문서)으로 되돌리고, 표면 포크는 **관문**으로 잠갔다(`test_user_surface_pipeline`: `set_task_origin("user")` 를 세우는 함수는 자기 호출 그래프 안에서 `cognitive_stream` 에 닿아야 한다). 사람이 고른 grep 은 반드시 샌다 — 부류는 관문이 지킨다.

5. **보호 구역의 판정은 판정자의 집이 아니라 과녁의 뿌리에서 유도한다.**
   RED 판정(`backend/`·`data/packages/`)이 *로드된 게이트 사본의 집*에 고정돼 있어서, 라이브 게이트에게 `.worktrees/…/frontend/` 는 RED 가 아니었다 — 회귀 시험이 워크트리의 `frontend/index.html` 을 실제로 덮어썼다. 격리 사본은 apply 로 라이브가 될 원본이라, **여기가 오염되면 검증을 통과한 척하는 코드가 라이브로 간다**. 거울상도 같이 나왔다: 워크트리 게이트에게는 본체 `backend/` 가 RED 가 아니어서 격리 안 코드가 절대경로로 기질을 그랜트 없이 쓸 수 있었다.
   ⇒ `red_zone_family.py` 가 기준 루트를 **과녁 경로에서** 유도한다. 본체와 그 git 워크트리(`.git` 파일 → 본체 `.git/worktrees`)는 **한 가족**이고, `backend/`·`frontend/` 이름만 같은 남의 저장소는 종전대로 허용이다. 게이트 자신은 가족 판정 *이전에* 항상 보호된다. 가드 `test_red_zone_body_family.py` F1~F6(네 방향 종단).

6. **부류를 이름 열거로 막으면 반드시 샌다 — 자연 작명을 부류로 덮어라.**
   2026-08-23 에 `test_*.py` 신규 생성의 리로드 절단을 이름 열거로 봉했는데, 08-27 에 같은 부류가 **다른 이름으로 재발**했다: 수리 턴이 만든 실측 사본(선행 밑줄 하나로 시작하는 스크래치 이름)이 리로드를 불러 그 턴 자신을 apply 전에 절단하고 좌초시켰다. 열거 대신 스크래치의 자연 작명(선행 밑줄 하나)을 부류로 덮었다 — `_[!_]*.py`(`[!_]` 가 `__init__.py` 같은 산 배관을 지킨다). ★**제외 목록은 uvicorn 부팅 때 읽힌다** — 재기동 전의 몸은 옛 목록으로 판단한다. 그리고 가드는 선언(fnmatch)이 아니라 **실판정자**(설치본 uvicorn FileFilter, `pathlib.match`)로 종단 실측해야 한다. 둘의 의미론이 업그레이드로 갈리면 선언만 초록인 채 샌다.

7. **수리 교리는 소비처에 둔다 — 경계는 범위가 아니라 원인 사슬(2026-09-02).**
   실행자가 받는 것은 의식의 task_framing 뿐이라, 의식 프롬프트에만 적힌 교리는 병목을 지나며 접히고 실행자 base 프롬프트의 "요청 밖 개선 금지"만 온전히 도달했다 — 결과가 "뿌리는 범위 밖이라 안 고침 + 고칠까요?". 그랜트가 살아 있는 턴에는 `fragments/13_repair.md` 가 turn_context 로 실행자에 직접 실린다: 수리 단위=원인(사슬 위면 명령 안, 값 보정·예외 삼키기·특례 분기=미룸) · '명령 밖'=사슬 밖 · 되묻기=정책 변경·파괴적 변경 둘뿐 · 보고 형식 [증상→원인 사슬→고친 자리→손대지 않은 것→적용 상태]. 필요한 수리 결과는 실행 메모 criteria로 전달하며 최종 평가자는 사용자 원래 목표와 최종 결과를 비교한다. 보고 형식을 별도 합격 조건으로 만들지 않는다.

상세: `docs/SELF_MODIFICATION_SAFETY_DESIGN.md`

## 표준 코어 vs 사용자 경계 (설치·업데이트 이음매)

IndieBiz OS는 **표준 코어**(IBL 문법 + 기능어 노드 + 백엔드/프론트 엔진 + 도구 패키지·앱 카탈로그)를 배포하지만, 설치되는 순간 *사용자의 인스턴스*가 된다 — 사용자는 어휘를 더하고, 앱을 설치·저술하고, 대화·설정을 쌓는다. 이 둘의 경계는 **단일 진실** `data/core_manifest.json` 하나로 그어진다(`scripts/build_core_manifest.py`가 **git 추적 집합**=배포에 딸려오는 것에서 파생, 손목록 없음). 원래 이 경계는 `.gitignore`·electron-builder 필터·업데이트 heuristic 셋에서 제각각 인코딩돼 서로 어긋났는데(어휘가 stale 보존되는 등), 이 매니페스트로 접어 네 곳이 한 진실을 향하게 했다.

두 불변식:

- **설치가 다 깔지 않는다.** 많은 패키지가 자기 API 키를 요구해, 다 활성화하면 못 쓰는 것에 파묻힌다. 전체 카탈로그는 배포되되 **큐레이션된 소수만 기본 활성**(2026-09-13 부터 활성 여부의 정본은 폴더가 아니라 몸별 원장 `data/vocabulary/activation.json` — 최초 이관 때 `installed`=활성·`not_installed`=잠듦으로 한 번 기록되고, 그 뒤 폴더 이름은 활성 의미를 갖지 않는다. 위 '도구 패키지 시스템'). 각 패키지는 `origin`(core/user)을 갖고, 설치 파일 패키징(`build_dist_filter.py`)이 매니페스트 주도라 사용자의 커밋한 개인 앱·파일은 배포로 새지 않는다. 개인 패키지를 커밋해도 코어에서 빼려면 opt-out(`.origin`=`user`).
- **업데이트가 사용자 것을 안 덮는다.** 재설치·업데이트는 코어 소유 파일만 갱신한다(`main.js` `initUserData`). 사용자의 **설치 상태**(어떤 묶음을 깨우고/재웠는지 — 활성 원장과 폴더 배치), 저술한 어휘·앱, 설정, 대화 이력은 그대로 살아남는다 — 업데이터가 번들 기본 배치를 다시 강요하지 않고 사용자가 고른 폴더 위치를 존중(`syncPackagesPreservingState`). 코어 어휘 산출물만 매니페스트 기준 강제 갱신.

헌법적으로 이건 하부/상부 이음매(substrate/superstructure)와 표준-코어(기능어 self/others/table=표준 vs 내용어=사전) 원칙을 **패키지·앱·설치·업데이트 층까지 밀어낸 것**이다. 상세: technical.md '설정 파일 위치'.

## 이음매 시민권 (커밋·부팅 게이트, 2026-07-25~26)

액션(어휘)은 `--check` 삼각 검증이라는 시민권을 오래 가졌지만, **액션이 아닌 것**(이음매 = 인증 게이트·이벤트 루프 규율·공개 라우트·파생물·부팅)은 주석과 관습으로만 지켜졌다. 같은 부류의 검사를 이음매에도 준다 — 전부 AST/실측 기반, 의존성 0, pre-commit + CI(`.github/workflows/`).

- **인증 게이트 fail-closed**: `remote_access_guard` 가 블록 전체를 `except: pass` 로 감싸 "보수적"이라 불렀지만 실제로는 fail-open 이었다(판정자 `is_external_request` 는 "로컬임이 증명될 때만 로컬"인데 래퍼 한 줄이 그 규율을 무효화). 판정 불능 → **503**(조용히 열리는 대신 시끄럽게 멈춘다), 인증 실패 → 401.
- **공개 노출 ↔ 인증 대조 가드**(`check_public_routes.py`): "자체 시크릿 게이트 보유"라는 주석을 검사로 승격. 오라클은 코드가 아니라 **살아있는 라우트 테이블**(실제 `app.routes` 를 훑고 실제 `is_public_remote_path` 에 묻는다 — 등록 목록을 재파싱하면 그 파서가 또 드리프트한다). 헬퍼 안에서 검사하는 간접 호출까지 추적하고, **공허한 통과를 금지**(거짓 초록은 붉은 것보다 나쁘다).
- **이벤트 루프 규율 가드**(`check_event_loop.py`): async 본문의 동기 블로킹 호출은 단일 프로세스 백엔드를 세우고, 이 서버는 자기 자신을 부르는 경로가 잦아(창고 폴러→공개 얼굴→터널→자기) 자기교착이 된다 — 같은 부류가 세 번 재발했다. ★정확도가 전부라 중첩 sync 함수·람다·클래스 메서드를 허용 규칙으로 두고 **음성 픽스처를 미탐 픽스처보다 중히** 본다(오탐 한 번이면 가드가 꺼지고 미탐도 같이 사라진다).
- **신선 clone 게이트**: main 이 개발 기계에서만 통과하고 clone 에서는 `--check` 실패였다(원인 둘 다 *커밋되지 않은 로컬 상태*) → 커밋된 것만 보는 눈을 CI 에 붙이고, 파생물 3종을 추적으로 돌리고, 파생 결정성(auth 레지스트리를 import 아닌 AST 로)까지 고쳤다.
- **부팅 관측**(`boot_status.py`): lifespan 의 `except: print(...실패 무시)` 블록 10개를 성패 양쪽 계측(제어 흐름 무변경). `/world-pulse/health` 가 `boot` 절을 함께 내보내고 부팅 실패가 하나라도 있으면 overall 을 degraded 로 올린다 — 사흘 뒤 "왜 스케줄이 안 도나"의 답이 터미널 스크롤 저편에 있지 않게.
- **윈도우 이식성 게이트**(`check_win_portability.py`): 유닉스 전용 stdlib 의 무가드 톱레벨 import 탐지. ★위험지대는 규율 잡힌 `backend/` 가 아니라 **데이터 취급되는 실행 코드** `data/packages/`.

**밭 폐쇄 — 발견을 기다리지 않고 탄생을 차단한다**(2026-08-27). 상상훈련이 같은 속(屬)의 새 종을 네 회차 연속 발견한 뒤, 구조 원인이 "판정 자리의 전수 목록이 없고 *발견*이 스윕의 입구였던 것"으로 밝혀졌다. 교리 「부류 스윕은 관문을 먼저 쓰고 고쳐라」를 밭마다 적용해 **census → 일괄 스윕 → 상설 관문**의 연쇄로 닫았고, census 가능한 밭 여섯(값 판정·경로 해석·compute 식 비교·파라미터 표면 일치·시간 의미론·동시성)이 전부 닫혔다.

- **사설 값 판정**(`check_value_judgment.py`) — AST census 267 원시 히트 → 유의 60자리, 15자리를 `text_match`/`values_equal`/`relation_identity` 위임으로 스윕. 잔여 34자리는 **동결 목록이 아니라** 자리마다 `# vj-ok: <사유>`(침묵 클램프 교리와 같은 태도).
- **경로 해석**(`check_field_path.py`) — `"items.0.title"` 이 표면마다 값/None/오류로 갈리던 워커 5방언을 `common/field_path.py` 한 벌로. 결측(MISSING)≠null 구별을 보존한다.
- **compute 식 비교** — `safe_expr` 의 파이썬 원시 비교(`"Seoul"=="seoul"` 이 거짓·혼합 타입은 TypeError)를 AST 재작성으로 값 코어에 위임. 같은 몸의 `filter` 와 다른 선고를 내던 마지막 조건 표면이었다.
- **파라미터 표면 일치**(`test_surface_param_parity`) — 도구 스키마 ⊆ REST ⊆ MCP 포함을 기계가 단언(주석 의무를 검사로 승격).
- **시간 의미론**(2026-08-27, 사용자 판정) — 값 코어에 `DATETIME` 종류 신설. **선언 표기(`YYYY-MM-DD`[+시각][+`Z`/±HH:MM])만 날짜**이고 표기 밖·달력 위반은 수선 없이 텍스트다. 같은 순간은 같은 실체로 접히고(Z↔+00:00, +09:00 10시↔Z 01시, 날짜만↔그날 00:00 — 동등·순서·관계 키·그룹 키까지), naive/aware 혼합이나 날짜 vs 비표기 텍스트의 순서는 **판정 불능(정직 거절)**이다. ★표면 스윕이 0이었다 — 앞선 밭 폐쇄가 모든 판정을 코어 한 벌로 접어 둔 덕에 종류 하나를 더하니 filter·블록·compute·정렬·키·응답 변환이 자동 승계했다. **밭을 먼저 닫으면 언어 개정이 싸진다.**
- **동시성**(`check_concurrency.py`) — 기계로 판정 가능한 셋만 정직하게: `sqlite3.connect` timeout 미선언 67자리를 전부 명시(다중 프로세스가 같은 DB 를 쓰는 몸에서 **잠금 대기는 기본값 암묵 의존이 아니라 저자의 결정**), 리로드 워커 안 Thread 13자리에 수명 설계 사유(`# cc-ok`), `check_same_thread=False` 1자리에 잠금 풀 설계 명시. 수용된 잔여(엔진 스레드 50자리·"긴 작업" 판정·락 없는 공유 상태)는 관문 헤더에 명문화하고 그 규율은 pitfall 원장이 소유한다.
- ★**자동 편입은 기각**: 명단 밖의 정규화 없는 원시 비교를 기계가 자동으로 끌어오면 *한 벌을 채택하는 것이 벌칙*이 되는 역유인이 생긴다 — 관문 헤더에 명문으로 남겼다.

## 시스템 통계

> 아래 마커 구간은 `scripts/build_ibl_nodes.py`가 레지스트리 실측과 `docs/generated_templates/`의 편집 원문으로 통째 재생성한다(손 수정 금지). 설명을 바꾸려면 템플릿·설명 원문을 편집한 뒤 빌드한다. 마커 밖 항목(프로젝트·해마 등 런타임 수치)은 날짜를 달아 손으로 갱신.

<!-- IBL_STATS:START -->
- 도구 패키지: **51개** (+ 백엔드 extensions **5개**), IBL: **6노드 171 액션** (sense 39·self 58·limbs 13·others 20·engines 19·table 22)
- backend **.py 728개**(test 제외, git 추적 기준) — 층 디렉토리 `base 123 · datastore 102 · ibl 100 · cognition 102 · services 116 · surface 106`(+ common 33·providers 16·channels 4·drivers 3). 가이드 **111개**(guide_db 등록 **104**)
- op 분기 액션 **86개** — 핸들러 구현은 전부 `_OP_DISPATCHERS` 표준(**34개 패키지**, 나머지는 패키지 밖 backend-native), `--check` 가 src↔tool.json↔handler 를 AST 정확 비교. 부작용 여부는 통화(`returns`)에서 분리된 `side_effect:` 선언(true 59·false 23·미선언 89)
<!-- IBL_STATS:END -->
- 활성 프로젝트: 24개 (시스템 프로젝트 수동모드·앱모드 포함), 에이전트 33개 (2026-10-04 실측)
- 해마 코퍼스 **3,746 용례** (2026-10-04 실측 — 라이브 수치는 조종실·memory.md)
- 등록 스크립트 `data/scripts/`(`registry.yaml` + .py) — 어휘가 아닌 절차의 거처. 개수는 레지스트리가 정본이다.

## 참조

- IBL 명세: `data/system_docs/ibl.md`
- 실행기억 & 해마: `data/system_docs/memory.md`
- 패키지 가이드: `data/system_docs/packages.md`
- 설계 철학 (백서): `WHITEPAPER.md`

---
*변경 이력은 `git log`와 [changelog.log](changelog.log)를 따른다.*
