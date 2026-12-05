# Unwind demo video v2, hero shot: the one multi-hop Cypher taint query, typed on 4 lines, and its answer. Render from the repo root: vhs docs/video/10-taint-hero.tape
# Real output only, large type (6-16 lines). Colours: BRAND.lock dark palette. Clips land in build/video/v2/clips/.
Output build/video/v2/clips/10-taint-hero.mp4

Set Shell "bash"
Set FontFamily "Geist Mono"
Set FontSize 30
Set Width 1920
Set Height 840
Set Padding 48
Set Framerate 30
Set TypingSpeed 12ms
Set Theme { "name": "unwind-dark", "background": "#13110E", "foreground": "#EDE8DF", "cursor": "#B5BE6A", "selection": "#23261A", "black": "#1C1915", "red": "#F08A80", "green": "#7CC98A", "yellow": "#E0B45A", "blue": "#4F6D8C", "magenta": "#DDA07A", "cyan": "#B5BE6A", "white": "#EDE8DF", "brightBlack": "#6B655A", "brightRed": "#F08A80", "brightGreen": "#7CC98A", "brightYellow": "#E0B45A", "brightBlue": "#4F6D8C", "brightMagenta": "#DDA07A", "brightCyan": "#B5BE6A", "brightWhite": "#EDE8DF" }

Hide
Type `export PS1='$ ' PATH="$PWD/.venv/bin:$PWD/.bin:$PATH" && cp unwind.rl /tmp/unwind-video-$$.rl && clear`
Enter
Show
Type "relate -d unwind.rl --read-only --mode table --param agent=pricer-v2 --param since=703 '"
Enter
Type "MATCH (:Agent {name: $agent})-[:WROTE]->(bad:Write)"
Enter
Type "      <-[:DERIVED_FROM*0..8]-(w:Write)"
Enter
Type "WHERE bad.seq >= $since"
Enter
Type "RETURN count(DISTINCT w) AS tainted'"
Enter
Sleep 8s

Hide
Type "cp /tmp/unwind-video-$$.rl unwind.rl && rm /tmp/unwind-video-$$.rl"
Enter
Sleep 300ms
