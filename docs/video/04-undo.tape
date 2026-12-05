# Unwind demo video, shot D: undo by compare-and-set, review queue. Render from the repo root: vhs docs/video/04-undo.tape
# Real output only. Colours: BRAND.lock dark palette (blast-radius). Clips land in build/video/clips/.
Output build/video/clips/04-undo.mp4

Set Shell "bash"
Set FontFamily "Geist Mono"
Set FontSize 18
Set Width 1920
Set Height 1080
Set Padding 40
Set Framerate 30
Set TypingSpeed 25ms
Set Theme { "name": "blast-radius-dark", "background": "#13110E", "foreground": "#EDE8DF", "cursor": "#B5BE6A", "selection": "#23261A", "black": "#1C1915", "red": "#F08A80", "green": "#7CC98A", "yellow": "#E0B45A", "blue": "#4F6D8C", "magenta": "#DDA07A", "cyan": "#B5BE6A", "white": "#EDE8DF", "brightBlack": "#6B655A", "brightRed": "#F08A80", "brightGreen": "#7CC98A", "brightYellow": "#E0B45A", "brightBlue": "#4F6D8C", "brightMagenta": "#DDA07A", "brightCyan": "#B5BE6A", "brightWhite": "#EDE8DF" }

Hide
Type `export PS1='$ ' PATH="$PWD/.venv/bin:$PWD/.bin:$PATH" && alias unwind='python -m unwind.cli' && cp unwind.rl /tmp/unwind-video-$$.rl && clear`
Enter
Show

Hide
Type `W=$(mktemp -d) && R=$PWD && cd $W && PYTHONPATH=$R python -c "from unwind import sim; sim.generate('.', seed=7)" >/dev/null && PYTHONPATH=$R python -m unwind.cli investigate pricer-v2 --model pricer-v2.1-rc >/dev/null && alias unwind="PYTHONPATH=$R python -m unwind.cli" && clear`
Enter
Sleep 4s
Show
Type "unwind undo INC-pricer-v2 --show 5"
Sleep 300ms
Enter
Sleep 6s
Type "clear && unwind review INC-pricer-v2"
Sleep 300ms
Enter
Sleep 7s

Hide
Type "cd $R && rm -rf $W"
Enter
Sleep 300ms

Hide
Type "cp /tmp/unwind-video-$$.rl unwind.rl && rm /tmp/unwind-video-$$.rl"
Enter
Sleep 300ms
