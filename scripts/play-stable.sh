#!/usr/bin/env bash
# Build and launch the latest COMMITTED version of PSP Nav in PPSSPP, ignoring agents' uncommitted edits.
# It uses a throwaway worktree at ~/Desktop/psp-nav-stable.nosync, your real data/ (homes included) and your emu/ sandbox.
#   scripts/play-stable.sh            # with sound; Stanford plus your preview campuses (private/preview_campuses.txt)
#   scripts/play-stable.sh --public   # without the private overlay or the preview list (what a public clone sees)
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
WT="$HOME/Desktop/psp-nav-stable.nosync"
EXTRA=()
unset PN_SHOW_UNLISTED   # the user's launch: only listed campuses (an agent shell's override never leaks in)
[ "${1:-}" = "--public" ] && export PN_PUBLIC=1 && shift
EXTRA=("$@")

if pgrep -f "[P]PSSPPSDL.*${REPO%.nosync}(\.nosync)?/emu/" >/dev/null; then
  echo "A PPSSPP window is already using emu/ (maybe GTA or an older PSP Nav). Quit it first, then rerun." >&2
  exit 1
fi

cd "$REPO"
git worktree prune
if git -C "$WT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  git -C "$WT" checkout -q --detach "$(git rev-parse HEAD)"          # reuse it: jump to the newest commit
  git -C "$WT" reset -q --hard
else
  if [ -d "$WT" ]; then                                               # leftover folder (e.g. only .DS_Store)
    if [ -n "$(find "$WT" -mindepth 1 ! -name .DS_Store -print -quit)" ]; then
      echo "$WT exists and isn't a git worktree; move it away first." >&2; exit 1
    fi
    find "$WT" -name .DS_Store -delete; rmdir "$WT"
  fi
  git worktree add -q --detach "$WT" HEAD
fi
echo "==> PSP Nav at $(git -C "$WT" log --oneline -1)"
# your preview campuses (private/preview_campuses.txt, gitignored) live in this checkout, not the worktree
PSPDEV="$REPO/toolchain/pspdev" DATA_SRC="$REPO/data" EMU_DIR="$REPO/emu" PN_PREVIEW_FILE="$REPO/private/preview_campuses.txt" \
  "$WT/scripts/run-emulator.sh" --sound ${EXTRA[@]+"${EXTRA[@]}"}
