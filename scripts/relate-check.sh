#!/bin/sh
# make relate-check: open the committed store with the official relate CLI (pinned v1.5.0)
# and count the VERDICT edges. Finds `relate` in $RELATE_BIN, then on PATH, then ./.bin;
# if none is v1.5.0 it downloads the official v1.5.0 release binary into ./.bin and checks
# its SHA-256 against the values pinned below (from the release's signed SHA256SUMS).
set -eu

VERSION=1.5.0
STORE=${1:-unwind.rl}
STATS=${2:-results/stats.json}
BASE="https://github.com/relatedb/relate/releases/download/v$VERSION"
export DO_NOT_TRACK=1   # no usage metrics from this check

sha_for() {
	case "$1" in
	relate-darwin-arm64) echo 1f005bd8d1b7167446d6c95e4269905a331fa16197df86cb1476344fa1f03e5b ;;
	relate-darwin-amd64) echo eb2df5b75b48c0983ac075242bdfa94f986bea63a621bf4ee9b24c65fc18e855 ;;
	relate-linux-amd64) echo fc4eec69a6bd1d6ece7a08fb058171d932aeee0ab4c53b6b8be194263a59dd1c ;;
	relate-linux-arm64) echo 37a104fa1a8e0b2fe5cb92c6e9e3a44631c44afe2edf94f1765888d53493e9d9 ;;
	*) return 1 ;;
	esac
}

version_of() { "$1" --version 2>/dev/null | head -n 1 | sed -n 's/^Relate v\([0-9.]*\).*/\1/p'; }

pick() {
	for c in "${RELATE_BIN:-}" "$(command -v relate 2>/dev/null || true)" ./.bin/relate; do
		[ -n "$c" ] && [ -x "$c" ] || continue
		v=$(version_of "$c")
		if [ "$v" = "$VERSION" ]; then
			echo "$c"
			return 0
		fi
		echo "relate-check: $c is v${v:-?}, not v$VERSION; skipping it" >&2
	done
	return 1
}

download() {
	case "$(uname -s)" in Darwin) os=darwin ;; Linux) os=linux ;; *) echo "relate-check: unsupported OS $(uname -s); on Windows use: irm https://relatedb.ai/install.ps1 | iex" >&2; exit 2 ;; esac
	case "$(uname -m)" in arm64 | aarch64) arch=arm64 ;; x86_64 | amd64) arch=amd64 ;; *) echo "relate-check: unsupported CPU $(uname -m)" >&2; exit 2 ;; esac
	asset="relate-$os-$arch"
	want=$(sha_for "$asset")
	mkdir -p .bin
	echo "relate-check: downloading official $asset v$VERSION into ./.bin" >&2
	curl --proto '=https' -sSfL "$BASE/$asset" -o .bin/relate.part
	if command -v sha256sum >/dev/null 2>&1; then got=$(sha256sum .bin/relate.part | cut -d' ' -f1); else got=$(shasum -a 256 .bin/relate.part | cut -d' ' -f1); fi
	if [ "$got" != "$want" ]; then
		rm -f .bin/relate.part
		echo "relate-check: SHA-256 mismatch for $asset (got $got); nothing installed" >&2
		exit 3
	fi
	chmod +x .bin/relate.part && mv .bin/relate.part .bin/relate
	echo "relate-check: SHA-256 verified" >&2
}

[ -f "$STORE" ] || { echo "relate-check: $STORE not found (run make demo)" >&2; exit 2; }
BIN=$(pick) || { download; BIN=./.bin/relate; }
echo "relate: $BIN ($("$BIN" --version | head -n 1))"

# The query a judge would type. --read-only: the committed file is never written.
QUERY="MATCH ()-[v:VERDICT]->() RETURN v.kind AS kind, count(*) AS n ORDER BY kind"
echo "relate -d $STORE --read-only \"$QUERY\""
out=$("$BIN" -d "$STORE" --read-only --csv --noheader "$QUERY" | tr -d '\r')
got=$(echo "$out" | awk -F, 'NF == 2 {printf "%s%s %s", sep, $1, $2; sep=" / "}')
echo "$got"

# The same counts from results/stats.json (written by `unwind demo`).
want=$(python3 -c 'import json, sys
v = json.load(open(sys.argv[1]))["verdicts"]
print(" / ".join(f"{k} {v[k]}" for k in sorted(v)))' "$STATS")
if [ "$got" = "$want" ]; then
	echo "OK: matches $STATS"
else
	echo "MISMATCH: $STATS says $want" >&2
	exit 1
fi
