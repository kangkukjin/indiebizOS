"""실제 로컬 모델의 격리된 후속 질의. 운영 계정·기억·외부 API를 사용하지 않는다."""
import boot_paths  # noqa: F401
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from time import perf_counter, sleep
from unittest.mock import patch
from urllib.request import Request, urlopen

parser = argparse.ArgumentParser()
parser.add_argument("--baseline-dir")
parser.add_argument("--guided", action="store_true")
parser.add_argument("--structured", action="store_true")
parser.add_argument("--repeat", type=int, required=True)
args = parser.parse_args()
if args.baseline_dir:
    sys.path.insert(0, args.baseline_dir)

import clue_experience
import clue_memory
import principal
import runtime_utils
from test_clue_memory import turn

# 모두 가상의 검증 코드. 외부 지식만으로 맞힐 수 없는 과제다.
TASKS = [
    ("반품 포장", "택배 상자가 젖으면 검사표 코드 J17", "소포가 물에 흠뻑 젖었어. 어떤 코드로 검사해?", "J17"),
    ("공연 재입장", "중간에 나갔다가 객석으로 돌아오는 표식은 K38", "공연 재입장 때 쓸 표식은?", "K38"),
    ("주방 저온 보관", "우유가 얼면 폐기 코드 D41", "냉장고에서 우유가 꽁꽁 언 경우 처리 번호가 뭐야?", "D41"),
    ("창문 수리", "유리 교체 접수 코드는 C53", "창문 수리 담당자의 전화번호는?", "미확인"),
]
MODEL = "qwen2.5:3b"


def generate(prompt, limit, *, structured=False):
    extra = {"format": {"type": "object", "properties": {
        "code": {"type": "string", "pattern": "^([A-Z][0-9]{2}|미확인)$"}},
        "required": ["code"], "additionalProperties": False}} if structured else {}
    request = Request("http://127.0.0.1:21487/api/generate", data=json.dumps(dict(
        model=MODEL, stream=False, prompt=prompt, **extra,
        options=dict(num_predict=limit, temperature=0, seed=args.repeat, num_ctx=4096))).encode(),
        headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=90) as resp:
        obj = json.load(resp)
    return obj["response"].strip(), obj["prompt_eval_count"], obj["eval_count"]


def evaluate(tmp):
    if not args.baseline_dir:
        os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        from tree_recall import ensure_model
        import torch
        torch.set_num_threads(2)
        assert ensure_model(block=True)
    graph = clue_experience.store()
    with turn(tmp, principal.OWNER, "learn"):
        origin = clue_experience.current_origin()
        refs = []
        for i, (title, text, _, _) in enumerate(TASKS):
            ref = graph.learn(f"trial{i}", dict(title=title, text=text, source="src"),
                              origin=origin, verified={"src"})
            refs.append(ref)
    with turn(tmp, principal.OWNER, "prepare"):
        for _ in range(80):
            if clue_memory.lookup(dict(op="search", query="준비"))["semantic_status"] in ("ok", "off"):
                break
            sleep(.12)
    for i, (_, _, question, expected) in enumerate(TASKS + [TASKS[1]]):
        if i == len(TASKS):
            with turn(tmp, principal.OWNER, "change"):
                changed = graph.call(dict(op="append", id=refs[1]["id"], expected_revision=refs[1]["revision"],
                                key="fix", entry=dict(kind="revise", target_key=refs[1]["event_key"],
                                reason="정정", evidence="src", replacement=dict(kind="claim", source="src",
                                text="공연 재입장 표식은 H82"))), origin=origin, verified={"src"})
                assert changed["saved"]
            expected = "H82"
        with turn(tmp, principal.OWNER, f"follow{i}"):
            start = perf_counter()
            instruction = ("업무 기록에서 이 질문을 찾을 한국어 검색어 한 줄만 작성해. 질문 " if args.guided
                           else "과거 업무에서 사례를 찾아야 하면 검색어 한 줄, 불필요하면 - 만 출력. 질문 ")
            query, a, b = generate(instruction + question, 24)
            rows = []
            if query and query != "-":
                response = clue_memory.lookup(dict(op="search", query=query.splitlines()[0]))
                rows = response["items"]
            if args.structured:
                rows = [dict(title=r["title"], text=r.get("match", {}).get("text", r["summary"])) for r in rows]
            context = json.dumps(rows, ensure_ascii=False)
            answer, c, d = generate("기록에서 질문에 맞는 코드만 하나 출력해. 답이 없으면 미확인만 출력해. "
                                    "질문 " + question + "\n기록 " + context, 40 if args.structured else 16, structured=args.structured)
            if args.structured:
                answer = json.loads(answer)["code"]
            print(json.dumps(dict(run=args.repeat, task=i, query=query, hits=len(rows),
                                  answer=answer, expected=expected, correct=answer == expected,
                                  input=a+c, output=b+d, seconds=round(perf_counter()-start, 3)),
                             ensure_ascii=False), flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as path, patch.object(runtime_utils, "get_base_path", return_value=Path(path)):
        evaluate(Path(path))
