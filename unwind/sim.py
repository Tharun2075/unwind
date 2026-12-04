"""Deterministic synthetic run: six agents share one help-desk ``tickets`` table.

All data is synthetic (ticket titles from a fixed template list, team names, no
people). ``pricer-v2`` is redeployed as model ``pricer-v2.1-rc`` at a known
write and from then on quotes absurd prices. Other agents read those prices and
write priorities, owners, statuses and titles from them, so the damage spreads
second-hand.

Ground truth is tracked by the simulator itself, at value level: every field
value carries a bad flag; a write is bad if the agent is the bad model or if
any value the agent read in that task was bad. This file is the only place that
knows the truth; it is saved to results/ground_truth.json and used only by
``unwind stats`` and the tests, never by the investigator.
"""
import datetime as dt
import json
import os
import random
import re
import sqlite3

from .recorder import Recorder

AGENTS = {
    "triage": "triage-1.4",
    "pricer-v2": "pricer-v2.0",
    "owner-bot": "owner-bot-3",
    "sla-watch": "sla-watch-2.2",
    "dedup": "dedup-0.9",
    "summarizer": "summarizer-1.1",
}
BAD_AGENT = "pricer-v2"
BAD_MODEL = "pricer-v2.1-rc"

TITLES = [
    "Printer jams on floor {n}", "VPN drops every hour", "Invoice PDF shows wrong total",
    "Laptop battery swelling", "Email sync stuck on mobile", "Password reset link expired",
    "Shared drive is read-only", "Monitor flickers at {n} Hz", "Badge reader offline at gate {n}",
    "Payroll export missing column", "Wi-Fi weak in room {n}", "License renewal for design tool",
    "Calendar invites duplicated", "Docking station not charging", "Backup job failed on server {n}",
    "Quote request for {n} new chairs", "SSO login loops", "Projector needs new lamp",
    "CRM report times out", "Phone extension {n} silent",
]
TEAMS = ["desk-hardware", "desk-network", "desk-accounts", "desk-software"]
BASE_PRICE = {"P1": 900.0, "P2": 600.0, "P3": 300.0, "P4": 120.0}
PREFIX = re.compile(r"^\[[^\]]*\] ")

SCHEMA = """CREATE TABLE tickets (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, priority TEXT, owner TEXT,
    price_quote REAL, status TEXT, linked_ticket INTEGER)"""


def base_title(t):
    return PREFIX.sub("", t or "")


def team_for(title):
    t = title.lower()
    if any(k in t for k in ("vpn", "wi-fi", "sso", "email", "phone")):
        return "desk-network"
    if any(k in t for k in ("invoice", "payroll", "quote", "license")):
        return "desk-accounts"
    if any(k in t for k in ("crm", "calendar", "backup", "drive", "password")):
        return "desk-software"
    return "desk-hardware"


class SimClock:
    """Fake clock so the demo stores are byte-identical run to run."""

    def __init__(self, start=None):
        self.t = start or dt.datetime(2026, 12, 1, 8, 0, 0, tzinfo=dt.timezone.utc)

    def __call__(self):
        self.t += dt.timedelta(seconds=37)
        return self.t.isoformat()


def investigation_clock():
    """Clock for the demo's investigate + undo steps (after the simulated day)."""
    return SimClock(dt.datetime(2026, 12, 2, 9, 0, 0, tzinfo=dt.timezone.utc))


class Sim:
    """Wraps a Recorder and tracks ground truth next to it."""

    def __init__(self, rec: Recorder):
        self.rec = rec
        self.flag = {}            # (rid, col) -> bad?
        self.task_bad = {}        # agent -> bool (any bad read this task)
        self.agent_bad = set()
        self.truth = {}           # write id -> bad?
        self.direct = []          # bad agent's own bad writes
        self.human_edits = []
        self.after_turn = set()   # tickets written since the bad redeploy

    def begin(self, agent):
        self.rec.begin_task(agent, AGENTS[agent])
        self.task_bad[agent] = False

    def read(self, agent, rid, col):
        v = self.rec.read(agent, rid, col)
        if self.flag.get((rid, col)):
            self.task_bad[agent] = True
        return v

    def write(self, agent, rid, col, value):
        if self.rec.current(rid, col) == value:
            return None           # agents skip no-op writes
        wid = self.rec.write(agent, rid, col, value, model=AGENTS[agent])
        bad = agent in self.agent_bad or self.task_bad[agent]
        self.truth[wid] = bad
        if self.agent_bad:
            self.after_turn.add(rid)
        if agent in self.agent_bad:
            self.direct.append(wid)
        self.flag[(rid, col)] = bad
        return wid

    def delete(self, agent, rid):
        wid = self.rec.delete(agent, rid, model=AGENTS[agent])
        bad = agent in self.agent_bad or self.task_bad[agent]
        self.truth[wid] = bad
        for col in self.rec.data_cols:
            self.flag[(rid, col)] = bad
        return wid

    def human_edit(self, rid, col, value, note):
        """An outside edit: straight to SQLite, no Recorder."""
        self.rec.db.execute(f"UPDATE tickets SET {col} = ? WHERE id = ?", (value, rid))
        self.flag[(rid, col)] = False
        self.human_edits.append({"ticket": rid, "field": col, "value": value,
                                 "after_seq": self.rec._seq, "note": note})


def make_db(path, rows):
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.execute(SCHEMA)
    db.executemany("INSERT INTO tickets VALUES (?,?,?,?,?,?,?)", rows)
    db.commit()
    db.close()


def _remove_store(path):
    if os.path.isdir(path):
        import shutil
        shutil.rmtree(path)
    elif os.path.exists(path):
        os.remove(path)


def generate(out_dir=".", seed=7, n_tickets=300, n_writes=1200, turn_at=700,
             db_name="tickets.db", graph_name="unwind.rl", results_dir="results"):
    rng = random.Random(seed)
    db_path = os.path.join(out_dir, db_name)
    graph_path = os.path.join(out_dir, graph_name)
    _remove_store(graph_path)

    # --- seed tickets (not recorded: this is the state before agents start)
    rows, dup_pairs = [], []
    for i in range(1, n_tickets + 1):
        title = rng.choice(TITLES).format(n=rng.randint(2, 9))
        link = rng.randint(1, i - 1) if i > 1 and rng.random() < 0.3 else None   # "related to"
        rows.append([i, title, rng.choice(["P2", "P3", "P3", "P4"]), None, None, "new", link])
    for _ in range(14):                       # duplicates: b repeats a's title
        a, b = rng.sample(range(1, n_tickets + 1), 2)
        if any(x in p for p in dup_pairs for x in (a, b)):
            continue
        rows[b - 1][1] = rows[a - 1][1]
        dup_pairs.append((a, b))
        for c in rng.sample(range(1, n_tickets + 1), 2):   # tickets that link to the duplicate
            if c not in (a, b):
                rows[c - 1][6] = b
    make_db(db_path, rows)

    rec = Recorder(db_path, graph_path, clock=SimClock())
    sim = Sim(rec)
    alive = set(range(1, n_tickets + 1))
    hot = []

    def pick():
        live_hot = [t for t in hot[-40:] if t in alive]
        if live_hot and rng.random() < 0.65:
            return rng.choice(live_hot)
        return rng.choice(sorted(alive))

    def touch(rid):
        hot.append(rid)

    def act(agent, rid):
        """One task of one agent on ticket ``rid``: read what it needs, then write."""
        touch(rid)
        if agent == "triage":
            title = sim.read(agent, rid, "title")
            if "/escalated]" in title or "/$$$" in title:
                pr = "P1"                   # escalated or very expensive: page on-call
            elif "/watch]" in title or "/rel-P1]" in title:
                pr = "P2"                   # watched, or related to a P1 ticket
            else:
                pr = rng.choice(["P2", "P3", "P3", "P4"])
            sim.write(agent, rid, "priority", pr)
            if rng.random() < 0.5:
                sim.write(agent, rid, "status", "triaged")
        elif agent == "pricer-v2":
            pr = sim.read(agent, rid, "priority")
            base = BASE_PRICE.get(pr, 300.0)
            if BAD_AGENT in sim.agent_bad:
                price = round(base * rng.uniform(80, 150), 2)       # absurd quote
            else:
                price = round(base * rng.uniform(0.85, 1.15), 2)
            sim.write(agent, rid, "price_quote", price)
        elif agent == "owner-bot":
            pr = sim.read(agent, rid, "priority")
            price = sim.read(agent, rid, "price_quote")
            title = sim.read(agent, rid, "title")
            link_owner = _linked(sim, agent, rid, "owner")
            if price is not None and price > 5000:
                owner = "desk-finance-approvals"
            elif link_owner == "desk-finance-approvals":
                owner = link_owner          # keep related tickets with the same approver
            elif pr == "P1":
                owner = "desk-oncall"
            else:
                owner = team_for(title)
            sim.write(agent, rid, "owner", owner)
        elif agent == "sla-watch":
            price = sim.read(agent, rid, "price_quote")
            pr = sim.read(agent, rid, "priority")
            link_status = _linked(sim, agent, rid, "status")
            if pr == "P1" or (price or 0) > 2000:
                st = "escalated"
            elif link_status == "escalated":
                st = "watch"                # a related ticket is escalated
            elif (price or 0) > 700:
                st = "watch"
            else:
                st = "on-track"
            sim.write(agent, rid, "status", st)
        elif agent == "summarizer":
            pr = sim.read(agent, rid, "priority")
            st = sim.read(agent, rid, "status")
            sim.read(agent, rid, "owner")
            price = sim.read(agent, rid, "price_quote")
            title = sim.read(agent, rid, "title")
            link_pr = _linked(sim, agent, rid, "priority")
            tag = f"[{pr}/{st}]" if price is None or price < 5000 else f"[{pr}/{st}/$$$]"
            if link_pr == "P1":
                tag = tag[:-1] + "/rel-P1]"
            sim.write(agent, rid, "title", f"{tag} {base_title(title)}")

    weights = [("triage", 18), ("pricer-v2", 22), ("owner-bot", 14), ("sla-watch", 20),
               ("summarizer", 18), ("dedup", 8)]
    names = [w[0] for w in weights]
    cum = [w[1] for w in weights]
    turned = False
    turn_seq = None
    human_plan = sorted(rng.sample(range(turn_at + 40, n_writes - 20), 10))
    pending_dups = list(dup_pairs)
    cascade_at = turn_at + 150          # one scripted cascade along a chain of linked tickets
    cascade = None

    while rec._seq < n_writes:
        if not turned and rec._seq >= turn_at:
            turned = True
            AGENTS[BAD_AGENT] = BAD_MODEL
            sim.agent_bad.add(BAD_AGENT)
            turn_seq = rec._seq + 1
        if human_plan and rec._seq >= human_plan[0]:
            human_plan.pop(0)
            _human(sim, rng, alive)
        agent = rng.choices(names, weights=cum)[0]
        sim.begin(agent)
        if agent == "dedup":
            _dedup(sim, rng, pending_dups, alive)
            continue
        if cascade_at is not None and rec._seq >= cascade_at:
            cascade_at = None
            cascade = _cascade(sim, act, alive)
            continue
        act(agent, pick())

    rec.close()
    AGENTS[BAD_AGENT] = "pricer-v2.0"

    agent_writes = sorted(sim.truth)
    truth = {
        "note": "Ground truth from the simulator's own value flags. Used only by `unwind stats` and tests.",
        "seed": seed, "bad_agent": BAD_AGENT, "bad_model": BAD_MODEL, "turn_seq": turn_seq,
        "writes": len(agent_writes),
        "bad_writes": [w for w in agent_writes if sim.truth[w]],
        "direct_bad_writes": sim.direct,
        "human_edits": sim.human_edits,
        "duplicate_pairs": dup_pairs,
        "cascade_chain": list(cascade) if cascade else None,
    }
    rdir = os.path.join(out_dir, results_dir)
    os.makedirs(rdir, exist_ok=True)
    with open(os.path.join(rdir, "ground_truth.json"), "w") as f:
        json.dump(truth, f, indent=1)
    return {"db": db_path, "graph": graph_path, "turn_seq": turn_seq, "writes": len(agent_writes),
            "truth_path": os.path.join(rdir, "ground_truth.json")}


def _cascade(sim, act, alive):
    """A chain of related tickets A <- B <- C (B links to A, C links to B), none written
    since the bad redeploy and none with a bad quote. The agents work them in this order,
    each with its normal rules: a bad quote on A escalates A, which puts B on watch,
    which raises B's priority, which puts C on watch, and so on. Only A's price is bad,
    so the damage reaches B and C only through other agents' writes: a 4+ hop chain."""
    rows = sim.rec.db.execute(
        "SELECT b.linked_ticket, b.id, c.id FROM tickets b JOIN tickets c ON c.linked_ticket = b.id "
        "WHERE b.linked_ticket IS NOT NULL ORDER BY b.id, c.id").fetchall()
    for chain in rows:
        if len(set(chain)) == 3 and all(t in alive and t not in sim.after_turn for t in chain):
            break
    else:
        return None
    a, b, c = chain
    for agent, rid in [("pricer-v2", a), ("sla-watch", a), ("sla-watch", b), ("summarizer", b),
                       ("triage", b), ("sla-watch", c), ("summarizer", c), ("triage", c)]:
        sim.begin(agent)
        act(agent, rid)
    return chain


def _dedup(sim, rng, pending, alive):
    """Look at one candidate duplicate pair (same base title). Keep the ticket with
    the lower quote, delete the other, and re-link tickets that pointed at it."""
    agent = "dedup"
    pending[:] = [p for p in pending if p[0] in alive and p[1] in alive]
    if not pending:
        return
    a, b = rng.choice(pending)
    ta, tb = sim.read(agent, a, "title"), sim.read(agent, b, "title")
    pa, pb = sim.read(agent, a, "price_quote"), sim.read(agent, b, "price_quote")
    if pa is None or pb is None:
        return                      # wait until both are priced
    pending.remove((a, b))
    if base_title(ta) != base_title(tb):
        return
    keep, drop = (a, b) if pa <= pb else (b, a)
    linked = [r[0] for r in sim.rec.db.execute(
        "SELECT id FROM tickets WHERE linked_ticket = ? ORDER BY id", (drop,))]
    sim.delete(agent, drop)
    alive.discard(drop)
    for c in linked:
        sim.read(agent, c, "linked_ticket")
        sim.write(agent, c, "linked_ticket", keep)


def _linked(sim, agent, rid, col):
    """Read the linked ticket's field (if this ticket links to a live one)."""
    link = sim.read(agent, rid, "linked_ticket")
    if link is None or sim.rec.current(link, col) is None and sim.rec._row(link) is None:
        return None
    return sim.read(agent, link, col)


def _human(sim, rng, alive):
    """A support lead edits a few tickets by hand (no Recorder): fixes a quote, reassigns."""
    db = sim.rec.db
    rows = db.execute("SELECT id, price_quote, owner FROM tickets WHERE price_quote > 5000 ORDER BY id").fetchall()
    if rows and rng.random() < 0.6:
        r = rng.choice(rows)
        sim.human_edit(r[0], "price_quote", 450.0, "support lead corrected an absurd quote by hand")
    else:
        rid = rng.choice(sorted(alive))
        sim.human_edit(rid, "owner", "desk-escalations", "support lead reassigned by hand")
