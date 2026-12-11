#!/bin/sh
# Real location vs viewing, end to end on the synthetic test data (desktop build, headless, muted):
#   1. free roam -> map -> CIRCLE: back at exactly the spot you left, still free roam (no silent re-sync)
#   2. START > Return to my real location: lands on the GPS fix, LIVE
#   3. visiting another zone: the badge says VISITING, Return asks "You're in Test Campus", CROSS enters it LIVE
#   4. SELECT far from the fix: the labelled transition, then LIVE at the fix
#   5-8. map teleport anywhere (the crosshair): exact landing, nudged out of a building, cross-zone travel
#        (then Return still works), and a point on no 3D zone (manual position set, nearest campus offered)
# usage: tests/view_e2e.sh <pspnav-desktop> <data dir> <work dir>
set -u
BIN=$1 DATA=$2 OUT=$3
mkdir -p "$OUT"
rm -rf "$DATA/user"   # recent teleports start empty
fail=0
run() { name=$1; shift; PN_MUTE=1 SDL_AUDIODRIVER=dummy "$BIN" --headless --data "$DATA" --gps fixed "$@" > "$OUT/$name.log" 2>&1; }
check() { if eval "$2"; then echo "view_e2e: ok   $1"; else echo "view_e2e: FAIL $1"; fail=1; fi; }
num() { sed -n "$2" "$OUT/$1.log" | head -1; }
# "view: teleport target X,Z landed X,Y,Z in zone ID (nudged N m...)" -> "tx tz lx lz nudge"
tp() { sed -n 's/^view: teleport target \([-0-9.]*\),\([-0-9.]*\) landed \([-0-9.]*\),[-0-9.]*,\([-0-9.]*\) in zone [a-z_]* (nudged \([0-9.]*\) m.*/\1 \2 \3 \4 \5/p' "$OUT/$1.log" | head -1; }
within() { echo "$1 $2 $3 $4 $5" | awk '{ d = sqrt(($1 - $3) ^ 2 + ($2 - $4) ^ 2); exit !(d <= $5) }'; }   # x1 z1 x2 z2 metres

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
# 5. map crosshair on test-zone point (100, 80) -> START > Teleport to crosshair: lands exactly there, free roam
run tpexact --mode map --map-goto 37.4266765,-122.1690688:10 --hold start:20:21 --hold down:24:25 --hold down:28:29 \
    --hold cross:32:33 --frames 120
read tx tz lx lz nd <<EOF
$(tp tpexact)
EOF
check "teleport: lands within 1 m of the crosshair (target $tx,$tz landed $lx,$lz)" \
    '[ -n "$tx" ] && within "$tx" "$tz" 100 80 1 && within "$tx" "$tz" "$lx" "$lz" 1'
check "teleport: free roam at the spot, not the zone's default spawn" 'grep -q "^campus: zone testzone spawn 100.0,80.0 .*(free)" "$OUT/tpexact.log"'
check "teleport: badge FREE ROAM on your own campus" '[ "$(grep "^view: badge" "$OUT/tpexact.log" | tail -1)" = "view: badge FREE ROAM" ]'

# 6. crosshair inside the building at (-60..60, -40..-28): hold TRIANGLE, nudged to open ground beside it
run tpbuild --mode map --map-goto 37.4277075,-122.1705394:10 --hold triangle:20:75 --frames 140
read tx tz lx lz nd <<EOF
$(tp tpbuild)
EOF
check "teleport into a building: nudged out ($nd m, landed $lx,$lz)" \
    'grep -q "^view: teleport target .*out of a building)" "$OUT/tpbuild.log" && [ -n "$lx" ] && \
     echo "$lx $lz $nd" | awk "{ exit !(\$3 > 0 && \$3 < 40 && !(\$1 > -60 && \$1 < 60 && \$2 > -40 && \$2 < -28)) }"'

# 7. from test-campus 3D: Open map, crosshair on the (synthetic) test home far away, hold TRIANGLE ->
#    "Travelling to ..." and lands on the exact spot, VISITING; then START > Return still travels back LIVE
run tpcross --mode campus --hold start:20:21 --hold cross:30:31 --map-goto 39.7384765,-104.9891318:50 \
    --hold triangle:60:115 --hold start:220:221 --hold down:228:229 --hold cross:236:237 --hold cross:270:271 --frames 330
read tx tz lx lz nd <<EOF
$(tp tpcross)
EOF
check "cross-zone teleport: labelled travel to the other zone" 'grep -q "^view: transition .Travelling to " "$OUT/tpcross.log" && grep -q "^view: teleport to .* in zone testhome (from testzone)" "$OUT/tpcross.log"'
check "cross-zone teleport: lands within 1 m of the crosshair (landed $lx,$lz)" '[ -n "$tx" ] && within "$tx" "$tz" 100 80 1 && within "$tx" "$tz" "$lx" "$lz" 1'
check "cross-zone teleport: badge VISITING" 'grep -q "^view: badge VISITING" "$OUT/tpcross.log"'
check "cross-zone teleport: Return still asks and travels back LIVE" \
    'grep -q "^confirm: You.re in Test Campus" "$OUT/tpcross.log" && [ "$(grep -c "^campus: zone testzone spawn .*(live)" "$OUT/tpcross.log")" = 2 ]'

# 8. crosshair on no 3D zone (north of the test campus), on a copy of the data (it saves the manual position):
#    the manual position moves there, the nearest campus is offered, CROSS goes there (VISITING: you are not on it)
rm -rf "$OUT/outside-data" && cp -R "$DATA" "$OUT/outside-data"
PN_MUTE=1 SDL_AUDIODRIVER=dummy "$BIN" --headless --data "$OUT/outside-data" --gps fixed --mode map \
    --map-goto 37.4400000,-122.1702000:10 --hold triangle:20:75 --hold cross:100:101 --frames 220 > "$OUT/tpout.log" 2>&1
check "outside every zone: manual position set, nearest zone offered" \
    'grep -q "^view: outside 3D areas at 37.440000,-122.170200: manual position set (nearest zone testzone" "$OUT/tpout.log" && \
     grep -q "^confirm: No 3D here - position set / Nearest 3D: Test Campus" "$OUT/tpout.log"'
check "outside every zone: the position is saved" 'grep -q "^fixed_lat *= *37.440000" "$OUT/outside-data/config.ini"'
check "outside every zone: CROSS travels to the nearest campus, VISITING" \
    'grep -q "^view: teleport to .* in zone testzone (from map)" "$OUT/tpout.log" && [ "$(grep "^view: badge" "$OUT/tpout.log" | tail -1)" = "view: badge VISITING" ]'
check "recent teleports saved" '[ -s "$DATA/user/teleports.json" ] && grep -q "\"lat\": 37.4266" "$DATA/user/teleports.json"'

[ $fail = 0 ] && echo "view_e2e: all passed"
exit $fail
