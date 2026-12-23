"""HTML뽑기 — HTML 을 해석해 요소·표·글·링크를 행으로 준다(BeautifulSoup, 네트워크 없음).

args(JSON stdin):
  html: HTML 글  |  path: HTML 파일 — 둘 중 하나
  op: select(기본) selector 에 맞는 요소마다 {tag, text, html, attrs, cut}
      tables       표마다 {caption, columns, rows, merged}. columns 는 thead 행 또는 칸이 전부 th 인 첫 행이고
                   없으면 []. merged:true 는 합친 칸(colspan·rowspan)이 있어 행마다 칸 수가 다를 수 있다는 뜻
      text         문서(selector 를 주면 그 요소들)의 글. script·style·template·주석은 빠진다 → {text}
      links        href 가 있는 a 마다 {text, href}
  selector: CSS 선택자. select 는 필수, 나머지는 그 안에서만 찾는다
  attrs: select 에서 가져올 속성 이름 목록(없는 속성은 null). 생략 = 가진 속성 전부
  sep: 태그로 나뉜 글 조각 사이에 넣을 글. 기본 " "(붙이려면 "")
  limit: 앞에서 몇 개만. total 은 자르기 전 개수
  max_chars: html·속성 값 하나의 글자 상한. 기본은 자르지 않는다(html 을 다시 넘겨 더 뜯을 수 있게).
             주면 자르고, 자른 칸의 이름을 그 행의 cut 에 적는다
문자 참조(&amp; &#x27; 등)는 풀어서 준다(html 칸은 원문 꼴).
"""
import sys
import warnings

from bs4 import BeautifulSoup, UnicodeDammit, XMLParsedAsHTMLWarning
from bs4.builder import ParserRejectedMarkup

from script_text_input import InputError, resolve, run

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)


def _markup(args) -> str:
    if "path" not in args:
        return args["html"]
    raw = resolve(args["path"]).read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = UnicodeDammit(raw, is_html=True).unicode_markup
        if text is None:
            raise InputError("path: 글자 부호화를 알아낼 수 없습니다.") from None
        return text


def _scopes(doc, args):
    if "selector" not in args:
        return [doc]
    try:
        return doc.select(args["selector"])
    except Exception as e:  # noqa: BLE001 — soupsieve 문법 오류
        raise InputError(f"selector: CSS 선택자를 읽을 수 없습니다: {e}") from None


def _within(doc, args, name, **attrs):
    """selector 에 맞는 요소 자신과 그 안의 name 태그. 겹친 선택에서도 한 번씩, 문서 순서로."""
    found = doc.find_all(name, **attrs)
    if "selector" not in args:
        return found
    scopes = {id(s) for s in _scopes(doc, args)}
    return [t for t in found if id(t) in scopes or any(id(p) in scopes for p in t.parents)]


def _element(tag, args, sep):
    top = args.get("max_chars")
    names = args.get("attrs")
    row = {"tag": tag.name, "text": tag.get_text(sep, strip=True), "html": str(tag), "attrs": {}, "cut": []}
    for name in (tag.attrs if names is None else names):
        value = tag.get(name)
        row["attrs"][name] = " ".join(value) if isinstance(value, list) else value
    if top is not None:
        if len(row["html"]) > top:
            row["html"] = row["html"][:top]
            row["cut"].append("html")
        for name, value in row["attrs"].items():
            if value is not None and len(value) > top:
                row["attrs"][name] = value[:top]
                row["cut"].append(name)
    return row


def _table(table, sep):
    # 안에 든 다른 표의 행·칸은 그 표의 것이다.
    rows = [r for r in table.find_all("tr") if r.find_parent("table") is table]
    cells = [[c for c in r.find_all(["th", "td"]) if c.find_parent("tr") is r] for r in rows]
    head = bool(rows) and (rows[0].find_parent("thead") is not None
                           and rows[0].find_parent("thead").find_parent("table") is table
                           or bool(cells[0]) and all(c.name == "th" for c in cells[0]))
    texts = [[c.get_text(sep, strip=True) for c in r] for r in cells]
    caption = table.find("caption")
    if caption is not None and caption.find_parent("table") is not table:
        caption = None
    return {
        "caption": caption.get_text(sep, strip=True) if caption is not None else None,
        "columns": texts[0] if head else [],
        "rows": texts[1:] if head else texts,
        "merged": any(str(c.get(k, "1")).strip() not in ("", "1") for r in cells for c in r
                      for k in ("colspan", "rowspan")),
    }


def work(args):
    if ("html" in args) == ("path" in args):
        raise InputError("html(글)과 path(파일) 중 하나를 주세요.")
    op, sep = args.get("op", "select"), args.get("sep", " ")
    if op not in ("select", "tables", "text", "links"):
        raise InputError("op 는 select·tables·text·links 입니다.")
    if op == "select" and "selector" not in args:
        raise InputError('select 에는 selector(CSS 선택자)가 필요합니다. 예: selector:"h2, h3"')
    try:
        # lxml: 닫는 태그를 생략한 표·목록(<tr><td>1<td>2)을 브라우저처럼 형제로 읽는다. html.parser 는 겹쳐 넣는다.
        doc = BeautifulSoup(_markup(args), "lxml")
    except ParserRejectedMarkup as e:
        raise InputError(f"HTML 로 읽을 수 없습니다: {e}") from None
    if op == "text":
        scopes = _scopes(doc, args)
        return {"text": "\n".join(s.get_text(sep, strip=True) for s in scopes), "total": len(scopes)}
    if op == "select":
        found = _scopes(doc, args)
    elif op == "tables":
        found = _within(doc, args, "table")
    else:
        found = _within(doc, args, "a", href=True)
    picked = found[:args["limit"]] if "limit" in args else found
    if op == "select":
        items = [_element(t, args, sep) for t in picked]
    elif op == "tables":
        items = [_table(t, sep) for t in picked]
    else:
        items = [{"text": t.get_text(sep, strip=True), "href": t["href"]} for t in picked]
    return {"items": items, "total": len(found)}


if __name__ == "__main__":
    sys.exit(run(work))
