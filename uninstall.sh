#!/usr/bin/env bash
set -Eeuo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
bin_dir="${PDANET_INSTALL_BIN_DIR:-$HOME/.local/bin}"
libexec_dir="${PDANET_INSTALL_LIBEXEC_DIR:-$HOME/.local/libexec}"

remove_system() {
  # Reuse the CLI cleanup and keep its operation lock through unit removal.
  source "$project_dir/bin/pdanet"
  lock_operation
  if [[ -d "$PDANET_STATE_DIR" || -d "$PDANET_USB_STATE_DIR" ]]; then
    turn_off
  fi
  local unit
  for unit in "$REDSOCKS_SERVICE" "$DNS_SERVICE" "$USB_DNS_SERVICE"; do
    if [[ -f "/etc/systemd/system/$unit" ]]; then
      systemctl disable --now "$unit"
      rm -f -- "/etc/systemd/system/$unit"
    fi
  done
  systemctl daemon-reload
  rm -f -- /etc/nftables-pdanet.nft /etc/redsocks-pdanet.conf \
    /etc/dnscrypt-proxy-pdanet.toml /etc/dnscrypt-proxy-pdanet-usb.toml \
    "$PDANET_USB_LAST_LOG_FILE" /run/pdanet.lock
}

case "${1:-}" in
  --remove-system)
    (( EUID == 0 && $# == 2 )) || exit 1
    PDANET_USB_HELPER="$2"
    remove_system
    exit ;;
  -h|--help)
    echo 'Usage: ./uninstall.sh [--skip-system]'
    echo 'Use --skip-system for a user-only installation with no active connection.'
    exit ;;
  ""|--skip-system) (( $# <= 1 )) || exit 2 ;;
  *) echo "Unknown option: $1" >&2; exit 2 ;;
esac

if [[ ${1:-} != --skip-system ]]; then
  pkexec "$(type -P bash)" "$project_dir/uninstall.sh" --remove-system \
    "$bin_dir/../libexec/pdanet-usb-helper"
fi

rm -f -- "$bin_dir/pdanet" "$bin_dir/pdanet-tray" "$libexec_dir/pdanet-usb-helper" \
  "${XDG_DATA_HOME:-$HOME/.local/share}/applications/org.pdanet.Tray.desktop" \
  "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/org.pdanet.Tray.desktop"
echo 'PdaNet removed. Shared packages were left installed.'
