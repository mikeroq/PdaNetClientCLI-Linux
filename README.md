# PdaNet Linux CLI

A standalone Linux client for PdaNet+ Wi-Fi proxy and USB tethering modes.
It does not use Android's built-in tethering APIs.

The original CLI was tested on Fedora Linux 43. Desktop and distribution coverage is limited.

## Install

Run the installer as your desktop user from a trusted checkout. Disconnect USB
with the previous CLI before upgrading from an older installation.

```bash
./install.sh
```

The default installer performs these steps.

- Installs the required packages with DNF, APT, or Pacman.
- Installs `pdanet` to `~/.local/bin`.
- Installs user-side probes and the isolated USB test helper to `~/.local/libexec`.
- Installs nftables, redsocks, dnscrypt-proxy, and systemd configuration
  under `/etc`, including a NetworkManager dispatcher and a link monitor timer.
- Uses PolicyKit (`pkexec`) for privileged operations.
- Validates the CLI and USB protocol codec.

The systemd services start on demand. All system installations include the
root-owned connection backend and PolicyKit action definitions. By default,
connection changes require administrator authentication.

## Passwordless connections

To grant your account access and optionally install the tray, run one command.

```bash
./install.sh --passwordless
# Or include the tray
./install.sh --with-tray --passwordless
```

Approve the installation and **log out and back in** so the desktop session
picks up the new `pdanet` group. Check membership with `id -nG`. Run
`pdanet on`, `pdanet restart`, `pdanet off`, `pdanet usb` and `pdanet usb off`
as your regular user. The tray uses the same commands and permissions.

The installer creates the system group if needed, adds the account identified
by PolicyKit and installs a rule for that group. Repeating installation keeps
existing memberships. A normal upgrade without `--passwordless` preserves
prior grants. The option works with `--skip-packages`. It requires a system
installation, so it cannot be combined with `--skip-system`.

### Security model

- Grant membership only to trusted users. **Every member**, including any
  existing members, can change machine-wide routing and DNS and disconnect
  another user's session. This permission also applies outside the desktop.
  An administrator can revoke it with `sudo gpasswd -d USER pdanet`. End the
  affected user's sessions to refresh membership.
- The passwordless group rule grants only `org.pdanet.cli.connect` and
  `org.pdanet.cli.disconnect`. Both actions bind to
  `/usr/local/libexec/pdanet-privileged` and a specific first argument.
  Other users follow the administrator authentication policy. Installation,
  removal, package changes and group management require separate administrative
  approval. Review the checkout before granting that approval.
- The helper accepts fixed operations, UUIDs and restricted ADB serials. It uses a
  clean environment, system executable search paths and root-owned modules
  under `/usr/local/libexec/pdanet/`. It rejects unsafe permissions and
  symlinks on protected files. The privileged USB bridge runs with isolated
  Python imports. ADB runs under an unprivileged UID. The backend ignores
  caller-supplied helper, interface, proxy and interpreter settings.
- Status, logs, connection tests and USB device selection stay in the user
  session. No persistent privilege broker or sudoers entry is installed.

## Automatic connection and cleanup

**Auto-connect is off by default.** Join the phone's Wi-Fi Direct network,
then choose **Auto-connect this Wi-Fi** in the tray or run the following commands.

```bash
pdanet autoconnect on
pdanet autoconnect status
pdanet autoconnect list
```

Changing a trusted profile requires administrative approval through
`org.pdanet.cli.configure`, including for members of the `pdanet` group.
The setting is system-wide. Enable it only for a trusted NetworkManager
profile. The toggle applies to the Wi-Fi profile on the default IPv4 route.
It is unavailable without NetworkManager and `nmcli`. Manual connections
and automatic cleanup work independently of NetworkManager.

On the next Wi-Fi activation, the dispatcher queues a systemd job. The
backend rechecks the active profile UUID and phone proxy before connecting.
It never switches away from an active USB tunnel. A manual disconnect stays
in effect until you connect again or NetworkManager activates the profile
again. Run `pdanet autoconnect off` to forget the current profile, or
`pdanet autoconnect off UUID` to forget a listed profile while away from it.
Changing the preference leaves the current connection alone.

### Automatic USB connection

Connect the phone manually once with **Connect via USB** or `pdanet usb`.
While connected, select **Auto-connect this USB device** in the tray or run
`pdanet usb autoconnect on`. Approve the administrator prompt. You can manage
the preference without the tray.

```bash
pdanet usb autoconnect status
pdanet usb autoconnect list
pdanet usb autoconnect off          # Forget the active phone
pdanet usb autoconnect off SERIAL   # Forget a listed phone while unplugged
```

On the next USB attachment, udev starts a systemd job. It checks the
physical USB serial against the saved list, then waits about 20 seconds
at most under normal ADB response times for authorization and the PdaNet
service. The first retries come after 0.25, 0.5 and 1 second, then every
two seconds. Keep USB debugging and **USB Tether** enabled. If the phone takes
longer, connect manually or replug it. Manual disconnect stays in effect
until the next USB attachment. Auto-connect leaves active PdaNet Wi-Fi
and other phones alone. It works with the tray closed.

This machine-wide preference stores the serial and enrolling user's UID
in `/etc/pdanet-usb-autoconnect`. ADB runs as that user. Only enroll trusted
phones. USB serials can be spoofed. Remove entries before deleting the
corresponding user account. Devices need a stable serial matching ADB and
a USB debugging interface recognized by udev. Wireless ADB does not trigger
auto-connect.

### Link cleanup

While tethering, `pdanet-watch.timer` checks the local phone link about every
five seconds. A lost link enters **Reconnecting** for a 15-second grace
period measured from detection. If the same Wi-Fi link returns, the backend
reapplies PdaNet DNS. If the link stays down, it removes PdaNet's proxy or
USB configuration and stops the timer. Switching to a different Wi-Fi UUID
on the same interface triggers cleanup as soon as detected. For an unenrolled phone,
restart a lost USB tunnel with `pdanet usb`. The tray reports changes
when running. Cleanup also works with the tray closed.

## Connection health and recovery

```bash
pdanet status --health
pdanet status --json --health
pdanet doctor
pdanet repair
```

- The tray checks the phone link every five seconds. On a working link it
  also sends a small HTTPS HEAD request to `https://example.com` about once
  a minute. If the check fails, the tray retries on the next two five-second
  polls. During startup you may see **Checking internet…** while DNS settles.
  After three consecutive failures it shows **No internet** and retries about
  every ten seconds until the first success. Blocking that site can cause a
  false alarm. Internet failure alone never triggers cleanup. The CLI's
  `--health` option reports the result of a single check immediately.
- USB setup verifies IPv4 DNS on the tunnel. If the first lookup fails or
  takes over two seconds, PdaNet retries with a different name for up to
  13 seconds. If both fail, PdaNet rolls back the USB connection.
- `pdanet doctor` checks installed commands, permissions, system files,
  service state and NetworkManager availability without elevation. It exits
  nonzero for detected faults. Missing optional auto-connect support and
  normal authenticated operation are informational.
- `pdanet repair` uses the disconnect authorization to clear stale PdaNet
  services, firewall, DNS and recorded USB state. It refuses to tear down
  a working link. Use `pdanet off` for an intentional disconnect. If files
  have unsafe ownership or permissions, reinstall from a trusted checkout.
- View monitor and dispatcher results with `pdanet logs`. The systemd
  jobs use the root-owned helper directly. They need no desktop session
  and leave no monitoring daemon running.

## Optional system tray

Run the installer as your regular desktop user. A plain `./install.sh` keeps
the CLI independent of GTK. To add the tray to a new or existing installation,
run

```bash
./install.sh --with-tray
~/.local/bin/pdanet-tray
```

Running `pdanet-tray` in a terminal returns the prompt automatically. You can
close the terminal and the tray keeps running. Use `pdanet-tray --foreground`
to keep it attached and see diagnostic messages.

You can also launch **PdaNet Tray** from the desktop application menu. The
indicator targets Xfce/Xubuntu with the Status Tray panel plugin. Other
desktops with AppIndicator or StatusNotifier support, such as KDE Plasma,
can host it. GNOME may need an AppIndicator extension. Use a desktop session
with D-Bus, a PolicyKit authentication agent and a notification service.
Only one instance runs per session. The tray refuses to run as root.

![PdaNet tray menu with Wi-Fi connected in the Greybird dark theme](docs/tray.png)

- Join the phone's Wi-Fi Direct network before choosing **Connect via Wi-Fi**.
  For **Connect via USB**, enable USB debugging and USB Tether on the phone and
  authorize ADB. With multiple devices, select one in the CLI as described below.
- The indicator shows the connection mode and changes icon while connecting,
  connected, disconnecting, disconnected or in error. Disconnect before
  changing modes. The tray invokes the adjacent CLI, which requests PolicyKit
  authorization for connection changes.
- **Test connection** runs the CLI's DNS and HTTPS checks on the active
  connection. **View logs** displays the USB helper log in USB mode and the
  service journal otherwise. Journal access depends on your user permissions.
- **Start at login** adds or removes a per-user XDG autostart entry. It starts
  only the indicator. **Quit tray** leaves tethering active.
- Every five seconds the tray reads `pdanet status --json`, including changes
  made from a terminal. USB auto-connect also triggers a refresh when setup
  starts and ends, so the tray can show **Connecting USB…** while Android
  initializes. The result is one object such as
  `{"state":"connected","mode":"wifi"}`. State is `connecting` (automatic USB setup), `connected`, `disconnected`,
  `reconnecting` or `error`. Mode is `wifi`, `usb` or `null` when no mode is identified.
  Add `--details` for `wifi_uuid`, `autoconnect`, `usb_serial` and `usb_autoconnect`.
  An unavailable identifier is empty and its corresponding preference is null.
  Add `--health` instead to include the same details and allow the extra
  state `no-internet`. The default JSON status performs no Internet probe.

If an upgrade reports `Unsafe PdaNet path: /run/pdanet.lock`, quit the tray
and rerun `./install.sh --with-tray` from the updated checkout. The installer
repairs known legacy permissions on root-owned runtime files and preserves
the lock. Start the tray again. Existing passwordless access is preserved.

## Removal

Run `./uninstall.sh` as the installing user from this checkout. It requests
PolicyKit authorization to disconnect PdaNet and remove its systemd units,
configuration, backend, PolicyKit actions, group rule, trusted UUID and USB
lists, udev rule, dispatcher and timer. It also removes the
user executables, launcher and autostart entry. Shared packages and group
memberships stay intact. The group confers no PdaNet permissions after removal.
Reinstalling the group rule restores access for all remaining members. If you changed the install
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

For `--passwordless`, the installer also checks for `shadow-utils` on Fedora,
`passwd` on Debian/Ubuntu or `shadow` on Arch. PolicyKit 0.105 uses the legacy
local authority file. Modern versions use a JavaScript rule.

The optional tray prefers AyatanaAppIndicatorGlib 2.0. It exports a GIO menu
and a compatible D-Bus menu for Xfce. Where the new binding is unavailable,
the installer uses the older GTK indicator package, which may log a deprecation
warning at startup.

| Distribution | Tray packages with GLib | Older indicator fallback |
| --- | --- | --- |
| Fedora | `python3-gobject gtk3 libayatana-appindicator-glib libdbusmenu-gtk3` | `libayatana-appindicator-gtk3` |
| Debian / Ubuntu | `python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicatorglib-2.0 gir1.2-dbusmenu-gtk3-0.4` | `gir1.2-ayatanaappindicator3-0.1` |
| Arch | `python-gobject gtk3 libayatana-appindicator-glib libdbusmenu-gtk3` | `libayatana-appindicator` |

The main components are ADB for the USB transport, Python for the USB
tunnel helper, iproute and nftables for routing, redsocks for Wi-Fi proxy
mode, dnscrypt-proxy for encrypted DNS in both modes, systemd/resolvectl for
service and DNS management, and PolicyKit for privileged installation. Curl and the
standard shell utilities are used for connection checks and lifecycle
management.

For a user-only development installation, run the following command. Connection
changes require an existing system backend.

```bash
./install.sh --skip-packages --skip-system
```

## How it connects

In Wi-Fi Direct mode, the computer joins the network created by the PdaNet
phone app. The backend sends TCP traffic to the phone's HTTP proxy at
`192.168.49.1:8000`: nftables redirects local TCP connections into
redsocks, while dnscrypt-proxy supplies DNS. The phone then makes the
outbound Internet connections on the computer's behalf.

In USB mode, ADB forwards a dynamically selected localhost port to the
PdaNet service listening on the phone. The USB helper performs PdaNet's
binary handshake, creates the `pdanet0` TUN interface at `10.1.19.2`, and
encapsulates raw IPv4 packets into PdaNet frames. The backend installs routes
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
python3 -m unittest discover -s tests
```

The policy rule test uses Node.js when available. Tests use simulated group
membership and stubbed networking. To validate a deployment, check both a
member and a nonmember account on a disposable host. Confirm that connection
changes prompt only the nonmember, that installation still prompts, and that
both Wi-Fi and USB disconnect cleanly. With a trusted phone, test replugging
both before and after automatic cleanup. Check that manual disconnect leaves
the phone disconnected while the cable stays plugged in.

## Files

- `bin/pdanet` handles user commands and device selection
- `libexec/pdanet-privileged` validates authorized operations
- `libexec/pdanet-network` manages Wi-Fi and USB connections
- `libexec/pdanet-common` holds shared probes and constants
- `system/manage.py` installs and removes system files with administrator approval
- `system/polkit` contains the action definitions and group rules
- `bin/pdanet-tray` runs the optional desktop indicator
- `uninstall.sh` removes the installation
- `libexec/pdanet-usb-helper`: Linux TUN to PdaNet protocol bridge
- `system/etc`: nftables, redsocks, dnscrypt-proxy, and systemd files
- `install.sh`: dependency and file installer
