#!/usr/bin/env python3
"""한달장사 — '무엇을 어디서 사서 어느 길로 어디에 판다'는 문장 하나를 받아
주문당 남는 돈 · 월 순이익 · 시간당 순이익 · 견줄 선을 넘는 최소 판 값을 낸다.

수수료·운임표·관세·환율은 이 파일에 없다. 입력 `지식` 이 가리키는 지식 트리의
`장터/<이름>.md`, `경로/<이름>.md` 낱장 첫 ```yaml 값 블록에서 읽는다. 숫자가 낡았으면
그 낱장의 줄을 고친다. 장터나 경로의 이름을 이 파일에 적지 않는다.

등록 스크립트 계약: stdin 으로 JSON 객체 하나, stdout 으로 JSON 값 하나.
  [self:script]{id:"한달장사", args:{지식:"<지식 트리 경로>", 판값:150000, 파는곳:"…", …}}
  args 에 판값이 없으면 입력 칸의 목록을 돌려준다.  {op:"검산", 지식:…} 은 트리의
  `방법/한달장사_검산.json` 에 적힌 계산을 다시 내어 기록과 대조한다.
"""
import json
import os
import re
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
TREE = None      # main 에서 입력의 `지식` 으로 정한다
CUR = ('KRW', 'JPY', 'USD')


def _nfc(s):
    return unicodedata.normalize('NFC', s)


def _leaf_path(branch, name):
    d = os.path.join(TREE, branch)
    want = _nfc(name) + '.md'
    for f in os.listdir(d):
        if _nfc(f) == want:
            return os.path.join(d, f)
    have = sorted(_nfc(f)[:-3] for f in os.listdir(d) if f.endswith('.md'))
    raise SystemExit(json.dumps({'success': False, 'error': f'{branch}/{name} 낱장이 없다', '있는_낱장': have}, ensure_ascii=False))


def _scalar(v):
    v = v.strip()
    try:
        return float(v) if re.search(r'[.eE]', v) else int(v)
    except ValueError:
        return v.strip('"\'')


def _value(v):
    v = v.strip()
    if v.startswith('{') and v.endswith('}'):
        out = {}
        for part in v[1:-1].split(','):
            if ':' in part:
                k, x = part.split(':', 1)
                out[_scalar(k)] = _scalar(x)
        return out
    return _scalar(v)


def load_values(branch, name):
    """낱장의 첫 ```yaml 블록에서 `키: 값  # 상태 · 날짜 · 근거` 줄을 읽는다."""
    path = _leaf_path(branch, name)
    text = open(path, encoding='utf-8').read()
    m = re.search(r'```yaml\n(.*?)```', text, re.S)
    vals, notes = {}, {}
    if not m:
        return vals, notes
    for line in m.group(1).split('\n'):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        body, _, note = line.partition('#')
        if ':' not in body:
            continue
        k, v = body.split(':', 1)
        vals[k.strip()] = _value(v)
        notes[k.strip()] = note.strip()
    return vals, notes


def band(table, x, over_step=None, over_add=None):
    """구간표에서 x 이상인 첫 구간의 값을 고른다."""
    keys = sorted(table)
    for k in keys:
        if x <= k + 1e-9:
            return table[k]
    if over_step and over_add:
        steps = -(-(x - keys[-1]) // over_step)
        return table[keys[-1]] + steps * over_add
    raise SystemExit(json.dumps({'success': False, 'error': f'무게 {x} 가 요금표의 가장 큰 구간 {keys[-1]} 을 넘는다'}, ensure_ascii=False))


def money(x):
    """숫자(원) 또는 {"JPY": 9300} 꼴 → (금액, 통화)."""
    if isinstance(x, dict):
        for c in CUR:
            if c in x:
                return float(x[c]), c
        raise SystemExit(json.dumps({'success': False, 'error': f'통화를 모르겠다: {x}'}, ensure_ascii=False))
    return float(x or 0), 'KRW'


class Calc:
    def __init__(self, a):
        self.a = a
        self.used = []          # 계산에 실제로 쓴 값과 그 출처
        self.V = {}
        for role, branch in (('파는곳', '장터'), ('사는곳', '장터'), ('들여오는길', '경로'), ('보내는길', '경로')):
            if a.get(role):
                vals, notes = load_values(branch, a[role])
                self.V[role] = (f'{branch}/{a[role]}', vals, notes)
        self.over = a.get('바꿔_넣기') or {}

    def get(self, role, key, default=0):
        if key in self.over:
            self.used.append({'값': key, '쓴_값': self.over[key], '어디': '입력(바꿔_넣기)', '상태': '입력'})
            return self.over[key]
        if role in self.V:
            where, vals, notes = self.V[role]
            if key in vals:
                self.used.append({'값': key, '쓴_값': vals[key], '어디': where, '상태': notes.get(key, '')})
                return vals[key]
        return default

    def fx(self, cur):
        if cur == 'KRW':
            return 1.0
        key = f'{cur}_KRW'
        for role in ('들여오는길', '보내는길', '파는곳', '사는곳'):
            v = self.get(role, key, None)
            if v is not None:
                return float(v)
        raise SystemExit(json.dumps({'success': False, 'error': f'{key} 환율이 낱장에 없다. 입력의 바꿔_넣기에 넣는다'}, ensure_ascii=False))

    # ── 사는 쪽: 물건 하나가 우리 손에 올 때까지 든 돈(원) ──────────────────
    def cost(self, n):
        a = self.a
        buy, cur = money(a.get('매입', 0))
        rate = self.fx(cur)
        pay = self.get('사는곳', '결제_환전율', 0) if cur != 'KRW' else 0
        local = self.get('사는곳', f'현지_배송_{cur}', 0)
        agent = self.get('사는곳', f'대행_수수료_{cur}', 0) if a.get('대행') else 0
        intl = tax = tip = 0.0
        if a.get('들여오는길'):
            table = self.get('들여오는길', f'운임_kg_{cur}', None)
            if table:
                box = self.get('들여오는길', '상자_무게_kg', 0)
                kg = n * float(a.get('개당_kg', 0)) + box
                intl = band(table, kg, self.get('들여오는길', '운임_초과_kg', None), self.get('들여오는길', f'운임_초과_{cur}', None)) / n
            duty = self.get('들여오는길', '수입_관세율', 0)
            vat = self.get('들여오는길', '수입_부가세율', 0)
            cif = (buy + local + intl) * rate
            tax = cif * duty + cif * (1 + duty) * vat
            tip = self.get('들여오는길', f'받는_사람_수고비_{cur}', 0)
        landed = (buy * (1 + pay) + local + intl + agent + tip) * rate + tax
        landed *= 1 + float(a.get('불량률', 0))
        return landed + float(a.get('부품', 0)) + float(a.get('포장', 0)), dict(
            물건값=round(buy * rate), 결제_환전=round(buy * pay * rate), 현지_배송=round(local * rate),
            들여오는_운임=round(intl * rate), 대행_수수료=round(agent * rate), 수고비=round(tip * rate), 수입세=round(tax))

    # ── 파는 쪽: 구매자가 낸 돈에서 우리에게 남는 돈(원). price 는 판 통화 기준 물건값 ──
    def proceeds(self, price):
        a = self.a
        _, cur = money(a.get('판값', 0))
        rate = self.fx(cur)
        ship_in = money(a.get('구매자_배송비', 0))[0]
        rev = (price + ship_in) * rate
        fee = rev * self.get('파는곳', '판매_수수료율', 0)
        fee += self.get('파는곳', 'USD_KRW', 0) * self.get('파는곳', '주문당_고정_수수료_USD', 0) if 'USD' == cur else 0
        fee += self.get('파는곳', '주문당_고정_수수료_KRW', 0)
        payout = (rev - fee) * self.get('파는곳', '정산_환전_손실율', 0)
        reserve = rev * self.get('파는곳', '반품_분실_충당율', 0)
        ship_out = duty = 0.0
        if a.get('보내는길'):
            table = self.get('보내는길', '운임_g_KRW', None)
            if table:
                ship_out = band(table, float(a.get('무게_g', 0)))
            who = a.get('관세_부담') or self.get('보내는길', '관세_부담', '발송인')
            if who == '발송인':
                duty = price * rate * (self.get('보내는길', '관세율', 0) + self.get('보내는길', '관세_대납_수수료율', 0))
        else:
            ship_out = self.get('파는곳', f'판매_택배_{cur}', 0) * rate
        return rev - fee - payout - reserve - ship_out - duty, dict(
            구매자가_낸_돈=round(rev), 수수료=round(fee), 정산_환전=round(payout), 충당=round(reserve), 보내는_운임=round(ship_out), 관세=round(duty))

    def run(self):
        a = self.a
        price, cur = money(a['판값'])
        wage = float(a.get('견줄선', 10320))
        rows = []
        orders = a.get('월주문수', [1])
        if not isinstance(orders, list):
            orders = [orders]
        for n in orders:
            n = float(n)
            lot = float(a.get('한_상자_개수', n))      # 들여오는 운임을 나누는 개수. 생략하면 월 주문 수
            c, cparts = self.cost(max(lot, 1e-9))
            p, pparts = self.proceeds(price)
            per = p - c
            hours = (n * float(a.get('주문당_분', 0)) + float(a.get('월고정_분', 0))) / 60
            month = per * n
            # 선을 넘는 최소 판 값: 주문당 남는 돈이 판 값의 일차식이라 두 점으로 푼다
            p0 = self.proceeds(0)[0] - c
            p1 = self.proceeds(1)[0] - c
            need = wage * hours / n if n else 0
            thr = (need - p0) / (p1 - p0) if p1 != p0 else None
            rows.append({'월주문수': n, '주문당_남는_돈': round(per), '월_순이익': round(month), '월_시간': round(hours, 2),
                         '시간당': round(month / hours) if hours else None, '선_넘음': bool(hours and month / hours >= wage),
                         f'선을_넘는_최소_판값_{cur}': round(thr, 2 if cur != 'KRW' else 0) if thr is not None else None,
                         '사는_쪽': cparts, '파는_쪽': pparts, '물건이_손에_오기까지': round(c)})
        seen, used = set(), []
        for u in self.used:
            k = (u['값'], u['어디'])
            if k not in seen:
                seen.add(k)
                used.append(u)
        return {'success': True, '이름': a.get('이름', ''), '견줄선': wage, 'items': rows, '쓴_값': used,
                '가정인_값': [u['값'] for u in used if '가정' in u['상태'] or '미확인' in u['상태']],
                '입력의_가정': '월주문수·주문당_분·월고정_분·불량률·무게는 입력한 사람이 댄 값이다. 실측이 아니면 보고서에 가정이라고 적는다.'}


FIELDS = {
    '지식': '지식 트리 폴더의 경로(장터/·경로/ 가 있는 곳). `~workspace/…`·절대 경로·저장소 기준 상대 경로. 필수',
    '판값': '구매자가 내는 물건값. 원이면 숫자, 아니면 {"USD": 157} · {"JPY": 22500}. 필수',
    '구매자_배송비': '구매자가 따로 내는 배송비(판값과 같은 통화). 없으면 생략',
    '파는곳': '장터/ 낱장 이름. 판매 수수료·정산·충당·판매자 택배를 읽는다',
    '매입': '물건값. 원이면 숫자, 아니면 {"JPY": 9300}',
    '사는곳': '장터/ 낱장 이름(선택). 현지 배송, 결제·환전율을 읽는다. 대행:true 면 대행 수수료도',
    '들여오는길': '경로/ 낱장 이름(선택). 한 상자 운임을 나누고 수입세를 넣는다. 함께 주는 값: 개당_kg, (선택) 한_상자_개수',
    '보내는길': '경로/ 낱장 이름(선택). 운임표와 관세를 읽는다. 함께 주는 값: 무게_g. 없으면 파는 곳의 판매자 택배를 쓴다',
    '관세_부담': '발송인 또는 구매자. 생략하면 그 길의 기본값',
    '부품 · 포장 · 불량률': '원, 원, 비율',
    '월주문수': '숫자 또는 목록. 여러 경우를 한 번에 낸다',
    '주문당_분 · 월고정_분': '사람 손이 가는 시간(분)',
    '견줄선': '시간당 견줄 값. 생략하면 10320',
    '바꿔_넣기': '낱장의 값을 이번 계산에서만 바꾼다. 예 {"관세율": 0.15}',
}


def resolve(p):
    p = str(p)
    # `~workspace/…` 는 몸의 기준 경로(저장소 루트)다 — 파일 낱말과 같은 표기를 그대로 받는다.
    if p == '~workspace' or p.startswith(('~workspace/', '~workspace\\')):
        p = p[len('~workspace'):].lstrip('/\\')
    p = os.path.expanduser(p)
    return p if os.path.isabs(p) else os.path.join(ROOT, p)


def check():
    path = os.path.join(TREE, '방법', '한달장사_검산.json')
    if not os.path.exists(path):
        return {'success': False, 'error': f'검산 기록이 없다: {path}'}
    rows, ok = [], True
    for case in json.load(open(path, encoding='utf-8')):
        out = Calc(case['입력']).run()
        for exp in case['기대']:
            row = next((r for r in out['items'] if abs(r['월주문수'] - exp['월주문수']) < 1e-6), None)
            for k, v in exp.items():
                if k == '월주문수':
                    continue
                got = row.get(k) if row else None
                good = got is not None and abs(got - v) <= max(1, abs(v) * 0.0005)
                ok &= good
                rows.append({'기록': case['이름'], '월주문수': round(exp['월주문수'], 2), '값': k, '계산': got, '기록된_값': v, '맞음': good})
    return {'success': ok, 'items': rows, '뜻': '다름이 있으면 낱장의 값이 바뀌었거나 계산이 달라진 것이다. 어느 쪽인지 보고 기록을 고친다.'}


def main():
    global TREE
    args = json.loads(sys.stdin.read() or '{}')
    if not args.get('지식'):
        print(json.dumps({'success': False, 'error': '지식(지식 트리 폴더의 경로)이 없다', '입력_칸': FIELDS}, ensure_ascii=False))
        return 1
    TREE = resolve(args['지식'])
    if not os.path.isdir(os.path.join(TREE, '장터')):
        print(json.dumps({'success': False, 'error': f'{TREE} 에 장터/ 가지가 없다. 지식 트리의 경로를 준다'}, ensure_ascii=False))
        return 1
    if args.get('op') in ('검산', 'check'):
        out = check()
        print(json.dumps(out, ensure_ascii=False))
        return 0 if out.get('success') else 1
    if '판값' not in args:
        print(json.dumps({'success': False, 'error': '판값이 없다', '입력_칸': FIELDS}, ensure_ascii=False))
        return 1
    print(json.dumps(Calc(args).run(), ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
