"""TEST PLAN: six fault scenarios, Cypher taint == pure-Python BFS, undo is idempotent,
undo never changes good work, and a compare-and-set miss goes to REVIEW."""
import json
import os
import shutil
import sqlite3
import subprocess
from collections import deque

import pytest

from unwind import answers, cli, faults, sim, stats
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


# ---------------------------------------------------------------- path-pattern answers (make graph-answers)
def _readers(rec):
    out = {}
    for e in g.rows(rec.gdb, "MATCH (a:Write)-[:DERIVED_FROM]->(b:Write) RETURN a.id AS a, b.id AS b"):
        out.setdefault(e["b"], []).append(e["a"])
    return out


def _bfs(readers, seeds, cap=8):
    dist = {w: 0 for w in seeds}
    q = deque(seeds)
    while q:
        w = q.popleft()
        if dist[w] >= cap:
            continue
        for r in readers.get(w, []):
            if r not in dist:
                dist[r] = dist[w] + 1
                q.append(r)
    return dist


def test_review_queue_downstream_equals_python_bfs(world):
    rec, eng, iid = world["rec"], world["eng"], world["iid"]
    readers = _readers(rec)
    rows = answers.review_queue(rec.gdb, iid)
    assert len(rows) == eng.counts(iid)["REVIEW"]
    for r in rows:
        assert r["downstream"] == len(_bfs(readers, [r["write"]])) - 1, r["write"]
    # the engine's review queue uses the same order: most downstream damage first
    _, queue = eng.review(iid)
    assert [q["write"] for q in queue] == [r["write"] for r in rows]
    assert [q["downstream"] for q in queue] == sorted((q["downstream"] for q in queue), reverse=True)
    assert queue[0]["downstream"] > 0


def test_contamination_map_equals_python_bfs(world):
    rec, iid = world["rec"], world["iid"]
    who = {r["id"]: r for r in g.rows(rec.gdb, "MATCH (a:Agent)-[:WROTE]->(w:Write) "
                                               "RETURN w.id AS id, a.name AS agent, w.seq AS seq")}
    seeds = [w for w, r in who.items() if r["agent"] == sim.BAD_AGENT and r["seq"] >= world["since"]]
    dist = _bfs(_readers(rec), seeds)
    want = {}
    for w, h in dist.items():
        a = who[w]["agent"]
        if h == 0 or a == sim.BAD_AGENT:
            continue
        m = want.setdefault(a, {"first_hop": h, "deepest_hop": h, "tainted_writes": 0})
        m["first_hop"], m["deepest_hop"] = min(m["first_hop"], h), max(m["deepest_hop"], h)
        m["tainted_writes"] += 1
    got = {r["agent"]: {k: r[k] for k in ("first_hop", "deepest_hop", "tainted_writes")}
           for r in answers.contamination(rec.gdb, iid)}
    assert got == want
    s = stats.compute(rec, world["eng"], world["truth"], iid=iid)
    assert sum(m["tainted_writes"] for m in got.values()) == s["second_hand_found"]


def test_why_path_names_the_conflicting_later_write(world):
    rec, eng, iid = world["rec"], world["eng"], world["iid"]
    _, queue = eng.review(iid)
    later = [q for q in queue if q["reason"] == "later-good-write"]
    assert later
    for q in later:
        path = answers.why_path(rec.gdb, iid, q["write"])
        assert path[0] == sim.BAD_AGENT
        assert path[-1] == q["later_agent"]                     # the agent that wrote after it
        assert path[-2].startswith(q["later_write"] + " ")      # the conflicting later write itself
        assert path[-3] == q["field"]                           # through the shared field
        assert any(p.startswith(q["write"] + " ") for p in path)


def test_committed_graph_answers_match_stats_and_cli(tmp_path):
    """results/graph-answers.txt (relate CLI output) carries the numbers in results/stats.json."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    s = json.load(open(os.path.join(root, "results", "stats.json")))
    txt = open(os.path.join(root, "results", "graph-answers.txt")).read()
    for w, n in s["review_downstream"].items():
        assert any(ln.startswith(w + ",") and ln.endswith("," + str(n)) for ln in txt.splitlines()), w
    for a, m in s["agent_contamination"].items():
        assert f"{a},{m['first_hop']},{m['deepest_hop']},{m['tainted_writes']},{m['all_writes']}" in txt
    found = [c for c in (os.environ.get("RELATE_BIN"), shutil.which("relate"), os.path.join(root, ".bin", "relate"))
             if c and os.access(c, os.X_OK)
             and subprocess.run([c, "--version"], capture_output=True, text=True).stdout.startswith("Relate v1.5.0")]
    if not found:   # same lookup as scripts/graph-answers.sh
        pytest.skip("no relate v1.5.0 in $RELATE_BIN, on PATH or in ./.bin (make relate-check downloads it)")
    out = str(tmp_path / "graph-answers.check.txt")
    subprocess.run(["sh", "scripts/graph-answers.sh", "unwind.rl", out], cwd=root, check=True, capture_output=True)
    assert open(out).read() == txt


def test_demo_graph_answers_block_matches_stats():
    """The graph-answers block in the committed demo output carries the numbers in results/stats.json,
    between the scoreboard and the store fingerprint line (parsed here without the demo's formatter)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    s = json.load(open(os.path.join(root, "results", "stats.json")))
    lines = open(os.path.join(root, "results", "demo-output.txt")).read().splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("Graph answers (Cypher path patterns"))
    end = next(i for i, ln in enumerate(lines) if ln.startswith("Store unwind.rl: content fingerprint"))
    assert lines.index(next(ln for ln in lines if ln.startswith("Deepest taint chain"))) < start < end
    block = lines[start:end]
    assert block == cli.graph_answers_block(s) + [""]
    assert len(block) <= 17
    cells = [[c.strip() for c in ln.split("|")] for ln in block if "|" in ln and not ln.startswith("-")]
    review = [c for c in cells if c[0] in s["review_downstream"]]
    top = sorted(s["review_downstream"].items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    assert [(c[0], int(c[1])) for c in review] == top
    by_time = sorted(s["review_downstream"])
    assert [c[2] for c in review] == [f"{by_time.index(w) + 1} of {len(by_time)}" for w, _ in top]
    contam = {c[0]: c for c in cells if c[0] in s["agent_contamination"]}
    assert set(contam) == set(s["agent_contamination"])
    for a, m in s["agent_contamination"].items():
        assert contam[a][1:] == [str(m["first_hop"]), str(m["deepest_hop"]),
                                 f"{m['tainted_writes']} / {m['all_writes']}"], a
    assert s["why_path"]["write"] == top[0][0]
    assert block[-2] == "  " + " -> ".join(s["why_path"]["path"])
    assert s["why_path"]["path"][0] == s["bad_agent"]


def test_two_incident_overlap_one_query(tmp_path):
    """Writes tainted by two incidents, each with its own path back to its bad agent, in one query."""
    b = faults.Box(folder=str(tmp_path))
    try:
        wp, = b.step(faults.P, writes=[(1, "price_quote", 55555.0)])
        wq, = b.step(faults.Q, writes=[(2, "price_quote", 44444.0)])
        ws, = b.step("sla-watch", reads=[(1, "price_quote"), (2, "price_quote")], writes=[(3, "status", "x")])
        b.step("summarizer", reads=[(1, "price_quote")], writes=[(4, "status", "y")])
        b.eng.investigate(faults.P)
        b.eng.investigate(faults.Q)
        rows = g.rows(b.rec.gdb, """
            MATCH (i1:Incident)-[:TAINTED]->(w:Write)<-[:TAINTED]-(i2:Incident) WHERE i1.id < i2.id
            MATCH p1 = (a1:Agent)-[:WROTE]->(:Write)<-[:DERIVED_FROM*0..8]-(w) WHERE a1.name = i1.agent
            MATCH p2 = (a2:Agent)-[:WROTE]->(:Write)<-[:DERIVED_FROM*0..8]-(w) WHERE a2.name = i2.agent
            RETURN w.id AS w, i1.id AS i1, i2.id AS i2,
                   [n IN nodes(p1) | coalesce(n.name, n.id)] AS via1, [n IN nodes(p2) | coalesce(n.name, n.id)] AS via2""")
        assert [(r["w"], r["i1"], r["i2"]) for r in rows] == [(ws, f"INC-{faults.P}", f"INC-{faults.Q}")]
        assert rows[0]["via1"] == [faults.P, wp, ws] and rows[0]["via2"] == [faults.Q, wq, ws]
    finally:
        b.close()
