"""폰의 비밀값 — APK 밖, git 밖, 앱 업데이트에도 남는 filesDir/secrets 에서 읽는다.

- keys.json: API 키(정본 .env 의 부분집합). 핸들러가 os.environ 을 먼저 보므로 환경변수로 싣는다.
  프로비저닝=phone-companion/scripts/provision_phone_keys.py.
- gmail/: Gmail 확장의 OAuth 설정(config.yaml)과 계정 토큰(tokens/*.json). 코드(gmail.py)만 APK 에 있고,
  BaseBundle 이 indiebiz_base 를 다시 풀 때마다 그 자리에 비밀 파일을 가리키는 파일 링크를 다시 놓는다.
  토큰 갱신도 링크를 따라 secrets 쪽에 쓰이므로 재추출에 사라지지 않는다(2026-12-09).
"""
import json
import os


def secrets_dir(base_path: str) -> str:
    return os.path.join(os.path.dirname(base_path), "secrets")


def inject_keys(base_path: str) -> int:
    path = os.path.join(secrets_dir(base_path), "keys.json")
    if not os.path.exists(path):
        return 0
    with open(path, "r", encoding="utf-8") as f:
        keys = json.load(f) or {}
    for k, v in keys.items():
        if v and not os.environ.get(k):
            os.environ[k] = str(v)
    return len([k for k in keys if keys[k]])


def _link_file(src: str, dst: str) -> bool:
    if os.path.islink(dst):
        if os.readlink(dst) == src:
            return True
        os.unlink(dst)
    elif os.path.lexists(dst):
        return False   # 번들이 같은 이름을 실었으면 건드리지 않는다(비밀은 번들에 없어야 한다)
    os.symlink(src, dst)
    return True


def link_gmail(base_path: str) -> list:
    """secrets/gmail 의 config.yaml·tokens/*.json 을 Gmail 확장 자리에 파일 하나씩 링크한다.

    ★폴더는 링크하지 않는다 — BaseBundle 이 indiebiz_base 를 지울 때 폴더 링크를 따라 들어가
    비밀 폴더의 토큰까지 지웠다(2026-12-10 실측). 파일 링크는 지워도 링크만 사라진다.
    토큰 갱신은 파일 링크를 따라 secrets 쪽에 쓰인다. 놓은 이름 목록을 돌려준다.
    """
    source = os.path.join(secrets_dir(base_path), "gmail")
    target = os.path.join(base_path, "data", "packages", "installed", "extensions", "gmail")
    if not os.path.isdir(source):
        return []
    os.makedirs(target, exist_ok=True)
    linked = []
    if os.path.isfile(os.path.join(source, "config.yaml")) and _link_file(
            os.path.join(source, "config.yaml"), os.path.join(target, "config.yaml")):
        linked.append("config.yaml")
    tokens_src, tokens_dst = os.path.join(source, "tokens"), os.path.join(target, "tokens")
    if os.path.isdir(tokens_src):
        if os.path.islink(tokens_dst):
            os.unlink(tokens_dst)   # 옛 판의 폴더 링크 — 링크만 걷어낸다(대상은 따라가지 않음)
        os.makedirs(tokens_dst, exist_ok=True)
        for name in sorted(os.listdir(tokens_src)):
            if name.endswith(".json") and _link_file(os.path.join(tokens_src, name),
                                                     os.path.join(tokens_dst, name)):
                linked.append(f"tokens/{name}")
    return linked
