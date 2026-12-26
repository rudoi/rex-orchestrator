"""copy_guard.py and the login-folder block, with a made-up home folder. Nothing here names the real one."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import copy_guard  # noqa: E402
import portable  # noqa: E402

GB = 10 ** 9


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "Users" / "me"
    for name in (".ssh", ".config", "work/src", "work/out"):
        (h / name).mkdir(parents=True)
    (h / ".ssh" / "key").write_text("secret", encoding="utf-8")
    (h / ".claude.json").write_text("{}", encoding="utf-8")
    (h / ".claude.json.backup").write_text("{}", encoding="utf-8")
    (h / "work" / "src" / "a.txt").write_text("hello", encoding="utf-8")
    monkeypatch.chdir(h / "work")
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.delenv("COPY_GUARD_MAX_GB", raising=False)
    return h


def refused(home, *command, limit=2 * GB):
    try:
        copy_guard.check(command[0], command[1:], limit, str(home))
    except copy_guard.Refused as why:
        return str(why)
    return None


@pytest.mark.parametrize("command", [
    "cp -R {h}/. out/", "cp -R {h} out", "cp -R ../ out", "cp -R ../.. out", "cp -R src/../../. out", "cp -R / out",
    "cp -R -t out {h}", "mv {h} out", "ditto {h} out", "rsync -a {h}/ out/", "rsync -a --exclude x {h}/ host:backup",
    "tar czf out/x.tgz {h}", "tar -cf out/x.tar -C {h} .", "tar -c -C .. -C .. -f x.tar me", "tar --create --file=x.tar --directory={h} .",
    "zip -r out/x.zip {h}", "zip -qr out/x.zip src {h}",
])
def test_the_home_folder_is_refused_in_every_spelling(home, command):
    assert "home folder" in refused(home, *command.format(h=home).split())


@pytest.mark.parametrize("command", [
    "cp {h}/.ssh/key out", "cp -R {h}/.ssh out", "cp {h}/.claude.json out", "cp {h}/.claude.json.backup out",
    "rsync -a {h}/.config/ out", "tar cf x.tar -C {h}/.ssh key", "zip x.zip ../.ssh/key", "mv {h}/.ssh out", "cp src/a.txt {h}/.ssh/key out",
])
def test_login_folders_are_refused(home, command):
    assert "holds logins" in refused(home, *command.format(h=home).split())


@pytest.mark.parametrize("command", [
    "cp src/a.txt out", "cp -R src/. out/", "cp -Rp src out/new", "mv src/a.txt src/b.txt", "mv -n src out", "ditto src out/new",
    "rsync -a src/ out/", "rsync -a -e ssh host:{h}/ out/", "tar -x -C out -f x.tar", "tar xf x.tar -C {h}", "tar tf x.tar",
    "tar czf out/x.tgz -C src .", "zip -r out/x.zip src -x {h}", "cp missing out", "cp --help", "cp", "tar -cf - src",
    "rsync -a --exclude {h} src/ out/", "tar -cf x.tar --exclude {h} src",
])
def test_ordinary_commands_pass(home, command):
    assert refused(home, *command.format(h=home).split()) is None


def test_empty_paths_and_links(home):
    assert "empty" in refused(home, "cp", "-R", "", "out")
    assert "empty" in refused(home, "cp", "src/a.txt", "")
    assert "home folder" in refused(home, "cp", "-R", "/.", "out")
    try:
        (home / "work" / "link").symlink_to(home, target_is_directory=True)
        (home / "work" / "src" / "deep").symlink_to(home / ".ssh", target_is_directory=True)
    except OSError:
        pytest.skip("no symbolic links here")
    assert "home folder" in refused(home, "cp", "-R", "link/", "out")
    assert "holds logins" in refused(home, "cp", "-RL", "src", "out")   # follows the links inside
    assert refused(home, "cp", "-R", "src", "out") is None
    assert refused(home, "mv", "link", "out") is None   # moves the link, not the folder


def test_file_lists(home):
    (home / "work" / "list").write_text("src/a.txt\n", encoding="utf-8")
    (home / "work" / "bad").write_text("src/a.txt\n.ssh/key\n", encoding="utf-8")
    assert refused(home, "rsync", "-a", "--files-from=list", ".", "out") is None
    assert "holds logins" in refused(home, "rsync", "-a", "--files-from", "bad", str(home), "out")
    assert "holds logins" in refused(home, "tar", "-cf", "x.tar", "-C", str(home), "-T", "bad")


def test_size_limit(home):
    src = home / "work" / "src"
    (src / "target").mkdir()
    (src / "target" / "big").write_bytes(b"x" * 5000)
    (src / "b.txt").write_bytes(b"x" * 600)
    assert "more than" in refused(home, "cp", "-R", "src", "out", limit=1000)
    assert "more than" in refused(home, "cp", "src/b.txt", "src/b.txt", "src/a.txt", "out", limit=1000)
    assert refused(home, "rsync", "-a", "--exclude", "target", "src/", "out/", limit=1000) is None
    assert refused(home, "tar", "-cf", "x.tar", "--exclude=src/target", "src", limit=10000) is None
    assert refused(home, "mv", "src", "out/new", limit=1000) is None
    assert (refused(home, "cp", "-Rc", "src", "out", limit=1000) is None) == (sys.platform == "darwin")


@pytest.mark.skipif(os.name == "nt", reason="runs the POSIX programs")
def test_through_the_path(home):
    env = {**os.environ, "PATH": f"{SCRIPTS / 'guard'}{os.pathsep}{os.environ['PATH']}", "ORCH_PYTHON": sys.executable}

    def sh(command, **more):
        return subprocess.run([portable.bash(), "-c", command], capture_output=True, text=True, env={**env, **more}, timeout=30)
    # The accident this is for: a search finds nothing, so cd goes home.
    p = sh('B=$(ls nothing-here 2>/dev/null | head -1); B=$(cd $B; pwd); cp -R $B/. out/x/')
    assert p.returncode == 3 and "nothing was copied" in p.stderr and not list((home / "work" / "out").iterdir())
    p = sh("cp src/a.txt out/ && cat out/a.txt && tar cf - src | tar tf - && printf 'src/a.txt' | tar cf - -T - | tar tf -")
    assert p.returncode == 0 and p.stdout.splitlines()[0].startswith("hello") and p.stdout.count("src/a.txt") == 2, p.stderr
    assert sh("cp src/a.txt out/b", COPY_GUARD_MAX_GB="0.000000001").returncode == 3
    assert sh("cp missing out").returncode not in (0, 3)
    if shutil.which("rsync"):   # macOS's rsync starts a second one, whose "." is not a source
        (home / "work" / "big").write_bytes(b"x" * 5000)
        p = sh("rsync -a src/ out/r/ && cat out/r/a.txt", COPY_GUARD_MAX_GB="0.000001")
        assert p.returncode == 0 and p.stdout == "hello", p.stderr
        for command in ("rsync -a ./ out/all/", "rsync --server -a . out/all/ < /dev/null"):
            assert sh(command, COPY_GUARD_MAX_GB="0.000001").returncode == 3, command


@pytest.mark.skipif(not shutil.which("sandbox-exec"), reason="macOS only")
def test_read_block(home):
    (home / ".config" / "gh").mkdir()
    (home / ".config" / "gh" / "hosts").write_text("fine", encoding="utf-8")

    def sh(command):
        return subprocess.run([str(SCRIPTS / "guard" / "read_block.sh"), command], capture_output=True, text=True, timeout=30)
    for command in ("cat ~/.ssh/key", "/bin/cp -R ~/.ssh out/", "ls ~", f"'{sys.executable}' -c \"open('{home}/.ssh/key').read()\""):
        p = sh(command)
        assert p.returncode != 0 and "secret" not in p.stdout, command
    p = sh("cat ~/.config/gh/hosts src/a.txt && echo new > out/new && ls out")
    assert p.returncode == 0 and p.stdout == "finehellonew\n", p.stderr


@pytest.mark.skipif(os.name == "nt", reason="runs POSIX shells")
@pytest.mark.parametrize("shell", ["bash", "zsh", "fish"])
@pytest.mark.parametrize("driver", ["claude", "codex", "agy"])
def test_launch_puts_the_guard_first(home, shell, driver):
    """The command launch.sh types, run by each shell with a program that shows what it was given."""
    if not shutil.which(shell):
        pytest.skip(f"no {shell}")
    bin_, state = home / "my bin", home / "state"
    bin_.mkdir()
    state.mkdir()
    (bin_ / driver).write_text('#!/bin/sh\necho "cp=$(command -v cp) gb=$COPY_GUARD_MAX_GB prefix=$CLAUDE_CODE_SHELL_PREFIX"\nfor a; do echo "arg=$a"; done\n', encoding="utf-8")
    (bin_ / driver).chmod(0o755)
    (state / "config.json").write_text(json.dumps({"copy_guard_gb": 2, "block_login_reads": True}), encoding="utf-8")
    env = {**{k: v for k, v in os.environ.items() if k != "ORCH_CONFIG"}, "ORCH_STATE": str(state), "LAUNCH_FG": shell}
    p = subprocess.run([portable.bash(), str(SCRIPTS / "launch.sh"), "s", "b", driver, "m", "high", "--dry-run"],
                       capture_output=True, text=True, env=env, timeout=30)
    assert p.returncode == 0, p.stderr
    typed = p.stdout.split("launch in b: ", 1)[1].strip()
    out = subprocess.run([shell, *(["--no-config"] if shell == "fish" else []), "-c", typed], capture_output=True, text=True,
                         env={**env, "PATH": f"{bin_}:{os.environ['PATH']}"}, timeout=30)
    assert out.returncode == 0, out.stderr
    guard = str(SCRIPTS / "guard")
    if driver == "codex":
        assert f"arg=shell_environment_policy.set={{COPY_GUARD_MAX_GB='2',PATH='{guard}:{bin_}:" in out.stdout
    else:
        assert f"cp={guard}/cp gb=2" in out.stdout
    blocks = driver == "claude" and shutil.which("sandbox-exec")
    assert (f"prefix={guard}/read_block.sh" in out.stdout) == bool(blocks)
    assert ("Claude on macOS only" in p.stderr) != bool(blocks)


def test_guard_is_off_without_config(home):
    state = home / "state"
    state.mkdir()
    (state / "config.json").write_text("{}", encoding="utf-8")
    env = {**{k: v for k, v in os.environ.items() if k != "ORCH_CONFIG"}, "ORCH_STATE": str(state), "LAUNCH_FG": "bash"}
    p = subprocess.run([portable.bash(), str(SCRIPTS / "launch.sh"), "s", "b", "claude", "m", "high", "--dry-run"],
                       capture_output=True, text=True, encoding="utf-8", env=env, timeout=30)
    assert p.returncode == 0 and p.stdout.strip().endswith("launch in b: claude --model m --effort high"), p.stderr
