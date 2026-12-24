#!/usr/bin/env python3
"""Resolve the configuration shared by an orchestrator and its Git worktrees."""
import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess

KIT = Path(__file__).resolve().parents[1]
CONFIG_NAME = ".rex-orchestrator.json"
DRIVERS = ("claude", "codex", "agy")
DEFAULT_PROVIDERS = {driver: driver for driver in DRIVERS}
STATE_CONFIG = "config.json"


def assignment(field):
    """(name, path) of a tab from the second field of its assign.txt line: "path", or "name=path"."""
    field = field.replace("\\", "/").rstrip("/")
    m = re.match(r"([A-Za-z0-9][A-Za-z0-9_-]*)=(.+)", field)
    return m.groups() if m else (field.rsplit("/", 1)[-1], field)


def git_path(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                            text=True, encoding="utf-8", check=False)
    return Path(result.stdout.strip()) if result.returncode == 0 else None


@dataclass
class Config:
    repo: Path
    path: Path
    common: Path | None
    data: dict

    def resolve(self, value):
        return (self.path.parent / Path(value).expanduser()).resolve()

    @property
    def state_dir(self):
        override = os.environ.get("ORCH_STATE")
        if override:
            return Path(override).expanduser().resolve()
        default = self.common / "rex-orchestrator" if self.common else self.repo / ".rex-state"
        return self.resolve(self.data.get("state_dir", default))

    @property
    def worker_session(self):
        return self.data.get("worker_session", "")

    @property
    def merge_rules(self):
        return self.resolve(self.data.get("merge_rules", self.state_dir / "RULES.md"))

    def _strings(self, key):
        value = self.data.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            raise ValueError(f"{key} must be an array of nonempty strings")
        return value

    @property
    def operator_names(self):
        """Names besides "user" that worker stops and STATE.md headings use for the operator."""
        return [name.casefold() for name in self._strings("operator_names")]

    def is_operator(self, name):
        return isinstance(name, str) and name.casefold() in ("user", *self.operator_names)

    def heading_matches(self, title, name):
        """Whether a STATE.md heading is the named section: "Queue (next up)" is "Queue", and
        "Needs <operator name>" is "Needs you"."""
        title, name = title.strip().casefold(), name.casefold()
        names = [name] if name != "needs you" else [name, *(f"needs {n}" for n in self.operator_names)]
        return any(title == n or title.startswith(n + " (") for n in names)

    @property
    def quota_ledgers(self):
        """Ledgers of other orchestrators that share this account's provider quota."""
        return [self.resolve(p) for p in self._strings("quota_ledgers")]

    @property
    def screen_process(self):
        """{"match": text, "exclude": [text, ...]}: a process that holds the screen while it runs."""
        value = self.data.get("screen_process") or {}
        if value and (not isinstance(value, dict) or not isinstance(value.get("match"), str) or not value["match"]
                      or not isinstance(value.get("exclude", []), list)):
            raise ValueError("screen_process needs a match string and an optional exclude array")
        return value

    def driver_args(self, key, driver):
        """Extra CLI arguments for a driver from worker_args or coordinator_args."""
        value = self.data.get(key, {})
        args = value.get(driver, []) if isinstance(value, dict) else None
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            raise ValueError(f"{key} must map drivers to arrays of arguments")
        return [str(Path(a).expanduser()) if a.startswith("~/") else a for a in args]

    @property
    def copy_guard_gb(self):
        """The most a worker's copy command may take, in GB ("" = no guard)."""
        value = self.data.get("copy_guard_gb", "")
        if value != "" and (isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0):
            raise ValueError("copy_guard_gb must be a number above 0")
        return value

    @property
    def integration_ref(self):
        return self.data.get("integration_ref", "refs/remotes/origin/main")

    @property
    def routing_policy(self):
        override = os.environ.get("ROUTE_POLICY")
        if override:
            return Path(override).expanduser().resolve()
        return self.resolve(self.data.get("routing_policy", KIT / "policy.json"))

    @property
    def providers(self):
        providers = self.data.get("providers", DEFAULT_PROVIDERS)
        if not isinstance(providers, dict) or not all(
            re.fullmatch(r"[a-z][a-z0-9_-]*", name) and name not in {"ev", "ts", "text", "none"}
            and not name.endswith(("_read", "_reset", "_5h", "_secondary"))
            and (name not in DRIVERS or name == driver)
            and driver in (*DRIVERS, "manual")
            for name, driver in providers.items()
        ):
            raise ValueError("providers must map lowercase aliases to claude, codex, agy, or manual")
        automated = [driver for driver in providers.values() if driver != "manual"]
        if len(automated) != len(set(automated)):
            raise ValueError("each CLI driver can have one provider alias")
        return providers

    @property
    def worktrees(self):
        paths = self.data.get("worktrees")
        if paths is None:
            result = subprocess.run(
                ["git", "-C", str(self.repo), "worktree", "list", "--porcelain", "-z"],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            paths = [field.removeprefix("worktree ") for field in result.stdout.split("\0")
                     if field.startswith("worktree ")]
        worktrees = [self.resolve(p) for p in paths]
        names = [p.name for p in worktrees]
        if len(set(names)) != len(names) or any(any(c.isspace() for c in str(p)) for p in worktrees):
            raise ValueError("worker paths must have unique basenames and contain no whitespace")
        return worktrees


def load(repo=None):
    caller = Path(repo or os.environ.get("ORCH_REPO", ".")).expanduser().resolve()
    common = git_path(caller, "rev-parse", "--path-format=absolute", "--git-common-dir")
    top = git_path(caller, "rev-parse", "--show-toplevel")
    root = top or caller
    if common and common.name == ".git":
        root = common.parent
    explicit = os.environ.get("ORCH_CONFIG")
    state = os.environ.get("ORCH_STATE")
    beside_state = Path(state).expanduser().resolve() / STATE_CONFIG if state else None
    if explicit:
        path = Path(explicit).expanduser().resolve()
    elif beside_state and beside_state.is_file():
        path = beside_state
    else:
        path = root / CONFIG_NAME
        if path.is_symlink():  # relative paths resolve beside the real file
            path = path.resolve()
    data = json.loads(path.read_text(encoding="utf-8")) if explicit or path.is_file() else {}
    if not isinstance(data, dict):
        raise ValueError("configuration must be a JSON object")
    if common is None and data.get("repo"):  # called from outside any checkout
        root = (path.parent / Path(data["repo"]).expanduser()).resolve()
        common = git_path(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Config(root, path, common, data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", help="checkout used for configuration discovery")
    parser.add_argument("key", choices=(
        "repo", "path", "state_dir", "worker_session", "merge_rules", "routing_policy", "worktrees", "providers", "driver",
        "worker_args", "coordinator_args", "dispatch_note", "claude_default_model", "trust_workers",
        "require_workflow", "copy_guard_gb", "block_login_reads",
    ))
    parser.add_argument("name", nargs="?", help="provider alias for driver, or CLI driver for worker_args and coordinator_args")
    args = parser.parse_args()
    try:
        settings = load(args.repo)
        if args.key == "driver":
            value = settings.providers.get(args.name)
            if value is None:
                raise ValueError(f"unknown provider: {args.name}")
        elif args.key in ("worker_args", "coordinator_args"):
            value = settings.driver_args(args.key, args.name)
        elif args.key in ("trust_workers", "require_workflow", "block_login_reads"):
            value = "1" if settings.data.get(args.key) is True else ""
        elif args.key in ("dispatch_note", "claude_default_model"):
            value = settings.data.get(args.key, "")
        else:
            value = getattr(settings, args.key)
        if isinstance(value, dict):
            value = json.dumps(value)
        # Forward slashes: the shell scripts split paths on "/" (C:/x works on Windows too).
        for item in value if isinstance(value, list) else [value]:
            print(item.as_posix() if isinstance(item, Path) else item)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"config: {exc}\n")


if __name__ == "__main__":
    import portable
    portable.utf8_stdio()
    main()
