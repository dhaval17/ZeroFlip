"""Tests for the serial side, on a pretend port: no reader, no Pi."""
import contextlib
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import rdm6300                                  # noqa: E402
from test_em4100 import NUMBER, OTHER, message  # noqa: E402

try:
    import pty
    import tty
    import serial
except ImportError:
    serial = None


class FakeSerial:
    """Gives back these chunks, one per read, then silence."""

    def __init__(self, *chunks):
        self.chunks = list(chunks)
        self.closed = self.flushed = False
        self.in_waiting = 0

    def read(self, size):
        chunk = self.chunks.pop(0) if self.chunks else b""
        if isinstance(chunk, BaseException):
            raise chunk
        return chunk

    def reset_input_buffer(self):
        self.flushed = True

    def close(self):
        self.closed = True


class ReaderTests(unittest.TestCase):

    def test_cards_come_out_of_polls(self):
        whole = message()
        port = FakeSerial(whole[:6], whole[6:] + message(OTHER), b"")
        with rdm6300.Reader(opener=lambda name: port) as reader:
            polls = [[c.data for c in reader.poll()] for _ in range(3)]
        self.assertEqual(polls, [[], [NUMBER, OTHER], []])
        self.assertEqual(reader.received, 28)

    def test_a_card_from_before_we_were_asked_is_dropped(self):
        port = FakeSerial()
        with rdm6300.Reader(opener=lambda name: port):
            self.assertTrue(port.flushed)

    def test_the_port_is_closed_even_after_an_error(self):
        port = FakeSerial(OSError(5, "Input/output error"))
        with self.assertRaises(rdm6300.ReaderError) as caught:
            with rdm6300.Reader("/dev/pretend", lambda name: port) as reader:
                reader.poll()
        self.assertIn("/dev/pretend", str(caught.exception))
        self.assertTrue(port.closed)


@unittest.skipIf(serial is None, "needs pyserial and a Unix terminal")
class RealPortTests(unittest.TestCase):
    """The same, through pyserial, with a pseudo-terminal as the wire."""

    def setUp(self):
        self.wire, self.end = pty.openpty()
        tty.setraw(self.end)
        self.addCleanup(os.close, self.wire)
        self.addCleanup(os.close, self.end)
        self.name = os.ttyname(self.end)

    def test_a_burst_arrives_whole(self):
        with rdm6300.Reader(self.name) as reader:
            os.write(self.wire, message() * 7)
            heard = []
            for _ in range(20):
                heard += reader.poll()
                if len(heard) == 7:
                    break
        self.assertEqual([c.data for c in heard], [NUMBER] * 7)

    def test_silence_returns_instead_of_waiting_for_ever(self):
        with rdm6300.Reader(self.name) as reader:
            self.assertEqual(reader.poll(), [])

    def test_a_second_reader_is_refused(self):
        with rdm6300.Reader(self.name):
            with self.assertRaises(rdm6300.ReaderError):
                with rdm6300.Reader(self.name):
                    pass

    def test_a_missing_port_says_to_enable_it(self):
        with self.assertRaises(rdm6300.ReaderError) as caught:
            rdm6300.open_port("/dev/no-such-port")
        self.assertIn("Enable the reader", str(caught.exception))

    def test_something_that_is_not_a_serial_port(self):
        with contextlib.closing(open(__file__)) as f:
            with self.assertRaises(rdm6300.ReaderError):
                rdm6300.open_port(f.name)


if __name__ == "__main__":
    unittest.main()
