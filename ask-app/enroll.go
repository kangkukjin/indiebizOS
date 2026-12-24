// 등록 — 비밀번호도 키 입력도 없다. 이 설치가 만든 서명 열쇠의 공개키로 요청하고, 받아 주는 쪽이 번호를 견줘
// 허락하면 회원 열쇠를 받는다(회원 대화창의 기기 등록과 같은 절차). 받아 주는 쪽은 둘이다.
//
//	join   이 PC 에 이미 등록된 IndieBiz 대화앱 — 그 앱의 회원에 이어진다(회원은 PC 하나에 하나, 주인을 다시 거치지 않는다)
//	enroll 중앙 PC 의 주인 — 이 PC 에 등록된 앱이 아직 없을 때. 새 회원이 된다
//
// 먼저 등록된 쪽은 link 로 같은 PC 의 나중 앱을 받아 준다.
package main

import (
	"errors"
	"fmt"
	"io"
	"net/url"
	"os"
	"strings"
	"time"
)

type enrollReply struct {
	RequestID string `json:"request_id"`
	State     string `json:"state"`
	Code      string `json:"code"`
	Key       string `json:"key"`
	DeviceID  string `json:"device_id"`
	Alias     string `json:"alias"`
}

func normalizeBase(raw string) (string, error) {
	raw = strings.TrimRight(strings.TrimSpace(raw), "/")
	for _, tail := range []string{"/m/talk", "/m/ask"} {
		raw = strings.TrimSuffix(raw, tail)
	}
	parsed, err := url.Parse(raw)
	if err != nil || (parsed.Scheme != "http" && parsed.Scheme != "https") || parsed.Host == "" {
		return "", errors.New("중앙 PC 주소는 https://… 꼴로 줍니다 (회원 대화창 주소에서 /m/talk 를 뺀 것)")
	}
	return parsed.Scheme + "://" + parsed.Host, nil
}

func defaultName() string {
	host, _ := os.Hostname()
	host = strings.TrimSuffix(host, ".local")
	name := strings.TrimSpace(host + " AI 에이전트")
	if runes := []rune(name); len(runes) > 40 {
		name = string(runes[len(runes)-40:])
	}
	return name
}

// enroll 은 등록을 요청하고 허락을 기다린다. 이미 요청해 둔 것이 있으면 그 요청을 이어 본다.
// kind 는 받아 줄 쪽 — "owner"(중앙 PC 의 주인) 또는 "link"(이 PC 에 먼저 등록된 대화앱).
func enroll(base, name, kind string, force bool, wait time.Duration, out io.Writer) error {
	command := map[string]string{"owner": "enroll", "link": "join"}[kind]
	base, err := normalizeBase(base)
	if err != nil {
		return err
	}
	identity, _ := loadIdentity()
	if identity != nil && identity.Base == base && !force {
		if identity.Key != "" {
			if alias, err := newClient(identity).hello(); err == nil {
				fmt.Fprintf(out, "이미 등록되어 있습니다 (%s).\n", alias)
				return nil
			}
		}
		if name != "" {
			identity.Name = name
		}
	} else {
		if name == "" {
			name = defaultName()
		}
		if identity, err = newIdentity(base, name); err != nil {
			return err
		}
	}
	identity.Key = ""
	if err := identity.save(); err != nil {
		return fmt.Errorf("신원 파일을 쓰지 못했습니다(%s): %w", identityPath(), err)
	}
	client := newClient(identity)
	request := func() (*enrollReply, error) {
		reply := &enrollReply{}
		err := client.patient("/m/talk/enroll", map[string]any{"request_id": identity.RequestID,
			"public_key": identity.PublicKey, "name": identity.Name, "kind": kind}, reply, time.Now().Add(time.Minute))
		if err == nil && reply.RequestID != "" && reply.RequestID != identity.RequestID {
			identity.RequestID = reply.RequestID // 같은 열쇠의 앞선 요청으로 돌아갔다
			err = identity.save()
		}
		return reply, err
	}
	reply, err := request()
	if err != nil {
		return err
	}
	announced := false
	deadline := time.Now().Add(wait)
	patience := deadline.Add(time.Minute) // 허락을 기다리는 동안 중앙 PC 가 다시 떠도 끊기지 않는다
	for {
		switch reply.State {
		case "approved":
			status := &enrollReply{}
			if err := client.patient("/m/talk/enroll/status", map[string]any{"request_id": identity.RequestID,
				"public_key": identity.PublicKey}, status, patience); err != nil {
				return err
			}
			if status.State != "approved" || status.Key == "" {
				reply = status
				continue
			}
			identity.Key, identity.DeviceID, identity.Alias = status.Key, status.DeviceID, status.Alias
			if err := identity.save(); err != nil {
				return err
			}
			if _, err := client.hello(); err != nil {
				return err
			}
			if kind == "link" {
				fmt.Fprintf(out, "이 PC 의 회원 '%s' 에 이어졌습니다 — 대화앱과 같은 폴더·기억을 씁니다.\n", identity.Alias)
			} else {
				fmt.Fprintf(out, "등록되었습니다 (%s).\n", identity.Alias)
			}
			printNext(out)
			return nil
		case "rejected":
			return errors.New("중앙 PC 의 주인이 이 등록 요청을 거절했습니다. 다시 요청하려면 `" + command + " --force`")
		case "revoked":
			return errors.New("이 등록은 해제되었습니다. 다시 요청하려면 `" + command + " --force`")
		case "unknown":
			// 요청이 기한(주인 허락 하루, 잇기 15분)을 넘겨 사라졌다 — 같은 열쇠로 새 요청을 낸다.
			identity.RequestID = newUUID()
			if err := identity.save(); err != nil {
				return err
			}
			if reply, err = request(); err != nil {
				return err
			}
			announced = false
			continue
		}
		if !announced && kind == "link" {
			fmt.Fprintf(out, "잇기 번호 %s\n", reply.Code)
			fmt.Fprintln(out, "이 PC 의 IndieBiz 대화앱에서 '앱 잇기'를 눌러 이 번호를 넣어 주세요 (15분 안에).")
			fmt.Fprintln(out, "이 PC 에 대화앱이 등록되어 있지 않으면 `indiebiz-ask enroll "+base+"` 로 중앙 PC 주인의 허락을 받습니다.")
			announced = true
		}
		if !announced {
			fmt.Fprintf(out, "등록을 요청했습니다 — 이름 '%s', 확인 번호 %s\n", identity.Name, reply.Code)
			fmt.Fprintln(out, "중앙 PC 의 '회원 PC 관리 → 기기 등록 요청'(또는 원격 조종실의 '회원앱 허가 신청')에서 같은 번호를 보고 허락해 주세요.")
			announced = true
		}
		if !time.Now().Before(deadline) {
			fmt.Fprintln(out, "아직 기다리는 중입니다. `indiebiz-ask "+command+" "+base+"` 를 다시 실행하면 이어집니다.")
			return nil
		}
		time.Sleep(3 * time.Second)
		status := &enrollReply{}
		if err := client.patient("/m/talk/enroll/status", map[string]any{"request_id": identity.RequestID,
			"public_key": identity.PublicKey}, status, patience); err != nil {
			return err
		}
		status.Code = reply.Code
		reply = status
	}
}

// link 는 이 PC 의 다른 앱(나중에 깐 대화앱)이 보여 준 잇기 번호를 받아, 그 앱을 이 설치의 회원에 잇는다.
func link(code string, out io.Writer) error {
	identity, err := loadIdentity()
	if err != nil || identity.Key == "" {
		return errors.New("이 설치가 아직 등록되지 않았습니다 — 등록된 쪽만 다른 앱을 이을 수 있습니다")
	}
	var reply struct {
		Name   string `json:"name"`
		Device string `json:"device"`
	}
	client := newClient(identity)
	if _, err := client.hello(); err != nil {
		return err
	}
	if err := client.call("/m/talk/link", map[string]any{"key": identity.Key, "code": code, "confirm": true}, &reply); err != nil {
		return err
	}
	what := reply.Name
	if reply.Device != "" {
		what += " (" + reply.Device + ")"
	}
	fmt.Fprintf(out, "이었습니다 — %s 이(가) 이 PC 의 회원 '%s' 로 열립니다.\n", what, identity.Alias)
	return nil
}

func printNext(out io.Writer) {
	self, err := os.Executable()
	if err != nil {
		self = "indiebiz-ask"
	}
	fmt.Fprintln(out, "")
	fmt.Fprintln(out, "AI 에이전트에 붙이는 법:")
	fmt.Fprintf(out, "  Claude Code   claude mcp add --scope user indiebiz -- \"%s\" mcp\n", self)
	fmt.Fprintf(out, "  그 밖의 MCP 클라이언트   명령 \"%s\", 인자 [\"mcp\"] (stdio)\n", self)
	fmt.Fprintf(out, "  셸만 쓰는 에이전트   \"%s\" ask \"부탁할 말\"\n", self)
}
