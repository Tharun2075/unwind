"""Adopt Unwind in an existing SQLAlchemy app: 3 lines, your ORM code stays as it is."""
from sqlalchemy import String, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from unwind.adapters.sqlalchemy import track
from unwind.engine import Engine
from unwind.recorder import Recorder


class Base(DeclarativeBase):
    pass


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    price: Mapped[str] = mapped_column(String)
    note: Mapped[str] = mapped_column(String, default="")


engine = create_engine("sqlite:///shop.db")
Base.metadata.create_all(engine)
Session = sessionmaker(engine)
with Session.begin() as s:
    s.merge(Order(id=1, price="10.00", note="")); s.merge(Order(id=2, price="20.00", note=""))

# --- the 3 lines ---
rec = Recorder("shop.db", "shop.rl", table="orders", prefix="order")  # a provenance file beside your DB
track(Session, rec)                                                    # record every session from this factory
agent = lambda name: Session(info={"agent": name})                     # one agent per session

with agent("pricer") as s:                                    # a bad agent writes a bad price
    s.get(Order, 1).price = "0.01"; s.commit()
with agent("summarizer") as s:                                # another agent trusts it...
    o = s.get(Order, 1); o.note = f"bargain at {o.price}"; s.commit()
with agent("summarizer") as s:                                # ...a later task, nothing read from pricer
    s.get(Order, 2).note = "normal order"; s.commit()

eng = Engine(rec)
iid = eng.investigate("pricer")
eng.undo(iid)
print(eng.counts(iid), [tuple(r) for r in rec.db.execute("SELECT * FROM orders ORDER BY id")])
rec.close()
