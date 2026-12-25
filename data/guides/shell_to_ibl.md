# 셸·Python 습관을 IBL로 — 꼴과 이름

셸이나 Python으로 하던 일을 IBL로 쓸 때의 한 줄 꼴과, 식에 없는 일을 맡는 등록 스크립트·관용구의 이름이다.
찾은 것을 읽고, 뜯고, 저장하는 일을 **한 프로그램에 이어** 쓰고 볼 것만 `return`으로 받는다.

- `$파일`·`$폴더`·`$글`·`$주소`·`$db`는 네 값으로 바꾼다. 긴 글은 코드에 넣지 말고 `inputs`로 넘겨 `$이름`으로 쓴다.
- 상대 경로는 프로젝트 폴더 기준, 저장소 기준은 `~workspace/…`, 이번 턴의 임시 파일은 `~turn/…`이다.
  `[sense:sqlite]`의 상대 경로만 저장소 기준이다.
- 등록 스크립트는 `[self:script]{id:"이름", args:{…}}`, 관용구는 `[fn:이름]{…}`으로 부른다.
  자세한 인자는 `[self:script]{op:"list", id:"이름"}`과 `describe:["fn:이름"]`이 말한다.
- 스크립트는 한 번 부르는 데 1~2초 든다. 항목마다 부르지 말고 목록을 한 번에 넘긴다(`글도구`의 `items`, `HTML뽑기`의 `selector:"h1,h2,a"`).
- 스크립트에 넘길 경로는 `~turn/…` 글자가 아니라 `[self:write]`·`[self:list]`가 돌려준 `.path`다.

## 먼저 보는 열 가지

셸 도구(`run_command`)의 설명에도 이 구간이 그대로 실린다. 꼴을 고치면 거기도 바뀐다.

<!-- SHELL_TOOL_SHAPES:START -->
아래 일은 셸로 나가지 않고 execute_ibl 의 한 프로그램에 이어 쓴다(전체 표: read_guide "shell_to_ibl.md").
- cat·head·tail·sed -n: `[self:read]{path:$f}.text` · `{path:$f, limit:40}` · `{path:$f, tail:40}` · `{path:$f, start_line:5, end_line:20}`
- grep -rn: `[self:grep]{path:$d, pattern:"a|b", file_pattern:"*.py"}.items`
- find -name: `[self:file_find]{path:$d, pattern:"*.md"}.items`
- sqlite3: `[sense:sqlite]{path:$db, query:"select … where x = ?", params:[$v]}.items` (표·열은 `[fn:DB살펴보기]{path:$db}`)
- 여러 파일·DB에 같은 일: `$목록 >> [table:each]{parallel:4}{ return {이름:$it.name, 값:[…]{path:$it.path}…} }`
- 정규식·세기·정렬: `re.findall(…)` `collections.Counter(…).most_common(5)` `sorted($행, "칸", true)` 를 식에 그대로
- sed -i·문자열 치환: `[self:edit]{path:$f, old_string:"…", new_string:"…"}`
- cat > f: `[self:write]{path:"~turn/a.md", content:$글}`
- python3 임시 스크립트: `$s = [self:write]{path:"~turn/x.py", content:$코드}; [self:script]{path:$s.path, args:{n:1}}` — 인자는 stdin 의 JSON, 결과는 환경 변수 INDIEBIZ_SCRIPT_RESULT 가 가리키는 파일에 JSON 으로 쓴다
- 이 몸에 낱말이 없는 명령(pmset·mdfind 등)과 이 저장소 밖의 git 은 셸이 맞다
<!-- SHELL_TOOL_SHAPES:END -->

## 읽기

| 습관 | IBL |
| --- | --- |
| `cat f` | `[self:read]{path:$파일}.text` |
| `head -40 f` · `tail -40 f` | `[self:read]{path:$파일, limit:40}.text` · `[self:read]{path:$파일, tail:40}.text` |
| `sed -n '5,20p' f` (줄번호까지) | `[self:read]{path:$파일, start_line:5, end_line:20, numbered:true}.text` |
| 앞 2000자 | `[self:read]{path:$파일}.text[:2000]` |
| `head -c 2000 f` (바이트) | `[self:script]{id:"글도구", args:{op:"bytes", path:$파일, head:2000}}.value` |
| 100만 자가 넘는 글 | `[self:read]{path:$파일, format:"text", offset:0, limit:1000000000}.text` |

## 찾기

| 습관 | IBL |
| --- | --- |
| `grep -rn 말 d --include=*.py` | `[self:grep]{path:$폴더, pattern:"import", file_pattern:"*.py", limit:200}.items` → 행의 `파일`·`줄번호`·`내용` |
| `grep -l` · `grep -c` | `[self:grep]{path:$폴더, pattern:"import", output_mode:"files_with_matches"}.items` · `[self:grep]{path:$폴더, pattern:"import", output_mode:"count"}.total_matches` |
| `grep -C3` · `grep -F` · `grep -i` | `[self:grep]{path:$파일, pattern:"(", regex:false, ignore_case:true, context:3, limit:5}.items` → 행의 `문맥` |
| `find d -name '*.md'` | `[self:file_find]{path:$폴더, pattern:"*.md"}.items` |
| `ls -t d` (고친 때 순 앞 3개) | `sorted([self:list]{path:$폴더}, "mtime", true)[:3]` |
| `find -newer`·`-size` | `[r.path for r in [self:file_find]{path:$폴더, pattern:"*"}.items if not r.is_dir and r.mtime >= "2026-12-01" and r.size > 1000]` |
| `wc -l f` · `wc -m f` | `len([self:read]{path:$파일}.text.splitlines())` · `len([self:read]{path:$파일}.text)` |
| `du -s d` | `sum([r.size for r in [self:file_find]{path:$폴더, pattern:"*"}.items if not r.is_dir])` |
| `test -e f` · `stat f` | `[fn:파일정보]{path:$파일}` → `exists`·`is_dir`·`size`·`mtime`. 없어도 실패가 아니다 |

`[self:grep]`은 로그·백업·spill과 `.gitignore` 대상·숨김 폴더를 기본으로 빼고 `excluded`로 알린다. 로그는 `include_logs:true`, 무시 대상은 `include_ignored:true`나 그 폴더를 `path`로 준다.
`[self:file_find]`의 `/`가 든 패턴은 적은 단계만 본다. 하위 전체는 `**/이름`이고, `**`는 링크·숨김·캐시 폴더에 들어가지 않는다(들어가지 않은 곳은 `excluded`).
`limit`을 적지 않으면 맞는 것 전부를 준다. 찾는 폴더는 좁힌다. 작업공간 전체를 이름으로 훑으면 오래 걸려 시간 예산(25초)에서 거절된다.

## 견주기와 지문

| 습관 | IBL |
| --- | --- |
| `cmp a b` | `[self:read]{path:$파일}.text == [self:read]{path:$파일2}.text` |
| `shasum d/*` (이진 파일도) | `[[r.name, r.sha256] for r in [self:list]{path:$폴더, pattern:"*.md", hash:true}]` |
| 글의 `sha256`·`md5` | `[self:script]{id:"글도구", args:{op:"sha256", items:[$글, "둘째"]}}.value` |
| 토큰 수(`tiktoken`) | `[self:script]{id:"글도구", args:{op:"tokens", items:[$글, $글2]}}.value` (OpenAI 계열 `o200k_base` 기준, Claude의 수와는 다르다) |
| `diff -u a b` | `[self:script]{id:"글도구", args:{op:"diff", a:$글, b:$글2}}.value.lines` |

## 쓰기·복사

| 습관 | IBL |
| --- | --- |
| `cat > f` | `[self:write]{path:"~turn/a.md", content:$글}` |
| `cat >> f` | `[fn:덧붙여쓰기]{path:"~turn/a.md", 글:$글}` → 쓴 뒤의 `size`. `[self:write]`는 덮어쓴다 |
| `sed -i s/가/나/g f` | `[self:edit]{path:"~turn/a.md", old_string:"a=1", new_string:"a=2", replace_all:true}` |
| `mkdir -p d` · `cp a b` | `[self:mkdir]{path:"~turn/b"}` · `[self:copy]{src:$파일, dest:"~turn/b/c.md", if_exists:"overwrite"}` |
| `mv a b` | `[self:move]{src:"~turn/a.md", dest:"~turn/d.md"}` |
| JSON·CSV로 쓰기 | `[self:write]{path:"~turn/a.json", content:json($행)}` · `[self:write]{path:"~turn/a.csv", content:$행, format:"csv", columns:["이름","값"]}` |

`[self:copy]`의 기본은 같은 이름이 있으면 `(2)`를 붙이는 것이다. 다음 단계에는 돌려준 `.path`를 쓴다.
`덧붙여쓰기`는 읽고 다시 쓰므로, 다른 프로그램이 동시에 쓰고 있는 로그에는 쓰지 않는다.

## JSON

| 습관 | IBL |
| --- | --- |
| `jq .a.b f`·`json.load` | `[self:read]{path:$json}.data.name` (맨 위가 목록이면 `.data.items`) |
| 없을 수도 있는 키 | `get([self:read]{path:$json}.data, "없는키", "기본")` |
| JSONL | `[from_json(l) for l in [self:read]{path:$jsonl, format:"text"}.text.splitlines() if l.strip() != ""]` |
| 처음 보는 JSON의 생김새 | `[self:script]{id:"JSON훑기", args:{path:$json}}.items` → 자리마다 형·개수·길이·본보기 |
| `jq '.. '`로 깊이 찾기 | `[self:script]{id:"JSON훑기", args:{path:$json, op:"find", pattern:"react", limit:20}}.items` → `path`·`key`·`value` |
| 한 자리 아래 모든 값 | `[self:script]{id:"JSON훑기", args:{path:$json, op:"leaves", prefix:"scripts"}}.items` |

`JSON훑기`는 `limit`(기본 200)과 `max_chars`(기본 300)로 줄여 준다. `total`·`more`와 행의 `cut`을 보고 필요하면 늘린다.

## 글

| 습관 | IBL |
| --- | --- |
| `re.findall`·`sub` | `re.findall(r"(\w)=(\d+)", $글)` · `re.sub(r"\d+", "N", $글)` (import 없이) |
| 묶음 하나 | `re.search(r"b=(\d+)", $글)[1]` (못 찾으면 null이니 있을 때만) |
| 줄마다 고르기(`awk`·`grep -n`) | `[f"${i+1}:${l}" for i, l in enumerate($글.splitlines()) if "=" in l]` |
| `sort`·`uniq -c`·`sort -rn` | `collections.Counter($글.splitlines()).most_common(10)` |
| `csv.DictReader` | `[self:read]{path:$csv}.data.items` (칸은 글자다. 셈에는 `number(r.값)`) |
| 묶어 더하기 | `[self:read]{path:$csv}.data.items >> [table:groupby]{by:"이름", agg:{합:["sum","값"]}}` |
| `yaml.safe_load` | `[self:script]{id:"글도구", args:{op:"yaml", path:$yaml}}.value` |
| 자모가 풀린 한글(NFD) 합치기 | `[self:script]{id:"글도구", args:{op:"normalize", text:$글}}.value` |

## HTML

정규식으로 태그를 뜯지 않는다. 주석, `<template>`, 닫지 않은 칸 때문에 오류 없이 틀린 값이 나온다.

| 습관 | IBL |
| --- | --- |
| `soup.select("h1,h2")` | `[self:script]{id:"HTML뽑기", args:{path:$html, selector:"h1,h2"}}.items` → `tag`·`text`·`html`·`attrs` |
| 표를 행렬로 | `[self:script]{id:"HTML뽑기", args:{path:$html, op:"tables"}}.items` → 표마다 `caption`·`columns`·`rows` |
| 모든 링크 | `[self:script]{id:"HTML뽑기", args:{path:$html, op:"links"}}.items` → `text`·`href` |
| `get_text(" ")` | `[self:script]{id:"HTML뽑기", args:{path:$html, op:"text", selector:"body"}}.text` |
| 받은 글을 바로 | `[self:script]{id:"HTML뽑기", args:{html:$글, op:"links"}}.items` |

수집한 웹 문서의 원본 HTML은 저장본에 있다: `[self:read]{path:$r.source_ref.path}.data._page_structure.documents[0].html`.
내장 브라우저로 넘어가 읽은 저장본에는 이 칸이 없다(`.data.text`만 있다).

## sqlite

| 습관 | IBL |
| --- | --- |
| `.tables`·`.schema`를 한 번에 | `[fn:DB살펴보기]{path:$db}` → 표마다 `name`·`rows`·`columns` |
| `SELECT` | `[sense:sqlite]{path:$db, query:"select id, title from notify_log where title like ? limit 5", params:["%보고서%"]}.items` |

읽기 전용이고 한 번에 한 문장이다. `limit`을 적지 않으면 SQL이 말한 행 전부를 준다(한 번에 10만 행까지).

## 웹

| 습관 | IBL |
| --- | --- |
| `curl -I` | `[sense:http]{url:$주소}.items[0].status` |
| `curl` (API·원문 그대로) | `[sense:http]{url:$주소, op:"body", headers:{Accept:"application/json"}, max_bytes:5000000, max_preview:5000000}.items[0].body_preview` |
| `curl -o f` | `[self:download]{url:$주소, path:"~turn/h.json"}.path` |
| `curl -H "Referer: …" -o f` | `[self:download]{url:$주소, path:"~turn/a.jpg", headers:{Referer:$온곳}}.path` |
| `curl -d`·`requests.post` | `[self:script]{id:"웹보내기", args:{url:$주소, json:{q:"낱말"}}}.data` (`form`·`text`·`headers`도 받는다) |
| 쿠키로 이어 가는 요청 | `$a = [self:script]{id:"웹보내기", args:{url:$로그인, form:$폼}}` 뒤에 `cookies:$a.cookies` |
| 본문 글·로그인된 화면 | `[sense:crawl]{url:$주소}` (여러 주소는 `[fn:주소마다읽기]`) |

`[sense:http]`의 기본 상한은 64KB다. `body_truncated`를 보거나 위처럼 상한을 넉넉히 적는다. JSON은 `from_json(…)`으로 값이 된다.
403이 나온 페이지도 `[sense:crawl]`로는 열리기도 한다.
`웹보내기`로 바깥을 바꾸는 요청(글 올리기·주문·삭제)을 보낼 때는 주인의 승인 범위부터 본다.

## PDF·그림·압축·영상

| 습관 | IBL |
| --- | --- |
| `pdftotext` | `[self:read]{path:$pdf, pages:"1,3"}.text` |
| 일부 쪽을 못 읽은 PDF | `[try] { return [self:read]{path:$pdf}.text } [catch] { return {글:$error.partial.text, 못읽은쪽:$error.partial.data.incomplete_pages} }` |
| `pdftoppm` | `[engines:render]{op:"pdf", path:$pdf, pages:[1], output_path:"~turn/p"}.items` |
| 화면 찍기(HTML → PNG) | `[engines:render]{op:"html", html:$글, viewports:["800x600"], output_path:"~turn/x"}.items` |
| `sips`·`convert`(크기·형식·EXIF) | `[self:script]{id:"이미지변환", args:{path:$png, format:"webp", max_side:100}}.items` (정보만은 `op:"info"`) |
| `zip`·`unzip -l`·`unzip` | `[self:script]{id:"압축", args:{op:"pack", paths:[$파일], output:$zip}}` · `op:"list"` · `op:"unpack"` |
| `ffprobe` | `[self:media]{op:"probe", path:$mp4}` |

## 프로그램 돌리기·git·시험

| 습관 | IBL |
| --- | --- |
| `nohup 명령 &` | `$일 = [self:script]{id:"프로세스실행", args:{command:"sleep 1; echo hi", cwd:$폴더}}` |
| `sleep`으로 끝나기 기다리기 | `[self:task]{op:"wait", ref:$일.task_ref, timeout:20}.result` |
| `ps`·로그 끝 보기 · `kill` | `[self:task]{ref:$일.task_ref}` · `[self:task]{op:"cancel", ref:$일.task_ref}` |
| `git status` · `git log` | `[self:body]{op:"changes", days:1, limit:50}.items` · `[self:body]{op:"log", days:2}.items` |
| `git log -- f` · `git diff` | `[self:body]{op:"file", path:"data/guides/script.md"}.items` · `[self:body]{op:"diff", path:"data/guides/script.md"}.items` |
| `git show 커밋 -- f` | `[self:body]{op:"diff", commit:"9bab4fafe", path:"data/guides/script.md"}.items` |
| `pytest f` | `[self:script]{id:"시험", args:{files:["backend/test_register_text_scripts.py"], k:"json_shape"}}.items` |
| 빌드 관문 | `[self:script]{id:"빌드검증"}` (몇 분 걸린다. `gates`로 고른다) |

## 식에 없는 함수

식은 `re` `math` `statistics` `collections` `itertools` `datetime`까지다. 그 밖은 아래 차례로 고른다.

1. `글도구`: `sha256` `md5` `bytes` `quote` `unquote` `escape` `unescape` `b64encode` `b64decode` `diff` `yaml` `normalize` `int`(진법) `chr` `ord` `tokens`(토큰 수). 결과는 `.value`다.
2. 설치된 라이브러리의 함수 하나: `[self:script]{id:"python_libraries", args:{op:"call", target:"html:unescape", args:["&amp;"]}}`. 객체를 이어 쓰는 법은 [python_libraries.md](python_libraries.md).
3. 여러 줄 계산: 파일로 써서 부른다. 인자는 stdin의 JSON, 결과는 환경 변수 `INDIEBIZ_SCRIPT_RESULT`가 가리키는 파일에 JSON으로 쓴다.

```ibl
$f = [self:write]{path:"~turn/x.py", content:$코드}
return [self:script]{path:$f.path, args:{n:21}}
```

```python
import json, os, sys
args = json.load(sys.stdin)
open(os.environ["INDIEBIZ_SCRIPT_RESULT"], "w").write(json.dumps({"n": args["n"] * 2}))
```

되풀이해 쓸 것이면 [script.md](script.md)의 절차로 등록한다.

이 몸에 낱말이 없는 맥 명령도 3의 스크립트 안에서 `subprocess.run`으로 부른다. 마지막으로 연 날짜로 찾기(`mdfind`)와 DNS 조회(`socket.getaddrinfo`)가 그렇다.

## IBL로 안 되는 것

- **재귀**: 함수가 자기를 부를 수 없다. 깊은 자료는 `JSON훑기`나 `while`로 더미를 비우는 꼴로 푼다.
- **큰 자료의 긴 반복**: 한 프로그램의 걸음 예산은 100만이다(거절문이 비싼 줄을 말한다). 수만 행을 여러 번 돌거나 수 MB를 글자마다 보는 일은 3의 스크립트로 보낸다.
- **이 저장소 밖의 git**: `[self:body]`는 이 몸의 저장소만 본다. 프로젝트 안의 별도 저장소는 셸로 본다.
- **이진 파일을 바이트로 뜯기, DB에 쓰기, 최적화·수치 계산 라이브러리**: 스크립트로 한다.

안 된다고 나온 거절문은 대개 대신 쓸 꼴을 말한다. 그 꼴로 한 번 고쳐 보고, 그래도 없으면 스크립트로 넘어간다.
