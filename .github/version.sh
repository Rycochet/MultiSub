#!/bin/bash

# Says which version a part should be released as, or nothing when its own code is the same as in its last release.
#   .github/version.sh docker | emby
#
# The subjects of the commits since then decide which number goes up:
#   feat: ...            the middle one
#   feat!: / fix!: ...   the first one, or the middle one while the version is below 1
#   anything else        the last one

set -euo pipefail

case "${1:-}" in
docker) paths=(app matcher Dockerfile .dockerignore ':!app/tests') ;;
emby) paths=(emby-plugin/src) ;;
*) echo "Use: $0 docker | emby" >&2; exit 2 ;;
esac

last=$(git tag --list "$1-v*" --sort=-v:refname --merged HEAD | grep -E "^$1-v[0-9]+\.[0-9]+\.[0-9]+$" | head -n 1 || true)
if [ -z "$last" ]; then
    echo 0.1.0
    exit
fi
git diff --quiet "$last" HEAD -- "${paths[@]}" && exit

IFS=. read -r major minor patch <<< "${last#"$1-v"}"
subjects=$(git log --format=%s "$last..HEAD" -- "${paths[@]}")
if grep -qE '^[a-z]+(\([^)]*\))?!:' <<< "$subjects"; then
    if [ "$major" = 0 ]; then echo "0.$((minor + 1)).0"; else echo "$((major + 1)).0.0"; fi
elif grep -qE '^feat(\([^)]*\))?:' <<< "$subjects"; then
    echo "$major.$((minor + 1)).0"
else
    echo "$major.$minor.$((patch + 1))"
fi
