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
    path = Path(explicit).expanduser().resolve() if explicit else root / CONFIG_NAME
    data = json.loads(path.read_text(encoding="utf-8")) if explicit or path.is_file() else {}
    if not isinstance(data, dict):
        raise ValueError("configuration must be a JSON object")
    return Config(root, path, common, data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", help="checkout used for configuration discovery")
    parser.add_argument("key", choices=(
        "repo", "path", "state_dir", "worker_session", "merge_rules", "routing_policy", "worktrees", "providers", "driver",
    ))
    parser.add_argument("name", nargs="?", help="provider alias for the driver query")
    args = parser.parse_args()
    try:
        settings = load(args.repo)
        if args.key == "driver":
            value = settings.providers.get(args.name)
            if value is None:
                raise ValueError(f"unknown provider: {args.name}")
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
