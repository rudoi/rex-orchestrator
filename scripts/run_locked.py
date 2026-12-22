#!/usr/bin/env python3
"""Hold a lock file while a command runs: run_locked.py LOCKFILE NAME COMMAND...

heavy_cargo.sh uses this. On macOS and Linux the lock works together with the flock program.
The system frees it when this process ends, however it ends.
"""
from datetime import datetime
import os
import subprocess
import sys
import time

import portable


def try_lock(f):
    try:
        if portable.WINDOWS:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def main(argv):
    if len(argv) < 3 or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv[:1] in (["-h"], ["--help"]) else 2
    path, name, command = argv[0], argv[1], argv[2:]
    holder = path + ".holder"
    with open(path, "a+b") as f:
        if not try_lock(f):
            try:
                with open(holder, encoding="utf-8") as h:
                    who = h.read().strip()
            except OSError:
                who = ""
            print(f"heavy_cargo: waiting for the {name} build slot; held by: {who or 'unknown'}", file=sys.stderr, flush=True)
            while not try_lock(f):
                time.sleep(1)
        with open(holder, "w", encoding="utf-8", newline="") as h:
            h.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} pid={os.getpid()} wt={os.path.basename(os.getcwd())} cmd={' '.join(command)}\n")
        # Git Bash commands (sh, scripts) need its bash on Windows.
        run = [portable.bash(), "-c", '"$@"', "_", *command] if portable.WINDOWS else command
        try:
            code = subprocess.run(run, check=False).returncode
        except OSError as e:
            print(f"heavy_cargo: {e}", file=sys.stderr)
            code = 127
        except KeyboardInterrupt:
            code = 130
        open(holder, "w").close()
        return code if code >= 0 else 128 - code


if __name__ == "__main__":
    portable.utf8_stdio()
    sys.exit(main(sys.argv[1:]))
