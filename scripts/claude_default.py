#!/usr/bin/env python3
"""Set the default model in Claude Code's user settings: claude_default.py MODEL

/model in any session rewrites that default. dispatch.sh runs this after switching a worker when the
config sets claude_default_model. It only changes a "model" the settings already have.
"""
import os
from pathlib import Path
import re
import sys


def main(argv):
    if len(argv) != 1 or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    if not re.fullmatch(r"[A-Za-z0-9._\[\]-]+", argv[0]):
        print("claude_default.py: not a model name", file=sys.stderr)
        return 2
    folder = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    path = folder / "settings.json"
    if not path.is_file():
        return 0
    path = path.resolve()
    text = path.read_text(encoding="utf-8")
    # Edit the one line, so the rest of the file keeps its formatting.
    changed = re.sub(r'(?m)^(  "model"\s*:\s*")[^"]*(")', lambda m: m[1] + argv[0] + m[2], text, count=1)
    if changed != text:
        tmp = path.with_name(path.name + ".orch-tmp")
        tmp.write_text(changed, encoding="utf-8", newline="")
        os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    return 0


if __name__ == "__main__":
    import portable
    portable.utf8_stdio()
    sys.exit(main(sys.argv[1:]))
