# 동영상 제작 가이드 — 강의 덱이 영상의 원본이다

강의 덱·스피커 노트·음성으로 MP4를 제작하거나 렌더를 재개할 때 쓴다. 슬라이드만 만들 때는 [slides.md](slides.md), 자막 구간과 싱크를 검수할 때는 [video_subtitle.md](video_subtitle.md)를 연다.

## 나레이션을 만드는 방법

- **덱의 스피커 노트를 기본 화자로 읽는 영상**은 `[self:deck]{op:"video", lecture_id}` 한 번으로 렌더한다. 장별 음성 합성과 화면 길이 맞춤이 포함된다.
- **내 목소리로 읽는 영상**은 등록 스크립트 `나레이션생성`으로 장별 WAV를 준비한다. 덱 렌더는 준비된 장의 WAV를 사용한다. [내 목소리 나레이션 가이드](voice_narration.md)
- **장면 편집이나 오디오 브리핑에 쓸 MP3가 따로 필요할 때**는 등록 스크립트 `tts`를 실행한다. 아래 예시는 현재 프로젝트의 outputs에 저장하고 파일 경로(`path`)와 길이(`duration`, 초)를 반환한다.

```ibl
[self:script]{id:"tts", args:{text:"오늘의 첫 소식입니다.", output_filename:"opening.mp3"}}
```

기본 화자는 Gemini의 `Charon`이다. Gemini는 `voice`와 자연어 낭독 지시 `style`을 받는다. Edge를 쓰려면 `args`에 `engine:"edge"`를 넣고, 필요하면 `voice`, `rate`, `pitch`를 지정한다.

## 반복 제작의 기본 경로

`영상제작파이프라인` 등록 스크립트는 이 가이드의 덱 제작법을 버전 있는 절차로 묶는다.
덱·정본 원고가 준비되면 `[self:script]{op:"run", id:"영상제작파이프라인", args:{lecture_id, source, references:["원천 글 경로"], voice, mode:"inspect"}}`.
프로젝트 덱은 lecture_dir도 지정한다. inspect는 입력·자원·길이를 확인하고 supervision_checkpoint를
공유 로그에 남긴다. 활성 감독은 이 의미 이정표에서 필요한 원문을 확인하고 개입할 수 있다.
검토 후 **같은 인자와 반환된 manifest_hash**, mode:"run", background:true로 한 번 실행한다.
렌더 기본값 `captions:true`는 생략과 명시가 같은 제작법이다. 다른 옵션·파일 변경은 재점검한다.
음성·접합·렌더·측정은 프로그램이 이어간다. 진행률은 로그, 기다림은 script status의 wait로 읽는다.
입력·목소리·제작법이 바뀌면 지문이 바뀌어 재점검을 요구한다. 원고가 바뀐 장의 음성만 다시 만들며,
완료 산출물의 지문까지 같아야 재사용한다. 살아 있는 같은 덱 작업은 중복 실행하지 않는다.
기계 측정은 의미·발음·자연스러움을 승인하지 않는다. 실제 청취 범위를 마지막 검수에 남긴다.
상태·출력 경로는 이 스크립트의 status/result에서 받는다. 이전 제작의 `video_state.json` 경로를 추정하지 않는다.

동일한 HTML 틀을 쓰는 여러 장은 `슬라이드틀적용`을 사용한다. 공통 틀 파일은 한 번만 만들고
장별 제목·부제·창작 SVG 등은 JSON 내용 파일로 모은다. {{title}}처럼 슬롯을 만들되,
HTML 삽입이 필요한 부분만 {{visual_html}}처럼 이름을 붙인다. 일반 문자열은 자동 escape한다.
이 경로는 AI 호출 없이 기존 슬라이드 렌더러를 사용한다. 이미지 중심의 창작을 임의로 HTML로
대체하라는 뜻은 아니다. 같은 틀이 이미 선택된 작업에서 바깥 HTML 재생성을 없애는 경로다.
확정 제목은 행의 `title` 하나로 둔다. `fields.title`이 다르면 쓰기 전에 거절한다.
반환 행의 `title`·`speaker_note`는 입력 복사가 아니라 저장된 덱의 실제 값이며, 재사용한 장의
사용자 수정도 그대로 드러낸다. 렌더 전에 이 값과 확정 원고를 대조한다. custom의 덱 title만
같다고 화면 제목까지 같다고 보장되지는 않으므로 화면도 확인한다.

정확한 문구와 자막 여백이 계약이면 공통 틀의 `{{title}}`에 제목을 연결하고 본문 높이를
명시한다(1280×720의 하단25% 확보라면 본문540px·빈 띠180px). 테마 공통 장식도 검사한다.
현재 HTML 테마는 `.slide-container::after`에 서명을 추가하므로 완전히 빈 하단이 필요한 틀에는
`<style>.slide-container::after{content:none !important;display:none !important}</style>`을 넣는다.
이 CSS가 본문 도형까지 치워 주지는 않는다. 렌더된 모든 PNG의 여백과 제목을 확인한 뒤 영상화한다.
생성 지시의 준수나 입력 메타 재독을 실제 산출물 검증으로 대신하지 않는다.

## 흐름 — "동영상 만들어줘" 의 결정론 경로

0. **원본이 음성 파일일 때** (녹음·강연 m4a/mp3/영상에서 출발) — 먼저 받아쓴다:
   `[sense:listen]{path:"<파일>", op:"transcribe"}` → 전사문이
   `outputs/transcripts/` 에 남고 `transcript_path`로 반환된다. 파일 입력에는 마이크가 필요 없다.
   전사문은 요약이 아니라 전문이라 **오프닝·클로징 인사말이 보존된다** — 그대로 첫 장·마지막 장 슬라이드가 된다.
   그다음 `[self:material]{op:"add", lecture_id, file_path}` 로 덱에 붙이면 아래 1번으로 이어진다.
   긴 파일은 공통 설정의 `segment_seconds`로 분할한다. partial이면 같은 호출로 완료 구간을 재사용하며 재개한다.
   소리 내용·음악 편집 검수는 [오디오 듣기 가이드](audio_listen.md)의 analyze/inspect를 사용한다.

1. **덱 준비** — 이미 있는 강의를 쓰거나, 원고에서 새로 만든다:
   - `[self:lecture]{op: "create", title, thesis, audience}` → `[self:material]{op: "add"}`(원고·자료)
   - `[self:slide]{op: "create", instruction, content}` × N — 장마다 **스피커 노트(나레이션 초안)가 자동 시드**된다.
   - 나레이션을 다듬으려면 강의 창에서 노트를 편집(사용자 편집은 보존됨).
2. **렌더** — `[self:deck]{op: "video", lecture_id}`:
   - 슬라이드 PNG + 장별 스피커 노트 → TTS → **나레이션 길이에 씬 길이 자동 맞춤** → FFmpeg 합성.
   - 기본 **백그라운드**(즉시 반환) — **별도 프로세스**라 백엔드가 리로드돼도 렌더는 계속된다. `wait: true` = 동기.
   - **진행 확인은 `[self:deck]{op:"video", lecture_id, check: true}`** — 렌더를 새로 걸지 않고 상태만 묻는다.
     `stage`·`index`/`total`(씬 몇 장째)이 하트비트로 갱신되고, 렌더가 죽으면 pid 로 판정해 **`interrupted`** 로 확정된다.
     즉 `building` 은 "지금 살아서 돌고 있다"는 뜻이다 — 죽은 렌더를 기다리는 일은 없다.
   - 소요: 정지 슬라이드 덱은 **장당 수 초**(12장 ≈ 1분). 프레임을 장마다 수백 장 찍지 않고 한 장을 늘여 인코딩한다.
   - 옵션: `engine`(기본 **gemini** / `edge`=무과금) · `voice`(gemini 기본 **Charon**, `Sulafat`·`Achird` 등 / edge 는 `ko-KR-SunHiNeural` 등) · `style`(gemini 전용 자연어 연기 지시) · `rate`(edge 전용) / `transition`(fade 기본) / `bgm_path` / `output_filename` / `captions`(기본 false, true면 스피커 노트 기반 자막을 영상에 합성).
   - **나레이션 비용**: 선택한 음성과 엔진을 유지한다. 시험 때문에 다른 목소리를 자동으로 만들지 말고, 검증된 기존 오디오를 재사용한다.
   - 노트 없는 장 = 무나레이션 씬(기본 길이). 결과의 `missing_notes` 로 확인.
   - **자막 옵션**: 실제 나레이션 길이에 맞춰 스피커 노트를 짧은 2줄 구간으로 나누고 영상에 직접 합성한다. 시스템 ffmpeg의 `subtitles`/libass 필터에 의존하지 않으며, 편집 가능한 `.captions.ass`도 함께 남긴다. 요청했는데 원문·한글 폰트·합성 중 하나가 실패하면 무자막 영상을 성공으로 반환하지 않는다.
   - **★내 목소리로 굽기**: 렌더 전에 `[self:script]{op:"run", id:"나레이션생성", args:{lecture_id}}` 를
     한 번 돌리면 장별 스피커 노트가 사용자 본인 목소리로 구워져 `narration/<slide_id>.wav` 에 쌓인다.
     그다음 이 op 를 평소대로 부르면 된다 — **그 장에 wav 가 있으면 TTS 대신 그 파일을 쓴다**(engine·voice 무관).
     장별로 섞여도 된다(어떤 장은 내 목소리, 나머지는 TTS). 결과의 `preset_narration` 이 쓰인 장 수.
     **낭독 속도는 1.0x(본래 속도·보정 없음)가 표준**이다 — 옛 0.9x 감속 보정은 폐지(2026-09-01 사용자 판정).
     느리게 하려면 `args.speed` 를 넘긴다. 씬 길이는 나레이션에 맞춰지므로 타임라인은 자동으로 다시 맞는다.
     검증된 음성을 재사용하고, 레퍼런스 교체나 굽기 시간이 문제일 때는 [voice_narration.md](voice_narration.md)를 연다.
3. **산출물** — `outputs/lectures/<id>/video/lecture_video.mp4` (h264+aac). 자막 옵션을 켜면 같은 이름의 `.captions.ass` 원본이 함께 생기고 결과 봉투에 `caption_burned`·`captions`·`caption_file`이 실린다.

## 원칙

- **압축 원고**: 원문의 중심 논지·대안·적용 대상의 단서를 함께 보존한다. 개별 독립을
  이야기하면서 공동체라는 대안이나 '모두에게 필요한 선택은 아니다'를 삭제해 주장 범위를 넓히지 않는다.
- **길이는 먼저 계산**한다. 이미 확정한 같은 목소리의 낭독 속도로 본문 글자 예산을 정한 뒤 쓴다.
  원고 길이를 맞추려고 낭독 속도를 올리지 않는다.
- **원고 한 벌**: `## s001 — 제목` 형식의 파일을 준비하고 아래 기존 등록 스크립트에 경로를 준다.
  원고를 모델이 다시 타이핑해 노트로 옮기지 않는다. 자료 사본도 같은 원본에서 갱신된다.

```ibl
$준비 = [self:script]{op:"run", id:"나레이션원고추출", args:{lecture_id:"${강의}", source:"${원고경로}", apply_notes:true}}
$굽기 = [self:script]{op:"run", id:"나레이션생성", args:{texts_file:"$준비.path", out_dir:"${강의폴더}/narration_raw", voice:"${목소리}"}, background:true}
```

준비 결과의 `estimated_seconds`는 추정이며 실제 WAV·MP4 길이로 확인한다. `inspect:true`는
파일을 쓰지 않고 길이와 노트 불일치를 점검한다. 이미 구운 노트를 바꾸면 해당 장을 `force:true`로
다시 굽는다. 스크립트 상태를 확인한 뒤 인사말붙이기와 deck video로 이어간다.
출력은 `[self:script]{op:"run", id:"영상음량정렬", args:{src:"${렌더경로}", dst:"${최종경로}"}}`로
정적 게인을 적용한다. 결과의 true peak·목표 미달량을 보고하고 상한을 위해 필요한 음량 차이는 보존한다.

- **화면 검수**: 문장 끝 한 글자만 새 줄로 떨어진 조판도 고친다. 공통 HTML 규약은 재사용하고,
  같은 덱의 슬라이드를 동시 생성하는 것은 저장 충돌 방지가 확인된 경로에서만 한다.
- **음성 검수**: 전사는 내용 누락 확인용이다. `[sense:listen]{op:"inspect"}`로 실제 파일의
  피크·무음·신호를 측정하고, 발음·문장 끝·이음매는 `op:"analyze"`에 구체적인 질문으로 듣는다.
  앞뒤만 들을 때는 완성본의 실측 길이로 `ranges`를 지정한다. question의 시간 표현만으로는 전체 청취가 줄지 않는다.
  음성 검사 실패 뒤 이미 성공한 화면 검사를 반복하지 않는다. 실패 응답의 `result_ref.completed_calls`로
  그 결과를 참조하고 음성만 다시 검사한다.
  신호 측정만으로 자연스러움을 확정하거나 일부 구간만 확인하고 영상 전체를 검사했다고 쓰지 않는다.

- **품질은 덱에서 나온다** — 슬라이드 큐레이션(slides.md §1)과 스피커 노트 퇴고가 영상 품질의 전부다. 렌더는 결정론.
- **부분 렌더**: PNG가 없는 장은 `skipped`와 사유가 있는 `errors`로 보고하고, `expected_scenes`와
  `rendered_slide_ids`를 보존한다. MP4가 생겨도 `source_complete:false`이며 IBL에서는
  `PARTIAL_SOURCE`가 된다. `[catch]`의 `$error.partial`에 부분 파일·자막·누락 정보가 있다.
  `check:true`와 `self:task`의 status/wait/cancel도 이 완전성을 전달한다. 작업 상태 succeeded는
  렌더 프로세스 종료이고 전건 달성은 아니다. task 경로의 partial은 투영이므로 파일은 `.result.output`이다.
  복구 뒤 새 파일명으로 다시 렌더하고 원본은 보존한다. 실강 녹음에서 안 띄운 `unrecorded`와
  의도적으로 노트가 없는 장은 PNG 접근 실패가 아니므로 구분한다.
- 실패한 렌더는 `check: true` 의 error 를 읽고 원인(TTS 실패·PNG 누락 등)을 고친 뒤 재호출.
  `interrupted` = 렌더가 끝나기 전에 끊긴 것(프로세스 사망) — 원인 로그는 `video/render.log`, 그냥 다시 부르면 된다.
- **폴링은 상태 파일을 직접 긁지 말고 `check: true` 로** — 파일만 보면 죽은 렌더의 `building` 을 그대로 믿게 된다
  (2026-08-17 실사고: 리로드에 죽은 렌더를 20분간 '진행 중'으로 오독).
- BGM·음성 톤 변경 = 같은 op 재호출(덱 불변, 렌더만 다시).
