"""감독 조언의 예약·발송·확인. 수신 확인이 없는 전송은 다시 넣지 않는다."""
import os


def valid(c, item):
    return (os.environ.get("INDIEBIZ_LIVE_ADVICE") != "0" and not c.finalizing
            and not c.cancelled() and c.conditions_valid(item["conditions"]))


def settle(c, ident, state, **fields):
    with c.lock:
        item = c.advice_reservations.pop(ident, None)
        if not item:
            return False
        key = item["key"]
        if state == "released":
            if not item["sent"] and valid(c, item) and key not in c._language_advice:
                c._language_advice[key] = item
            else:
                state = "uncertain" if item["sent"] else "invalid"
        c.log("instruction." + state, role="harness", instruction_id=ident, **fields)
        return True


def enqueue(c, key, item):
    with c.lock:
        for old_key, old in list(c._language_advice.items()):
            if old.get("topic") == item["topic"]:
                del c._language_advice[old_key]
                c.log("instruction.invalid", role="harness", instruction_id=old["id"], reason="superseded")
        for ident, old in list(c.advice_reservations.items()):
            if old.get("topic") == item["topic"] and not old["sent"]:
                settle(c, ident, "invalid", reason="superseded")
        c._language_advice[key] = item


def reserve(c, route):
    with c.lock:
        while c._language_advice:
            key, item = c._language_advice.popitem(last=False)
            ident = item["id"]
            if not valid(c, item):
                c.log("instruction.invalid", role="harness", instruction_id=ident, reason="conditions_changed")
                continue
            changes = item.get("changes")
            item.update(sent=False, key=key)
            c.advice_reservations[ident] = item
            c.log("instruction.reserved", role="harness", instruction_id=ident, route=route)
            return {"id": ident, "source": "supervisor", "advisory_only": True,
                    "instruction": "[감독 조언 · 사용자 조건 안에서 실행자가 선택] " + item["text"]
                                   + (changes() if changes else "")}


def submit(c, ident):
    with c.lock:
        item = c.advice_reservations.get(ident)
        if not item or item["sent"]:
            return False
        if not valid(c, item):
            settle(c, ident, "invalid", reason="conditions_changed")
            return False
        item["sent"] = True
        if item.get("issue"):
            c.sent_advice.add(item["issue"])
        return True


def direct(c, attached):
    with c.lock:
        notice = reserve(c, "attached" if attached else "direct")
        if notice and submit(c, notice["id"]):
            settle(c, notice["id"], "delivered", instruction=notice)
            if not attached:
                c._delivered.append(notice["id"])
            return notice


def join(c, issue):
    """동기 응답이 같은 대기 조언을 대체한다. 제출 뒤에는 조언을 중복 반환하지 않는다."""
    with c.lock:
        c._language_advice.pop(issue, None)
        for ident, item in list(c.advice_reservations.items()):
            if item.get("issue") == issue and not item["sent"]:
                settle(c, ident, "invalid", reason="synchronous_result")
        return issue not in c.sent_advice


def close(c):
    with c.lock:
        for item in c._language_advice.values():
            c.log("instruction.invalid", role="harness", instruction_id=item["id"], reason="closed")
        c._language_advice.clear()
        for ident, item in list(c.advice_reservations.items()):
            settle(c, ident, "uncertain" if item["sent"] else "invalid", reason="closed")
