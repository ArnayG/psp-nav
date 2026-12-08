#!/usr/bin/env bash
# Run one scoped Codex task in its own git worktree + branch, using the user's ChatGPT login.
#
#   scripts/codex-task.sh TASK_NAME PROMPT_FILE
#
# Worktree: ~/Desktop/psp-nav-codex.nosync/<TASK_NAME> on branch codex/<TASK_NAME> (from main).
# Codex runs non-interactively, sandboxed to that worktree, medium reasoning effort,
# default (non-"fast") service tier. Config and login live in toolchain/codex-home.
# Output: the worktree's commits + toolchain/codex-logs/<TASK_NAME>.{log,last.md}
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
NAME="$1"; PROMPT_FILE="$2"
export CODEX_HOME="$REPO/toolchain/codex-home"
CODEX="$REPO/toolchain/codex/node_modules/.bin/codex"
WT_ROOT="$(dirname "$REPO")/psp-nav-codex.nosync"
WT="$WT_ROOT/$NAME"
LOGS="$REPO/toolchain/codex-logs"
mkdir -p "$WT_ROOT" "$LOGS"
if [ ! -d "$WT" ]; then
  git -C "$REPO" worktree add -q -b "codex/$NAME" "$WT" main
fi
# Shared read-only assets the task may need (toolchain, venv, caches, generated data) via symlinks.
for p in toolchain tools/.venv tools/cache; do
  [ -e "$WT/$p" ] || { mkdir -p "$(dirname "$WT/$p")"; ln -s "$REPO/$p" "$WT/$p"; }
done
RULES="Rules: work only inside $WT. Do not touch any other directory, the user's home folder, or
PPSSPP (never launch, kill or pkill it). Do not install anything. Commit your work on the current
branch with focused commits ending in a blank line plus 'Co-Authored-By: Codex <noreply@openai.com>'.
Do not push. Do not edit docs/FORMATS.md binary layouts. Run the relevant tests before finishing and
report what you verified."
MODEL_ARGS=()
[ -n "${CODEX_MODEL:-}" ] && MODEL_ARGS=(-m "$CODEX_MODEL")
{ cat "$PROMPT_FILE"; printf '\n\n%s\n' "$RULES"; } | \
  "$CODEX" exec ${MODEL_ARGS[@]+"${MODEL_ARGS[@]}"} -C "$WT" -s workspace-write --add-dir "$REPO/.git" \
    -c model_reasoning_effort=medium -o "$LOGS/$NAME.last.md" - \
    > "$LOGS/$NAME.log" 2>&1
echo "done: $NAME  (branch codex/$NAME, log $LOGS/$NAME.log)"
git -C "$WT" log --oneline main..HEAD
