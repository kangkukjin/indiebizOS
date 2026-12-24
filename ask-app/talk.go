// 부탁을 맡기고 결과를 받는다 — 회원 대화창이 쓰는 경로(/m/talk/*) 그대로.
package main

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"
)

type Question struct {
	Question string `json:"question"`
	Options  []struct {
		Label string `json:"label"`
	} `json:"options,omitempty"`
}

type HubFile struct {
	Path   string `json:"path"`
	SHA256 string `json:"sha256,omitempty"`
	Local  string `json:"local,omitempty"` // 이 PC 에 받아 둔 자리
	Error  string `json:"error,omitempty"`
}

// TurnState 는 /m/talk/state 의 응답에서 이 앱이 읽는 칸이다.
type TurnState struct {
	Conversation    string     `json:"conversation"`
	TurnID          string     `json:"turn_id"`
	State           string     `json:"state"`
	Detail          string     `json:"detail"`
	Response        string     `json:"response"`
	Interim         []string   `json:"interim"`
	Questions       []Question `json:"questions"`
	Files           []HubFile  `json:"files"`
	LocationRequest string     `json:"location_request"`
	Media           *struct {
		ID string `json:"id"`
	} `json:"media"`
	ProgramQuestion any `json:"program_question"`
}

func (s *TurnState) running() bool { return s.State == "running" || s.State == "queued" }

func (c *Client) hello() (string, error) {
	var reply struct {
		Alias  string `json:"alias"`
		Notice string `json:"notice"`
		Now    int64  `json:"now"`
	}
	if err := c.patient("/m/talk/hello", map[string]any{"key": c.identity.Key}, &reply, time.Now().Add(time.Minute)); err != nil {
		return "", err
	}
	if reply.Now > 0 {
		c.skew = reply.Now - time.Now().Unix()
	}
	return reply.Alias, nil
}

type attachment struct {
	name string
	data []byte
}

var photoTypes = map[string]string{".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}

func readAttachments(paths []string) ([]attachment, error) {
	if len(paths) > 10 {
		return nil, errors.New("파일은 한 번에 10개까지 붙일 수 있습니다")
	}
	items := []attachment{}
	for _, path := range paths {
		data, err := os.ReadFile(path)
		if err != nil {
			return nil, fmt.Errorf("붙일 파일을 읽지 못했습니다: %s", path)
		}
		if len(data) > 20<<20 {
			return nil, fmt.Errorf("파일이 20MB 를 넘습니다: %s", path)
		}
		items = append(items, attachment{name: filepath.Base(path), data: data})
	}
	return items, nil
}

// submit 은 부탁 하나를 턴으로 접수시킨다. 그림(4장·장당 5MB 까지)은 중앙의 실행자가 직접 보도록 사진으로,
// 나머지는 회원 폴더에 올린 경로로 붙인다. 이 PC 의 회원은 하나이고 한 번에 한 가지 일을 한다 — 같은 PC 의
// 대화앱이 맡긴 일이 돌고 있으면 busyUntil 까지 끝나기를 기다렸다가 접수시킨다.
func (c *Client) submit(conversation, message string, files []string, busyUntil time.Time, progress func(string)) (*TurnState, error) {
	attachments, err := readAttachments(files)
	if err != nil {
		return nil, err
	}
	if _, err := c.hello(); err != nil {
		return nil, err
	}
	requestID := "ask-" + randomHex(16)
	photos, uploaded := []map[string]string{}, []string{}
	for index, item := range attachments {
		kind := photoTypes[strings.ToLower(filepath.Ext(item.name))]
		if kind != "" && len(photos) < 4 && len(item.data) <= 5<<20 {
			photos = append(photos, map[string]string{"base64": base64.StdEncoding.EncodeToString(item.data), "media_type": kind})
			continue
		}
		var saved struct {
			Path string `json:"path"`
		}
		err := c.patient("/m/talk/upload", map[string]any{"key": c.identity.Key, "request_id": fmt.Sprintf("%s-%d", requestID, index),
			"name": item.name, "data": base64.StdEncoding.EncodeToString(item.data)}, &saved, time.Now().Add(time.Minute))
		if err != nil {
			return nil, fmt.Errorf("파일을 올리지 못했습니다(%s): %w", item.name, err)
		}
		uploaded = append(uploaded, saved.Path)
	}
	body := map[string]any{"key": c.identity.Key, "conversation": conversation, "message": message, "request_id": requestID}
	if len(photos) > 0 {
		body["images"] = photos
	}
	if len(uploaded) > 0 {
		body["attachments"] = uploaded
	}
	state := &TurnState{}
	told := false
	for {
		err := c.patient("/m/talk/messages", body, state, time.Now().Add(time.Minute))
		if err == nil {
			break
		}
		var refused *HubError
		if !errors.As(err, &refused) || refused.Status != 409 || !strings.Contains(refused.Detail, "진행 중") {
			return nil, err
		}
		if c.mine() {
			return nil, errors.New(refused.Detail + " 이 에이전트가 먼저 맡긴 일이 끝나지 않았습니다 — result 로 그 결과를 받거나 cancel 로 멈춘 뒤 다시 부탁하세요")
		}
		if !time.Now().Before(busyUntil) {
			return nil, errors.New("이 PC 의 대화앱에서 맡긴 일이 아직 진행 중이라 접수되지 않았습니다(한 PC 는 한 번에 한 가지 일). 그 일이 끝난 뒤 다시 부탁하세요")
		}
		if !told && progress != nil {
			progress("이 PC 의 대화앱에서 맡긴 일이 끝나기를 기다립니다")
			told = true
		}
		time.Sleep(3 * time.Second)
	}
	state.Conversation = conversation
	saveSession(Session{Conversation: conversation, TurnID: state.TurnID})
	return state, nil
}

// wait 는 턴이 끝나거나 기다릴 시간이 다할 때까지 상태를 열어 둔다(중앙이 변화가 있을 때 바로 답한다).
// 이 앱에 없는 것(재생기·위치)을 턴이 청하면 없다고 바로 알려 턴이 기다리지 않게 한다.
// mine 은 이 설치가 마지막으로 맡긴 일이 아직 도는 중인가를 본다.
func (c *Client) mine() bool {
	last := loadSession()
	if last.TurnID == "" {
		return false
	}
	state := &TurnState{}
	if err := c.call("/m/talk/state", map[string]any{"key": c.identity.Key, "turn_id": last.TurnID}, state); err != nil {
		return false
	}
	return state.State == "running" || state.State == "queued"
}

func (c *Client) wait(turnID string, budget time.Duration, progress func(string)) (*TurnState, error) {
	deadline := time.Now().Add(budget)
	seen, last, failures, asked := 0, "", 0, 0
	for {
		state := &TurnState{}
		// 중앙은 열어 둔 요청을 15초까지 붙든다 — 남은 시간이 그보다 짧으면 붙들지 않게 묻고 1초씩 쉰다.
		// 첫 물음은 붙들지 않는다 — 이미 시작된 일을 바로 알아야 진행을 전할 수 있다.
		held := asked > 0 && time.Until(deadline) > 16*time.Second
		asked++
		err := c.call("/m/talk/state", map[string]any{"key": c.identity.Key, "turn_id": turnID, "wait": held, "interim_count": seen}, state)
		if err != nil {
			if !transient(err) {
				return nil, err
			}
			// 중앙 PC 가 잠깐 다시 뜨는 동안에는 기다렸다가 다시 묻는다.
			failures++
			if failures > 20 || time.Now().After(deadline) {
				return nil, err
			}
			time.Sleep(3 * time.Second)
			continue
		}
		failures = 0
		if state.TurnID == "" && state.State == "" {
			// 본문 없는 응답(연결이 바뀜) — 다시 묻는다.
			if time.Now().After(deadline) {
				return &TurnState{TurnID: turnID, State: "running"}, nil
			}
			continue
		}
		if state.State == "idle" {
			return nil, errors.New("그 번호의 요청을 찾지 못했습니다")
		}
		if !state.running() {
			return state, nil
		}
		if state.Media != nil && state.Media.ID != "" {
			_ = c.call("/m/talk/media-result", map[string]any{"key": c.identity.Key, "id": state.Media.ID, "success": false,
				"error": "요청한 쪽은 AI 에이전트의 청탁 앱이라 재생기가 없습니다"}, nil)
		}
		if state.LocationRequest != "" {
			_ = c.call("/m/talk/location-result", map[string]any{"key": c.identity.Key, "turn_id": turnID,
				"id": state.LocationRequest, "error": "unsupported"}, nil)
		}
		if progress != nil {
			for _, text := range state.Interim[min(seen, len(state.Interim)):] {
				progress(text)
			}
			if state.Detail != "" && state.Detail != last {
				progress("진행: " + state.Detail)
			}
		}
		seen, last = len(state.Interim), state.Detail
		if time.Now().After(deadline) {
			return state, nil
		}
		if !held && asked > 1 {
			time.Sleep(min(time.Second, max(0, time.Until(deadline))))
		}
	}
}

// fetch 는 턴이 회원 폴더에 놓은 파일을 이 PC 의 폴더로 받는다. 폴더 안 상대 경로를 그대로 살린다.
func (c *Client) fetch(files []HubFile, saveDir string) []HubFile {
	received := []HubFile{}
	for _, file := range files {
		clean := filepath.Clean(filepath.FromSlash(file.Path))
		if file.Path == "" || filepath.IsAbs(clean) || clean == ".." || strings.HasPrefix(clean, ".."+string(filepath.Separator)) {
			file.Error = "받을 수 없는 경로입니다"
			received = append(received, file)
			continue
		}
		status, data, err := c.post("/m/talk/file", map[string]any{"key": c.identity.Key, "path": file.Path})
		for retry := 0; retry < 5 && (err != nil || status >= 500); retry++ {
			time.Sleep(3 * time.Second)
			status, data, err = c.post("/m/talk/file", map[string]any{"key": c.identity.Key, "path": file.Path})
		}
		switch {
		case err != nil:
			file.Error = err.Error()
		case status != 200:
			file.Error = hubError(status, data).Error()
		default:
			digest := sha256.Sum256(data)
			if file.SHA256 != "" && hex.EncodeToString(digest[:]) != file.SHA256 {
				// 턴이 끝난 뒤 같은 경로가 다시 쓰였다 — 받은 것은 지금의 판본이다.
				file.SHA256 = hex.EncodeToString(digest[:])
			}
			target, err := filepath.Abs(filepath.Join(saveDir, clean))
			if err == nil {
				err = os.MkdirAll(filepath.Dir(target), 0o755)
			}
			if err == nil {
				err = os.WriteFile(target, data, 0o644)
			}
			if err != nil {
				file.Error = "이 PC 에 저장하지 못했습니다: " + err.Error()
			} else {
				file.Local = target
			}
		}
		received = append(received, file)
	}
	return received
}

func (c *Client) cancel(turnID string) (bool, error) {
	var reply struct {
		Cancelled bool `json:"cancelled"`
	}
	err := c.call("/m/talk/cancel", map[string]any{"key": c.identity.Key, "turn_id": turnID}, &reply)
	return reply.Cancelled, err
}

// Outcome 은 부른 쪽(사람·AI 에이전트)에게 돌려주는 결과 한 벌이다.
type Outcome struct {
	State        string     `json:"state"`
	TurnID       string     `json:"turn_id"`
	Conversation string     `json:"conversation,omitempty"`
	Response     string     `json:"response,omitempty"`
	Progress     string     `json:"progress,omitempty"`
	Questions    []Question `json:"questions,omitempty"`
	Files        []HubFile  `json:"files,omitempty"`
}

func (c *Client) outcome(state *TurnState, saveDir string) *Outcome {
	result := &Outcome{State: state.State, TurnID: state.TurnID, Conversation: state.Conversation,
		Response: state.Response, Questions: state.Questions}
	if state.running() {
		result.Response, result.Progress = "", state.Detail
		return result
	}
	if len(state.Files) > 0 {
		result.Files = c.fetch(state.Files, saveDir)
	}
	return result
}

// text 는 결과를 글로 옮긴다 — 명령줄 출력과 MCP 도구 결과가 같은 글을 쓴다.
func (o *Outcome) text() string {
	lines := []string{}
	switch o.State {
	case "running", "queued":
		lines = append(lines, "아직 진행 중입니다 (요청 번호 "+o.TurnID+").")
		if o.Progress != "" {
			lines = append(lines, "지금 하는 일: "+o.Progress)
		}
		lines = append(lines, "결과는 result 로 이어서 받습니다. 같은 부탁을 다시 보내지 마세요.")
	case "completed":
		lines = append(lines, o.Response)
	case "waiting_input":
		lines = append(lines, "IndieBiz OS 가 되묻습니다:", o.Response)
		for _, question := range o.Questions {
			labels := []string{}
			for _, option := range question.Options {
				labels = append(labels, option.Label)
			}
			if len(labels) > 0 {
				lines = append(lines, "  고를 수 있는 답: "+strings.Join(labels, " / "))
			}
		}
		lines = append(lines, "같은 대화에서 ask 로 답을 보내면 이어집니다.")
	case "cancelled":
		lines = append(lines, "중단된 요청입니다. "+o.Response)
	case "interrupted":
		lines = append(lines, o.Response)
	default:
		lines = append(lines, "요청이 실패했습니다: "+o.Response)
	}
	saved, missed := []string{}, []string{}
	for _, file := range o.Files {
		if file.Local != "" {
			saved = append(saved, "- "+file.Local)
		} else {
			missed = append(missed, "- "+file.Path+" ("+file.Error+")")
		}
	}
	if len(saved) > 0 {
		lines = append(lines, "", "이 PC 에 받은 파일:")
		lines = append(lines, saved...)
	}
	if len(missed) > 0 {
		lines = append(lines, "", "받지 못한 파일(중앙의 회원 폴더에는 있습니다):")
		lines = append(lines, missed...)
	}
	return strings.Join(lines, "\n")
}
