# Relate quirks and build notes (relate-db 1.5.0, macOS arm64)

Every Cypher statement in `unwind/` was run on relate-db 1.5.0 (Python) and the
`relate` CLI of the same release. Nothing here has been filed upstream.

## Quirks found
1. **Constraint and index on the same property cannot coexist.** Creating a
   uniqueness constraint fails while a plain index exists on that label/property.
   Workaround: we create constraints only (they back lookups too). See `graph.SCHEMA`.
2. **Variable-length bounds do not take parameters.** `[:DERIVED_FROM*0..$max]`
   is rejected. Workaround: `max_hops` is validated as an integer in 0..50 in code
   and formatted into the query text (`graph.taint_query`). No user string reaches
   the query text.
3. **Autocommit is slow for bulk writes.** One commit per statement made the
   1,200-write demo about 40x slower. Workaround: `autocommit = False`, `UNWIND $list`
   batches, one `commit()` per flush (`Recorder.flush`).
4. **One process per store.** We open one read-write connection per process and
   close it before another process (e.g. the `relate` CLI) opens the file. We did
   not test concurrent writers from two processes.
5. `relate` CLI sends anonymous telemetry by default; we ran `relate telemetry off`.

## Home-made parts (REUSE check)
| part | rejected replacement | why |
|---|---|---|
| Recorder (`unwind/recorder.py`): wraps SQLite writes, records reads -> DERIVED_FROM | SQLite triggers / CDC tools | triggers see writes but not which values an agent *read*; the read set is the whole point |
| Verdict engine (`unwind/engine.py`) | none found | no library decides REVERT/REVIEW per field with compare-and-set; this is the product |
| Taint tree printer (`unwind/tree.py`) | `rich.tree` (MIT) | `rich` is not installed here; ~90 lines of plain text keeps the only runtime dependency `relate-db` |
| CLI on `argparse` | `click` / `typer` (BSD / MIT) | neither installed; stdlib keeps `pip install` to one dependency |
| Colour (`unwind/theme.py`, 24-bit ANSI) | `rich` (MIT) | same reason; colours are copied verbatim from the brand lock |
| Simulator (`unwind/sim.py`) | Faker (MIT) | we need exact value-level ground truth, not fake text |
