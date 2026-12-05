"""The README's "Adopt it in 10 lines" example must run and do what it says."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_adopt_example_runs(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    out = subprocess.run([sys.executable, str(ROOT / "examples" / "adopt.py")], cwd=tmp_path, env=env,
                         capture_output=True, text=True, check=True).stdout
    assert "'REVERT': 2" in out and "'KEEP': 1" in out and "'applied': 2" in out
    # bad price and the note built on it are reverted; the good note on order 2 is untouched
    assert "(1, '10.00', '')" in out and "(2, '20.00', 'normal order')" in out


def test_sqlalchemy_adapter_two_agents(tmp_path):
    pytest = __import__("pytest")
    pytest.importorskip("sqlalchemy")
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    out = subprocess.run([sys.executable, str(ROOT / "examples" / "sqlalchemy_adopt.py")], cwd=tmp_path, env=env,
                         capture_output=True, text=True, check=True).stdout
    assert "'REVERT': 2" in out and "'KEEP': 1" in out and "'applied': 2" in out
    assert "(1, '10.00', '')" in out and "(2, '20.00', 'normal order')" in out


def test_sqlalchemy_rollback_and_untracked_session_leave_nothing(tmp_path):
    pytest = __import__("pytest")
    pytest.importorskip("sqlalchemy")
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from unwind import graph as g
    from unwind.adapters.sqlalchemy import track
    from unwind.recorder import Recorder

    db = tmp_path / "t.db"
    eng = create_engine(f"sqlite:///{db}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE orders (id INTEGER PRIMARY KEY, price TEXT, note TEXT)"))
        c.execute(text("INSERT INTO orders VALUES (1, '10.00', '')"))
    from sqlalchemy.orm import DeclarativeBase

    class Base(DeclarativeBase):
        pass
    Base.metadata.reflect(eng, only=["orders"])

    class Order(Base):
        __table__ = Base.metadata.tables["orders"]
    Session = sessionmaker(eng)
    rec = track(Session, Recorder(str(db), str(tmp_path / "t.rl"), table="orders", prefix="order"))
    with Session(info={"agent": "pricer"}) as s:
        s.get(Order, 1).price = "0.01"; s.flush(); s.rollback()      # flushed, then rolled back
    with Session() as s:                                             # no agent: not recorded
        s.get(Order, 1).note = "manual"; s.commit()
    with Session(info={"agent": "pricer"}) as s:
        s.delete(s.get(Order, 1)); s.commit()
    rec.flush()
    rows = g.rows(rec.gdb, "MATCH (a:Agent)-[:WROTE]->(w:Write) RETURN a.name AS a, w.kind AS k, w.row AS row")
    assert [(r["a"], r["k"]) for r in rows] == [("pricer", "DELETE")]
    assert '"note": "manual"' in rows[0]["row"] and '"price": "10.00"' in rows[0]["row"]
    rec.close()


def test_sqlalchemy_refuses_expire_on_commit_false(tmp_path):
    """A session that keeps values cached across commits would hide the read behind a write: refused."""
    pytest = __import__("pytest")
    pytest.importorskip("sqlalchemy")
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from unwind.adapters.sqlalchemy import track
    from unwind.recorder import Recorder

    db = tmp_path / "t.db"
    eng = create_engine(f"sqlite:///{db}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE orders (id INTEGER PRIMARY KEY, price TEXT, note TEXT)"))
    rec = Recorder(str(db), str(tmp_path / "t.rl"), table="orders", prefix="order")
    with pytest.raises(ValueError, match="expire_on_commit"):
        track(sessionmaker(eng, expire_on_commit=False), rec)
    Session = sessionmaker(eng)
    track(Session, rec)
    with Session(info={"agent": "pricer"}, expire_on_commit=False) as s:   # per-session override
        with pytest.raises(ValueError, match="expire_on_commit"):
            s.execute(text("SELECT 1"))
    with Session(info={"agent": "pricer"}) as s:                            # the default still works
        s.execute(text("SELECT 1"))
    rec.close()
