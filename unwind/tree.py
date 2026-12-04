"""ASCII taint tree, hop by hop. ``--animate`` draws one hop every 120 ms."""
import sys
import time

from .theme import paint, safe, use_colour

HOP_DELAY = 0.120   # seconds per hop; the product's signature effect, keep at 120 ms


def _label(r, colour):
    tgt = safe(r["record"] if r["field"] == "*" else f'{r["record"]}.{r["field"]}')
    if r["kind"] == "DELETE":
        change = "deleted"
    else:
        change = safe(f'{r["old"]!r} -> {r["new"]!r}')
    verdict = r.get("verdict") or "?"
    vrole = {"REVERT": "revert", "REVIEW": "review"}.get(verdict, "muted")
    vtxt = safe(verdict if verdict != "REVIEW" else f'REVIEW: {r.get("reason")}')
    role = "bad" if r["hops"] == 0 else "hop"
    return (f'{paint(safe(r["write"]), role, colour)} {paint(safe(r["agent"]), "agent", colour)} '
            f'{r["kind"]} {tgt} {change}  [{paint(vtxt, vrole, colour)}]')


def build(rows):
    """Children by parent from the shortest path ``via`` (via[-2] is the parent)."""
    kids, roots = {}, []
    for r in rows:
        if r["hops"] == 0:
            roots.append(r)
        else:
            kids.setdefault(r["via"][-2], []).append(r)
    size = {}

    def count(wid):
        if wid not in size:
            size[wid] = 1 + sum(count(k["write"]) for k in kids.get(wid, []))
        return size[wid]

    for r in rows:
        count(r["write"])
    order = lambda lst: sorted(lst, key=lambda r: (-size[r["write"]], r["seq"]))  # noqa: E731
    return order(roots), {k: order(v) for k, v in kids.items()}, size


def render(agent, rows, depth=None, width=(6, 3), colour=False):
    """Lines of the tree up to ``depth`` hops. ``width`` = (roots shown, children shown per node)."""
    roots, kids, size = build(rows)
    by_hop = {}
    for r in rows:
        by_hop[r["hops"]] = by_hop.get(r["hops"], 0) + 1
    max_hop = max(by_hop) if by_hop else 0
    depth = max_hop if depth is None else depth
    hops_txt = ", ".join(f"hop {h}: {by_hop[h]}" for h in sorted(by_hop) if h <= depth)
    lines = [paint(f"{agent}  ({sum(n for h, n in by_hop.items() if h <= depth)} tainted writes; {hops_txt})",
                   "title", colour)]

    def walk(nodes, prefix, limit, level):
        shown = nodes[:limit]
        rest = nodes[limit:]
        for i, r in enumerate(shown):
            last = i == len(shown) - 1 and not rest
            lines.append(prefix + ("`-- " if last else "|-- ") + _label(r, colour))
            if level < depth and kids.get(r["write"]):
                walk(kids[r["write"]], prefix + ("    " if last else "|   "), width[1], level + 1)
        if rest:
            hidden = sum(size[r["write"]] for r in rest)
            lines.append(prefix + "`-- " + paint(f"... +{len(rest)} more ({hidden} writes with their subtrees)",
                                                 "muted", colour))

    walk(roots, "", width[0], 0)
    return lines


def show(agent, rows, animate=False, stream=None, width=(6, 3)):
    stream = stream or sys.stdout
    colour = use_colour(stream)
    max_hop = max((r["hops"] for r in rows), default=0)
    if not (animate and hasattr(stream, "isatty") and stream.isatty()):
        lines = render(agent, rows, colour=colour, width=width)
        stream.write("\n".join(lines) + "\n")
        return lines
    prev = 0
    lines = []
    for d in range(max_hop + 1):
        lines = render(agent, rows, depth=d, colour=colour, width=width)
        if prev:
            stream.write(f"\033[{prev}F\033[J")   # move up and clear what we drew
        stream.write("\n".join(lines) + "\n")
        stream.flush()
        prev = len(lines)
        time.sleep(HOP_DELAY)
    return lines
