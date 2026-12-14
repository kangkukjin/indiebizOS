"""긴 답변의 논점과 읽은 구간을 맞춘다. 모델에는 실제로 이어진 원문만 제공한다."""
from collections import Counter
from dataclasses import replace
import math
import re

from clue_events import encode
from clue_index import terms
from clue_reading import GAP, redact, safe

MAX_CALLS = 5
MAX_SOURCES = 10
MAX_SECTION = 8000


def spread(values, count):
    if len(values) <= count:
        return values
    return [values[round(i * (len(values) - 1) / (count - 1))] for i in range(count)]


def sections(text, *, long_answer=False):
    """단락과 제목을 우선한다. 중간 문장을 자를 때는 인용 길이만큼 겹친다."""
    if len(text) <= 4200 and not long_answer:
        return [text]
    if len(text) > MAX_CALLS * MAX_SECTION:
        # 아주 긴 보고서도 앞·뒤에 치우치지 않게, 빈 구간을 연결하지 않고 표본을 낸다.
        step = (len(text) - MAX_SECTION) / (MAX_CALLS - 1)
        return [text[round(i * step):round(i * step) + MAX_SECTION] for i in range(MAX_CALLS)]
    result = []
    start = 0
    while start < len(text):
        slots = MAX_CALLS - len(result)
        remain = len(text) - start
        size = min(MAX_SECTION, max(3000, math.ceil(remain / slots) + 480))
        if size < remain <= size + 480:
            size = min(MAX_SECTION, remain)
        if remain <= size:
            result.append(text[start:])
            break
        floor = max(start + size // 2, len(text) - MAX_SECTION * (slots - 1))
        end = start + size
        for sep in ("\n# ", "\n## ", "\n\n", "\n", ". "):
            boundary = text.rfind(sep, floor, end)
            if boundary >= floor:
                end = boundary + 1
                break
        result.append(text[start:end])
        start = max(floor, end - 120) if end == start + size else end
    return result


def _labels(text):
    # 번역해도 남는 모델명·규격·판본을 찾는다. 한글 조사에 붙은 영문도 분리한다.
    return set(re.findall(r"[a-z][a-z0-9]*(?:[.-][a-z0-9]+)*|\d+(?:\.\d+)+", text.casefold()))


def _tokens(text):
    words, pairs = terms(text)
    return {t for t in words | pairs | _labels(text) if len(t) > 1} | set(re.findall(r"\d{2,}", text))


def research_rows(rows, answer, limit):
    """긴 조사에서는 자료마다 답변과 맞는 읽기 영수증을 먼저 확인한다."""
    if len(rows) <= limit:
        return rows
    query = _tokens(answer)
    ranked = sorted(rows, key=lambda r: -len(query & _tokens(r["quote"])))
    seen = Counter()
    ordered = []
    for row in ranked:
        seen[row["source_id"]] += 1
        ordered.append((seen[row["source_id"]], row))
    return [row for _, row in sorted(ordered, key=lambda pair: pair[0])]


def _windows(passages):
    for passage in passages:
        for body in (passage.text, *passage.extra):
            # 먼저 가리고 분할한다. 창 끝에서 전화번호·주소가 잘려 일부만 남지 않도록 한다.
            clean = redact(body)
            if safe(clean):
                yield from _blocks(passage, clean)


def _blocks(passage, body):
    for offset in range(0, len(body), 1320):
        text = body[offset:offset + 1500]
        if len(text.replace(GAP, '').strip()) >= 24:
            yield replace(passage, text=text, extra=())
        if offset + 1500 >= len(body):
            break


def reading_batches(passages, answer, *, long_answer=False):
    """한 자료의 반복보다 다른 소주제와 출처를 우선한다. 순서가 근거의 번호다."""
    windows = list(_windows(passages))
    if not windows:
        return
    if len(windows) <= MAX_SOURCES:
        for section in sections(answer, long_answer=long_answer):
            yield windows, section
        return
    vocabulary = _tokens(answer)
    words = [_tokens(w.text) & vocabulary for w in windows]
    freq = Counter(word for group in words for word in group)
    weights = {w: round(100 * math.log1p(len(words) / n)) * (3 if w.isdecimal() else 1) for w, n in freq.items()}
    for section in sections(answer, long_answer=long_answer):
        # 한 주제가 긴 답변을 독점하지 않도록 소제목·문단별로 후보를 먼저 하나씩 확보한다.
        parts = [p for p in re.split(r"(?m)(?=^#{1,6} )", section) if p.strip()]
        if len(parts) < 2:
            paragraphs = [p for p in section.splitlines() if len(p.strip()) >= 60]
            parts = paragraphs if len(paragraphs) >= 3 else [section[i:i+650] for i in range(0, len(section), 650)]
        selected = []
        sources = set()

        def best(part):
            query = _tokens(part)
            return [sum(weights[t] for t in group & query) for group in words]

        # 한국어 보고서와 외국어 원문은 음절이 거의 겹치지 않는다. 같은 문단의 영문 이름·판본이
        # 여럿 일치하는 본문을 먼저 확보하되, 나머지 논점에도 절반 이상의 자리를 남긴다.
        matches = {}
        for part in parts:
            if not re.search("[가-힣]", part):
                continue
            labels = {t for t in _labels(re.sub(r"^\[[A-Z]+\]", "", part)) if len(t) >= 3}
            if len(labels) < 2:
                continue
            scores = [(len(group & labels), sum(weights[t] for t in group & labels), -i)
                      for i, group in enumerate(words) if windows[i].coverage in ("full", "partial")]
            count, score, index = max(scores, default=(0, 0, 0))
            if count >= 2:
                matches[-index] = max(matches.get(-index, 0), score)
        for i in sorted(matches, key=matches.get, reverse=True)[:MAX_SOURCES // 2]:
            selected.append(i)
            sources.add(windows[i].document)

        runners = []
        for part in spread(parts, MAX_SOURCES - len(selected)):
            scores = best(part)
            candidates = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)
            top = candidates[0]
            other = next((i for i in candidates if windows[i].document != windows[top].document), None)
            if other is not None and scores[other]:
                runners.append((scores[other], other))
            if scores[top] and top not in selected:
                selected.append(top)
                sources.add(windows[top].document)
        scores = best(section)
        # 표의 행마다 서로 다른 도구·사례가 있으면 긴 본문에 묻히지 않게 이름으로도 찾는다.
        labels = re.findall(r"(?m)^\|\s*\[([^]\n]{4,50})\](?:\(|\[…중략…\])", section)
        for label in spread(labels, MAX_SOURCES):
            hit = next((i for i, w in enumerate(windows) if label in w.text), None)
            if hit is not None and hit not in selected and len(selected) < MAX_SOURCES - 2:
                selected.append(hit)
                sources.add(windows[hit].document)
        # 긴 보조 문서 사이에서도 각 영상의 관련 자막 한 구간을 먼저 확보한다.
        for i in sorted(range(len(scores)), key=scores.__getitem__, reverse=True):
            if len(selected) >= MAX_SOURCES:
                break
            if windows[i].coverage == "transcript" and windows[i].document not in sources:
                selected.append(i)
                sources.add(windows[i].document)
        for score, i in sorted(runners, reverse=True):
            if len(selected) >= MAX_SOURCES:
                break
            if i not in selected:
                selected.append(i)
                sources.add(windows[i].document)
        ranked = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)
        for distinct in (True, False):
            for i in ranked:
                if len(selected) == MAX_SOURCES:
                    break
                if i not in selected and (not distinct or windows[i].document not in sources):
                    selected.append(i)
                    sources.add(windows[i].document)
        yield [windows[i] for i in selected], section


def merge_batches(batches):
    """각 구간의 지역 전제 번호를 다시 매긴다. 같은 근거를 두 번 센 판단은 만들지 않는다."""
    facts, judgments, numbers, seen = [], [], {}, set()
    for local, conclusions in batches:
        mapping = []
        for fact in local:
            key = (fact["source"], fact["text"], fact["scope"])
            if key not in numbers:
                numbers[key] = len(facts)
                facts.append(fact)
            mapping.append(numbers[key])
        for entry, indexes in conclusions:
            parents = list(dict.fromkeys(mapping[i] for i in indexes))
            key = encode([entry, sorted(parents)])
            if key not in seen:
                judgments.append((entry, parents))
                seen.add(key)
    return facts, judgments
