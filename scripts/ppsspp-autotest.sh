#!/usr/bin/env bash
# Run the real EBOOT in PPSSPP (isolated emu/ sandbox, software renderer, muted)
# with a scripted button sequence, and collect the dumped frames as PNGs.
#
#   scripts/ppsspp-autotest.sh OUTDIR SCRIPT [--gps sim|fixed|usb]
#
# SCRIPT lines (see docs/APP.md "autotest"), button names allowed in place of masks:
#   shot 120                 save frame 120
#   hold triangle 150 220    hold buttons from frame 150 to 220 (names joined with +)
#   stick 0 -1 150 300       analog stick at X Y (-1..1, +y = down) from frame 150 to 300 (passed through)
#   quit 600                 exit at frame 600
#   perf 30                  log profiler stats to log.txt every 30 frames (copied to OUTDIR/app-log.txt)
#   env PN_AMB_AUDIT=1       set an environment switch in the app before it starts (diagnostics)
# Env: PN_LATLON=LAT,LON sets the emulated config's [gps] fixed_lat/fixed_lon (spawn spot with --gps fixed);
#      PN_CONFIG_EXTRA="text" is appended to the emulated config.ini (e.g. $'[gfx]\nnear_dist = 60').
#      PN_AUTOTEST_SECS=N waits up to N s of wall time for the last shot (default 240; long soak runs).
#      PN_PUBLIC=1 copies data/ without the private overlay (data/private/), to test public-only mode.
#      PN_SHOW_UNLISTED=1 (the default here) loads the campuses not yet listed in data/universities.json, so
#      every campus can be tested; PN_SHOW_UNLISTED=0 runs the player's view (docs/UNIVERSITIES.md).
# Buttons: up down left right cross circle square triangle l r start select
set -euo pipefail
export PN_MUTE=1
export PN_SHOW_UNLISTED="${PN_SHOW_UNLISTED:-1}"   # agent tooling sees every campus (run-emulator.sh writes it)
REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$1"; SCRIPT="$2"; shift 2
GPS=fixed
[ "${1:-}" = "--gps" ] && GPS="$2"
EMU="${EMU_DIR:-$REPO/emu-test}"   # own sandbox so it never collides with the user's PPSSPP windows
G="$EMU/memstick/PSP/GAME/PSPNAV"

EMU_RE="$(printf '%s' "$EMU" | sed -E 's#/psp-nav(\.nosync)?/#/psp-nav(\\.nosync)?/#')"   # either folder spelling (psp-nav is a symlink to psp-nav.nosync)
if pgrep -f "[P]PSSPPSDL.*$EMU_RE/" >/dev/null; then
  echo "A PPSSPP is already using $EMU. Close it first." >&2; exit 1
fi
# Setup only: a PPSSPP killed mid-boot would leave Vulkan marked failed (see ppsspp-common.sh).
EMU_DIR="$EMU" "$REPO/scripts/run-emulator.sh" --no-build --gps "$GPS" --setup-only >/dev/null 2>&1 || true
if [ -n "${PN_LATLON:-}" ]; then
  sed -i '' -e "s/^fixed_lat *=.*/fixed_lat = ${PN_LATLON%,*}/" -e "s/^fixed_lon *=.*/fixed_lon = ${PN_LATLON#*,}/" "$G/data/config.ini"
fi
[ -n "${PN_CONFIG_EXTRA:-}" ] && printf '\n%s\n' "$PN_CONFIG_EXTRA" >> "$G/data/config.ini"
{ cat "$EMU/ppsspp-overrides.ini"; printf 'SoftwareRenderer = True\n'; } > "$EMU/test-overrides.ini"   # overrides end in [Graphics]

mask() {
  local m=0 b
  IFS='+' read -ra bs <<< "$1"
  for b in "${bs[@]}"; do
    case "$b" in
      up) m=$((m|1));; down) m=$((m|2));; left) m=$((m|4));; right) m=$((m|8));;
      cross) m=$((m|16));; circle) m=$((m|32));; square) m=$((m|64));; triangle) m=$((m|128));;
      l) m=$((m|256));; r) m=$((m|512));; start) m=$((m|1024));; select) m=$((m|2048));;
      *[!0-9]*) echo "unknown button $b" >&2; exit 2;; *) m=$((m|b));;
    esac
  done
  echo "$m"
}
rm -f "$G"/shot_*.bmp
: > "$G/autotest.txt"
while read -r cmd a b c d; do
  case "$cmd" in
    hold) echo "hold $(mask "$a") $b $c" >> "$G/autotest.txt" ;;
    stick) echo "stick $a $b $c $d" >> "$G/autotest.txt" ;;
    shot|quit|perf|env) echo "$cmd $a" >> "$G/autotest.txt" ;;
    ""|\#*) ;;
  esac
done < "$SCRIPT"
PID=""
trap 'rm -f "$G/autotest.txt"; [ -n "$PID" ] && kill "$PID" 2>/dev/null || true' EXIT

PPSSPP_BIN="$(ls -d /Applications/PPSSPP*.app | head -1)/Contents/MacOS/PPSSPPSDL"
: > "$G/log.txt"
# SDL_MAC_BACKGROUND_APP: the emulator runs as a background app and never takes focus from the user.
SDL_MAC_BACKGROUND_APP=1 HOME="$EMU/home" "$PPSSPP_BIN" --appendconfig="$EMU/test-overrides.ini" \
  --log="$EMU/ppsspp.log" "$G/EBOOT.PBP" >/dev/null 2>&1 &
PID=$!
# PPSSPP stays open after the game exits, so stop once the last requested shot is saved.
LAST="$(awk '$1=="shot"{print $2}' "$G/autotest.txt" | sort -n | tail -1)"
for _ in $(seq 1 "${PN_AUTOTEST_SECS:-240}"); do
  kill -0 "$PID" 2>/dev/null || break
  [ -n "$LAST" ] && grep -q "saved shot_${LAST}.bmp" "$G/log.txt" 2>/dev/null && { sleep 1; break; }
  sleep 1
done
kill "$PID" 2>/dev/null || true

mkdir -p "$OUT"
for f in "$G"/shot_*.bmp; do
  [ -e "$f" ] || continue
  n="$(basename "$f" .bmp)"
  sips -s format png "$f" --out "$OUT/$n.png" >/dev/null && rm -f "$f"
done
cp "$G/log.txt" "$OUT/app-log.txt" 2>/dev/null || true
ls "$OUT"
