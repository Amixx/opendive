#!/usr/bin/env bash
# Simple sibling worktrees for parallel agents / threads.
#   scripts/worktree.sh new <name> [from-ref]   create ../opendive-<name> on branch <name>
#   scripts/worktree.sh ls                      list active worktrees
#   scripts/worktree.sh rm <name> [--force]     remove ../opendive-<name> (branch stays)
set -euo pipefail

PRIMARY="$(git worktree list --porcelain | awk '/^worktree /{print $2; exit}')"

case "${1:-}" in
  new)
    name="${2:?name required}"
    from="${3:-origin/main}"
    dir="$(dirname "$PRIMARY")/opendive-$name"
    git -C "$PRIMARY" fetch --quiet origin
    git -C "$PRIMARY" worktree add --quiet -b "$name" "$dir" "$from"
    for f in .env .env.local; do
      [ -e "$PRIMARY/$f" ] && [ ! -e "$dir/$f" ] && cp "$PRIMARY/$f" "$dir/$f"
    done
    (cd "$dir/agent" && uv sync --quiet)
    echo "created $dir (branch: $name)"
    ;;
  ls)
    git -C "$PRIMARY" worktree list
    ;;
  rm)
    name="${2:?name required}"
    dir="$(dirname "$PRIMARY")/opendive-$name"
    git -C "$PRIMARY" worktree remove ${3:+--force} "$dir"
    ;;
  *)
    sed -n '2,5p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
    ;;
esac
