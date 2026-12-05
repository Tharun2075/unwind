# Unwind demo video, shot C: one Cypher query finds the blast radius. Render from the repo root: vhs docs/video/03-taint-query.tape
# Real output only. Colours: BRAND.lock dark palette (blast-radius). Clips land in build/video/clips/.
Output build/video/clips/03-taint-query.mp4

Set Shell "bash"
Set FontFamily "Geist Mono"
Set FontSize 16
Set Width 1920
Set Height 840  # bottom 240 px of the 1080 frame stays empty for the burned-in captions
Set Padding 40
Set Framerate 30
Set TypingSpeed 8ms
Set Theme { "name": "blast-radius-dark", "background": "#13110E", "foreground": "#EDE8DF", "cursor": "#B5BE6A", "selection": "#23261A", "black": "#1C1915", "red": "#F08A80", "green": "#7CC98A", "yellow": "#E0B45A", "blue": "#4F6D8C", "magenta": "#DDA07A", "cyan": "#B5BE6A", "white": "#EDE8DF", "brightBlack": "#6B655A", "brightRed": "#F08A80", "brightGreen": "#7CC98A", "brightYellow": "#E0B45A", "brightBlue": "#4F6D8C", "brightMagenta": "#DDA07A", "brightCyan": "#B5BE6A", "brightWhite": "#EDE8DF" }

Hide
Type `export PS1='$ ' PATH="$PWD/.venv/bin:$PWD/.bin:$PATH" && alias unwind='python -m unwind.cli' && cp unwind.rl /tmp/unwind-video-$$.rl && clear`
Enter
Show

Type `relate -d unwind.rl --read-only --mode table --param agent=pricer-v2 --param since=703 'MATCH (:Agent {name: $agent})-[:WROTE]->(bad:Write)<-[:DERIVED_FROM*0..8]-(w:Write) WHERE bad.seq >= $since RETURN count(DISTINCT w) AS tainted'`
Sleep 300ms
Enter
Sleep 4s
Type "clear && unwind investigate pricer-v2 --model pricer-v2.1-rc --animate"
Sleep 300ms
Enter
Sleep 12s

Hide
Type "cp /tmp/unwind-video-$$.rl unwind.rl && rm /tmp/unwind-video-$$.rl"
Enter
Sleep 300ms
