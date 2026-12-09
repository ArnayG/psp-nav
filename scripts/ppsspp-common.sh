# shellcheck shell=bash
# Shared, sourced by run-emulator.sh and run-iso.sh. Sets up a PPSSPP sandbox
# that lives entirely under <repo>/emu/ and launches PPSSPP in it.
#
# How the isolation works: the macOS SDL build of PPSSPP (1.20.x) keeps its
# memstick *and* its config (PSP/SYSTEM/ppsspp.ini, controls.ini) in
# $HOME/.config/ppsspp, unless a folder was chosen in its GUI (stored in the
# macOS defaults key org.ppsspp.ppsspp UserPreferredMemoryStickDirectoryPath).
# It reads $HOME from the environment. We run it with HOME=emu/home, and
# emu/home/.config/ppsspp is a symlink to emu/memstick. Nothing is written to
# ~/.config/ppsspp or ~/Library/Application Support.

REPO="${REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
EMU="${EMU_DIR:-$REPO/emu}"   # EMU_DIR=... runs a separate sandbox (e.g. a second PPSSPP)
MS="$EMU/memstick"
FAKE_HOME="$EMU/home"
OVERRIDES="$EMU/ppsspp-overrides.ini"
LOG="$EMU/ppsspp.log"

ppsspp_find() {
  if [[ -z "${PPSSPP_APP:-}" ]]; then
    local c
    for c in /Applications/PPSSPPSDL.app /Applications/PPSSPP.app; do
      [[ -d "$c" ]] && { PPSSPP_APP="$c"; break; }
    done
  fi
  if [[ -z "${PPSSPP_APP:-}" || ! -x "$PPSSPP_APP/Contents/MacOS/PPSSPPSDL" ]]; then
    echo "PPSSPP not found. Install it with: brew install --cask ppsspp" >&2
    echo "(or set PPSSPP_APP=/path/to/PPSSPPSDL.app)" >&2
    exit 1
  fi
  PPSSPP_BIN="$PPSSPP_APP/Contents/MacOS/PPSSPPSDL"
}

# ppsspp_sandbox SOUND(0|1)
ppsspp_sandbox() {
  local sound="$1"
  # A GUI-chosen memstick folder would override HOME and break isolation.
  local prev
  if prev="$(defaults read org.ppsspp.ppsspp UserPreferredMemoryStickDirectoryPath 2>/dev/null)"; then
    echo "error: PPSSPP has a custom memstick folder set in its macOS defaults:" >&2
    echo "         $prev" >&2
    echo "       It would override the emu/ sandbox. Remove it with:" >&2
    echo "         defaults delete org.ppsspp.ppsspp UserPreferredMemoryStickDirectoryPath" >&2
    exit 1
  fi

  mkdir -p "$MS/PSP/GAME" "$MS/PSP/SYSTEM" "$FAKE_HOME/.config"
  if [[ ! -L "$FAKE_HOME/.config/ppsspp" ]]; then
    rm -rf "$FAKE_HOME/.config/ppsspp"
    ln -s ../../memstick "$FAKE_HOME/.config/ppsspp"
  fi

  # PPSSPP writes the backend it is starting into FailedGraphicsBackends.txt and clears it once the game
  # runs. A PPSSPP killed during startup (a timeout, a hung run) leaves it behind, and every later launch
  # skips that backend: Vulkan -> OpenGL, whose software-renderer path never returns from the first GE list
  # enqueue (sceGuStart in plat_init), so the app hangs after "clocks:". Each launch starts on Vulkan again,
  # and the overrides pin Vulkan because PPSSPP saves an OpenGL choice into ppsspp.ini (docs/EMULATOR.md).
  rm -f "$MS/PSP/SYSTEM/FailedGraphicsBackends.txt"

  local vol=0 en=False
  [[ "$sound" -eq 1 ]] && { vol=100; en=True; }
  # Applied on top of emu/memstick/PSP/SYSTEM/ppsspp.ini via --appendconfig.
  cat > "$OVERRIDES" <<EOF
[General]
FirstRun = False
CheckForNewVersion = False
Enable Logging = True
PauseOnLostFocus = False
[Sound]
Enable = $en
GameVolume = $vol
UIVolume = $vol
GamePreviewVolume = $vol
AchievementVolume = $vol
[Network]
EnableWlan = False
[Graphics]
GraphicsBackend = 3 (VULKAN)
EOF
}

# ppsspp_keys app|ppsspp|keep
#   app    install scripts/ppsspp-controls-app.ini (PSP Nav desktop layout)
#   ppsspp remove the sandbox controls.ini -> PPSSPP's built-in defaults
#   keep   leave whatever is there (GUI remaps survive)
ppsspp_keys() {
  local ini="$MS/PSP/SYSTEM/controls.ini"
  case "$1" in
    app) cp -f "$REPO/scripts/ppsspp-controls-app.ini" "$ini"; KEYS_LAYOUT=app ;;
    ppsspp) rm -f "$ini"; KEYS_LAYOUT=ppsspp ;;
    keep)
      if [[ ! -f "$ini" ]]; then KEYS_LAYOUT=ppsspp
      elif grep -q '^Cross = 1-39,1-62' "$ini"; then KEYS_LAYOUT=app
      else KEYS_LAYOUT=custom; fi ;;
  esac
}

ppsspp_print_controls() {
  case "${KEYS_LAYOUT:-ppsspp}" in
    app) cat <<'KEYS'

Keyboard controls (PSP Nav desktop layout, scripts/ppsspp-controls-app.ini)
  Analog stick   W / A / S / D   (Right Shift = push lightly)
  D-pad          arrow keys
  Cross  X       K or Space
  Circle O       L
  Square         J
  Triangle       I
  L / R          Q / E
  START          Enter (Return)
  SELECT         Backspace or Tab
  PPSSPP menu    Esc   (Settings > Controls to remap; Exit to quit)
KEYS
    ;;
    custom) printf '\nKeyboard controls: your own mapping in emu/memstick/PSP/SYSTEM/controls.ini\n  PPSSPP menu    Esc   (Settings > Controls to remap; Exit to quit)\n' ;;
    *) cat <<'KEYS'

Keyboard controls (PPSSPP defaults)
  Analog stick   I / J / K / L   (Right Shift = push lightly)
  D-pad          arrow keys
  Cross  X       Z
  Circle O       X
  Square         A
  Triangle       S
  L / R          Q / W
  START          Space
  SELECT         Enter (Return)
  PPSSPP menu    Esc   (Settings > Controls to remap; Exit to quit)
  Fast-forward   Tab (hold)
KEYS
    ;;
  esac
  cat <<'KEYS'
Game controllers work out of the box (A=Cross B=Circle X=Square Y=Triangle,
LB/RB=L/R, Start/Back=START/SELECT, left stick=analog).
KEYS
}

# ppsspp_launch FULLSCREEN(0|1) TIMEOUT_SECS(0=none) FILE
ppsspp_launch() {
  local fullscreen="$1" timeout="$2" file="$3"
  local args=(--appendconfig="$OVERRIDES" --log="$LOG")
  [[ "$fullscreen" -eq 1 ]] && args+=(--fullscreen)
  args+=("$file")
  cd "$EMU"
  # Timed runs (agents, tests) and PN_BACKGROUND=1 run as a background app: no focus steal, no Dock icon.
  # The user's own interactive play (no timeout) stays a normal foreground app.
  if [[ "$timeout" -gt 0 || "${PN_BACKGROUND:-0}" == 1 ]]; then export SDL_MAC_BACKGROUND_APP=1; fi
  if [[ "$timeout" -gt 0 ]]; then
    HOME="$FAKE_HOME" "$PPSSPP_BIN" "${args[@]}" &
    local pid=$!
    ( sleep "$timeout"; kill "$pid" 2>/dev/null || true ) &
    local killer=$!
    wait "$pid" || true
    kill "$killer" 2>/dev/null || true
    echo "PPSSPP stopped (timeout ${timeout}s). Log: $LOG"
  else
    HOME="$FAKE_HOME" exec "$PPSSPP_BIN" "${args[@]}"
  fi
}
