#!/usr/bin/env bash
set -Eeuo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
bin_dir="${PDANET_INSTALL_BIN_DIR:-$HOME/.local/bin}"
libexec_dir="${PDANET_INSTALL_LIBEXEC_DIR:-$HOME/.local/libexec}"

case "${1:-}" in
  -h|--help)
    echo 'Usage: ./uninstall.sh [--skip-system]'
    echo 'Use --skip-system for a user-only installation with no active connection.'
    exit ;;
  ""|--skip-system) (( $# <= 1 )) || exit 2 ;;
  *) echo "Unknown option: $1" >&2; exit 2 ;;
esac

if [[ ${1:-} != --skip-system ]]; then
  pkexec "$(PATH=/usr/sbin:/usr/bin:/sbin:/bin type -P python3)" -IS "$project_dir/system/manage.py" remove
fi

rm -f -- "$libexec_dir/pdanet-common" "$bin_dir/pdanet" "$bin_dir/pdanet-tray" "$libexec_dir/pdanet-usb-helper" \
  "${XDG_DATA_HOME:-$HOME/.local/share}/applications/org.pdanet.Tray.desktop" \
  "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/org.pdanet.Tray.desktop"
echo 'PdaNet removed. Shared packages were left installed.'
