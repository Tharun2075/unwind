"""SQLAlchemy ORM adapter: record the reads and writes your agents already make through a Session.

    rec = Recorder("shop.db", "shop.rl", table="orders", prefix="order")   # same SQLite file as the engine
    track(Session, rec)                                # Session = sessionmaker(engine), or the Session class
    with Session(info={"agent": "pricer"}) as s: ...    # name the agent per session

Captured: every row of ``rec.table`` the session loads through the ORM (each loaded column counts as
read by the session's agent), every changed column of those objects and every ORM delete. Writes are
recorded when the transaction commits; a rolled-back flush leaves nothing. One transaction is one task.
Refused: sessions with ``expire_on_commit=False``. They reuse values cached in an earlier
transaction without loading them again, so a write built on a bad value would go unrecorded.
Not captured: INSERTs (new rows), Core or ``text()`` UPDATE/DELETE statements, bulk ``update()`` /
``delete()``, other tables, and values the agent got some other way. SQLite only (the Recorder and the
undo use ``sqlite3`` on the same file).
"""
from sqlalchemy import event, inspect
from sqlalchemy.orm import Mapper

_REC = "unwind_recorder"
_PENDING = "unwind_pending"
_NO_EXPIRE = ("unwind: expire_on_commit=False is not supported; a value cached in an earlier transaction "
              "is reused without a load, so the read behind a write would be missed")


def track(session_factory, rec, agent_key: str = "agent"):
    """Listen on ``session_factory``; sessions with ``info[agent_key]`` set are recorded into ``rec``."""
    if getattr(session_factory, "kw", {}).get("expire_on_commit") is False:
        raise ValueError(_NO_EXPIRE)

    def ours(session):
        return session is not None and session.info.get(_REC) is rec and session.info.get(agent_key)

    def columns(st):
        for prop in st.mapper.column_attrs:
            name = prop.columns[0].name
            if name in rec.data_cols:
                yield prop.key, name

    def on_load(target, context, attrs=None):
        st = inspect(target)
        agent = ours(st.session)
        if not agent or st.mapper.local_table.name != rec.table:
            return
        for key, name in columns(st):
            if key in st.dict and (attrs is None or key in attrs):
                rec.note_read(agent, st.identity[0], name, st.dict[key])

    @event.listens_for(session_factory, "after_begin")
    def begin(session, transaction, connection):
        if session.info.get(agent_key) and not session.expire_on_commit:
            raise ValueError(_NO_EXPIRE)
        if session.info.get(agent_key) and session.info.get(_PENDING) is None:
            session.info[_REC] = rec
            session.info[_PENDING] = []
            rec.begin_task(session.info[agent_key])

    @event.listens_for(session_factory, "after_flush")
    def flushed(session, flush_context):
        agent = ours(session)
        if not agent:
            return
        reads = list(rec._reads.get(agent, []))   # what the agent had read when it wrote
        for obj in session.dirty:
            st = inspect(obj)
            if st.mapper.local_table.name != rec.table:
                continue
            for key, name in columns(st):
                hist = st.attrs[key].history
                if hist.added and hist.has_changes():
                    old = hist.deleted[0] if hist.deleted else rec.current(st.identity[0], name)
                    session.info[_PENDING].append(("SET", st.identity[0], name, old, hist.added[0], reads))
        for obj in session.deleted:
            st = inspect(obj)
            if st.mapper.local_table.name == rec.table:
                session.info[_PENDING].append(("DELETE", st.identity[0], None, rec._row(st.identity[0]), None, reads))

    @event.listens_for(session_factory, "after_commit")
    def committed(session):
        agent = ours(session)
        pending = session.info.pop(_PENDING, None)
        if not agent or pending is None:
            return
        for kind, rid, name, old, new, reads in pending:
            now = rec._reads[agent]
            rec._reads[agent] = reads
            if kind == "SET":
                rec.note_write(agent, rid, name, old, new)
            else:
                rec.note_delete(agent, rid, old)
            rec._reads[agent] = now
        rec.flush()

    @event.listens_for(session_factory, "after_rollback")
    def rolled_back(session):
        session.info.pop(_PENDING, None)

    event.listen(Mapper, "load", on_load)
    event.listen(Mapper, "refresh", on_load)
    return rec
