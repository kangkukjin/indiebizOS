"""외부 인덱스 없이 실제 pip로 전용·공용 전이 의존성의 설치 위치를 확인한다."""
import csv
import io
import zipfile
from importlib.metadata import version

import pytest

from part_libraries import install_libraries


def wheel(directory, name, number, dependencies=()):
    module = name.replace("-", "_")
    info = f"{module}-{number}.dist-info"
    filename = directory / f"{module}-{number}-py3-none-any.whl"
    files = {
        module + "/__init__.py": "",
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {number}\n" +
                            "".join(f"Requires-Dist: {d}\n" for d in dependencies),
        f"{info}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = f"{info}/RECORD"
    rows = io.StringIO()
    csv.writer(rows).writerows((path, "", "") for path in [*files, record])
    with zipfile.ZipFile(filename, "w") as archive:
        for path, content in {**files, record: rows.getvalue()}.items():
            archive.writestr(path, content)


def test_private_install_respects_common_transitive_and_constraints(tmp_path, monkeypatch):
    directory, index = tmp_path / "package", tmp_path / "wheels"
    directory.mkdir()
    index.mkdir()
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("PIP_FIND_LINKS", str(index))
    common = version("filelock")
    wheel(index, "filelock", common)
    wheel(index, "edition-child", "1.0", ["filelock"])
    wheel(index, "edition-parent", "1.0", ["edition-child"])
    requirements = directory / "requirements.txt"
    requirements.write_text("edition-parent")
    install_libraries(directory, requirements)
    libraries = directory / ".libraries"
    assert (libraries / "edition_parent").is_dir() and (libraries / "edition_child").is_dir()
    assert not list(libraries.glob("filelock*"))
    assert version("filelock") == common
    requirements.write_text("filelock==0.1")
    with pytest.raises(ValueError, match="부품 의존성 설치 실패"):
        install_libraries(directory, requirements)
