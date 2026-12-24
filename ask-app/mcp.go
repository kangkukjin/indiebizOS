// MCP 서버(stdio) — AI 에이전트가 도구로 부탁한다. 한 줄에 JSON-RPC 메시지 하나.
// 도구는 셋: 부탁(ask) · 이어 받기(result) · 중단(cancel). 한 프로세스의 부탁은 한 대화로 이어진다.
package main

import (
	"bufio"
	"encoding/json"
	"io"
	"os"
	"sync"
	"time"
)

type rpcMessage struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id,omitempty"`
	Method  string          `json:"method,omitempty"`
	Params  json.RawMessage `json:"params,omitempty"`
}

const serverInstructions = "IndieBiz OS(이 PC 주인이 속한 중앙 PC 의 AI 시스템)에 일을 부탁하는 도구다. " +
	"그쪽은 자기 도구(그림 생성·편집, 웹·논문·주식·날씨·장소 조회, 문서 읽기와 작성 등)로 처리해 답과 결과 파일을 돌려준다. " +
	"부탁은 그쪽 AI 가 읽는 글이므로, 원하는 결과물·형식·조건을 한 번에 다 적는다."

func toolList() []map[string]any {
	text := func(description string) map[string]any {
		return map[string]any{"type": "string", "description": description}
	}
	seconds := map[string]any{"type": "integer", "minimum": 0, "maximum": 900,
		"description": "끝나기를 기다릴 초(기본 240). 그 안에 안 끝나면 요청 번호와 함께 '진행 중'으로 돌아온다."}
	saveDir := text("결과 파일을 받을 이 PC 의 폴더(기본: 현재 작업 폴더 아래 indiebiz-files).")
	return []map[string]any{
		{"name": "ask", "description": "IndieBiz OS 에 일을 부탁하고 답을 받는다. 예: 그림 그리기·사진 고치기, 자료 조사, 시세·날씨·장소 조회, 문서 만들기. " +
			"그쪽이 만든 파일은 이 PC 로 내려받아 저장한 경로를 함께 알려 준다. 오래 걸리면 '진행 중'으로 돌아오고 result 로 이어 받는다. " +
			"그쪽이 되물으면 같은 대화에서 ask 로 답한다.",
			"inputSchema": map[string]any{"type": "object", "required": []string{"message"}, "properties": map[string]any{
				"message": text("부탁할 말. 그쪽 AI 가 읽는다 — 원하는 결과물과 조건을 구체적으로."),
				"files": map[string]any{"type": "array", "maxItems": 10, "items": map[string]any{"type": "string"},
					"description": "함께 보낼 이 PC 의 파일 경로들(고칠 사진, 읽을 문서 등. 파일당 20MB 까지)."},
				"new_conversation": map[string]any{"type": "boolean",
					"description": "true 면 앞의 부탁과 이어지지 않는 새 대화로 시작한다(기본: 이 세션의 대화를 잇는다)."},
				"save_dir": saveDir, "wait_seconds": seconds}}},
		{"name": "result", "description": "앞서 맡긴 부탁의 결과를 이어서 받는다('진행 중'으로 돌아온 뒤에 쓴다). 끝났으면 답과 받은 파일 경로를 준다.",
			"inputSchema": map[string]any{"type": "object", "properties": map[string]any{
				"turn_id": text("요청 번호(생략하면 마지막으로 맡긴 부탁)."), "save_dir": saveDir, "wait_seconds": seconds}}},
		{"name": "cancel", "description": "진행 중인 부탁을 멈춘다.",
			"inputSchema": map[string]any{"type": "object", "properties": map[string]any{
				"turn_id": text("요청 번호(생략하면 마지막으로 맡긴 부탁).")}}},
	}
}

type mcpServer struct {
	out          *bufio.Writer
	write        sync.Mutex
	conversation string
	state        sync.Mutex
}

func (s *mcpServer) send(value any) {
	raw, err := json.Marshal(value)
	if err != nil {
		return
	}
	s.write.Lock()
	defer s.write.Unlock()
	s.out.Write(raw)
	s.out.WriteByte('\n')
	s.out.Flush()
}

func (s *mcpServer) reply(id json.RawMessage, result any) {
	s.send(map[string]any{"jsonrpc": "2.0", "id": id, "result": result})
}

func (s *mcpServer) fail(id json.RawMessage, code int, message string) {
	s.send(map[string]any{"jsonrpc": "2.0", "id": id, "error": map[string]any{"code": code, "message": message}})
}

func runMCP(in io.Reader, out io.Writer) {
	server := &mcpServer{out: bufio.NewWriter(out)}
	reader := bufio.NewReaderSize(in, 1<<20)
	var calls sync.WaitGroup
	for {
		line, err := reader.ReadBytes('\n')
		if len(line) > 1 {
			message := rpcMessage{}
			if json.Unmarshal(line, &message) != nil {
				server.fail(nil, -32700, "JSON 을 읽지 못했습니다")
			} else if message.Method == "tools/call" {
				// 긴 부탁을 기다리는 동안에도 cancel 을 받을 수 있게 따로 돈다.
				calls.Add(1)
				go func() { defer calls.Done(); server.callTool(message) }()
			} else {
				server.handle(message)
			}
		}
		if err != nil {
			break
		}
	}
	calls.Wait()
}

func (s *mcpServer) handle(message rpcMessage) {
	if len(message.ID) == 0 {
		return // 알림(notifications/*)에는 답하지 않는다
	}
	switch message.Method {
	case "initialize":
		var params struct {
			ProtocolVersion string `json:"protocolVersion"`
		}
		_ = json.Unmarshal(message.Params, &params)
		if params.ProtocolVersion == "" {
			params.ProtocolVersion = "2025-06-18"
		}
		s.reply(message.ID, map[string]any{"protocolVersion": params.ProtocolVersion,
			"capabilities": map[string]any{"tools": map[string]any{}},
			"serverInfo":   map[string]any{"name": "indiebiz-ask", "version": version},
			"instructions": serverInstructions})
	case "ping":
		s.reply(message.ID, map[string]any{})
	case "tools/list":
		s.reply(message.ID, map[string]any{"tools": toolList()})
	default:
		s.fail(message.ID, -32601, "지원하지 않는 요청입니다: "+message.Method)
	}
}

func (s *mcpServer) callTool(message rpcMessage) {
	var params struct {
		Name      string `json:"name"`
		Arguments struct {
			Message         string   `json:"message"`
			Files           []string `json:"files"`
			NewConversation bool     `json:"new_conversation"`
			SaveDir         string   `json:"save_dir"`
			WaitSeconds     *int     `json:"wait_seconds"`
			TurnID          string   `json:"turn_id"`
		} `json:"arguments"`
		Meta struct {
			ProgressToken json.RawMessage `json:"progressToken"`
		} `json:"_meta"`
	}
	if err := json.Unmarshal(message.Params, &params); err != nil {
		s.fail(message.ID, -32602, "도구 인자를 읽지 못했습니다")
		return
	}
	finish := func(text string, failed bool) {
		s.reply(message.ID, map[string]any{"content": []map[string]any{{"type": "text", "text": text}}, "isError": failed})
	}
	arguments := params.Arguments
	wait := 240 * time.Second
	if arguments.WaitSeconds != nil {
		wait = time.Duration(max(0, min(900, *arguments.WaitSeconds))) * time.Second
	}
	saveDir := arguments.SaveDir
	if saveDir == "" {
		saveDir = defaultSaveDir
	}
	step := 0
	progress := func(text string) {
		if len(params.Meta.ProgressToken) == 0 {
			return
		}
		step++
		s.send(map[string]any{"jsonrpc": "2.0", "method": "notifications/progress",
			"params": map[string]any{"progressToken": params.Meta.ProgressToken, "progress": step, "message": text}})
	}
	identity, err := loadIdentity()
	if err == nil && identity.Key == "" {
		err = errNotApproved
	}
	if err != nil {
		finish(err.Error(), true)
		return
	}
	client := newClient(identity)
	var outcome *Outcome
	switch params.Name {
	case "ask":
		if arguments.Message == "" {
			finish("message 가 비었습니다", true)
			return
		}
		s.state.Lock()
		if arguments.NewConversation || s.conversation == "" {
			s.conversation = "ask-" + newUUID()
		}
		conversation := s.conversation
		s.state.Unlock()
		outcome, err = ask(client, conversation, arguments.Message, arguments.Files, saveDir, wait, progress)
	case "result":
		outcome, err = result(client, arguments.TurnID, saveDir, wait, progress)
	case "cancel":
		var text string
		if text, err = cancelTurn(client, arguments.TurnID); err == nil {
			finish(text, false)
			return
		}
	default:
		s.fail(message.ID, -32602, "모르는 도구입니다: "+params.Name)
		return
	}
	if err != nil {
		finish(err.Error(), true)
		return
	}
	finish(outcome.text(), outcome.State == "failed" || outcome.State == "interrupted")
}

func serveMCP() { runMCP(os.Stdin, os.Stdout) }
