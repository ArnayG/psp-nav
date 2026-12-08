#!/usr/bin/env bash
# Exit 0 if a PPSSPP is using the given sandbox (default emu-test), else 1.
# The [P] bracket keeps the pattern from matching the calling shell's own command line.
#   scripts/emu-busy.sh [emu-test|emu]
REPO="$(cd "$(dirname "$0")/.." && pwd)"
pgrep -f "[P]PSSPPSDL.*${REPO%.nosync}(\.nosync)?/${1:-emu-test}/" >/dev/null
