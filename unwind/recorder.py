"""Recorder: the provenance sidecar.

Your app keeps its own database (here: a SQLite ``tickets`` table). Every agent
read and write goes through the Recorder, which performs the SQLite operation and
records provenance in a Relate single-file store:

* ``read()``  returns the value AND remembers which recorded Write produced it.
* ``write()`` updates SQLite and records a Write with DERIVED_FROM edges to every
  Write the same agent read in its current task (or since its previous write,
  ``window="write"``).
* ``delete()`` removes a row and records a DELETE Write (with the full row, so it
  can be restored).

Edits made to SQLite without the Recorder ("outside edits") are not recorded;
they are detected later because the current value no longer equals the value of
the last recorded write on that field.
"""
import datetime as _dt
import json
import sqlite3

from . import graph as g

ABSENT = type("Absent", (), {"__repr__": lambda self: "<absent>", "__bool__": lambda self: False})()


def field_key(prefix: str, record_id, field: str) -> str:
    return f"{prefix}:{record_id}.{field}"


def record_key(prefix: str, record_id) -> str:
    return f"{prefix}:{record_id}"


def parse_field_key(key: str):
    rec, field = key.rsplit(".", 1)
    prefix, rid = rec.split(":", 1)
    return prefix, int(rid), field


def _utc_now():
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


class Recorder:
    def __init__(self, target_db: str, graph_path: str, table: str = None,
                 prefix: str = None, window: str = "task", clock=None):
        if window not in ("task", "write"):
            raise ValueError("window must be 'task' or 'write'")
        self.window = window
        self.clock = clock or _utc_now
        self.gdb = g.connect(graph_path)
        # The store remembers which table it records (one (:Config) node), so later
        # commands (`unwind review`, `undo`) need no --table. Default: tickets/ticket.
        cfg = g.rows(self.gdb, "MATCH (c:Config) RETURN c.table AS table, c.prefix AS prefix")
        if cfg:
            for name, given, stored in (("table", table, cfg[0]["table"]), ("prefix", prefix, cfg[0]["prefix"])):
                if given is not None and given != stored:
                    self.gdb.close()
                    raise ValueError(f"{graph_path} records {name} {stored!r}, not {given!r}")
            table, prefix = cfg[0]["table"], cfg[0]["prefix"]
        else:
            table, prefix = table or "tickets", prefix or "ticket"
        self.table = table
        self.prefix = prefix
        self.db = sqlite3.connect(target_db, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.columns = [r[1] for r in self.db.execute(f"PRAGMA table_info({table})")]
        if not self.columns:
            self.gdb.close()
            raise ValueError(f"table {table!r} not found in {target_db}")
        if not cfg:
            self.gdb.execute("CREATE (:Config {table: $t, prefix: $p})", {"t": table, "p": prefix})
        self.key_col = self.columns[0]
        self.data_cols = self.columns[1:]
        self._buf_writes = []
        self._buf_edges = []      # (src, dst) DERIVED_FROM
        self._buf_undid = []      # (restore_id, undone_id)
        self._agents = {}         # name -> model (pending merge)
        self._known_fields = set()
        self._reads = {}          # agent -> list of write ids read in current window
        self._task = {}           # agent -> task id
        self._task_n = 0
        self._last = {}           # field key -> (write id, value on that field)
        self._seq = 0
        self._load_state()

    # ------------------------------------------------------------------ state
    def _load_state(self):
        for r in g.rows(self.gdb, "MATCH (f:Field) RETURN f.key AS k"):
            self._known_fields.add(r["k"])
        res = g.rows(self.gdb, "MATCH (w:Write) RETURN max(w.seq) AS s")
        self._seq = (res[0]["s"] if res and res[0]["s"] is not None else 0)
        hist = g.rows(self.gdb, """
            MATCH (w:Write)-[:ON]->(f:Field)
            RETURN f.key AS key, w.id AS id, w.seq AS seq, w.kind AS kind,
                   w.field AS field, w.new AS new, w.row AS row
            ORDER BY seq""")
        for h in hist:
            col = h["key"].rsplit(".", 1)[1]
            self._last[h["key"]] = (h["id"], value_on(h, col))

    def _col(self, field):
        if field not in self.data_cols:
            raise ValueError(f"unknown field {field!r}; columns: {self.data_cols}")
        return field

    def _row(self, record_id):
        r = self.db.execute(f"SELECT * FROM {self.table} WHERE {self.key_col} = ?", (record_id,)).fetchone()
        return dict(r) if r is not None else None

    def current(self, record_id, field):
        row = self._row(record_id)
        return ABSENT if row is None else row[self._col(field)]

    # ------------------------------------------------------------------ tasks
    def begin_task(self, agent: str, model: str = None) -> str:
        self._task_n += 1
        self._task[agent] = f"t{self._task_n:05d}"
        self._reads[agent] = []
        if model is not None or agent not in self._agents:
            self._agents[agent] = model
        return self._task[agent]

    def _ensure_task(self, agent):
        if agent not in self._task:
            self.begin_task(agent)

    # ------------------------------------------------------------------ API
    def read(self, agent: str, record_id, field: str):
        """Return the current value and record which Write produced it (if any)."""
        value = self.current(record_id, field)
        self.note_read(agent, record_id, field, value)
        return None if value is ABSENT else value

    def note_read(self, agent: str, record_id, field: str, value):
        """Record that ``agent`` saw ``value`` in a field it read itself (adapters use this)."""
        self._ensure_task(agent)
        last = self._last.get(field_key(self.prefix, record_id, self._col(field)))
        # Only attribute the read to a recorded write if the value still is that
        # write's value; otherwise it came from an outside edit (or the seed).
        if last is not None and _same(last[1], value):
            if last[0] not in self._reads[agent]:
                self._reads[agent].append(last[0])

    def note_write(self, agent: str, record_id, field: str, old, new, model: str = None) -> str:
        """Record a field change the caller already made in the table (adapters use this)."""
        self._ensure_task(agent)
        return self._record(agent, "SET", record_id, self._col(field), old=old, new=new, model=model)

    def note_delete(self, agent: str, record_id, row: dict, model: str = None) -> str:
        """Record a row delete the caller already made; ``row`` is the full row before it."""
        self._ensure_task(agent)
        return self._record(agent, "DELETE", record_id, "*", row=row, model=model)

    def write(self, agent: str, record_id, field: str, value, model: str = None) -> str:
        self._ensure_task(agent)
        col = self._col(field)
        old = self.current(record_id, col)
        if old is ABSENT:
            raise KeyError(f"{self.prefix} {record_id} does not exist")
        self.db.execute(f"UPDATE {self.table} SET {col} = ? WHERE {self.key_col} = ?", (value, record_id))
        return self._record(agent, "SET", record_id, col, old=old, new=value, model=model)

    def delete(self, agent: str, record_id, model: str = None) -> str:
        self._ensure_task(agent)
        row = self._row(record_id)
        if row is None:
            raise KeyError(f"{self.prefix} {record_id} does not exist")
        self.db.execute(f"DELETE FROM {self.table} WHERE {self.key_col} = ?", (record_id,))
        return self._record(agent, "DELETE", record_id, "*", row=row, model=model)

    # used by unwind undo only
    def record_restore(self, record_id, field, old, new, undid, row=None) -> str:
        agent = g.SYSTEM_AGENT
        self._agents.setdefault(agent, "rule-based")
        self._task.setdefault(agent, "undo")
        self._reads[agent] = []
        wid = self._record(agent, "RESTORE", record_id, field, old=old, new=new, row=row, derive=False)
        for u in undid:
            self._buf_undid.append((wid, u))
        return wid

    # ------------------------------------------------------------------ internals
    def _record(self, agent, kind, record_id, field, old=None, new=None, row=None, model=None, derive=True):
        self._seq += 1
        wid = f"w{self._seq:05d}"
        if model is not None:
            self._agents[agent] = model
        elif agent not in self._agents:
            self._agents[agent] = None
        fields = self.data_cols if field == "*" else [field]
        fkeys = [field_key(self.prefix, record_id, f) for f in fields]
        self._buf_writes.append({
            "id": wid, "seq": self._seq, "agent": agent, "kind": kind,
            "record": record_key(self.prefix, record_id), "field": field,
            "old": None if old is ABSENT else old, "new": None if new is ABSENT else new,
            "row": json.dumps(row, sort_keys=True) if row is not None else None,
            "ts": self.clock(), "task": self._task.get(agent), "model": self._agents.get(agent),
            "fields": fkeys,
        })
        if derive:
            for src in self._reads.get(agent, []):
                if src != wid:
                    self._buf_edges.append((wid, src))
            if self.window == "write":
                self._reads[agent] = []
        for f, fk in zip(fields, fkeys):
            if kind == "DELETE":
                self._last[fk] = (wid, ABSENT)
            elif field == "*":
                self._last[fk] = (wid, row[f])
            else:
                self._last[fk] = (wid, new)
        return wid

    def flush(self):
        if not (self._buf_writes or self._agents or self._buf_edges or self._buf_undid):
            return
        c = self.gdb
        c.autocommit = False
        try:
            agents = [{"name": n, "model": m} for n, m in self._agents.items()]
            c.execute("UNWIND $a AS a MERGE (x:Agent {name: a.name}) "
                      "SET x.model = coalesce(a.model, x.model)", {"a": agents})
            new_fields = []
            for w in self._buf_writes:
                for fk in w["fields"]:
                    if fk not in self._known_fields:
                        self._known_fields.add(fk)
                        new_fields.append({"key": fk, "record": fk.rsplit(".", 1)[0]})
            if new_fields:
                c.execute("UNWIND $f AS f MERGE (r:Record {key: f.record}) "
                          "CREATE (:Field {key: f.key})-[:OF]->(r)", {"f": new_fields})
            if self._buf_writes:
                c.execute("""
                    UNWIND $w AS w
                    MATCH (a:Agent {name: w.agent})
                    CREATE (a)-[:WROTE]->(x:Write {id: w.id, seq: w.seq, kind: w.kind, field: w.field,
                                                   record: w.record, old: w.old, new: w.new, row: w.row,
                                                   ts: w.ts, task: w.task, model: w.model})
                    WITH x, w
                    UNWIND w.fields AS fk
                    MATCH (f:Field {key: fk})
                    CREATE (x)-[:ON]->(f)""", {"w": self._buf_writes})
            if self._buf_edges:
                c.execute("UNWIND $e AS e MATCH (a:Write {id: e[0]}), (b:Write {id: e[1]}) "
                          "CREATE (a)-[:DERIVED_FROM]->(b)", {"e": [list(e) for e in self._buf_edges]})
            if self._buf_undid:
                c.execute("UNWIND $e AS e MATCH (a:Write {id: e[0]}), (b:Write {id: e[1]}) "
                          "CREATE (a)-[:UNDID]->(b)", {"e": [list(e) for e in self._buf_undid]})
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.autocommit = True
        self._buf_writes, self._buf_edges, self._buf_undid = [], [], []
        self._agents = {}

    def close(self):
        self.flush()
        self.gdb.close()
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _same(a, b) -> bool:
    if a is ABSENT or b is ABSENT:
        return a is b
    return a == b


def value_on(w: dict, col: str):
    """The value a recorded write left in column ``col`` (ABSENT for a deleted row)."""
    if w["kind"] == "DELETE":
        return ABSENT
    if w["field"] == "*":
        return json.loads(w["row"])[col]
    return w["new"]


def old_on(w: dict, col: str):
    """The value column ``col`` held just before this write."""
    if w["kind"] == "DELETE":
        return json.loads(w["row"])[col]
    if w["field"] == "*":       # row RESTORE: the row did not exist before
        return ABSENT
    return w["old"]
