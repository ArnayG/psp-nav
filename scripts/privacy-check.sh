#!/usr/bin/env bash
# Refuse personal data in the public tree. Reads patterns from private/forbidden.txt (gitignored):
#   plain line   fixed string, case-insensitive
#   re:REGEX     extended regex, case-sensitive
#   # comment / blank lines ignored
# and greps the content of every tracked file (working tree), the staged content (index), and all
# tracked/staged paths. Exits 1 on any hit, 0 when clean (or when there is no forbidden list, e.g. a
# public clone).
#
#   scripts/privacy-check.sh            working tree + index + paths
#   scripts/privacy-check.sh --staged   index + paths only (what the git pre-commit hook runs)
#   scripts/privacy-check.sh --install-hook   install .git/hooks/pre-commit
# Env: PRIVACY_FORBIDDEN=path overrides the pattern file.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO" || exit 2
LIST="${PRIVACY_FORBIDDEN:-$REPO/private/forbidden.txt}"
MODE=all

case "${1:-}" in
  --staged) MODE=staged ;;
  --install-hook)
    hookdir="$(git rev-parse --git-path hooks)"
    mkdir -p "$hookdir"
    cat > "$hookdir/pre-commit" <<'HOOK'
#!/usr/bin/env bash
# Installed by scripts/privacy-check.sh --install-hook: block commits that contain personal data.
exec "$(git rev-parse --show-toplevel)/scripts/privacy-check.sh" --staged
HOOK
    chmod +x "$hookdir/pre-commit"
    echo "installed $hookdir/pre-commit"
    exit 0 ;;
  "") ;;
  *) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac

if [[ ! -f "$LIST" ]]; then
  echo "privacy-check: no $LIST, nothing to check"
  exit 0
fi

TMP="$(mktemp -d "${TMPDIR:-/tmp}/privacy-check.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
grep -v -E '^[[:space:]]*(#|$)' "$LIST" | grep -v '^re:' > "$TMP/fixed" || true
grep '^re:' "$LIST" | sed 's/^re://' > "$TMP/regex" || true

hits=0
report() {   # label; grep "path:line:text" lines on stdin. Prints one line per file, never the matched text.
  local label="$1" out
  out="$(cut -d: -f1,2 | awk -F: '{n[$1]++; if (!($1 in f)) f[$1]=$2} END {for (p in n) printf "%s (%d lines, first line %s)\n", p, n[p], f[p]}' | sort)"
  [[ -z "$out" ]] && return 0
  while IFS= read -r l; do echo "privacy-check: $label: $l"; hits=$((hits + 1)); done <<< "$out"
}

run_grep() {   # extra git-grep args...
  [[ -s "$TMP/fixed" ]] && git grep -n -I -i -F -f "$TMP/fixed" "$@" -- . 2>/dev/null
  [[ -s "$TMP/regex" ]] && git grep -n -I -E -f "$TMP/regex" "$@" -- . 2>/dev/null
  return 0
}

if [[ "$MODE" == all ]]; then
  run_grep > "$TMP/wt"; report "tracked file" < "$TMP/wt"
fi
run_grep --cached > "$TMP/ix"
report "staged content" < "$TMP/ix"

{ git ls-files; git diff --cached --name-only --diff-filter=ACR; } | sort -u > "$TMP/paths"
{
  [[ -s "$TMP/fixed" ]] && grep -i -F -f "$TMP/fixed" "$TMP/paths"
  [[ -s "$TMP/regex" ]] && grep -E -f "$TMP/regex" "$TMP/paths"
} | sort -u | while IFS= read -r p; do echo "privacy-check: path: $p"; done > "$TMP/ph"
if [[ -s "$TMP/ph" ]]; then
  # a tracked path whose deletion is staged is fine
  while IFS= read -r l; do
    p="${l#privacy-check: path: }"
    if git cat-file -e ":$p" 2>/dev/null; then echo "$l"; hits=$((hits + 1)); fi
  done < "$TMP/ph"
fi

if [[ $hits -gt 0 ]]; then
  echo "privacy-check: FAILED ($hits files/paths; patterns from $LIST). Move personal data to private/ or data/private/."
  exit 1
fi
echo "privacy-check: clean ($(wc -l < "$TMP/paths" | tr -d ' ') paths, mode $MODE)"
exit 0
