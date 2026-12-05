# Unwind taint-tree GIF. Render from the repo root: vhs docs/demo.tape
# Colours: BRAND.lock dark palette (blast-radius). The tree animates hop by hop (120 ms per hop).
Output docs/demo.gif

Set Shell "bash"
Set FontFamily "Geist Mono"
Set FontSize 13
Set Width 1600
Set Height 1080
Set Padding 24
Set Framerate 10
Set TypingSpeed 35ms
Set Theme { "name": "blast-radius-dark", "background": "#13110E", "foreground": "#EDE8DF", "cursor": "#B5BE6A", "selection": "#23261A", "black": "#1C1915", "red": "#F08A80", "green": "#7CC98A", "yellow": "#E0B45A", "blue": "#4F6D8C", "magenta": "#DDA07A", "cyan": "#B5BE6A", "white": "#EDE8DF", "brightBlack": "#6B655A", "brightRed": "#F08A80", "brightGreen": "#7CC98A", "brightYellow": "#E0B45A", "brightBlue": "#4F6D8C", "brightMagenta": "#DDA07A", "brightCyan": "#B5BE6A", "brightWhite": "#EDE8DF" }

Hide
Type "export PS1='$ ' && alias unwind='.venv/bin/python -m unwind.cli' && cp unwind.rl /tmp/unwind-gif-keep.rl && clear"
Enter
Show

Type "unwind investigate pricer-v2 --model pricer-v2.1-rc --animate"
Sleep 400ms
Enter
Sleep 5s

Hide
Type "cp /tmp/unwind-gif-keep.rl unwind.rl && rm /tmp/unwind-gif-keep.rl"
Enter
Sleep 300ms
