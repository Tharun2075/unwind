"""Relate store: schema, the taint query, and small helpers.

Graph model (a contract, documented in README):
  (:Agent {name, model})-[:WROTE]->(:Write {id, seq, kind, field, old, new, row, ts, task, model})
  (:Write)-[:ON]->(:Field {key})-[:OF]->(:Record {key})
  (:Write)-[:DERIVED_FROM]->(:Write)      writer had read the value produced by the target write
  (:Write {kind:'RESTORE'})-[:UNDID]->(:Write)   written by unwind undo itself
  (:Incident {id, agent, since_seq, max_hops, created})-[:TAINTED {hops, via}]->(:Write)
  (:Incident)-[:VERDICT {kind, reason, applied, restore_to, ...}]->(:Write)
  (:Config {table, prefix})              the table this store records (written once by Recorder)
"""
import relate

SYSTEM_AGENT = "unwind"

SCHEMA = [
    "CREATE CONSTRAINT agent_name IF NOT EXISTS FOR (a:Agent) REQUIRE a.name IS UNIQUE",
    "CREATE CONSTRAINT write_id IF NOT EXISTS FOR (w:Write) REQUIRE w.id IS UNIQUE",
    "CREATE CONSTRAINT field_key IF NOT EXISTS FOR (f:Field) REQUIRE f.key IS UNIQUE",
    "CREATE CONSTRAINT record_key IF NOT EXISTS FOR (r:Record) REQUIRE r.key IS UNIQUE",
    "CREATE CONSTRAINT incident_id IF NOT EXISTS FOR (i:Incident) REQUIRE i.id IS UNIQUE",
]

# The "graph matters" query: every write reachable from the bad agent's writes by
# following DERIVED_FROM backwards (who read what the bad agent wrote, and so on).
# hops = 0 for the agent's own writes. {max_hops} is an integer validated in code
# (Cypher does not take parameters in variable-length bounds).
TAINT_QUERY = """
MATCH p = (:Agent {{name: $agent}})-[:WROTE]->(bad:Write)<-[:DERIVED_FROM*0..{max_hops}]-(w:Write)
WHERE bad.seq >= $since
WITH w, p ORDER BY length(p)
WITH w, collect(p)[0] AS shortest
RETURN w.id AS write, length(shortest) - 1 AS hops,
       [n IN nodes(shortest)[1..] | n.id] AS via
"""


def taint_query(max_hops: int) -> str:
    max_hops = int(max_hops)
    if max_hops < 0 or max_hops > 50:
        raise ValueError("max_hops must be between 0 and 50")
    return TAINT_QUERY.format(max_hops=max_hops)


def connect(path: str, read_only: bool = False):
    conn = relate.connect(path, read_only=read_only)
    if not read_only:
        for stmt in SCHEMA:
            conn.execute(stmt)
    return conn


def rows(conn, cypher: str, params=None):
    return conn.execute(cypher, params or {}).fetchall()
