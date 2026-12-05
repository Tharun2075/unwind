#!/bin/sh
# make graph-answers: run the three path-pattern queries in unwind/queries/*.cypher on the committed
# store with the official relate CLI (read-only) and write the results to results/graph-answers.txt.
# Uses the relate binary that `make relate-check` picked or downloaded (pinned v1.5.0).
set -eu

STORE=${1:-unwind.rl}
OUT=${2:-results/graph-answers.txt}
IID=${IID:-INC-pricer-v2}
WHY=${WHY:-w00852}
export DO_NOT_TRACK=1

BIN=""
for c in "${RELATE_BIN:-}" "$(command -v relate 2>/dev/null || true)" ./.bin/relate; do
	[ -n "$c" ] && [ -x "$c" ] || continue
	case "$("$c" --version 2>/dev/null | head -n 1)" in "Relate v1.5.0"*) BIN=$c; break ;; esac
done
[ -n "$BIN" ] || { echo "graph-answers: no relate v1.5.0 found (run make relate-check first)" >&2; exit 2; }
[ -f "$STORE" ] || { echo "graph-answers: $STORE not found (run make demo)" >&2; exit 2; }

run() {
	name=$1; shift
	echo "== $name: relate -d $STORE --read-only --csv $* \"\$(cat unwind/queries/$name.cypher)\""
	sed -n 's|^// ||p' "unwind/queries/$name.cypher"
	"$BIN" -d "$STORE" --read-only --csv "$@" "$(cat "unwind/queries/$name.cypher")"
	echo
}

{
	echo "Graph answers from $STORE (relate v1.5.0, read-only), incident $IID"
	echo
	run review-queue --param "iid=$IID"
	run contamination --param "iid=$IID"
	run why-path --param "iid=$IID" --param "write=$WHY"
} >"$OUT"
echo "graph-answers: wrote $OUT ($(wc -l <"$OUT" | tr -d ' ') lines)"
