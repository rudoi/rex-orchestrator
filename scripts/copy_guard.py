#!/usr/bin/env python3
"""Stand in for cp, mv, rsync, ditto, tar and zip in a worker's PATH: refuse a copy that would take the
home folder, a folder with logins, or far more data than expected. Otherwise run the real program.

  copy_guard.py PROGRAM [ARGUMENTS...]      (scripts/guard/<program> calls it)

It looks at the folders the arguments lead to when the command runs, so an empty variable, a "cd" that
went home, "..", or a symbolic link does not hide them. It refuses:
  - an empty path;
  - the home folder, a folder above it, and login folders (LOGINS below) or anything in or around them;
  - more than COPY_GUARD_MAX_GB (default 2) in total. A move on one disk and an APFS clone (cp -c) are free.
The orchestrator can allow a larger copy: COPY_GUARD_MAX_GB=5 cp -R ...
This catches accidents. /bin/cp, a login shell or a Python script gets past it.
Exit code 3 = refused, nothing was copied.
"""
from fnmatch import fnmatch
import os
import shutil
import subprocess
import sys

LOGINS = (".ssh", ".aws", ".azure", ".claude", ".claude.json", ".codex", ".config", ".docker", ".gemini", ".gnupg", ".kube",
          ".netrc", ".npmrc", ".tripo", "Library/Keychains")

# Options that take the next argument, so it is not mistaken for a file.
VALUES = {
    "cp": {"-S", "--suffix", "-t", "--target-directory"},
    "mv": {"-S", "--suffix", "-t", "--target-directory"},
    "ditto": {"--bom", "--outBom", "--arch", "--zlibCompressionLevel", "--password"},
    "zip": {"-b", "-n", "-t", "-tt", "-P", "-O", "-s", "--temp-path", "--suffixes", "--password", "--output-file", "--out", "--split-size"},
    "rsync": {"-e", "-f", "-B", "-T", "-M", *("--" + n for n in (
        "address backup-dir block-size bwlimit chmod chown compare-dest contimeout copy-dest debug exclude exclude-from "
        "files-from filter groupmap iconv include include-from info link-dest log-file log-file-format max-alloc "
        "max-delete max-size min-size modify-window out-format partial-dir password-file port protocol "
        "remote-option rsh rsync-path skip-compress sockopts suffix temp-dir timeout usermap").split())},
    "tar": {*("-" + c for c in "fbCTXIsKN"), *("--" + n for n in (
        "file directory files-from exclude exclude-from include block-size blocking-factor format options newer newer-than "
        "newer-mtime newer-mtime-than older older-than strip-components passphrase uid gid uname gname owner group mode "
        "mtime transform use-compress-program").split())},
}


class Refused(Exception):
    pass


def identity(path):
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return st.st_dev, st.st_ino


def chain(path):
    """The real path and every folder above it."""
    path = os.path.realpath(path)
    out = [path]
    while os.path.dirname(path) != path:
        path = os.path.dirname(path)
        out.append(path)
    return out


class Guard:
    def __init__(self, limit, home=None):
        self.limit, self.total, self.seen = limit, 0, set()
        home = home or os.path.expanduser("~")
        self.home = {identity(p): p for p in chain(home)}
        self.logins, self.around = {}, {}
        # Files beside a login file, such as .claude.json.backup, hold the same logins.
        try:
            backups = [n for n in os.listdir(home) if n.startswith(".claude.json.")]
        except OSError:
            backups = []
        for name in (*LOGINS, *backups):
            path = os.path.join(home, name)
            if os.path.exists(path):
                self.logins[identity(path)] = path
                self.around.update({identity(p): path for p in chain(path)[1:]})

    def place(self, path, shown):
        """Refuse a path that is, holds or lies in a protected folder."""
        folders = chain(path)
        ids = [identity(p) for p in folders]
        if ids[0] is None:
            return   # does not exist: the real program says so
        if ids[0] in self.home:
            what = "the home folder" if ids[0] == next(iter(self.home)) else "a folder that holds the home folder"
            raise Refused(f"{shown!r} is {folders[0]}, {what}. An empty variable or a failed cd often ends up there.")
        for i in ids:
            if i in self.logins:
                raise Refused(f"{shown!r} is in {self.logins[i]}, which holds logins.")
        if ids[0] in self.around:
            raise Refused(f"{shown!r} contains {self.around[ids[0]]}, which holds logins.")

    def add(self, size):
        self.total += size
        if self.total > self.limit:
            raise Refused(f"this would copy more than {self.limit / 1e9:g} GB. If that is what you want, ask the orchestrator. Once it "
                          "agrees, put COPY_GUARD_MAX_GB=<GB> in front of the command.")

    def measure(self, path, exclude=(), follow=False):
        try:
            if not os.path.isdir(path):
                self.add(os.stat(path).st_size)
                return
        except OSError:
            return
        stack = [(path, "")]
        while stack:
            folder, inside = stack.pop()
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            for e in entries:
                rel = f"{inside}{e.name}"
                if any(fnmatch(e.name, x) or fnmatch(rel, x) for x in exclude):
                    continue
                try:
                    if e.is_symlink():
                        if not follow:
                            continue
                        self.place(e.path, e.path)
                        i = identity(e.path)
                        if i in self.seen:
                            continue
                        self.seen.add(i)
                    if e.is_dir():
                        stack.append((e.path, rel + "/"))
                    else:
                        self.add(e.stat().st_size)
                except OSError:
                    continue


def parse(program, args):
    """(options as [(name, value)], operands as [(path, tar -C folder in effect)])."""
    takes, options, operands, folder, i = VALUES[program], [], [], "", 0
    args = list(args)
    if program == "tar" and args and not args[0].startswith("-"):   # tar czf out.tgz dir
        letters, rest = args[0], args[1:]
        args = []
        for c in letters:
            args.append("-" + c)
            if "-" + c in takes and rest:
                args.append(rest.pop(0))
        args += rest
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            operands += [(o, folder) for o in args[i:]]
            break
        if program == "zip" and a in ("-x", "-i", "--exclude", "--include"):   # a list, up to "@" or the next option
            while i < len(args) and args[i] != "@" and not args[i].startswith("-"):
                options.append((a, args[i]))
                i += 1
            i += i < len(args) and args[i] == "@"
            continue
        if not a.startswith("-") or a == "-":
            operands.append((a, folder))
            continue
        found = []
        if a.startswith("--") or program in ("ditto", "zip"):
            name, eq, value = a.partition("=")
            if not eq and name in takes and i < len(args):
                value, i = args[i], i + 1
            found = [(name, value)]
        else:   # -Rp, -Cdir
            for n, c in enumerate(a[1:], 1):
                if "-" + c in takes:
                    value = a[n + 1:]
                    if not value and i < len(args):
                        value, i = args[i], i + 1
                    found.append(("-" + c, value))
                    break
                found.append(("-" + c, ""))
        for name, value in found:
            if program == "tar" and name in ("-C", "--directory"):
                folder = os.path.join(folder, value)
        options += found
    return options, operands, folder


def remote(path):
    """host:path or rsync://... (a drive letter on Windows is local)."""
    head, colon, _ = path.partition(":")
    return bool(colon) and "/" not in head and not (os.name == "nt" and len(head) == 1)


def names_from(source, nul):
    """(names, the bytes if they came from stdin)."""
    if source == "-":
        data = taken = sys.stdin.buffer.read()
    else:
        with open(source, "rb") as f:
            data, taken = f.read(), None
    names = data.split(b"\0") if nul else data.splitlines()
    return [os.fsdecode(n) for n in names if n], taken


def sources(program, args):
    """(paths that would be read, destination, exclude patterns, follow links, bytes read from stdin)."""
    options, operands, folder = parse(program, args)
    names = {n for n, _ in options}
    exclude = [v.strip("/") for n, v in options if n in ("--exclude", "-x")]
    taken = dest = None
    follow = False
    if program in ("cp", "mv"):
        dest = next((v for n, v in options if n in ("-t", "--target-directory")), None)
        if dest is None and operands:
            dest = operands.pop()[0]
        follow = bool(names & {"-L", "--dereference"})
    elif program == "ditto":
        if operands:
            dest = operands.pop()[0]
    elif program == "zip":
        if names & {"-d", "--delete", "-T", "--test"}:
            operands = []
        operands = operands[1:]
        if names & {"-@", "--names-stdin"}:
            found, taken = names_from("-", False)
            operands += [(n, "") for n in found]
        follow = not names & {"-y", "--symlinks"}
    elif program == "tar":
        if not names & {"-c", "-r", "-u", "--create", "--append", "--update"}:
            return [], None, [], False, None
        for n, v in options:
            if n in ("-T", "--files-from"):
                found, data = names_from(v, "--null" in names)
                taken = data if data is not None else taken
                operands += [(name, folder) for name in found]
        operands = [(o[1:] if o.startswith("@") else o, d) for o, d in operands]
        follow = bool(names & {"-h", "-L", "--dereference"})
    else:   # rsync
        if len(operands) > 1:
            dest = operands.pop()[0]
        operands = [o for o in operands if not remote(o[0])]
        listed = next((v for n, v in options if n == "--files-from"), None)
        if listed is not None and not remote(listed):
            found, taken = names_from(listed, bool(names & {"-0", "--from0"}))
            operands = [(name.lstrip("/"), o) for o, _ in operands for name in found]
        follow = bool(names & {"-L", "--copy-links"})
    return operands, dest, exclude, follow, taken


def free(program, args, path, dest):
    """A move on one disk and an APFS clone copy no data."""
    if program == "mv" or (program == "cp" and sys.platform == "darwin" and ("-c", "") in parse("cp", args)[0]):
        to = dest if os.path.exists(dest or "") else os.path.dirname(os.path.abspath(dest or "."))
        try:
            return os.lstat(path).st_dev == os.stat(to).st_dev
        except OSError:
            return False
    return False


def check(program, args, limit, home=None):
    """Raise Refused, or return the bytes that were read from stdin."""
    found, dest, exclude, follow, taken = sources(program, args)
    if dest == "" or any(p == "" for p, _ in found):
        raise Refused("one of the paths is empty. Look at the variable it came from.")
    guard = Guard(limit, home)
    paths = []
    for shown, folder in found:
        path = os.path.join(folder, shown)
        # mv takes the link itself, not what it points to.
        if not (program == "mv" and os.path.islink(path.rstrip("/"))):
            guard.place(path, shown)
            paths.append(path)
    for path in paths:
        if not free(program, args, path, dest):
            guard.measure(path, exclude, follow)
    return taken


def unguarded():
    """The PATH without the guard's own folder."""
    here = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard"))
    return os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if p and os.path.realpath(p) != here)


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in VALUES:
        print(__doc__)
        return 0 if sys.argv[1:] in (["-h"], ["--help"]) else 2
    program, args = sys.argv[1], sys.argv[2:]
    path = shutil.which(program, path=unguarded())
    if not path:
        print(f"{program}: command not found", file=sys.stderr)
        return 127
    try:
        limit = float(os.environ.get("COPY_GUARD_MAX_GB") or 2) * 1e9
        taken = check(program, args, limit)
    except Refused as why:
        print(f"copy guard: refused {program}, nothing was copied: {why}", file=sys.stderr)
        return 3
    except (OSError, ValueError) as why:   # an unreadable --files-from list, a limit that is no number
        print(f"copy guard: refused {program}, nothing was copied: cannot check it ({why})", file=sys.stderr)
        return 3
    if program == "rsync":   # macOS's rsync starts "rsync --server . TARGET" through the PATH: this copy is checked already
        os.environ["PATH"] = unguarded()
    if taken is None and os.name != "nt":
        os.execv(path, [program, *args])
    return subprocess.run([path, *args], input=taken).returncode


if __name__ == "__main__":
    sys.exit(main())
