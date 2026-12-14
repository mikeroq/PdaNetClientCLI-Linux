import importlib.machinery
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

# The controller and command runner can be tested without a graphical session.
loader = importlib.machinery.SourceFileLoader(
    "tray", str(Path(__file__).resolve().parents[1] / "bin/pdanet-tray"))
tray = importlib.util.module_from_spec(importlib.util.spec_from_loader("tray", loader))
loader.exec_module(tray)


class TrayTests(unittest.TestCase):
    def test_usb_preference(self):
        self.poll('{"state":"connected","mode":"usb","usb_serial":"phone","usb_autoconnect":false}')
        self.tray.usb_auto.get_state.return_value.get_boolean.return_value = False
        self.tray.start("usb-auto")
        self.complete(("usb", "autoconnect", "on", "phone"), "")
        self.poll('{"state":"disconnected","mode":null}')
        self.tray.start("usb-auto")
        self.assertFalse(self.queue)

    def setUp(self):
        self.tray = tray.Tray.__new__(tray.Tray)
        self.tray.current = None
        self.tray.next_health = 0
        self.tray.health_failures = 0
        self.tray.wifi_uuid = None
        self.tray.auto = Mock()
        self.tray.usb_serial = None
        self.tray.usb_auto = Mock()
        glib = patch.object(tray, "GLib", create=True)
        glib.start()
        self.addCleanup(glib.stop)
        self.tray.generation = 0
        self.tray.busy = self.tray.polling = False
        self.tray.notify = Mock()
        self.tray.render = Mock()
        self.queue = []
        runner = patch.object(tray, "dispatch", lambda *args: self.queue.append(args))
        runner.start()
        self.addCleanup(runner.stop)

    def complete(self, args, output, success=True):
        command, callback = self.queue.pop(0)
        self.assertEqual(command, args)
        callback(success, output)

    def poll(self, data):
        self.tray.refresh()
        self.assertIn(self.queue[0][0][-1], ("--health", "--details"))
        self.complete(("status", "--json", self.queue[0][0][-1]), data)

    def test_status_header(self):
        self.assertEqual(tray.status_label("disconnected", None), "PdaNet · Disconnected")
        self.assertEqual(tray.status_label("connected", "wifi"), "PdaNet · Wi-Fi connected")
        self.assertEqual(tray.status_label("connecting", "usb"), "PdaNet · Connecting USB…")
        self.assertEqual(tray.status_label("error", "wifi"), "PdaNet · Wi-Fi unavailable")
        self.assertIn("USB", tray.status_label("disconnecting", "usb"))

    def test_transitions_and_exclusion(self):
        self.poll('{"state":"disconnected","mode":null}')
        self.tray.notify.assert_not_called()
        self.tray.refresh()
        self.tray.start("usb")
        self.tray.start("wifi")
        self.tray.refresh()
        self.tray.render.assert_called_with("connecting", "usb")
        self.assertEqual(len(self.queue), 2)
        self.complete(("status", "--json", "--health"), "stale")
        self.complete(("usb",), "")
        self.poll('{"state":"connected","mode":"usb"}')
        self.tray.notify.assert_called_once_with("Connected via USB")
        self.tray.start("test")
        self.complete(("test",), "ok")
        self.poll('{"state":"connected","mode":"usb"}')
        self.tray.start("disconnect")
        self.tray.render.assert_called_with("disconnecting", "usb")
        self.complete(("usb", "off"), "")
        self.poll('{"state":"disconnected","mode":null}')
        self.tray.notify.assert_called_with("Disconnected")

    def test_failure_and_external_change(self):
        self.poll('{"state":"disconnected","mode":null}')
        self.tray.start("wifi")
        self.complete(("on",), "Denied", False)
        self.tray.notify.assert_called_with("Denied")
        self.tray.render.assert_called_with("error", None)
        self.poll('{"state":"connected","mode":"wifi"}')
        self.tray.notify.assert_called_with("Connected via Wi-Fi")
        self.tray.start("usb")
        self.assertFalse(self.queue)
        self.tray.start("disconnect")
        self.complete(("off",), "")
        self.poll("bad json")
        self.assertEqual(self.tray.current, ("error", None))
        self.assertEqual(tray.commands(*self.tray.current), {"logs": ("logs",)})
        self.assertEqual(tray.commands("error", "usb")["logs"], ("usb", "logs"))

    @patch.object(tray, "Gio", create=True)
    def test_usb_auto_events(self, gio):
        self.poll('{"state":"disconnected","mode":null}')
        marker = Mock()
        marker.get_basename.return_value = "pdanet-usb-connecting.123"
        events = gio.FileMonitorEvent
        self.tray.refresh()
        self.tray.usb_event(None, marker, None, events.CREATED)
        self.complete(("status", "--json", "--health"), '{"state":"disconnected","mode":null}')
        self.complete(("status", "--json", "--health"), '{"state":"connecting","mode":"usb"}')
        self.tray.render.assert_called_with("connecting", "usb")
        self.assertEqual(tray.commands(*self.tray.current), {"logs": ("usb", "logs")})
        self.tray.notify.assert_not_called()
        self.tray.usb_event(None, marker, None, events.DELETED)
        self.complete(("status", "--json", "--health"), '{"state":"connected","mode":"usb"}')
        self.tray.notify.assert_called_once_with("Connected via USB")

    def test_usb_auto_failure(self):
        self.poll('{"state":"connecting","mode":"usb"}')
        self.poll('{"state":"disconnected","mode":null}')
        self.assertIn("auto-connect failed", self.tray.notify.call_args.args[0])

    def test_slow_dns_after_reconnect(self):
        self.poll('{"state":"disconnected","mode":null}')
        for _ in range(2):
            self.poll('{"state":"no-internet","mode":"wifi"}')
            self.assertEqual(self.tray.current, ("checking", "wifi"))
            self.assertIn("disconnect", tray.commands(*self.tray.current))
            self.tray.notify.assert_not_called()
        self.tray.refresh()
        self.complete(("status", "--json", "--health"), '{"state":"connected","mode":"wifi"}')
        self.tray.notify.assert_called_once_with("Connected via Wi-Fi")

    @patch.object(tray.time, "monotonic")
    def test_connection_health(self, clock):
        clock.return_value = 0
        self.poll('{"state":"connected","mode":"wifi"}')
        clock.return_value = 60
        for _ in range(2):
            self.poll('{"state":"no-internet","mode":"wifi"}')
            self.assertEqual(self.tray.current, ("connected", "wifi"))
        self.tray.notify.assert_not_called()
        self.poll('{"state":"no-internet","mode":"wifi"}')
        self.assertEqual(self.tray.notify.call_count, 1)
        clock.return_value = 65
        self.tray.refresh()
        self.complete(("status", "--json", "--details"), '{"state":"connected","mode":"wifi"}')
        self.assertEqual(self.tray.current, ("no-internet", "wifi"))
        self.assertIn("test", tray.commands(*self.tray.current))
        clock.return_value = 70
        self.tray.refresh()
        self.complete(("status", "--json", "--health"), '{"state":"connected","mode":"wifi"}')
        self.assertEqual(self.tray.current, ("connected", "wifi"))
        self.assertEqual(self.tray.next_health, 130)
        self.poll('{"state":"reconnecting","mode":"wifi"}')
        self.assertIn("disconnect", tray.commands(*self.tray.current))
        self.poll('{"state":"disconnected","mode":null}')
        self.assertIn("automatically", self.tray.notify.call_args.args[0])

    def test_profile_change_resets_failed_checks(self):
        for uuid in ("first", "first", "second"):
            self.poll('{"state":"no-internet","mode":"wifi","autoconnect":true,"wifi_uuid":"%s"}' % uuid)
        self.assertEqual(self.tray.health_failures, 1)
        self.assertEqual(self.tray.current, ("checking", "wifi"))
        self.tray.notify.assert_not_called()

    def test_profile_toggle(self):
        self.poll('{"state":"disconnected","mode":null,"wifi_uuid":"id","autoconnect":false}')
        self.tray.auto.get_state.return_value.get_boolean.return_value = False
        self.tray.start("auto")
        self.complete(("autoconnect", "on", "id"), "")
        self.poll('{"state":"disconnected","mode":null,"wifi_uuid":"id","autoconnect":true}')
        self.tray.auto.get_state.return_value.get_boolean.return_value = True
        self.tray.start("auto")
        self.complete(("autoconnect", "off", "id"), "")

    def test_wifi_unavailable(self):
        self.poll('{"state":"error","mode":"wifi"}')
        self.assertIn("unavailable", self.tray.notify.call_args.args[0])
        self.poll('{"state":"error","mode":"wifi"}')
        self.assertEqual(self.tray.notify.call_count, 1)
        self.tray.start("disconnect")
        self.complete(("off",), "")
        self.poll('{"state":"disconnected","mode":null}')

    @patch.object(tray, "GLib", create=True)
    def test_autostart(self, glib):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "autostart" / "org.pdanet.Tray.desktop"
            with patch.object(tray, "AUTOSTART", path):
                item = Mock()
                item.get_state.return_value.get_boolean.return_value = False
                self.tray.toggle_login(item, None)
                self.assertEqual(path.read_text(), tray.desktop_entry())
                item.get_state.return_value.get_boolean.return_value = True
                self.tray.toggle_login(item, None)
                self.assertFalse(path.exists())

    @patch.object(tray, "Gtk", create=True)
    @patch.object(tray.os, "isatty")
    @patch.object(tray.subprocess, "Popen")
    def test_terminal_launch(self, spawn, isatty, gtk):
        isatty.return_value = False
        self.assertFalse(tray.launch_in_background([]))
        isatty.return_value = True
        for option in ("--foreground", "--help", "--desktop-entry"):
            self.assertFalse(tray.launch_in_background([option]))
        gtk.init_check.return_value = (False, [])
        with self.assertRaises(SystemExit):
            tray.launch_in_background([])
        spawn.assert_not_called()
        gtk.init_check.return_value = (True, [])
        self.assertTrue(tray.launch_in_background([]))
        spawn.assert_called_once_with(
            [tray.sys.executable, str(tray.EXECUTABLE), "--foreground"],
            start_new_session=True, stdin=tray.subprocess.DEVNULL,
            stdout=tray.subprocess.DEVNULL, stderr=tray.subprocess.DEVNULL,
        )

    @patch.object(tray.subprocess, "run")
    def test_invocation(self, run):
        run.return_value = Mock(returncode=0, stdout="output")
        self.assertEqual(tray.run_cli(("on",)), (True, "output"))
        self.assertEqual(run.call_args.args[0], [str(tray.CLI), "on"])
        self.assertNotIn("env", run.call_args.kwargs)
        run.side_effect = FileNotFoundError("missing")
        self.assertEqual(tray.run_cli(("logs",)), (False, "missing"))


if __name__ == "__main__":
    unittest.main()
