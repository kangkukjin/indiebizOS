"""잠판정 — 폰의 5분 통신량과 사람이 말한 시각, 두 증인으로 잠든 구간을 가린다.

args(JSON stdin):
  polls    공유기가 정상 관측한 시각(초) 목록
  samples  [{t, b}] 그 시각 폰의 누적 송수신 바이트. 없는 시각 = 집 와이파이에 없음
  said     사람이 말을 건 시각(초) 목록. 내용은 받지 않는다
  now      판정 기준 시각(초). 이 뒤의 자료는 버린다
  use      both(기본) | phone | words — 한 증인만 썼을 때와 견주는 용도
  hold     지금 잠들었다고 말하기까지 조용함이 이어져야 할 분(기본 45)

결과: {잠:[{시작,끝,시간,구분}], 지금:{상태,근거,…}, 밤마다:[…]}
상태는 잠·지켜봄·깸·모름. 지켜봄(아직 hold 미만)과 모름(표본이 낡았거나 이력이 짧음)은 잠이 아니다.
hold 45는 2026-12-17~24 밤을 되돌려 본 값이다: 20분이면 잘못 끄기 4번, 45분이면 1번.
잠은 움직임이 아니라 '폰도 조용하고 말도 없음'으로 추정한 것이다. 의료 측정이 아니다.
"""
import bisect
import datetime as D
import json
import math
import sys

KST = D.timezone(D.timedelta(hours=9))
SLOT, GAP = 300, 480          # 관측 간격 5분, 이보다 벌어지면 공백
MIN_SLEEP = 40 * 60           # 이보다 짧은 조용함은 잠으로 치지 않는다
STAY, GO = math.log(1 - 1 / 36), math.log(1 / 36)   # 한 상태가 평균 3시간 간다


def text(t):
    return D.datetime.fromtimestamp(t, KST).strftime("%Y-%m-%d %H:%M")


def slots(polls, bytes_at):
    out = []
    for p, q in zip(polls, polls[1:]):
        if q - p > GAP:
            out.append((q, None))
        elif q not in bytes_at:
            out.append((q, "out"))
        elif p in bytes_at and bytes_at[q] >= bytes_at[p]:
            out.append((q, bytes_at[q] - bytes_at[p]))
        else:
            out.append((q, None))
    return out


def judge(sl, said):
    """두 상태(0 잠, 1 깸) 비터비. 말한 칸은 무조건 깸이다."""
    vals = sorted(v for _, v in sl if isinstance(v, int) and v > 0)
    base = math.log10(vals[len(vals) // 5]) if vals else 5.4   # 조용한 폰의 바닥 통신량

    def fit(t, v):
        if bisect.bisect_right(said, t) > bisect.bisect_right(said, t - SLOT):
            return -50.0, 0.0
        if v is None:
            return 0.0, 0.0
        if v == "out":
            return -6.0, 0.0
        x = math.log10(max(v, 1))
        g = lambda m, s: math.exp(-0.5 * ((x - m) / s) ** 2) / s / 2.507
        quiet = 0.85 * g(base + 0.05, 0.12) + 0.15 * g(base + 0.9, 0.6)
        busy = 0.3 * g(base + 0.05, 0.15) + 0.7 * g(base + 1.2, 0.8)
        return math.log(quiet + 1e-9), math.log(busy + 1e-9)

    score, back = [0.0, 0.0], []
    for t, v in sl:
        e, nxt, came = fit(t, v), [], []
        for k in (0, 1):
            c = [score[j] + (STAY if j == k else GO) for j in (0, 1)]
            j = c.index(max(c))
            nxt.append(c[j] + e[k])
            came.append(j)
        score = nxt
        back.append(came)
    k, states = score.index(max(score)), []
    for came in reversed(back):
        states.append(k)
        k = came[k]
    return states[::-1]


def runs(sl, states):
    out, start = [], None
    for (t, _), s in zip(sl, states):
        if s == 0 and start is None:
            start = t - SLOT
        if s == 1 and start is not None:
            out.append((start, t - SLOT))
            start = None
    if start is not None:
        out.append((start, sl[-1][0]))
    return [r for r in out if r[1] - r[0] >= MIN_SLEEP]


def silence(said, now):
    """말만 볼 때: 두 시간 반 넘는 침묵을 잠으로 친다."""
    pts = said + [now]
    return [(a, b) for a, b in zip(pts, pts[1:]) if b - a >= 9000]


def is_night(a, b):
    """00~06시와 한 시간 넘게 겹치면 밤잠."""
    day = D.datetime.fromtimestamp(a, KST).replace(hour=0, minute=0, second=0)
    for add in (0, 1):
        lo = (day + D.timedelta(days=add)).timestamp()
        if min(b, lo + 21600) - max(a, lo) >= 3600:
            return True
    return False


def work(args):
    now = int(args["now"])
    use = args.get("use") or "both"
    hold = float(args.get("hold") or 45)
    if use not in ("both", "phone", "words"):
        raise ValueError("use 는 both·phone·words 중 하나입니다.")
    polls = sorted({int(t) for t in args["polls"] if int(t) <= now})
    bytes_at = {int(r["t"]): int(r["b"]) for r in args["samples"] if int(r["t"]) <= now}
    said = sorted({int(t) for t in args["said"] if int(t) <= now})
    if len(polls) < 2:
        raise ValueError("공유기 관측이 없습니다. 공유기 자동 기록이 켜져 있는지 확인하세요.")
    said = [s for s in said if s >= polls[0]]
    sl = slots(polls, bytes_at)
    states = judge(sl, [] if use == "phone" else said)
    found = silence(said, now) if use == "words" else runs(sl, states)
    rows = [{"시작": text(a), "끝": text(b), "시간": round((b - a) / 3600, 1),
             "구분": "밤잠" if is_night(a, b) else "낮·저녁(약한 추정)"} for a, b in found]
    nights = {}
    for (a, b), r in zip(found, rows):
        if r["구분"] == "밤잠":
            key = text(b)[:10]
            n = nights.setdefault(key, {"일어난날": key, "잠든때": r["시작"][11:], "일어난때": "", "잔시간": 0, "토막": 0})
            n["일어난때"], n["토막"] = r["끝"][11:], n["토막"] + 1
            n["잔시간"] = round(n["잔시간"] + (b - a) / 3600, 1)

    age = now - polls[-1]
    last_said = round((now - said[-1]) / 60) if said else None
    quiet = 0
    for s in reversed(states):
        if s:
            break
        quiet += 1
    if use == "words":
        state = "잠" if said and now - said[-1] >= hold * 60 else "깸"
        why = "말만 본 판정"
    elif age > 2 * GAP:
        state, why = "모름", f"공유기 표본이 {age // 60}분 전 것입니다."
    elif len(sl) < 72:
        state, why = "모름", "공유기 이력이 여섯 시간에 못 미칩니다."
    elif said and use == "both" and now - said[-1] <= SLOT:
        state, why = "깸", "방금 말했습니다."
    elif quiet * 5 >= hold:
        state, why = "잠", f"조용한 상태가 {quiet * 5}분째입니다."
    elif quiet:
        state, why = "지켜봄", f"조용한 상태가 {quiet * 5}분째지만 {hold:.0f}분이 안 됐습니다."
    elif sl[-1][1] == "out":
        state, why = "깸", "폰이 집 와이파이에 없어 잠으로 보지 않습니다."
    else:
        state, why = "깸", "최근에 폰을 쓰거나 말한 흔적이 있습니다."
    return {"success": True, "잠": rows, "밤마다": list(nights.values()),
            "지금": {"기준": text(now), "상태": state, "근거": why, "마지막말_분전": last_said,
                   "표본나이_분": age // 60},
            "자료": {"처음": text(polls[0]), "끝": text(polls[-1]), "관측": len(polls), "말": len(said), "증인": use}}


if __name__ == "__main__":
    try:
        print(json.dumps(work(json.load(sys.stdin)), ensure_ascii=False))
    except (KeyError, ValueError, TypeError) as e:
        print(json.dumps({"success": False, "error": f"잠판정: {e}"}, ensure_ascii=False))
        sys.exit(1)
