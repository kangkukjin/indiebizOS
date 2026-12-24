"""글도구 — IBL 식에 없는 글 처리 한 벌.

args(JSON stdin): op 와 입력 하나. 입력은 text(글) | items(글 목록) | path(파일).
결과는 언제나 value 하나다. text·path 면 값 하나, items 면 원소마다 적용한 같은 순서의 목록
(부를 때마다 1~2초가 들므로 여럿은 items 로 한 번에).

  sha256 · md5         지문(16진 글)
  bytes                UTF-8 바이트 수. head:N 을 주면 앞 N바이트를 글자가 깨지지 않게 자른 글
  quote · unquote      주소 퍼센트 인코딩. safe: 그대로 둘 글자(기본 "/", 칸 값 하나면 "")
  escape · unescape    HTML 문자 참조
  b64encode · b64decode  decode 는 UTF-8 글이어야 한다
  normalize            form: NFC(기본) | NFD | NFKC | NFKD
  int                  base 진법 글 → 수(기본 10)
  chr · ord            code(수) → 글자, 글자 하나 → 수
  yaml                 YAML 한 문서 → 값(날짜는 ISO 글)
  tokens               토큰 수(tiktoken). encoding: o200k_base(기본) 등 OpenAI 계열 인코딩 — Claude 의 토큰 수와는 다르다
  diff                 a, b 두 글 → value:{lines(unified diff 줄), added, removed, same}. context: 앞뒤 줄 수(기본 3)
"""
import base64
import binascii
import datetime
import difflib
import functools
import hashlib
import html
import os
import sys
import unicodedata
import urllib.parse
from pathlib import Path

from script_text_input import InputError, resolve, run


def _raw(x) -> bytes:
    return x if isinstance(x, bytes) else x.encode("utf-8")


def _text(x) -> str:
    if isinstance(x, str):
        return x
    try:
        return x.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InputError("path: UTF-8 글이 아닌 파일입니다. 지문(sha256·md5)·bytes·b64encode 만 할 수 있습니다.") from None


def _bytes(x, args):
    raw = _raw(x)
    return len(raw) if "head" not in args else raw[:args["head"]].decode("utf-8", errors="ignore")


def _b64decode(x, args):
    # 주소용 표기(-_)와 빠진 채움(=)도 받는다.
    text = "".join(_text(x).split()).replace("-", "+").replace("_", "/")
    try:
        raw = base64.b64decode(text + "=" * (-len(text) % 4), validate=True)
    except binascii.Error as e:
        raise InputError(f"base64 가 아닙니다: {e}") from None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError(f"풀린 {len(raw)}바이트가 UTF-8 글이 아닙니다(그림 같은 이진 자료).") from None


def _int(x, args):
    try:
        return int(_text(x), args.get("base", 10))
    except ValueError as e:
        raise InputError(str(e)) from None


def _chr(x, args):
    if isinstance(x, bool) or not isinstance(x, int) or not 0 <= x <= 0x10FFFF or 0xD800 <= x <= 0xDFFF:
        raise InputError(f"글자 번호(0~1114111 정수)가 아닙니다: {x!r}")
    return chr(x)


def _ord(x, args):
    text = _text(x)
    if len(text) != 1:
        raise InputError(f"글자 하나를 주세요({len(text)}글자입니다). 여러 글자는 items:list(글)로 넘깁니다.")
    return ord(text)


def _plain(value):
    """YAML 값을 JSON 이 담을 수 있는 값으로."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            name = k if isinstance(k, str) else str(_plain(k))
            if name in out:
                raise InputError(f"글로 바꾸면 겹치는 키가 있습니다: {name}")
            out[name] = _plain(v)
        return out
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, bytes):
        return base64.b64encode(value).decode()
    return value


def _yaml(x, args):
    import yaml
    try:
        return _plain(yaml.safe_load(_text(x)))
    except yaml.YAMLError as e:
        raise InputError(f"YAML 을 읽을 수 없습니다: {e}") from None


@functools.lru_cache(maxsize=None)
def _encoding(name):
    try:
        import tiktoken
    except ImportError:
        raise InputError("토큰 수를 세는 tiktoken 이 이 몸의 파이썬에 없습니다(backend/requirements-tools.txt).") from None
    names = tiktoken.list_encoding_names()
    if name not in names:
        raise InputError("encoding 은 " + "·".join(names) + " 중 하나입니다.")
    # 어휘 파일은 처음 쓸 때 한 번 받아 몸의 캐시에 둔다. 캐시에 못 쓰는 자리에서는 받아서 바로 쓴다.
    os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(Path(__file__).resolve().parents[1] / "tiktoken_cache"))
    try:
        try:
            return tiktoken.get_encoding(name)
        except OSError:
            os.environ["TIKTOKEN_CACHE_DIR"] = ""
            return tiktoken.get_encoding(name)
    except Exception as e:  # noqa: BLE001 — 받지 못한 까닭을 거절문으로
        raise InputError(f"{name} 어휘 파일을 받지 못했습니다: {type(e).__name__}: {e}") from None


def _tokens(x, args):
    # 글 속의 "<|endoftext|>" 같은 표식도 보통 글자로 센다.
    return len(_encoding(args.get("encoding", "o200k_base")).encode(_text(x), disallowed_special=()))


OPS = {
    "sha256": lambda x, a: hashlib.sha256(_raw(x)).hexdigest(),
    "md5": lambda x, a: hashlib.md5(_raw(x)).hexdigest(),
    "bytes": _bytes,
    "quote": lambda x, a: urllib.parse.quote(_text(x), safe=a.get("safe", "/")),
    "unquote": lambda x, a: urllib.parse.unquote(_text(x)),
    "escape": lambda x, a: html.escape(_text(x)),
    "unescape": lambda x, a: html.unescape(_text(x)),
    "b64encode": lambda x, a: base64.b64encode(_raw(x)).decode(),
    "b64decode": _b64decode,
    "normalize": lambda x, a: unicodedata.normalize(a.get("form", "NFC"), _text(x)),
    "int": _int,
    "chr": _chr,
    "ord": _ord,
    "yaml": _yaml,
    "tokens": _tokens,
}


def diff(args):
    if "a" not in args or "b" not in args:
        raise InputError("diff 에는 두 글 a, b 가 필요합니다.")
    a, b = args["a"].splitlines(), args["b"].splitlines()
    lines = list(difflib.unified_diff(a, b, "a", "b", n=args.get("context", 3), lineterm=""))
    return {"lines": lines, "same": args["a"] == args["b"],
            "added": sum(x.startswith("+") for x in lines[2:]),
            "removed": sum(x.startswith("-") for x in lines[2:])}


def work(args):
    op = args.get("op")
    if op == "diff":
        return {"value": diff(args)}
    if op not in OPS:
        raise InputError("op 는 " + "·".join([*OPS, "diff"]) + " 입니다.")
    given = [k for k in ("text", "items", "path", "code") if k in args]
    allowed = ("code", "items") if op == "chr" else ("text", "items", "path")
    if len(given) != 1 or given[0] not in allowed:
        raise InputError(f"{op} 에는 {'·'.join(allowed)} 중 하나를 주세요.")
    if given[0] == "path":
        return {"value": OPS[op](resolve(args["path"]).read_bytes(), args)}
    if given[0] != "items":
        return {"value": OPS[op](args[given[0]], args)}
    out = []
    for i, x in enumerate(args["items"]):
        if op != "chr" and not isinstance(x, str):
            raise InputError(f"items[{i}]: 글이 아닙니다({type(x).__name__}). text()로 바꿔 넘기세요.")
        try:
            out.append(OPS[op](x, args))
        except InputError as e:
            raise InputError(f"items[{i}]: {e}") from None
    return {"value": out}


if __name__ == "__main__":
    sys.exit(run(work))
