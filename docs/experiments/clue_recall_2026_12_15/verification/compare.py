"""별도 프로세스에서 판본별로 실행. 의미 검색은 앱이 쓰는 인코더를 로컬 캐시로 준비."""
import boot_paths  # noqa: F401
import argparse
import json
import os
import statistics
import sys
import tempfile
from pathlib import Path
from time import perf_counter, sleep

parser = argparse.ArgumentParser()
parser.add_argument("mode", choices=("base", "lex", "relations", "semantic", "all", "auto"))
parser.add_argument("split", choices=("dev", "hold", "prior"))
parser.add_argument("--baseline-dir")
parser.add_argument("--text", choices=("body", "scope", "cues", "full"), default="full")
parser.add_argument("--cold", action="store_true", help="public.py에서 재시도 없이 측정")
args = parser.parse_args()
if args.baseline_dir:
    sys.path.insert(0, args.baseline_dir)
from cases import prepare
from clue_store import ClueStore


def model():
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false")
    import torch
    import tree_recall
    import embedding_guard
    import sentence_transformers as st
    torch.set_num_threads(2)
    return embedding_guard.load(lambda: st.SentenceTransformer(
        tree_recall.MODEL_NAME, local_files_only=True, device="cpu",
        revision="8fca7c9c98c26599be0e14b9916b11a756a26f19"))


def evaluate(graph, queries):
    mode = "hybrid" if args.mode in ("all", "semantic", "auto") else "lexical"
    if mode == "hybrid":
        from clue_vectors import VectorSearch
        if args.text != "full":
            # 비교 프로세스 안에서만 조립 필드를 바꾼다. 예산 초과로 인한 순위 변화를 분리한다.
            import clue_vectors
            original = clue_vectors._parts
            clue_vectors.WAIT_SECONDS = 5

            def assemble(model, title, event):
                fields = ["text"]
                if args.text in ("scope", "cues"):
                    fields.extend(("scope", "outcome"))
                if args.text == "cues":
                    fields.append("cues")
                return original(model, title, {k: event[k] for k in fields if k in event})

            clue_vectors._parts = assemble
        encoder = model()
        graph.semantic = VectorSearch(lambda: encoder)
    if args.mode != "base":
        graph.relations = args.mode in ("all", "relations", "auto")

    def search(q):
        if args.mode == "auto":
            return graph.call(dict(op="search", query=q), automatic=True)
        return graph.call(dict(op="search", query=q, mode=mode))

    if mode == "hybrid":
        for _ in range(150):
            test = search("준비")
            if test["semantic_status"] == "ok":
                break
            sleep(.1)
        assert test["semantic_status"] == "ok", test
    counts, times, sizes, partial = {}, [], [], []
    for group, q, wanted in queries:
        start = perf_counter()
        response = search(q)
        times.append((perf_counter()-start)*1000)
        sizes.append(len(json.dumps(response, ensure_ascii=False)))
        assert response["status"] == "ok", response
        if mode == "hybrid":
            if response["semantic_status"] != "ok" and not (args.mode == "auto" and response["semantic_status"] == "off"):
                partial.append((len(times), response["semantic_status"]))
        items = response["items"]
        ids = [r["id"] for r in items]
        if group == "version":
            ok = any(r["id"] == wanted[0] and wanted[1] in r.get("match", {}).get("text", r["summary"])
                     for r in items)
        elif group == "near":
            ok = None  # 후보만 기록. 답이 없다고 후보까지 없어야 하는 것은 아니다.
        elif group == "empty":
            ok = not ids
        elif group == "exact":
            ok = ids[:1] == wanted
        else:
            ok = set(wanted) <= set(ids)
        if ok is not None:
            counts.setdefault(group, [0, 0])
            counts[group][0] += int(ok)
            counts[group][1] += 1
        print(json.dumps([group, q, wanted, ids, ok], ensure_ascii=False))
    print(json.dumps(dict(mode=args.mode, split=args.split, text=args.text, counts=counts, partial=partial,
                          median_ms=round(statistics.median(times), 3),
                          p95_ms=round(sorted(times)[int(len(times)*.95)], 3),
                          median_chars=statistics.median(sizes))))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        store = ClueStore(Path(tmp) / "graph.sqlite3")
        if args.split == "prior":
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            from probe import fixture
            questions = fixture(store)[-1]
        else:
            groups = prepare(store)
            questions = sum(groups[:4] if args.split == "dev" else groups[4:], [])
        evaluate(store, questions)
