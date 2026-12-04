"""Six fault scenarios (TEST PLAN T4). Each runs in its own temp folder with a tiny
tickets table, a Recorder, the real investigate + undo, and then checks BOTH the
VERDICT edges stored in Relate and the resulting SQLite values.

``unwind faults`` prints the table; tests/test_faults.py asserts the same checks.
"""
import os
import shutil
import sqlite3
import tempfile

from . import graph as g
from .engine import Engine
from .recorder import Recorder
from .sim import SCHEMA

P, Q = "pricer-v2", "quoter-x"   # bad actors
GOOD = ["triage", "sla-watch", "owner-bot", "dedup", "summarizer"]


class Box:
    """A small world: N tickets, a Recorder, helpers to script agent steps."""

    def __init__(self, n=4, folder=None):
        self._own = folder is None
        self.dir = folder or tempfile.mkdtemp(prefix="unwind-fault-")
        self.db_path = os.path.join(self.dir, "tickets.db")
        self.rl_path = os.path.join(self.dir, "unwind.rl")
        db = sqlite3.connect(self.db_path)
        db.execute(SCHEMA)
        for i in range(1, n + 1):
            db.execute("INSERT INTO tickets VALUES (?,?,?,?,?,?,?)",
                       (i, f"ticket {i}", "P3", "desk-hardware", 300.0, "new", None))
        db.commit()
        db.close()
        self.rec = Recorder(self.db_path, self.rl_path)
        self.eng = Engine(self.rec)

    def step(self, agent, reads=(), writes=(), delete=None):
        """One agent task: read (rid, col) pairs, then write (rid, col, value) triples."""
        self.rec.begin_task(agent, f"{agent}-model")
        for rid, col in reads:
            self.rec.read(agent, rid, col)
        ids = [self.rec.write(agent, rid, col, val) for rid, col, val in writes]
        if delete is not None:
            ids.append(self.rec.delete(agent, delete))
        return ids

    def outside(self, rid, col, val):
        self.rec.db.execute(f"UPDATE tickets SET {col} = ? WHERE id = ?", (val, rid))

    def val(self, rid, col):
        r = self.rec.db.execute(f"SELECT {col} FROM tickets WHERE id = ?", (rid,)).fetchone()
        return None if r is None else r[0]

    def exists(self, rid):
        return self.rec.db.execute("SELECT 1 FROM tickets WHERE id = ?", (rid,)).fetchone() is not None

    def verdict(self, inc, wid):
        r = g.rows(self.rec.gdb, "MATCH (:Incident {id: $i})-[v:VERDICT]->(:Write {id: $w}) "
                                 "RETURN v.kind AS kind, v.reason AS reason, v.applied AS applied, "
                                 "v.also_tainted_by AS also", {"i": inc, "w": wid})
        return r[0] if r else None

    def hops(self, inc, wid):
        r = g.rows(self.rec.gdb, "MATCH (:Incident {id: $i})-[t:TAINTED]->(:Write {id: $w}) RETURN t.hops AS h",
                   {"i": inc, "w": wid})
        return r[0]["h"] if r else None

    def close(self):
        self.rec.close()
        if self._own:
            shutil.rmtree(self.dir, ignore_errors=True)


def _v(box, inc, wid):
    v = box.verdict(inc, wid)
    if v is None:
        return "none"
    s = v["kind"] if v["kind"] != "REVIEW" else f"REVIEW:{v['reason']}"
    return s + ("*" if v["applied"] else "")


def _result(name, checks):
    """checks: list of (label, expected, got)."""
    ok = all(e == g_ for _, e, g_ in checks)
    exp = "; ".join(f"{lbl}={e}" for lbl, e, _ in checks)
    got = "; ".join(f"{lbl}={g_}" for lbl, _, g_ in checks)
    return {"scenario": name, "expected": exp, "got": got, "ok": ok, "checks": checks}


# ---------------------------------------------------------------- scenarios
def later_good_write(folder=None):
    b = Box(folder=folder)
    bad, = b.step(P, reads=[(1, "priority")], writes=[(1, "price_quote", 99999.0)])
    good, = b.step("triage", reads=[(1, "title")], writes=[(1, "price_quote", 320.0)])   # did not read P's value
    inc = b.eng.investigate(P)
    b.eng.undo(inc)
    res = _result("later good write", [
        ("bad", "REVIEW:later-good-write", _v(b, inc, bad)),
        ("good", "KEEP", _v(b, inc, good)),
        ("t1.price", 320.0, b.val(1, "price_quote")),
    ])
    b.close()
    return res


def two_fields_one_row(folder=None):
    b = Box(folder=folder)
    w_price, w_status = b.step(P, reads=[(1, "priority")],
                               writes=[(1, "price_quote", 88888.0), (1, "status", "closed")])
    good, = b.step("triage", writes=[(1, "status", "open")])
    inc = b.eng.investigate(P)
    b.eng.undo(inc)
    res = _result("two fields of one row", [
        ("price", "REVERT*", _v(b, inc, w_price)),
        ("status", "REVIEW:later-good-write", _v(b, inc, w_status)),
        ("t1.price", 300.0, b.val(1, "price_quote")),
        ("t1.status", "open", b.val(1, "status")),
        ("good", "KEEP", _v(b, inc, good)),
    ])
    b.close()
    return res


def two_hop(folder=None):
    b = Box(folder=folder)
    w0, = b.step(P, writes=[(1, "price_quote", 77777.0)])
    w1, = b.step("sla-watch", reads=[(1, "price_quote")], writes=[(1, "status", "escalated")])
    w2, = b.step("owner-bot", reads=[(1, "status")], writes=[(2, "owner", "desk-oncall")])
    clean, = b.step("triage", reads=[(3, "title")], writes=[(3, "priority", "P2")])
    inc = b.eng.investigate(P)
    b.eng.undo(inc)
    res = _result("two-hop dependency", [
        ("hops", "0,1,2", ",".join(str(b.hops(inc, w)) for w in (w0, w1, w2))),
        ("verdicts", "REVERT*,REVERT*,REVERT*", ",".join(_v(b, inc, w) for w in (w0, w1, w2))),
        ("values", "300.0,new,desk-hardware",
         f"{b.val(1, 'price_quote')},{b.val(1, 'status')},{b.val(2, 'owner')}"),
        ("clean", "KEEP", _v(b, inc, clean)),
        ("t3.priority", "P2", b.val(3, "priority")),
    ])
    b.close()
    return res


def two_bad_actors(folder=None):
    b = Box(folder=folder)
    wp, = b.step(P, writes=[(1, "price_quote", 55555.0)])
    wq, = b.step(Q, writes=[(2, "price_quote", 44444.0)])
    ws, = b.step("sla-watch", reads=[(1, "price_quote"), (2, "price_quote")], writes=[(3, "status", "escalated")])
    ip = b.eng.investigate(P)
    iq = b.eng.investigate(Q)
    rep = b.eng.undo(ip)                 # undo P only
    q_pending = g.rows(b.rec.gdb, "MATCH (:Incident {id: $i})-[v:VERDICT {kind: 'REVERT'}]->(w:Write) "
                                  "WHERE v.applied = false RETURN w.id AS w", {"i": iq})
    res = _result("two bad actors P and Q", [
        ("shared write tainted by", "INC-pricer-v2,INC-quoter-x",
         ",".join(sorted([ip] + (b.verdict(ip, ws) or {}).get("also", [])))),
        ("undo P applied", 2, len(rep["applied"])),
        ("t1.price", 300.0, b.val(1, "price_quote")),
        ("t3.status", "new", b.val(3, "status")),
        ("t2.price (Q left intact)", 44444.0, b.val(2, "price_quote")),
        ("Q still pending", [wq], [r["w"] for r in q_pending]),
    ])
    b.close()
    return res


def delete_with_cascade(folder=None):
    b = Box(n=4, folder=folder)
    b.rec.db.execute("UPDATE tickets SET title = 'ticket 1', linked_ticket = 2 WHERE id = 3")
    b.rec.db.execute("UPDATE tickets SET title = 'ticket 1' WHERE id = 2")
    wp, = b.step(P, writes=[(2, "price_quote", 66666.0)])
    # dedup compares the two duplicates' prices (reads P's bad value), deletes the "dearer" one,
    # and re-links ticket 3 from the deleted ticket to the kept one
    ids = b.step("dedup", reads=[(1, "price_quote"), (2, "price_quote")], delete=2)
    wdel = ids[0]
    b.rec.begin_task("dedup")
    b.rec.read("dedup", 1, "price_quote")
    b.rec.read("dedup", 2, "price_quote")
    b.rec.read("dedup", 3, "linked_ticket")
    wlink = b.rec.write("dedup", 3, "linked_ticket", 1)
    inc = b.eng.investigate(P)
    b.eng.undo(inc)
    res = _result("delete with cascade", [
        ("delete", "REVERT*", _v(b, inc, wdel)),
        ("t2 restored", True, b.exists(2)),
        ("t2.price", 300.0, b.val(2, "price_quote")),
        ("relink", "REVIEW:depends-on-deleted", _v(b, inc, wlink)),
        ("t3.linked_ticket", 1, b.val(3, "linked_ticket")),
        ("bad price", "REVERT*", _v(b, inc, wp)),
    ])
    b.close()
    return res


def outside_edit(folder=None):
    b = Box(folder=folder)
    wp, = b.step(P, writes=[(1, "price_quote", 99999.0)])
    b.outside(1, "price_quote", 450.0)      # support lead fixes it by hand, no Recorder
    wp2, = b.step(P, writes=[(2, "price_quote", 12345.0)])
    inc = b.eng.investigate(P)
    b.eng.undo(inc)
    res = _result("edit from outside", [
        ("bad", "REVIEW:outside-edit", _v(b, inc, wp)),
        ("t1.price", 450.0, b.val(1, "price_quote")),
        ("control", "REVERT*", _v(b, inc, wp2)),
        ("t2.price", 300.0, b.val(2, "price_quote")),
    ])
    b.close()
    return res


SCENARIOS = [later_good_write, two_fields_one_row, two_hop, two_bad_actors, delete_with_cascade, outside_edit]


def run_all():
    return [s() for s in SCENARIOS]


def table(results):
    rows = [("scenario", "expected", "got", "result")]
    for r in results:
        rows.append((r["scenario"], r["expected"], r["got"], "PASS" if r["ok"] else "FAIL"))
    return rows
