// 이 설치의 신원 — 기기 안에서 만든 P-256 서명 열쇠와, 주인의 허락 뒤 받은 회원 열쇠.
// 회원 대화창(/m/talk)의 브라우저가 IndexedDB 에 두는 것과 같은 것을 파일 하나에 둔다.
package main

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
)

type Identity struct {
	Base       string `json:"base"`        // 중앙 PC 주소 (예: https://mac.example.ts.net)
	Name       string `json:"name"`        // 등록 요청에 적은 이름
	PrivateKey string `json:"private_key"` // PKCS#8 DER, base64 — 이 파일 밖으로 나가지 않는다
	PublicKey  string `json:"public_key"`  // 압축하지 않은 점(65바이트), base64
	RequestID  string `json:"request_id"`  // 등록 요청 번호
	Key        string `json:"key"`         // 허락 뒤 받은 회원 열쇠
	DeviceID   string `json:"device_id"`
	Alias      string `json:"alias"`

	private *ecdsa.PrivateKey
}

// Session 은 마지막으로 맡긴 일 — `result` 를 번호 없이 부를 때와 대화를 이어 갈 때 쓴다.
type Session struct {
	Conversation string `json:"conversation"`
	TurnID       string `json:"turn_id"`
}

func homeDir() string {
	if custom := os.Getenv("INDIEBIZ_ASK_HOME"); custom != "" {
		return custom
	}
	base, err := os.UserConfigDir()
	if err != nil {
		base, _ = os.UserHomeDir()
	}
	return filepath.Join(base, "indiebiz-ask")
}

func identityPath() string { return filepath.Join(homeDir(), "identity.json") }
func sessionPath() string  { return filepath.Join(homeDir(), "session.json") }

func newIdentity(base, name string) (*Identity, error) {
	private, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return nil, err
	}
	der, err := x509.MarshalPKCS8PrivateKey(private)
	if err != nil {
		return nil, err
	}
	point := make([]byte, 65)
	point[0] = 4
	private.PublicKey.X.FillBytes(point[1:33])
	private.PublicKey.Y.FillBytes(point[33:])
	return &Identity{Base: base, Name: name, PrivateKey: base64.StdEncoding.EncodeToString(der),
		PublicKey: base64.StdEncoding.EncodeToString(point), RequestID: newUUID(), private: private}, nil
}

func loadIdentity() (*Identity, error) {
	raw, err := os.ReadFile(identityPath())
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return nil, errors.New("아직 등록하지 않았습니다. 이 PC 에 IndieBiz 대화앱이 등록되어 있으면 `indiebiz-ask join <중앙 PC 주소>`, 없으면 `indiebiz-ask enroll <중앙 PC 주소>` 를 실행하세요")
		}
		return nil, err
	}
	identity := &Identity{}
	if err := json.Unmarshal(raw, identity); err != nil {
		return nil, fmt.Errorf("신원 파일을 읽지 못했습니다(%s): %w", identityPath(), err)
	}
	der, err := base64.StdEncoding.DecodeString(identity.PrivateKey)
	if err != nil {
		return nil, errors.New("신원 파일의 서명 열쇠가 올바르지 않습니다")
	}
	parsed, err := x509.ParsePKCS8PrivateKey(der)
	if err != nil {
		return nil, errors.New("신원 파일의 서명 열쇠가 올바르지 않습니다")
	}
	private, ok := parsed.(*ecdsa.PrivateKey)
	if !ok {
		return nil, errors.New("신원 파일의 서명 열쇠가 올바르지 않습니다")
	}
	identity.private = private
	return identity, nil
}

func (identity *Identity) save() error {
	return writePrivate(identityPath(), identity)
}

func loadSession() Session {
	session := Session{}
	if raw, err := os.ReadFile(sessionPath()); err == nil {
		_ = json.Unmarshal(raw, &session)
	}
	return session
}

func saveSession(session Session) { _ = writePrivate(sessionPath(), session) }

// writePrivate 는 임시 파일에 쓰고 바꿔 넣는다. 열쇠가 든 파일이라 본인만 읽는다.
func writePrivate(path string, value any) error {
	raw, err := json.MarshalIndent(value, "", "  ")
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return err
	}
	temporary := path + ".tmp"
	if err := os.WriteFile(temporary, raw, 0o600); err != nil {
		return err
	}
	return os.Rename(temporary, path)
}

func randomHex(n int) string {
	buffer := make([]byte, n)
	if _, err := rand.Read(buffer); err != nil {
		panic(err)
	}
	return hex.EncodeToString(buffer)
}

func newUUID() string {
	b := make([]byte, 16)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	b[6] = b[6]&0x0f | 0x40
	b[8] = b[8]&0x3f | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[0:4], b[4:6], b[6:8], b[8:10], b[10:16])
}
