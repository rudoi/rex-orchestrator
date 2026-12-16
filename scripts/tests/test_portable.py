"""Platform helpers: command resolution, UTF-8/LF output, Windows paths and process search."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import portable  # noqa: E402

BASH = portable.bash()


def script(path, body):
    path.write_text(body, encoding="utf-8", newline="\n")
    path.chmod(0o755)
    return path


@pytest.mark.parametrize("shebang", ["#!/usr/bin/env python3", "#!/bin/bash"])
def test_command_runs_extensionless_shebang_scripts(tmp_path, shebang):
    body = 'import sys; print("ran", sys.argv[1])\n' if "python" in shebang else 'echo ran "$1"\n'
    tool = script(tmp_path / "tool", f"{shebang}\n{body}")
    result = subprocess.run(portable.command([str(tool), "x"]), capture_output=True, check=True)
    assert result.stdout.strip() == b"ran x"


def test_command_finds_extensionless_script_on_path(tmp_path, monkeypatch):
    script(tmp_path / "tasktool", "#!/bin/bash\necho found\n")
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    result = subprocess.run(portable.command(["tasktool"]), capture_output=True, check=True)
    assert result.stdout.strip() == b"found"


def test_windows_resolution_of_scripts_and_interpreters(tmp_path, monkeypatch):
    monkeypatch.setattr(portable, "WINDOWS", True)
    monkeypatch.setattr(portable, "bash", lambda: "GITBASH")
    py = script(tmp_path / "adapter", "#!/usr/bin/env python3\n")
    sh = script(tmp_path / "keitora", "#!/bin/bash\n")
    other = script(tmp_path / "tool", "#!/usr/bin/env -S node --flag\n")
    assert portable.command([py, "a"]) == [sys.executable, str(py), "a"]
    assert portable.command([sh, "a"]) == ["GITBASH", str(sh), "a"]
    assert portable.command([other])[1:] == ["--flag", str(other)]
    assert portable.command(["no-such-tool", "a"]) == ["no-such-tool", "a"]


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_bash_is_never_wsl():
    assert "system32" not in BASH.lower()
    assert subprocess.run([BASH, "-c", "uname -s"], capture_output=True, text=True).stdout.startswith(
        ("MINGW", "MSYS", "CYGWIN"))


def test_windows_process_search_matches_forward_slashes(monkeypatch):
    monkeypatch.setattr(portable, "WINDOWS", True)
    monkeypatch.setattr(portable, "_windows_processes", lambda: [
        (11, r'"C:\Program Files\Git\usr\bin\bash.exe" D:\kit\scripts\tabs.sh session:1 C:\s\assign.txt'),
        (os.getpid(), "python portable.py procs scripts/tabs.sh"),
        (12, "pwsh.exe -NoProfile"),
    ])
    rows = portable.processes("scripts/tabs.sh")
    assert len(rows) == 1 and rows[0].startswith("11 ")


def test_entry_points_write_utf8_with_lf(tmp_path):
    gate = 'CHANGE worker-a 7 📝✋ parser | stage=plan state=idle stop=gate needs=user "Approve?"'
    result = subprocess.run([sys.executable, str(SCRIPTS / "watch_filter.py"), str(tmp_path)],
                            input=(gate + "\n").encode("utf-8"), capture_output=True, timeout=30)
    assert result.stdout == (gate + "\n").encode("utf-8")


def test_config_prints_forward_slash_paths(tmp_path):
    result = subprocess.run([sys.executable, str(SCRIPTS / "config.py"), "state_dir"], capture_output=True,
                            env={**os.environ, "ORCH_STATE": str(tmp_path / "state")}, check=True)
    assert result.stdout == ((tmp_path / "state").resolve().as_posix() + "\n").encode("utf-8")


def test_shell_helpers_find_python_and_parse_dates():
    result = subprocess.run(
        [BASH, "-c", '. "$1/portable.sh" && "$ORCH_PYTHON" "$1/config.py" -h >/dev/null && echo 1 && iso_epoch 2000-01-01T00:00:00Z '
                     '&& jq -n \'"a","b"\'', "_", SCRIPTS.as_posix()],
        capture_output=True, check=True,
    )
    assert result.stdout == b'1\n946684800\n"a"\n"b"\n'


def test_focuser_help_runs_on_this_platform():
    result = subprocess.run([BASH, str(SCRIPTS / "focuser.sh"), "--help"], capture_output=True, text=True,
                            encoding="utf-8", check=True)
    assert result.stdout.startswith("Usage: focuser.sh")


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_windows_focuser_runs_through_powershell():
    result = subprocess.run([BASH, str(SCRIPTS / "focuser.sh"), "no-such-process-for-test", "1"],
                            capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr


# ------------------------------------------------------------- replace / read_text under Windows file locks

def test_replace_waits_for_a_reader_to_let_go(tmp_path):
    import threading
    dst, src = tmp_path / "wt.stop", tmp_path / "wt.stop.tmp"
    dst.write_text("old", encoding="utf-8")
    src.write_text("new", encoding="utf-8")
    held = open(dst, encoding="utf-8")  # on Windows this blocks os.replace until closed
    threading.Timer(0.15, held.close).start()
    portable.replace(src, dst)
    assert dst.read_text(encoding="utf-8") == "new" and not src.exists()


@pytest.mark.skipif(not portable.WINDOWS, reason="only Windows refuses to replace an open file")
def test_replace_gives_up_with_permission_error_and_leaves_src(tmp_path):
    dst, src = tmp_path / "wt.stop", tmp_path / "wt.stop.tmp"
    dst.write_text("old", encoding="utf-8")
    src.write_text("new", encoding="utf-8")
    with open(dst, encoding="utf-8"):
        with pytest.raises(PermissionError):
            portable.replace(src, dst, tries=3, delay=0.01)
    assert src.exists() and dst.read_text(encoding="utf-8") == "old"


def test_read_text_retries_sharing_violations(tmp_path, monkeypatch):
    f = tmp_path / "STOP.json"
    f.write_text("{}", encoding="utf-8")
    fails = iter([True, True])

    def flaky(*a, **kw):
        if next(fails, False):
            raise PermissionError(13, "sharing violation")
        return open(*a, **kw)
    monkeypatch.setattr(portable, "open", flaky, raising=False)
    assert portable.read_text(f, delay=0) == "{}"
    monkeypatch.setattr(portable, "open", lambda *a, **kw: (_ for _ in ()).throw(PermissionError(13, "x")),
                        raising=False)
    with pytest.raises(PermissionError):
        portable.read_text(f, tries=2, delay=0)


def test_read_json_waits_out_a_half_written_file(tmp_path):
    import threading
    f = tmp_path / "WORKFLOW_STATE.json"
    f.write_text('{"stage": "pl', encoding="utf-8")  # a writer mid-rewrite
    threading.Timer(0.1, lambda: f.write_text('{"stage": "plan"}', encoding="utf-8")).start()
    assert portable.read_json(f) == {"stage": "plan"}
    f.write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        portable.read_json(f, tries=2, delay=0)
    with pytest.raises(FileNotFoundError):
        portable.read_json(tmp_path / "gone.json", tries=2, delay=0)
