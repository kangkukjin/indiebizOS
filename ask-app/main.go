// indiebiz-ask — AI 에이전트가 IndieBiz OS 에 일을 부탁하는 앱.
//
// 회원 대화창(/m/talk)을 사람이 쓰듯, 이 PC 에서 도는 AI 에이전트(Claude Code 등)가 같은 등록·서명·턴 경로로
// 중앙 PC 에 부탁하고 답과 결과 파일을 받는다. 실행 파일 하나이고, 명령줄과 MCP 서버(stdio) 두 얼굴이 있다.
package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"os"
	"strings"
	"time"
)

const defaultSaveDir = "indiebiz-files"

var errNotApproved = errors.New("이 설치가 아직 등록되지 않았습니다. 이 PC 에 IndieBiz 대화앱이 등록되어 있으면 `indiebiz-ask join <주소>`, 없으면 `indiebiz-ask enroll <주소>` 를 실행하세요")

const usage = `indiebiz-ask — AI 에이전트가 IndieBiz OS 에 일을 부탁하는 앱

  indiebiz-ask join <중앙 PC 주소>                   이 PC 에 등록된 IndieBiz 대화앱의 회원에 잇는다(주인을 다시 거치지 않는다)
  indiebiz-ask enroll <중앙 PC 주소> [--name 이름]   이 PC 에 등록된 앱이 없을 때 — 중앙 PC 의 주인이 허락한다
  indiebiz-ask link <잇기 번호>                      이 PC 의 다른 앱(나중에 연 대화앱)을 이 회원에 잇는다
  indiebiz-ask ask "부탁할 말" [--file 경로]...      부탁하고 답을 받는다(결과 파일은 --out 폴더로)
  indiebiz-ask result [요청 번호]                    '진행 중'으로 돌아온 부탁의 결과를 이어 받는다
  indiebiz-ask cancel [요청 번호]                    진행 중인 부탁을 멈춘다
  indiebiz-ask files                                 중앙의 내 폴더에 있는 파일 목록
  indiebiz-ask get <폴더 안 경로>                    그 파일을 이 PC 로 받는다
  indiebiz-ask status                                등록 상태
  indiebiz-ask mcp                                   MCP 서버로 돈다(stdio) — AI 에이전트의 도구

ask 의 선택: --continue(마지막 대화를 잇는다) --out 폴더 --wait 초(기본 100) --json
끝나지 않고 돌아오면 종료 코드 2, 실패는 1.
`

func main() {
	if len(os.Args) < 2 {
		fmt.Print(usage)
		return
	}
	command, arguments := os.Args[1], os.Args[2:]
	var err error
	switch command {
	case "enroll":
		err = commandEnroll("owner", arguments)
	case "join":
		err = commandEnroll("link", arguments)
	case "link":
		if len(arguments) != 1 {
			err = errors.New("사용법: indiebiz-ask link <잇기 번호 6자리>")
		} else {
			err = link(arguments[0], os.Stdout)
		}
	case "ask":
		err = commandAsk(arguments)
	case "result":
		err = commandResult(arguments)
	case "cancel":
		err = commandCancel(arguments)
	case "files":
		err = commandFiles()
	case "get":
		err = commandGet(arguments)
	case "status":
		err = commandStatus()
	case "mcp":
		serveMCP()
	case "version", "--version", "-v":
		fmt.Println(version)
	case "help", "--help", "-h":
		fmt.Print(usage)
	default:
		err = fmt.Errorf("모르는 명령입니다: %s\n\n%s", command, usage)
	}
	if err != nil {
		var pending stillRunning
		if errors.As(err, &pending) {
			os.Exit(2)
		}
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

type stillRunning struct{}

func (stillRunning) Error() string { return "진행 중" }

// parse 는 깃발과 위치 인자를 어느 순서로 섞어 써도 받는다(`ask "말" --file a.png`).
func parse(flags *flag.FlagSet, arguments []string) ([]string, error) {
	positional := []string{}
	for {
		if err := flags.Parse(arguments); err != nil {
			return nil, err
		}
		if flags.NArg() == 0 {
			return positional, nil
		}
		positional = append(positional, flags.Arg(0))
		arguments = flags.Args()[1:]
	}
}

type pathList []string

func (list *pathList) String() string     { return strings.Join(*list, ",") }
func (list *pathList) Set(v string) error { *list = append(*list, v); return nil }

func ready() (*Client, error) {
	identity, err := loadIdentity()
	if err != nil {
		return nil, err
	}
	if identity.Key == "" {
		return nil, errNotApproved
	}
	return newClient(identity), nil
}

func ask(client *Client, conversation, message string, files []string, saveDir string, wait time.Duration, progress func(string)) (*Outcome, error) {
	started := time.Now()
	state, err := client.submit(conversation, message, files, started.Add(wait), progress)
	if err != nil {
		return nil, err
	}
	if state.TurnID == "" {
		return nil, errors.New("요청이 접수되지 않았습니다. 잠시 뒤 다시 시도하세요")
	}
	// 접수를 기다리느라 쓴 시간은 뺀다 — 호출한 쪽이 준 기한 안에 돌아간다.
	left := wait - time.Since(started)
	if left < 2*time.Second {
		left = 2 * time.Second
	}
	return follow(client, state.TurnID, conversation, saveDir, left, progress)
}

func result(client *Client, turnID, saveDir string, wait time.Duration, progress func(string)) (*Outcome, error) {
	session := loadSession()
	if turnID == "" {
		turnID = session.TurnID
	}
	if turnID == "" {
		return nil, errors.New("맡긴 부탁이 없습니다")
	}
	if _, err := client.hello(); err != nil {
		return nil, err
	}
	return follow(client, turnID, "", saveDir, wait, progress)
}

func follow(client *Client, turnID, conversation, saveDir string, wait time.Duration, progress func(string)) (*Outcome, error) {
	state, err := client.wait(turnID, wait, progress)
	if err != nil {
		return nil, err
	}
	if state.TurnID == "" {
		state.TurnID = turnID
	}
	if state.Conversation == "" {
		state.Conversation = conversation
	}
	return client.outcome(state, saveDir), nil
}

func cancelTurn(client *Client, turnID string) (string, error) {
	if turnID == "" {
		turnID = loadSession().TurnID
	}
	if turnID == "" {
		return "", errors.New("맡긴 부탁이 없습니다")
	}
	cancelled, err := client.cancel(turnID)
	if err != nil {
		return "", err
	}
	if cancelled {
		return "중단을 요청했습니다 (요청 번호 " + turnID + ").", nil
	}
	return "멈출 진행 중인 부탁이 없습니다 (이미 끝났을 수 있습니다 — result 로 확인).", nil
}

func show(outcome *Outcome, asJSON bool) error {
	if asJSON {
		raw, _ := json.MarshalIndent(outcome, "", "  ")
		fmt.Println(string(raw))
	} else {
		fmt.Println(outcome.text())
	}
	switch outcome.State {
	case "running", "queued":
		return stillRunning{}
	case "completed", "waiting_input":
		return nil
	}
	os.Exit(1)
	return nil
}

func commandEnroll(kind string, arguments []string) error {
	command := map[string]string{"owner": "enroll", "link": "join"}[kind]
	flags := flag.NewFlagSet(command, flag.ContinueOnError)
	name := flags.String("name", "", "받아 주는 쪽이 알아볼 이름(40자까지)")
	force := flags.Bool("force", false, "새 서명 열쇠로 다시 요청한다")
	wait := flags.Int("wait", 600, "기다릴 초")
	positional, err := parse(flags, arguments)
	if err != nil {
		return err
	}
	if len(positional) != 1 {
		return errors.New("사용법: indiebiz-ask " + command + " <중앙 PC 주소> [--name 이름]")
	}
	return enroll(positional[0], *name, kind, *force, time.Duration(*wait)*time.Second, os.Stdout)
}

func commandAsk(arguments []string) error {
	flags := flag.NewFlagSet("ask", flag.ContinueOnError)
	var files pathList
	flags.Var(&files, "file", "함께 보낼 파일(여러 번 쓸 수 있다)")
	out := flags.String("out", defaultSaveDir, "결과 파일을 받을 폴더")
	wait := flags.Int("wait", 100, "끝나기를 기다릴 초")
	keep := flags.Bool("continue", false, "마지막 대화를 잇는다")
	asJSON := flags.Bool("json", false, "결과를 JSON 으로")
	positional, err := parse(flags, arguments)
	if err != nil {
		return err
	}
	message := strings.TrimSpace(strings.Join(positional, " "))
	if message == "" {
		return errors.New("사용법: indiebiz-ask ask \"부탁할 말\" [--file 경로]")
	}
	client, err := ready()
	if err != nil {
		return err
	}
	conversation := ""
	if *keep {
		conversation = loadSession().Conversation
	}
	if conversation == "" {
		conversation = "ask-" + newUUID()
	}
	outcome, err := ask(client, conversation, message, files, *out, time.Duration(*wait)*time.Second, toStderr(*asJSON))
	if err != nil {
		return err
	}
	return show(outcome, *asJSON)
}

func toStderr(quiet bool) func(string) {
	if quiet {
		return nil
	}
	return func(text string) { fmt.Fprintln(os.Stderr, text) }
}

func commandResult(arguments []string) error {
	flags := flag.NewFlagSet("result", flag.ContinueOnError)
	out := flags.String("out", defaultSaveDir, "결과 파일을 받을 폴더")
	wait := flags.Int("wait", 100, "끝나기를 기다릴 초")
	asJSON := flags.Bool("json", false, "결과를 JSON 으로")
	positional, err := parse(flags, arguments)
	if err != nil {
		return err
	}
	client, err := ready()
	if err != nil {
		return err
	}
	turnID := ""
	if len(positional) > 0 {
		turnID = positional[0]
	}
	outcome, err := result(client, turnID, *out, time.Duration(*wait)*time.Second, toStderr(*asJSON))
	if err != nil {
		return err
	}
	return show(outcome, *asJSON)
}

func commandCancel(arguments []string) error {
	client, err := ready()
	if err != nil {
		return err
	}
	turnID := ""
	if len(arguments) > 0 {
		turnID = arguments[0]
	}
	text, err := cancelTurn(client, turnID)
	if err == nil {
		fmt.Println(text)
	}
	return err
}

func commandFiles() error {
	client, err := ready()
	if err != nil {
		return err
	}
	var listing struct {
		Files []struct {
			Path  string `json:"path"`
			Bytes int64  `json:"bytes"`
		} `json:"files"`
		Count int `json:"count"`
	}
	if err := client.call("/m/talk/files", map[string]any{"key": client.identity.Key}, &listing); err != nil {
		return err
	}
	for _, file := range listing.Files {
		fmt.Printf("%10d  %s\n", file.Bytes, file.Path)
	}
	if listing.Count > len(listing.Files) {
		fmt.Printf("… 모두 %d개 가운데 최근 %d개\n", listing.Count, len(listing.Files))
	}
	return nil
}

func commandGet(arguments []string) error {
	flags := flag.NewFlagSet("get", flag.ContinueOnError)
	out := flags.String("out", defaultSaveDir, "받을 폴더")
	positional, err := parse(flags, arguments)
	if err != nil {
		return err
	}
	if len(positional) == 0 {
		return errors.New("사용법: indiebiz-ask get <폴더 안 경로>")
	}
	client, err := ready()
	if err != nil {
		return err
	}
	wanted := []HubFile{}
	for _, path := range positional {
		wanted = append(wanted, HubFile{Path: path})
	}
	failed := false
	for _, file := range client.fetch(wanted, *out) {
		if file.Local != "" {
			fmt.Println(file.Local)
		} else {
			fmt.Fprintf(os.Stderr, "%s: %s\n", file.Path, file.Error)
			failed = true
		}
	}
	if failed {
		os.Exit(1)
	}
	return nil
}

func commandStatus() error {
	identity, err := loadIdentity()
	if err != nil {
		return err
	}
	fmt.Printf("중앙 PC: %s\n신원 파일: %s\n", identity.Base, identityPath())
	if identity.Key == "" {
		fmt.Printf("등록: 허락 대기 중 (이름 '%s')\n", identity.Name)
		return nil
	}
	alias, err := newClient(identity).hello()
	if err != nil {
		fmt.Printf("등록: 확인 실패 — %v\n", err)
		return nil
	}
	fmt.Printf("등록: 살아 있음 (%s)\n", alias)
	return nil
}
