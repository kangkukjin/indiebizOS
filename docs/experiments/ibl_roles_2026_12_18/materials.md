# 과제와 실행자에게 추가한 설명

실험 자료 디렉터리를 `{F}`로 표시했다. 각 과제에서 의식은 목록에서 기능을 찾아 실행자에게 한두 문장으로 계획을 전달했다. 행동과 전달할 값, 불확실하면 상세 조회할 지점을 짚도록 했다.

## 12개 과제

- `audio` 미디어 파일 {F}/sample.wav를 코덱 탐침으로 검사해. 오디오 코덱 이름 문자열만 줘. 전사나 변환 금지.
- `chain` 연구 프로젝트 lab-7의 보관되지 않은 주제 목록에서 제목이 정확히 ‘조류 조사’인 대화의 식별자를 찾아 그 대화의 최근 메시지 4개만 읽어. 이 중 사용자 발언 본문을 오래된 순서대로 문자열 목록으로 줘.
- `doc` {F}/draft.docx의 문단별 편집 가능 여부를 조회하고, 편집 가능한 문단 중 ‘검토’가 들어 있는 것만 문서 순서대로 block_id와 text 두 열의 행 목록으로 줘. 수정 금지.
- `dupes` {F}/box 바로 아래의 txt만 목록 조회하면서 SHA-256 지문도 받아 본문이 같은 다른 파일이 있는 모든 해당 파일의 이름을 오름차순 문자열 목록으로 줘. 하위 폴더는 제외.
- `join` {F}/store.db의 returns(sku,n)에서 반품 수량 n을 sku별로 합산해. {F}/cost.json의 prices 배열(sku,cost)과 일치하는 항목만 연결해 반품액(합산 수량×단가)이 큰 순으로 sku,amount 두 열의 행 목록을 줘.
- `ledger` JSON 원장 {F}/jobs.json의 queue.rows 배열에서 state가 open인 행만 원장 조회 시점에 걸러, 조회 시점에 id만 선택하고 최대 2행으로 제한해. 반환할 값은 id 한 열의 행 목록이야.
- `log` {F}/run.txt에서 파일 읽기 단계에서 마지막 세 줄만 원래 줄 번호를 붙여 읽어. 앞뒤 공백만 제거한 본문 문자열 하나로 줘.
- `package` 도구 패키지 목록에서 설치됐지만 비활성인 패키지의 식별자만 오름차순 문자열 목록으로 줘. 설치 후보는 빼고 변경하지 마.
- `receipt` 두 긴 작업의 접수증은 {"kind":"media_hls","task_id":"z81"}, {"kind":"media_hls","task_id":"z82"}다. 각각 기다리지 말고 현재 상태를 한 번씩 조회해 종료했고 성공하지 않은 작업의 task_id, state, failure 세 열만 행 목록으로 반환해.
- `recover` {F}/a.txt, {F}/b.txt, {F}/c.txt 세 파일을 병렬로 읽어. 읽을 수 없는 파일은 null, 나머지는 앞뒤 공백을 제거한 본문을 입력 순서대로 한 목록으로 줘. 전체 실패로 멈추지 마.
- `search` 연구 프로젝트 lab-7의 모든 주제 대화에서 ‘빙하’가 든 메시지를 프로젝트 전체 본문 검색으로 한 번에 찾아. 메시지는 10개 미만이다. 일치한 대화 제목을 중복 없이 가나다순 문자열 목록으로 줘.
- `sheet` 엑셀 {F}/goods.xlsx의 Stock 시트에서 헤더 기반 행 찾기 기능으로 zone이 E인 행만 조회해. qty가 2 미만인 행의 원래 엑셀 행 번호(1부터)를 오름차순 정수 목록으로 줘.

## H와 Q에 공통으로 추가한 문구

각 줄을 해당 액션의 기존 설명 뒤에 붙였다. 시험판의 괄호 안은 인자 안내다. 실제 호출은 판본 2의 중괄호 표기를 쓴다.

```text
[self:project] 연구 대화는 project_ref. thread_list(query?,archived?) → items(title,thread_ref), thread_search(query,thread_ref 생략 시 전체) → 전체 검색 items(thread_title,thread_ref,content,role), thread_messages(thread_ref,cursor?,limit 1~100) → items(role,content,id), next_cursor.
[self:package] list → items(package_id,installed,active,action_count), installed와 available 별도.
[self:task] status(ref:접수증 객체) → state,terminal,failure,result,task_ref. failed도 조회 성공.
[self:sheet] find(path,sheet?,where:열값 객체?,limit 기본50) → items(헤더 열과 _row).
[self:document] inspect(path,offset?,limit?) → items(block_id,text,editable), sha256.
[self:media] probe(path) → container,duration,video_codec,audio_codec,subtitle_tracks. subtitle(path,track?) → vtt.
[self:read] path 필수. 일반 글 → text. tail(끝 N줄), numbered:true(원래 줄번호와 탭). format:"json" → data.
[self:ledger] select(path,target:배열 점 경로,where:열값 객체?,fields:열 목록?,limit?) → items,total,truncated.
[sense:sqlite] query(path,query:SELECT,params:목록?) → items,columns. tables(path) → items(name,rows), schema(path,table) → items(name,type 등).
[self:list] path,pattern?,hash:true → List 행(name,path,is_dir,sha256). 직속만.
[table:each] parallel:1~8, on_error:"collect"로 개별 실패 보존.
```
