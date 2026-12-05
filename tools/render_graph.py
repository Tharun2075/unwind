"""Draw one real taint path from unwind.rl as docs/taint-graph.png and .svg.

The path is queried through relate-db (the same taint query the CLI runs), never typed in:
the deepest tainted write, its shortest DERIVED_FROM chain back to the bad agent's write,
and for every write on it the agent that wrote it, the field, the record and the verdict.

Run from the repo root after `make demo`:  python tools/render_graph.py
Needs the docs extra (pip install -e ".[docs]": networkx, matplotlib); the app itself does not.
Colours: BRAND.lock (chart palette for node kinds, status tokens for verdicts).
"""
import argparse
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import networkx as nx  # noqa: E402
from matplotlib import font_manager  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from unwind import graph  # noqa: E402

# BRAND.lock blast-radius v1, light theme and chart palette (generated/tokens.json), verbatim.
BG, INK, MUTED, LINE = "#F7F5EF", "#14120F", "#5C574D", "#8F887A"
SURFACE = "#FDFCF9"
CHART = ["#464C24", "#C68153", "#4F6D8C", "#8A4242", "#B8962E"]
VERDICT = {"REVERT": "#2E6B3A", "REVIEW": "#8A5A00", "KEEP": "#5C574D"}
KIND = {"agent": CHART[0], "bad_agent": CHART[3], "field": CHART[2], "record": CHART[4]}
DERIVED = CHART[1]

DETAIL = """
MATCH (a:Agent)-[:WROTE]->(w:Write {id: $id})-[:ON]->(f:Field)-[:OF]->(r:Record)
OPTIONAL MATCH (:Incident {id: $incident})-[v:VERDICT]->(w)
RETURN a.name AS agent, f.key AS field, r.key AS record, v.kind AS verdict, v.reason AS reason
"""


def pick_font():
    """Geist (the BRAND.lock UI face) if installed; matplotlib does not scan ~/Library/Fonts itself."""
    dirs = [os.path.expanduser("~/Library/Fonts"), "/Library/Fonts",
            os.path.expanduser("~/.local/share/fonts"), "/usr/share/fonts"]
    for d in dirs:
        for name in ("Geist-Regular.otf", "Geist-Medium.otf", "Geist-SemiBold.otf", "Geist-Bold.otf"):
            if os.path.exists(os.path.join(d, name)):
                font_manager.fontManager.addfont(os.path.join(d, name))
    names = {f.name for f in font_manager.fontManager.ttflist}
    return "Geist" if "Geist" in names else "DejaVu Sans"


def deepest_path(conn, agent, since, max_hops):
    rows = graph.rows(conn, graph.taint_query(max_hops), {"agent": agent, "since": since})
    top = max(r["hops"] for r in rows)
    row = min((r for r in rows if r["hops"] == top), key=lambda r: r["write"])
    return row["via"], len(rows), top


def build(conn, via, incident):
    g = nx.DiGraph()
    writes = []
    for wid in via:
        d = graph.rows(conn, DETAIL, {"id": wid, "incident": incident})[0]
        writes.append((wid, d))
        g.add_node(wid, kind="write", verdict=d["verdict"] or "KEEP", reason=d["reason"])
        g.add_node("A:" + d["agent"], kind="agent", label=d["agent"])
        g.add_node("F:" + d["field"], kind="field", label=d["field"].split(":", 1)[1])
        g.add_node("R:" + d["record"], kind="record", label=d["record"])
        g.add_edge("A:" + d["agent"], wid, rel="WROTE")
        g.add_edge(wid, "F:" + d["field"], rel="ON")
        g.add_edge("F:" + d["field"], "R:" + d["record"], rel="OF")
    for later, earlier in zip(via[1:], via[:-1]):
        g.add_edge(later, earlier, rel="DERIVED_FROM")
    return g, writes


def layout(g, via):
    pos = {wid: (i * 2.0, 0.0) for i, wid in enumerate(via)}
    for kind, y in (("agent", 1.7), ("field", -1.6), ("record", -3.0)):
        for n, a in g.nodes(data=True):
            if a["kind"] != kind:
                continue
            xs = [pos[w][0] for w in via if g.has_edge(n, w) or g.has_edge(w, n)]
            if kind == "record":
                xs = [pos[w][0] for w in via for f in g.predecessors(n) if g.has_edge(w, f)]
            pos[n] = (sum(xs) / len(xs), y)
    # spread nodes of one row that landed on the same x
    for y in (1.7, -1.6, -3.0):
        row = sorted((n for n in pos if pos[n][1] == y), key=lambda n: pos[n][0])
        for a, b in zip(row, row[1:]):
            if pos[b][0] - pos[a][0] < 1.6:
                pos[b] = (pos[a][0] + 1.6, y)
    return pos


def draw(g, via, writes, pos, agent, n_tainted, out_base):
    font = pick_font()
    plt.rcParams.update({"font.family": font, "svg.fonttype": "none"})
    fig, ax = plt.subplots(figsize=(16, 8.4), dpi=110)
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(BG)
    ax.axis("off")

    rel_style = {"WROTE": (LINE, 1.2, "solid"), "ON": (LINE, 1.0, "solid"),
                 "OF": (LINE, 1.0, "dotted"), "DERIVED_FROM": (DERIVED, 2.6, "solid")}
    for rel, (col, wd, ls) in rel_style.items():
        es = [(u, v) for u, v, a in g.edges(data=True) if a["rel"] == rel]
        nx.draw_networkx_edges(g, pos, edgelist=es, ax=ax, edge_color=col, width=wd, style=ls,
                               arrows=True, arrowsize=16, node_size=2600,
                               connectionstyle="arc3,rad=0.0" if rel != "DERIVED_FROM" else "arc3,rad=-0.28")
    for later, earlier in zip(via[1:], via[:-1]):
        x = (pos[later][0] + pos[earlier][0]) / 2
        ax.text(x, 0.62, "DERIVED_FROM", ha="center", va="center", fontsize=7.5, color=MUTED)

    for kind in ("agent", "field", "record"):
        ns = [n for n, a in g.nodes(data=True) if a["kind"] == kind]
        cols = [KIND["bad_agent"] if g.nodes[n].get("label") == agent else KIND[kind] for n in ns]
        shape = {"agent": "s", "field": "o", "record": "D"}[kind]
        nx.draw_networkx_nodes(g, pos, nodelist=ns, ax=ax, node_color=cols, node_shape=shape,
                               node_size=1500 if kind != "agent" else 1700, edgecolors=SURFACE, linewidths=2)
        for n in ns:
            x, y = pos[n]
            ax.text(x, y + (0.42 if kind == "agent" else -0.45), g.nodes[n]["label"], ha="center",
                    va="center", fontsize=10, color=INK, family=font)

    for hop, (wid, d) in enumerate(writes):
        v = g.nodes[wid]["verdict"]
        nx.draw_networkx_nodes(g, pos, nodelist=[wid], ax=ax, node_color=VERDICT[v], node_size=2600,
                               edgecolors=SURFACE, linewidths=2.5)
        x, y = pos[wid]
        ax.text(x, y, wid, ha="center", va="center", fontsize=9.5, color=SURFACE, weight="bold")
        tag = v if v != "REVIEW" else "REVIEW\n" + (g.nodes[wid]["reason"] or "")
        ax.text(x, y - 0.55, f"hop {hop}  {tag}", ha="center", va="top", fontsize=8.5, color=INK)

    ax.text(pos[via[0]][0] - 0.9, 2.75,
            f"One real taint path from unwind.rl: {agent}'s write {via[0]} reaches {via[-1]} "
            f"in {len(via) - 1} hops ({n_tainted} tainted writes in total)",
            ha="left", va="center", fontsize=15, color=INK)
    legend = [("bad agent", KIND["bad_agent"], "s"), ("agent", KIND["agent"], "s"),
              ("write: REVERT", VERDICT["REVERT"], "o"), ("write: REVIEW", VERDICT["REVIEW"], "o"),
              ("field", KIND["field"], "o"), ("record", KIND["record"], "D")]
    handles = [plt.Line2D([], [], marker=m, linestyle="", markersize=10, markerfacecolor=c,
                          markeredgecolor=c, label=lab) for lab, c, m in legend]
    handles.append(plt.Line2D([], [], color=DERIVED, linewidth=2.6, label="DERIVED_FROM (read the value of)"))
    leg = ax.legend(handles=handles, loc="upper center", ncol=7, frameon=False, fontsize=10,
                    bbox_to_anchor=(0.5, -0.01))
    for t in leg.get_texts():
        t.set_color(INK)
    ax.margins(x=0.05, y=0.08)
    fig.tight_layout()
    for ext in ("png", "svg"):
        fig.savefig(f"{out_base}.{ext}", facecolor=BG, metadata={"Date": None} if ext == "svg" else None)
    plt.close(fig)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--graph", default="unwind.rl")
    p.add_argument("--agent", default="pricer-v2")
    p.add_argument("--since", type=int, default=703)
    p.add_argument("--max-hops", type=int, default=8)
    p.add_argument("--incident", default="INC-pricer-v2")
    p.add_argument("--out", default="docs/taint-graph")
    a = p.parse_args(argv)
    conn = graph.connect(a.graph, read_only=True)
    via, n_tainted, top = deepest_path(conn, a.agent, a.since, a.max_hops)
    g, writes = build(conn, via, a.incident)
    draw(g, via, writes, layout(g, via), a.agent, n_tainted, a.out)
    print(f"path {' -> '.join(via)} ({top} hops, {len(writes)} writes) -> {a.out}.png/.svg")


if __name__ == "__main__":
    main()
