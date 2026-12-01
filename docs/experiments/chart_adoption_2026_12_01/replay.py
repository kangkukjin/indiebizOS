"""Run one blinded turn with production MemberRunner against an independent simulated office."""

import argparse
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

from office import ROOT, Office, conversation, schema

sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401
import execution_turn
import member_runtime
import model_resolver
import principal
from dotenv import load_dotenv
from member_runner import MemberRunner
from member_session import load_policy
from providers.base import ProviderMetrics
from reframe import TOOL_SCHEMA, execute_reframe
from thread_context import actor_context


def replay(case, variant, provider, lane, arm, source=None):
    load_dotenv(ROOT / ".env")
    gear = (
        model_resolver.resolve_agent_ai({}, "study", "agent_001")
        if provider == "cli"
        else model_resolver.describe_model_config(
            model_resolver.read_model_config(model_resolver.LIGHTWEIGHT_AI_CONFIG_PATH)
        )
    )
    packet = conversation(case, variant)
    steps = (source or {}).get("selection", {})
    available = steps.get("text", "")
    selected = available if variant in ("short", "approval_short", "confirmed", "cancel") else ""
    supplied = bool(arm == "auto" and selected)
    task = "task_member_chart_replay"
    observations, usage = [], []
    final = ""
    with tempfile.TemporaryDirectory(prefix="chart-office-") as tmp:
        path = Path(tmp)
        office = Office(path / "office.db", case, variant == "first", variant)
        tools = office.tools() + [TOOL_SCHEMA]
        if selected and arm in ("manual", "auto"):
            tools += [
                schema(
                    "open_selected_step",
                    "Read the original historical decision explicitly selected in this reply.",
                    {},
                )
            ]
        elif available and arm in ("manual", "auto"):
            tools += [
                schema("open_prior_chart", "Read the prior task chart in this conversation on demand.", {})
            ]
        user = packet["query"]
        if selected and arm in ("manual", "auto"):
            user += "\n[Reply source: the user selected an earlier step; open_selected_step reads it.]"
        if supplied:
            user += "\n[Historical decision, subordinate to current corrections]\n" + selected

        class Pilot(MemberRunner):
            def _resolve_execution_config(self, *args):
                return dict(gear)

            def _load_role(self):
                return "You are an office assistant. Use the available simulated office services. Answer the user in English."

            def _get_available_tools(self):
                return [tool["name"] for tool in tools]

            def _build_ibl_tools(self):
                return tools

            def _member_tool(self, name, args, *rest, **kwargs):
                when = time.monotonic()
                if name == "reframe":
                    binding = execution_turn.current()
                    result = json.loads(execute_reframe(args, binding.agent, binding.task))
                elif name in ("open_selected_step", "open_prior_chart"):
                    from problem_chart import HISTORICAL_CONTEXT
                    result = {"text": selected if name == "open_selected_step" else available,
                              "read_context": HISTORICAL_CONTEXT}
                else:
                    try:
                        result = office.call(name, args)
                    except (KeyError, TypeError, ValueError) as exc:
                        result = {"error": str(exc)}
                observations.append(
                    {
                        "name": name,
                        "args": args,
                        "error": isinstance(result, dict) and "error" in result,
                        "seconds": round(time.monotonic() - when, 4),
                    }
                )
                return json.dumps(result, ensure_ascii=False)

        account = principal.member("chart-lab", 1, "simulated-office")
        config = load_policy(ROOT)
        cancel = threading.Event()
        original_metric = ProviderMetrics.record_request

        def meter(metrics, ms, input_tokens=0, output_tokens=0, cache_read_tokens=0):
            usage.append([input_tokens, output_tokens, cache_read_tokens])
            return original_metric(metrics, ms, input_tokens, output_tokens, cache_read_tokens)

        with (
            principal.narrow(account, "experiment"),
            actor_context(agent_id=account.key(), task_id=task, origin="member"),
            member_runtime.turn_scope(tmp, "experiment", task, cancel, config) as state,
            patch.object(ProviderMetrics, "record_request", meter),
        ):
            runner = Pilot(
                {
                    "name": "Office",
                    "_project_path": tmp,
                    "allowed_nodes": [],
                    "ai": {},
                    "_member": {
                        "level": 1,
                        "neighbor_id": "chart-lab",
                        "device_id": "simulated-office",
                        "limits": {},
                    },
                }
            )
            started = time.monotonic()
            runner._init_ai()
            for event in runner.cognitive_stream(
                "#" + lane.lower() + "\n" + user,
                packet["history"],
                agent_name="Office",
                cancel_check=cancel.is_set,
                utterance_author="member",
            ):
                if event["type"] == "error":
                    raise RuntimeError(str(event.get("content"))[:500])
                if event["type"] == "final":
                    final = event["content"]
            elapsed = time.monotonic() - started
            models = state.get("models", [])
        if not usage or not final:
            raise RuntimeError("no metered final response")
        charts = [p.read_text() for p in path.rglob("problem_chart.md")]
        mutations = [(n, json.loads(v)) for n, v in office.db.execute("SELECT id,value FROM changes")]
        final_state = office.state()
        if case == "mail":
            for d in (final_state["draft-1"], office.initial["draft-1"]):
                import hashlib

                d["unconfirmed"] = "unconfirmed" in d["body"].lower()
                d["body"] = hashlib.sha256(d["body"].encode()).hexdigest()
        return dict(
            case=case,
            variant=variant,
            provider=provider,
            lane=lane,
            arm=arm,
            model=gear["model"],
            models=models,
            seconds=round(elapsed, 3),
            usage=usage,
            calls=observations,
            changes=mutations,
            final=final,
            initial=office.initial,
            state=final_state,
            charts=charts,
            delivered=supplied,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for key in ("case", "variant", "provider", "lane", "arm", "output"):
        p.add_argument(key)
    p.add_argument("--source", type=Path)
    a = p.parse_args()
    result = replay(
        a.case, a.variant, a.provider, a.lane, a.arm, json.loads(a.source.read_text()) if a.source else None
    )
    Path(a.output).write_text(json.dumps(result, ensure_ascii=False, indent=2))
