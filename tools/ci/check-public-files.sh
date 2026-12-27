#!/bin/sh
# Check tracked paths and any additions later deleted within the proposed range.
# This cannot identify arbitrary secrets or photographs. Review before pushing.
set -eu
base=${1:-}
set -- research/ runs/ .blood/ datasets/local/ Projects/ Experiments/ Results/ \
    ':(icase)*.insv' ':(icase)*.insp' ':(icase)*.bspc' '*.ply' '*.spz' '*.splat' '*.ksplat' \
    ':(icase,glob)**/studio.html' '*.pem' '*.key' '*.p12' '*.pfx' '.env' '*/.env' \
    ':(glob)**/.env.*' ':(exclude,glob)**/.env.example'
files=$(git ls-files -- "$@")
if [ -n "$base" ]; then
    base=$(git rev-parse --verify --end-of-options "$base^{commit}")
    added=$(git log --format= --name-only --diff-filter=A --no-renames -m "$base..HEAD" -- "$@")
    files=$files$added
fi
if [ -n "$files" ]; then
    echo 'Found a private or generated path in the index or proposed commits. Review before sharing.' >&2
    exit 1
fi
