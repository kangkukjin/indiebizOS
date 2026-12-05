"""재기동 선행 점검 — 도는 턴을 모르고 죽이지 않는다 (2026-08-23)

2026-08-23 하루에 라이브 턴이 두 번 끊겼다. 원인이 다르다:
  ① `backend/test_*.py` 신규 생성 → WatchFiles 리로드 → 30회차 턴 절단.
     서버가 막을 수 있는 부류라 `api.py` 의 `reload_excludes` 로 봉했다(test_reload_scope).
  ② **해마 모델 교체 절차 자체** — 재색인 후 백엔드를 명시적으로 kill/재기동해야 하는데
     그 절차에 "지금 도는 턴이 있나"를 묻는 단계가 없었다(episode 1673 절단·좌초).
②는 죽이는 쪽이 사람이라 서버가 못 막는다. 방어는 **죽이기 전에 묻는 단계**로 선다.

수리 사본이 없어진 뒤(2026-12-03)로는 도는 턴만 본다 — 확정하지 않고 죽은 변경은 세대 감시자가 되돌린다.

실행: .venv/bin/python -m pytest backend/test_preflight_restart.py
"""
import importlib.util
import os
import sqlite3
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCRIPT = os.path.join(_ROOT, "scripts", "preflight_restart.py")


@pytest.fixture(scope="module")
def pf():
    if not os.path.exists(_SCRIPT):
        pytest.fail("scripts/preflight_restart.py 가 없다 — 선행 점검이 사라졌다")
    spec = importlib.util.spec_from_file_location("_preflight", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_preflight"] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_pulse(path, rows):
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE episode_log (id INTEGER PRIMARY KEY, started_at TEXT, "
                 "ended_at TEXT, agent TEXT, user_message TEXT)")
    conn.executemany("INSERT INTO episode_log VALUES (?,?,?,?,?)", rows)
    conn.commit()
    conn.close()


def test_P1_도는_턴이_있으면_막는다(pf, tmp_path, monkeypatch):
    db = tmp_path / "world_pulse.db"
    _make_pulse(db, [(1, "10:40", None, "system_ai", "뭔가 고쳐")])
    monkeypatch.setattr(pf, "PULSE_DB", db)
    assert pf.check(verbose=False) == 1


def test_P2_끝난_턴만_있으면_통과(pf, tmp_path, monkeypatch):
    db = tmp_path / "world_pulse.db"
    _make_pulse(db, [(1, "10:40", "10:45", "system_ai", "끝난 턴")])
    monkeypatch.setattr(pf, "PULSE_DB", db)
    assert pf.check(verbose=False) == 0


def test_P3_판정_불능은_통과가_아니다(pf, tmp_path, monkeypatch):
    monkeypatch.setattr(pf, "PULSE_DB", tmp_path / "missing.db")
    assert pf.check(verbose=False) == 2
