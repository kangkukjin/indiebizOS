"""system_essentials 오피스/문서 op 층 (2026-07-18 모듈화 — 1500줄 규칙)

handler.py 에서 verbatim 이동: fill(PDF 폼/DOCX 자리표시자)·read_pdf/read_docx/
read_xlsx·spreadsheet(xlsx 산출) 분기 몸통 + 전용 헬퍼(_fill_pdf/_fill_docx/_truthy).
handler 가 real-estate 선례(load_module spec-load)로 붙여 위임한다.
_get_path 는 여기가 정의처 — handler 가 별칭으로 재수출(다른 분기도 계속 사용).
"""
from common.currency import bounded_selection
import os
import re
import json
from runtime_utils import expand_body_path  # 경로 펼침 단일 해소점 (~workspace/·~)
from pathlib import Path

def _get_path(tool_input: dict) -> str:
    """file_path, path, target 중 사용 가능한 경로 반환 ('~' 홈 디렉토리 확장).
    expanduser 는 '~' 없는 절대/상대 경로엔 무영향이라 기존 동작은 불변이다.
    ('~/...' 가 project_path 아래로 잘못 붙어 파일을 못 찾던 버그 방지 — read/write/edit 공통)"""
    raw = tool_input.get("file_path") or tool_input.get("path") or tool_input.get("target") or ""
    return expand_body_path(raw) if raw else raw


def _pdf_gap_note(missing, pages):
    """글을 못 읽은 쪽이 섞인 PDF 의 안내. 거절문은 앞 200자만 보이므로 바로 쓸 수 있는 꼴을 먼저 적는다."""
    gone, runs = set(missing), []
    for page in sorted(set(pages) - gone):
        if runs and page == runs[-1][1] + 1:
            runs[-1][1] = page
        else:
            runs.append([page, page])
    spec = ",".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)
    # 범위가 길면 잘린 채 보여 틀린 인자가 된다 — 그때는 쪽을 고르지 않아도 되는 길만 말한다.
    ways = ([f'읽힌 쪽만: pages:"{spec}"'] if spec and len(spec) <= 60 else []) + [
        "읽힌 만큼 그대로: [try]{…}[catch]{ return $error.partial.text }"]
    listed = ", ".join(map(str, missing[:12])) + (" …" if len(missing) > 12 else "")
    return (f"PDF {len(missing)}쪽은 글을 확정하지 못했습니다. " + " / ".join(ways)
            + f". 해당 쪽: {listed}(OCR 상태는 ocr_pages, 빈 쪽인지는 미확인)")


def _truthy(v) -> bool:
    """체크박스 값 해석 — bool 또는 흔한 참 표기 문자열."""
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("true", "yes", "on", "1", "y", "checked", "x", "v", "✓", "예", "네")


_CJK_ORDERINGS = ("Korea1", "Japan1", "GB1", "CNS1")


def _declare_latin_widths(doc, first_xref: int = 1) -> int:
    """채우면서 생긴 비내장 CJK 대체 글꼴에 ASCII 구간(CID 1~94)의 반각 폭을 적는다.

    한글 등이 든 칸 값은 내장되지 않은 CID 글꼴(예: /Batang)로 외형이 만들어지는데,
    폭 선언(/W·/DW)이 없어 그 글꼴로 찍히는 빈칸·기호까지 전각(1000)으로 벌어진다
    (52회차 L52-4: "도자기   물레   입문", "< 공방>"). 네 Adobe CJK 글리프 집합 모두
    CID 1~94 가 ASCII 비례폭 구간이므로 반각 500 을 선언한다 — 보는 프로그램이 달라도
    같은 간격으로 그려진다(MuPDF·PDFKit 실측). 폭이 이미 적힌 글꼴·내장 글꼴은 건드리지 않는다."""
    changed = 0
    for xref in range(max(1, first_xref), doc.xref_length()):
        try:
            if doc.xref_get_key(xref, "Subtype")[1] not in ("/CIDFontType0", "/CIDFontType2"):
                continue
            if doc.xref_get_key(xref, "W")[0] != "null" or doc.xref_get_key(xref, "DW")[0] != "null":
                continue
            if doc.xref_get_key(xref, "CIDSystemInfo/Ordering")[1].strip("()") not in _CJK_ORDERINGS:
                continue
            descriptor = doc.xref_get_key(xref, "FontDescriptor")
            if descriptor[0] == "xref":
                fd = int(descriptor[1].split()[0])
                if any(doc.xref_get_key(fd, k)[0] != "null" for k in ("FontFile", "FontFile2", "FontFile3")):
                    continue
            doc.xref_set_key(xref, "W", "[1 94 500]")
            changed += 1
        except Exception:
            continue  # 글꼴 객체가 아닌 xref — 폭 선언은 덤이라 채우기를 막지 않는다
    return changed


def _fill_pdf(path: Path, data: dict, output: str, flatten: bool) -> dict:
    """PDF 폼 채우기 — PyMuPDF widget. data 없으면 필드 목록 반환(introspection)."""
    import fitz  # PyMuPDF
    doc = fitz.open(str(path))
    try:
        # --- introspection: 채울 수 있는 필드 열거 ---
        if not data:
            fields = []
            for page in doc:
                for w in (page.widgets() or []):
                    t = w.field_type_string
                    f = {"name": w.field_name, "type": t, "value": w.field_value}
                    if t in ("CheckBox", "RadioButton"):
                        try:
                            f["states"] = w.button_states()
                        except Exception:
                            pass
                    if t in ("ComboBox", "ListBox"):
                        f["options"] = list(getattr(w, "choice_values", None) or [])
                    fields.append(f)
            return {"success": True, "mode": "fields", "format": "pdf",
                    "items": fields, "count": len(fields), "path": str(path)}

        # --- fill ---
        filled, seen, remaining = [], set(), []
        first_new_xref = doc.xref_length()
        for page in doc:
            for w in (page.widgets() or []):
                name = w.field_name
                if name not in data:
                    # 값을 받지 못했고 지금도 빈 글자·선택 칸 — 응답에 남은 자리로 알린다(L52-1 과 같은 계약).
                    if (w.field_type_string in ("Text", "ComboBox", "ListBox")
                            and not str(w.field_value or "").strip() and name not in remaining):
                        remaining.append(name)
                    continue
                val = data[name]
                t = w.field_type_string
                if t == "CheckBox":
                    w.field_value = _truthy(val)
                else:
                    w.field_value = str(val)
                w.update()
                filled.append(name)
                seen.add(name)
        unmatched = [k for k in data if k not in seen]
        _declare_latin_widths(doc, first_new_xref)
        if flatten and hasattr(doc, "bake"):
            doc.bake()  # 폼 필드를 정적 내용으로 구움 → 제출용(수정 불가)
        # PyMuPDF는 열려 있는 원본에 직접 덮어쓸 수 없다 — output==template(제자리 채우기)이면
        # 임시 파일에 저장 후 교체.
        if os.path.abspath(output) == os.path.abspath(str(path)):
            tmp = output + ".tmp"
            doc.save(tmp, garbage=3, deflate=True)
            doc.close()
            os.replace(tmp, output)
            return {"success": True, "path": os.path.abspath(output), "format": "pdf",
                    "filled": filled, "unmatched": unmatched, "remaining": remaining,
                    "flattened": bool(flatten)}
        doc.save(output, garbage=3, deflate=True)
        return {"success": True, "path": os.path.abspath(output), "format": "pdf",
                "filled": filled, "unmatched": unmatched, "remaining": remaining,
                    "flattened": bool(flatten)}
    finally:
        if not getattr(doc, "is_closed", False):
            doc.close()


def _set_para_text(paragraph, text: str) -> None:
    """문단 텍스트를 통째로 교체 — 첫 run 에 넣고 나머지 run 은 비운다.
    (run 으로 자리를 찾지 못하는 문단의 대비책 — 하이퍼링크 안의 자리표시자 등)"""
    runs = paragraph.runs
    if runs:
        runs[0].text = text
        for r in runs[1:]:
            r.text = ""
    else:
        paragraph.add_run(text)


_PLACEHOLDER = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


def _docx_paragraphs(doc):
    """(자리, 문단) 을 문서 전체에서 낸다 — 본문·표(중첩)·글상자, 그리고 구역마다의
    머리글·바닥글(첫 쪽·짝수 쪽 변형 포함). 52회차 L52-1: 바닥글의 자리표시자는
    채우기도 조회도 보지 않아 "다 채웠다"는 응답 뒤에 그대로 남았다.
    앞 구역에 이어진(linked) 머리글·바닥글은 건드리지 않는다 — 읽기만으로 빈 정의가 생긴다."""
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph
    def walk(where, container, element):
        for el in element.iter(qn("w:p")):
            yield where, Paragraph(el, container)

    yield from walk("body", doc, doc.element.body)
    seen_parts = set()
    for section in doc.sections:
        for where, names in (("header", ("header", "first_page_header", "even_page_header")),
                             ("footer", ("footer", "first_page_footer", "even_page_footer"))):
            for name in names:
                part = getattr(section, name, None)
                if part is None or part.is_linked_to_previous:
                    continue
                partname = str(part.part.partname)   # 여러 구역이 같은 머리글 파트를 가리킬 수 있다
                if partname in seen_parts:
                    continue
                seen_parts.add(partname)
                yield from walk(where, part, part._element)


def _replace_placeholders(paragraph, data: dict) -> list:
    """문단 안의 {{자리}} 를 값으로 바꾸고 바꾼 이름을 돌려준다.

    자리표시자가 걸친 run 만 고친다 — 값은 이름이 시작하는 run 에 넣어 그 글자 모양
    (굵게 등)을 잇고, 문단의 다른 run 은 그대로 둔다. (전에는 문단 전체를 첫 run 에
    몰아넣어 문단 안의 굵은 글씨·글꼴이 모두 사라졌다.)"""
    whole = paragraph.text
    wanted = [m.group(1).strip() for m in _PLACEHOLDER.finditer(whole) if m.group(1).strip() in data]
    if not wanted:
        return []
    runs = paragraph.runs
    texts = [r.text for r in runs]
    joined = "".join(texts)
    matches = [m for m in _PLACEHOLDER.finditer(joined) if m.group(1).strip() in data]
    if len(matches) != len(wanted):
        # run 밖(하이퍼링크 등)에 자리표시자가 있다 — 문단 단위 치환으로 물러난다.
        _set_para_text(paragraph, _PLACEHOLDER.sub(
            lambda m: str(data.get(m.group(1).strip(), m.group(0))), whole))
        return wanted
    starts, pos = [], 0
    for t in texts:
        starts.append(pos)
        pos += len(t)

    original = list(texts)

    def run_at(offset):
        for i in range(len(texts) - 1, -1, -1):
            if starts[i] <= offset and original[i]:
                return i
        return 0

    for m in reversed(matches):
        value = str(data[m.group(1).strip()])
        first, last, home = run_at(m.start()), run_at(m.end() - 1), run_at(m.start(1))
        head = texts[first][:m.start() - starts[first]]
        # 뒤에서부터 바꾸므로 각 run 의 앞부분은 아직 원문 그대로다 — 왼쪽 기준으로 자른다.
        tail = texts[last][m.end() - starts[last]:]
        for i in range(first, last + 1):
            texts[i] = ""
        if first == last:
            texts[first] = head + value + tail
        else:
            texts[first], texts[last] = head, tail
            if home == first:
                texts[first] = head + value
            elif home == last:
                texts[last] = value + tail
            else:
                texts[home] = value
    for run, before, after in zip(runs, original, texts):
        if before != after:
            run.text = after
    return wanted


def _fill_docx(path: Path, data: dict, output: str) -> dict:
    """DOCX {{자리표시자}} 치환. data 없으면 자리표시자 이름 목록 반환."""
    from docx import Document as DocxDocument
    doc = DocxDocument(str(path))

    def _placeholders():
        found = {}
        for where, p in _docx_paragraphs(doc):
            for m in _PLACEHOLDER.finditer(p.text):
                spots = found.setdefault(m.group(1).strip(), [])
                if where not in spots:
                    spots.append(where)
        return found

    # --- introspection ---
    if not data:
        found = _placeholders()
        return {"success": True, "mode": "fields", "format": "docx",
                "items": [{"name": k, "type": "text", "where": found[k]} for k in sorted(found)],
                "count": len(found), "path": str(path)}

    # --- fill ---
    filled = set()
    for _where, p in _docx_paragraphs(doc):
        if "{{" not in p.text:
            continue
        filled.update(_replace_placeholders(p, data))
    unmatched = [k for k in data if k not in filled]
    left = _placeholders()
    doc.save(output)
    res = {"success": True, "path": os.path.abspath(output), "format": "docx",
           "filled": sorted(filled), "unmatched": unmatched,
           "remaining": [{"name": k, "where": left[k]} for k in sorted(left)]}
    if left:
        res["warning"] = ("값을 받지 못해 그대로 남은 자리가 있습니다: " + ", ".join(sorted(left))
                          + " — data 에 값을 주거나, 남겨도 되는 자리인지 확인하세요.")
    return res


def fill_op(tool_input: dict, project_path: str) -> str:
    # 양식 채우기 — read 의 짝(문서→문서). PDF 폼 / DOCX 자리표시자.
    raw_path = _get_path(tool_input)
    if not raw_path:
        return json.dumps({"success": False, "error": "템플릿 경로(path)가 지정되지 않았습니다."}, ensure_ascii=False)
    tpl = Path(raw_path)
    if not tpl.is_absolute():
        tpl = Path(project_path) / tpl
    if not tpl.exists():
        return json.dumps({"success": False, "error": f"템플릿을 찾을 수 없습니다: {tpl}"}, ensure_ascii=False)

    data = tool_input.get("data") or {}
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            return json.dumps({"success": False, "error": "data 는 필드→값 매핑(JSON 객체)이어야 합니다."}, ensure_ascii=False)
    flatten = _truthy(tool_input.get("flatten", False))

    ext = tpl.suffix.lower().lstrip(".")

    # 출력 경로 — data 있을 때만 필요. 생략 시 원본 옆 _filled.
    out_raw = tool_input.get("output") or tool_input.get("output_path")
    if out_raw:
        out_raw = expand_body_path(out_raw)   # 템플릿(_get_path)과 같은 해소점(73회차 B73-6 밭)
        out = out_raw if os.path.isabs(out_raw) else os.path.join(project_path, out_raw)
    else:
        out = str(tpl.with_name(f"{tpl.stem}_filled{tpl.suffix}"))
    try:
        from output_publish import publish_file, collision_policy
        policy = collision_policy(tool_input.get('if_exists'), 'overwrite')
        def generate(destination):
            if ext == "pdf":
                result = _fill_pdf(tpl, data, str(destination), flatten)
            elif ext in ("docx", "doc"):
                result = _fill_docx(tpl, data, str(destination))
            else:
                raise ValueError(f"채우기를 지원하지 않는 형식입니다: .{ext} (지원: pdf, docx)")
            if not result.get('success'):
                raise ValueError(result.get('error') or '양식 채우기 실패')
            return result
        if data:
            res, receipt = publish_file(out, generate, if_exists=policy)
            if not receipt['replaced_existing']:
                receipt.pop('replaced_existing')  # 기존 fill 응답은 실제 교체 때만 이 표지를 낸다.
            res.update(receipt)
        else:
            res = generate(out)
    except Exception as e:  # noqa: BLE001
        return json.dumps({"success": False, "error": f"양식 채우기 중 문제가 발생했습니다: {str(e)}"}, ensure_ascii=False)
    return json.dumps(res, ensure_ascii=False)


def read_pdf(tool_input: dict, project_path: str) -> str:
    import fitz  # PyMuPDF
    file_path = _get_path(tool_input)  # path 별칭 수용(read 일관성)
    pages = tool_input.get("pages")

    if not file_path:
        return json.dumps({"success": False, "error": "file_path가 제공되지 않았습니다."}, ensure_ascii=False)

    path = Path(file_path)
    if not path.is_absolute():
        path = Path(project_path) / path

    if not path.exists():
        return json.dumps({"success": False, "error": f"파일을 찾을 수 없습니다: {path}"}, ensure_ascii=False)

    doc = None
    try:
        doc = fitz.open(str(path))
        metadata = doc.metadata
        total_pages = doc.page_count
        if total_pages == 0:
            return json.dumps({"success": False, "error_type": "corrupt", "path": str(path),
                               "error": "PDF에 읽을 페이지가 없습니다(0쪽). 손상 여부를 확인하세요."},
                              ensure_ascii=False)

        from importlib.util import spec_from_file_location, module_from_spec
        spec = spec_from_file_location("fs_read_range", Path(__file__).with_name("fs_read_range.py"))
        ranges = module_from_spec(spec)
        spec.loader.exec_module(ranges)
        target_pages = ranges.pdf_page_indices(pages, total_pages)

        page_texts, page_text_chars, no_text_pages, pdf_blocks = [], [], [], []
        ocr_pages, incomplete_pages = [], []
        ocr_enabled = _truthy(tool_input.get('ocr', True))
        ocr_spec = spec_from_file_location('essentials_pdf_ocr', Path(__file__).with_name('essentials_pdf_ocr.py'))
        ocr = module_from_spec(ocr_spec)
        ocr_spec.loader.exec_module(ocr)
        for pno in target_pages:
            page = doc.load_page(pno)
            text = page.get_text()
            source = 'native'
            if not text.strip() and ocr_enabled:
                recognition = ocr.recognize_page(page)
                text = recognition['text']
                source = 'ocr'
                ocr_pages.append({'page': pno + 1, **{k: v for k, v in recognition.items() if k != 'text'}})
                if recognition['status'] != 'recognized':
                    incomplete_pages.append(pno + 1)
            elif not text.strip():
                incomplete_pages.append(pno + 1)
            page_texts.append(text)
            chars = len(text.strip())
            page_text_chars.append({"page": pno + 1, "chars": chars})
            if not chars:
                no_text_pages.append(pno + 1)
            for para in text.split("\n\n"):
                if para.strip():
                    pdf_blocks.append({"type": "paragraph", "text": para.strip(), "page": pno + 1, "source": source})
        extracted_text = "\n".join(page_texts)

        # tables: true — 표 추출(ep951 실증: "PDF를 수기로 엑셀에 옮기는" 노동의 어휘화).
        # PyMuPDF find_tables 로 전 대상 페이지의 표를 뽑아, 가장 큰 표를 table{columns,rows}
        # 통화로(read_xlsx 계약과 동일 — >> spreadsheet/filter 로 흐름), 나머지는 tables 목록에.
        # ★한계: 실선 표 기준. 선 없는 표·스캔 이미지 PDF(OCR 필요)는 못 잡을 수 있다(sheet.md).
        pdf_tables = []
        if _truthy(tool_input.get("tables")):
            for pno in target_pages:
                page = doc.load_page(pno)
                try:
                    found = page.find_tables()
                except Exception:
                    continue
                for t in getattr(found, "tables", []) or []:
                    rows = t.extract() or []
                    rows = [["" if c is None else str(c).strip() for c in r] for r in rows]
                    rows = [r for r in rows if any(r)]
                    if rows:
                        pdf_tables.append({"page": pno + 1, "columns": rows[0], "rows": rows[1:]})

        doc.close()

        res = {
            "success": True,
            "metadata": metadata,
            "total_pages": total_pages,
            "extracted_pages_count": len(list(target_pages)),
            "text": extracted_text,
            "blocks": pdf_blocks,
            "page_text_chars": page_text_chars,
            "no_text_pages": no_text_pages,
            "source_complete": not incomplete_pages,
            "ocr_pages": ocr_pages,
            "incomplete_pages": incomplete_pages,
        }
        if incomplete_pages:
            res['warning'] = _pdf_gap_note(incomplete_pages, [p + 1 for p in target_pages])
        if _truthy(tool_input.get("tables")):
            res["tables_found"] = len(pdf_tables)
            if pdf_tables:
                # 가장 큰 표 = 대표 table 통화 (read_xlsx 와 같은 계약 — 파이프로 흐름)
                main = max(pdf_tables, key=lambda t: len(t["rows"]) * max(1, len(t["columns"])))
                res["table"] = {"columns": main["columns"], "rows": main["rows"]}
                res["tables"] = pdf_tables
            else:
                res["note"] = "표를 찾지 못했습니다 — 실선 없는 표나 스캔 이미지 PDF 일 수 있습니다. OCR 본문에서 표 구조는 추출하지 않습니다."
        return json.dumps(res, ensure_ascii=False)

    except (fitz.FileDataError, fitz.EmptyFileError) as e:
        return json.dumps({"success": False, "error_type": "corrupt", "path": str(path),
                           "error": f"PDF 파싱 실패: {str(e)}"}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"success": False, "error": f"PDF를 읽는 중 문제가 발생했습니다: {str(e)}"}, ensure_ascii=False)
    finally:
        if doc is not None and not doc.is_closed:
            doc.close()


def read_docx(tool_input: dict, project_path: str) -> str:
    from docx import Document as DocxDocument
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    import zipfile

    file_path = _get_path(tool_input)
    extract_images = tool_input.get("extract_images", False)

    # 명시적 부분 읽기만 선택한다. 모델 표시 예산은 결과 표시 경계가 소유한다.
    # 블록 = 문단(p) 또는 표(tbl) 하나
    try:
        offset = max(0, int(tool_input.get("offset", 0) or 0))
    except (TypeError, ValueError):
        offset = 0
    limit_raw = tool_input.get("limit")
    try:
        limit = int(limit_raw) if limit_raw is not None else None
    except (TypeError, ValueError):
        limit = None
    try:
        max_blocks = int(tool_input.get("max_blocks") or 0)
    except (TypeError, ValueError):
        max_blocks = 0

    if not file_path:
        return json.dumps({"success": False, "error": "file_path가 제공되지 않았습니다."}, ensure_ascii=False)

    path = Path(file_path)
    if not path.is_absolute():
        path = Path(project_path) / path

    if not path.exists():
        return json.dumps({"success": False, "error": f"파일을 찾을 수 없습니다: {path}"}, ensure_ascii=False)

    try:
        doc = DocxDocument(str(path))

        # --- 이미지 추출 ---
        images_info = []
        images_dir = None
        if extract_images:
            # ZIP에서 word/media/ 추출
            with zipfile.ZipFile(str(path), 'r') as zf:
                media_files = [n for n in zf.namelist() if n.startswith("word/media/")]
                if media_files:
                    images_dir = Path(__import__("tempfile").mkdtemp(prefix="indiebiz-read-images-"))
                    images_dir.mkdir(exist_ok=True)
                    for mf in media_files:
                        img_name = os.path.basename(mf)
                        img_data = zf.read(mf)
                        img_path = images_dir / img_name
                        with open(img_path, 'wb') as f:
                            f.write(img_data)
                        images_info.append({
                            "name": img_name,
                            "saved_path": str(img_path),
                            "size": len(img_data),
                        })

        # --- 이미지-문단 관계 매핑 ---
        # relationship ID → 이미지 파일명 매핑
        rid_to_image = {}
        try:
            for rel in doc.part.rels.values():
                if "image" in rel.reltype:
                    rid_to_image[rel.rId] = os.path.basename(rel.target_ref)
        except Exception:
            pass

        # --- 텍스트 추출 (이미지 위치 마커 포함) ---
        from docx.oxml.ns import qn
        extracted_parts = []
        # === 공유 통화 문서 IR blocks (비파괴 ADD) ===
        # 단락→{type:paragraph,text}, Heading 스타일→{type:heading,level,text},
        # 표→{type:table,columns,rows}. read(보고서.docx) >> document{pdf} 포맷변환용.
        blocks = []
        para_index = 0

        def _heading_level(el):
            # w:pPr/w:pStyle 의 val 이 Heading N / 제목 N 이면 레벨 반환, 아니면 None
            try:
                ppr = el.find(qn('w:pPr'))
                if ppr is None:
                    return None
                pstyle = ppr.find(qn('w:pStyle'))
                if pstyle is None:
                    return None
                val = (pstyle.get(qn('w:val')) or "")
            except Exception:
                return None
            low = val.lower()
            # "Heading1", "Heading 1", "Title", "제목 1" 등 흡수
            if low in ("title",) or "title" in low:
                return 1
            m = re.search(r'(\d+)', val)
            if "heading" in low or "제목" in val:
                if m:
                    return min(6, max(1, int(m.group(1))))
                return 1
            return None

        for element in doc.element.body:
            tag = element.tag.split('}')[-1] if '}' in element.tag else element.tag

            if tag == 'p':  # 문단
                para_text = element.text or ""
                # 하위 요소에서 텍스트 수집
                runs_text = []
                for run in element.iter(qn('w:r')):
                    for t in run.iter(qn('w:t')):
                        if t.text:
                            runs_text.append(t.text)
                full_text = ''.join(runs_text) if runs_text else para_text

                # 인라인 이미지 탐지
                for drawing in element.iter(qn('w:drawing')):
                    for blip in drawing.iter(qn('a:blip')):
                        embed_id = blip.get(qn('r:embed'))
                        if embed_id and embed_id in rid_to_image:
                            img_name = rid_to_image[embed_id]
                            full_text += f"\n[이미지: {img_name}]"

                if full_text.strip():
                    txt = full_text.strip()
                    extracted_parts.append(txt)
                    level = _heading_level(element)
                    if level is not None:
                        blocks.append({"type": "heading", "level": level, "text": txt})
                    else:
                        blocks.append({"type": "paragraph", "text": txt})
                para_index += 1

            elif tag == 'tbl':  # 표
                table_lines = ["[표 시작]"]
                tbl_rows = []
                for row in element.iter(qn('w:tr')):
                    cells = []
                    for cell in row.iter(qn('w:tc')):
                        cell_texts = []
                        for p in cell.iter(qn('w:p')):
                            t_parts = []
                            for t in p.iter(qn('w:t')):
                                if t.text:
                                    t_parts.append(t.text)
                            cell_texts.append(''.join(t_parts))
                        cells.append(' '.join(cell_texts))
                    table_lines.append(" | ".join(cells))
                    tbl_rows.append(cells)
                table_lines.append("[표 끝]")
                extracted_parts.append('\n'.join(table_lines))
                # 표 블록: 첫 행을 columns, 나머지를 rows (길이 정규화)
                if tbl_rows:
                    tcols = tbl_rows[0]
                    ncol = len(tcols)
                    tbody = []
                    for r in tbl_rows[1:]:
                        rr = list(r)
                        if len(rr) < ncol:
                            rr += [""] * (ncol - len(rr))
                        elif len(rr) > ncol:
                            rr = rr[:ncol]
                        tbody.append(rr)
                    blocks.append({"type": "table", "columns": tcols, "rows": tbody})

        # --- 부분 읽기 슬라이싱 ---
        total_blocks = len(extracted_parts)

        # 적용 한계 결정: 명시적 limit > max_blocks, 생략하면 전체
        # max_blocks=0이면 무제한
        if limit is not None and limit >= 0:
            effective_limit = limit
        elif max_blocks > 0:
            effective_limit = max_blocks
        else:
            effective_limit = None  # 무제한

        start = min(offset, total_blocks)
        if effective_limit is None:
            end = total_blocks
        else:
            end = min(start + effective_limit, total_blocks)

        sliced = extracted_parts[start:end]
        returned_blocks = len(sliced)
        truncated = end < total_blocks

        text = '\n\n'.join(sliced)

        metadata = {
            "filename": path.name,
            "total_paragraphs": len(doc.paragraphs),
            "total_tables": len(doc.tables),
            "total_images": len(images_info),
            "total_blocks": total_blocks,
            "offset": start,
            "returned_blocks": returned_blocks,
            "truncated": truncated,  # truncation-scope: bounded — bounded_selection에서 원 요청·실효 상한·반환 건수를 대조; 기본값·미충족은 source
        }
        if truncated:
            metadata["next_offset"] = end
            metadata["hint"] = f"전체 {total_blocks}블록 중 {start}~{end-1}만 반환됨. 다음 호출에 offset={end}로 이어 읽기."
        if images_dir:
            metadata["images_dir"] = str(images_dir)

        res = {
            "success": True,
            "metadata": metadata,
            "text": text,
            **bounded_selection(tool_input.get("limit") if limit is not None and limit >= 0 else tool_input.get("max_blocks"),
                                effective_limit, returned_blocks, truncated, reason="blocks"),
        }
        # 문서 IR blocks 통화 (비파괴 ADD) — 전체 문서 구조.
        # 부분 읽기로 text가 잘려도 blocks 자체는 문서 IR이라 전체 제공.
        if blocks:
            res["blocks"] = blocks
        if images_info:
            res["images"] = images_info
        # 머리글·바닥글은 본문 text·blocks 에 섞지 않고 따로 싣는다(쪽 번호류 잡음 방지) — 있을 때만.
        margins = []
        for where, p in _docx_paragraphs(doc):
            if where != "body" and p.text.strip():
                margins.append({"where": where, "text": p.text})
        if margins:
            res["header_footer"] = margins

        return json.dumps(res, ensure_ascii=False)

    except Exception as e:
        return json.dumps({"success": False, "error": f"DOCX를 읽는 중 문제가 발생했습니다: {str(e)}"}, ensure_ascii=False)


def _open_legacy_xls(path):
    """xlrd를 기존 읽기 전용 시트 인터페이스에 맞춘다. 중간 변환 파일은 만들지 않는다."""
    import xlrd
    book = xlrd.open_workbook(str(path), on_demand=True)

    class Sheet:
        def __init__(self, sheet):
            self.sheet = sheet
            self.max_row, self.max_column = sheet.nrows, sheet.ncols

        def iter_rows(self, values_only=True):
            for i in range(self.max_row):
                row = []
                for cell in self.sheet.row(i):
                    value = cell.value
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        value = xlrd.xldate.xldate_as_datetime(value, book.datemode)
                    elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        value = bool(value)
                    elif cell.ctype == xlrd.XL_CELL_ERROR:
                        value = xlrd.error_text_from_code.get(value, f"#ERROR:{value}")
                    elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        value = None
                    row.append(value)
                yield tuple(row)

    class Workbook:
        sheetnames = book.sheet_names()

        def __getitem__(self, name):
            return Sheet(book.sheet_by_name(name))

        def close(self):
            book.release_resources()

    return Workbook()


def read_xlsx(tool_input: dict, project_path: str) -> str:
    import openpyxl

    file_path = _get_path(tool_input)
    sheet_name = tool_input.get("sheet")  # 특정 시트만 (생략 시 전체)
    from common.value_semantics import integer_value
    requested_rows = tool_input.get("max_rows")
    max_rows = 0 if requested_rows is None else integer_value(requested_rows)
    if max_rows is None or max_rows < 0:
        return json.dumps({"success": False, "error": "max_rows는 0 이상의 정수입니다(0·생략=전체)."},
                          ensure_ascii=False)

    if not file_path:
        return json.dumps({"success": False, "error": "file_path가 제공되지 않았습니다."}, ensure_ascii=False)

    path = Path(file_path)
    if not path.is_absolute():
        path = Path(project_path) / path
    if not path.exists():
        return json.dumps({"success": False, "error": f"파일을 찾을 수 없습니다: {path}"}, ensure_ascii=False)

    wb = _wb_raw = None
    try:
        # read_only=True(대용량 안전), data_only=True(수식 대신 계산값)
        legacy = path.suffix.lower() == ".xls"
        wb = _open_legacy_xls(path) if legacy else openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        # 수식 보완 로드: data_only=True는 '엑셀이 계산해 캐시한 값'을 읽으므로, 프로그램이
        # 만들어 엑셀이 연 적 없는 파일은 수식 셀이 None(빈칸)으로 조용히 나온다(ep951 실측
        # — 금액·합계가 소리 없이 유실돼 파이프라인에 틀린 데이터가 흐름). 캐시가 없는
        # 수식 셀만 수식 원문("=SUM(...)")으로 정직하게 표시한다. 캐시가 있으면 기존 그대로 값.
        try:
            _wb_raw = None if legacy else openpyxl.load_workbook(str(path), read_only=True, data_only=False)
        except Exception:
            _wb_raw = None

        def _merged_rows(sn):
            from itertools import zip_longest
            ws = wb[sn]
            raw_ws = _wb_raw[sn] if (_wb_raw is not None and sn in _wb_raw.sheetnames) else None
            if raw_ws is None:
                yield from ws.iter_rows(values_only=True)
                return
            raw_iter = raw_ws.iter_rows(values_only=True)
            for vals in ws.iter_rows(values_only=True):
                raws = next(raw_iter, None)
                if raws is None:
                    yield vals
                    continue
                yield tuple(
                    (r if (v is None and isinstance(r, str) and r.startswith("=")) else v)
                    for v, r in zip_longest(vals, raws)
                )

        all_sheets = list(wb.sheetnames)
        if sheet_name and sheet_name not in all_sheets:
            return json.dumps({"success": False, "error": f"시트가 없습니다: {sheet_name}",
                               "sheets": all_sheets}, ensure_ascii=False)
        targets = [sheet_name] if sheet_name else all_sheets

        parts = []
        truncations = []
        for sn in targets:
            if sn not in all_sheets:
                parts.append(f"### 시트: {sn} — 없음")
                continue
            ws = wb[sn]
            rows_text = []
            truncated = False
            for i, row in enumerate(_merged_rows(sn)):
                if max_rows and i >= max_rows:
                    truncated = True
                    break
                cells = ["" if c is None else str(c) for c in row]
                rows_text.append("\t".join(cells))
            header = f"### 시트: {sn} ({ws.max_row}행 × {ws.max_column}열)"
            if truncated:
                header += f" — 처음 {max_rows}행만 (max_rows로 조정)"
                truncations.append({"scope": "selection",
                                    "sheet": sn, "returned_rows": max_rows, "total_rows": ws.max_row})
            parts.append(header + "\n" + "\n".join(rows_text))

        # === 공유 통화 table {columns, rows} (비파괴 ADD) ===
        # 첫 행을 헤더로. 시트 미지정이면 가장 큰(셀 수 최대) 시트, 지정이면 그 시트.
        # read(데이터.xlsx) >> chart / spreadsheet 로 흐를 수 있게 함.
        def _num(v):
            # 가능하면 숫자로 — table 통화는 값이 숫자면 더 유용.
            # ★F53-3 (2026-09-02): 규칙의 주인은 common.currency.normalize_cell 한 벌(sheet find 와 공유).
            try:
                from common.currency import normalize_cell
                return normalize_cell(v, none="")
            except ImportError:
                if isinstance(v, (int, float)):
                    return v
                if isinstance(v, str):
                    s = v.strip().replace(",", "")
                    try:
                        return int(s)
                    except (ValueError, TypeError):
                        pass
                    try:
                        return float(s)
                    except (ValueError, TypeError):
                        pass
                return "" if v is None else v

        table = None
        if sheet_name and sheet_name in all_sheets:
            table_sheets = [sheet_name]
        else:
            # 가장 큰 시트 선택 (max_row * max_column)
            table_sheets = sorted(
                [sn for sn in all_sheets],
                key=lambda sn: (wb[sn].max_row or 0) * (wb[sn].max_column or 0),
                reverse=True,
            )[:1]
        if table_sheets:
            tsn = table_sheets[0]
            tws = wb[tsn]
            all_rows = []
            for i, row in enumerate(_merged_rows(tsn)):
                if max_rows and i >= max_rows:
                    break
                all_rows.append(list(row))
            if all_rows:
                columns = ["" if c is None else str(c) for c in all_rows[0]]
                body = []
                for r in all_rows[1:]:
                    # columns 길이에 맞춰 패딩/절단
                    cells = [_num(c) for c in r]
                    if len(cells) < len(columns):
                        cells += [""] * (len(columns) - len(cells))
                    elif len(cells) > len(columns):
                        cells = cells[:len(columns)]
                    body.append(cells)
                table = {"columns": columns, "rows": body}

        res = {
            "success": True,
            "sheet_count": len(all_sheets),
            "sheets": all_sheets,
            "text": "\n\n".join(parts),
        }
        if truncations:
            res.update(truncated=True, truncations=truncations)  # truncation-scope: bounded — bounded_selection에서 원 요청·실효 상한·반환 건수를 대조; 기본값·미충족은 source
        if table is not None:
            res["table"] = table
        if legacy:
            res["note"] = "XLS는 저장된 셀 값만 읽었습니다. 수식 재계산·원문 복원은 하지 않습니다."
        return json.dumps(res, ensure_ascii=False)

    except ImportError as e:
        return json.dumps({"success": False, "error": f"스프레드시트 읽기 의존성 누락: {e.name}. "
                           "backend/requirements-tools.txt의 의존성을 설치한 뒤 같은 self:read를 재시도하세요."}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"success": False, "error": f"스프레드시트를 읽는 중 문제가 발생했습니다: {str(e)}"}, ensure_ascii=False)
    finally:
        if wb is not None:
            wb.close()
        if _wb_raw is not None:
            _wb_raw.close()


# records-관습 카드의 표시용 키들 — 이 밖의 키가 하나라도 있으면 도메인 필드(size 등)가
# 실린 풍부 items 로 보고 전 키를 투영한다.
_RECORDS_ONLY_KEYS = {"title", "meta", "summary", "url", "image", "id", "wide", "link"}


def _items_to_table(rows_src) -> dict | None:
    """단일 통화 items(행 dict 목록) → table {columns, rows} 투영. 비-dict 행은 무시.

    ★title 이 있다고 무조건 4열로 접으면 안 된다(2026-08-08) — 정렬 기준이던 size 같은
    숫자 필드가 조용히 사라진다(침묵 실패 부류). 4열 투영은 키가 records 표시용
    키뿐일 때만, 여분 키가 있으면 키 순서=열 generic 전 키 투영.
    """
    if not isinstance(rows_src, list):
        return None
    _it = [x for x in rows_src if isinstance(x, dict)]
    if not _it:
        return None
    if "title" in _it[0] and set(_it[0].keys()) <= _RECORDS_ONLY_KEYS:
        # 순수 records-관습 카드 → 사람친화 4열
        return {
            "columns": ["제목", "정보", "요약", "링크"],
            "rows": [[x.get("title", ""), x.get("meta", ""),
                      x.get("summary", ""), x.get("url", "")] for x in _it],
        }
    # 임의/풍부 items(world_bank 연도/지표, file_find size 등) → 키 순서=열 generic 재구성
    _cols = list(dict.fromkeys(k for row in _it for k in row))
    return {"columns": _cols, "rows": [[x.get(c) for c in _cols] for x in _it]}


def _empty_currency_columns(tool_input: dict):
    """0행 **통화를 받았는가** — 받았으면 그 열 목록(없으면 []), 아니면 None.

    '입력이 아예 없었다'와 '입력이 왔는데 0행'을 가른다 — 교재의 `rows_in` 계약이 바로
    이 구별이다("emitter 가 입력을 받긴 받았는데 쓸 수 없었다").
    """
    src = tool_input.get("items")
    if src is not None:
        # 0행 판정도 같은 눈으로 — 리스트든 통화 봉투·JSON 문자열이든(2026-08-27).
        from common.currency import coerce_items_payload as _coerce_items
        _rows = _coerce_items(src)
        if isinstance(_rows, list):
            return [] if not _rows else None
    pr = tool_input.get("_prev_result")
    if not pr:
        return None
    try:
        po = json.loads(pr) if isinstance(pr, str) else pr
    except Exception:
        return None
    if not isinstance(po, dict):
        return None
    tbl = po.get("table")
    if isinstance(tbl, dict) and isinstance(tbl.get("rows"), list) and not tbl["rows"]:
        return list(tbl.get("columns") or [])
    if isinstance(po.get("items"), list) and not po["items"]:
        return []
    return None


def spreadsheet(tool_input: dict, project_path: str, validate_path_in_scope, context=None) -> str:
    # [table:spreadsheet] — 행 데이터 → xlsx 산출 (값만, 수식/서식은 범위 밖)
    import openpyxl

    # 직접 호출: 인라인 items 수용 (2026-08-07 — 이전엔 _prev_result 만 읽어
    # [table:spreadsheet]{items:[...]} 가 success:true + 빈 파일이 됐다).
    if not tool_input.get("table") and not tool_input.get("rows") and not tool_input.get("sheets"):
        # ★2026-08-27: 통화 되읽기는 몸의 정본 하나로(common.currency). 종전엔 items 가
        #   **리스트일 때만** 표가 됐는데, `$변수` 치환은 통화를 JSON 문자열로 넣는다 —
        #   그래서 `[table:spreadsheet]{items: "$파이프결과"}` 가 아래 0행 거절에도 안 걸리고
        #   **1×1 빈 xlsx + success** 로 끝났다(실측 2026-08-27, emitter 중 가장 조용한 실패).
        from common.currency import coerce_items_payload as _coerce_items
        _t = _items_to_table(_coerce_items(tool_input.get("items")))
        if _t:
            tool_input["table"] = _t

    # >> 파이프: 이전 액션 결과(_prev_result)에 table 통화가 있으면 자동 수용
    if not tool_input.get("table") and not tool_input.get("rows") and not tool_input.get("sheets"):
        _pr = tool_input.get("_prev_result")
        if _pr:
            try:
                _po = json.loads(_pr) if isinstance(_pr, str) else _pr
                if isinstance(_po, dict) and isinstance(_po.get("table"), dict) and _po["table"].get("rows"):
                    tool_input["table"] = _po["table"]
                elif isinstance(_po, dict):
                    # 단일 통화 items(행 dict) → table 투영: 목록형 생산자도 엑셀로.
                    _t = _items_to_table(_po.get("items"))
                    if _t:
                        tool_input["table"] = _t
            except Exception:
                pass
    # 표준 테이블 통화 수용: {columns, rows} → headers/rows (table:chart와 동일 통화).
    # 같은 통화 한 벌이 차트로도, 표로도 흘러감 (데이터 소스 >> 시각화/표).
    _table = tool_input.get("table")
    if isinstance(_table, dict) and not tool_input.get("sheets") and not tool_input.get("rows"):
        if _table.get("columns") and not tool_input.get("headers"):
            tool_input["headers"] = _table["columns"]
        if _table.get("rows"):
            tool_input["rows"] = _table["rows"]

    # ★F48-6 (48회차 상상훈련, 수리 2026-08-27): 형제 emitter 와 같은 0행 규약.
    #   chart·document 는 0행 통화를 `rows_in: 0` 으로 정직 거절하는데 여기만 **빈 통합문서를
    #   만들고 success** 를 냈다(실측: 0행 입력 → 4,785바이트 xlsx 생성). 산출물이 생겼으니
    #   읽는 쪽은 앞 단계가 0행이었다는 사실을 영영 모른다 — emitter 셋 중 가장 조용한 실패였다.
    #   ★파일을 만들기 *전에* 거절한다(경로 해소보다 앞) — 빈 파일이 남으면 거절이 무의미하다.
    if not tool_input.get("sheets") and not tool_input.get("rows"):
        _empty_cols = _empty_currency_columns(tool_input)
        if _empty_cols is not None:
            return json.dumps({
                "success": False, "rows_in": 0, "columns": _empty_cols,
                "error": ("입력 0행 — 표로 쓸 내용이 없습니다. [table:spreadsheet] 는 앞 단계 "
                          "통화를 받았지만 행이 하나도 없습니다"
                          + (f"(열: {_empty_cols})" if _empty_cols else "")
                          + ". 앞 단계의 필터·검침을 보세요.")}, ensure_ascii=False)

    # ★산출물 없이는 성공도 없다 (2026-09-03) — F48-6 의 남은 반쪽.
    #   F48-6 은 "0행 **통화**를 받았다"를 막았지만, 입력을 통화로 **못 알아본** 경우는
    #   그대로 빈 통합문서를 만들고 success 를 냈다(실측: 파이프가 맨 행 목록을 물려
    #   1×1 빈 xlsx + success:true — 읽는 쪽은 335행이 사라진 걸 영영 모른다).
    #   형제 emitter 는 이미 이 규율을 지킨다(chart 는 "데이터가 비어있습니다"로 죽는다).
    #   근본은 생산자 쪽에서 고쳤지만(변수 머리가 통화를 감싼다 — ibl_engine._as_currency)
    #   이 거절은 그 아래 깔린 안전망이다: 어떤 경로로 입력이 새든 **빈 파일을 성공이라
    #   부르지 않는다**. 받은 것이 무엇이었는지까지 말해야 진단이 사람·모델에게 닿는다.
    if (not tool_input.get("sheets") and not tool_input.get("rows")
            and not tool_input.get("headers")):
        from common.currency import currency_shape_note
        _got = tool_input.get("items")
        if _got is None:
            _got = tool_input.get("table")
        if _got is None:
            _got = tool_input.get("_prev_result")
        return json.dumps({
            "success": False, "rows_in": 0,
            "error": ("입력을 표로 읽지 못했습니다 — [table:spreadsheet] 는 쓸 행이 하나도 "
                      "없어 빈 통합문서를 만들지 않고 멈춥니다. 받은 입력: "
                      + (currency_shape_note(_got) if _got is not None else "(없음)")
                      + ". 앞 단계가 items 통화를 내는지 확인하세요.")}, ensure_ascii=False)

    # 확장자 보정은 emitter 의 몫(형식이 정한다), 배치는 몸의 단일 해소기가 한다.
    # (J29-1 — 세 emitter 가 서로 다른 배치 규칙을 들고 있던 것을 하나로 접었다.
    #  path 생략 = 기본 이름 생성은 F4(2026-08-16)에서 이미 형제와 맞춘 규약이다.)
    raw_path = _get_path(tool_input)
    if raw_path and not raw_path.lower().endswith((".xlsx", ".xlsm")):
        raw_path += ".xlsx"
    if context is not None and hasattr(context, "resolve_output_path"):
        _res = context.resolve_output_path(raw_path, stem="spreadsheet", ext=".xlsx",
                                           guard=validate_path_in_scope)
        if _res.get("error"):
            return _res["error"]
        path = _res["path"]
        redirected = _res["redirected"]
    else:
        # 구 호출자(context 없음) — 같은 규약을 인라인으로 유지한다.
        if not raw_path:
            from datetime import datetime as _dt
            raw_path = f"spreadsheet_{_dt.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        path = os.path.join(project_path, raw_path)
        redirected = False
        if (not os.path.isabs(raw_path)
                and os.sep not in raw_path and '/' not in raw_path
                and not os.path.exists(path)):
            raw_path = os.path.join("outputs", raw_path)
            path = os.path.join(project_path, raw_path)
            redirected = True
        scope_err = validate_path_in_scope(path, project_path)
        if scope_err:
            return scope_err

    def _coerce(cell):
        # openpyxl이 받는 타입(str/int/float/bool/None)으로 강제
        if cell is None or isinstance(cell, (str, int, float, bool)):
            return cell
        return json.dumps(cell, ensure_ascii=False) if isinstance(cell, (dict, list)) else str(cell)

    def _fill(ws, rows, headers=None):
        rows = rows or []
        if any(isinstance(r, dict) for r in rows):
            if not all(isinstance(r, dict) for r in rows):
                raise ValueError("레코드 행과 배열 행을 섞을 수 없습니다.")
            columns = headers or list(dict.fromkeys(k for r in rows for k in r))
            if not headers:
                ws.append(columns)
            rows = [[r.get(c) for c in columns] for r in rows]
        for r in rows:
            if isinstance(r, (list, tuple)):
                ws.append([_coerce(c) for c in r])
            else:
                ws.append([_coerce(r)])

    try:
        sheets = tool_input.get("sheets")
        wb = openpyxl.Workbook()
        if sheets and isinstance(sheets, dict):
            # 다중 시트: {시트명: rows}
            first = True
            for sn, srows in sheets.items():
                ws = wb.active if first else wb.create_sheet()
                ws.title = str(sn)[:31]  # xlsx 시트명 최대 31자
                _fill(ws, srows)
                first = False
            sheet_summary = list(sheets.keys())
        else:
            # 단일 시트: rows (+ 선택 headers)
            ws = wb.active
            ws.title = str(tool_input.get("sheet_name", "Sheet1"))[:31]
            headers = tool_input.get("headers")
            if headers:
                ws.append([_coerce(c) for c in headers])
            _fill(ws, tool_input.get("rows"), headers)
            sheet_summary = [ws.title]

        os.makedirs(os.path.dirname(path), exist_ok=True)
        wb.save(path)
        abs_path = os.path.abspath(path)
        result = {"success": True, "path": abs_path, "sheets": sheet_summary}
        if redirected:
            result["redirected_to"] = "outputs/"
        return json.dumps(result, ensure_ascii=False)

    except Exception as e:
        return json.dumps({"success": False, "error": f"XLSX를 쓰는 중 문제가 발생했습니다: {str(e)}"}, ensure_ascii=False)
