"""수집 관용구의 결정론적 URL 정리·본문 검색·결과 취합."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import boot_paths  # noqa: E402,F401
from ibl_honesty import truncation_evidence  # noqa: E402


def decode(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            detail = value if value.startswith("$") and len(value) < 80 else type(value).__name__
            raise ValueError(f"JSON 통화 대신 해소되지 않은 입력: {detail}") from exc
    return value


def rows(value):
    value = decode(value)
    if isinstance(value, dict):
        if value.get("success") is False or value.get("error"):
            raise ValueError("실패한 입력을 수집 자료로 사용할 수 없습니다.")
        value = value.get("items")
        if isinstance(value, dict) and isinstance(value.get("items"), list):
            raise ValueError("items 안에 봉투가 한 번 더 들어 있습니다. 봉투나 행 목록을 그대로 넘기세요.")
    if not isinstance(value, list) or any(not isinstance(r, dict) for r in value):
        raise ValueError("items 행 목록이 필요합니다.")
    return value


def integer(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name}은 0 이상의 정수여야 합니다.")
    return value


def selection_markers(result, total, selected):
    """의도한 선택을 원천 절단과 구별한다. 기존 원천 표지는 지우지 않는다."""
    markers = list(truncation_evidence(result).get("truncations", []))
    if selected < total:
        markers.append({"scope": "selection", "total": total,
                        "selected": selected, "omitted": total - selected})
        result["truncated"] = True
    if markers:
        result["truncations"] = markers


def url_candidates(value):
    """주소 문자열은 url 행과 같은 후보다. 하나·목록·봉투의 items 모두 같은 규칙으로 받는다."""
    if isinstance(value, str) and value.strip().startswith(("http://", "https://")):
        return [{"url": value.strip()}]
    value = decode(value)
    wrap = lambda items: [{"url": row} if isinstance(row, str) else row for row in items]
    if isinstance(value, list):
        return wrap(value)
    if isinstance(value, dict) and isinstance(value.get("items"), list):
        return {**value, "items": wrap(value["items"])}
    return value


def urls(args):
    """URL은 주소 문자열 그대로 비교한다. 일반 텍스트의 느슨한 동등성을 쓰지 않는다."""
    original = url_candidates(args["source"])
    source = rows(original)
    seen, unique, failures, ordered = set(), [], [], []
    for row in source:
        if row.get("_error"):
            failures.append(row)
            ordered.append(row)
            continue
        url = row.get("url")
        if not isinstance(url, str) or not url.strip():
            raise ValueError("수집 후보에는 비어 있지 않은 url이 필요합니다.")
        if url not in seen:
            seen.add(url)
            unique.append(row)
            ordered.append(row)
    out = dict(original) if isinstance(original, dict) else {}
    out.pop("text", None)
    out.update(items=ordered, count=len(ordered), total=len(ordered))
    out["error_count"] = max(out.get("error_count") or 0, len(failures))
    if out["error_count"]:
        out["partial"] = True
    if "limit" not in args:
        return out
    limit = integer(args["limit"], "개수")
    chosen = unique[:limit]
    selection_markers(out, len(unique), len(chosen))
    out.update(items=chosen, count=len(chosen), total=len(chosen),
               source_error_items=failures,
               selection_info={"source_count": len(source), "unique_urls": len(unique),
                               "duplicates": len(source) - len(failures) - len(unique),
                               "selected": len(chosen), "omitted_by_limit": len(unique) - len(chosen)})
    return {**out, "collection": out}


def finish(args):
    selection = decode(args["selection"])
    result = decode(args["result"])
    rows(result)
    # each의 크롤 실패·원문 잘림 신고와 상류 검색의 실패·잘림을 함께 보존.
    out = {k: v for k, v in result.items() if v is not None}
    out["items"] = uniform_rows(rows(result) + selection.get("source_error_items", []))
    out["count"] = len(out["items"])
    out["total"] = len(out["items"])
    # 원천 실패 행을 붙이면서 새 크롤의 error_count=0을 그대로 두면
    # 하류가 부분 실패를 정상 수집으로 오해한다. 두 단계의 실패를 합산한다.
    source_errors = max(selection.get("error_count") or 0,
                        len(selection.get("source_error_items", [])))
    crawl_errors = max(result.get("error_count") or 0,
                       sum(bool(row.get("_error")) for row in rows(result)))
    out["error_count"] = source_errors + crawl_errors
    if out["error_count"] or selection.get("partial") or result.get("partial"):
        out["partial"] = True
    out.update(selection_info=selection["selection_info"],
               source_markers={k: v for k, v in selection.items()
                               if k not in ("items", "selection_info", "success", "count", "total")},
               truncated=bool(result.get("truncated") or selection.get("truncated")))
    # source_markers는 현재 판본의 정직 표지 탐색 경로가 아니다. 최상위에도 명시한다.
    markers = []
    for origin in (selection, result):
        markers.extend(truncation_evidence(origin).get("truncations", []))
    if markers:
        out["truncations"] = markers
    return out


def match_context(args):
    """본문 문맥 선택은 값 연산이다. 구판 IBL 프로그램을 실행하지 않는다."""
    from common.row_conditions import _match
    from common.pkg_utils import load_sibling
    package = Path(__file__).resolve().parents[1] / 'packages/installed/tools/data-ops'
    context_module = load_sibling(str(package / 'handler.py'), 'dataops_filter_context')
    source = decode(args['source'])
    records = rows(source)
    context = integer(args.get('context', 0), '문맥')
    limit = integer(args['limit'], '개수')
    where = {'field': 'text', 'op': 'matches', 'value': args['pattern']}
    # Validate even empty input; malformed patterns must not become empty success.
    _match({'text': ''}, where)
    kept, info = context_module.select_context(records, where,
        {'before': context, 'after': context, 'by': 'url', 'limit': limit}, _match)
    # 일반 표 변환과 같은 출구를 쓴다. 선택 전 text/table을 남기면
    # 발췌 30행 옆에 PDF 전문이 붙고 자료실에 JSON 전체가 다시 색인된다.
    handler = load_sibling(str(package / 'handler.py'), 'handler')
    envelope = handler._emit_items(source, kept, population=True)
    envelope['match_info'] = info
    if info['omitted_matches']:
        envelope['truncations'] = list(envelope.get('truncations') or []) + [{
            'scope': 'selection', 'source': 'filter.context', 'unit': 'matches',
            'retained': info['selected_matches'], 'total': info['total_matches']}]
    return envelope


# 길이를 준 훑기의 페이지 행이 갖는 열. 읽은 주소가 하나도 없을 때도 실패 행이 이 열을 갖는다.
HEAD_COLUMNS = ('page_title', 'text', 'chars', 'clipped', 'source_path')


def uniform_rows(items, failed=None, known=()):
    """한 결과의 행은 같은 열을 갖는다. 실패 행은 본문 열이 null 이고 `_error`에 사유가 있으며,
    성공 행은 `_error`가 null 이다. 성패는 `_error`가 null 인지로 가른다.

    행 모양이 둘이면 열 선택이 소수 쪽 행에서 멈춘다. `_error`가 실패 행에만 있던 때는 첫 성공 행에서
    (11-30~12-08, 15건), 본문 열이 성공 행에만 있던 때는 첫 실패 행에서(12-09~12-10, 4건) 멈췄고,
    그때마다 이미 읽은 성공 행까지 버렸다. 이 결과의 행을 가르지 않고 다루는 쓰임이 대부분이다
    (12-08~12-10 57건 중 36건).
    실패 행의 본문은 값이 없을 뿐 열은 있으므로 `has($행,"text")`는 실패 행도 통과시킨다.
    읽은 주소가 하나도 없으면(known 도 없으면) 채울 열을 알 수 없어 실패 행은 제 열만 갖는다.
    """
    failed = failed or (lambda row: bool(row.get('_error')))
    columns = []
    for row in items:
        if failed(row):
            continue
        for key in row:
            if key != '_error' and key not in columns:
                columns.append(key)
    columns += [key for key in known if key not in columns]
    out = []
    for row in items:
        if not failed(row):
            out.append(row if '_error' in row else {**row, '_error': None})
            continue
        filled = {key: row.get(key) for key in columns}
        filled.update((key, value) for key, value in row.items() if key != '_error')
        filled['_error'] = row.get('_error')
        out.append(filled)
    return out


def collect_values(args):
    """명시적으로 수집한 행 결과를 펼친다. 실행·재시도·구문 해석은 하지 않는다."""
    collected = rows(args['results'])
    head = integer(args['head'], '길이') if args.get('head') is not None else 0
    clipped_pages = 0
    items, failures, markers, displays, row_markers = [], [], [], [], []
    renamed = {}
    for row in collected:
        origin = row.get('source') or {}
        keep = {key: origin[key] for key in args.get('keep', []) if key in origin}
        if row.get('ok') is not True:
            failure = {**keep, '_error': row.get('error')}
            items.append(failure)
            failures.append(failure)
            continue
        value = row['value']
        if isinstance(value, list):
            children = value
        elif isinstance(value, dict) and isinstance(value.get('items'), list):
            children = value['items']
            markers.extend(truncation_evidence(value).get('truncations', []))
            if head and isinstance(value.get('text'), str):
                # 페이지 훑기: 문단 행 대신 페이지당 한 행. 전문은 source_path의 저장본에 남는다.
                text = value['text']
                clipped_pages += len(text) > head
                children = [dict(zip(HEAD_COLUMNS, (
                    value.get('title') or '', text[:head], len(text), len(text) > head,
                    (value.get('source_ref') or {}).get('path'))))]
        else:
            # 읽기·심사처럼 Record를 반환하는 생산자는 행 하나로 보존한다.
            children = [value]
        from ibl_honesty import markers_of
        if isinstance(value, dict):
            honesty = markers_of(value)
            if honesty:
                row_markers.append({'row': len(displays) + 1, 'markers': honesty})
        displays.append(value.get('_display') if isinstance(value, dict) and isinstance(value.get('items'), list) and not head else None)
        for child in children:
            if not isinstance(child, dict):
                raise ValueError('수집 결과의 행은 Record여야 합니다.')
            merged = dict(keep)
            for key, value in child.items():
                target = key
                while target in merged:
                    target += '_2'
                if target != key:
                    renamed[key] = target
                merged[target] = value
            items.append(merged)
    lean = {id(row) for row in failures}   # errors 에는 사유와 출처만 남긴다
    items = uniform_rows(items, failed=lambda row: id(row) in lean, known=HEAD_COLUMNS if head else ())
    out = {'items': items, 'count': len(items), 'total': len(items),
           'error_count': len(failures), 'errors': failures,
           'ok_count': len(collected) - len(failures),
           'rows_requested': len(collected), 'rows_processed': len(collected),
           'partial': bool(failures)}
    if clipped_pages:
        # 호출자가 고른 길이다. 원천 잘림과 구별되도록 selection으로 표시한다.
        markers.append({'scope': 'selection', 'source': 'collect.head', 'unit': 'chars',
                        'retained': head, 'clipped_rows': clipped_pages})
    if markers:
        out.update(truncated=True, truncations=markers)
    from common.currency import collected_item_display
    display = collected_item_display(displays)
    if display:
        out['_display'] = display
    if row_markers:
        out['row_honesty'] = row_markers
    if renamed:
        out['collect_renamed'] = renamed
    return out


def run(args):
    return {"urls": urls,
            "finish": finish, "match": match_context,
            "collect": collect_values}[args["op"]](args)


if __name__ == "__main__":
    try:
        print(json.dumps(run(json.load(sys.stdin)), ensure_ascii=False, allow_nan=False))
    except (KeyError, ValueError, TypeError) as exc:
        print(json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False))
        sys.exit(1)
