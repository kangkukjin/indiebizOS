FROM python@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3
COPY requirements.lock /opt/requirements.lock
RUN python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: --require-hashes --no-compile -r /opt/requirements.lock \
 && python -m pip check \
 && python -c "from pathlib import Path; import sysconfig; Path('/opt/NanumGothic.ttf').symlink_to(next(Path(sysconfig.get_path('purelib'), 'koreanize_matplotlib').rglob('NanumGothic.ttf')))"
USER 65534:65534
