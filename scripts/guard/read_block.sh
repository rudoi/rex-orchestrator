#!/bin/sh
# Run one of Claude Code's shell commands without read access to login folders (macOS).
# launch.sh sets this as CLAUDE_CODE_SHELL_PREFIX when the config has "block_login_reads": true.
exec /usr/bin/sandbox-exec -D HOME="$(cd && pwd -P)" -f "${0%/*}/read_block.sb" /bin/zsh -c "$1"
