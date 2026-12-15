"""Installed Android plan primitive. Only fixed actions, bounded waits and observed rows."""
import json
import time
from datetime import datetime, timezone


class Stop(Exception):
    def __init__(self, code, observation=None, unknown=False):
        super().__init__(code)
        self.observation = observation or {}
        self.unknown = unknown


def stamp(screen):
    return {key: screen[key] for key in ("package", "window_id", "snapshot_id", "truncated")}


def inside(child, parent):
    return child["path"].startswith(parent["path"] + "/")


def select(screen, selector):
    nodes = screen["elements"]
    if "within" in selector:
        container = unique(screen, selector["within"])
        nodes = [n for n in nodes if inside(n, container)]
    return [n for n in nodes if not n.get("password")
            and all(n.get(k) == v for k, v in selector.items() if k != "within")]


def unique(screen, selector):
    if screen["truncated"]:
        raise Stop("INCOMPLETE_TREE", stamp(screen))
    matches = select(screen, selector)
    if len(matches) != 1:
        raise Stop("AMBIGUOUS_TARGET" if matches else "NO_MATCH", {
            **stamp(screen), "count": len(matches), "refs": [m["ref"] for m in matches[:8]]})
    return matches[0]


def compact(screen, nodes, key):
    shown = []
    for n in nodes[:60]:
        shown.append({k: v[:160] if isinstance(v, str) else v for k, v in n.items()
                      if k in ("ref", "label", "resource_id", "cls", "editable", "focused",
                               "scrollable", "clickable", "enabled") and (v or k in ("ref", "enabled"))})
    return {**stamp(screen), key: shown, "count": len(nodes), "display_truncated": len(nodes) > len(shown)}


def collect_rows(screen, container, group=None):
    """Group labels by immediate child of the observed list, never by screen coordinates."""
    buckets = {}
    prefix = container["path"] + "/"
    for n in screen["elements"]:
        if not inside(n, container) or n.get("password") or not n.get("label"):
            continue
        row = n["path"][len(prefix):].split("/")[0]
        buckets.setdefault(row, []).append(n)
    headers = {n["ref"] for n in select(screen, group)} if group else set()
    return [{"text": " | ".join(n["label"] for n in nodes), "ref": nodes[0]["ref"],
             "header": any(n["ref"] in headers for n in nodes),
             "key": tuple((n["resource_id"], n["cls"], n["label"]) for n in nodes)}
            for nodes in buckets.values()]


def overlap(previous, current):
    if not previous:
        return 0
    if previous == current:
        raise Stop("no_progress")
    sizes = [i for i in range(1, min(len(previous), len(current)) + 1)
             if previous[-i:] == current[:i]]
    if len(sizes) != 1:
        raise Stop("overlap_uncertain")
    size = sizes[0]
    if size == len(current):
        raise Stop("no_progress")
    # A repeated anchor can represent several distinct rows.
    anchor = previous[-size:]
    if any(sum(rows[i:i+size] == anchor for i in range(len(rows)-size+1)) != 1
           for rows in (previous, current)):
        raise Stop("overlap_uncertain")
    return size


class Runner:
    def __init__(self, driver, sources, bridge, check, journal, inputs, clock=time.monotonic, sleep=time.sleep):
        self.driver, self.sources, self.call = driver, sources, bridge
        self.check, self.journal, self.inputs = check, journal, inputs
        self.clock, self.sleep = clock, sleep
        self.delivery = None

    def snapshot(self, pkg=None):
        self.check()
        screen = self.call("snapshot")
        if not self.driver.screen_valid(screen) or not screen["elements"]:
            raise Stop("UI_UNREADABLE")
        if pkg and screen["package"] != pkg:
            raise Stop("APP_CHANGED")
        return screen

    def wait(self, condition, timeout, previous=None, launch=False):
        deadline = self.clock() + timeout
        last = None
        while self.clock() < deadline:
            self.check()
            try:
                screen = self.snapshot()
            except (RuntimeError, Stop) as exc:
                # While a new window attaches, only repeat observation, never the input.
                reason = str(exc)
                transient = (reason == "UI_UNREADABLE" or "활성 창 없음" in reason
                             or (reason == "WINDOW_CHANGED" and (launch or previous is not None))
                             or (launch and reason in {"APP_NOT_ALLOWED", "PROTECTED_APP"}))
                if not transient:
                    raise
                last = None
                self.sleep(0.12)
                continue
            if screen["package"] != condition["package"]:
                if not launch:
                    raise Stop("APP_CHANGED")
                last = None
            else:
                candidates = select(screen, condition.get("selector", condition.get("gone", {})))
                present = bool(candidates)
                satisfied = not present if "gone" in condition else present
                if "gone" in condition and screen["truncated"]:
                    raise Stop("INCOMPLETE_TREE")
                if previous and "selector" in condition:
                    signature = (screen["window_id"], tuple((n["path"], n["label"]) for n in screen["elements"]))
                else:
                    signature = (screen["window_id"], tuple((n["path"], n["label"]) for n in candidates))
                if satisfied and signature == last and screen["snapshot_id"] != previous:
                    return screen
                last = signature if satisfied else None
            self.sleep(0.12)
        raise Stop("WAIT_TIMEOUT")

    def send(self, payload):
        self.check()
        self.delivery = "unknown"
        reply = self.call("uiControl", json.dumps(payload, ensure_ascii=False))["control"]
        if reply.get("dispatched") is False:
            self.delivery = "not_sent"
            raise Stop(reply.get("error") or "INPUT_REFUSED")
        if not reply.get("success") or not reply.get("dispatched"):
            raise Stop("INPUT_UNCONFIRMED", unknown=True)
        self.delivery = "sent"
        return reply

    def read_list(self, part, index):
        items, previous = [], []
        group = identity = None
        scrolls, page, last = 0, 0, {}
        reason = None
        screen = self.snapshot(part["package"])
        try:
            while True:
                page += 1
                last = stamp(screen)
                container = unique(screen, part["within"])
                marker = (screen["window_id"], container["path"], container["resource_id"], container["cls"])
                if identity is not None and marker != identity:
                    raise Stop("CONTAINER_CHANGED")
                identity = marker
                rows = collect_rows(screen, container, part.get("group"))
                if not rows:
                    raise Stop("UI_UNREADABLE")
                keys = [row["key"] for row in rows]
                start = overlap(previous, keys)
                previous = keys
                for row in rows[start:]:
                    if row["header"]:
                        group = row["text"]
                        continue
                    items.append({"text": row["text"], "ref": row["ref"], "page": page, "group": group})
                    if row["text"] == part.get("stop_on"):
                        reason = "target_found"
                        break
                    if len(items) == part["max_items"]:
                        reason = "max_items"
                        break
                if reason:
                    break
                if container.get("scrollable") and container.get("can_forward") is False:
                    reason = "end"
                    break
                if scrolls == part["max_scrolls"]:
                    reason = "max_scrolls"
                    break
                if not container.get("can_forward"):
                    raise Stop("NO_SCROLL_ACTION")
                self.journal.scroll(index, scrolls + 1, "started", screen["snapshot_id"])
                self.send({"op": "scroll_forward", "snapshot_id": screen["snapshot_id"], "ref": container["ref"]})
                scrolls += 1
                screen = self.wait({"package": part["package"], "selector": part["within"]},
                                   3, screen["snapshot_id"])
                self.journal.scroll(index, scrolls, "observed", screen["snapshot_id"])
        except Stop as exc:
            reason = str(exc)
            if reason == "WAIT_TIMEOUT":
                reason = "no_progress"
            if self.delivery == "unknown" or (self.delivery == "sent" and reason in ("no_progress", "APP_CHANGED")):
                raise Stop(reason, {**last, "items": items, "scrolls": scrolls, "truncated": True,
                                    "reached_end": False, "stopped_by": reason}, True)
        result = {**last, "items": items, "scrolls": scrolls, "truncated": reason != "end",
                  "stopped_by": reason, "reached_end": reason == "end", "scope": "observed_rows"}
        if not self.driver.list_complete(part, result):
            raise Stop("LIST_INCOMPLETE: " + reason, result)
        return result

    def step(self, part, index):
        op = part["action"]
        if op in self.driver.SETTINGS:
            name = "phone_control.py" if op in self.driver.AUDIO else "phone_device.py"
            self.check()
            if op not in self.driver.READS:
                self.delivery = "unknown"
            value = self.driver.run_device(part, self.sources[name], self.inputs["request_id"],
                                           self.inputs["sources"][name], self.call)
            if value["driver_status"] != "completed" or not value["verified"]:
                raise Stop(value.get("error", "SETTING_UNCONFIRMED"), value, value["driver_status"] == "unknown")
            if self.delivery:
                self.delivery = "sent"
            return value
        if op in self.driver.REPLIES:
            return self.call("notificationReview", json.dumps({**part, "request_id": self.inputs["request_id"]},
                                                                ensure_ascii=False))
        if op == "ui_read_list":
            return self.read_list(part, index)
        if op == "ui_wait":
            return {**stamp(self.wait(part["until"], part["timeout_ms"] / 1000)), "matched": True}
        if op == "app_launch":
            self.send({"op": "app_launch", "package": part["package"]})
            return {**stamp(self.wait({"package": part["package"]}, 3, launch=True)), "matched": True}
        if op == "tap":
            before = self.snapshot(part["target"]["package"])
            target = unique(before, part["target"]["selector"])
            if not target.get("enabled") or not target.get("clickable"):
                raise Stop("INVALID_TARGET")
            expect = part["expect"]
            if bool(select(before, expect.get("selector", expect.get("gone")))) == ("selector" in expect):
                raise Stop("POSTCONDITION_ALREADY_TRUE")
            self.send({"op": "approved_tap", "snapshot_id": before["snapshot_id"], "ref": target["ref"]})
            after = self.wait(expect, 3, before["snapshot_id"])
            return {**stamp(after), "matched": True, "before_id": before["snapshot_id"], "ref": target["ref"]}
        screen = self.snapshot(part.get("package"))
        if op == "ui_find":
            return compact(screen, select(screen, part["selector"]), "matches")
        return compact(screen, screen["elements"], "elements")

    def run(self):
        req = self.inputs["request"]
        rows = []
        parts = self.driver.steps(req)
        result = {k: self.inputs[k] for k in ("request_id", "source_sha256", "plan_sha256", "generation", "sources")}
        result.update(protocol=self.driver.PROTOCOL, platform="android", action=req["action"], steps=rows,
                      driver_status="completed", success=True, verified=True)
        for index, part in enumerate(parts, 1):
            self.delivery = None if part["action"] in self.driver.READS else "not_sent"
            row = {"step": index, "action": part["action"], "request_sha256": self.driver.fingerprint(part)}
            self.check()
            self.journal.start(index, row)
            try:
                observation = self.step(part, index)
                row["status"] = "completed"
            except Exception as exc:
                unknown = getattr(exc, "unknown", False) or self.delivery == "unknown" or (
                    self.delivery == "sent" and part["action"] != "ui_read_list")
                row["status"] = "unknown" if unknown else "failed"
                observation = getattr(exc, "observation", {})
                result.update(driver_status=row["status"], verified=False, success=False, error=str(exc)[:240],
                              stopped_step=index, not_started_steps=list(range(index + 1, len(parts) + 1)))
            if row["status"] != "completed" and ":" not in result["error"]:
                result["error"] += ": 조작을 반복하지 말고 원 작업과 화면을 확인하세요."
            row.update(observation=observation, observation_sha256=self.driver.fingerprint(observation),
                       delivery=self.delivery, observed_at=datetime.now(timezone.utc).isoformat())
            rows.append(row)
            self.journal.finish(row)
            if not result["success"]:
                break
        result["observed_at"] = rows[-1]["observed_at"]
        result["completed_steps"] = [r["step"] for r in rows if r["status"] == "completed"]
        return result
