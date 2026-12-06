#!/usr/bin/env bash
# One-shot status of the project and all background work (Claude agents + Codex tasks).
#   scripts/status.sh          # summary
#   scripts/status.sh -f NAME  # follow a Codex task's live log
REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"
LOGS="$REPO/toolchain/codex-logs"
if [ "${1:-}" = "-f" ]; then exec tail -f "$LOGS/$2.log"; fi
b() { printf '\n\033[1m== %s ==\033[0m\n' "$1"; }

b "Recent commits on main"
git log --oneline -12 main
b "Uncommitted changes (main working tree)"
git status --short | head -30 || true

b "Codex tasks"
for wt in $(git worktree list --porcelain | awk '/^worktree/{print $2}' | grep psp-nav-codex); do
  name="$(basename "$wt")"
  ahead="$(git -C "$wt" rev-list --count main..HEAD 2>/dev/null || echo ?)"
  dirty="$(git -C "$wt" status --short 2>/dev/null | grep -v -E ' (toolchain|tools/\.venv|tools/cache)$' | wc -l | tr -d ' ')"
  if pgrep -f "codex.* -C $wt" >/dev/null; then state="RUNNING"; else state="stopped"; fi
  merged=""; git merge-base --is-ancestor "codex/$name" main 2>/dev/null && [ "$ahead" != 0 ] && merged=" (merged)"
  printf '%-16s %-8s commits ahead: %-3s uncommitted files: %-3s%s\n' "$name" "$state" "$ahead" "$dirty" "$merged"
  if [ -f "$LOGS/$name.last.md" ] && [ "$state" = stopped ]; then
    echo "  final message: $(head -c 300 "$LOGS/$name.last.md" | tr '\n' ' ')..."
  elif [ -f "$LOGS/$name.log" ]; then
    echo "  last log line: $(tail -1 "$LOGS/$name.log" | cut -c1-160)"
  fi
  if grep -q -i -E "usage limit|rate limit|quota|429" "$LOGS/$name.log" 2>/dev/null; then
    echo "  !! log mentions a usage/rate limit: rerun scripts/codex-task.sh $name toolchain/codex-prompts/$name.md"
  fi
done

b "Running processes"
pgrep -fl PPSSPPSDL | sed 's/--appendconfig.*\/emu/ (sandbox emu/' | cut -c1-110 || true
n=$(pgrep -f "toolchain/codex/.*codex.* exec" | wc -l | tr -d ' '); echo "project Codex exec processes: $n"
pgrep -fl "build_zone|build_tiles|fetch_osm|fetch_dem" | cut -c1-110 || true

b "Task table (.orchestrator/STATE.md)"
sed -n '/^## Tasks/,/^## Hard rules/p' .orchestrator/STATE.md | sed '$d'
echo
echo "To resume after a usage limit: tell Claude \"resume psp-nav\" (see .orchestrator/STATE.md)."
