# Unwind

**Undo one bad AI agent's writes — and every write that trusted them — without touching good work.**

Draft README (wave 1). Built on [Relate](https://pypi.org/project/relate-db/) 1.5.0, the embedded graph database from Neo4j.

## What it is
Several AI agents share one database. One agent goes bad (here: `pricer-v2` after a redeploy as
`pricer-v2.1-rc` writes absurd price quotes). Other agents then *read* those bad values and write
new values based on them. Unwind records every write and every read in a Relate graph, finds the
full blast radius with one Cypher query, and undoes it safely.

What is different from tools that only detect, explain or restore files:
1. **Active repair on a shared database.** It writes the old values back into the live SQLite table.
2. **Second-hand taint.** It follows "agent B read what agent A wrote" chains, not just agent A's own rows.
3. **Compare-and-set that never touches good work.** A value is restored only if it still holds the
   bad value; anything a good agent or a human changed later goes to a review queue instead.
4. **A measured before and after.** Every number below comes from `unwind stats`, checked against
   the simulator's ground truth; none is typed by hand.

## Quick start
```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'   # Python >= 3.9, one runtime dependency: relate-db==1.5.0
make demo     # generate the synthetic run, investigate pricer-v2, undo, print the scoreboard (< 1 s)
make faults   # six fault scenarios, PASS/FAIL table
make test     # pytest
```
Then open the store with the Relate CLI:
```bash
relate -d unwind.rl "MATCH ()-[v:VERDICT]->() RETURN v.kind, count(*)"
relate -d unwind.rl "MATCH (i:Incident)-[t:TAINTED]->(w:Write) RETURN i.id, t.hops, count(*) ORDER BY t.hops"
```

## The taint query (the one place the graph matters)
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

## Graph model
```
(:Agent {name, model})-[:WROTE]->(:Write {id, seq, kind, field, record, old, new, row, ts, task, model})
(:Write)-[:ON]->(:Field {key})-[:OF]->(:Record {key})
(:Write)-[:DERIVED_FROM]->(:Write)              the writer had read the value the target wrote
(:Write {kind:'RESTORE'})-[:UNDID]->(:Write)     written by unwind itself (agent "unwind")
(:Incident {id, agent, since_seq, max_hops})-[:TAINTED {hops, via}]->(:Write)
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

Global options: `--db tickets.db --graph unwind.rl --results results`. Colour only on a terminal; `NO_COLOR=1` turns it off, `UNWIND_THEME=light` picks the light palette. Every printed value has control characters escaped (`\x1b` prints as text), so data in the table cannot drive your terminal.

## Measured results (seed 7, `make demo`, this repo's `results/stats.json`)
```
measure                                          | value
-------------------------------------------------+---------------
Writes recorded (all agents)                     | 1200
Bad agent's own bad writes (hop 0)               | 134
Truly bad writes (ground truth)                  | 267
Tainted writes found by one Cypher query         | 267
  of which second-hand (hop >= 1)                | 133
Naive SQL filter on agent name catches           | 134
Naive SQL filter misses                          | 133
Records touched directly / tainted               | 81 / 83
Precision / recall vs ground truth               | 1.0 / 1.0
REVERT / REVIEW / KEEP                           | 251 / 16 / 231
Reverts applied (compare-and-set)                | 251
Good writes changed by undo                      | 0
Bad values still live after undo (all in REVIEW) | 1
Good writes a full backup restore would destroy  | 231
Taint query time, median ms                      | 3.61
```
Honest reading of these numbers:
- Precision and recall are 1.0 because in the simulator **every read goes through the recorder**.
  In a real system, any read that is not recorded is an edge Unwind cannot see.
- Chains in this synthetic run are shallow: 134 direct, 109 at one hop, 24 at two hops, none deeper.
- The naive filter `WHERE agent = 'pricer-v2' AND seq >= since` finds the 134 direct writes and misses
  all 133 second-hand ones; without the `since` cut it would also hit 197 good writes made before the redeploy.
- "Backup restore" = restore the table to its state before seq 703 (the first write by `pricer-v2.1-rc`): it would destroy all 231 good
  writes made since, plus 10 human edits.
- The one bad value still live after undo is in the review queue (`depends-on-deleted`), on purpose.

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

## Libraries and licences
- relate-db 1.5.0 (Apache-2.0), the only runtime dependency
- Python standard library: sqlite3, argparse, json
- optional: anthropic (MIT), openai (Apache-2.0); tests: pytest (MIT)

Unwind itself is MIT (see LICENSE).

## Data, limits, and notes
- All data is **synthetic** (a help desk with 300 tickets and 6 agents). No real people or companies.
- Unwind only sees reads that go through its recorder. Reads made outside it are invisible.
- Tested with one process per store; concurrent writers were not tested.
- The output is information to help a person decide, not advice; REVIEW items need a human.
- AI-assisted development: built with Claude Code.
