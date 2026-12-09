#!/usr/bin/env bash
# Show or hide a university campus in the app (the listing gate, docs/UNIVERSITIES.md "Listing a campus").
#   scripts/list-campus.sh mit on     # perfected: show MIT on the map, in the travel picker, GPS zone detection
#   scripts/list-campus.sh mit off    # hide it again
#   scripts/list-campus.sh            # print which campuses are listed
# It flips `listed:` for that row in tools/universities.yaml and regenerates data/universities.json
# (tools/build_universities.py). No zone or region pack is rebuilt. Commit both files afterwards.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
PY="$REPO/tools/.venv/bin/python"
[ -x "$PY" ] || PY=python3
YAML="$REPO/tools/universities.yaml"

if [ $# -eq 0 ]; then
  "$PY" - "$YAML" <<'EOF'
import sys, yaml
rows = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))["universities"]
on = [r["id"] for r in rows if r.get("listed") is True]
print(f"listed ({len(on)}/{len(rows)}): {' '.join(on) or '-'}")
EOF
  exit 0
fi
[ $# -eq 2 ] && { [ "$2" = on ] || [ "$2" = off ]; } || { echo "usage: $0 [<id> on|off]" >&2; exit 2; }

"$PY" - "$YAML" "$1" "$2" <<'EOF'
import re, sys
path, ident, state = sys.argv[1], sys.argv[2], sys.argv[3] == "on"
lines = open(path, encoding="utf-8").read().split("\n")
value = "    listed: %s" % ("true" if state else "false")
for i, line in enumerate(lines):
    if re.fullmatch(r"  - id: %s\s*" % re.escape(ident), line):
        j = i + 1
        while j < len(lines) and lines[j].startswith("    ") and not re.match(r"    listed:", lines[j]):
            j += 1
        if j < len(lines) and re.match(r"    listed:", lines[j]):
            lines[j] = value
        else:
            lines.insert(i + 1, value)
        break
else:
    sys.exit(f"unknown university id {ident!r} (see tools/universities.yaml)")
open(path, "w", encoding="utf-8").write("\n".join(lines))
print(f"{ident}: listed: {'true' if state else 'false'}")
EOF
"$PY" "$REPO/tools/build_universities.py"
echo "Now commit: git commit -m \"List $1\" -- tools/universities.yaml data/universities.json"
