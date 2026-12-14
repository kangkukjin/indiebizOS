"""Current source format at persistence and transport boundaries."""
import hashlib
import re

CURRENT_EDITION = 2
_HEADER = re.compile(r"\A\s*#!ibl[ \t]+edition=(\d+)[ \t]*(?:\n|$)")


def source_edition(source, requested=None):
    if not isinstance(source, str):
        raise ValueError('SOURCE_TYPE: code는 IBL 원문 문자열이어야 합니다.')
    header = _HEADER.match(source)
    if source.lstrip().startswith('#!ibl') and not header:
        raise ValueError('EDITION_HEADER: 파일 헤더는 #!ibl edition=2입니다.')
    declared = int(header[1]) if header else None
    if requested is not None and (type(requested) is not int or requested != CURRENT_EDITION):
        raise ValueError('EDITION_UNSUPPORTED: 지원하는 원문 형식은 edition=2입니다.')
    if declared is not None and declared != CURRENT_EDITION:
        raise ValueError('EDITION_UNSUPPORTED: 지원하지 않는 파일 형식입니다.')
    if declared is None and requested is None:
        raise ValueError('EDITION_REQUIRED: edition:2 또는 #!ibl edition=2가 필요합니다.')
    return CURRENT_EDITION


def require_current(source, requested=None):
    return source_edition(source, requested)


def explicit_source(source, requested=None):
    source_edition(source, requested)
    return source if source.lstrip().startswith('#!ibl') else '#!ibl edition=2\n' + source


def pin_source(source, requested=None):
    """Newly authored source is stored with an explicit format, never inferred on read."""
    if source == "":
        return ""
    return explicit_source(source, CURRENT_EDITION if requested is None else requested)


def program_hash(source, edition=CURRENT_EDITION):
    source_edition(source, edition)
    return hashlib.sha256(f'ibl-edition:{CURRENT_EDITION}\0{source}'.encode('utf-8', 'replace')).hexdigest()


def _local_callback_names(source):
    """모델이 map/filter의 단일 위치 인자에 예약명을 썼을 때 그 지역 참조만 함께 바꾼다."""
    from common.expression_parser import parse, Node, Fault

    def walk(value):
        if isinstance(value, Node):
            yield value
            yield from walk(value.data)
        elif isinstance(value, (dict, list, tuple)):
            for child in value.values() if isinstance(value, dict) else value:
                yield from walk(child)

    try:
        edits = []
        # 문자열·주석·필드와 each의 같은 이름은 손대지 않는다. 중첩 바인딩은 컴파일러에 맡긴다.
        fresh = 'row'
        names = set(re.findall(r'\w+', source))
        while fresh in names:
            fresh += '_'
        for call in walk(parse(source)):
            if call.kind != 'pure_call' or call.data['fn'].kind != 'builtin':
                continue
            if call.data['fn'].data['name'] not in ('map', 'filter') or not call.data['args']:
                continue
            fn = call.data['args'][-1]
            if fn.kind != 'lambda' or len(fn.data['params']) != 1:
                continue
            name = fn.data['params'][0]
            if name not in ('i', 'it', 'error'):
                continue
            body = fn.data['body']
            head = re.fullmatch(r'\(\s*\$(' + name + r')\s*\)\s*=>\s*', source[fn.start:body.start])
            if not head:
                continue
            nodes = list(walk(body))
            if any(n.kind in ('lambda', 'call', 'format', 'sequence') for n in nodes):
                continue
            refs = [n for n in nodes if n.kind == 'ref' and n.data['name'] == name]
            if not refs or any(source[n.start:n.end] != '$' + name for n in refs):
                continue
            edits.append((fn.start + head.start(1), fn.start + head.end(1)))
            edits.extend((n.start + 1, n.end) for n in refs)
        if edits:
            chunks, cursor = [], 0
            for start, end in sorted(edits):
                chunks.extend((source[cursor:start], fresh))
                cursor = end
            return ''.join(chunks) + source[cursor:]
    except (Fault, RecursionError):
        pass  # 진단과 원문 위치는 기존 파서가 소유한다.
    return source


def authoring_request(request):
    source = request.get('code') or request.get('pipeline') or ''
    if (isinstance(source, str) and re.search(r'\(\s*\$(?:i|it|error)\s*\)\s*=>', source)
            and not any(k in request for k in ('approval', 'resume', 'repair', 'reuse'))
            and request.get('edition', CURRENT_EDITION) == CURRENT_EDITION):
        fixed = _local_callback_names(source)
        if fixed != source:
            request = {**request, ('code' if request.get('code') else 'pipeline'): fixed}
    if request.get('edition') is not None or (isinstance(source, str) and source.lstrip().startswith('#!ibl')):
        return request
    return {**request, 'edition': CURRENT_EDITION}


def text_result(text, **fields):
    """A producer-confirmed text result has the same shape in every caller."""
    return {**fields, 'success': True, 'message': text}
