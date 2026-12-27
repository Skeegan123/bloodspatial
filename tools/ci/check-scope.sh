#!/usr/bin/env bash
# Print the required checks. Only a PR with known, existing Blood sources
# can use file targets. Keep the paths NUL-separated until they become argv.
set -euo pipefail
base=${1:-}
event=${2:?expected event name}
paths=${3:?expected path list destination}
if [[ -z $base || $event == workflow_dispatch ]]; then
    echo native
    exit 0
fi
base=$(git rev-parse --verify --end-of-options "$base^{commit}")
git diff --no-renames --name-only -z "$base" HEAD -- . ':(exclude,glob)**/*.md' > "$paths"
if [[ ! -s $paths ]]; then
    echo docs
    exit 0
fi

mode=unit
if [[ $event == pull_request ]]; then mode=focused; fi
while IFS= read -r -d '' file; do
    case "$file" in
        .github/workflows/*|.github/actions/*|tools/ci/*|benchmarks/ci_windows.py|\
        workspace.blood|package.lock|*/package.blood|apps/studio/*|apps/cli/native/*|\
        apps/splat/native/*|packages/storage/src/*|tools/build_vulkan.py|\
        apps/cli/src/backend.blood|apps/cli/src/people.blood|apps/cli/src/prepare_cache.blood|\
        apps/cli/src/walk_command.blood|apps/splat/src/backend.blood)
            echo native
            exit 0 ;;
        # Build and exercise --devices when either command dispatcher changes.
        apps/cli/src/main.blood|apps/splat/src/main.blood) mode=unit ;;
    esac
    # A deletion (including the old side of a rename) has no target in HEAD.
    if [[ ! $file =~ ^(apps|packages)/[a-zA-Z0-9_-]+/src/[a-zA-Z0-9_-]+\.blood$ ||
          ! -f $file || -L $file ]]; then
        mode=unit
    fi
done < "$paths"
echo "$mode"
