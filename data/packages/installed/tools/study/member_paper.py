"""회원의 논문 내려받기 — 허브가 턴 안의 임시 자리에 받아 회원의 자리(자기 기기, 또는 허브의 회원 폴더)에 놓는다.

주인 턴의 내려받기는 프로젝트의 papers/ 에 남지만, 회원의 파일은 회원의 것이다(2026-12-10 주인 결정). 받는 길은
핸들러의 것을 그대로 쓰고(파일 이름 검사 포함), 놓는 일은 회원 쓰기 봉투가 맡는다.
"""
import base64
from pathlib import Path

from common.pkg_utils import load_singleton


class _Turn:
    """핸들러가 받을 폴더를 묻는 자리 — 이 턴의 임시 작업 폴더만 돌려준다."""
    def __init__(self, workspace):
        self.workspace = Path(workspace)

    def resolve_path(self, name):
        return str(self.workspace / Path(str(name)).name)


def download(params, command, exchange, workspace):
    handler = load_singleton(__file__, 'handler', module_key='study_member_paper_handler')
    wanted = {k: v for k, v in params.items() if k in ('source', 'arxiv_id', 'id', 'pmcid', 'filename')}
    try:
        result = handler._paper_download(wanted, _Turn(workspace))
    except Exception as exc:
        return {'success': False, 'error': '논문을 받지 못했습니다: ' + type(exc).__name__}
    if not isinstance(result, dict) or result.get('success') is not True:
        error = (result or {}).get('error') if isinstance(result, dict) else None
        return {'success': False, 'error': error or '논문을 받지 못했습니다'}
    local = Path(result['path'])
    if not local.is_file() or Path(workspace) not in local.parents:
        return {'success': False, 'error': '받은 파일을 찾지 못했습니다'}
    size = local.stat().st_size
    if size > 32 * 1024 * 1024:
        return {'success': False, 'error': '논문 파일이 32MB를 넘어 회원 폴더로 옮길 수 없습니다'}
    dest = 'papers/' + local.name
    receipt = exchange({'op': 'write', 'path': dest, 'encoding': 'base64',
                        'content': base64.b64encode(local.read_bytes()).decode('ascii')})
    local.unlink()
    if receipt.get('success') is not True:
        return receipt   # 승인 거절·용량 한도를 성공으로 바꾸지 않는다
    path = receipt.get('path', dest)
    return {'success': True, 'path': path, 'bytes': size, 'saved': True,
            'files': [{'path': path, 'bytes': size, 'on': 'body'}],
            'message': f'논문을 회원 폴더의 {path} 에 저장했습니다. 본문은 [self:read]{{path: "{path}"}} 로 읽습니다.'}
