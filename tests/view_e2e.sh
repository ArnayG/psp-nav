#!/bin/sh
# Real location vs viewing, end to end on the synthetic test data (desktop build, headless, muted):
#   1. free roam -> map -> CIRCLE: back at exactly the spot you left, still free roam (no silent re-sync)
#   2. START > Return to my real location: lands on the GPS fix, LIVE
#   3. visiting another zone: the badge says VISITING, Return asks "You're in Test Campus", CROSS enters it LIVE
#   4. SELECT far from the fix: the labelled transition, then LIVE at the fix
# usage: tests/view_e2e.sh <pspnav-desktop> <data dir> <work dir>
set -u
BIN=$1 DATA=$2 OUT=$3
mkdir -p "$OUT"
fail=0
run() { name=$1; shift; PN_MUTE=1 SDL_AUDIODRIVER=dummy "$BIN" --headless --data "$DATA" --gps fixed "$@" > "$OUT/$name.log" 2>&1; }
check() { if eval "$2"; then echo "view_e2e: ok   $1"; else echo "view_e2e: FAIL $1"; fail=1; fi; }
num() { sed -n "$2" "$OUT/$1.log" | head -1; }

# 1. map round trip
run roundtrip --mode campus --hold select:5:6 --stick 0,-1:10:80 --hold start:90:91 --hold cross:95:96 \
    --hold circle:110:111 --frames 140
left=$(num roundtrip 's/^view: left zone testzone at \([-0-9.]*,[-0-9.]*\) yaw .* (free)$/\1/p')
back=$(num roundtrip 's/^view: back in zone testzone at \([-0-9.]*,[-0-9.]*\) yaw .* (free)$/\1/p')
check "map round trip keeps the 3D spot ($left -> $back)" '[ -n "$left" ] && [ "$left" = "$back" ] && [ "$left" != "0.0,-0.0" ]'
check "no re-sync after the map: the second entry is free roam" \
    '[ "$(grep -c "^campus: zone testzone spawn .*(free)" "$OUT/roundtrip.log")" = 1 ] && [ "$(grep -c "^campus: zone testzone spawn .*(live)" "$OUT/roundtrip.log")" = 1 ]'
check "badge: LIVE, then FREE ROAM, FREE ROAM again after the map" \
    '[ "$(grep "^view: badge" "$OUT/roundtrip.log" | tr "\n" "|")" = "view: badge LIVE|view: badge FREE ROAM|view: badge FREE ROAM|" ]'

# 2. START > Return to my real location from a spot far from the fix
run live --mode campus --frames 10
fix=$(num live 's/^campus: zone testzone spawn \([-0-9.]*,[-0-9.]*\) yaw .* (live).*/\1/p')
run ret --zone testzone --spawn 40,-90,0 --hold start:5:6 --hold down:8:9 --hold cross:11:12 --frames 60
got=$(num ret 's/^view: live at \([-0-9.]*,[-0-9.]*\) (GPS fix .*/\1/p')
check "Return to my real location lands on the GPS fix ($got = $fix)" '[ -n "$got" ] && [ "$got" = "$fix" ]'
check "Return runs the labelled transition" 'grep -q "^view: transition .Returning to your location" "$OUT/ret.log"'
check "Return ends LIVE" '[ "$(grep "^view: badge" "$OUT/ret.log" | tail -1)" = "view: badge LIVE" ]'

# 3. visiting the (synthetic) private test home while the fix is on the test campus
run visit --travel testhome --hold start:5:6 --hold start:40:41 --hold down:43:44 --hold cross:46:47 --hold cross:55:56 --frames 100
check "visiting: badge VISITING" 'grep -q "^view: badge VISITING" "$OUT/visit.log"'
check "visiting: Return asks to travel back to the zone you are in" 'grep -q "^confirm: You.re in Test Campus" "$OUT/visit.log"'
check "visiting: CROSS enters your real zone LIVE" 'grep -q "^campus: zone testzone spawn .*(live)" "$OUT/visit.log"'

# 4. SELECT far from the fix
run sel --zone testzone --spawn 40,-90,0 --hold select:5:6 --frames 50
got=$(num sel 's/^view: live at \([-0-9.]*,[-0-9.]*\) (GPS fix .*/\1/p')
check "SELECT 100 m from the fix: labelled transition, then LIVE at the fix" \
    'grep -q "^view: transition" "$OUT/sel.log" && [ "$got" = "$fix" ]'
[ $fail = 0 ] && echo "view_e2e: all passed"
exit $fail
