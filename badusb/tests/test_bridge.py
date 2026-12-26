"""Run the real bridge firmware (bridge/code.py) against fake hardware."""
import ast
import os
import sys
import types
import unittest
from unittest import mock

BADUSB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BADUSB)

import bridgectl  # noqa: E402

CODE = os.path.join(BADUSB, "bridge", "code.py")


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


def run(commands, mode=1, radio=None, erased=None):
    """Feed commands to the firmware; return (lines said, report, boot)."""
    port, report_in, boot = Port(commands), ReportIn(), []
    erased = [] if erased is None else erased

    class HIDService:
        protocol_mode = mode
        devices = [report_in, ReportOut()]
        # Like adafruit_ble: assigning sends, reading gives plain bytes.
        boot_keyboard_in = property(lambda s: b"", lambda s, v: boot.append(v))

    name = types.SimpleNamespace(uuid=0x2A00, value=b"LAPTOP")
    link = types.SimpleNamespace(discover_remote_services=lambda uuids: [
        types.SimpleNamespace(characteristics=[name])])
    conn = types.SimpleNamespace(paired=True, disconnect=lambda: None,
                                 _bleio_connection=link)
    radio = radio or types.SimpleNamespace(connected=True, connections=[conn],
                                  advertising=False,
                                  start_advertising=lambda a: None)
    std = "adafruit_ble.services.standard"
    fakes = {
        "_bleio": {"UUID": int, "adapter": types.SimpleNamespace(
            erase_bonding=lambda: erased.append(True))},
        "usb_cdc": {"data": port},
        "adafruit_ble": {"BLERadio": lambda: radio},
        "adafruit_ble.advertising": {},
        "adafruit_ble.advertising.standard": {
            "ProvideServicesAdvertisement": lambda s: types.SimpleNamespace()},
        "adafruit_ble.services": {}, std: {},
        std + ".device_info": {"DeviceInfoService": lambda **k: None},
        std + ".hid": {"HIDService": HIDService, "ReportIn": ReportIn,
                       "ReportOut": ReportOut},
    }
    modules = {}
    for key, attrs in fakes.items():
        modules[key] = types.ModuleType(key)
        modules[key].__dict__.update(attrs)
    with open(CODE) as f, mock.patch.dict(sys.modules, modules):
        try:
            exec(compile(f.read(), CODE, "exec"), {"__name__": "__main__"})
        except Stop:
            pass
    return port.out.decode().splitlines(), report_in.sent, boot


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

    def test_forget_erases_only_when_asked(self):
        erased = []
        run("P\nD\nH\nT\nX\n", erased=erased)
        self.assertEqual(erased, [])
        said, _, _ = run("F\n", erased=erased)
        self.assertEqual((erased, said[-1]), ([True], "FORGOT"))

    def test_says_when_the_link_is_encrypted(self):
        said, _, _ = run("P\n")
        self.assertEqual(said[:2], ["LINK up", "PAIRED yes"])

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
