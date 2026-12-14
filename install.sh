#!/usr/bin/env bash
set -Eeuo pipefail

readonly PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly USER_BIN_DIR="${PDANET_INSTALL_BIN_DIR:-$HOME/.local/bin}"
readonly USER_LIBEXEC_DIR="${PDANET_INSTALL_LIBEXEC_DIR:-$HOME/.local/libexec}"

info() {
  printf '==> %s\n' "$*"
}

ok() {
  printf '  OK  %s\n' "$*"
}

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
Usage: ./install.sh [OPTIONS]

Installs PdaNet and all of its runtime dependencies.

Options:
  --with-tray      Install the optional GTK desktop indicator
  --passwordless   Grant this user PdaNet connection access through PolicyKit
  --skip-packages  Do not install or verify distribution packages
  --skip-system    Install user files only (requires an existing backend)
  -h, --help       Show this help
EOF
}

package_is_installed() {
  local manager="$1"
  local package="$2"

  case "$manager" in
    dnf) rpm -q "$package" >/dev/null 2>&1 ;;
    apt) dpkg-query -W -f='${Status}' "$package" 2>/dev/null \
      | grep -qx 'install ok installed' ;;
    pacman) pacman -Q "$package" >/dev/null 2>&1 ;;
  esac
}

install_dependencies() {
  local manager manager_path package
  local PATH=/usr/sbin:/usr/bin:/sbin:/bin
  local -a packages=()
  local -a missing=()

  if command -v dnf >/dev/null 2>&1; then
    manager="dnf"
    manager_path="$(command -v dnf)"
    packages=(
      android-tools bash coreutils curl dnscrypt-proxy gawk glibc grep
      iproute nftables polkit python3 redsocks systemd systemd-udev util-linux
    )
  elif command -v apt-get >/dev/null 2>&1; then
    manager="apt"
    manager_path="$(command -v apt-get)"
    packages=(
      adb bash coreutils curl dnscrypt-proxy gawk grep iproute2 libc-bin
      nftables polkitd pkexec python3 redsocks systemd udev util-linux
    )
  elif command -v pacman >/dev/null 2>&1; then
    manager="pacman"
    manager_path="$(command -v pacman)"
    packages=(
      android-tools bash coreutils curl dnscrypt-proxy gawk glibc grep
      iproute2 nftables polkit python redsocks systemd util-linux
    )
  else
    die "Supported package manager not found (dnf, apt-get, or pacman)."
  fi

  if (( passwordless )); then
    case "$manager" in
      apt) packages+=(passwd) ;;
      dnf) packages+=(shadow-utils) ;;
      pacman) packages+=(shadow) ;;
    esac
  fi
  if (( with_tray )); then
    case "$manager" in
      apt)
        packages+=(python3-gi gir1.2-gtk-3.0)
        if apt-cache show gir1.2-ayatanaappindicatorglib-2.0 >/dev/null 2>&1; then
          packages+=(gir1.2-ayatanaappindicatorglib-2.0 gir1.2-dbusmenu-gtk3-0.4)
        else
          packages+=(gir1.2-ayatanaappindicator3-0.1)
        fi ;;
      dnf)
        packages+=(python3-gobject gtk3)
        if rpm -q libayatana-appindicator-glib >/dev/null 2>&1 ||
            dnf -q list --available libayatana-appindicator-glib >/dev/null 2>&1; then
          packages+=(libayatana-appindicator-glib libdbusmenu-gtk3)
        else
          packages+=(libayatana-appindicator-gtk3)
        fi ;;
      pacman)
        packages+=(python-gobject gtk3)
        if pacman -Si libayatana-appindicator-glib >/dev/null 2>&1; then
          packages+=(libayatana-appindicator-glib libdbusmenu-gtk3)
        else
          packages+=(libayatana-appindicator)
        fi ;;
    esac
  fi

  for package in "${packages[@]}"; do
    package_is_installed "$manager" "$package" || missing+=("$package")
  done

  if (( ${#missing[@]} == 0 )); then
    ok "All required $manager packages are installed."
    return
  fi

  if ! command -v pkexec >/dev/null 2>&1; then
    die "pkexec is required to install system packages. On Debian/Ubuntu, install polkitd and pkexec with sudo apt-get install polkitd pkexec, then retry."
  fi
  info "Installing missing packages with $manager: ${missing[*]}"
  case "$manager" in
    dnf)
      pkexec "$manager_path" install -y "${missing[@]}"
      ;;
    apt)
      pkexec "$manager_path" update
      pkexec "$manager_path" install -y "${missing[@]}"
      ;;
    pacman)
      pkexec "$manager_path" -S --needed --noconfirm "${missing[@]}"
      ;;
  esac
  ok "Installed required system packages."
}

install_user_files() {
  local command_target="$USER_BIN_DIR/pdanet"
  local helper_target="$USER_LIBEXEC_DIR/pdanet-usb-helper"

  mkdir -p -- "$USER_BIN_DIR" "$USER_LIBEXEC_DIR"

  # GNU Stow may have left a symlink to the former dotfiles package.
  [[ ! -L "$command_target" ]] || unlink -- "$command_target"
  [[ ! -L "$helper_target" ]] || unlink -- "$helper_target"

  install -m 0644 "$PROJECT_DIR/libexec/pdanet-common" "$USER_LIBEXEC_DIR/pdanet-common"
  install -m 0755 "$PROJECT_DIR/bin/pdanet" "$command_target"
  install -m 0755 \
    "$PROJECT_DIR/libexec/pdanet-usb-helper" \
    "$helper_target"
  ok "Installed $command_target and $helper_target."
  if (( with_tray )); then
    local tray="$USER_BIN_DIR/pdanet-tray"
    local desktop="${XDG_DATA_HOME:-$HOME/.local/share}/applications/org.pdanet.Tray.desktop"
    install -m 0755 "$PROJECT_DIR/bin/pdanet-tray" "$tray"
    "$tray" --desktop-entry | install -Dm 0644 /dev/stdin "$desktop"
    ok "Installed $tray and desktop entry."
  fi
}

verify_installation() {
  local command_target="$USER_BIN_DIR/pdanet"
  local helper_target="$USER_LIBEXEC_DIR/pdanet-usb-helper"
  local required
  local -a required_commands=(
    adb awk bash curl dnscrypt-proxy flock getent grep ip journalctl logger nft udevadm
    nohup python3 redsocks resolvectl ss setpriv systemctl timeout
  )
  local -a missing_commands=()

  for required in "${required_commands[@]}"; do
    command -v "$required" >/dev/null 2>&1 \
      || missing_commands+=("$required")
  done
  (( ${#missing_commands[@]} == 0 )) \
    || die "Required commands are still missing: ${missing_commands[*]}"

  bash -n "$command_target"
  "$helper_target" --self-test
  ok "CLI syntax and USB protocol self-test passed."
}

passwordless=0
with_tray=0
skip_packages=0
skip_system=0
while (( $# > 0 )); do
  case "$1" in
    --passwordless) passwordless=1 ;;
    --with-tray) with_tray=1 ;;
    --skip-packages) skip_packages=1 ;;
    --skip-system) skip_system=1 ;;
    -h|--help)
      usage
      exit
      ;;
    *)
      usage >&2
      die "Unknown option: $1"
      ;;
  esac
  shift
done

if (( EUID == 0 )); then
  die "Run install.sh as your desktop user."
fi
if (( passwordless && skip_system )); then
  die "--passwordless requires system installation. Omit --skip-system."
fi
info "Installing PdaNet"
(( skip_packages == 1 )) || install_dependencies

if (( skip_system == 0 )); then
  command -v pkexec >/dev/null 2>&1 \
    || die "pkexec is required to install files under /etc."
  info "Installing system configuration through PolicyKit"
  operation=install
  if (( passwordless )); then operation=passwordless; fi
  pkexec "$(PATH=/usr/sbin:/usr/bin:/sbin:/bin type -P python3)" -IS "$PROJECT_DIR/system/manage.py" "$operation"
  if (( passwordless )); then
    ok "PdaNet access granted. Log out and back in to refresh group membership."
  fi
fi

install_user_files
verify_installation

case ":$PATH:" in
  *":$USER_BIN_DIR:"*) ;;
  *) printf 'NOTE: Add %s to PATH to run pdanet directly.\n' "$USER_BIN_DIR" ;;
esac

printf '\nPdaNet installation complete.\n'
printf 'Safe USB check: pdanet usb test\n'
printf 'Enable USB:     pdanet usb\n'
printf 'Disable USB:    pdanet usb off\n'
