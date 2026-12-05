"""unwind: undo one bad AI agent's writes, and every write that trusted them."""
import argparse
import json
import os
import re
import signal
import sys
import time

from . import __version__, faults, sim, stats, tree
from . import graph as g
from .engine import Engine
from .explain import explain
from .recorder import ABSENT, Recorder
from .theme import paint, safe, use_colour

ANSI = re.compile(r"\033\[[0-9;]*[A-Za-z]")


class Out:
    """Print and keep a colour-free copy (for results/demo-output.txt)."""

    def __init__(self):
        self.buf = []
        self.colour = use_colour(sys.stdout)

    def __call__(self, s="", saved=None):
        """Print ``s``; keep ``saved`` (default ``s``) in the file copy. Timings go to the
        terminal only, so the committed demo-output.txt is byte-identical run to run."""
        print(s)
        if saved is not False:
            self.buf.append(ANSI.sub("", s if saved is None else saved))

    def text(self):
        return "\n".join(self.buf) + "\n"


def fmt_table(rows, maxw=48):
    rows = [[_cell(c, maxw) for c in r] for r in rows]
    w = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    lines = []
    for n, r in enumerate(rows):
        lines.append(" | ".join(c.ljust(w[i]) for i, c in enumerate(r)).rstrip())
        if n == 0:
            lines.append("-+-".join("-" * x for x in w))
    return lines


def _cell(v, maxw):
    s = "<absent>" if v is ABSENT else ("" if v is None else safe(v))
    return s if len(s) <= maxw else s[: maxw - 3] + "..."


def _open(a, clock=None):
    if not os.path.exists(a.db):
        sys.exit(f"unwind: {a.db} not found (run `unwind demo` first, or pass --db)")
    rec = Recorder(a.db, a.graph, table=a.table, prefix=a.prefix, clock=clock)
    return rec, Engine(rec)


def _since_for_model(rec, agent, model):
    r = g.rows(rec.gdb, "MATCH (:Agent {name: $a})-[:WROTE]->(w:Write {model: $m}) RETURN min(w.seq) AS s",
               {"a": agent, "m": model})
    if not r or r[0]["s"] is None:
        sys.exit(f"unwind: no write by {agent} with model {model!r}")
    return r[0]["s"]


def _counts_line(eng, iid):
    c = eng.counts(iid)
    reasons = ", ".join(f"{k} {v}" for k, v in sorted(c["reasons"].items()))
    return (f"{iid}: REVERT {c['REVERT']} (applied {c['applied']}), REVIEW {c['REVIEW']}"
            + (f" ({reasons})" if reasons else "") + f", KEEP {c['KEEP']}")


def _investigate(out, rec, eng, agent, since, max_hops, animate, timing=None):
    t = time.perf_counter()
    iid = eng.investigate(agent, since=since, max_hops=max_hops)
    dt = time.perf_counter() - t
    rows = eng.taint_rows(iid)
    head = f"Investigated {agent} since seq {since} (max {max_hops} hops)"
    out(f"{head} in {dt:.2f} s -> {iid}", saved=f"{head} -> {iid}")
    if timing is not None:
        timing["investigate_s"] = round(dt, 3)
    out("")
    lines = tree.show(agent, rows, animate=animate)
    out.buf.extend(ANSI.sub("", ln) for ln in lines)
    out("")
    out(_counts_line(eng, iid))
    return iid


def cmd_demo(a):
    out = Out()
    timing = {}
    folder = os.path.dirname(os.path.abspath(a.db))
    graph_path = os.path.join(folder, os.path.basename(a.graph))
    db_path = os.path.join(folder, os.path.basename(a.db))
    old_fp, old_copy = _stash_store(graph_path)
    old_db_fp, old_db_copy = _stash_store(db_path, db_fingerprint)
    t0 = time.perf_counter()
    m = sim.generate(folder, seed=a.seed, db_name=os.path.basename(a.db), graph_name=os.path.basename(a.graph),
                     results_dir=a.results)
    timing["generate_s"] = round(time.perf_counter() - t0, 3)
    out(f"unwind {__version__} demo: synthetic help desk, 6 agents, seed {a.seed}")
    out(f"Generated {m['writes']} recorded writes in {timing['generate_s']:.2f} s -> {a.db} + {a.graph}",
        saved=f"Generated {m['writes']} recorded writes -> {a.db} + {a.graph}")
    rec, eng = _open(a, clock=sim.investigation_clock())
    try:
        since = _since_for_model(rec, sim.BAD_AGENT, sim.BAD_MODEL)
        out(f"{sim.BAD_AGENT} was redeployed as {sim.BAD_MODEL}; its first write under that model is seq {since}.")
        out("")
        iid = _investigate(out, rec, eng, sim.BAD_AGENT, since, a.max_hops, a.animate, timing)
        t = time.perf_counter()
        rep = eng.undo(iid)
        timing["undo_s"] = round(time.perf_counter() - t, 3)
        out("")
        msg = f"Undo: {len(rep['applied'])} compare-and-set groups applied, {len(rep['cas_miss'])} misses"
        out(f"{msg} in {timing['undo_s']:.2f} s", saved=msg)
        out(_counts_line(eng, iid))
        again = eng.undo(iid)
        out(f"Undo again: {len(again['applied'])} applied (idempotent)")
        truth = json.load(open(m["truth_path"]))
        s = stats.compute(rec, eng, truth, iid=iid)
        timing["taint_query_ms_median"] = stats.time_taint_query(rec, iid)
    finally:
        rec.close()
    new_fp = store_fingerprint(graph_path)
    s["store_fingerprint"] = new_fp
    kept = _restore_if_same(graph_path, old_fp, old_copy, new_fp)
    # SQLite stamps its own library version into the file header, so another SQLite build
    # (another OS) writes different bytes for the same rows: same content -> keep the old bytes.
    _restore_if_same(db_path, old_db_fp, old_db_copy, db_fingerprint(db_path))
    out("")
    for ln in fmt_table([("measure", "value")] + stats.table(s), maxw=60):
        out(ln)
    tq = f"Taint query time, median of 7: {timing['taint_query_ms_median']} ms (results/timing.json, not committed)"
    out(tq, saved=False)
    out("")
    for ln in graph_answers_block(s, out.colour):
        out(ln)
    out("")
    out(f"Store {a.graph}: content fingerprint {new_fp[:16]}"
        + (" (same graph as the committed file, kept byte for byte)" if kept else ""),
        saved=f"Store {a.graph}: content fingerprint {new_fp[:16]}")
    out(f"Next: unwind review {iid}   |   unwind explain <write-id>   |   "
        f"relate -d {os.path.basename(a.graph)} \"MATCH ()-[v:VERDICT]->() RETURN v.kind, count(*)\"")
    rdir = os.path.join(folder, a.results)
    stats.save(s, os.path.join(rdir, "stats.json"))
    with open(os.path.join(rdir, "demo-output.txt"), "w") as f:
        f.write(out.text())
    timing["total_s"] = round(time.perf_counter() - t0, 3)
    stats.save(timing, os.path.join(rdir, "timing.json"))
    out(f"Total demo time {timing['total_s']:.1f} s; wrote {a.results}/stats.json, {a.results}/demo-output.txt "
        f"and {a.results}/timing.json")


def graph_answers_block(s, colour=False):
    """Path-pattern answers (unwind/queries/*.cypher), printed from the stats dict that becomes
    results/stats.json, so the demo and the file always agree."""
    review, contam = stats.graph_answer_tables(s)
    lines = [paint("Graph answers (Cypher path patterns on unwind.rl; every row: make graph-answers)",
                   "title", colour)]
    lines += fmt_table(review, maxw=60)
    lines += fmt_table(contam, maxw=60)
    why = s.get("why_path")
    if why and why["path"]:
        hops = [safe(p) for p in why["path"]]
        hops = [paint(h, "bad" if i == 0 else "review" if h.startswith(why["write"] + " ") else None, colour)
                for i, h in enumerate(hops)]
        lines.append(f"Why {why['write']} is in {paint('REVIEW', 'review', colour)} (one path, why-path.cypher):")
        lines.append("  " + " -> ".join(hops))
    return lines


def store_fingerprint(path):
    """SHA-256 of the graph's content (every node and relationship with its properties,
    sorted). Relate's .rl bytes differ run to run (snapshot and WAL layout); the content
    does not, and this is how we prove it."""
    import hashlib
    conn = g.connect(path, read_only=True)
    try:
        nodes = g.rows(conn, "MATCH (n) RETURN labels(n) AS l, properties(n) AS p")
        rels = g.rows(conn, "MATCH (a)-[r]->(b) RETURN type(r) AS t, properties(r) AS p, "
                            "labels(a) AS la, properties(a) AS pa, labels(b) AS lb, properties(b) AS pb")
    finally:
        conn.close()
    lines = sorted(json.dumps(x, sort_keys=True, default=str) for x in nodes)
    lines += sorted(json.dumps(x, sort_keys=True, default=str) for x in rels)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def db_fingerprint(path):
    """SHA-256 of a SQLite file's content (its SQL dump), independent of the SQLite build."""
    import hashlib
    import sqlite3
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return hashlib.sha256("\n".join(conn.iterdump()).encode()).hexdigest()
    finally:
        conn.close()


def _stash_store(path, fingerprint=None):
    """Fingerprint and copy an existing file before the demo replaces it."""
    if not os.path.isfile(path):
        return None, None
    import shutil
    import tempfile
    try:
        fp = (fingerprint or store_fingerprint)(path)
    except Exception:  # unreadable or foreign file: just regenerate
        return None, None
    fd, copy = tempfile.mkstemp(suffix=os.path.splitext(path)[1])
    os.close(fd)
    shutil.copyfile(path, copy)
    return fp, copy


def _restore_if_same(path, old_fp, old_copy, new_fp):
    """Keep the previous file byte for byte when the regenerated graph has the same content."""
    if not old_copy:
        return False
    import shutil
    try:
        if old_fp == new_fp:
            shutil.copyfile(old_copy, path)
            return True
        return False
    finally:
        os.remove(old_copy)


def cmd_investigate(a):
    out = Out()
    rec, eng = _open(a)
    try:
        since = a.since
        if a.model:
            since = _since_for_model(rec, a.agent, a.model)
        _investigate(out, rec, eng, a.agent, since or 0, a.max_hops, a.animate)
    finally:
        rec.close()


def cmd_undo(a):
    out = Out()
    rec, eng = _open(a)
    try:
        rep = eng.undo(a.incident, dry_run=a.dry_run)
        iid = rep["incident"]
        verb = "would apply" if a.dry_run else "applied"
        out(f"{iid}: {verb} {len(rep['applied'])} compare-and-set groups; {len(rep['cas_miss'])} "
            f"{'would miss' if a.dry_run else 'missed (now REVIEW: changed during undo)'}")
        for grp, ids, expected, restore in rep["applied"][: a.show]:
            if isinstance(restore, dict):
                out(f"  {grp}: row restored ({', '.join(ids)})")
            else:
                out(safe(f"  {grp}: {expected!r} -> {restore!r}  ({', '.join(ids)})"))
        if len(rep["applied"]) > a.show:
            out(f"  ... +{len(rep['applied']) - a.show} more")
        out(_counts_line(eng, iid))
        others = [i for i in eng.incidents() if i["id"] != iid]
        for o in others:
            out("Left intact: " + _counts_line(eng, o["id"]))
    finally:
        rec.close()


def cmd_review(a):
    out = Out()
    rec, eng = _open(a)
    try:
        iid, rows = eng.review(a.incident)
        out(f"{iid}: {len(rows)} write(s) need a human (never changed automatically); "
            "most downstream writes first")
        tbl = [("write", "downstream", "field", "reason", "bad value", "current", "later write by", "later value",
                "also in")]
        for r in rows:
            tbl.append((r["write"], r["downstream"], r["field"], r["reason"], r["bad"], r["current"],
                        r["later_agent"] or "", r["later_value"] if r["later_write"] else "",
                        ",".join(r["also"] or [])))
        for ln in fmt_table(tbl, maxw=40):
            out(ln)
        lf, key = eng.link_field, rec.key_col
        dangling = [] if lf not in rec.data_cols else rec.db.execute(
            f"SELECT t.{key}, t.{lf} FROM {rec.table} t LEFT JOIN {rec.table} x ON x.{key} = t.{lf} "
            f"WHERE t.{lf} IS NOT NULL AND x.{key} IS NULL ORDER BY t.{key}").fetchall()
        if dangling:
            out(f"Dangling links (point at a {rec.prefix} that does not exist): "
                + ", ".join(f"{rec.prefix} {d[0]} -> {d[1]}" for d in dangling))
    finally:
        rec.close()


def cmd_explain(a):
    conn = g.connect(a.graph, read_only=True)
    try:
        print("\n".join(safe(ln) for ln in explain(conn, a.write, use_llm=a.llm).split("\n")))
    except ValueError as e:
        sys.exit(f"unwind: {e}")
    finally:
        conn.close()


def cmd_faults(a):
    res = faults.run_all()
    colour = use_colour(sys.stdout)
    for ln in fmt_table(faults.table(res), maxw=70):
        ln = ln.replace("| PASS", "| " + paint("PASS", "revert", colour)).replace("| FAIL", "| " + paint("FAIL", "bad", colour))
        print(ln)
    n = sum(r["ok"] for r in res)
    print(f"{n}/{len(res)} scenarios pass")
    return 0 if n == len(res) else 1


def cmd_stats(a):
    tp = os.path.join(os.path.dirname(os.path.abspath(a.db)), a.results, "ground_truth.json")
    if not os.path.exists(tp):
        sys.exit(f"unwind: {tp} not found; stats need the simulator's ground truth (run `unwind demo`)")
    truth = json.load(open(tp))
    rec, eng = _open(a)
    try:
        s = stats.compute(rec, eng, truth, agent=a.agent)
    finally:
        rec.close()
    s["store_fingerprint"] = store_fingerprint(a.graph)
    for ln in fmt_table([("measure", "value")] + stats.table(s), maxw=60):
        print(ln)
    if s["review_reasons"]:
        print("REVIEW reasons: " + ", ".join(f"{k} {v}" for k, v in sorted(s["review_reasons"].items())))
    stats.save(s, os.path.join(os.path.dirname(tp), "stats.json"))


def main(argv=None):
    if hasattr(signal, "SIGPIPE"):  # quiet exit when piped into head
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    p = argparse.ArgumentParser(prog="unwind", description=__doc__)
    p.add_argument("--version", action="version", version=f"unwind {__version__}")
    p.add_argument("--db", default="tickets.db", help="target SQLite database (default tickets.db)")
    p.add_argument("--graph", default="unwind.rl", help="Relate provenance store (default unwind.rl)")
    p.add_argument("--table", default=None, help="table the store records (default: as saved in the store, else tickets)")
    p.add_argument("--prefix", default=None, help="record key prefix (default: as saved in the store, else ticket)")
    p.add_argument("--results", default="results", help="results folder next to --db (default results)")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("demo", help="generate the synthetic run, investigate, undo, print the scoreboard")
    d.add_argument("--seed", type=int, default=7)
    d.add_argument("--max-hops", type=int, default=8)
    d.add_argument("--animate", action="store_true", help="draw the taint tree one hop every 120 ms")
    d.set_defaults(fn=cmd_demo)

    i = sub.add_parser("investigate", help="find every write the agent caused, store TAINTED + VERDICT edges")
    i.add_argument("agent")
    i.add_argument("--since", type=int, help="first bad sequence number (default: all of the agent's writes)")
    i.add_argument("--model", help="start at the agent's first write made with this model")
    i.add_argument("--max-hops", type=int, default=8)
    i.add_argument("--animate", action="store_true")
    i.set_defaults(fn=cmd_investigate)

    u = sub.add_parser("undo", help="apply REVERT verdicts with compare-and-set")
    u.add_argument("incident", help="incident id (INC-<agent>) or agent name")
    u.add_argument("--dry-run", action="store_true")
    u.add_argument("--show", type=int, default=8, help="how many applied groups to list")
    u.set_defaults(fn=cmd_undo)

    r = sub.add_parser("review", help="print the human review queue")
    r.add_argument("incident")
    r.set_defaults(fn=cmd_review)

    e = sub.add_parser("explain", help="provenance path and verdicts of one write")
    e.add_argument("write")
    e.add_argument("--llm", action="store_true", help="add a 3-line model explanation (needs an API key)")
    e.set_defaults(fn=cmd_explain)

    f = sub.add_parser("faults", help="run the six fault scenarios and print a PASS/FAIL table")
    f.set_defaults(fn=cmd_faults)

    s = sub.add_parser("stats", help="ground-truth scoreboard (writes results/stats.json)")
    s.add_argument("--agent", default=None)
    s.set_defaults(fn=cmd_stats)

    a = p.parse_args(argv)
    try:
        return a.fn(a) or 0
    except ValueError as exc:
        sys.exit(f"unwind: {exc}")


if __name__ == "__main__":
    sys.exit(main())
