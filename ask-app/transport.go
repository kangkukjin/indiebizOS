// 서명한 요청 — 회원 대화창의 브라우저와 같은 계약(member_device_auth.MemberRoute):
// "POST\n경로\n본문 SHA-256\n시각\n일회값" 을 기기 열쇠로 서명해 머리에 싣는다.
package main

import (
	"bytes"
	"crypto/ecdsa"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"runtime"
	"strconv"
	"strings"
	"time"
)

const version = "0.1.0"

type Client struct {
	identity *Identity
	http     *http.Client
	skew     int64 // 중앙 PC 시계와의 차이(초) — 서명 시각은 90초 안이어야 한다
}

// HubError 는 중앙 PC 가 거절한 까닭을 그대로 나른다.
type HubError struct {
	Status int
	Detail string
}

func (e *HubError) Error() string { return e.Detail }

func newClient(identity *Identity) *Client {
	return &Client{identity: identity, http: &http.Client{Timeout: 150 * time.Second}}
}

func userAgent() string {
	system := map[string]string{"darwin": "Macintosh", "windows": "Windows", "linux": "Linux"}[runtime.GOOS]
	if system == "" {
		system = runtime.GOOS
	}
	return "IndieBizAsk/" + version + " (" + system + "; " + runtime.GOARCH + ")"
}

func signMessage(private *ecdsa.PrivateKey, path string, body []byte, stamp, nonce string) (string, error) {
	digest := sha256.Sum256(body)
	message := strings.Join([]string{"POST", path, hex.EncodeToString(digest[:]), stamp, nonce}, "\n")
	hashed := sha256.Sum256([]byte(message))
	r, s, err := ecdsa.Sign(rand.Reader, private, hashed[:])
	if err != nil {
		return "", err
	}
	signature := make([]byte, 64)
	r.FillBytes(signature[:32])
	s.FillBytes(signature[32:])
	return base64.StdEncoding.EncodeToString(signature), nil
}

func (c *Client) send(path string, body any) (*http.Response, error) {
	raw, err := json.Marshal(body)
	if err != nil {
		return nil, err
	}
	stamp := strconv.FormatInt(time.Now().Unix()+c.skew, 10)
	nonce := randomHex(16)
	signature, err := signMessage(c.identity.private, path, raw, stamp, nonce)
	if err != nil {
		return nil, err
	}
	request, err := http.NewRequest("POST", strings.TrimRight(c.identity.Base, "/")+path, bytes.NewReader(raw))
	if err != nil {
		return nil, err
	}
	request.Header.Set("content-type", "application/json")
	request.Header.Set("user-agent", userAgent())
	request.Header.Set("x-member-time", stamp)
	request.Header.Set("x-member-nonce", nonce)
	request.Header.Set("x-member-signature", signature)
	response, err := c.http.Do(request)
	if err != nil {
		return nil, fmt.Errorf("중앙 PC(%s)에 연결하지 못했습니다: %w", c.identity.Base, err)
	}
	return response, nil
}

// post 는 서명해 보내고 응답 본문을 돌려준다. 시계가 어긋나 거절되면 중앙 PC 의 시각에 맞춰 한 번 다시 보낸다.
func (c *Client) post(path string, body any) (int, []byte, error) {
	for attempt := 0; ; attempt++ {
		response, err := c.send(path, body)
		if err != nil {
			return 0, nil, err
		}
		data, err := io.ReadAll(io.LimitReader(response.Body, 64<<20))
		response.Body.Close()
		if err != nil {
			return 0, nil, err
		}
		if response.StatusCode == 401 && attempt == 0 {
			if server, err := http.ParseTime(response.Header.Get("Date")); err == nil {
				if drift := server.Unix() - time.Now().Unix(); drift > 30 || drift < -30 {
					c.skew = drift
					continue
				}
			}
		}
		return response.StatusCode, data, nil
	}
}

// call 은 JSON 응답을 받는 요청이다. 2xx 가 아니면 중앙 PC 가 준 까닭을 오류로 돌려준다.
func (c *Client) call(path string, body any, into any) error {
	status, data, err := c.post(path, body)
	if err != nil {
		return err
	}
	if status == 204 {
		return nil
	}
	if status < 200 || status > 299 {
		return hubError(status, data)
	}
	if into == nil || len(data) == 0 {
		return nil
	}
	if err := json.Unmarshal(data, into); err != nil {
		return errors.New("중앙 PC 의 응답을 읽지 못했습니다")
	}
	return nil
}

// transient 는 중앙 PC 가 다시 뜨는 동안 나는 실패다(연결 거절·5xx) — 기다렸다가 다시 보내면 된다.
func transient(err error) bool {
	var refused *HubError
	if errors.As(err, &refused) {
		return refused.Status >= 500
	}
	return err != nil
}

// patient 는 그런 실패 동안 until 까지 3초마다 다시 보낸다. 요청은 보낼 때마다 새로 서명되고,
// 접수·올리기는 요청 번호가 같으면 중앙이 같은 영수증을 돌려주므로 다시 보내도 겹치지 않는다.
func (c *Client) patient(path string, body any, into any, until time.Time) error {
	for {
		err := c.call(path, body, into)
		if err == nil || !transient(err) || !time.Now().Before(until) {
			return err
		}
		time.Sleep(3 * time.Second)
	}
}

func hubError(status int, data []byte) error {
	var envelope struct {
		Detail any `json:"detail"`
	}
	detail := ""
	if json.Unmarshal(data, &envelope) == nil {
		if text, ok := envelope.Detail.(string); ok {
			detail = text
		}
	}
	if detail == "" {
		detail = fmt.Sprintf("요청을 처리하지 못했습니다 (HTTP %d)", status)
		if status == 401 || status == 403 {
			detail += " — 주소가 회원 접속 주소가 맞는지, 등록이 살아 있는지 확인하세요"
		}
	}
	return &HubError{Status: status, Detail: detail}
}
