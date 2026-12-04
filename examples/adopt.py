"""Adopt Unwind in 10 lines: route your agents' reads and writes through a Recorder."""
import sqlite3
from unwind.engine import Engine
from unwind.recorder import Recorder

db = sqlite3.connect("shop.db"); db.execute("CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY, price TEXT, note TEXT)")
db.execute("INSERT OR REPLACE INTO orders VALUES (1, '10.00', ''), (2, '20.00', '')"); db.commit()
# --- the 10 lines ---
with Recorder("shop.db", "shop.rl", table="orders", prefix="order") as rec:  # your DB + a provenance file
    rec.write("pricer", 1, "price", "0.01")                                  # a bad agent writes a bad price
    price = rec.read("summarizer", 1, "price")                               # another agent trusts it...
    rec.write("summarizer", 1, "note", f"bargain at {price}")                # ...and writes on top of it
    rec.begin_task("summarizer")                                             # next task: nothing read from pricer
    rec.write("summarizer", 2, "note", "normal order")                       # a good write by the same agent
    eng = Engine(rec)
    iid = eng.investigate("pricer")                                          # follow the taint through other agents
    eng.undo(iid)                                                            # revert only the tainted writes
    print(eng.counts(iid), [tuple(r) for r in rec.db.execute("SELECT * FROM orders ORDER BY id")])
