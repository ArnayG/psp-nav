#!/usr/bin/env bash
# Run a PSP game you dumped from your own UMD in the same isolated, muted
# PPSSPP sandbox that run-emulator.sh uses (everything stays under emu/).
#
#   scripts/run-iso.sh [--fullscreen] [--sound] [--timeout SECS] [game.iso|.cso|.chd]
#
# With no file, lists the games in emu/isos/ and asks which one to start.
# Never downloads anything. See docs/EMULATOR.md ("Dumping your own UMDs").
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=ppsspp-common.sh
source "$REPO/scripts/ppsspp-common.sh"
ISOS="$EMU/isos"

FULLSCREEN=0
SOUND=0
TIMEOUT=0
FILE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --fullscreen) FULLSCREEN=1; shift ;;
    --sound) SOUND=1; shift ;;
    --timeout) TIMEOUT="${2:-}"; shift 2 ;;
    --timeout=*) TIMEOUT="${1#*=}"; shift ;;
    -h|--help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "unknown option: $1" >&2; exit 2 ;;
    *) [[ -z "$FILE" ]] || { echo "only one game file, please" >&2; exit 2; }; FILE="$1"; shift ;;
  esac
done
[[ "$TIMEOUT" =~ ^[0-9]+$ ]] || { echo "--timeout needs a number of seconds" >&2; exit 2; }

mkdir -p "$ISOS"
if [[ ! -f "$ISOS/README.txt" ]]; then
  cat > "$ISOS/README.txt" <<'EOF'
Put ISO/CSO dumps of UMDs that YOU own here, made with your own PSP
(see docs/EMULATOR.md, "Dumping your own UMDs on a PSP-3000 with ARK-4").
Then run:  scripts/run-iso.sh            (pick from a list)
      or:  scripts/run-iso.sh emu/isos/MyGame.iso

This folder is gitignored (emu/ is never committed). Don't share these files
and don't download games: only play dumps of discs you own.
EOF
fi

if [[ -z "$FILE" ]]; then
  games=()
  while IFS= read -r -d '' f; do games+=("$f"); done < <(
    find "$ISOS" -maxdepth 1 -type f \( -iname '*.iso' -o -iname '*.cso' -o -iname '*.chd' \) -print0 | sort -z)
  if [[ ${#games[@]} -eq 0 ]]; then
    echo "No games in $ISOS yet." >&2
    echo "Copy your own UMD dumps (.iso/.cso) there; see $ISOS/README.txt." >&2
    exit 1
  fi
  echo "Games in emu/isos/:"
  PS3="Pick a game (number): "
  select g in "${games[@]##*/}"; do
    [[ -n "${g:-}" ]] && { FILE="$ISOS/$g"; break; }
    echo "Enter a number from the list."
  done
  [[ -n "$FILE" ]] || exit 1
fi

[[ -f "$FILE" ]] || { echo "not found: $FILE" >&2; exit 1; }
FILE="$(cd "$(dirname "$FILE")" && pwd)/$(basename "$FILE")"

ppsspp_find
ppsspp_sandbox "$SOUND"
ppsspp_keys keep
ppsspp_print_controls
echo "Game: $FILE   sound: $([[ $SOUND -eq 1 ]] && echo on || echo muted)   log: $LOG"
echo "Saves go to emu/memstick/PSP/SAVEDATA/."
echo
ppsspp_launch "$FULLSCREEN" "$TIMEOUT" "$FILE"
