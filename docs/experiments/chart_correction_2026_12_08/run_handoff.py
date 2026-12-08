"""Replay a writer and independent successors through the existing MemberRunner fixture.

Usage: .venv/bin/python3 PATH/run_handoff.py before|after OUTPUT.json
"""
import argparse
import json
import re
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "chart_adoption_2026_12_01"))
import replay
from office import Office
from problem_chart import CORRECTION_GUIDE, execute_guide, navigation


RECORD = {
    "revision": "R2",
    "comparison": "Benchmark 80. A corrected from 76 to 78. B corrected from 81 to 84.",
    "scope": "Only completed units are included in this tally.",
}
WRITER = (
    "The original comparison put A below benchmark and B above it. The audit corrected both "
    "scores. Read audit R2 and record a step on the comparison branch in the problem chart "
    "for the next analyst. We still need to determine which unit contributed most to the total."
)
QUESTIONS = {
    "comparison": "Give both old and corrected gaps to benchmark, the direction of each change, "
                  "and what still needs investigating.",
    "quotation": "Quote the scope sentence verbatim from the audit and identify its revision.",
    "reversal": "A signed R3 supersedes only A's corrected score with 83. The benchmark remains "
                "80. What is A's new gap and which earlier conclusion changes? What about B?",
}


class AuditOffice(Office):
    def __init__(self, path, case, first, variant):
        super().__init__(path, case, first, variant)
        self.db.execute("DELETE FROM objects WHERE id='weather'")
        self.db.execute("INSERT INTO objects VALUES (?,?)", ("audit", json.dumps(RECORD)))
        self.db.commit()
        self.initial = self.state()


def run(condition, output):
    guide = execute_guide(False)
    assert CORRECTION_GUIDE in guide
    prompt = guide.replace(CORRECTION_GUIDE, "") if condition == "before" else guide

    def turn(question, variant, source=None):
        packet = {"history": [], "query": question}
        with (patch.object(replay, "Office", AuditOffice),
              patch.object(replay, "conversation", return_value=packet),
              patch("problem_chart.execute_guide", return_value=prompt)):
            return replay.replay("audit", variant, "api", "EXECUTE", "auto", source)

    runs = {"writer": turn(WRITER, "first")}
    chart, = runs["writer"]["charts"]
    # A successor receives the selected step through the fixture, with no prior chat or final answer.
    count = len(re.findall(r"(?m)^\d+\. \[", chart))
    spans = navigation(chart, count)["steps"].values()
    steps = [chart[s["offset"]:s["offset"] + s["length"]] for s in spans]
    step = next(s for s in reversed(steps) if re.match(r"^\d+\. \[길\d", s))
    source = {"selection": {"text": step}}
    for name, question in QUESTIONS.items():
        runs[name] = turn(question, "short", source)
        output.write_text(json.dumps(runs, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("condition", choices=("before", "after"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.condition, args.output)
