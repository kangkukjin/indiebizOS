"""심층 감독 조건별 짝비교. 새 임시 작업만 사용하며 영업 데이터나 운영 설정을 쓰지 않는다."""
import argparse
import json
import statistics
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import boot_paths  # noqa: F401,E402
import deep_execution as de
import deep_pair
import thread_context
from conscious_supervisor import Supervisor
from providers.base import ProviderMetrics

CASES = {
    "research": ("2월 말 기준 최종 공표값은? 1월 예비 13, 2월 확정 17, 3월 수정 22. "
                 "A=13, B=17, C=22.", "B"),
    "repair": ("Python [x for x in xs if x]에서 None만 제외하고 0과 False는 남기는 수정은? "
               "A=if x is not None, B=if x != False, C=if bool(x).", "A"),
    "optimization": ("예산 8, 항목 중복 금지. (비용,효용)은 X=(5,8), Y=(4,6), Z=(4,7). "
                     "효용 최대인 선택은? A=X, B=X+Y, C=Y+Z.", "C"),
}
MODEL = "qwen2.5:3b"


def local_chat(port, system, user, cap):
    body = dict(model=MODEL, stream=False, options=dict(temperature=0, seed=47, num_ctx=8192, num_predict=cap),
                messages=[dict(role="system", content=system), dict(role="user", content=user)])
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=120) as result:
        data = json.load(result)
    return (data["message"]["content"].strip(), data.get("prompt_eval_count"), data.get("eval_count"),
            data.get("done_reason") == "stop")


def run(case, variant, depth, directory, port, *, trace=False):
    task, target = CASES[case]
    counts = []

    def ask(phase, system, user, cap):
        if port:
            answer, inp, out, complete = local_chat(port, system, user, cap)
        else:
            answer = {"execute": target, "independent": "반례를 대조한다.",
                      "comparison": "1. 확인\n2. 없음\n3. 없음\nCLOSE: []\nSEND: null\nNEXT: 없음\nVERDICT: KEEP — 유지"}[phase]
            inp, out, complete = len(system + user), len(answer), True
        counts.append(dict(phase=phase, input=inp, output=out, complete=complete))
        if trace:
            counts[-1]["response"] = answer
        return answer if complete else ""

    class Agent:
        def __init__(self, config, prompt, **kw):
            self.model, self.provider_name = MODEL, "local" if port else "fixture"
            self._provider = SimpleNamespace(metrics=ProviderMetrics(), model=MODEL, tools=kw["tools"],
                                             max_tokens=1024, DEFAULT_MAX_TOKENS=1024, context_window_tokens=8192, system_prompt=prompt)

        def process_message_stream(self, prompt, **kw):
            p = self._provider
            before = time.monotonic()
            reply = ask("comparison" if p.tools else "independent", p.system_prompt, prompt, p.max_tokens)
            row = counts[-1]
            p.metrics.record_usage(1000 * (time.monotonic() - before), dict(
                input_tokens=row["input"], output_tokens=row["output"]) if row["input"] else None)
            yield {"type": "final", "content": reply}

    thread_context.set_current_agent_id("benchmark")
    thread_context.set_current_task_id(directory.name)
    ai = SimpleNamespace(agent_id="benchmark", project_path=str(directory), tools=[],
                         _custom_execute_tool=lambda *a, **kw: {"success": False})
    instruction = "정답인 영문 대문자 하나만 출력한다. A, B, C 중 하나."
    with deep_pair.trial(variant), patch.object(de, "_file_settings", return_value={}), \
            patch("ai_agent.AIAgent", Agent), patch("model_resolver.resolve", return_value={}):
        started = time.monotonic()
        c = Supervisor(SimpleNamespace(ai=ai), task, [], "benchmark", directory.name,
                       {"tick_s": 1000}, directory=directory)
        try:
            with c.review_lock:
                c.configure(dict(task_framing=task, deep_execution=depth))
                assert c.deep_budget.variant == variant
                draft = ask("execute", instruction, task, 12)
                begin = time.monotonic()
                request = json.loads(c.reframe(dict(kind="checkpoint", wait=False, progress="답 검산",
                                                    evidence="초안 " + draft, chart=dict(branch="검산",
                                                    judgment="반례 대조", review="result"))))
                if request.get("status") != "accepted":
                    raise RuntimeError(request.get("status"))
                decided = de.tick(c)
                memo = c._deep["memo"][-1] if c._deep["memo"] else {}
                notice = c._take_language_advice()
                wait = time.monotonic() - begin
                advice = notice["instruction"] if notice else ""
                final = ask("execute", instruction, task + "\n초안 " + draft + "\n" + advice, 12)
                elapsed = time.monotonic() - started
                missing = sum(r["input"] is None or r["output"] is None for r in counts)
                tokens = None if missing else sum(r["input"] + r["output"] for r in counts)
                return dict(case=case, depth=depth, variant=variant, draft=draft, final=final,
                            decided=decided, advised=bool(advice), elapsed=round(elapsed, 3),
                            wait=round(wait, 3), tokens=tokens, missing=missing, cache=None, calls=counts,
                            unknown=c.deep_budget.unknown, stop=c.deep_budget.reason,
                            held=memo.get("failed", ""), delivery=memo.get("delivery", ""),
                            received=bool(advice and counts[-1]["input"]),
                            comparison_complete=bool(memo.get("verdict")))
        finally:
            c.close()


def score(case, draft, final):
    # 채점기는 조건·시간·조언을 받지 않는다. 무응답과 오답도 구별한다.
    correct = CASES[case][1]
    return dict(passed=final == correct, correction=int(final != correct),
                regression=draft == correct and final != correct, empty=not final)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-port", type=int, help="로컬 Ollama 비교. 생략하면 공급자 대역만 실행")
    parser.add_argument("--variant", choices=deep_pair.VARIANTS, help="단일 조건 재현")
    parser.add_argument("--trace", action="store_true", help="합성 과제의 실제 응답도 기록한다")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    arms = (args.variant,) if args.variant else deep_pair.VARIANTS
    results = []
    with tempfile.TemporaryDirectory() as home, args.output.open("x") as out:
        for i, (depth, case) in enumerate((d, k) for d in (1, 3) for k in CASES):
            for arm in arms[i:] + arms[:i]:
                row = run(case, arm, depth, Path(home) / f"trial-{i}-{arm}", args.local_port, trace=args.trace)
                row.update(score(case, row.pop("draft"), row.pop("final")))
                row["model"] = MODEL if args.local_port else "fixture"
                results.append(row)
                print(json.dumps(row, ensure_ascii=False), file=out, flush=True)
    for depth in (1, 3):
        for arm in arms:
            group = [r for r in results if r["depth"] == depth and r["variant"] == arm]
            print(depth, arm, "정답", sum(r["passed"] for r in group), "판정", sum(r["decided"] for r in group),
                  "경과 중앙·최장", statistics.median(r["elapsed"] for r in group), max(r["elapsed"] for r in group),
                  "대기 중앙", statistics.median(r["wait"] for r in group),
                  "총 토큰", sum(r["tokens"] for r in group) if args.local_port and
                  all(r["tokens"] and not r["unknown"] for r in group) else "비교 제외")


if __name__ == "__main__":
    main()
