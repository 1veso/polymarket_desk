import os, sys, pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

@pytest.fixture
def desk(tmp_path, monkeypatch):
    from btc5m import config as C
    monkeypatch.setattr(C, "DATA_DB", str(tmp_path / "data.db"))
    monkeypatch.setattr(C, "DESK_DB", str(tmp_path / "desk.db"))
    monkeypatch.setattr(C, "RUN_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(C, "ENABLED_PLAYS", {"A", "B", "C"})
    monkeypatch.setattr(C, "HEARTBEAT", str(tmp_path / "run" / "hb.json"))
    from btc5m.app import Desk
    d = Desk(); d.started_ms = 0
    yield d

@pytest.fixture
def make_desk(tmp_path, monkeypatch):
    from btc5m import config as C
    monkeypatch.setattr(C, "DATA_DB", str(tmp_path / "data.db"))
    monkeypatch.setattr(C, "DESK_DB", str(tmp_path / "desk.db"))
    monkeypatch.setattr(C, "RUN_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(C, "ENABLED_PLAYS", {"A", "B", "C"})
    from btc5m.app import Desk
    def mk():
        d = Desk(); d.started_ms = 0; return d
    return mk
