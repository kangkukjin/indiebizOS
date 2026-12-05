"""도구 빌드와 부품 설치가 같은 배포 이름·공용 의존성 선언을 읽는다."""
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def entries(path):
    for line in path.read_text(encoding="utf-8").splitlines():
        value = line.partition("#")[0].strip()
        if value:
            try:
                req = Requirement(value)
            except ValueError as exc:
                raise ValueError(f"{path}: {value}") from exc
            yield canonicalize_name(req.name), req, value


def shared_files(backend):
    return [backend / filename for filename in ("requirements-core.txt", "requirements-tools-shared.txt")]
