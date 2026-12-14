#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "$0")/.."
sandbox="$(mktemp -d)"
trap 'rm -rf -- "$sandbox"' EXIT
export HOME="$sandbox/home" XDG_DATA_HOME="$sandbox/data" XDG_CONFIG_HOME="$sandbox/config"
export PDANET_INSTALL_BIN_DIR="$HOME/test bin" PDANET_INSTALL_LIBEXEC_DIR="$HOME/libexec"
export PATH="$sandbox/stubs:$PATH" TRACE="$sandbox/trace"
mkdir -p "$sandbox"/{stubs,bin,run,home/libexec}
cp bin/pdanet "$sandbox/bin/"
sed "s|/run/pdanet|$sandbox/run/pdanet|g; s|/etc/pdanet-usb-autoconnect|$sandbox/trust|g" libexec/pdanet-common > "$PDANET_INSTALL_LIBEXEC_DIR/pdanet-common"
cat > "$sandbox/stubs/systemctl" <<'STUB'
#!/usr/bin/env bash
echo "$0 $*" >> "$TRACE"
if [[ $1 == is-active ]]; then
  if [[ $2 == --quiet ]]; then exit 3; fi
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
cat > "$sandbox/stubs/ip" <<'STUB'
#!/usr/bin/env bash
if [[ "$*" == "-4 route show default" ]]; then echo "default via 1.2.3.4 dev wlan0"; exit; fi
echo "192.168.49.1 dev ${ROUTE_DEV:-wlan0} ${LINK_STATE:-}"
STUB
cat > "$sandbox/stubs/timeout" <<'STUB'
#!/usr/bin/env bash
[[ $1 == 2 && ${PHONE_DOWN:-0} == 0 ]]
STUB
cat > "$sandbox/stubs/nmcli" <<'STUB'
#!/usr/bin/env bash
echo '11111111-1111-1111-1111-111111111111:802-11-wireless:wlan0'
STUB
cat > "$sandbox/stubs/curl" <<'STUB'
#!/usr/bin/env bash
[[ ${NO_INTERNET:-0} == 0 ]]
STUB
chmod +x "$sandbox"/stubs/*
for tool in pkexec udevadm resolvectl logger nft dnscrypt-proxy redsocks ss; do
  ln -s log "$sandbox/stubs/$tool"
done
cli="$sandbox/bin/pdanet"
[[ $(bash "$cli" status --json) == '{"state":"disconnected","mode":null}' ]]
[[ $(bash "$cli" status) == 'PdaNet proxy: disabled'*'PdaNet USB: disabled'* ]]
touch "$sandbox/run/pdanet-usb-connecting.99999999"
[[ $(bash "$cli" status --json) == '{"state":"disconnected","mode":null}' ]]
touch "$sandbox/run/pdanet-usb-connecting.$$"
[[ $(bash "$cli" status --json) == '{"state":"connecting","mode":"usb"}' ]]
[[ $(NO_INTERNET=1 bash "$cli" status --json --health) == *'"state":"connecting"'* ]]
unlink "$sandbox/run/pdanet-usb-connecting.$$"
mkdir "$sandbox/run/pdanet-tproxy"
echo wlan0 > "$sandbox/run/pdanet-tproxy/interface"
[[ $(bash "$cli" status --json) == '{"state":"error","mode":"wifi"}' ]]
export SERVICE_STATE=active
[[ $(bash "$cli" status --json) == '{"state":"connected","mode":"wifi"}' ]]
for scenario in PHONE_DOWN=1 ROUTE_DEV=eth0 LINK_STATE=linkdown; do
  [[ $(env "$scenario" bash "$cli" status --json) == '{"state":"error","mode":"wifi"}' ]]
done
[[ $(PHONE_DOWN=1 bash "$cli" status) == *"Phone proxy:  unreachable"* ]]
[[ $(bash "$cli" status --json) == '{"state":"connected","mode":"wifi"}' ]]
[[ $(NO_INTERNET=1 bash "$cli" status --json --health) == *'"state":"no-internet"'* ]]
[[ $(bash "$cli" status --json --health) == *'"state":"connected"'* ]]
touch "$sandbox/run/pdanet-tproxy/lost"
[[ $(bash "$cli" status --json) == '{"state":"reconnecting","mode":"wifi"}' ]]
unlink "$sandbox/run/pdanet-tproxy/lost"
unset SERVICE_STATE
unlink "$sandbox/run/pdanet-tproxy/interface"
rmdir "$sandbox/run/pdanet-tproxy"
mkdir "$sandbox/run/pdanet-usb"
(
  echo phone > "$sandbox/run/pdanet-usb/serial"
  echo 'phone 1000' > "$sandbox/trust"
  source "$cli"
  systemctl() { echo active; }
  usb_helper_running() { return 0; }
  usb_route_active() { return 0; }
  [[ $(main status --json --details) == *'"usb_serial":"phone","usb_autoconnect":true}' ]]
  [[ $(main usb autoconnect list) == phone ]]
  [[ $(main usb autoconnect status) == "USB auto-connect on for phone" ]]
  [[ $(main status --json) == '{"state":"connected","mode":"usb"}' ]]
)
if (( EUID != 0 )); then
  for cmd in on off restart usb 'usb off' repair 'autoconnect on' 'usb autoconnect on' 'usb autoconnect off phone'; do
    bin/pdanet $cmd
  done
  for args in 'connect wifi' 'connect usb phone' 'connect restart' 'disconnect all' 'disconnect usb' 'disconnect repair' 'configure usb-on phone' 'configure usb-off phone' 'configure on 11111111-1111-1111-1111-111111111111'; do
    grep -Fx "$sandbox/stubs/pkexec /usr/local/libexec/pdanet-privileged $args" "$TRACE"
  done
  if ./install.sh --skip-system --passwordless 2>/dev/null; then exit 1; fi
  ./install.sh --skip-system --skip-packages
  [[ ! -e "$PDANET_INSTALL_BIN_DIR/pdanet-tray" ]]
  ./install.sh --passwordless --skip-packages --with-tray
  grep -q 'manage.py passwordless$' "$TRACE"
  desktop="$XDG_DATA_HOME/applications/org.pdanet.Tray.desktop"
  grep -Fx "Exec=\"$PDANET_INSTALL_BIN_DIR/pdanet-tray\"" "$desktop"
  mkdir -p "$XDG_CONFIG_HOME/autostart"
  cp "$desktop" "$XDG_CONFIG_HOME/autostart/"
  touch "$PDANET_INSTALL_BIN_DIR/other"
  ./uninstall.sh
  grep -q 'manage.py remove$' "$TRACE"
  ./uninstall.sh --skip-system
  [[ ! -e "$desktop" && ! -e "$XDG_CONFIG_HOME/autostart/org.pdanet.Tray.desktop" ]]
  [[ ! -e "$PDANET_INSTALL_LIBEXEC_DIR/pdanet-usb-helper" ]]
  [[ -f "$PDANET_INSTALL_BIN_DIR/other" ]]
  [[ ! -e "$PDANET_INSTALL_BIN_DIR/pdanet" && ! -e "$PDANET_INSTALL_BIN_DIR/pdanet-tray" ]]
fi
echo 'Integration tests passed.'
