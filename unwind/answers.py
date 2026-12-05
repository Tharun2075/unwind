"""Path-pattern questions asked of the graph store. The Cypher lives in unwind/queries/*.cypher
so the Python API and `make graph-answers` (the relate CLI) run the very same text."""
import os

from . import graph as g

QDIR = os.path.join(os.path.dirname(__file__), "queries")


def cypher(name: str) -> str:
    with open(os.path.join(QDIR, name + ".cypher")) as f:
        return f.read()


def run(conn, name: str, **params):
    return [dict(r) for r in g.rows(conn, cypher(name), params)]


def review_queue(conn, iid: str):
    """REVIEW verdicts with the number of later writes derived from each, most damage first."""
    return run(conn, "review-queue", iid=iid)


def contamination(conn, iid: str):
    """Per agent: first and deepest hop from the bad agent's writes, tainted writes, all writes since."""
    return run(conn, "contamination", iid=iid)


def why_path(conn, iid: str, write: str):
    """One path from the bad agent to the later untainted write that put `write` in REVIEW (or None)."""
    r = run(conn, "why-path", iid=iid, write=write)
    return r[0]["why"] if r else None
