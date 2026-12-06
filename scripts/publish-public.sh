#!/usr/bin/env bash
# Publish the current HEAD tree to the public GitHub repo as a snapshot commit on the `public` branch.
# Local `main` keeps the full private history (older commits contain personal data and are never pushed).
#   scripts/publish-public.sh "message"
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"; cd "$REPO"
MSG="${1:-Update}"
scripts/privacy-check.sh                                  # personal data (patterns from private/forbidden.txt)
if git grep -nIE '(gho_|ghp_|github_pat_|sk-[A-Za-z0-9]{20}|AKIA[0-9A-Z]{16}|BEGIN [A-Z ]*PRIVATE KEY)' HEAD -- . ':!scripts/publish-public.sh' >/dev/null; then
  echo "secret-like string in tracked files; aborting" >&2; exit 1
fi
if git grep -nI '/Users/' HEAD -- . ':!scripts/publish-public.sh' >/dev/null; then echo "absolute local path in tracked files; aborting" >&2; exit 1; fi
TREE="$(git rev-parse 'HEAD^{tree}')"
if git rev-parse -q --verify refs/heads/public >/dev/null; then
  [ "$(git rev-parse 'public^{tree}')" = "$TREE" ] && { echo "public already up to date"; exit 0; }
  C="$(git commit-tree "$TREE" -p public -m "$MSG")"
else
  C="$(git commit-tree "$TREE" -m "$MSG")"
fi
git update-ref refs/heads/public "$C"
git push public public:main
echo "published $C"
