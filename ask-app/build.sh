#!/usr/bin/env bash
# 청탁 앱 크로스컴파일 — 런타임 없는 단일 실행파일. 산출물은 dist/ 에 두고 중앙 PC 가 /m/ask/app/<기기>로 내준다.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p dist
build() {  # <GOOS> <GOARCH> <산출물 이름>
  echo "▶ $1/$2"
  CGO_ENABLED=0 GOOS=$1 GOARCH=$2 go build -trimpath -ldflags="-s -w" -o "dist/indiebiz-ask-$3" .
}
build darwin arm64 mac-arm64
build darwin amd64 mac-amd64
build linux amd64 linux-amd64
build linux arm64 linux-arm64
build windows amd64 win-amd64.exe
echo "완료 — dist/:"
ls -lh dist/
