# Unwind scoreboard still. Render from the repo root: vhs docs/scoreboard.tape
# Colours: BRAND.lock dark palette (same theme as docs/demo.tape). Shows the end of a real `make demo` run.
# vhs does not overwrite an existing screenshot: rm docs/scoreboard.png first.
Output "/tmp/unwind-scoreboard-tape.gif"

Set Shell "bash"
Set FontFamily "Geist Mono"
Set FontSize 14
Set Width 1240
Set Height 620
Set Padding 24
Set Theme { "name": "unwind-dark", "background": "#13110E", "foreground": "#EDE8DF", "cursor": "#B5BE6A", "selection": "#23261A", "black": "#1C1915", "red": "#F08A80", "green": "#7CC98A", "yellow": "#E0B45A", "blue": "#4F6D8C", "magenta": "#DDA07A", "cyan": "#B5BE6A", "white": "#EDE8DF", "brightBlack": "#6B655A", "brightRed": "#F08A80", "brightGreen": "#7CC98A", "brightYellow": "#E0B45A", "brightBlue": "#4F6D8C", "brightMagenta": "#DDA07A", "brightCyan": "#B5BE6A", "brightWhite": "#EDE8DF" }

Hide
Type "export PS1='$ ' && clear"
Enter
Show
Type "make demo | tail -28 | cut -c1-110"
Enter
Sleep 6s
Screenshot docs/scoreboard.png
