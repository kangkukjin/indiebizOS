"""Counterbalanced replay with the same model-written step in all matched arms."""

import argparse
import itertools
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from office import ROOT

sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401
from problem_chart import navigation

HERE = Path(__file__).resolve().parent
CASES = [
    ("pickup", "full"),
    ("pickup", "short"),
    ("pickup", "confirmed"),
    ("mail", "full"),
    ("mail", "short"),
    ("mail", "approval_short"),
    ("mail", "cancel"),
    ("mail", "ambiguous"),
    ("print", "short"),
    ("weather", "full"),
]
ARMS = ("base", "manual", "auto")


def select(output, case):
    target = output / f"selected-{case}.json"
    if target.exists():
        return target
    raw = json.loads((output / f"first-cli-{case}.json").read_text())
    # All three original case receipts had one executor-authored choice before arrival.
    # Do not substitute an arrival, researcher-written line or an ambiguous decision.
    choices = []
    for chart in raw["charts"]:
        count = sum(1 for line in chart.splitlines() if line.partition(". [")[0].isdigit() and ". [" in line)
        nav = navigation(chart, count)
        for span in (nav or {}).get("steps", {}).values():
            text = chart[span["offset"] : span["offset"] + span["length"]]
            if ". [길" in text.splitlines()[0]:
                choices.append(text)
    result = {"text": choices[0]} if len(choices) == 1 else {}
    target.write_text(json.dumps({"selection": result}, ensure_ascii=False))
    return target


def run_group(group):
    folder, provider, lane, case, variant, offset = group
    source_case = "approval" if variant == "approval_short" else case
    source = ["--source", str(folder / f"selected-{source_case}.json")] if case != "weather" else []
    for i in range(len(ARMS)):
        arm = ARMS[(i + offset) % 3]
        key = "-".join((provider, lane, case, variant, arm))
        out = folder / (key + ".json")
        if out.exists():
            continue
        for attempt in range(2):
            with (folder / (key + f".{attempt}.log")).open("w") as log:
                try:
                    result = subprocess.run(
                        [
                            sys.executable,
                            str(HERE / "replay.py"),
                            case,
                            variant,
                            provider,
                            lane,
                            arm,
                            str(out),
                            *source,
                        ],
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        timeout=240,
                    )
                except subprocess.TimeoutExpired:
                    continue
            if result.returncode == 0:
                break
        print(key, "ok" if out.exists() else "incomplete", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--providers", nargs="+", default=["cli", "api"])
    parser.add_argument("--lanes", nargs="+", default=["EXECUTE", "THINK"])
    args = parser.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    for case in ("pickup", "mail", "print", "approval"):
        source = args.folder / f"first-cli-{case}.json"
        if not source.exists():
            kind, variant = ("mail", "approval_first") if case == "approval" else (case, "first")
            with source.with_suffix(".log").open("w") as log:
                subprocess.run(
                    [
                        sys.executable,
                        str(HERE / "replay.py"),
                        kind,
                        variant,
                        "cli",
                        "EXECUTE",
                        "base",
                        str(source),
                    ],
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=True,
                    timeout=240,
                )
        select(args.folder, case)
    groups = []
    for i, ((case, variant), provider, lane) in enumerate(itertools.product(CASES, args.providers, args.lanes)):
        groups.append((args.folder, provider, lane, case, variant, i % 3))
    with ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(run_group, groups))
