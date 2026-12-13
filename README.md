# PdaNet Linux CLI

A standalone Linux client for PdaNet+ Wi-Fi proxy and USB tethering modes.
It does not use Android's built-in tethering APIs.

The original CLI was tested on Fedora Linux 43. Desktop and distribution coverage is limited.

## Install

Run:

```bash
./install.sh
```

The installer:

- installs the required packages with DNF, APT, or Pacman;
- installs `pdanet` to `~/.local/bin`;
- installs the USB tunnel helper to `~/.local/libexec`;
- installs nftables, redsocks, dnscrypt-proxy, and systemd configuration
  under `/etc`;
- uses PolicyKit (`pkexec`) for privileged operations;
- validates the CLI and USB protocol codec.

The systemd services are installed but are not enabled at boot. The CLI
starts and stops them as needed.

## Optional system tray

Run the installer as your regular desktop user. A plain `./install.sh` keeps
the CLI independent of GTK. To add the tray to a new or existing installation,
run

```bash
./install.sh --with-tray
~/.local/bin/pdanet-tray
```

You can also launch **PdaNet Tray** from the desktop application menu. The
indicator targets Xfce/Xubuntu with the Status Tray panel plugin. Other
desktops with AppIndicator or StatusNotifier support, such as KDE Plasma,
can host it. GNOME may need an AppIndicator extension. Use a desktop session
with D-Bus, a PolicyKit authentication agent and a notification service.
Only one instance runs per session. The tray refuses to run as root.

- Join the phone's Wi-Fi Direct network before choosing **Connect Wi-Fi**.
  For **Connect USB**, enable USB debugging and USB Tether on the phone and
  authorize ADB. With multiple devices, select one in the CLI as described below.
- The indicator shows the connection mode and changes icon while connecting,
  connected, disconnecting, disconnected or in error. Disconnect before
  changing modes. The tray invokes the adjacent CLI with `PDANET_POLKIT=1`
  for desktop authorization. Terminal commands continue to use `sudo` by default.
- **Test connection** runs the CLI's DNS and HTTPS checks on the active
  connection. **View logs** displays the USB helper log in USB mode and the
  service journal otherwise. Journal access depends on your user permissions.
- **Start at login** adds or removes a per-user XDG autostart entry. It starts
  only the indicator. **Quit** leaves tethering active.
- Every five seconds the tray reads `pdanet status --json`, including changes
  made from a terminal. The result is one object such as
  `{"state":"connected","mode":"wifi"}`. State is `connected`, `disconnected`
  or `error`. Mode is `wifi`, `usb` or `null` when no mode is identified.
  This reports local configuration and service health. Use the connection
  test to check Internet access. Plain `pdanet status` retains the detailed report.

## Removal

Run `./uninstall.sh` as the installing user from this checkout. It requests
PolicyKit authorization to disconnect PdaNet and remove its systemd units,
configuration and runtime files. It also removes the user executables, launcher
and autostart entry. Shared packages stay installed. If you changed the install
directories or XDG paths, use the same environment for removal. For an inactive
user-only installation made with `--skip-system`, use `./uninstall.sh --skip-system`.

## Dependencies

The installer checks the native package database and installs only missing
packages. The exact package names are:

| Distribution          | Packages                                                                                                                       |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| Fedora / DNF          | `android-tools bash coreutils curl dnscrypt-proxy gawk glibc grep iproute nftables polkit python3 redsocks systemd util-linux` |
| Debian / Ubuntu / APT | `adb bash coreutils curl dnscrypt-proxy gawk grep iproute2 libc-bin nftables polkitd pkexec python3 redsocks systemd util-linux`  |
| Arch / Pacman         | `android-tools bash coreutils curl dnscrypt-proxy gawk glibc grep iproute2 nftables polkit python redsocks systemd util-linux` |

Only `--with-tray` adds the following packages for Python GObject bindings,
GTK 3 and AyatanaAppIndicator.

| Distribution | Additional packages |
| --- | --- |
| Fedora | `python3-gobject gtk3 libayatana-appindicator-gtk3` |
| Debian / Ubuntu | `python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1` |
| Arch | `python-gobject gtk3 libayatana-appindicator` |

The main components are ADB for the USB transport, Python for the USB
tunnel helper, iproute and nftables for routing, redsocks for Wi-Fi proxy
mode, dnscrypt-proxy for encrypted DNS in both modes, systemd/resolvectl for
service and DNS management, and PolicyKit for privileged installation. Curl and the
standard shell utilities are used for connection checks and lifecycle
management.

For development-only installation without package or system changes:

```bash
./install.sh --skip-packages --skip-system
```

## How it connects

In Wi-Fi Direct mode, the computer joins the network created by the PdaNet
phone app. The CLI sends TCP traffic to the phone's HTTP proxy at
`192.168.49.1:8000`: nftables redirects local TCP connections into
redsocks, while dnscrypt-proxy supplies DNS. The phone then makes the
outbound Internet connections on the computer's behalf.

In USB mode, ADB forwards a dynamically selected localhost port to the
PdaNet service listening on the phone. The USB helper performs PdaNet's
binary handshake, creates the `pdanet0` TUN interface at `10.1.19.2`, and
encapsulates raw IPv4 packets into PdaNet frames. The CLI installs routes
for that interface and runs a local DNS-over-HTTPS resolver whose TCP
connection crosses the tunnel. The phone decapsulates the packets, performs
userspace forwarding, and sends response packets back through the same ADB
connection.

## USB tethering

On the phone, enable USB debugging and PdaNet's **USB Tether** option, then
connect it by USB.

```bash
pdanet usb test
pdanet usb
pdanet usb status
pdanet usb off
```

`pdanet usb test` is isolated and does not change routes. `pdanet usb`
changes the host's Internet routes and DNS, so it can interrupt existing
network sessions.

If more than one authorized ADB device is connected, `pdanet usb` lists them
with zero-based indexes. Select the phone with `pdanet usb 0` (using its
listed index); `pdanet usb test 0` selects the same device for the isolated
test. Indexes can change when devices connect or disconnect, so check the list
again if your devices change. You can also set `PDANET_ADB_SERIAL` to the
phone's ADB serial; an explicit index takes precedence.

## Wi-Fi Direct proxy

Connect the computer to the phone's PdaNet Wi-Fi Direct network, then run:

```bash
pdanet on
pdanet status
pdanet test
pdanet off
```

The Wi-Fi mode transparently carries TCP and DNS through PdaNet's HTTP
proxy. It does not carry ICMP or arbitrary UDP, so use `pdanet test`
instead of `ping`.

## Tests

Run these from the checkout as a regular user. They use stubs for network
changes and temporary directories for installation and removal.

```bash
bash tests/usb-selection.sh
bash tests/integration.sh
python3 tests/test_tray.py
```

## Files

- `bin/pdanet`: lifecycle CLI for Wi-Fi and USB modes
- `bin/pdanet-tray` runs the optional desktop indicator
- `uninstall.sh` removes the installation
- `libexec/pdanet-usb-helper`: Linux TUN to PdaNet protocol bridge
- `system/etc`: nftables, redsocks, dnscrypt-proxy, and systemd files
- `install.sh`: dependency and file installer
