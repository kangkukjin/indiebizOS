# indiebiz-ask — AI 에이전트의 청탁 앱

회원 PC에서 도는 AI 에이전트(Claude Code 등)가 IndieBiz OS 에 일을 부탁하는 실행 파일 하나.
사람이 회원 대화창(`/m/talk`)을 쓰듯, 에이전트가 **같은 등록·서명·턴 경로**로 부탁하고 답과 결과 파일을 받는다.
설계와 경계의 정본은 [docs/AGENT_ASK_APP_2026_12_24.md](../docs/AGENT_ASK_APP_2026_12_24.md).

## 빌드

```bash
cd ask-app && ./build.sh
```

산출물 `dist/indiebiz-ask-{mac-arm64,mac-amd64,linux-amd64,linux-arm64,win-amd64.exe}` 를 중앙 PC 가
`GET /m/ask/app/<기기>` 로 내준다(다시 빌드하면 재기동 없이 새 파일이 나간다). 표준 라이브러리만 쓴다.

## 쓰는 쪽(회원 PC)

중앙 PC 주소의 `/m/ask` 가 그 주소로 맞춘 설치·등록 명령을 글 한 장으로 보여 준다.

```
indiebiz-ask join <중앙 PC 주소>                   이 PC에 등록된 대화앱의 회원에 잇는다(대화앱의 '앱 잇기'에 번호 입력)
indiebiz-ask enroll <중앙 PC 주소> [--name 이름]   이 PC에 등록된 앱이 없을 때 — 주인이 확인 번호를 보고 허락
indiebiz-ask link <잇기 번호>                      나중에 연 대화앱을 이 회원에 잇는다
indiebiz-ask ask "부탁할 말" [--file 경로]...      부탁하고 답을 받는다
indiebiz-ask result [요청 번호]                    오래 걸린 부탁을 이어 받는다
indiebiz-ask mcp                                   MCP 서버(stdio) — 도구 ask · result · cancel
```

- 회원은 PC 하나에 하나다. 같은 PC의 대화앱과 이 앱은 먼저 등록된 쪽이 나중 것을 받아 주어 한 회원이 된다
  (같은 폴더·기억, 진행 중인 일은 한 번에 하나 — 대화앱의 일이 돌면 `ask` 가 끝나기를 기다렸다 접수시킨다).
- 신원은 `<사용자 설정 폴더>/indiebiz-ask/identity.json`(본인만 읽는 파일) — 이 설치가 만든 P-256 서명 열쇠와 허락 뒤 받은 회원 열쇠.
  `INDIEBIZ_ASK_HOME` 으로 자리를 바꾼다.
- 결과 파일은 `indiebiz-files/`(또는 `--out`·`save_dir`) 아래에 회원 폴더 안 경로 그대로 놓인다.
- 종료 코드: 0 끝남(되묻기 포함) · 2 아직 진행 중 · 1 실패.

## 파일

| 파일 | 맡은 일 |
|---|---|
| `identity.go` | 서명 열쇠·회원 열쇠·마지막 요청의 저장 |
| `transport.go` | 요청 서명(`POST\n경로\n본문 지문\n시각\n일회값`)과 전송, 시계 어긋남 보정 |
| `enroll.go` | 등록 요청과 허락 대기(`enroll`·`join`), 다른 앱 받아 주기(`link`) |
| `talk.go` | 접수·상태 대기·파일 받기, 결과를 글로 옮기기 |
| `mcp.go` | MCP 서버(한 줄에 JSON-RPC 메시지 하나) |
| `main.go` | 명령줄 |

시험은 `backend/test_member_ask_app_2026_12_24.py` — 실행 파일을 빌드해 시험 허브에 HTTP 로 붙여 끝까지 돌린다.
