"""검증된 질문 이력에서 선택한 판본과 직접 연결된 끝점만 표시한다."""
import json
import sys
from html import escape


def identity(record):
    return tuple(record[k] for k in ('project_ref', 'thread_ref', 'question_id', 'revision', 'revision_digest'))


def field_text(row, field):
    if '[' in field:
        key, index = field[:-1].split('[')
        return row[key][int(index)]
    return row[field]


def node_text(row, node):
    return node['text'] if 'text' in node else field_text(row, node['field'])


def project(selection):
    selected = selection['selected']
    key = identity(selected)
    rows = {identity(r): r for r in selection['history'] if
            (r['project_ref'], r['thread_ref']) == key[:2]}
    if key not in rows:
        raise ValueError('선택 판본·해시를 회수하지 못했습니다')
    row = rows[key]
    change = row.get('change', {'nodes': [], 'links': []})
    nodes = {n['id']: n for n in change['nodes']}
    missing, evidence, entries = [], {}, []

    def entry(label, value, refs=()):
        if not value:
            return
        for ref in refs:
            evidence[ref['evidence_id']] = ref
        entries.append({'label': label, 'text': value, 'sources': [ref['evidence_id'] for ref in refs]})

    def endpoint(pin):
        if isinstance(pin, str):
            return node_text(row, nodes[pin])
        older = rows.get((*key[:2], pin['question_id'], pin['revision'], pin['revision_digest']))
        if older is None:
            if pin not in missing:
                missing.append(pin)
            return '이전 판본 확인 필요'
        if 'field' in pin:
            value = field_text(older, pin['field'])
        else:
            node = next(n for n in older['change']['nodes'] if n['id'] == pin['node'])
            value = node_text(older, node)
            entry(f"판본 {pin['revision']} · 이전 판단", describe(older, node), node.get('sources', []))
        return f"판본 {pin['revision']} · {value}"

    def describe(q, n):
        kind = {'question': '질문', 'observation': '관측', 'judgment': '판단', 'attempt': '시도'}[n['kind']]
        states = {'proposed': '제안', 'started': '착수', 'observed': '결과 관측', 'failed': '실패',
                  'unknown': '실행 여부 미확인', 'interpretation': '해석', 'retrospective': '사후 재구성'}
        state = states.get(n.get('state'), n.get('state', '상태 미기록'))
        return f"{n['subject']} · {kind} · {n.get('actor', '주체 미기록')} · {state} — {node_text(q,n)}"

    goal_node = next((n for n in nodes.values() if n.get('role') == 'goal'), None)
    if goal_node:
        entry('원래 목표', node_text(row, goal_node), goal_node['sources'])
    elif selection.get('goal'):
        entry('원래 목표', selection['goal'], selection.get('goal_sources', []))
    else:
        entry('원래 목표', '원요청 미제공')
    entry('열린 질문' if row['status'] == 'open' else '종결한 질문', row['text'])
    entry('범위', row['scope'])
    entry('잠정 답', row['provisional_answer'])
    for n in nodes.values():
        if n is goal_node:
            continue
        entry('기록한 변화', describe(row, n), n['sources'])
    for link in change['links']:
        entry('변경 이유', f"{endpoint(link['from'])} → {link['verb']} → {endpoint(link['to'])} ({link['scope']})",
              link['sources'])
    if not change['links']:
        entry('변경 이유', '이유 미기록')
    for name, label in [('supporting','지지'), ('contradicting','반박')]:
        for ref in row[name]:
            entry(label, ref['quote'], [ref])
    for name, label in [('gaps','남은 확인'), ('next_probes','다음 조사')]:
        for value in row[name]:
            entry(label, value)
    result = {'selected': dict(zip(('project_ref','thread_ref','question_id','revision','revision_digest'), key)),
              'origin': row['origin'], 'entries': entries, 'nodes': change['nodes'], 'links': change['links'],
              'sources': list(evidence.values()), 'missing': missing}
    lines = [f"질문 {key[2]} · 판본 {key[3]} · {key[4]} · 기록자 {row['origin']}"]
    for line in entries:
        citations = [evidence[k] for k in line['sources']]
        pointers = ' '.join(f"[자료:{r['version_ref']}:{r['locator']} · 추출 {r['extraction_revision']}]"
                            for r in citations)
        lines.append(f"{line['label']} · {line['text']} {pointers}".rstrip())
    result['text'] = '\n'.join(lines)
    if selection.get('view') == 'html':
        result['html'] = html_view(result)
    return result


def html_view(view):
    e = escape
    anchors = {ref['evidence_id']: f'source-{i}' for i, ref in enumerate(view['sources'], 1)}
    rows = []
    for entry in view['entries']:
        links = ' '.join(f'<a href="#{anchors[k]}">인용 {anchors[k][7:]}</a>' for k in entry['sources'])
        rows.append(f"<section><h2>{e(entry['label'])}</h2><p>{e(entry['text'])} {links}</p></section>")
    for ref in view['sources']:
        anchor = anchors[ref['evidence_id']]
        rows.append(f'<section id="{anchor}" tabindex="-1"><h2>인용 {anchor[7:]}</h2>'
                    f"<p>{e(ref['version_ref'])} · 추출 판본 {e(str(ref['extraction_revision']))} · {e(ref['locator'])}</p>"
                    f"<blockquote>{e(ref['quote'])}</blockquote></section>")
    pin = view['selected']
    return ('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" '
            'content="width=device-width, initial-scale=1"><title>연구 판단 변화</title>'
            '<style>body{max-width:56rem;margin:auto;padding:1rem;font:1rem/1.6 system-ui;overflow-wrap:anywhere}'
            'section{border-top:1px solid #aaa}h2{font-size:1rem}p,blockquote{white-space:pre-wrap}</style><main>'
            f"<h1>연구 판단 변화 · 판본 {e(str(pin['revision']))}</h1><p>기록자 {e(view['origin'])} · "
            f"{e(pin['question_id'])} · {e(pin['revision_digest'])}</p>" + ''.join(rows) + '</main></html>')


if __name__ == '__main__':
    try:
        value = project(json.load(sys.stdin)['args']['selection'])
        response = {'protocol': 'ibl-script/2', 'ok': True, 'value': value}
    except (KeyError, ValueError, TypeError, IndexError, StopIteration) as exc:
        response = {'protocol': 'ibl-script/2', 'ok': False, 'error': f'질문 판본과 참조를 확인하세요. {exc}'}
    print(json.dumps(response, ensure_ascii=False))
