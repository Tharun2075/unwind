"""Investigate, decide, undo, review.

Taint comes from ONE variable-length Cypher query (graph.TAINT_QUERY). The
verdict rules then look at the write history of each affected field:

REVERT  the field still holds the value of the newest tainted write and no write
        that is not tainted by this incident came after the earliest tainted
        write of that final run. Applied with compare-and-set; restore_to is the
        value just before the run. CAS miss at apply time -> REVIEW
        "changed during undo".
REVIEW  "later-good-write": an untainted write landed on the field later.
        "later-write-by-other-incident": the later write is tainted by another
        incident (or is another incident's undo): leave it to that incident / a human.
        "outside-edit": the current value matches no recorded write.
        "depends-on-deleted": a tainted re-link away from a record whose tainted
        DELETE is being restored.
KEEP    untainted writes since the incident start. Never changed.
"""
import json

from . import answers, graph as g
from .recorder import ABSENT, Recorder, old_on, parse_field_key, value_on, _same

DEFAULT_MAX_HOPS = 8
LINK_FIELD = "linked_ticket"

REASON_REVERT = "value unchanged since bad write; compare-and-set"
REASON_REVERTED = "reverted by compare-and-set"
CAS_MISS = "changed during undo"


def _enc(v):
    return json.dumps({"absent": True} if v is ABSENT else v, sort_keys=True)


def _dec(s):
    v = json.loads(s)
    return ABSENT if v == {"absent": True} else v


class Engine:
    def __init__(self, rec: Recorder, link_field: str = LINK_FIELD):
        self.rec = rec
        self.g = rec.gdb
        self.link_field = link_field

    # ------------------------------------------------------------ investigate
    def investigate(self, agent: str, since: int = None, max_hops: int = DEFAULT_MAX_HOPS):
        self.rec.flush()
        if agent == g.SYSTEM_AGENT:
            raise ValueError("cannot investigate the undo agent itself")
        if not g.rows(self.g, "MATCH (a:Agent {name: $a}) RETURN a.name AS n", {"a": agent}):
            raise ValueError(f"no agent named {agent!r} in the provenance store")
        since = int(since) if since is not None else 0
        taint = g.rows(self.g, g.taint_query(max_hops), {"agent": agent, "since": since})
        iid = f"INC-{agent}"
        c = self.g
        c.autocommit = False
        try:
            c.execute("MERGE (i:Incident {id: $id}) ON CREATE SET i.created = $now "
                      "SET i.agent = $agent, i.since_seq = $since, i.max_hops = $mh",
                      {"id": iid, "now": self.rec.clock(), "agent": agent, "since": since, "mh": int(max_hops)})
            c.execute("MATCH (:Incident {id: $id})-[t:TAINTED]->() DELETE t", {"id": iid})
            c.execute("UNWIND $rows AS r MATCH (i:Incident {id: $id}), (w:Write {id: r.write}) "
                      "CREATE (i)-[:TAINTED {hops: r.hops, via: r.via}]->(w)", {"id": iid, "rows": taint})
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.autocommit = True
        self.decide_all()
        return iid

    # ------------------------------------------------------------ data
    def _load(self):
        writes = {}
        by_field = {}
        for r in g.rows(self.g, """
                MATCH (a:Agent)-[:WROTE]->(w:Write)-[:ON]->(f:Field)
                RETURN f.key AS key, a.name AS agent, w.id AS id, w.seq AS seq, w.kind AS kind,
                       w.field AS field, w.old AS old, w.new AS new, w.row AS row, w.record AS record
                ORDER BY seq"""):
            w = writes.setdefault(r["id"], {k: r[k] for k in ("agent", "id", "seq", "kind", "field", "old", "new", "row", "record")})
            w.setdefault("keys", []).append(r["key"])
            by_field.setdefault(r["key"], []).append(w)
        incidents = {r["id"]: r for r in g.rows(self.g,
                     "MATCH (i:Incident) RETURN i.id AS id, i.agent AS agent, i.since_seq AS since ORDER BY id")}
        tainted = {}      # incident -> {write id: (hops, via)}
        tainted_by = {}   # write id -> set(incident)
        for r in g.rows(self.g, "MATCH (i:Incident)-[t:TAINTED]->(w:Write) "
                                "RETURN i.id AS inc, w.id AS w, t.hops AS hops, t.via AS via"):
            tainted.setdefault(r["inc"], {})[r["w"]] = (r["hops"], r["via"])
            tainted_by.setdefault(r["w"], set()).add(r["inc"])
        undone = {r["w"] for r in g.rows(self.g, "MATCH (:Write)-[:UNDID]->(w:Write) RETURN DISTINCT w.id AS w")}
        old_verdicts = {(r["inc"], r["w"]): r for r in g.rows(self.g,
                        "MATCH (i:Incident)-[v:VERDICT]->(w:Write) RETURN i.id AS inc, w.id AS w, "
                        "v.kind AS kind, v.reason AS reason, v.applied AS applied")}
        return writes, by_field, incidents, tainted, tainted_by, undone, old_verdicts

    # ------------------------------------------------------------ decide
    def decide_all(self):
        """(Re)compute VERDICT edges for every incident from the current state."""
        self.rec.flush()
        writes, by_field, incidents, tainted, tainted_by, undone, old_v = self._load()
        verdicts = []
        for iid, inc in incidents.items():
            verdicts.extend(self._decide(iid, inc, writes, by_field, tainted.get(iid, {}), tainted_by, undone, old_v))
        c = self.g
        c.autocommit = False
        try:
            c.execute("MATCH (:Incident)-[v:VERDICT]->() DELETE v")
            c.execute("""UNWIND $v AS v MATCH (i:Incident {id: v.inc}), (w:Write {id: v.write})
                         CREATE (i)-[x:VERDICT]->(w)
                         SET x.kind = v.kind, x.reason = v.reason, x.applied = v.applied,
                             x.field = v.field, x.grp = v.grp, x.restore_to = v.restore_to,
                             x.expected = v.expected, x.later_write = v.later_write,
                             x.later_agent = v.later_agent, x.later_value = v.later_value,
                             x.also_tainted_by = v.also""", {"v": verdicts})
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.autocommit = True
        return verdicts

    def _decide(self, iid, inc, writes, by_field, tI, tainted_by, undone, old_v):
        out = {}
        per_write_fields = {}   # write id -> {col: decision}
        for wid in tI:
            for key in writes[wid]["keys"]:
                per_write_fields.setdefault(wid, {})
        fields = sorted({k for wid in tI for k in writes[wid]["keys"]})
        for key in fields:
            _, rid, col = parse_field_key(key)
            hist = by_field[key]
            cur = self.rec.current(rid, col)
            for idx, w in enumerate(hist):
                if w["id"] not in tI:
                    continue
                d = {"field": key}
                if w["id"] in undone:
                    d.update(kind="REVERT", reason=REASON_REVERTED, applied=True)
                else:
                    later = [x for x in hist[idx + 1:] if x["id"] not in tI]
                    good = [x for x in later if x["agent"] != g.SYSTEM_AGENT and not tainted_by.get(x["id"])]
                    if good:
                        d.update(kind="REVIEW", reason="later-good-write", later=good[0], col=col)
                    elif later:
                        d.update(kind="REVIEW", reason="later-write-by-other-incident", later=later[0], col=col)
                    else:
                        newest = hist[-1]
                        if _same(cur, value_on(newest, col)):
                            start = len(hist) - 1
                            while start > 0 and hist[start - 1]["id"] in tI and hist[start - 1]["id"] not in undone:
                                start -= 1
                            d.update(kind="REVERT", reason=REASON_REVERT, applied=False,
                                     restore=old_on(hist[start], col), expected=cur,
                                     grp=(newest["record"] if newest["kind"] == "DELETE" else key))
                        else:
                            d.update(kind="REVIEW", reason="outside-edit")
                per_write_fields[w["id"]][col] = d

        # aggregate multi-field writes (DELETE spans every column of the row)
        for wid, cols in per_write_fields.items():
            w = writes[wid]
            ds = list(cols.values())
            non_revert = [d for d in ds if d["kind"] != "REVERT"]
            if w["kind"] == "DELETE" and not non_revert and not ds[0].get("applied"):
                row = {self.rec.key_col: parse_field_key(w["keys"][0])[1]}
                for col, d in cols.items():
                    row[col] = d["restore"]
                agg = dict(ds[0], restore=row, expected=ABSENT, field=w["record"])
            else:
                agg = dict(non_revert[0] if non_revert else ds[0])
                if w["kind"] == "DELETE":
                    agg["field"] = w["record"]
            out[wid] = agg

        # depends-on-deleted: tainted re-links away from a record whose tainted DELETE we restore
        deleted = {parse_field_key(writes[w]["keys"][0])[1] for w in tI if writes[w]["kind"] == "DELETE"}
        bad_groups = set()
        for wid, d in out.items():
            w = writes[wid]
            if w["kind"] == "SET" and w["field"] == self.link_field and w["old"] in deleted and not d.get("applied"):
                bad_groups.add(d.get("grp") or d["field"])
                d.update(kind="REVIEW", reason="depends-on-deleted", deleted=w["old"])
        for wid, d in out.items():
            if d["kind"] == "REVERT" and not d.get("applied") and d.get("grp") in bad_groups:
                d.update(kind="REVIEW", reason="depends-on-deleted")

        verdicts = []
        for wid, d in out.items():
            prev = old_v.get((iid, wid))
            reason = d["reason"]
            if prev and prev["reason"] == CAS_MISS and d["kind"] == "REVIEW":
                reason = CAS_MISS
            later = d.get("later")
            verdicts.append({
                "inc": iid, "write": wid, "kind": d["kind"], "reason": reason,
                "applied": bool(d.get("applied", False)), "field": d["field"],
                "grp": d.get("grp") if d["kind"] == "REVERT" else None,
                "restore_to": _enc(d["restore"]) if "restore" in d and d["kind"] == "REVERT" else None,
                "expected": _enc(d["expected"]) if "expected" in d and d["kind"] == "REVERT" else None,
                "later_write": later["id"] if later else None,
                "later_agent": later["agent"] if later else None,
                "later_value": _enc(value_on(later, d["col"])) if later else None,
                "also": sorted(tainted_by.get(wid, set()) - {iid}),
            })
        since = inc["since"] or 0
        for w in writes.values():
            if w["agent"] != g.SYSTEM_AGENT and w["seq"] >= since and not tainted_by.get(w["id"]):
                verdicts.append({"inc": iid, "write": w["id"], "kind": "KEEP", "reason": "untainted",
                                 "applied": False, "field": w["record"] if w["field"] == "*" else w["keys"][0],
                                 "grp": None, "restore_to": None, "expected": None, "later_write": None,
                                 "later_agent": None, "later_value": None, "also": []})
        return verdicts

    # ------------------------------------------------------------ undo
    def resolve_incident(self, ref: str) -> str:
        r = g.rows(self.g, "MATCH (i:Incident) WHERE i.id = $r OR i.agent = $r RETURN i.id AS id", {"r": ref})
        if not r:
            raise ValueError(f"no incident {ref!r}; run `unwind investigate <agent>` first")
        return r[0]["id"]

    def undo(self, ref: str, dry_run: bool = False):
        iid = self.resolve_incident(ref)
        self.decide_all()
        todo = g.rows(self.g, """
            MATCH (:Incident {id: $id})-[v:VERDICT {kind: 'REVERT'}]->(w:Write)
            WHERE v.applied = false
            RETURN w.id AS write, w.seq AS seq, w.kind AS wkind, v.grp AS grp,
                   v.restore_to AS restore_to, v.expected AS expected
            ORDER BY seq""", {"id": iid})
        groups = {}
        for t in todo:
            groups.setdefault(t["grp"], []).append(t)
        report = {"incident": iid, "applied": [], "cas_miss": [], "dry_run": dry_run}
        db = self.rec.db
        tbl, keyc = self.rec.table, self.rec.key_col
        # rows first (a restored row may carry earlier tainted field writes)
        order = sorted(groups, key=lambda k: (0 if "." not in k else 1, k))
        for grp in order:
            items = groups[grp]
            ids = [t["write"] for t in items]
            if "." not in grp:   # row restore after a tainted DELETE
                d = next(t for t in items if t["wkind"] == "DELETE")
                row = _dec(d["restore_to"])
                rid = row[keyc]
                cols = [keyc] + [c for c in self.rec.data_cols]
                if dry_run:
                    ok = db.execute(f"SELECT 1 FROM {tbl} WHERE {keyc} = ?", (rid,)).fetchone() is None
                else:
                    cur = db.execute(
                        f"INSERT INTO {tbl} ({', '.join(cols)}) SELECT {', '.join('?' for _ in cols)} "
                        f"WHERE NOT EXISTS (SELECT 1 FROM {tbl} WHERE {keyc} = ?)",
                        [row[c] for c in cols] + [rid])
                    ok = cur.rowcount == 1
                    if ok:
                        self.rec.record_restore(rid, "*", None, None, ids, row={c: row[c] for c in self.rec.data_cols})
                (report["applied"] if ok else report["cas_miss"]).append((grp, ids, None, row))
            else:
                _, rid, col = parse_field_key(grp)
                col = self.rec._col(col)
                restore, expected = _dec(items[0]["restore_to"]), _dec(items[0]["expected"])
                if dry_run:
                    ok = _same(self.rec.current(rid, col), expected)
                else:
                    cur = db.execute(f"UPDATE {tbl} SET {col} = ? WHERE {keyc} = ? AND {col} IS ?",
                                     (restore, rid, expected))
                    ok = cur.rowcount == 1
                    if ok:
                        self.rec.record_restore(rid, col, expected, restore, ids)
                (report["applied"] if ok else report["cas_miss"]).append((grp, ids, expected, restore))
        if not dry_run:
            self.rec.flush()
            if report["cas_miss"]:
                miss = [w for _, ids, _, _ in report["cas_miss"] for w in ids]
                self.g.execute("UNWIND $w AS wid MATCH (:Incident {id: $id})-[v:VERDICT]->(:Write {id: wid}) "
                               "SET v.kind = 'REVIEW', v.reason = $r, v.applied = false",
                               {"w": miss, "id": iid, "r": CAS_MISS})
            self.decide_all()
        return report

    # ------------------------------------------------------------ queries for output
    def counts(self, iid: str):
        res = {"REVERT": 0, "REVIEW": 0, "KEEP": 0, "applied": 0, "reasons": {}}
        for r in g.rows(self.g, "MATCH (:Incident {id: $id})-[v:VERDICT]->() "
                                "RETURN v.kind AS kind, v.reason AS reason, v.applied AS applied, count(*) AS n",
                        {"id": iid}):
            res[r["kind"]] += r["n"]
            if r["applied"]:
                res["applied"] += r["n"]
            if r["kind"] == "REVIEW":
                res["reasons"][r["reason"]] = res["reasons"].get(r["reason"], 0) + r["n"]
        return res

    def review(self, ref: str):
        """The human review queue, most downstream damage first (ties by seq)."""
        iid = self.resolve_incident(ref)
        down = {r["write"]: r["downstream"] for r in answers.review_queue(self.g, iid)}
        out = []
        for r in g.rows(self.g, """
                MATCH (:Incident {id: $id})-[v:VERDICT {kind: 'REVIEW'}]->(w:Write)<-[:WROTE]-(a:Agent)
                RETURN w.id AS write, w.seq AS seq, w.kind AS wkind, w.new AS bad, a.name AS agent,
                       v.field AS field, v.reason AS reason, v.later_write AS later_write,
                       v.later_agent AS later_agent, v.later_value AS later_value,
                       v.also_tainted_by AS also
                ORDER BY seq""", {"id": iid}):
            r = dict(r)
            if "." in r["field"]:
                _, rid, col = parse_field_key(r["field"])
                cur = self.rec.current(rid, col)
            else:
                rid = int(r["field"].split(":", 1)[1])
                cur = "present" if self.rec._row(rid) else ABSENT
            r["current"] = cur
            r["later_value"] = _dec(r["later_value"]) if r["later_value"] is not None else None
            if r["wkind"] == "DELETE":
                r["bad"] = "<deleted>"
            r["downstream"] = down.get(r["write"], 0)
            out.append(r)
        out.sort(key=lambda r: -r["downstream"])
        return iid, out

    def taint_rows(self, iid: str):
        return g.rows(self.g, """
            MATCH (i:Incident {id: $id})-[t:TAINTED]->(w:Write)<-[:WROTE]-(a:Agent)
            OPTIONAL MATCH (i)-[v:VERDICT]->(w)
            RETURN w.id AS write, w.seq AS seq, w.kind AS kind, w.field AS field, w.record AS record,
                   w.old AS old, w.new AS new, a.name AS agent, t.hops AS hops, t.via AS via,
                   v.kind AS verdict, v.reason AS reason, v.also_tainted_by AS also
            ORDER BY hops, seq""", {"id": iid})

    def incidents(self):
        return g.rows(self.g, "MATCH (i:Incident) OPTIONAL MATCH (i)-[t:TAINTED]->() "
                              "RETURN i.id AS id, i.agent AS agent, i.since_seq AS since, count(t) AS tainted ORDER BY id")
