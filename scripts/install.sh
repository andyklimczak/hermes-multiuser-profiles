#!/usr/bin/env sh
set -eu

repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
source_dir="$repo_root/plugins/memory/multiuser-profiles"
plugins_dir="${HERMES_PLUGINS_DIR:-$HOME/.hermes/plugins}"
target_dir="$plugins_dir/memory/multiuser-profiles"

if [ ! -d "$source_dir" ]; then
  echo "Could not find provider source: $source_dir" >&2
  exit 1
fi

mkdir -p "$plugins_dir/memory"
if [ -e "$target_dir" ] && [ "${FORCE:-0}" != "1" ]; then
  echo "Target already exists: $target_dir" >&2
  echo "Re-run with FORCE=1 to replace it." >&2
  exit 1
fi

if [ -e "$target_dir" ]; then
  rm -rf "$target_dir"
fi
cp -R "$source_dir" "$target_dir"

echo "Installed multiuser-profiles to $target_dir"
echo "Enable it with: hermes memory setup"
