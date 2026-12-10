#!/usr/bin/env bash
# Run the real PSP build (EBOOT.PBP) of PSP Nav in PPSSPP, on an isolated
# emulated Memory Stick under emu/. See docs/EMULATOR.md.
#
#   scripts/run-emulator.sh [--gps sim|fixed|usb] [--fullscreen] [--no-build]
#                           [--no-sync] [--sound] [--keys app|ppsspp|keep]
#                           [--timeout SECS] [--setup-only]
#
# Isolation details: see scripts/ppsspp-common.sh.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=ppsspp-common.sh
source "$REPO/scripts/ppsspp-common.sh"
GAME_DIR="$MS/PSP/GAME/PSPNAV"

GPS="sim"
FULLSCREEN=0
BUILD=1
SYNC=1
SOUND=0
TIMEOUT=0
SETUP_ONLY=0
KEYS=""

usage() {
  sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'
  cat <<'EOF'

  --gps MODE     GPS backend written into the *emulated* data/config.ini
                 (sim = GPX walk replay [default], fixed = manual position,
                 usb = sceUsbGps; in PPSSPP that is a fixed point in London)
  --fullscreen   start PPSSPP fullscreen (not saved to its config)
  --no-build     skip `make`, use the existing EBOOT.PBP
  --no-sync      don't recopy EBOOT/data (keeps changes made inside the emulator)
  --sound        enable audio (muted by default)
  --keys K       keyboard layout: app = PSP Nav desktop keys (installed on
                 first run), ppsspp = PPSSPP defaults, keep = leave controls.ini
                 as is (default once it exists, so GUI remaps survive)
  --timeout N    kill PPSSPP after N seconds (smoke tests)
  --setup-only   prepare the sandbox and the emulated Memory Stick, don't launch
Env: PPSSPP_APP=/path/to/PPSSPP.app, EBOOT=/path/to/EBOOT.PBP, MAKE_ARGS="...",
     PN_PUBLIC=1 (copy data/ without the private overlay data/private/),
     PN_SHOW_UNLISTED=1 (agents' test sandboxes only: the emulated config.ini gets [debug]
     show_unlisted_campuses = 1, so campuses not yet listed load; docs/UNIVERSITIES.md)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --gps) GPS="${2:-}"; shift 2 ;;
    --gps=*) GPS="${1#*=}"; shift ;;
    --fullscreen) FULLSCREEN=1; shift ;;
    --no-build) BUILD=0; shift ;;
    --no-sync) SYNC=0; shift ;;
    --sound) SOUND=1; shift ;;
    --keys) KEYS="${2:-}"; shift 2 ;;
    --keys=*) KEYS="${1#*=}"; shift ;;
    --timeout) TIMEOUT="${2:-}"; shift 2 ;;
    --timeout=*) TIMEOUT="${1#*=}"; shift ;;
    --setup-only) SETUP_ONLY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

case "$GPS" in sim|fixed|usb) ;; *) echo "--gps must be sim, fixed or usb (got '$GPS')" >&2; exit 2 ;; esac
case "$KEYS" in ''|app|ppsspp|keep) ;; *) echo "--keys must be app, ppsspp or keep" >&2; exit 2 ;; esac
[[ "$TIMEOUT" =~ ^[0-9]+$ ]] || { echo "--timeout needs a number of seconds" >&2; exit 2; }

ppsspp_find
ppsspp_sandbox "$SOUND"
if [[ -z "$KEYS" ]]; then
  if [[ -f "$MS/PSP/SYSTEM/controls.ini" ]]; then KEYS=keep; else KEYS=app; fi
fi
ppsspp_keys "$KEYS"

# ---- 1. build ---------------------------------------------------------------
if [[ $BUILD -eq 1 ]]; then
  export PSPDEV="${PSPDEV:-$REPO/toolchain/pspdev}"
  export PATH="$PSPDEV/bin:$PATH"
  if [[ ! -f "$REPO/Makefile" ]]; then
    echo "No Makefile in $REPO yet; use --no-build with an existing EBOOT." >&2
    exit 1
  fi
  echo "==> make ${MAKE_ARGS:-} (PSPDEV=$PSPDEV)"
  # shellcheck disable=SC2086
  make -C "$REPO" ${MAKE_ARGS:-}
fi

# ---- 2. find the EBOOT ------------------------------------------------------
if [[ -z "${EBOOT:-}" ]]; then
  for c in "$REPO/EBOOT.PBP" "$REPO/build/psp/EBOOT.PBP" "$REPO/build/EBOOT.PBP"; do
    [[ -f "$c" ]] && { EBOOT="$c"; break; }
  done
fi
if [[ -z "${EBOOT:-}" && -d "$REPO/build" ]]; then
  EBOOT="$(find "$REPO/build" -name EBOOT.PBP -type f -print -quit 2>/dev/null || true)"
fi
if [[ -z "${EBOOT:-}" || ! -f "$EBOOT" ]]; then
  if [[ $SYNC -eq 0 && -f "$GAME_DIR/EBOOT.PBP" ]]; then
    EBOOT="$GAME_DIR/EBOOT.PBP"
  else
    echo "EBOOT.PBP not found (looked in ./, build/psp/, build/). Build it first or set EBOOT=..." >&2
    exit 1
  fi
fi

# ---- 3. assemble the emulated Memory Stick ----------------------------------
mkdir -p "$GAME_DIR"
if [[ $SYNC -eq 1 ]]; then
  echo "==> memstick: $GAME_DIR"
  cp -f "$EBOOT" "$GAME_DIR/EBOOT.PBP"
  if [[ -d "$REPO/data" ]]; then
    # data/private/ (the gitignored private overlay, docs/FORMATS.md) is copied along with the rest;
    # PN_PUBLIC=1 leaves it out (and removes it from the memstick) to test the public-only data.
    # data/user/ (favourites saved inside the emulator, gitignored) is excluded, so --delete keeps the
    # memstick's copy between runs and the desktop's own choices never overwrite it.
    excl=(--exclude '.DS_Store' --exclude '/user/')
    [[ "${PN_PUBLIC:-0}" == 1 ]] && excl+=(--exclude '/private/' --delete-excluded)
    rsync -a --delete "${excl[@]}" "${DATA_SRC:-$REPO/data}/" "$GAME_DIR/data/"
  else
    echo "warning: $REPO/data missing; the app will run without map data" >&2
    mkdir -p "$GAME_DIR/data"
  fi

  # Set [gps] backend in the emulated copy of config.ini only.
  CFG="$GAME_DIR/data/config.ini"
  [[ -f "$CFG" ]] || printf '[gps]\nbackend = %s\n' "$GPS" > "$CFG"
  awk -v be="$GPS" '
    function emit() { print "backend = " be; done = 1 }
    /^[[:space:]]*\[/ {
      if (ingps && !done) emit()
      ingps = ($0 ~ /^[[:space:]]*\[gps\][[:space:]]*$/); seen = seen || ingps
      print; next
    }
    ingps && /^[[:space:]]*backend[[:space:]]*=/ {
      c = ""; if (match($0, /[;#].*$/)) c = "        " substr($0, RSTART)
      print "backend = " be c; done = 1; next
    }
    { print }
    END { if (ingps && !done) emit(); if (!seen) { print "[gps]"; print "backend = " be } }
  ' "$CFG" > "$CFG.tmp" && mv "$CFG.tmp" "$CFG"
  # Agents' test runs only (ppsspp-autotest.sh sets it; play-stable.sh clears it): show the campuses not yet
  # listed in data/universities.json. The user's own launch never gets this key.
  if [[ "${PN_SHOW_UNLISTED:-0}" == 1 ]]; then printf '\n[debug]\nshow_unlisted_campuses = 1\n' >> "$CFG"; fi
  # Personal preview tier: the campuses listed in private/preview_campuses.txt (gitignored, one id per line,
  # # comments) play as if listed, in this personal install only (what play-stable.sh shows the user; an
  # autotest with PN_SHOW_UNLISTED=0 sees the same). PN_PUBLIC=1, a public clone's view, leaves it out.
  # PN_PREVIEW_FILE overrides the path (play-stable.sh points it at the main checkout from its worktree).
  PREVIEW_FILE="${PN_PREVIEW_FILE:-$REPO/private/preview_campuses.txt}"
  if [[ "${PN_PUBLIC:-0}" != 1 && -f "$PREVIEW_FILE" ]]; then
    PREVIEW_IDS="$(sed -e 's/#.*//' -e 's/[[:space:]]//g' "$PREVIEW_FILE" | grep -E '^[a-z0-9_-]+$' | paste -sd, - || true)"
    if [[ -n "$PREVIEW_IDS" ]]; then
      printf '\n[campuses]\npreview = %s\n' "$PREVIEW_IDS" >> "$CFG"
      echo "==> preview campuses (personal): $PREVIEW_IDS"
    fi
  fi
fi

# ---- 4. controls & launch ---------------------------------------------------
[[ $SETUP_ONLY -eq 1 ]] && { echo "Sandbox ready: $EMU"; exit 0; }
ppsspp_print_controls
echo "GPS backend: $GPS   sound: $([[ $SOUND -eq 1 ]] && echo on || echo muted)   log: $LOG"
echo
ppsspp_launch "$FULLSCREEN" "$TIMEOUT" "$GAME_DIR/EBOOT.PBP"
