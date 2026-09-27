#!/bin/sh
# check-large-deletions.sh - refuse to let a whole file be wiped by accident.
#
# Written after playos-init/src/supervisor.c was committed as a 278-line fragment
# instead of its usual 2174 lines. That cost hours: init first failed to compile on the
# fragment's own syntax errors, then linked with undefined references, and nothing in
# those messages said "the file is 87% gone". The line counts across two commits said it
# instantly - which is the check this script automates.
#
# Usage:
#   tools/check-large-deletions.sh [<base>..<head>]     default: HEAD~1..HEAD
#   tools/check-large-deletions.sh --staged             check what is staged
#
# Set PLAYOS_ALLOW_BIG_DELETE=1 to permit a deliberate large deletion (file removals,
# rewrites, splitting a file apart).
#
# Exit: 0 clean, 1 flagged.
set -eu

MIN_LOST=100        # ignore small files entirely
HALF=50             # flag when this percentage of the file went away

allow=${PLAYOS_ALLOW_BIG_DELETE:-0}
status=0

if [ "${1:-}" = "--staged" ]; then
    diff_args="--cached"
    base=""
else
    range=${1:-HEAD~1..HEAD}
    base=${range%%..*}
    diff_args=$range
fi

git diff --numstat $diff_args | while read -r added deleted path; do
    [ "$added" = "-" ] && continue                     # binary file
    [ "$deleted" -lt "$MIN_LOST" ] && continue
    if [ -n "$base" ]; then
        was=$(git show "$base:$path" 2>/dev/null | wc -l || echo 0)
    else
        was=$(git show ":$path" 2>/dev/null | wc -l || echo 0)
    fi
    [ "$was" -lt "$MIN_LOST" ] && continue
    if [ "$deleted" -ge $((was * HALF / 100)) ]; then
        printf '\n  LARGE DELETION: %s\n' "$path"
        printf '    %s lines -> %s lines (%s removed, %s added)\n' \
               "$was" "$((was - deleted + added))" "$deleted" "$added"
        status=1
    fi
done

if [ "$status" -ne 0 ] && [ "$allow" != "1" ]; then
    cat <<'EOF'

  A file lost more than half its content. That is how supervisor.c became a fragment
  and the image stopped building. Re-read the diff, or if the deletion is deliberate:

      PLAYOS_ALLOW_BIG_DELETE=1 tools/check-large-deletions.sh <range>

EOF
    exit 1
fi
exit 0
