"""ODsay 대중교통 경로 → items. 자동차 경로로 폴백하지 않는다.

도시를 넘는 경로는 ODsay 가 터미널↔터미널 구간만 주므로, 터미널까지/터미널부터의 도시 안 구간을
따로 찾아 이어 붙인다(2026-12-09).
"""
from datetime import datetime, timezone
import math

from common.api_client import api_call
from common.auth_manager import check_api_key


def _error(message, kind='provider_error', **extra):
    return {'success': False, 'error': message, 'error_type': kind,
            'mode': 'transit', 'source': 'odsay', 'items': [], **extra}


def _coord(value, geocode):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('출발지와 목적지를 장소명 또는 경도,위도로 지정하세요.')
    if ',' in value:
        pieces = value.split(',')
        if len(pieces) != 2:
            raise ValueError('좌표는 경도,위도 형식입니다.')
        try:
            lng, lat = map(float, pieces)
        except ValueError:
            raise ValueError('좌표는 숫자 경도,위도 형식입니다.')
        label = value
    else:
        result = geocode(value)
        if not result:
            raise ValueError(f'장소를 찾을 수 없습니다: {value}')
        lng, lat, label = result
    if not all(math.isfinite(v) for v in [lng, lat]) or not -180 <= lng <= 180 or not -90 <= lat <= 90:
        raise ValueError('좌표 범위를 벗어났습니다.')
    return lng, lat, label


def _number(value, name):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError(f'제공사 응답의 {name}이 유효한 수치가 아닙니다.')
    return value


def normalize(payload):
    if not isinstance(payload, dict):
        return _error('ODsay 응답이 객체가 아닙니다.', 'invalid_response')
    if payload.get('error'):
        err = payload['error']
        if isinstance(err, list) and err:   # ODsay 는 한도 초과 등을 [{code, message}] 목록으로 보낸다
            err = err[0]
        code = err.get('code') if isinstance(err, dict) else None
        if str(code) == '429':
            return _error('ODsay 하루 호출 한도를 넘었습니다. 한도가 풀린 뒤(다음 날) 다시 조회하세요.',
                          'rate_limited', provider_code=429)
        # 공통 HTTP 오류에 URL/인증 쿼리가 포함될 수 있어 전문을 재노출하지 않는다.
        return _error('ODsay 경로 조회에 실패했습니다.' + (f' (code={code})' if isinstance(code, (str, int)) and len(str(code)) < 12 else ''),
                      'no_route' if str(code) in ('3','4','5','6','-98','-99') else 'provider_error', provider_code=code if isinstance(code, int) else None)
    result = payload.get('result')
    if not isinstance(result, dict) or not isinstance(result.get('path'), list):
        return _error('ODsay 경로 목록이 없습니다.', 'invalid_response')
    if result.get('searchType') not in (0, 1, 2):
        return _error('ODsay 경로 종류를 해석할 수 없습니다.', 'invalid_response')
    if not result['path']:
        return _error('검색된 대중교통 경로가 없습니다.', 'no_route')
    if result['searchType'] != 0:
        return _error('도시간 구간만 반환되었습니다. 터미널까지/터미널 이후 연결을 포함한 완전 경로는 아직 지원하지 않습니다.',
                      'incomplete_route', partial=True,
                      items=[{'complete': False, 'search_type': result['searchType'], 'provider_route': p}
                             for p in result['path'] if isinstance(p, dict)])
    items, rejected = [], []
    for i, path in enumerate(result['path']):
        try:
            if not isinstance(path, dict) or not isinstance(path.get('info'), dict):
                raise ValueError('요약 정보가 없습니다.')
            info, segments = path['info'], path.get('subPath')
            if not isinstance(segments, list) or not segments:
                raise ValueError('이동 구간이 없습니다.')
            for seg in segments:
                if not isinstance(seg, dict) or seg.get('trafficType') not in (1, 2, 3):
                    raise ValueError('지원 밖 이동 수단입니다.')
                _number(seg.get('sectionTime'), 'sectionTime')
            items.append({'route_index': i, 'complete': True, 'path_type': path.get('pathType'),
                          'duration_min': _number(info.get('totalTime'), 'totalTime'),
                          'walking_distance_m': _number(info.get('totalWalk'), 'totalWalk'),
                          'fare_krw': _number(info.get('payment'), 'payment'),
                          'transfer_count': max(0, sum(s['trafficType'] in (1, 2) for s in segments)-1),
                          'segments': segments, 'provider_info': info})
        except (ValueError, TypeError) as exc:
            rejected.append({'route_index': i, 'error': str(exc)})
    if not items:
        return _error('유효한 대중교통 경로를 해석하지 못했습니다.', 'invalid_response', rejected=rejected)
    return {'success': True, 'source': 'odsay', 'mode': 'transit', 'items': items,
            'total': len(items), 'partial': bool(rejected), 'rejected': rejected,
            'live_arrival': False, 'observed_at': datetime.now(timezone.utc).isoformat(),
            'note': '도시내 경로의 제공사 예상 시간입니다. 실시간 도착·출발시각별 경로·좌석 예약은 포함하지 않습니다.'}


_WALK_M_PER_MIN = 67          # 시속 4km — 700m 이내라 ODsay 가 답하지 않는 연결 구간의 걸음 추정
_CITY_M_PER_MIN = 300         # 후보 순서용 도시내 이동 추정(시속 18km). 결과 시간은 실제 조회값
_INTERCITY_CANDIDATES = 3     # 이어 붙일 도시간 경로 수. 연결 조회는 터미널별로 한 번(하루 호출 한도가 있다)


def _search(sx, sy, ex, ey):
    return api_call('odsay', '/v1/api/searchPubTransPathT',
                    params={'SX': sx, 'SY': sy, 'EX': ex, 'EY': ey,
                            'SearchType': 0, 'SearchPathType': 0, 'output': 'json'}, timeout=20)


def _meters(a, b):
    lat = math.radians((a[1] + b[1]) / 2)
    dx = math.radians(b[0] - a[0]) * math.cos(lat) * 6371000
    dy = math.radians(b[1] - a[1]) * 6371000
    return math.hypot(dx, dy)


def _city_leg(a, b, cache):
    """터미널까지/터미널부터의 도시 안 구간 — 가장 짧은 경로 하나. 700m 이내면 걸음(추정)."""
    key = (round(a[0], 5), round(a[1], 5), round(b[0], 5), round(b[1], 5))
    if key in cache:
        return cache[key]
    payload = _search(a[0], a[1], b[0], b[1])
    err = payload.get('error') if isinstance(payload, dict) else None
    if isinstance(err, dict) and str(err.get('code')) == '-98':
        m = round(_meters(a, b))
        leg = {'duration_min': math.ceil(m / _WALK_M_PER_MIN), 'fare_krw': 0, 'walking_distance_m': m,
               'segments': [{'trafficType': 3, 'distance': m, 'sectionTime': math.ceil(m / _WALK_M_PER_MIN),
                             'estimated': True}]}
    else:
        out = normalize(payload)
        if out.get('success'):
            best = min(out['items'], key=lambda r: r['duration_min'])
            leg = {k: best[k] for k in ('duration_min', 'fare_krw', 'walking_distance_m', 'segments')}
        else:
            leg = {'error': out.get('error')}
    cache[key] = leg
    return leg


def _assemble_intercity(provider_paths, start, end):
    """ODsay 도시간 결과(터미널↔터미널)에 출발지→출발 터미널, 도착 터미널→목적지를 이어 완전 경로로."""
    paths = []
    for path in provider_paths:
        subs = path.get('subPath') if isinstance(path, dict) else None
        info = path.get('info') if isinstance(path, dict) else None
        if not isinstance(subs, list) or not subs or not isinstance(info, dict):
            continue
        try:
            first, last = subs[0], subs[-1]
            board = (float(first['startX']), float(first['startY']))
            alight = (float(last['endX']), float(last['endY']))
            main_min = _number(info.get('totalTime'), 'totalTime')
            main_fare = _number(info.get('totalPayment', info.get('payment', 0)), 'totalPayment')
        except (KeyError, TypeError, ValueError):
            continue
        paths.append((main_min, path, board, alight, main_fare))
    # 후보 고르기: 같은 터미널 쌍은 가장 빠른 것 하나, 순서는 본 구간 + 터미널까지/부터의 직선거리 추정.
    # 본 구간만 보면 출발지 바로 앞 역(서울역 1분)이 먼 역(수서 48분)에 밀린다(2026-12-10 실측).
    best = {}
    for p in paths:
        key = (round(p[2][0], 4), round(p[2][1], 4), round(p[3][0], 4), round(p[3][1], 4))
        if key not in best or p[0] < best[key][0]:
            best[key] = p
    def _estimate(p):
        return p[0] + (_meters(start, p[2]) + _meters(p[3], end)) / _CITY_M_PER_MIN
    paths = sorted(best.values(), key=_estimate)
    cache, items, rejected = {}, [], []
    for i, (main_min, path, board, alight, main_fare) in enumerate(paths[:_INTERCITY_CANDIDATES]):
        subs, info = path['subPath'], path['info']
        access = _city_leg(start, board, cache)
        egress = _city_leg(alight, end, cache)
        bad = next((leg for leg in (access, egress) if 'error' in leg), None)
        if bad:
            rejected.append({'route_index': i, 'error': f"터미널 연결 구간 조회 실패: {bad['error']}"})
            continue
        segments = access['segments'] + subs + egress['segments']
        items.append({
            'route_index': i, 'complete': True, 'kind': 'intercity', 'path_type': path.get('pathType'),
            'duration_min': access['duration_min'] + main_min + egress['duration_min'],
            'walking_distance_m': access['walking_distance_m'] + egress['walking_distance_m'],
            'fare_krw': access['fare_krw'] + main_fare + egress['fare_krw'],
            'transfer_count': max(0, sum(s.get('trafficType') not in (3, None) for s in segments) - 1),
            'board': info.get('firstStartStation'), 'alight': info.get('lastEndStation'),
            'legs': {'access_min': access['duration_min'], 'main_min': main_min, 'egress_min': egress['duration_min']},
            'segments': segments, 'provider_info': info})
    if not items:
        return _error('도시간 경로의 터미널 연결 구간을 찾지 못했습니다.', 'incomplete_route', partial=True,
                      rejected=rejected, items=[{'complete': False, 'provider_route': p[1]} for p in paths])
    items.sort(key=lambda r: r['duration_min'])
    return {'success': True, 'source': 'odsay', 'mode': 'transit', 'items': items, 'total': len(items),
            'partial': bool(rejected), 'rejected': rejected, 'live_arrival': False,
            'observed_at': datetime.now(timezone.utc).isoformat(),
            'note': ('도시간 구간(기차·버스)에 출발지→출발 터미널, 도착 터미널→목적지 구간을 이어 붙인 경로입니다. '
                     '소요 시간은 이동 시간의 합이며 열차·버스 출발시각까지의 대기와 환승 대기는 포함하지 않습니다. '
                     '요금은 일반석 기준입니다. 700m 이내 연결은 걸음 추정(estimated)입니다.')}


def route(params, geocode):
    if any(k in params for k in ('waypoints', 'avoid', 'priority')):
        return _error('waypoints/avoid/priority는 자동차 옵션입니다. 대중교통 결과는 table:sort로 정렬하세요.', 'invalid_params')
    try:
        start = _coord(params.get('origin'), geocode)
        end = _coord(params.get('destination'), geocode)
    except ValueError as exc:
        return _error(str(exc), 'invalid_params')
    ready, _ = check_api_key('odsay')
    if not ready:
        return _error('ODSAY_API_KEY가 필요합니다. 좌표 대신 장소명을 쓰면 KAKAO_REST_API_KEY도 필요합니다.', 'credentials_missing')
    payload = _search(start[0], start[1], end[0], end[1])
    result = normalize(payload)
    if result.get('error_type') == 'incomplete_route':
        result = _assemble_intercity(payload['result']['path'], start[:2], end[:2])
    result['origin'] = {'lng': start[0], 'lat': start[1], 'name': start[2]}
    result['destination'] = {'lng': end[0], 'lat': end[1], 'name': end[2]}
    return result
