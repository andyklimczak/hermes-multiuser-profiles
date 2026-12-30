#!/usr/bin/env sh
set -eu
umask 077
repo=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
home=${HERMES_HOME:-$HOME/.hermes}
plugins=${HERMES_PLUGINS_DIR:-$home/plugins}
case "${1:-}" in
    '') names=multiuser-profiles ;;
    --discord) names='multiuser-profiles multiuser_discord' ;;
    *) echo 'Usage: scripts/install.sh [--discord]' >&2; exit 2 ;;
esac
for name in $names; do
    if [ -e "$plugins/$name" ] && [ "${FORCE:-0}" != 1 ]; then
        echo "Existing $plugins/$name. Review changes before using FORCE=1." >&2
        exit 1
    fi
done
mkdir -p "$plugins"
# Hermes scans nested plugin directories, including hidden backups.
backup=$(mktemp -d "$(dirname -- "$plugins")/.multiuser-backup.XXXXXXXX")
for name in $names; do
    src="$repo/plugins/$name"
    if [ "$name" = multiuser-profiles ]; then src="$repo/plugins/memory/$name"; fi
    tmp=$(mktemp -d "$plugins/.multiuser-stage.XXXXXXXX")
    cp "$src"/*.py "$src"/plugin.yaml "$tmp/"
    if [ -f "$src/README.md" ]; then cp "$src/README.md" "$tmp/"; fi
    if [ -e "$plugins/$name" ]; then mv "$plugins/$name" "$backup/$name"; fi
    if ! mv "$tmp" "$plugins/$name"; then
        if [ -d "$backup/$name" ]; then mv "$backup/$name" "$plugins/$name"; fi
        exit 1
    fi
    echo "Installed $plugins/$name"
done
rmdir "$backup" 2>/dev/null || echo "Previous plugin code: $backup"
echo 'Select memory.provider: multiuser-profiles. Enable multiuser_discord separately if installed.'
if [ "$plugins" = "$home/plugins" ] && command -v hermes >/dev/null; then
    HERMES_HOME="$home" hermes multiuser-profiles status
fi
