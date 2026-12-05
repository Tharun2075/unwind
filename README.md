<p align="center"><img src="docs/logo-mark.svg" width="112" alt="Unwind logo"></p>

# Unwind

[![ci](https://github.com/Tharun2075/unwind/actions/workflows/ci.yml/badge.svg)](https://github.com/Tharun2075/unwind/actions)

**When one AI agent goes bad, Unwind undoes its writes to your shared database, and every write other agents built on them, without touching good work.**

![unwind investigate: the taint tree of pricer-v2 grows hop by hop, 282 tainted writes from hop 0 to hop 7](docs/demo.gif)

| found | found only second-hand | reverted | sent to review | good writes changed | deepest chain |
|---|---|---|---|---|---|
| **282** of 282 bad writes | **140** | **270** | **12** | **0** | **7** hops |

Measured on the demo run (seed 7, `results/stats.json`).

Built on [Relate](https://pypi.org/project/relate-db/) 1.5.0, the embedded graph database from Neo4j.

**Demo video (1 min 46 s):** https://youtu.be/5A4dDKwSVu8

## Who is this for
- Teams that run several coding or ops agents that all write to **one shared database** (tickets, orders, CRM rows, config tables).
- The on-call engineer after an agent incident, who has to answer "what did it break, what else trusted it, and what can I safely put back?"

## What it is
Several AI agents share one database. One agent goes bad (here: `pricer-v2` after a redeploy as
`pricer-v2.1-rc` writes absurd price quotes). Other agents then *read* those bad values and write
new values based on them. Unwind records every write and every read in a Relate graph, finds the
full reach of the damage with one Cypher query, and undoes it safely.

What sets it apart from tools that only detect, explain, or restore files:
1. **It repairs shared database rows.** It writes the old values back into the live table (SQLite here), field by field.
2. **It follows taint through other agents.** "Agent B read what agent A wrote, then wrote X" chains,
   up to 7 hops deep in the demo, not just agent A's own rows.
3. **It never touches good writes.** A value is restored only if it still holds the bad value (compare-and-set);
   anything a good agent or a human changed later goes to a review queue instead.
4. **Every number is measured.** The figures below come from `unwind stats`, checked against the
   simulator's ground truth; none is typed by hand.

## Why not a backup restore, or `WHERE agent = ...`?
Measured on the demo run (`results/stats.json`, seed 7, 1,200 writes by 6 agents):

| approach | bad writes fixed (of 282) | good writes destroyed | human edits destroyed |
|---|---|---|---|
| Restore the table from before the redeploy (seq 703) | 282 | **216** | **10** |
| `UPDATE ... WHERE agent = 'pricer-v2' AND seq >= 703` | 142 | 0 | 0 |
| same filter without the `seq` cut | 142 | **197** hit by mistake | 0 |
| **Unwind** | 270 reverted + 12 sent to review | **0** | **0** (kept, in review) |

The naive filter misses all **140 second-hand writes**: values other agents wrote after trusting
`pricer-v2`. Only following the reads finds them.

## Quick start
```bash
git clone https://github.com/Tharun2075/unwind.git && cd unwind
make venv          # .venv with the exact versions in requirements.lock (all extras + pytest), then unwind itself
                    # or: python3 -m venv .venv && .venv/bin/pip install -e '.[test]'  (Python >= 3.11, one runtime dependency: relate-db==1.5.0)
make demo           # generate the synthetic run, investigate pricer-v2, undo, print the scoreboard and graph answers (~1 s)
make faults         # six fault scenarios, PASS/FAIL table
make relate-check   # open unwind.rl with the official relate CLI v1.5.0 and count verdicts
make test           # pytest (26 tests; the CLI re-run test uses the relate binary relate-check found)
```
![The make demo scoreboard: 1200 writes, 142 by the bad agent, 282 tainted found by one Cypher query (140 second-hand), precision and recall 1.0, 270 reverts applied, 0 good writes changed; then the graph answers: review queue led by w00852 with 19 downstream writes, the contamination map per agent and the why-path of w00852](docs/scoreboard.png)

`make relate-check` uses a `relate` v1.5.0 already on your PATH, or downloads the official
v1.5.0 release binary for your OS into `./.bin` and checks its SHA-256 first. Expected output:
```
KEEP 216 / REVERT 270 / REVIEW 12
OK: matches results/stats.json
```
To install the CLI yourself instead: `brew install relatedb/tap/relate`, or
`curl -sSfL https://relatedb.ai/install.sh | bash` (installs the latest release; 1.5.0 at the time of writing),
or download `relate-<os>-<arch>` from the [v1.5.0 release](https://github.com/relatedb/relate/releases/tag/v1.5.0).
Then:
```bash
relate -d unwind.rl --read-only "MATCH ()-[v:VERDICT]->() RETURN v.kind, count(*)"
relate -d unwind.rl --read-only "MATCH (i:Incident)-[t:TAINTED]->(w:Write) RETURN t.hops, count(*) ORDER BY t.hops"
```
`make demo` leaves the git tree clean: the regenerated `tickets.db` and `unwind.rl` have the same
content as the committed ones, and timings go to the git-ignored `results/timing.json`.

Tested on: fresh clones of commit 9b0e4ce in Quick start order (`make venv`, demo, relate-check, test, faults):
macOS 26.4.1 arm64 with Python 3.11.17 (26 passed, 0 skipped, 6/6 faults, tree clean, 45 s) and Linux
(`python:3.11-slim` container, aarch64, Python 3.11.18: 26 passed, 6/6 faults, tree clean, 109 s including
`apt-get install make curl git`) (full log: `results/clean-run.log`).

## Adopt it in 10 lines
Route your agents' reads and writes through a `Recorder`; when one goes bad, investigate and undo.
This is `examples/adopt.py`, run by `tests/test_adopt.py`:
```python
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
```
Output (the bad price and the note built on it are reverted; the good note stays):
```
{'REVERT': 2, 'REVIEW': 0, 'KEEP': 1, 'applied': 2, 'reasons': {}} [(1, '10.00', ''), (2, '20.00', 'normal order')]
```
Imports: `from unwind.recorder import Recorder` and `from unwind.engine import Engine`. A write is
linked to every value the same agent read earlier in the same task (`begin_task` starts a new one).

### Already on SQLAlchemy? Three lines
`pip install -e ".[sqlalchemy]"` in your clone (unwind is not on PyPI), then keep your ORM code as it is (`examples/sqlalchemy_adopt.py`,
run by `tests/test_adopt.py`, prints the same output as above):
```python
rec = Recorder("shop.db", "shop.rl", table="orders", prefix="order")  # a provenance file beside your DB
track(Session, rec)                                                    # Session = your sessionmaker
agent = lambda name: Session(info={"agent": name})                     # one agent per session
with agent("pricer") as s:
    s.get(Order, 1).price = "0.01"; s.commit()
```
What it records: one transaction is one task; every row the session loads from the tracked table counts
as reads of all its columns; ORM attribute changes and `session.delete()` become writes when the
transaction commits (a rollback records nothing); sessions without `info["agent"]` are ignored.
What it does not record: INSERTs, Core / `text()` / bulk `update()` statements, other tables, and
databases other than SQLite (undo writes back through the recorder's own SQLite connection).
`track()` refuses `expire_on_commit=False`: such a session reuses values cached in an earlier
transaction without loading them, so the read behind a write would be missed.

## How it works
![Architecture: agents write through the Recorder into the SQLite app DB and the Relate store unwind.rl; the Engine runs the taint Cypher, stores verdicts and puts old values back by compare-and-set; the CLI, Neo4j Browser and MCP open the same unwind.rl](docs/architecture.png)

1. **Record.** Agents read and write the shared table through the `Recorder`. Each write goes to the
   SQLite row and, as a `Write` node, to the Relate store `unwind.rl`, linked by `DERIVED_FROM` to every
   value the same agent read earlier in the task.
2. **Investigate.** The `Engine` runs one taint Cypher query (below) and stores the result as
   `TAINTED {hops, via}` and `VERDICT` edges in the same store.
3. **Undo.** Each REVERT puts the old value back only if the field still holds the bad value
   (compare-and-set); everything else goes to the review queue.
4. **Read it anywhere.** `unwind`, the `relate` CLI, Neo4j Browser and an MCP client all open the same file.

`tools/render_arch.py` draws this figure in BRAND.lock colours (`pip install -e ".[docs]"` first).

## Why a graph
Every write reachable from the bad agent's writes (at `seq >= $since`) by following `DERIVED_FROM`
backwards, with the shortest path kept as evidence (`hops`, `via`):
```cypher
MATCH p = (:Agent {name: $agent})-[:WROTE]->(bad:Write)<-[:DERIVED_FROM*0..{max_hops}]-(w:Write)
WHERE bad.seq >= $since
WITH w, p ORDER BY length(p)
WITH w, collect(p)[0] AS shortest
RETURN w.id AS write, length(shortest) - 1 AS hops,
       [n IN nodes(shortest)[1..] | n.id] AS via
```
`max_hops` (default 8) is formatted into the text after an integer check, because Relate 1.5.0
does not accept parameters in variable-length bounds (see NOTES-relate-quirks.md).

**Could SQL do this?** Yes. With a `reads(write_id, derived_from_id)` table, a recursive CTE
computes the same closure and the same hop counts:
```sql
WITH RECURSIVE taint(id, hops) AS (
  SELECT id, 0 FROM writes WHERE agent = 'pricer-v2' AND seq >= 703
  UNION
  SELECT r.write_id, t.hops + 1 FROM reads r JOIN taint t ON r.derived_from_id = t.id WHERE t.hops < 8
)
SELECT id, min(hops) FROM taint GROUP BY id;
```
The CTE is the right tool for the closure. The questions below are harder in SQL not because it cannot
answer them, but because each one needs the recursion plus extra joins (paths kept as arrays, a second
pass over the same field), while in Cypher each is one pattern.

The closure is not what the graph adds here. What it adds in this entry:
- **Typed relationships.** `WROTE`, `ON`, `OF`, `DERIVED_FROM` and `UNDID` are named edges, so the
  query above reads as the question itself; there is no join table per relationship to keep in sync.
- **The result is stored next to the evidence.** Each investigation writes `TAINTED {hops, via}` and
  `VERDICT {kind, reason, ...}` edges into the same `unwind.rl` file, from the incident to each write.
  The verdict counts are one query away (`make relate-check` runs it with the official CLI).
- **A "why" for every verdict.** `via` is the shortest path itself (`w00851 -> ... -> w00858`), so
  "why was this reverted?" is answered by a path, not by re-running a recursion (picture below).
- **One file, three readers.** The same `unwind.rl` opens in the `unwind` CLI, the `relate` CLI,
  Neo4j Browser (`relate serve`, see below) and an AI agent over MCP, with no export step.

### Questions the graph answers in one query
`make graph-answers` runs three path queries from `unwind/queries/` with the official
`relate -d unwind.rl --read-only` and writes the output to `results/graph-answers.txt`. The numbers are
also in `results/stats.json` (`review_downstream`, `agent_contamination`, `why_path`); `tests/test_faults.py` checks
each one against a plain Python walk of the same edges. `make demo` prints a short version after the
scoreboard (top 3 of the review queue, the contamination map, the why-path of the top item), built from
the same `stats.json` values; a test checks that block against the file.

**1. Which REVIEW item should a human look at first?** Rank each REVIEW verdict by how many later writes
were derived from it:
```cypher
MATCH (:Incident {id:$iid})-[v:VERDICT {kind:'REVIEW'}]->(w:Write)
OPTIONAL MATCH (d:Write)-[:DERIVED_FROM*1..8]->(w)
RETURN w.id AS write, w.field AS field, v.reason AS reason, count(DISTINCT d) AS downstream
ORDER BY downstream DESC, write
```
Observed: `w00852,status,later-good-write,19`, then `w00828` (7) and `w00926` (5); 6 of the 12 have 0.
This changes the repair: `unwind review` lists the queue in this order (most downstream writes first, a
`downstream` column beside each), so the one decision that settles 19 later writes comes first.

**2. How deep did the bad values get into each agent?** Per agent, the shortest and longest chain from
the bad agent's writes, and how many of its writes are tainted:
```cypher
MATCH q = (src:Agent)-[:WROTE]->(bad:Write)<-[:DERIVED_FROM*1..8]-(t:Write)<-[:WROTE]-(:Agent {name: agent})
WHERE src.name = i.agent AND bad.seq >= i.since_seq AND agent <> i.agent
WITH agent, all_writes, t, min(length(q)) - 2 AS hop
RETURN agent, min(hop) AS first_hop, max(hop) AS deepest_hop, count(t) AS tainted_writes, all_writes
```
(abridged; the full query also counts `all_writes`). Observed: `summarizer 1,6,42,81`,
`sla-watch 1,5,39,83`, `owner-bot 1,6,33,74`, `dedup 1,1,4,4`, `triage 2,7,22,114`. The tainted counts add
up to the 140 writes found only through reads. It tells the operator which agents to re-check and that
`triage` was never fed directly (first hop 2). It is a report; the engine's verdicts do not use it.

**3. Why is this write in REVIEW and not REVERT?** One path from the bad agent, through the write, to the
later untainted write on the same field that blocks the automatic revert:
```cypher
MATCH (i:Incident {id:$iid})
MATCH p=(src:Agent)-[:WROTE]->(bad:Write)<-[:DERIVED_FROM*0..8]-(w:Write {id:$write})
        -[:ON]->(:Field)<-[:ON]-(later:Write)<-[:WROTE]-(by:Agent)
WHERE src.name = i.agent AND bad.seq >= i.since_seq AND later.seq > w.seq AND by.name <> 'unwind'
  AND NOT EXISTS { MATCH (i)-[:TAINTED]->(later) }
RETURN [n IN nodes(p) | coalesce(n.name, n.key, n.id + ' ' + n.field + '=' + n.new)] AS why
ORDER BY length(p) LIMIT 1
```
Observed for `w00852`: `pricer-v2 -> w00851 price_quote=69313.47 -> w00852 status=escalated -> ticket:2.status ->
w01194 status=triaged -> triage`. The reviewer sees the whole reason in one line: `triage` set the
status later from clean inputs, so restoring the old value would erase its work.

A fourth pattern, tested but not in the demo store: with two incidents, the writes tainted by **both**,
each with its own path back to its bad agent (`test_two_incident_overlap_one_query`).

### Why not audit tables, event sourcing, data lineage or agent memory?
Each covers one piece. Audit tables and event sourcing record **who wrote what**, but not what each
writer had **read**, so they cannot tell which of agent B's writes came from agent A's bad values.
Data lineage tools track **table-to-table** pipelines, not one agent reading one field of one row.
Agent memory stores what an agent knows, not what it changed in a shared database. Unwind joins three
things none of them do together: **read taint across agents** (140 of the 282 bad writes were found
only this way), **per-field compare-and-set repair** of the live table (0 good writes changed), and
a **human review queue** for every field someone changed later (12 here).

One real path from the demo store, the deepest of the 282: `pricer-v2`'s price write `w00851` reaches
`triage`'s write `w00858` in 7 hops through `sla-watch` and `summarizer`. Each write is coloured by its
verdict (`w00852` is REVIEW, `later-good-write`; the other seven REVERT). `tools/render_graph.py` draws it
from the query above, run on `unwind.rl` (`pip install -e ".[docs]"` first).

![One real 7-hop taint path: Agent, Write, Field and Record nodes, DERIVED_FROM edges, verdict colours](docs/taint-graph.png)

## Graph model
```
(:Agent {name, model})-[:WROTE]->(:Write {id, seq, kind, field, record, old, new, row, ts, task, model})
(:Write)-[:ON]->(:Field {key})-[:OF]->(:Record {key})
(:Write)-[:DERIVED_FROM]->(:Write)              the writer had read the value the target wrote
(:Write {kind:'RESTORE'})-[:UNDID]->(:Write)     written by unwind itself (agent "unwind")
(:Incident {id, agent, since_seq, max_hops})-[:TAINTED {hops, via}]->(:Write)
(:Config {table, prefix})                       which table the store records, so `unwind review` needs no flag
(:Incident)-[:VERDICT {kind, reason, applied, field, restore_to, expected, later_*, also_tainted_by}]->(:Write)
```
`kind` is SET, DELETE or RESTORE. A DELETE touches every field of its row.

## Verdict rules (per field)
- **REVERT**: the field still holds the newest tainted value and no untainted write came after the
  tainted run. Applied as `UPDATE ... SET col = restore WHERE id = ? AND col IS expected`; a deleted row
  comes back with `INSERT ... WHERE NOT EXISTS`. Zero rows changed = **REVIEW "changed during undo"**.
- **REVIEW** (never changed automatically): `later-good-write` (an untainted agent wrote the field later),
  `later-write-by-other-incident`, `outside-edit` (current value matches no recorded write, e.g. a human
  fixed it by hand), `depends-on-deleted` (a tainted re-link away from a row whose delete is being restored).
- **KEEP**: every untainted write since the incident start. Never touched.

Undo is idempotent: a second run applies nothing.

## Commands
| command | what it does |
|---|---|
| `unwind demo [--seed 7] [--animate]` | generate `tickets.db` + `unwind.rl`, investigate, undo twice, print stats |
| `unwind investigate <agent> [--since SEQ \| --model M] [--max-hops N]` | create the Incident, store TAINTED + VERDICT edges, print the taint tree |
| `unwind undo <incident\|agent> [--dry-run]` | apply REVERT verdicts with compare-and-set |
| `unwind review <incident>` | the human queue: field, reason, bad value, current value, who wrote later |
| `unwind explain <write-id> [--llm]` | provenance path of one write; rule-based unless `--llm` and a key are set |
| `unwind faults` | the six fault scenarios |
| `unwind stats [--agent A]` | ground-truth scoreboard, also written to `results/stats.json` |

Global options: `--db tickets.db --graph unwind.rl --results results`, and `--table` / `--prefix` (only needed for a store made before the table was saved in it; otherwise read from the store). Colour only on a terminal; `NO_COLOR=1` turns it off, `UNWIND_THEME=light` picks the light palette. Every printed value has control characters escaped (`\x1b` prints as text), so data in the table cannot drive your terminal.

## Measured results (seed 7, `make demo`, this repo's `results/stats.json`)
```
measure                                             | value
----------------------------------------------------+---------------
Writes recorded (all agents)                        | 1200
Bad agent's own bad writes (hop 0)                  | 142
Truly bad writes (ground truth)                     | 282
Tainted writes found by one Cypher query            | 282
  of which second-hand (hop >= 1)                   | 140
Naive SQL filter on agent name catches              | 142
Naive SQL filter misses                             | 140
Naive filter without the since cut: good writes hit | 197
Records touched directly / tainted                  | 86 / 90
Precision / recall vs ground truth                  | 1.0 / 1.0
REVERT / REVIEW / KEEP                              | 270 / 12 / 216
Reverts applied (compare-and-set)                   | 270
Good writes changed by undo                         | 0
Bad values still live after undo (all in REVIEW)    | 2
Good writes a full backup restore would destroy     | 216
Human edits a full backup restore would destroy     | 10
Deepest taint chain (hops)                          | 7

Graph answers (Cypher path patterns on unwind.rl; every row: make graph-answers)
REVIEW write (unwind review order) | downstream writes | place if sorted by time
-----------------------------------+-------------------+------------------------
w00852                             | 19                | 6 of 12
w00828                             | 7                 | 5 of 12
w00926                             | 5                 | 8 of 12
agent      | first hop | deepest hop | tainted / all writes since seq 703
-----------+-----------+-------------+-----------------------------------
summarizer | 1         | 6           | 42 / 81
sla-watch  | 1         | 5           | 39 / 83
owner-bot  | 1         | 6           | 33 / 74
dedup      | 1         | 1           | 4 / 4
triage     | 2         | 7           | 22 / 114
Why w00852 is in REVIEW (one path, why-path.cypher):
  pricer-v2 -> w00851 price_quote=69313.47 -> w00852 status=escalated -> ticket:2.status -> w01194 status=triaged -> triage
```
Taint by hop: 142 / 103 / 23 / 5 / 3 / 2 / 3 / 1 writes at hop 0 to 7. The taint query takes
about 4 ms (median of 7 runs on an Apple M2 Ultra; written to `results/timing.json`, not committed,
so the tree stays clean).

Honest reading of these numbers:
- Precision and recall are 1.0 because in the simulator **every read goes through the recorder**.
  In a real system, any read that is not recorded is an edge Unwind cannot see.
- Most taint is near the source (245 of 282 writes at hop 0 or 1). The simulator also scripts one
  cascade along linked tickets (price -> SLA flag -> summary -> priority on the next ticket, and so on),
  which gives the 4- to 7-hop chains; `tests/test_faults.py` asserts a chain of at least 4 hops.
- The naive filter `WHERE agent = 'pricer-v2' AND seq >= since` finds the 142 direct writes and misses
  all 140 second-hand ones; without the `since` cut it would also hit 197 good writes made before the redeploy.
- "Backup restore" = restore the table to its state before seq 703 (the first write by `pricer-v2.1-rc`):
  it would destroy all 216 good writes made since, plus 10 human edits.
- The 12 REVIEW items: 6 `outside-edit` (a human already fixed the price by hand), 4 `later-good-write`,
  2 `depends-on-deleted`. Two bad values stay live after undo, both in the review queue, on purpose.

## Explore the store in Neo4j Browser
`relate serve` speaks Bolt, so the hosted Neo4j Browser can open the demo store read-only:
```bash
relate serve -d unwind.rl --read-only --bolt 7687 --auth neo4j:unwind-demo
```
Open https://browser.neo4j.io, pick `bolt://` in the protocol list (not the default `neo4j+s://`),
connect to `localhost:7687` as `neo4j` / `unwind-demo`. Chrome then asks to **allow access to devices
on your local network**: click Allow, or the connection fails with `ERR_BLOCKED_BY_LOCAL_NETWORK_ACCESS_CHECKS`.
Three queries to start with:
```cypher
// 1. Taint tree: chains of 4+ hops from pricer-v2's bad writes to the agents that built on them
MATCH p = (:Agent {name: "pricer-v2"})-[:WROTE]->(bad:Write)<-[:DERIVED_FROM*1..8]-(w:Write)<-[:WROTE]-(:Agent)
WHERE bad.seq >= 703 AND length(p) >= 6
RETURN p LIMIT 3

// 2. Review queue: what a human must look at, and why
MATCH (:Incident {id: "INC-pricer-v2"})-[v:VERDICT {kind: "REVIEW"}]->(w:Write)
RETURN w.id AS write, w.record AS record, w.field AS field, v.reason AS reason, v.later_agent AS later_by
ORDER BY reason, write

// 3. Who trusted whom: tainted writes by agent, and whose tainted value each one read
MATCH (i:Incident {id: "INC-pricer-v2"})-[:TAINTED]->(w:Write)-[:DERIVED_FROM]->(src:Write)<-[:TAINTED]-(i),
      (a:Agent)-[:WROTE]->(src), (b:Agent)-[:WROTE]->(w)
RETURN b.name AS agent, a.name AS trusted, count(*) AS tainted_writes ORDER BY tainted_writes DESC
```
Query 1 returns 3 paths of 4 hops (12 nodes); query 2 returns the 12 REVIEW items; query 3's top
rows are `sla-watch` and `summarizer` trusting `pricer-v2` (35 each), then `owner-bot` (29).
All three also run in the CLI: `relate -d unwind.rl --read-only "<query>"`.

Query 1 in the hosted Neo4j Browser, connected to `relate serve` on the demo store:

![Neo4j Browser showing query 1: 3 taint paths, 12 nodes (3 Agent, 9 Write), 13 relationships](docs/neo4j-browser.png)

## Ask it from an AI agent (MCP)
`relate serve` is also an MCP server. Add it to any MCP client (Claude Code, Claude Desktop, an IDE):
```json
{"mcpServers": {"unwind": {"command": "relate", "args": ["serve", "-d", "/path/to/unwind.rl", "--read-only", "--mcp", "stdio"]}}}
```
It offers two tools, `read_cypher` and `get_schema`. `scripts/mcp_taint.py` makes the call an agent
would make, with the official MCP Python SDK (`pip install -e '.[mcp]'`, Python 3.10+):
```
$ python scripts/mcp_taint.py
tools: read_cypher, get_schema
call: read_cypher {"statement": "MATCH (:Agent {name: $agent})-[:WROTE]->(bad:Write)<-[:DERIVED_FROM*0..8]-(w:Write) WHERE bad.seq >= $since RETURN count(DISTINCT w) AS tainted", "parameters": {"agent": "pricer-v2", "since": 703}}
rows: [{"tainted": 282}] error: None
```

## Native Relate extension
`extension/unwind/` is a Relate extension (scaffolded with `relate extension init unwind --lang py`,
standard library only) that reports the taint tree by hop and the stored verdicts from inside `relate run`.
It only reads.
```bash
relate extension check extension/unwind        # manifest, spawn, MCP handshake, tools/list: ok
relate extension install unwind --from extension/unwind
relate run unwind --since 703 -d unwind.rl
# unwind: pricer-v2 since seq 703: 282 tainted writes (by hop 0:142 / 1:103 / 2:23 / 3:5 / 4:3 / 5:2 / 6:3 / 7:1); verdicts KEEP 216 / REVERT 270 / REVIEW 12
```
Flags: `--agent` (default `pricer-v2`), `--since` (default 0), `--max_hops` (default 8).

## Fault scenarios (`unwind faults`, also asserted in `tests/test_faults.py`)
| scenario | what is checked | result |
|---|---|---|
| later good write | bad write -> REVIEW later-good-write; good write KEEP; value stays 320.0 | PASS |
| two fields of one row | price REVERT applied; status REVIEW later-good-write; status keeps the good value | PASS |
| two-hop dependency | hops 0, 1, 2 all REVERT applied; all three values restored; an unrelated write stays KEEP | PASS |
| two bad actors P and Q | shared write tainted by both; undo P restores P's fields and leaves Q's write live and pending | PASS |
| delete with cascade | DELETE reverted, row restored; re-link REVIEW depends-on-deleted | PASS |
| edit from outside | bad write REVIEW outside-edit; human value 450.0 kept; control REVERT applied | PASS |

6/6 pass (`make faults`).
Each scenario checks both the VERDICT edges stored in Relate and the values left in SQLite.
Tests also check: Cypher taint equals a pure-Python BFS over the same edges; undo is idempotent;
undo never changes a field whose last recorded write was good; a compare-and-set miss goes to REVIEW
and keeps the newer value.

## Relate mode and store path
Embedded, **single file**: `unwind.rl` next to `tickets.db`. No server, no account, no network.
Why: the recorder sits inside the agents' process; a single file is easy to commit, copy, and open
with the `relate` CLI for audit. Connection: `relate.connect(path)`; read-only commands use
`read_only=True`.

## LLM explanations (optional)
`unwind explain <write> --llm` adds a three-line plain explanation. Keys: `ANTHROPIC_API_KEY`
(preferred) or `OPENAI_API_KEY`. Model: `UNWIND_MODEL` (default `claude-opus-5-5` for Anthropic,
`gpt-4o-mini` for OpenAI). Install with `pip install -e '.[anthropic]'` or `'.[openai]'`.
No key, a missing SDK, or any API error falls back to the rule-based text; it never fails the command.
`.env.example` lists the three variables, all optional; export them (Unwind does not load `.env` files).

## Libraries and licences
- relate-db 1.5.0 (Apache-2.0), the only runtime dependency
- Python standard library: sqlite3, argparse, json
- optional: anthropic (MIT), openai (Apache-2.0), mcp (MIT, for `scripts/mcp_taint.py`); tests: pytest (MIT)
- `relate` CLI v1.5.0 (Apache-2.0), only for `make relate-check`, `relate serve` and the extension

Unwind itself is MIT (see LICENSE).

## Data, limits, and notes
- All data is **synthetic** (a help desk with 300 tickets and 6 agents). No real people or companies.
- Unwind only sees reads that go through its recorder. Reads made outside it are invisible.
- Tested with one process per store; concurrent writers were not tested.
- The output is information to help a person decide, not advice; REVIEW items need a human.
- AI-assisted development: built with Claude Code. The demo video voice-over and music were generated with ElevenLabs (commercial-use plan).

## What existed before the hackathon
Nothing. All code, data and text in this repo were written from 2026-12-04 onward, for the
Relate by Neo4j Hackathon.
