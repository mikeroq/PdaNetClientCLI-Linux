"""Exercise real scripts with system destinations and external tools sandboxed."""
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
HELPER = "/usr/local/libexec/pdanet-privileged"


class PolicyTests(unittest.TestCase):
    def test_actions(self):
        actions = ET.parse(ROOT / "system/polkit/org.pdanet.cli.policy").findall("action")
        self.assertEqual(len(actions), 3)
        for action in actions:
            op = action.get("id").split(".")[-1]
            self.assertIn(op, ("connect", "disconnect", "configure"))
            self.assertEqual([d.text for d in action.find("defaults")], ["auth_admin"] * 3)
            self.assertEqual({a.get("key"): a.text for a in action.findall("annotate")}, {
                "org.freedesktop.policykit.exec.path": HELPER,
                "org.freedesktop.policykit.exec.argv1": op,
            })

    @unittest.skipUnless(shutil.which("node"), "Node is only needed to evaluate the JS rule")
    def test_group_rule(self):
        subprocess.run(["node", "-e", """
const assert = require('assert');
let rule;
global.polkit = {addRule: f => rule = f, Result: {YES: 'yes'}};
require('./system/polkit/49-pdanet-cli.rules');
function check(id, group, program='/usr/local/libexec/pdanet-privileged', user='root') {
    return rule({id, lookup: key => ({program, user})[key]},
                {isInGroup: name => name === group});
}
for (const id of ['org.pdanet.cli.connect', 'org.pdanet.cli.disconnect']) {
    assert.strictEqual(check(id, 'pdanet'), 'yes');
    assert.strictEqual(check(id, 'users'), undefined);
    assert.strictEqual(check(id, 'pdanet', '/bin/bash'), undefined);
    assert.strictEqual(check(id, 'pdanet', undefined, 'other'), undefined);
}
for (const id of ['org.freedesktop.policykit.exec', 'org.pdanet.cli.configure']) {
    assert.strictEqual(check(id, 'pdanet'), undefined);
}
"""], check=True, cwd=ROOT)


@unittest.skipIf(os.getuid() == 0, "Run the sandbox as a regular user")
class BackendTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.stubs = self.base / "stubs"
        self.stubs.mkdir()
        self.trace = self.base / "trace"
        self.trace.touch()
        self.helper = self.base / HELPER[1:]
        (self.base / "run").mkdir(mode=0o755)
        self.env = dict(os.environ, PKEXEC_UID=str(os.getuid()))
        shutil.copytree(ROOT / "system", self.base / "system")
        shutil.copytree(ROOT / "libexec", self.base / "libexec")
        self.manager = self.base / "system/manage.py"
        # Modify temporary copies, never add a test path override to the real helper.
        self.dispatcher = self.base / "etc/NetworkManager/dispatcher.d/90-pdanet"
        self.cli = self.base / "pdanet"
        shutil.copy(ROOT / "bin/pdanet", self.cli)
        for file in [self.manager, self.cli, self.base / "system/etc/NetworkManager/dispatcher.d/90-pdanet",
                     *self.base.glob("libexec/pdanet-*")]:
            data = file.read_text()
            for prefix in ("/usr/local", "/usr/share", "/etc", "/run", "/sys/bus/usb/devices"):
                data = data.replace(prefix, str(self.base) + prefix)
            data = data.replace("system" + str(self.base) + "/etc", "system/etc")
            data = data.replace("/usr/sbin:/usr/bin:/sbin:/bin", f"{self.stubs}:/usr/bin:/bin")
            if file != self.cli:
                data = data.replace("EUID == 0", f"EUID == {os.getuid()}")
            data = data.replace("os.geteuid() != 0", f"os.geteuid() != {os.getuid()}")
            data = data.replace('stat -c %u -- "$path") != 0', f'stat -c %u -- "$path") != {os.getuid()}')
            data = data.replace("info.st_gid != 0", f"info.st_gid != {os.getgid()}")
            data = data.replace("info.st_uid != 0", f"info.st_uid != {os.getuid()}")
            data = data.replace("reversed((directory, *directory.parents))",
                                "reversed([d for d in (directory, *directory.parents) if PROJECT in d.parents])")
            data = data.replace("os.fchown(fd, 0, 0)", "pass")
            file.write_text(data)
        for name in ("systemctl", "resolvectl", "ip", "nft", "logger", "timeout",
                     "dnscrypt-proxy", "redsocks", "ss", "setpriv", "groupadd", "usermod", "udevadm", "adb"):
            self.stub(name)
        self.stub("timeout", 'if [[ $2 == setpriv ]]; then shift; exec "$@"; fi')
        self.stub("nmcli")
        self.stub("systemctl", 'if [[ $1 == is-active ]]; then exit 3; fi')
        self.stub("ip", 'if [[ $1 == -4 ]]; then echo "default via 1.2.3.4 dev wlan0"; fi')
        self.stub("ss", 'echo "LISTEN 0 1 localhost:5300"; echo "LISTEN 0 1 localhost:12345"')
        self.manage("install")

    def stub(self, name, body=""):
        path = self.stubs / name
        path.write_text(f'#!/bin/bash\necho "{name} $*" >> {self.trace}\n{body}\n')
        path.chmod(0o755)

    def manage(self, op):
        subprocess.run(["python3", "-IS", self.manager, op], env=self.env,
                       check=True)

    def call(self, *args, status=0):
        proc = subprocess.run([self.helper, *args], env=self.env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, status, proc.stderr)

    def test_unprivileged_entry(self):
        result = subprocess.run([ROOT / "libexec/pdanet-privileged", "connect", "wifi"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("PolicyKit authorization", result.stderr)

    def test_invalid(self):
        for args in [(), ("configure",), ("connect",), ("connect", "wifi", "extra"),
                     ("disconnect", "usb", "extra"), ("connect", "usb", "-option"),
                     ("connect", "usb", "phone;id"), ("connect", "usb", "../test")]:
            self.call(*args, status=2)
        self.assertNotIn("systemctl start", self.trace.read_text())

    def test_environment_and_lock(self):
        poison = self.base / "poison"
        poison.write_text("exit 88")
        self.env.update(BASH_ENV=str(poison), PATH="/missing", PYTHONPATH=str(self.base),
                        PDANET_USB_HELPER=str(poison), PDANET_IFACE="other",
                        PDANET_PROXY_HOST="invalid", PDANET_DNS_PORT="1")
        self.call("connect", "wifi")
        self.assertIn("resolvectl dns wlan0 127.0.0.1:5300", self.trace.read_text())
        with (self.base / "run/pdanet.lock").open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.call("disconnect", "all", status=1)
        self.call("disconnect", "all")
        self.assertIn("resolvectl revert wlan0", self.trace.read_text())

    def test_rollback(self):
        self.stub("nft", 'if [[ $1 == -f ]]; then exit 1; fi')
        self.call("connect", "wifi", status=1)
        self.assertFalse((self.base / "run/pdanet-tproxy").exists())
        self.assertIn("systemctl stop pdanet-dnscrypt.service", self.trace.read_text())
        self.stub("ip", "exit 1")
        self.stub("setpriv", '''case "$*" in
          *"shell ss"*) echo "LISTEN 0 1 localhost:8739" ;;
          *"forward tcp:0"*) echo 999999 ;;
        esac''')
        self.call("connect", "usb", "phone", status=1)
        self.assertFalse((self.base / "run/pdanet-usb").exists())
        self.assertIn(f"setpriv --reuid={os.getuid()}", self.trace.read_text())

    def test_upgrade_legacy_wifi(self):
        self.call("connect", "wifi")
        lock = self.base / "run/pdanet.lock"
        state = self.base / "run/pdanet-tproxy"
        interface = state / "interface"
        inode = lock.stat().st_ino
        lock.chmod(0o664)
        state.chmod(0o775)
        interface.chmod(0o664)
        self.call("disconnect", "all", status=1)
        self.manage("install")
        self.assertEqual(inode, lock.stat().st_ino)
        for path in (lock, state, interface):
            self.assertFalse(path.stat().st_mode & 0o022)
        self.call("disconnect", "all")
        self.assertFalse(state.exists())

    def test_legacy_migration_rejects_links(self):
        lock = self.base / "run/pdanet.lock"
        target = self.base / "unrelated"
        target.touch()
        target.chmod(0o664)
        lock.unlink()
        lock.symlink_to(target)
        result = subprocess.run(["python3", "-IS", self.manager, "install"], env=self.env,
                                text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unsafe PdaNet state", result.stderr)
        self.assertEqual(target.stat().st_mode & 0o777, 0o664)

    def test_untrusted_files(self):
        for filename in ("etc/nftables-pdanet.nft", "usr/local/libexec/pdanet/pdanet-common",
                         "usr/local/libexec/pdanet/pdanet-usb-helper"):
            target = self.base / filename
            target.chmod(0o666)
            self.call("connect", "wifi", status=1)
            target.chmod(0o644)
        (self.base / "run/pdanet-tproxy").symlink_to(self.base)
        self.call("connect", "wifi", status=1)

    def test_passwordless_reinstall(self):
        # Simulate NSS and the group database. Both admin commands are stubs.
        fake = """
def lookup(name):
    if "groupadd --system pdanet" not in (PROJECT / "trace").read_text():
        raise KeyError
    return grp.struct_group(("pdanet", "x", 4567, []))

grp.getgrnam = lookup
os.getgrouplist = lambda user, gid: [4567] if "usermod" in (PROJECT / "trace").read_text() else []
"""
        self.manager.write_text(self.manager.read_text().replace("def main():", fake + "\ndef main():"))
        self.stub("pkaction", 'echo "pkaction version 127"')
        rule = self.base / "usr/share/polkit-1/rules.d/49-pdanet-cli.rules"
        self.assertFalse(rule.exists())
        self.manage("passwordless")
        self.manage("passwordless")
        trace = self.trace.read_text()
        self.assertEqual(trace.count("groupadd --system pdanet"), 1)
        self.assertEqual(trace.count("usermod -aG pdanet --"), 1)
        self.assertTrue(rule.is_file())
        self.assertEqual(rule.stat().st_mode & 0o777, 0o644)
        self.manage("remove")
        self.assertFalse(rule.exists())
        self.stub("pkaction", 'echo "pkaction version 0.105"')
        self.manage("passwordless")
        legacy = self.base / "etc/polkit-1/localauthority/50-local.d/49-pdanet-cli.pkla"
        self.assertTrue(legacy.is_file())
        self.manage("remove")
        self.assertFalse(legacy.exists())

    def usb_fixture(self):
        marker = self.base / "interface"
        bridge = self.helper.parent / "pdanet/pdanet-usb-helper"
        bridge.write_text(f"""import sys, time
assert sys.flags.isolated and sys.flags.no_site
assert sys.argv[1:] == ['--connect', '127.0.0.1:4567', '--tun', 'pdanet0']
open('{marker}', 'w').close()
time.sleep(10)
""")
        delay = self.base / "delay"
        self.stub("setpriv", f'''case "$*" in
          *"get-state"*) if [[ -e {delay} ]]; then rm {delay}; echo offline; else echo device; fi ;;
          *"shell ss"*) echo "LISTEN 0 1 localhost:8739" ;;
          *"forward tcp:0"*) echo 4567 ;;
        esac''')
        self.stub("ip", f'if [[ $1 == link && $2 == show ]]; then test -f {marker}; fi')
        self.env.update(PDANET_USB_HELPER="/missing", PDANET_USB_IFACE="unsafe")
        return marker

    def test_usb_cycle(self):
        marker = self.usb_fixture()
        self.call("connect", "usb", "phone")
        self.assertTrue(marker.exists())
        self.call("disconnect", "usb")
        self.assertFalse((self.base / "run/pdanet-usb").exists())
        trace = self.trace.read_text()
        self.assertIn("adb -s phone forward --remove tcp:4567", trace)
        self.assertNotIn("query example.org", trace)
        self.assertIn("resolvectl revert pdanet0", trace)
        self.assertIn("ip -6 route del unreachable ::/1 metric 5", trace)

    def maintain(self, *args):
        env = self.env.copy()
        env.pop("PKEXEC_UID")
        result = subprocess.run([self.helper, "maintain", *args], env=env, text=True,
                                capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def usb_device(self):
        device = self.base / "sys/bus/usb/devices/1-2.3"
        device.mkdir(parents=True)
        (device / "serial").write_text("phone\n")
        (device / "devnum").write_text("4\n")
        return device

    def test_usb_autoconnect(self):
        marker = self.usb_fixture()
        device = self.usb_device()
        trust = self.base / "etc/pdanet-usb-autoconnect"
        event = ("usb-auto", "/sys/devices/usb1/1-2.3")
        self.call("maintain", *event, status=2)
        self.call("configure", "usb-on", "../phone", status=2)
        self.call("configure", "usb-on", "phone", status=1)
        self.maintain(*event)
        self.assertNotIn("get-state", self.trace.read_text())
        self.call("connect", "usb", "phone")
        self.call("configure", "usb-on", "other", status=1)
        for _ in range(2):
            self.call("configure", "usb-on", "phone")
        self.assertEqual(trust.read_text(), f"phone {os.getuid()}\n")
        self.call("disconnect", "usb")
        marker.unlink()
        self.maintain(*event)
        self.assertFalse(marker.exists())
        (device / "devnum").write_text("5")
        wifi = self.base / "run/pdanet-tproxy"
        wifi.mkdir(mode=0o755)
        self.maintain(*event)
        self.assertFalse(marker.exists())
        wifi.rmdir()
        self.stub("sleep", 'if [[ $1 != 2 ]]; then exec /bin/sleep "$@"; fi')
        (self.base / "delay").touch()
        self.maintain(*event)
        self.assertIn("sleep 0.25", self.trace.read_text())
        self.assertFalse(list(self.base.glob("run/pdanet-usb-connecting.*")))
        self.assertTrue(marker.exists())
        self.assertIn(f"--reuid={os.getuid()}", self.trace.read_text())
        # Reattach before the previous tunnel has been cleaned up.
        pid = self.base / "run/pdanet-usb/helper-pid"
        old = pid.read_text()
        (device / "devnum").write_text("6")
        marker.unlink()
        self.maintain(*event)
        self.assertNotEqual(pid.read_text(), old)
        self.assertTrue(marker.exists())
        self.call("disconnect", "usb")
        (device / "serial").unlink()
        self.call("configure", "usb-off", "phone")
        self.assertFalse(trust.exists())

    def test_usb_dns_retry_and_rollback(self):
        marker = self.usb_fixture()
        self.stub("timeout", '''
          if [[ $2 == setpriv ]]; then shift; exec "$@"; fi
          if [[ $1 == 2 ]]; then exit 124; fi
        ''')
        self.call("connect", "usb", "phone")
        trace = self.trace.read_text()
        self.assertIn("timeout 2 resolvectl -4 -i pdanet0 query example.com", trace)
        self.assertIn("timeout 13 resolvectl -4 -i pdanet0 query example.org", trace)
        self.call("disconnect", "usb")
        marker.unlink()
        self.stub("timeout", 'if [[ $2 == setpriv ]]; then shift; exec "$@"; fi; exit 124')
        self.call("connect", "usb", "phone", status=1)
        self.assertFalse((self.base / "run/pdanet-usb").exists())
        self.assertEqual(self.trace.read_text().count("resolvectl revert pdanet0"), 2)

    def test_usb_not_ready(self):
        device = self.usb_device()
        trust = self.base / "etc/pdanet-usb-autoconnect"
        trust.write_text(f"phone {os.getuid()}\n")
        trust.chmod(0o644)
        self.stub("sleep")
        event = ("usb-auto", "/sys/devices/usb1/1-2.3")
        self.stub("setpriv", "echo unauthorized")
        self.maintain(*event)
        self.assertEqual(self.trace.read_text().count("sleep 2"), 9)
        self.assertFalse(list(self.base.glob("run/pdanet-usb-connecting.*")))
        self.assertNotIn("shell ss", self.trace.read_text())
        self.stub("setpriv", 'if [[ $* == *get-state ]]; then echo device; fi')
        self.maintain(*event)
        self.assertIn("shell ss", self.trace.read_text())
        self.assertNotIn("forward tcp", self.trace.read_text())
        self.assertFalse((self.base / "run/pdanet-usb").exists())
        trust.chmod(0o666)
        self.call("connect", "usb", "phone", status=1)

    def test_wifi_grace(self):
        self.call("connect", "wifi")
        self.assertIn("systemctl start pdanet-watch.timer", self.trace.read_text())
        lost = self.base / "run/pdanet-tproxy/lost"
        self.stub("timeout", "exit 1")
        self.maintain("watch")
        self.assertTrue(lost.exists())
        self.maintain("watch")
        self.assertTrue(lost.exists())
        self.stub("timeout")
        self.maintain("watch")
        self.assertFalse(lost.exists())
        self.assertEqual(self.trace.read_text().count("resolvectl dns wlan0"), 2)
        self.stub("timeout", "exit 1")
        lost.write_text("0\n")
        lost.chmod(0o644)
        self.maintain("watch")
        self.assertFalse(lost.parent.exists())
        self.assertIn("systemctl stop pdanet-watch.timer", self.trace.read_text())
        self.assertIn("resolvectl revert wlan0", self.trace.read_text())

    def test_usb_lost(self):
        directory = self.base / "run/pdanet-usb"
        directory.mkdir(mode=0o755)
        (directory / "serial").write_text("phone")
        (directory / "adb-uid").write_text(str(os.getuid()))
        (directory / "local-port").write_text("4567")
        for item in directory.iterdir():
            item.chmod(0o644)
        self.maintain("watch")
        self.assertTrue((directory / "lost").is_file())
        (directory / "lost").write_text("0")
        self.maintain("watch")
        self.assertFalse(directory.exists())
        self.assertNotIn("ip link del", self.trace.read_text())
        self.assertNotIn("resolvectl revert pdanet0", self.trace.read_text())
        self.assertIn("adb -s phone forward --remove tcp:4567", self.trace.read_text())

    def test_doctor(self):
        env = dict(self.env, PDANET_INSTALL_LIBEXEC_DIR=str(self.base / "libexec"),
                   PATH=f"{self.stubs}:/usr/sbin:/usr/bin:/bin")
        self.stub("systemctl", 'if [[ $2 != --quiet ]]; then echo inactive; fi')
        for name in ("curl", "pkexec"):
            self.stub(name)
        result = subprocess.run([self.cli, "doctor"], env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.helper.chmod(0o777)
        result = subprocess.run([self.cli, "doctor"], env=env, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsafe", result.stderr)
        self.assertNotIn("pkexec ", self.trace.read_text())

    def test_dispatcher(self):
        uuid = "11111111-1111-1111-1111-111111111111"
        profiles = self.base / "etc/pdanet-autoconnect"
        profiles.write_text(uuid + "\n")
        for candidate in ("untrusted", "22222222-2222-2222-2222-222222222222", uuid):
            subprocess.run([self.dispatcher, "wlan0", "up"], check=True,
                           env=dict(self.env, CONNECTION_UUID=candidate))
        self.assertEqual(self.trace.read_text().count("systemctl --no-block start"), 1)
        self.assertIn("pdanet-auto@" + uuid + ".service", self.trace.read_text())
        state = self.base / "run/pdanet-tproxy"
        state.mkdir()
        (state / "interface").write_text("wlan0\n")
        for iface in ("eth0", "wlan0"):
            subprocess.run([self.dispatcher, iface, "down"], check=True)
        self.assertEqual(self.trace.read_text().count("start pdanet-watch.service"), 1)

    def test_trusted_profile(self):
        uuid = "11111111-1111-1111-1111-111111111111"
        other = "22222222-2222-2222-2222-222222222222"
        self.stub("nmcli", f'echo "{uuid}:802-11-wireless:wlan0"')
        self.call("maintain", "auto", uuid, status=2)
        self.call("configure", "on", "../profile", status=2)
        self.call("configure", "on", other, status=1)
        self.maintain("auto", uuid)
        state = self.base / "run/pdanet-tproxy"
        self.assertFalse(state.exists())
        self.call("configure", "on", uuid)
        self.call("configure", "on", uuid)
        profiles = self.base / "etc/pdanet-autoconnect"
        self.assertEqual(profiles.read_text(), uuid + "\n")
        self.maintain("auto", other)
        self.assertFalse(state.exists())
        self.maintain("auto", uuid)
        self.assertEqual((state / "uuid").read_text().strip(), uuid)
        self.stub("nmcli", f'echo "{other}:802-11-wireless:wlan0"')
        self.maintain("watch")
        self.assertFalse(state.exists())
        self.assertNotIn("resolvectl revert wlan0", self.trace.read_text())
        self.maintain("auto", uuid)
        self.assertFalse(state.exists())
        self.call("configure", "off", uuid)
        self.assertEqual(profiles.read_text(), "")
        self.manage("remove")
        self.assertFalse(profiles.exists())

    def test_repair(self):
        self.call("connect", "wifi")
        self.stub("systemctl", '[[ "$*" != *usb* ]]')
        self.call("disconnect", "repair", status=1)
        self.assertTrue((self.base / "run/pdanet-tproxy").exists())
        self.stub("systemctl", 'if [[ $1 == is-active ]]; then exit 3; fi')
        self.stub("resolvectl", 'if [[ $1 == dns ]]; then echo "Link 1 (wlan0): 127.0.0.1:5300"; fi')
        self.stub("nft", '[[ $1 != list ]]')
        self.call("disconnect", "repair")
        self.assertFalse((self.base / "run/pdanet-tproxy").exists())
        self.call("disconnect", "repair")
        self.assertEqual(self.trace.read_text().count("resolvectl revert wlan0"), 1)
        self.call("connect", "wifi")
        self.stub("resolvectl", 'echo "Link 1 (wlan0): 192.168.1.1"')
        self.call("disconnect", "repair")
        self.assertEqual(self.trace.read_text().count("resolvectl revert wlan0"), 1)

    @unittest.skipUnless(shutil.which("udevadm"), "Requires udevadm test")
    def test_usb_device_stays_tagged(self):
        help_text = subprocess.check_output(["udevadm", "test", "--help"], text=True)
        hub = next(Path("/sys/bus/usb/devices").glob("usb*"), None)
        if hub is None or "--extra-rules-dir" not in help_text:
            self.skipTest("Requires a USB root hub and support for extra test rules")
        # Simulate an Android interface on a hub in udevadm's unprivileged
        # test run. No phone, installed preference or actual event is needed.
        rules = self.base / "etc/udev/rules.d"
        (rules / "89-pdanet-mock.rules").write_text('ENV{ID_USB_INTERFACES}=":ff4201:"\n')
        rule = rules / "90-pdanet-usb.rules"
        trust = self.base / "etc/pdanet-usb-autoconnect"
        rule.write_text(rule.read_text().replace("/etc/pdanet-usb-autoconnect", str(trust)))
        trust.touch()
        for event in ("add", "bind", "change"):
            with self.subTest(event=event):
                output = subprocess.check_output(
                    ["udevadm", "test", "-D", rules, "-a", event, hub],
                    text=True, stderr=subprocess.STDOUT)
                properties = dict(line.strip().split("=", 1) for line in output.splitlines()
                                  if "=" in line)
                self.assertIn("systemd", properties["CURRENT_TAGS"].split(":"))
                self.assertIn("pdanet-usb-auto@.service", properties["SYSTEMD_WANTS"].split())

    def test_reinstall_remove(self):
        self.manage("install")
        self.assertEqual(self.helper.stat().st_mode & 0o777, 0o755)
        rule = self.base / "etc/udev/rules.d/90-pdanet-usb.rules"
        self.assertIn("pdanet-usb-auto@.service", rule.read_text())
        trust = self.base / "etc/pdanet-usb-autoconnect"
        trust.touch(mode=0o644)
        unrelated = self.base / "etc/nftables.conf"
        unrelated.touch()
        self.call("connect", "wifi")
        self.manage("remove")
        self.manage("remove")
        self.assertTrue(unrelated.exists())
        self.assertFalse(rule.exists())
        self.assertFalse(trust.exists())
        self.assertFalse(self.helper.exists())
        self.assertFalse((self.base / "run/pdanet.lock").exists())
        self.assertEqual(list(self.base.glob("etc/systemd/system/pdanet-*")), [])
        self.assertFalse((self.base / "run/pdanet-tproxy").exists())
        self.assertIn("systemctl disable --now pdanet-redsocks.service", self.trace.read_text())
        self.assertEqual(list(self.base.glob("usr/share/polkit-1/actions/*")), [])


if __name__ == "__main__":
    unittest.main()
