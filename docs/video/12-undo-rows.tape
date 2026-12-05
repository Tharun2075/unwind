# Unwind demo video v2, undo shot: the same three ticket rows before and after undo by compare-and-set. Render from the repo root: vhs docs/video/12-undo-rows.tape
# Real output only, large type (6-16 lines). Colours: BRAND.lock dark palette. Clips land in build/video/v2/clips/.
Output build/video/v2/clips/12-undo-rows.mp4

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
Hide
Type `W=$(mktemp -d) && R=$PWD && cd $W && PYTHONPATH=$R python -c "from unwind import sim; sim.generate('.', seed=7)" >/dev/null && PYTHONPATH=$R python -m unwind.cli investigate pricer-v2 --model pricer-v2.1-rc >/dev/null && alias unwind="PYTHONPATH=$R python -m unwind.cli" && alias rows="sqlite3 -column -header tickets.db 'select id, price_quote, status from tickets where id in (272, 95, 2) order by id desc'" && clear`
Enter
Sleep 4s
Show
Type "rows"
Enter
Sleep 2s
Type "unwind undo INC-pricer-v2 | tail -1"
Enter
Sleep 2s
Type "rows"
Enter
Sleep 16s
Hide
Type "cd $R && rm -rf $W"
Enter
Sleep 300ms

Hide
Type "cp /tmp/unwind-video-$$.rl unwind.rl && rm /tmp/unwind-video-$$.rl"
Enter
Sleep 300ms
