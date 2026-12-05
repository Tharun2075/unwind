# Unwind demo video v2, graph-answer shot: the review queue ranked by downstream writes (one Cypher path
# pattern on the committed store, read-only), then the "Graph answers" block that `make demo` prints.
# Render from the repo root: vhs docs/video/07-graph-answers.tape. Real output only.
# Colours: BRAND.lock dark palette. Clips land in build/video/v2/clips/.
Output build/video/v2/clips/07-graph-answers.mp4

Set Shell "bash"
Set FontFamily "Geist Mono"
Set FontSize 22
Set Width 1920
Set Height 840  # bottom 240 px of the 1080 frame stays empty for the burned-in captions
Set Padding 40
Set Framerate 30
Set TypingSpeed 15ms
Set Theme { "name": "unwind-dark", "background": "#13110E", "foreground": "#EDE8DF", "cursor": "#B5BE6A", "selection": "#23261A", "black": "#1C1915", "red": "#F08A80", "green": "#7CC98A", "yellow": "#E0B45A", "blue": "#4F6D8C", "magenta": "#DDA07A", "cyan": "#B5BE6A", "white": "#EDE8DF", "brightBlack": "#6B655A", "brightRed": "#F08A80", "brightGreen": "#7CC98A", "brightYellow": "#E0B45A", "brightBlue": "#4F6D8C", "brightMagenta": "#DDA07A", "brightCyan": "#B5BE6A", "brightWhite": "#EDE8DF" }

Hide
Type `export PS1='$ ' PATH="$PWD/.venv/bin:$PWD/.bin:$PATH" && cp unwind.rl /tmp/unwind-video-$$.rl && clear`
Enter
Show

Type "cat unwind/queries/review-queue.cypher"
Enter
Sleep 1s
Type `relate -d unwind.rl --read-only --mode table --param iid=INC-pricer-v2 "$(cat unwind/queries/review-queue.cypher)"`
Enter
Sleep 8s
Type "clear && make demo | sed -n '/^Graph answers/,/^Store/p'"
Enter
Sleep 9s

Hide
Type "cp /tmp/unwind-video-$$.rl unwind.rl && rm /tmp/unwind-video-$$.rl"
Enter
Sleep 300ms
