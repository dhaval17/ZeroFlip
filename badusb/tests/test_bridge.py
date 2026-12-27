"""Run the real bridge firmware (bridge/code.py) against fake hardware."""
import ast
import io
import os
import re
import sys
import types
import unittest
from unittest import mock

BADUSB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BADUSB)

import blehid  # noqa: E402
import bridgectl  # noqa: E402

CODE = os.path.join(BADUSB, "bridge", "code.py")


class ForbiddenRead(BaseException):
    """Raised if the firmware reads connection_interval, which can hang it.

    Not an Exception, so the firmware's own except clauses cannot swallow it
    and hide the regression.
    """


class Stop(BaseException):
    """Ends the firmware's endless loop; not an Exception, so it gets out."""


class Port:
    connected = True

    def __init__(self, commands):
        self.pending, self.out = commands.encode(), b""

    @property
    def in_waiting(self):
        if not self.pending:
            raise Stop
        return len(self.pending)

    def read(self, n):
        data, self.pending = self.pending[:n], self.pending[n:]
        return data

    def write(self, data):
        self.out += data

    def reset_input_buffer(self):
        pass


class ReportIn:
    usage_page, usage = 1, 6

    def __init__(self):
        self.sent = []

    def send_report(self, report):
        self.sent.append(report)


class ReportOut:
    usage_page, usage, report = 1, 6, b"\x00"


class Connection:
    """A fake connection whose interval the host, not the bridge, settles."""
    paired = True

    def __init__(self, interval=100.0, granted=None, refuse=False):
        self._interval = interval
        self._granted = interval if granted is None else granted
        self._refuse = refuse
        self.asked = []
        name = types.SimpleNamespace(uuid=0x2A00, value=b"LAPTOP")
        self._bleio_connection = types.SimpleNamespace(
            discover_remote_services=lambda uuids: [
                types.SimpleNamespace(characteristics=[name])])

    @property
    def connection_interval(self):
        # Reading this on real hardware waits on the host with no timeout, and
        # hung the bridge outright until the read was taken out.
        raise ForbiddenRead("the firmware must never read connection_interval")

    @connection_interval.setter
    def connection_interval(self, value):
        self.asked.append(value)
        if self._refuse:
            raise RuntimeError("refused")
        self._interval = self._granted

    def disconnect(self):
        pass


def make_radio(conn=None):
    """A fake BLERadio with one paired host connected."""
    conn = conn or Connection()
    adverts, stopped_adverts = [], []
    radio = types.SimpleNamespace(connected=True, connections=[conn],
                                  advertising=False, adverts=adverts,
                                  stopped_adverts=stopped_adverts,
                                  start_advertising=adverts.append,
                                  stop_advertising=lambda:
                                      stopped_adverts.append(True))
    return radio


def scan_entry(address=b"\xff\xee\xdd\xcc\xbb\xaa", kind=0, rssi=-55,
               scan_response=False, data=b"\x02\x01\x06"):
    """A fake _bleio.ScanEntry. address_bytes is least significant first."""
    return types.SimpleNamespace(
        address=types.SimpleNamespace(address_bytes=address, type=kind),
        rssi=rssi, scan_response=scan_response, advertisement_bytes=data)


def run(commands, mode=1, radio=None, erased=None, identity=None,
        entries=None):
    """Feed commands to the firmware; return (lines said, report, boot)."""
    port, report_in, boot = Port(commands), ReportIn(), []
    info = {}
    battery = types.SimpleNamespace(level=None)
    scans, stopped = [], []
    erased = [] if erased is None else erased

    class HIDService:
        protocol_mode = mode
        devices = [report_in, ReportOut()]
        # Like adafruit_ble: assigning sends, reading gives plain bytes.
        boot_keyboard_in = property(lambda s: b"", lambda s, v: boot.append(v))

    radio = radio or make_radio()
    std = "adafruit_ble.services.standard"
    fakes = {
        "_bleio": {"UUID": int, "adapter": types.SimpleNamespace(
            erase_bonding=lambda: erased.append(True),
            start_scan=lambda **kw: (scans.append(kw) or list(entries or [])),
            stop_scan=lambda: stopped.append(True))},
        "usb_cdc": {"data": port},
        "adafruit_ble": {"BLERadio": lambda: radio},
        "adafruit_ble.advertising": {},
        "adafruit_ble.advertising.standard": {
            "ProvideServicesAdvertisement": lambda s: types.SimpleNamespace()},
        "adafruit_ble.services": {},
        std: {"BatteryService": lambda: battery},
        std + ".device_info": {"DeviceInfoService": lambda **k: info.update(k)},
        std + ".hid": {"HIDService": HIDService, "ReportIn": ReportIn,
                       "ReportOut": ReportOut},
    }
    modules = {}
    for key, attrs in fakes.items():
        modules[key] = types.ModuleType(key)
        modules[key].__dict__.update(attrs)
    real_open = open
    def fake_open(path, *a, **k):
        # Stands in for the identity file on CIRCUITPY, which is absent here.
        if path == "/identity.txt":
            if identity is None:
                raise OSError("no such file")
            return io.StringIO(identity)
        return real_open(path, *a, **k)

    with open(CODE) as f, mock.patch.dict(sys.modules, modules):
        source = f.read()
        with mock.patch("builtins.open", fake_open):
            try:
                exec(compile(source, CODE, "exec"), {"__name__": "__main__"})
            except Stop:
                pass
    radio.info = info
    radio.battery = battery
    radio.scans = scans
    radio.stopped = stopped
    return port.out.decode().splitlines(), report_in.sent, boot


class PaceParsingTests(unittest.TestCase):
    """The PACE line is what sets how fast it is safe to type."""

    def test_reads_the_wait_as_the_interval(self):
        got = blehid.parse_pace(
            "PACE med_us=305 max_us=9674 wait_us=9094 waits=4 of 60")
        self.assertAlmostEqual(got["wait_ms"], 9.094)
        self.assertAlmostEqual(got["median_ms"], 0.305)

    def test_no_link_means_nothing_to_measure(self):
        self.assertIsNone(blehid.parse_pace("PACE not connected"))


class FirmwareTests(unittest.TestCase):
    KEY_A = bytes([0, 0, 4, 0, 0, 0, 0, 0])

    def test_report_mode_uses_the_report_characteristic(self):
        said, report, boot = run("R 0000040000000000\n")
        self.assertEqual((report, boot), ([self.KEY_A], []))
        self.assertFalse([x for x in said if x.startswith("ERR")], said)

    def test_boot_mode_uses_the_boot_characteristic(self):
        said, report, boot = run("R 0000040000000000\n", mode=0)
        self.assertEqual((report, boot), ([], [self.KEY_A]))
        self.assertFalse([x for x in said if x.startswith("ERR")], said)

    def test_probe_only_sends_empty_reports(self):
        said, report, boot = run("T\n")
        self.assertEqual(set(report + boot), {bytes(8)})
        self.assertTrue(said[-1].startswith("PROBE report_us="), said)

    def test_names_the_host_and_reports_the_led_channel(self):
        said, _, _ = run("H\nD\n")
        self.assertTrue([x for x in said if x.startswith("HOST name=LAPTOP")], said)
        self.assertIn("out=True", said[-1])

    def test_a_slow_link_is_asked_to_speed_up(self):
        # A slow link makes the host repeat keys, so this is not cosmetic.
        conn = Connection()
        said, _, _ = run("D\n", radio=make_radio(conn))
        self.assertEqual(conn.asked, [11.25])
        self.assertIn("INTERVAL asked=11.25", said)

    def test_the_granted_interval_is_never_read_back(self):
        # Reading it waits on the host with no timeout and hung the bridge.
        # Connection.connection_interval raises past every except clause, so a
        # working run here is the proof that nothing reads it.
        conn = Connection()
        said, report, _ = run("R 0000040000000000\nD\nP\nT\nH\n",
                              radio=make_radio(conn))
        self.assertEqual(report[0], self.KEY_A)
        self.assertFalse([x for x in said if "int=" in x], said)

    def test_a_refused_interval_leaves_the_bridge_working(self):
        # An older host may not support the request at all; keystrokes must
        # still get through, sluggishly, rather than the bridge falling over.
        conn = Connection(refuse=True)
        said, report, _ = run("R 0000040000000000\nD\n", radio=make_radio(conn))
        self.assertEqual(report, [self.KEY_A])
        self.assertTrue([x for x in said if x.startswith("INTERVAL refused")], said)
        self.assertFalse([x for x in said if x.startswith("ERR")], said)

    def test_pace_measures_without_typing_anything(self):
        said, report, boot = run("I\n")
        self.assertTrue(said[-1].startswith("PACE "), said[-1])
        # All-zero reports only: measuring must never press a key.
        self.assertEqual(set(report + boot), {bytes(8)})

    def test_an_empty_connection_list_still_advertises(self):
        # ble.connected has been seen True with no connections at all. Taking
        # that as connected stopped the bridge advertising, and nothing could
        # reach it again. Whatever connected says, no connections means
        # advertise.
        radio = make_radio()
        radio.connections = []
        said, _, _ = run("P\n", radio=radio)
        # One advert at startup, and the loop starts it again because nothing
        # is connected.
        self.assertGreater(len(radio.adverts), 1, "the bridge went silent")
        self.assertNotIn("LINK up", said)
        self.assertIn("LINK down", said)      # the ping is answered honestly

    def test_a_real_connection_stops_the_advertising(self):
        radio = make_radio()
        said, _, _ = run("P\n", radio=radio)
        # Only the one at startup: the loop must not advertise over a live
        # connection, which is what frees the single host slot.
        self.assertEqual(len(radio.adverts), 1)
        self.assertIn("LINK up", said)

    def _idle_radio(self):
        radio = make_radio()
        radio.connections = []          # scanning is refused while linked
        return radio

    def test_scanning_reports_each_advertisement(self):
        radio = self._idle_radio()
        said, _, _ = run("C 5\n", radio=radio, entries=[
            scan_entry(rssi=-40),
            scan_entry(address=b"\x11\x00\x00\x00\x00\x00", rssi=-90,
                       scan_response=True, data=b"\x03\x09Hi")])
        self.assertIn("ADV AA:BB:CC:DD:EE:FF 0 -40 0 020106", said)
        self.assertIn("ADV 00:00:00:00:00:11 0 -90 1 03094869", said)
        self.assertIn("SCANNED 2", said)

    def test_the_count_lets_the_host_notice_dropped_lines(self):
        # say() drops output when the serial buffer fills, and a busy scan is
        # the one thing here that can fill it.
        radio = self._idle_radio()
        said, _, _ = run("C 5\n", radio=radio,
                         entries=[scan_entry() for _ in range(7)])
        self.assertIn("SCANNED 7", said)

    def test_scanning_passes_the_asked_for_settings(self):
        radio = self._idle_radio()
        run("C 12 1\n", radio=radio, entries=[])
        self.assertEqual(radio.scans[0]["timeout"], 12.0)
        self.assertTrue(radio.scans[0]["active"])
        # A default minimum_rssi quietly drops weak advertisers, which would
        # make this radio disagree with the Pi's for no visible reason.
        self.assertLessEqual(radio.scans[0]["minimum_rssi"], -120)

    def test_scanning_is_passive_unless_asked(self):
        radio = self._idle_radio()
        run("C 5\n", radio=radio, entries=[])
        self.assertFalse(radio.scans[0]["active"])

    def test_advertising_stops_before_the_scan(self):
        # One radio cannot shout and listen at once: with the advert running
        # the controller returns BUSY, which reads as a firmware fault.
        radio = self._idle_radio()
        before = len(radio.adverts)
        run("C 5\n", radio=radio, entries=[scan_entry()])
        self.assertTrue(radio.stopped_adverts, "it scanned while advertising")
        # And it goes back on air afterwards rather than staying silent.
        self.assertGreater(len(radio.adverts), before)

    def test_the_scan_is_always_stopped(self):
        radio = self._idle_radio()
        run("C 5\n", radio=radio, entries=[scan_entry()])
        self.assertTrue(radio.stopped)

    def test_scanning_is_refused_while_a_host_is_connected(self):
        # One radio cannot give a keyboard link its timing and chase
        # advertisements at once; a stuttering keyboard is the worse trade.
        said, _, _ = run("C 5\n", radio=make_radio(), entries=[scan_entry()])
        self.assertTrue([x for x in said if "would disturb" in x], said)
        self.assertFalse([x for x in said if x.startswith("ADV")], said)

    def test_a_silly_scan_length_is_refused(self):
        for bad in ("C 0\n", "C 300\n", "C -5\n"):
            said, _, _ = run(bad, radio=self._idle_radio(), entries=[])
            self.assertTrue([x for x in said if x.startswith("ERR")], bad)

    def test_rubbish_arguments_do_not_stop_the_bridge(self):
        said, _, _ = run("C zz\nD\n", radio=self._idle_radio(), entries=[])
        self.assertTrue([x for x in said if x.startswith("ERR bad scan")], said)
        # Still answering afterwards, rather than having fallen over.
        self.assertTrue(said[-1].startswith("DIAG"), said[-1])

    def test_it_reports_a_plausible_battery_charge(self):
        # Every other Bluetooth keyboard shows one, so reporting none stands
        # out. There is no battery to read, so the figure is invented.
        radio = make_radio()
        said, _, _ = run("D\n", radio=radio)
        low, high = 75, 100
        self.assertIsNotNone(radio.battery.level, "no battery service")
        self.assertGreaterEqual(radio.battery.level, low)
        self.assertLessEqual(radio.battery.level, high)
        self.assertIn("batt=%d" % radio.battery.level, said[-1])

    def test_the_charge_is_the_one_the_host_was_given(self):
        # DIAG must not report a different figure from the characteristic, or
        # it is no use for checking what the host is being told.
        for _ in range(8):
            radio = make_radio()
            said, _, _ = run("D\n", radio=radio)
            reported = int(said[-1].split("batt=")[1].split()[0])
            self.assertEqual(reported, radio.battery.level)

    def test_pace_admits_when_a_burst_says_nothing(self):
        # On fake hardware every write returns at once, so nothing waited for
        # a connection event. Reporting the noise as an interval once gave
        # 0.18ms, which would pace nothing at all; it must say so instead, and
        # parse as "no answer" so the player falls back.
        said, _, _ = run("I\n")
        self.assertNotIn("ERR", " ".join(said))
        self.assertIn("inconclusive", said[-1])
        self.assertIsNone(blehid.parse_pace(said[-1]))

    def test_pace_says_so_when_there_is_no_link(self):
        radio = make_radio()
        radio.connections = []
        said, report, _ = run("I\n", radio=radio)
        self.assertIn("PACE not connected", said)
        self.assertEqual(report, [])

    def test_diag_ends_with_the_advertised_name(self):
        # bridgectl reads it from here, and a name may contain spaces, so it
        # has to come last on the line.
        said, _, _ = run("D\n", identity="magic-keyboard")
        self.assertTrue(said[-1].endswith(" name=Magic Keyboard"), said[-1])
        self.assertEqual(bridgectl.advertised_name(said[-1]), "Magic Keyboard")

    def test_a_diag_line_without_a_name_does_not_invent_one(self):
        self.assertEqual(bridgectl.advertised_name("DIAG mode=1 kbd=True"),
                         "the bridge")

    def test_identity_defaults_to_zeroflip(self):
        radio = make_radio()
        said, _, _ = run("D\n", radio=radio)
        self.assertEqual(radio.name, "ZeroFlip")
        self.assertIn("id=zeroflip", said[-1])
        self.assertEqual(radio.info["manufacturer"], "ZeroFlip")
        self.assertNotIn("pnp_id", radio.info)

    def test_identity_can_claim_to_be_a_magic_keyboard(self):
        radio = make_radio()
        said, _, _ = run("D\n", radio=radio, identity="magic-keyboard\n")
        self.assertEqual(radio.name, "Magic Keyboard")
        self.assertIn("id=magic-keyboard", said[-1])
        # Apple's Bluetooth SIG company id, and the Magic Keyboard's product id.
        self.assertEqual(radio.info["pnp_id"], (1, 0x004C, 0x0267, 0x0100))
        self.assertEqual(radio.info["manufacturer"], "Apple Inc.")

    def test_an_unusable_identity_falls_back_rather_than_going_nameless(self):
        # A nameless bridge cannot be picked out of a scan, so this must never
        # leave NAME unset, whatever the file says.
        for bad in ("", "nonsense\n", "  \n"):
            radio = make_radio()
            said, _, _ = run("D\n", radio=radio, identity=bad)
            self.assertEqual(radio.name, "ZeroFlip", bad)
            self.assertIn("id=zeroflip", said[-1])

    def test_the_advertised_name_fits_one_packet(self):
        # Over 18 characters it falls back to the scan response, which is the
        # bug that listed the board as "Unknown device".
        with open(CODE) as handle:
            source = handle.read()
        names = re.findall(r'"name": "([^"]*)"', source)
        self.assertTrue(names)
        for name in names:
            self.assertLessEqual(len(name), 18, name)

    def test_forget_erases_only_when_asked(self):
        erased = []
        run("P\nD\nH\nT\nX\n", erased=erased)
        self.assertEqual(erased, [])
        said, _, _ = run("F\n", erased=erased)
        self.assertEqual((erased, said[-1]), ([True], "FORGOT"))

    def test_says_when_the_link_is_encrypted(self):
        said, _, _ = run("P\n")
        self.assertEqual(said[0], "LINK up")
        self.assertLess(said.index("LINK up"), said.index("PAIRED yes"))

    def test_avoids_what_circuitpython_lacks(self):
        with open(CODE) as f:
            attrs = {n.attr for n in ast.walk(ast.parse(f.read()))
                     if isinstance(n, ast.Attribute)}
        self.assertNotIn("fromhex", attrs)


class IdleRadio:
    """Nothing connected, and CircuitPython's own advertising running."""
    connected, connections, advertising = False, [], True

    def __init__(self):
        self.ours, self.starts = False, 0

    def start_advertising(self, advert):
        self.advert = advert
        self.starts += 1
        if self.starts == 1:
            return                  # at boot; the workflow then takes over
        if self.ours:
            raise RuntimeError("Already advertising.")
        self.ours = True


class AdvertisingTests(unittest.TestCase):
    def test_takes_over_from_circuitpythons_own_advertising(self):
        radio = IdleRadio()
        said, _, _ = run("D\n", radio=radio)
        self.assertTrue(radio.ours, "still nameless on the air")
        self.assertIn("adv=True", said[-1])
        self.assertFalse([x for x in said if x.startswith("ERR")], said)

    def test_the_name_is_in_the_main_packet(self):
        radio = IdleRadio()
        run("D\n", radio=radio)
        self.assertEqual(radio.advert.complete_name, "ZeroFlip")


class VerdictTests(unittest.TestCase):
    def test_reads_the_probe(self):
        self.assertTrue(bridgectl.is_listening("PROBE report_us=7500 boot_us=90"))
        self.assertTrue(bridgectl.is_listening("PROBE report_us=1026 boot_us=288"))
        self.assertFalse(bridgectl.is_listening("PROBE report_us=163 boot_us=233"))
        self.assertIsNone(bridgectl.is_listening("PROBE not connected"))


if __name__ == "__main__":
    unittest.main()
