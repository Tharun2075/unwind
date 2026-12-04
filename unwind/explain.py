"""Explain one write: its provenance path back to the bad agent, and the verdicts.

Rule-based by default. With ``--llm`` and a key in the environment it asks a model
for a 3-line plain-English explanation of the same facts. No key, no SDK or any
API error -> the rule-based text, never an exception.

Env: ANTHROPIC_API_KEY (preferred) or OPENAI_API_KEY; model from UNWIND_MODEL
(BLASTRADIUS_MODEL is accepted too). Defaults: claude-opus-5-5 for Anthropic;
for OpenAI set UNWIND_MODEL yourself (fallback gpt-4o-mini).
"""
import os

from . import graph as g
from .theme import safe

ANTHROPIC_DEFAULT = "claude-opus-5-5"
OPENAI_DEFAULT = "gpt-4o-mini"


def _w(conn, wid):
    r = g.rows(conn, """MATCH (a:Agent)-[:WROTE]->(w:Write {id: $id})
                        RETURN w.id AS id, w.seq AS seq, w.kind AS kind, w.record AS record, w.field AS field,
                               w.old AS old, w.new AS new, w.model AS model, w.task AS task, a.name AS agent""",
               {"id": wid})
    return r[0] if r else None


def _step(w):
    tgt = w["record"] if w["field"] == "*" else f'{w["record"]}.{w["field"]}'
    if w["kind"] == "DELETE":
        what = f"deleted {w['record']}"
    elif w["kind"] == "RESTORE":
        what = f"restored {tgt} to {w['new']!r}"
    else:
        what = f"set {tgt} from {w['old']!r} to {w['new']!r}"
    return safe(f"{w['id']} (seq {w['seq']}) {w['agent']} [{w['model']}] {what}")


def facts(conn, wid):
    w = _w(conn, wid)
    if w is None:
        raise ValueError(f"no write {wid!r}")
    out = {"write": w, "paths": [], "verdicts": [], "reads": []}
    for t in g.rows(conn, "MATCH (i:Incident)-[t:TAINTED]->(:Write {id: $id}) "
                          "RETURN i.id AS inc, i.agent AS agent, t.hops AS hops, t.via AS via ORDER BY inc", {"id": wid}):
        out["paths"].append({"incident": t["inc"], "agent": t["agent"], "hops": t["hops"],
                             "steps": [_w(conn, x) for x in t["via"]]})
    out["verdicts"] = g.rows(conn, "MATCH (i:Incident)-[v:VERDICT]->(:Write {id: $id}) "
                                   "RETURN i.id AS inc, v.kind AS kind, v.reason AS reason, v.applied AS applied "
                                   "ORDER BY inc", {"id": wid})
    out["reads"] = [r["id"] for r in g.rows(conn, "MATCH (:Write {id: $id})-[:DERIVED_FROM]->(s:Write) "
                                                  "RETURN s.id AS id ORDER BY id", {"id": wid})]
    out["undone_by"] = [r["id"] for r in g.rows(conn, "MATCH (r:Write)-[:UNDID]->(:Write {id: $id}) "
                                                      "RETURN r.id AS id", {"id": wid})]
    return out


def rule_text(f):
    w = f["write"]
    lines = [_step(w)]
    if f["reads"]:
        lines.append(f"  read before writing: {', '.join(f['reads'])}")
    if not f["paths"]:
        lines.append("  not tainted by any open incident.")
    for p in f["paths"]:
        lines.append(f"  {p['incident']}: {p['hops']} hop(s) from {p['agent']}:")
        for i, s in enumerate(p["steps"]):
            arrow = "    " if i == 0 else "    -> read by "
            lines.append(arrow + _step(s))
    for v in f["verdicts"]:
        state = "applied" if v["applied"] else "pending"
        lines.append(f"  verdict {v['inc']}: {v['kind']} ({v['reason']}; {state})")
    if f["undone_by"]:
        lines.append(f"  undone by {', '.join(f['undone_by'])}")
    return "\n".join(lines)


def _model():
    return os.environ.get("UNWIND_MODEL") or os.environ.get("BLASTRADIUS_MODEL")


def llm_text(f, rule):
    """3-line plain explanation from a model, or None (caller falls back to rule text)."""
    prompt = ("Explain to a help-desk lead, in exactly 3 short plain lines, why this database write "
              "was flagged and what will happen to it. Facts (from a provenance graph):\n" + rule)
    try:
        if os.environ.get("ANTHROPIC_API_KEY"):
            import anthropic
            client = anthropic.Anthropic()
            resp = client.messages.create(model=_model() or ANTHROPIC_DEFAULT, max_tokens=2000,
                                          output_config={"effort": "low"},
                                          messages=[{"role": "user", "content": prompt}])
            if resp.stop_reason == "refusal":
                return None
            return "\n".join(b.text for b in resp.content if b.type == "text").strip() or None
        if os.environ.get("OPENAI_API_KEY"):
            from openai import OpenAI
            resp = OpenAI().chat.completions.create(model=_model() or OPENAI_DEFAULT,
                                                    messages=[{"role": "user", "content": prompt}])
            return (resp.choices[0].message.content or "").strip() or None
    except Exception as e:   # no SDK installed, network, quota: fall back, never fail
        return f"__error__ {type(e).__name__}"
    return None


def explain(conn, wid, use_llm=False):
    f = facts(conn, wid)
    rule = rule_text(f)
    if not use_llm:
        return rule
    got = llm_text(f, rule)
    if got is None:
        return rule + "\n  (--llm: no ANTHROPIC_API_KEY or OPENAI_API_KEY set; showing rule-based text)"
    if got.startswith("__error__"):
        return rule + f"\n  (--llm failed: {got[10:]}; showing rule-based text)"
    return rule + "\n\nModel explanation:\n" + got
