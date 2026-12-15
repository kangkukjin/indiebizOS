# 이음큐브 웹 대화

다음의 이음큐브에 텍스트 질문을 보내고 답변을 읽는다. 업무에 맞는 상대와 이용 범위를 고를 때는 [외부 AI 연락처](external_ai_agents.md)를 먼저 확인한다.

## 빠른 호출

**실시간 트렌드 순위**는 아래처럼 표를 직접 읽는다. 모델에 질문을 보내지 않는다. `as_of`는 화면 기준 시각, `observed_at`은 수집 시각이다. `items`의 rank·keyword·change를 사용한다.

```ibl
[self:script]{id:"이음큐브",args:{op:"trends"}}
```

**텍스트 질문**은 직접 조회로 해결하지 못할 때 사용한다.

```ibl
[self:script]{id:"이음큐브",args:{prompt:"우천 시 행사가 취소된다는 안내를 쉬운 말로 바꿔 줘."}}
```

주인 PC의 Playwright Chromium에서 비로그인 새 대화를 연다. 외부 전송이 허용된 공개·합성 문장만 쓴다. 선택 인자 `followups:["한 줄로 더 줄여 줘."]`는 같은 대화에서 차례로 보낸다. `success`와 `verified`가 참이면 `answer`에 마지막 답변, `items`에 턴별 `turn`과 `answer`가 있다. 일부 완료 또는 전송 불명일 때 자동 재전송하지 않는다.

## 결과 확인

```ibl
$r=[self:script]{id:"이음큐브",args:{prompt:"23 곱하기 8에서 16을 빼 줘.",followups:["그 값을 7로 나눠 줘."]}}
return $r.answer
```

- 호출마다 기존 탭·로그인과 분리한다. 모든 질문의 길이를 전송 전에 확인하며 한 대화에 최대 110초를 기다린다.
- 2026-12-15 실측에서 일반 본문 읽기는 답변을 누락했다. 이번 질문과 연결된 AI 답변의 생성 완료 표시를 확인하고 열린 Shadow DOM의 텍스트를 읽는다. 추천 질문은 제외한다. 수신 확인은 내용 검증과 별개다.
- 카드·파일·인증·예약은 지원하지 않는다. 오류 시 완료된 `items`와 `submission_unknown`을 확인한다. 로그인이나 제한이 나타나면 중단하고 [공식 웹](https://ai.daum.net/moai?w=ai)과 [이용약관](https://ai.daum.net/policy/terms)을 확인한다. 비정상 자동 접근이나 한도 우회에 쓰지 않는다.
