#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "$0")/.."
sandbox="$(mktemp -d)"
trap 'rm -rf -- "$sandbox"' EXIT
export HOME="$sandbox/home" XDG_DATA_HOME="$sandbox/data" XDG_CONFIG_HOME="$sandbox/config"
export PDANET_INSTALL_BIN_DIR="$HOME/test bin" PDANET_INSTALL_LIBEXEC_DIR="$HOME/libexec"
export PATH="$sandbox/stubs:$PATH" TRACE="$sandbox/trace"
mkdir -p "$sandbox"/{stubs,bin,run,etc/systemd/system}
# Redirect every privileged file operation into the sandbox.
for script in bin/pdanet install.sh uninstall.sh; do
  sed -e "s|/run/pdanet|$sandbox/run/pdanet|g" -e "s|/etc/|$sandbox/etc/|g" \
      -e 's/(( EUID == 0/(( 1/g' -e 's/(( EUID != 0 ))/(( 0 ))/g' \
      "$script" > "$sandbox/$script"
done
cat > "$sandbox/stubs/systemctl" <<'STUB'
#!/usr/bin/env bash
echo "$0 $*" >> "$TRACE"
if [[ $1 == is-active ]]; then
  if [[ $2 == pdanet-usb-* ]]; then echo inactive; exit; fi
  echo "${SERVICE_STATE:-inactive}"
fi
STUB
cat > "$sandbox/stubs/adb" <<'STUB'
#!/usr/bin/env bash
echo 'List of devices attached'
echo 'phone device'
STUB
cat > "$sandbox/stubs/log" <<'STUB'
#!/usr/bin/env bash
echo "$0 $*" >> "$TRACE"
STUB
chmod +x "$sandbox"/stubs/*
for tool in pkexec resolvectl ip logger nft curl dnscrypt-proxy redsocks ss; do
  ln -s log "$sandbox/stubs/$tool"
done
cli="$sandbox/bin/pdanet"
[[ $(bash "$cli" status --json) == '{"state":"disconnected","mode":null}' ]]
[[ $(bash "$cli" status) == 'PdaNet proxy: disabled'*'PdaNet USB: disabled'* ]]
mkdir "$sandbox/run/pdanet-tproxy"
echo wlan0 > "$sandbox/run/pdanet-tproxy/interface"
[[ $(bash "$cli" status --json) == '{"state":"error","mode":"wifi"}' ]]
export SERVICE_STATE=active
[[ $(bash "$cli" status --json) == '{"state":"connected","mode":"wifi"}' ]]
unset SERVICE_STATE
(
  source "$cli"
  lock_operation
  if bash "$cli" off 2>"$sandbox/error"; then exit 1; fi
  grep -q 'operation is in progress' "$sandbox/error"
)
ln -s "$PWD/system" "$sandbox/system"
bash "$sandbox/install.sh" --install-system
[[ $(find "$sandbox/etc" -type f | wc -l) == 7 ]]
touch "$sandbox/etc/nftables.conf"
bash "$sandbox/uninstall.sh" --remove-system "$sandbox/helper"
grep -q 'resolvectl revert wlan0' "$TRACE"
grep -q 'systemctl disable --now pdanet-redsocks.service' "$TRACE"
[[ $(find "$sandbox/etc" -type f) == "$sandbox/etc/nftables.conf" ]]
[[ ! -d "$sandbox/run/pdanet-tproxy" ]]
mkdir "$sandbox/run/pdanet-usb"
(
  source "$cli"
  systemctl() { echo active; }
  usb_helper_running() { return 0; }
  usb_route_active() { return 0; }
  [[ $(main status --json) == '{"state":"connected","mode":"usb"}' ]]
)
bash "$sandbox/uninstall.sh" --remove-system "$sandbox/helper"
[[ ! -d "$sandbox/run/pdanet-usb" ]]
[[ $(grep -c 'resolvectl revert' "$TRACE") == 2 ]]
grep -q 'resolvectl revert pdanet0' "$TRACE"
if (( EUID != 0 )); then
  PDANET_POLKIT=1 bin/pdanet on
  PDANET_POLKIT=1 bin/pdanet usb
  grep -q 'pkexec .*pdanet on$' "$TRACE"
  grep -q 'pkexec .*env PDANET_ADB_SERIAL=phone .*pdanet usb on$' "$TRACE"
  ./install.sh --skip-system --skip-packages
  [[ ! -e "$PDANET_INSTALL_BIN_DIR/pdanet-tray" ]]
  ./install.sh --skip-system --skip-packages --with-tray
  desktop="$XDG_DATA_HOME/applications/org.pdanet.Tray.desktop"
  grep -Fx "Exec=\"$PDANET_INSTALL_BIN_DIR/pdanet-tray\"" "$desktop"
  mkdir -p "$XDG_CONFIG_HOME/autostart"
  cp "$desktop" "$XDG_CONFIG_HOME/autostart/"
  touch "$PDANET_INSTALL_BIN_DIR/other"
  ./uninstall.sh --skip-system
  [[ ! -e "$desktop" && ! -e "$XDG_CONFIG_HOME/autostart/org.pdanet.Tray.desktop" ]]
  [[ ! -e "$PDANET_INSTALL_LIBEXEC_DIR/pdanet-usb-helper" ]]
  [[ -f "$PDANET_INSTALL_BIN_DIR/other" ]]
  [[ ! -e "$PDANET_INSTALL_BIN_DIR/pdanet" && ! -e "$PDANET_INSTALL_BIN_DIR/pdanet-tray" ]]
fi
echo 'Integration tests passed.'
