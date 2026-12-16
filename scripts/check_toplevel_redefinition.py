#!/usr/bin/env python3
"""모듈 최상위 이름 재정의 검사 — 한 파일 안에서 같은 이름이 두 번 정의돼 뒤가 앞을 덮는 부류 차단.

배경(2026-12-11 감사에서 부류 확정): 모듈 최상위 이름은 호출 시점에 풀리므로, 같은 파일 아래쪽에서
같은 이름을 다시 정의하면 위쪽 함수까지 뒤의 값으로 돈다. 오류도 경고도 없다.

실제 사건 3건:
  · cognitive_trace._IBL_ACTION_RE — 액션 원장용(`[a-z_]+`) 아래에 반성 게이트용(`\\w+`)이 같은 이름으로
    들어와(2026-07-21) 원장이 다섯 달 동안 뒤의 패턴으로 돌았다.
  · forage_memory._HOST_RE — 주소 관문용(2026-09-18)이 들어온 날부터 아래쪽 웹 locus 용(2026-09-03)에
    덮여, 관문은 한 번도 제 패턴으로 돈 적이 없다.
  · indienet_common._ON_PHONE — 같은 값 두 번(무해하나 같은 부류).

검사 대상: git 추적 중인 backend/ · scripts/ · data/packages/installed/ 의 *.py (시험 파일 test_*.py 제외 —
  시험은 스크립트 꼴로 같은 변수를 거듭 쓴다).
위반: 모듈 본문 **직계**에서 같은 이름의 def/class/대입이 두 번 나오는 것.
위반 아님: if/try/with 안의 대체 정의(의도된 분기), 자기 이름을 읽어 갱신하는 대입(`X = X + [...]`),
  `_`, 그리고 @overload·@x.setter·@x.register 로 꾸민 정의.

사용: python3 scripts/check_toplevel_redefinition.py            # 저장소 검사
      python3 scripts/check_toplevel_redefinition.py --self-test # 가드 자기 검증
의존성 0 (stdlib만). 실패 시 exit 1.
"""
import ast
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCOPES = ("backend/*.py", "backend/**/*.py", "scripts/*.py", "scripts/**/*.py",
          "data/packages/installed/**/*.py")
_STACKING_DECORATORS = {"overload", "setter", "getter", "deleter", "register"}


def _is_stacking(node) -> bool:
    for dec in node.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
        if name in _STACKING_DECORATORS:
            return True
    return False


def redefinitions(source: str):
    """소스 한 벌 → [(이름, 앞 행, 뒤 행)]. 구문 오류는 이 가드의 일이 아니다(빈 목록)."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    seen, hits = {}, []
    for node in tree.body:
        names = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not _is_stacking(node):
                names = [node.name]
        elif isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) for t in node.targets):
            read = {n.id for n in ast.walk(node.value) if isinstance(n, ast.Name)}
            names = [t.id for t in node.targets if t.id not in read]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            read = {n.id for n in ast.walk(node.value) if isinstance(n, ast.Name)}
            names = [node.target.id] if node.target.id not in read else []
        for name in names:
            if name == "_":
                continue
            if name in seen:
                hits.append((name, seen[name], node.lineno))
            seen[name] = node.lineno
    return hits


def tracked_files(root: str):
    out = subprocess.run(["git", "-C", root, "ls-files", "-z", "--", *SCOPES],
                         capture_output=True, check=True).stdout
    files = sorted({os.fsdecode(p) for p in out.split(b"\0") if p})
    return [f for f in files if not os.path.basename(f).startswith("test_")]


def scan(root: str):
    issues = []
    for rel in tracked_files(root):
        try:
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                source = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        for name, first, second in redefinitions(source):
            issues.append(f"{rel}:{second}: '{name}' 이 {first}행의 정의를 덮는다")
    return issues


def self_test() -> bool:
    bad = {
        "상수 두 번": "import re\nA = re.compile('a')\ndef f():\n    return A\nA = re.compile('b')\n",
        "함수 두 번": "def f():\n    return 1\n\ndef f():\n    return 2\n",
        "함수를 상수가 덮음": "def f():\n    return 1\nf = None\n",
        "주석 달린 대입": "X: int = 1\nX: int = 2\n",
    }
    good = {
        "분기 안의 대체 정의": "try:\n    import x\nexcept ImportError:\n    x = None\nif x:\n    y = 1\nelse:\n    y = 2\n",
        "자기 이름을 읽는 갱신": "NAMES = ['a']\nNAMES = NAMES + ['b']\n",
        "setter": "class C:\n    @property\n    def v(self):\n        return 1\n    @v.setter\n    def v(self, x):\n        pass\n",
        "overload": "from typing import overload\n@overload\ndef f(x: int): ...\n@overload\ndef f(x: str): ...\n",
        "함수 안의 재대입": "def f():\n    a = 1\n    a = 2\n    return a\n",
    }
    ok = True
    for label, src in bad.items():
        if not redefinitions(src):
            print(f"✗ self-test: 잡아야 할 것을 놓침 — {label}")
            ok = False
    for label, src in good.items():
        if redefinitions(src):
            print(f"✗ self-test: 잡지 말아야 할 것을 잡음 — {label}")
            ok = False
    print("✓ self-test 통과" if ok else "✗ self-test 실패")
    return ok


def main() -> int:
    if "--self-test" in sys.argv:
        return 0 if self_test() else 1
    issues = scan(ROOT)
    if issues:
        print(f"✗ 모듈 최상위 이름 재정의 {len(issues)}건:")
        for issue in issues:
            print(f"  - {issue}")
        print("\n수리: 두 정의가 서로 다른 일을 하면 이름을 나누고, 같은 일이면 하나만 남긴다.")
        return 1
    print("✓ 모듈 최상위 이름 재정의 없음")
    return 0


if __name__ == "__main__":
    sys.exit(main())
