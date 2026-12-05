"""Ground-truth scoreboard. Every number is measured from the stores and the
simulator's ground_truth.json; nothing is typed by hand."""
import json
import statistics
import time

from . import answers, graph as g
from .recorder import _same, parse_field_key, value_on


def compute(rec, eng, truth, agent=None, iid=None):
    c = rec.gdb
    agent = agent or truth["bad_agent"]
    iid = iid or eng.resolve_incident(agent)
    inc = g.rows(c, "MATCH (i:Incident {id: $i}) RETURN i.since_seq AS since, i.max_hops AS mh", {"i": iid})[0]
    since, mh = inc["since"], inc["mh"]
    bad = set(truth["bad_writes"])
    direct_truth = set(truth["direct_bad_writes"])

    agent_writes = g.rows(c, "MATCH (a:Agent)-[:WROTE]->(w:Write) WHERE a.name <> $sys "
                             "RETURN w.id AS id, w.seq AS seq, w.record AS record, a.name AS agent",
                          {"sys": g.SYSTEM_AGENT})
    total = len(agent_writes)
    taint = eng.taint_rows(iid)
    found = {r["write"] for r in taint}
    by_hop = {}
    for r in taint:
        by_hop[str(r["hops"])] = by_hop.get(str(r["hops"]), 0) + 1

    # naive SQL-style filter: WHERE agent = '<bad agent>' AND seq >= since
    naive = {w["id"] for w in agent_writes if w["agent"] == agent and w["seq"] >= since}
    naive_all = {w["id"] for w in agent_writes if w["agent"] == agent}
    rec_of = {w["id"]: w["record"] for w in agent_writes}

    counts = eng.counts(iid)
    undone = g.rows(c, "MATCH (r:Write)-[:UNDID]->(w:Write) RETURN DISTINCT w.id AS w")
    undone = {r["w"] for r in undone}
    restores = g.rows(c, "MATCH (r:Write {kind: 'RESTORE'}) RETURN count(r) AS n")[0]["n"]

    # bad values still live: a ground-truth-bad write that is still the last word on a field
    writes, by_field, *_ = eng._load()
    review = {r["w"] for r in g.rows(c, "MATCH (:Incident {id: $i})-[v:VERDICT {kind: 'REVIEW'}]->(w:Write) "
                                        "RETURN w.id AS w", {"i": iid})}
    live_bad, live_bad_not_review = set(), set()
    for key, hist in by_field.items():
        last = hist[-1]
        if last["id"] in bad:
            _, rid, col = parse_field_key(key)
            if _same(rec.current(rid, col), value_on(last, col)):
                live_bad.add(last["id"])
                if last["id"] not in review:
                    live_bad_not_review.add(last["id"])

    good_after = [w for w in agent_writes if w["seq"] >= since and w["id"] not in bad]
    tp = len(found & bad)
    prec = tp / len(found) if found else 0.0
    rcl = tp / len(bad) if bad else 1.0
    queue = answers.review_queue(c, iid)
    return {
        "incident": iid, "bad_agent": agent, "since_seq": since, "max_hops": mh,
        "total_writes": total,
        "direct_bad_writes": len(direct_truth),
        "ground_truth_bad_writes": len(bad),
        "tainted_found": len(found),
        "tainted_by_hop": by_hop,
        "second_hand_found": len(found) - by_hop.get("0", 0),
        "max_hop": max((int(h) for h in by_hop), default=0),
        "naive_filter_catches": len(naive & bad),
        "naive_filter_misses": len(bad - naive),
        "naive_filter_without_since_false_positives": len(naive_all - bad),
        "records_touched_directly": len({rec_of[w] for w in direct_truth}),
        "records_tainted": len({rec_of[w] for w in found}),
        "precision": round(prec, 4), "recall": round(rcl, 4),
        "false_positives": sorted(found - bad), "false_negatives": sorted(bad - found),
        "verdicts": {"REVERT": counts["REVERT"], "REVIEW": counts["REVIEW"], "KEEP": counts["KEEP"]},
        "review_reasons": counts["reasons"],
        "reverts_applied": counts["applied"],
        "restore_writes": restores,
        "good_writes_changed_by_undo": len(undone - bad),
        "bad_values_still_live": len(live_bad),
        "bad_values_still_live_not_in_review": len(live_bad_not_review),
        "backup_restore_would_destroy_good_writes": len(good_after),
        "backup_restore_would_destroy_human_edits": len(truth.get("human_edits", [])),
        # path-pattern answers (unwind/queries/*.cypher), same text `make graph-answers` runs
        "review_downstream": {r["write"]: r["downstream"] for r in queue},
        "agent_contamination": {r["agent"]: {k: r[k] for k in ("first_hop", "deepest_hop", "tainted_writes",
                                                                "all_writes")}
                                for r in answers.contamination(c, iid)},
        # why the top of the review queue is there: one path, bad agent -> ... -> the later write's agent
        "why_path": {"write": queue[0]["write"], "path": answers.why_path(c, iid, queue[0]["write"])}
        if queue else None,
    }


def time_taint_query(rec, iid, runs=7):
    """Median wall time of the one taint query, in ms. Kept out of stats.json (it
    changes every run); the demo writes it to results/timing.json."""
    c = rec.gdb
    inc = g.rows(c, "MATCH (i:Incident {id: $i}) RETURN i.agent AS a, i.since_seq AS s, i.max_hops AS mh",
                 {"i": iid})[0]
    q = g.taint_query(inc["mh"])
    times = []
    for _ in range(runs):
        t = time.perf_counter()
        g.rows(c, q, {"agent": inc["a"], "since": inc["s"]})
        times.append(time.perf_counter() - t)
    return round(statistics.median(times) * 1000, 2)


ROWS = [
    ("Writes recorded (all agents)", "total_writes"),
    ("Bad agent's own bad writes (hop 0)", "direct_bad_writes"),
    ("Truly bad writes (ground truth)", "ground_truth_bad_writes"),
    ("Tainted writes found by one Cypher query", "tainted_found"),
    ("  of which second-hand (hop >= 1)", "second_hand_found"),
    ("Naive SQL filter on agent name catches", "naive_filter_catches"),
    ("Naive SQL filter misses", "naive_filter_misses"),
    ("Naive filter without the since cut: good writes hit", "naive_filter_without_since_false_positives"),
    ("Records touched directly / tainted", ("records_touched_directly", "records_tainted")),
    ("Precision / recall vs ground truth", ("precision", "recall")),
    ("REVERT / REVIEW / KEEP", ("verdicts.REVERT", "verdicts.REVIEW", "verdicts.KEEP")),
    ("Reverts applied (compare-and-set)", "reverts_applied"),
    ("Good writes changed by undo", "good_writes_changed_by_undo"),
    ("Bad values still live after undo (all in REVIEW)", "bad_values_still_live"),
    ("Good writes a full backup restore would destroy", "backup_restore_would_destroy_good_writes"),
    ("Human edits a full backup restore would destroy", "backup_restore_would_destroy_human_edits"),
    ("Deepest taint chain (hops)", "max_hop"),
]


def review_order(s):
    """REVIEW writes as `unwind review` and review-queue.cypher list them: most downstream writes
    first, ties by write id (= seq order)."""
    return sorted(s["review_downstream"].items(), key=lambda kv: (-kv[1], kv[0]))


def contamination_order(s):
    """Agents as contamination.cypher orders them: first hop, then most tainted writes."""
    return sorted(s["agent_contamination"].items(), key=lambda kv: (kv[1]["first_hop"], -kv[1]["tainted_writes"], kv[0]))


def graph_answer_tables(s, top=3):
    """The demo's graph-answers block, built only from stats.json keys (review_downstream,
    agent_contamination, why_path), so the printed numbers cannot drift from the file."""
    q = review_order(s)
    by_time = sorted(w for w, _ in q)
    review = [("REVIEW write (unwind review order)", "downstream writes", "place if sorted by time")]
    review += [(w, n, f"{by_time.index(w) + 1} of {len(q)}") for w, n in q[:top]]
    contam = [("agent", "first hop", "deepest hop", f"tainted / all writes since seq {s['since_seq']}")]
    contam += [(a, m["first_hop"], m["deepest_hop"], f"{m['tainted_writes']} / {m['all_writes']}")
               for a, m in contamination_order(s)]
    return review, contam


def _get(s, k):
    if isinstance(k, tuple):
        return " / ".join(str(_get(s, x)) for x in k)
    if "." in k:
        a, b = k.split(".")
        return s[a][b]
    return s[k]


def table(s):
    return [(label, _get(s, k)) for label, k in ROWS]


def save(s, path):
    with open(path, "w") as f:
        json.dump(s, f, indent=1, sort_keys=True)
