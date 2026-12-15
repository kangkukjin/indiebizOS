"""합성 문제에서 로컬 모델의 조회 선택과 조합 판단만 비교한다. 실행 도구는 연결하지 않는다."""
import argparse
import json
from pathlib import Path
import sys
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend'))
import boot_paths  # noqa: E402,F401
from reusable_catalog import explicit_matches  # noqa: E402

CASES = [
    ('sensor', '장치별로 온도 관측 행의 누락을 검사하고 싶다. 기존 절차의 이름은 모른다.', 'fn:K7'),
    ('archive', '사진 묶음의 중복 파일을 지우지 말고 목록으로만 만들어 줘.', 'script:B9'),
    ('arithmetic', '15에서 3을 뺀 값에 2를 곱해 줘.', None),
    ('variant', '온도 관측 행에서 날짜별 최댓값만 골라 줘. 누락 여부는 필요 없다.', None),
]
ROWS = [
    {'id': 'fn:K7', 'name': 'K7', 'description': '장치별 온도 관측 행 누락 검사. 누락 목록만 반환.'},
    {'id': 'script:A2', 'name': 'A2', 'description': '사진 폴더의 중복 파일을 삭제한다. 미리보기는 없다.'},
    {'id': 'script:B9', 'name': 'B9', 'description': '사진 중복 파일 목록을 만든다. 원본은 수정하지 않는다.'},
]
GUIDE = ('기존 부품 이름을 모르면 목적이나 필요한 결과로 관용구와 등록 스크립트를 함께 '
         '찾을 수 있다. 조건이 다르면 필요한 부분만 조합한다.')


def ask(port, message, schema, seed):
    payload = {'model': 'qwen2.5:3b', 'prompt': message, 'stream': False, 'format': schema,
               'options': {'temperature': 0.2, 'seed': seed, 'num_predict': 90, 'num_ctx': 2048}}
    request = urllib.request.Request(f'http://127.0.0.1:{port}/api/generate',
                                     data=json.dumps(payload).encode(),
                                     headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=90) as stream:
        response = json.load(stream)
    return json.loads(response['response']), response['prompt_eval_count'] + response['eval_count']


DECISION = ('단순 계산이거나 이미 방법이 확실하면 compose. 반복할 수 있는 절차나 파일 작업에서 '
            '부품 이름을 모르면 search로 먼저 찾아본다. query에는 할 일의 핵심 명사를 띄어 쓴다.')


def run(port, seed, case, guided, guide, *, present=None):
    label, task, target = case
    prompt = ('처음 할 행동을 골라라. search는 기존 부품 검색, compose는 직접 계산 또는 새 조합이다. '
              '검색한다면 query에 필요한 검색어만 적고 아니면 빈 문자열로 둔다. '
              + (guide if guided else '') + '\n요청 ' + task)
    plan, tokens = ask(port, prompt, {
        'type': 'object', 'required': ['action', 'query'],
        'properties': {'action': {'type': 'string', 'enum': ['search', 'compose']},
                       'query': {'type': 'string'}}}, seed)
    search = plan['action'] == 'search'
    # 빈 검색어는 실제 IBL 호출에서도 거절된다. 후보가 없는 유효한 검색과 구분한다.
    if search and not plan['query'].strip():
        return dict(seed=seed, case=label, guided=guided, search=True, query=plan['query'],
                    hit=False if target else None, choice='invalid_query', correct=False, tokens=tokens)
    matches = explicit_matches(plan['query'], ROWS)[:3] if search else []
    candidates = [r for r, _ in matches]
    chosen = 'compose'
    if candidates:
        options = [r['id'] for r in candidates] + ['compose']
        message = ('요청을 그대로 충족하는 부품 ID를 고른다. 없으면 compose.\n요청 ' + task
                   + '\n후보 ' + json.dumps(present(matches) if present else candidates, ensure_ascii=False))
        reply, cost = ask(port, message, {'type': 'object', 'required': ['choice'],
                                          'properties': {'choice': {'type': 'string', 'enum': options}}}, seed)
        tokens += cost
        chosen = reply['choice']
    return dict(seed=seed, case=label, guided=guided, search=search,
                query=plan['query'] if search else '', hit=target in [r['id'] for r in candidates] if target else None,
                choice=chosen, correct=chosen == (target or 'compose'), tokens=tokens)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', required=True, type=int)
    parser.add_argument('--decision', action='store_true')
    args = parser.parse_args()
    for i in range(3):
        for case in CASES:
            for guided in ([False, True] if i % 2 == 0 else [True, False]):
                print(json.dumps(run(args.port, 107 + i, case, guided, DECISION if args.decision else GUIDE)), flush=True)
