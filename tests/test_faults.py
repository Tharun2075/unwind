"""TEST PLAN: six fault scenarios, Cypher taint == pure-Python BFS, undo is idempotent,
undo never changes good work, and a compare-and-set miss goes to REVIEW."""
import json
import os
import sqlite3
from collections import deque

import pytest

from unwind import cli, faults, sim
from unwind import graph as g
from unwind.engine import CAS_MISS, Engine
from unwind.recorder import Recorder, parse_field_key


@pytest.mark.parametrize("scenario", faults.SCENARIOS, ids=lambda f: f.__name__)
def test_fault_scenario(scenario, tmp_path):
    res = scenario(folder=str(tmp_path))
    bad = [(lbl, e, got) for lbl, e, got in res["checks"] if e != got]
    assert res["ok"], f"{res['scenario']}: {bad}"


# ---------------------------------------------------------------- full demo world
@pytest.fixture(scope="module")
def world(tmp_path_factory):
    """Generate the seed-7 demo run, investigate the bad agent, snapshot, undo."""
    d = tmp_path_factory.mktemp("demo")
    m = sim.generate(str(d), seed=7)
    truth = json.load(open(m["truth_path"]))
    rec = Recorder(m["db"], m["graph"])
    eng = Engine(rec)
    since = g.rows(rec.gdb, "MATCH (:Agent {name: $a})-[:WROTE]->(w:Write {model: $m}) RETURN min(w.seq) AS s",
                   {"a": sim.BAD_AGENT, "m": sim.BAD_MODEL})[0]["s"]
    iid = eng.investigate(sim.BAD_AGENT, since=since, max_hops=8)
    before = _snapshot(rec.db)
    latest = _latest_writes(rec)
    first = eng.undo(iid)
    after = _snapshot(rec.db)
    again = eng.undo(iid)
    after_again = _snapshot(rec.db)
    yield dict(rec=rec, eng=eng, iid=iid, since=since, truth=truth, before=before, after=after,
               after_again=after_again, latest=latest, first=first, again=again)
    rec.close()


def _snapshot(db):
    cur = db.execute("SELECT * FROM tickets")
    cols = [c[0] for c in cur.description]
    return {r[0]: dict(zip(cols, r)) for r in cur.fetchall()}


def _latest_writes(rec):
    """field key -> id of the last recorded (non-RESTORE) write touching it."""
    rows = g.rows(rec.gdb, "MATCH (w:Write)-[:ON]->(f:Field) WHERE w.kind <> 'RESTORE' "
                           "RETURN f.key AS f, w.id AS w, w.seq AS seq ORDER BY seq")
    last = {}
    for r in rows:
        last[r["f"]] = r["w"]
    return last


def test_cypher_taint_equals_python_bfs(world):
    rec = world["rec"]
    edges = g.rows(rec.gdb, "MATCH (a:Write)-[:DERIVED_FROM]->(b:Write) RETURN a.id AS a, b.id AS b")
    readers = {}
    for e in edges:
        readers.setdefault(e["b"], []).append(e["a"])
    seeds = [r["id"] for r in g.rows(rec.gdb, "MATCH (:Agent {name: $a})-[:WROTE]->(w:Write) "
                                              "WHERE w.seq >= $s RETURN w.id AS id",
                                     {"a": sim.BAD_AGENT, "s": world["since"]})]
    hops = {w: 0 for w in seeds}
    q = deque(seeds)
    while q:
        w = q.popleft()
        if hops[w] >= 8:
            continue
        for r in readers.get(w, []):
            if r not in hops:
                hops[r] = hops[w] + 1
                q.append(r)
    cypher = {r["write"]: r["hops"] for r in world["eng"].taint_rows(world["iid"])}
    assert cypher == hops
    assert set(cypher) == set(world["truth"]["bad_writes"])       # matches ground truth exactly
    assert max(cypher.values()) >= 4                              # deep second-hand taint (the cascade)


def test_undo_is_idempotent(world):
    assert len(world["first"]["applied"]) > 0
    assert world["first"]["cas_miss"] == []
    assert world["again"]["applied"] == [] and world["again"]["cas_miss"] == []
    assert world["after_again"] == world["after"]


def test_undo_never_changes_good_work(world):
    bad = set(world["truth"]["bad_writes"])
    before, after, latest = world["before"], world["after"], world["latest"]
    changed = 0
    for rid, row in after.items():
        if rid not in before:   # a row put back: it must have been deleted by a bad write
            for col in row:
                if col == "id":
                    continue
                fk = f"ticket:{rid}.{col}"
                assert latest[fk] in bad, f"restored row {rid} but last write {latest[fk]} was good"
            changed += 1
            continue
        for col, v in row.items():
            if before[rid][col] != v:
                fk = f"ticket:{rid}.{col}"
                assert latest.get(fk) in bad, f"{fk} changed by undo but its last write {latest.get(fk)} was good"
                changed += 1
    assert set(before) <= set(after)          # undo never deletes a row
    assert changed > 0


def test_stats_match_independent_counts(world):
    from unwind import stats
    s = stats.compute(world["rec"], world["eng"], world["truth"], iid=world["iid"])
    assert s["false_positives"] == [] and s["false_negatives"] == []
    assert s["good_writes_changed_by_undo"] == 0
    assert s["bad_values_still_live_not_in_review"] == 0
    assert s["naive_filter_misses"] == s["second_hand_found"] > 0


# ---------------------------------------------------------------- compare-and-set miss
class RacyEngine(Engine):
    """Another writer edits the target between deciding and applying."""
    armed = None

    def decide_all(self):
        out = super().decide_all()
        if self.armed:
            rid, col, val = self.armed
            self.armed = None
            self.rec.db.execute(f"UPDATE tickets SET {col} = ? WHERE id = ?", (val, rid))
        return out


def test_cas_miss_goes_to_review_and_keeps_the_new_value(tmp_path):
    b = faults.Box(folder=str(tmp_path))
    b.eng = RacyEngine(b.rec)
    bad, = b.step(faults.P, writes=[(1, "price_quote", 99999.0)])
    ctrl, = b.step(faults.P, writes=[(2, "price_quote", 88888.0)])
    inc = b.eng.investigate(faults.P)
    assert b.verdict(inc, bad)["kind"] == "REVERT"
    b.eng.armed = (1, "price_quote", 555.0)
    rep = b.eng.undo(inc)
    missed = [w for _, ids, _, _ in rep["cas_miss"] for w in ids]
    assert missed == [bad]
    v = b.verdict(inc, bad)
    assert (v["kind"], v["reason"], v["applied"]) == ("REVIEW", CAS_MISS, False)
    assert b.val(1, "price_quote") == 555.0        # the concurrent edit is kept
    assert b.val(2, "price_quote") == 300.0        # the untouched control was reverted
    b.close()


def test_cli_demo_end_to_end(tmp_path, capsys):
    db, rl = str(tmp_path / "tickets.db"), str(tmp_path / "unwind.rl")
    assert cli.main(["--db", db, "--graph", rl, "demo"]) == 0
    out = capsys.readouterr().out
    assert "Undo again: 0 applied (idempotent)" in out
    s = json.load(open(tmp_path / "results" / "stats.json"))
    assert s["precision"] == 1.0 and s["recall"] == 1.0
    assert cli.main(["--db", db, "--graph", rl, "faults"]) == 0
    con = sqlite3.connect(db)
    assert con.execute("SELECT count(*) FROM tickets").fetchone()[0] > 0
    con.close()
    assert os.path.exists(rl)


# ---------------------------------------------------------------- terminal safety
def test_stored_escape_sequences_print_escaped(tmp_path, capsys):
    b = faults.Box(folder=str(tmp_path))
    evil = "quote\x1b[31m red\x1b[0m\x07"
    w, = b.step(faults.P, writes=[(1, "title", evil)])
    b.outside(1, "title", "hand\x1b[2Jfix")            # outside edit -> REVIEW queue shows current value
    b.rec.close()
    db, rl = str(tmp_path / "tickets.db"), str(tmp_path / "unwind.rl")
    for argv in (["investigate", faults.P], ["review", faults.P], ["explain", w]):
        assert cli.main(["--db", db, "--graph", rl] + argv) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out
    assert "\\x1b[31m" in out and "\\x1b[2J" in out


# ---------------------------------------------------------------- clean tree after `make demo`
def test_demo_outputs_byte_identical_run_to_run(tmp_path, capsys):
    """Committed results must not change when a judge re-runs the demo; timings go to
    the untracked results/timing.json only."""
    db, rl = str(tmp_path / "tickets.db"), str(tmp_path / "unwind.rl")
    files = [tmp_path / "tickets.db", tmp_path / "unwind.rl", tmp_path / "results" / "stats.json",
             tmp_path / "results" / "demo-output.txt", tmp_path / "results" / "ground_truth.json"]
    runs = []
    for _ in range(2):
        assert cli.main(["--db", db, "--graph", rl, "demo"]) == 0
        runs.append([f.read_bytes() for f in files])
    assert runs[0] == runs[1]
    assert "kept byte for byte" in capsys.readouterr().out
    timing = json.load(open(tmp_path / "results" / "timing.json"))
    assert timing["taint_query_ms_median"] > 0
    s = json.load(open(tmp_path / "results" / "stats.json"))
    assert "taint_query_ms_median" not in s and s["max_hop"] >= 4
