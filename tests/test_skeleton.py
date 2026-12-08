from pathlib import Path

from jobradar.__main__ import main
from jobradar.config import Settings, load_dotenv
from jobradar.db import connect, init_db


def test_init_db_is_idempotent(tmp_path: Path):
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    init_db(conn)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"runs", "source_runs", "postings", "posting_sources", "classifications"} <= tables
    assert conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == "1"


def test_run_records_ok(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JOBRADAR_DB", str(tmp_path / "j.db"))
    monkeypatch.setenv("JOBRADAR_LOG_DIR", str(tmp_path / "logs"))
    assert main(["run", "--source", "none"]) == 0
    assert main(["run", "--source", "none"]) == 0
    conn = connect(tmp_path / "j.db")
    rows = conn.execute("SELECT status FROM runs").fetchall()
    assert [r[0] for r in rows] == ["ok", "ok"]
    assert any((tmp_path / "logs").iterdir())


def test_dotenv_parsing_and_env_precedence(tmp_path: Path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# comment\nREED_API_KEY='abc'\nJOBRADAR_DB=x.db\n")
    assert load_dotenv(env)["REED_API_KEY"] == "abc"
    monkeypatch.setenv("JOBRADAR_DB", "y.db")
    s = Settings.load(env)
    assert s.reed_api_key == "abc"
    assert s.db_path == Path("y.db")
