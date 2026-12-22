"""Stands in for an agent in test_panes.py: stand_in_agent.py PROMPT

Draws an input box like Claude Code's, reports an idle status to Rex, and appends each submitted
line to the file in $SENT. $FIRST_SCREEN replaces the box, to show a startup prompt.
"""
import os
import sys
import termios
import tty

tty.setcbreak(0)
mode = termios.tcgetattr(0)
mode[0] &= ~termios.ICRNL  # keep Return as \r
termios.tcsetattr(0, termios.TCSANOW, mode)
rule, text = "─" * 40, ""
sys.stdout.write("\x1b]7501;state=idle\x1b\\")
while True:
    hint = "" if text else "\x1b[2mTry something\x1b[0m"
    box = f"{rule}\r\n{sys.argv[1]}\xa0{text}{hint}\r\n{rule}\r\n"
    sys.stdout.write("\x1b[H\x1b[2J" + (os.environ.get("FIRST_SCREEN") or box))
    sys.stdout.flush()
    data = os.read(0, 4096).decode()
    if not data:
        break
    for ch in data:
        if ch == "\r":
            with open(os.environ["SENT"], "a", encoding="utf-8") as f:
                f.write(text + "\n")
            text = ""
        elif ch == "\x15":  # ctrl+u
            text = ""
        else:
            text += ch
