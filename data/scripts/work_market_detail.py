"""일감 공고 한 건씩의 상세를 읽는다. 위시켓은 공개 상세 화면, 나라장터는 입찰공고정보서비스.

목록 표본(일감공고수집)에 없는 것 — 지원자 수와 모집 상태, 계약·낙찰 방법, 업종(면허) 제한, 참가 가능 지역,
첨부 문서 이름 — 을 한 번에 낸다. track:true면 공고마다 날짜별 관측을 쌓아 지난 관측과 함께 돌려준다.
"""
import json
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
import boot_paths  # noqa: E402,F401
from common.auth_manager import get_auth_query_params  # noqa: E402
from common.datagokr_catalog import permission_error  # noqa: E402
from file_script import atomic_json  # noqa: E402

KST = ZoneInfo("Asia/Seoul")
BIDS = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02/"
WATCH = ROOT / "outputs" / "money_reports" / "samples" / "detail"
MAX_NOTICES = 8          # 한 번에 읽는 공고 수. 위시켓은 요청 사이 5초(robots.txt Crawl-delay).
WISHKET_URL = re.compile(r"https://(?:project|www)\.wishket\.com/project/(\d+)/?")
BID_NO = re.compile(r"(R\d{2}BK\d{8})(?:-(\d{3}))?")


def match(pattern, text, group=1):
    found = re.search(pattern, text)
    return found[group].strip() if found else ""


def wishket(url):
    number = WISHKET_URL.search(url)[1]
    response = requests.get(f"https://project.wishket.com/project/{number}/", timeout=15)
    if response.status_code == 404:
        return {"source": "위시켓", "id": number, "url": url, "status": "열리지 않음(404)"}
    response.raise_for_status()
    doc = BeautifulSoup(response.content, "html.parser")
    text = doc.get_text(" ", strip=True)
    title = doc.find("title")
    head = re.search(r"([가-힣][가-힣 ]{1,7})\s+(외주|기간제)\s+등록일자\s+(\d{4}\.\d\d\.\d\d)", text)
    applicants = match(r"지원자\s+([\d,]+)", text)
    row = {
        "source": "위시켓", "id": number, "url": f"https://project.wishket.com/project/{number}/",
        "title": (title.get_text() if title else "").split("· 위시켓")[0].strip(),
        "status": head[1].strip() if head else "", "kind": head[2] if head else "",
        "posted": head[3] if head else "",
        "deadline": match(r"모집 마감일:\s*(\d{4}\.\d\d\.\d\d)", text),
        "applicants": int(applicants.replace(",", "")) if applicants else None,
        "price_text": match(r"예상 금액\s+([\d,]+원(?:\s*/\s*월)?)", text),
        "period": match(r"예상 기간\s+(\d+\s*일)", text),
        "start": match(r"(?:근무 시작일|예상 시작일)\s+(.{2,40}?)\s+(?:예상 기간|핵심 과업|근무 위치|수행)", text),
        "location": match(r"근무 위치\s+(.{2,30}?)\s+(?:로그인|회원가입|예상|핵심)", text),
        # 로그인 없이 보이는 업무 내용 앞부분. 나머지 절은 hidden에 이름만 남는다.
        "body": match(r"프로젝트 업무 내용\s+(.*?)\s+로그인하고 업무 내용을", text)[:1500],
        "hidden": sorted(set(re.findall(r"로그인하고 ([가-힣·\s]{2,16}?)[을를] 확인하세요", text))),
    }
    if not head:
        row["warning"] = "모집 상태 줄을 찾지 못함 — 화면 구조가 바뀌었을 수 있음"
    return row


def api(auth, operation, **params):
    response = requests.get(BIDS + operation, params={**auth, "type": "json", "numOfRows": 100, "pageNo": 1, **params},
                            timeout=30)
    if response.status_code in (401, 403):
        raise ValueError(permission_error(BIDS + operation, response.status_code))
    if response.status_code != 200:
        raise ValueError(f"나라장터 API HTTP {response.status_code}")
    envelope = response.json().get("response")
    if not envelope or str(envelope.get("header", {}).get("resultCode")) not in {"00", "0"}:
        raise ValueError(f"나라장터 API 서비스 오류 ({operation})")
    items = envelope["body"].get("items") or []
    return items.get("item", []) if isinstance(items, dict) else items


def money(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def g2b(auth, reference):
    number = BID_NO.search(reference)[1]
    rows = api(auth, "getBidPblancListInfoServc02", inqryDiv=2, bidNtceNo=number)
    if not rows:
        return {"source": "나라장터", "id": number, "status": "용역 공고 목록에 없음(물품·공사이거나 번호 확인 필요)"}
    bid = max(rows, key=lambda r: str(r.get("bidNtceOrd")))
    # 면허 제한·참가 가능 지역은 등록 시각 구간으로만 조회된다. 지역 쪽은 번호 조건이 듣지 않아 여기서 거른다.
    licenses, regions, notes = [], [], []
    try:
        at = datetime.strptime(bid["rgstDt"], "%Y-%m-%d %H:%M:%S")
        window = {"inqryDiv": 1, "inqryBgnDt": (at - timedelta(minutes=1)).strftime("%Y%m%d%H%M"),
                  "inqryEndDt": (at + timedelta(minutes=1)).strftime("%Y%m%d%H%M"), "bidNtceNo": number}
        licenses = [r["lcnsLmtNm"] for r in api(auth, "getBidPblancListInfoLicenseLimit02", **window)
                    if r.get("bidNtceNo") == number and r.get("bidNtceOrd") == bid["bidNtceOrd"]]
        regions = [r["prtcptPsblRgnNm"] for r in api(auth, "getBidPblancListInfoPrtcptPsblRgn02", **window)
                   if r.get("bidNtceNo") == number and r.get("bidNtceOrd") == bid["bidNtceOrd"]]
    except (KeyError, ValueError, requests.RequestException) as exc:
        notes.append(f"면허 제한·참가 지역 조회 실패 ({type(exc).__name__})")
    deadline = bid.get("bidClseDt") or ""
    kind = str(bid.get("ntceKindNm") or "")
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    status = "취소" if "취소" in kind else "마감 지남" if deadline and deadline <= now else "입찰 전·진행"
    price = money(bid.get("presmptPrce"))
    row = {
        "source": "나라장터", "id": number, "bid_no": f"{number}-{bid['bidNtceOrd']}",
        "url": bid.get("bidNtceDtlUrl") or bid.get("bidNtceUrl"),
        "title": bid["bidNtceNm"], "agency": bid.get("dminsttNm") or bid.get("ntceInsttNm"),
        "status": status, "kind": kind, "re_notice": bid.get("reNtceYn") == "Y",
        "category": str(bid.get("pubPrcrmntLrgClsfcNm") or "").strip(),
        "category_mid": str(bid.get("pubPrcrmntMidClsfcNm") or "").strip(),
        "category_detail": str(bid.get("pubPrcrmntClsfcNm") or "").strip(),
        "posted": bid.get("bidNtceDt"), "bid_begin": bid.get("bidBeginDt"), "deadline": deadline,
        "qualification_deadline": bid.get("bidQlfctRgstDt"), "opening": bid.get("opengDt"),
        "price": price, "price_text": f"추정가격 {price:,}원(부가세 제외)" if price else "",
        "budget": money(bid.get("asignBdgtAmt")),
        "contract_method": bid.get("cntrctCnclsMthdNm"), "award_method": bid.get("sucsfbidMthdNm"),
        "bid_method": bid.get("bidMethdNm"), "joint": bid.get("cmmnSpldmdMethdNm"),
        "license_limited": bid.get("indstrytyLmtYn") == "Y", "licenses": licenses,
        "regions": regions, "region_basis": bid.get("rgnLmtBidLocplcJdgmBssNm") if regions else "",
        "performance_limited": bid.get("arsltCmptYn") == "Y", "designated": bid.get("dsgntCmptYn") == "Y",
        "attachments": [{"name": bid[f"ntceSpecFileNm{i}"], "url": bid.get(f"ntceSpecDocUrl{i}")}
                        for i in range(1, 11) if bid.get(f"ntceSpecFileNm{i}")],
    }
    if notes:
        row["warning"] = "; ".join(notes)
    return row


def remember(row, today):
    """공고마다 날짜별 관측 한 줄. 같은 날 다시 읽으면 그날 줄을 바꾼다."""
    WATCH.mkdir(parents=True, exist_ok=True)
    path = WATCH / f"{'wishket' if row['source'] == '위시켓' else 'g2b'}_{row['id']}.json"
    seen = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    keys = ("status", "applicants", "deadline", "price_text", "kind", "bid_no")
    seen = [s for s in seen if s["date"] != today] + [{"date": today, **{k: row[k] for k in keys if row.get(k) not in (None, "")}}]
    atomic_json(path, seen)
    row["seen"] = seen


def run(args):
    refs = [str(r) for key in ("urls", "bid_nos", "notices") for r in (args.get(key) or [])
            if isinstance(args.get(key), (list, tuple))]
    for key in ("url", "bid_no"):
        if args.get(key):
            refs.append(str(args[key]))
    if not refs:
        return {"success": False, "error": "urls(위시켓 공고 주소) 또는 bid_nos(나라장터 공고번호)를 주세요", "items": []}
    warnings = []
    if len(refs) > MAX_NOTICES:
        warnings.append(f"{len(refs)}건 가운데 앞의 {MAX_NOTICES}건만 읽음")
        refs = refs[:MAX_NOTICES]
    auth, items, fetched_wishket = None, [], 0
    today = datetime.now(KST).date().isoformat()
    for ref in refs:
        try:
            if WISHKET_URL.search(ref):
                if fetched_wishket:
                    time.sleep(5)
                fetched_wishket += 1
                row = wishket(ref)
            elif BID_NO.search(ref):
                auth = auth or get_auth_query_params("data_go_kr")
                if not auth:
                    raise ValueError("공공데이터포털 키 미설정")
                row = g2b(auth, ref)
            else:
                row = {"source": "", "id": ref, "status": "알 수 없는 주소·번호(위시켓 공고 주소나 R..BK.. 공고번호만 읽음)"}
        except (requests.RequestException, ValueError, KeyError) as exc:
            reason = str(exc) if type(exc) is ValueError else type(exc).__name__
            row = {"source": "", "id": ref, "status": f"읽지 못함 ({reason})"}
        if args.get("track") and row.get("title"):
            remember(row, today)
        items.append(row)
    return {"success": any(r.get("title") for r in items), "observed_at": datetime.now(KST).isoformat(),
            "warnings": warnings, "items": items}


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    try:
        print(json.dumps(run(json.loads(sys.stdin.read() or "{}")), ensure_ascii=False))
    except (ValueError, OSError) as exc:
        print(json.dumps({"success": False, "error": f"{type(exc).__name__}: {exc}", "items": []}, ensure_ascii=False))
        sys.exit(1)
