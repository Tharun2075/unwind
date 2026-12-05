"""Draw the architecture figure as docs/architecture.png and .svg.

Agents -> recorder -> SQLite app DB + Relate store unwind.rl; the engine (taint Cypher, verdicts,
compare-and-set undo) works on the store and repairs the app DB; the CLI, Neo4j Browser and MCP
all open the same unwind.rl. Run from the repo root:  python tools/render_arch.py
Needs the docs extra (pip install -e ".[docs]": matplotlib). Colours: docs/brand/BRAND.lock only.
"""
import argparse
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

sys.path.insert(0, os.path.dirname(__file__))
from render_graph import BG, CHART, INK, LINE, MUTED, SURFACE, pick_font  # noqa: E402

# (x, y, w, h, title, subtitle, accent) in axis units; the canvas is 16 x 7.
BOXES = {
    "agents": (0.3, 2.6, 2.6, 1.8, "AI agents", "pricer, triage, summarizer,\nsla-watch, ...", CHART[0]),
    "recorder": (4.0, 2.6, 2.8, 1.8, "Recorder", "every read and write,\nlinked within a task", CHART[1]),
    "sqlite": (8.0, 5.0, 3.0, 1.6, "App DB (SQLite)", "the shared table,\ne.g. tickets or orders", CHART[4]),
    "store": (8.0, 0.3, 3.0, 1.6, "Relate store", "unwind.rl: Agent, Write,\nField, Record, DERIVED_FROM", CHART[2]),
    "engine": (8.0, 2.65, 3.0, 1.6, "Engine", "taint Cypher, verdicts,\ncompare-and-set undo", CHART[3]),
    "cli": (12.6, 4.7, 3.1, 1.2, "unwind / relate CLI", "investigate, undo, review", MUTED),
    "browser": (12.6, 2.9, 3.1, 1.2, "Neo4j Browser", "relate serve (Bolt)", MUTED),
    "mcp": (12.6, 1.1, 3.1, 1.2, "MCP", "an AI agent asks the store", MUTED),
}

# (from, to, label, from side, to side)
ARROWS = [
    ("agents", "recorder", "read / write", "r", "l"),
    ("recorder", "sqlite", "writes the row", "r", "l"),
    ("recorder", "store", "records provenance", "r", "l"),
    ("store", "engine", "reads DERIVED_FROM,\nwrites TAINTED + VERDICT", "t", "b"),
    ("engine", "sqlite", "old value back, if unchanged", "t", "b"),
    ("store", "cli", "", "r", "l"),
    ("store", "browser", "", "r", "l"),
    ("store", "mcp", "", "r", "l"),
]


def anchor(name, side):
    x, y, w, h = BOXES[name][:4]
    return {"l": (x, y + h / 2), "r": (x + w, y + h / 2), "t": (x + w / 2, y + h), "b": (x + w / 2, y)}[side]


def draw(out_base):
    plt.rcParams.update({"font.family": pick_font(), "svg.hashsalt": "unwind", "svg.fonttype": "path"})
    fig, ax = plt.subplots(figsize=(16, 7), dpi=150)
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(BG)
    ax.set_xlim(0, 16)
    ax.set_ylim(0, 7)
    ax.axis("off")
    for x, y, w, h, title, sub, accent in BOXES.values():
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.12",
                                    facecolor=SURFACE, edgecolor=accent, linewidth=2.2))
        ax.add_patch(FancyBboxPatch((x, y + h - 0.12), w, 0.12, boxstyle="square,pad=0",
                                    facecolor=accent, edgecolor=accent, linewidth=0))
        ax.text(x + w / 2, y + h - 0.45, title, ha="center", va="center", fontsize=14, color=INK,
                fontweight="bold")
        ax.text(x + w / 2, y + (h - 0.6) / 2, sub, ha="center", va="center", fontsize=10.5, color=MUTED,
                linespacing=1.4)
    for a, b, label, sa, sb in ARROWS:
        p, q = anchor(a, sa), anchor(b, sb)
        ax.add_patch(FancyArrowPatch(p, q, arrowstyle="<|-|>" if (a, b) == ("store", "engine") else "-|>", mutation_scale=16, color=LINE, linewidth=1.6,
                                     shrinkA=4, shrinkB=4, connectionstyle="arc3,rad=0"))
        if label:
            mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
            side = sa in "lr"
            ax.text(mx if side else mx + 0.12, my + 0.22 if side else my, label, ha="center" if side else "left",
                    va="center", fontsize=9.5, color=INK, bbox=dict(facecolor=BG, edgecolor="none", pad=1.5))
    ax.text(14.15, 6.35, "one file, three readers", ha="center", va="center", fontsize=11, color=MUTED,
            style="italic")
    fig.tight_layout(pad=0.4)
    fig.savefig(out_base + ".png", facecolor=BG, metadata={"Software": None})
    fig.savefig(out_base + ".svg", facecolor=BG, metadata={"Date": None})
    return out_base


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="docs/architecture", help="output path without extension")
    a = ap.parse_args()
    print("wrote", draw(a.out) + ".png/.svg")


if __name__ == "__main__":
    main()
