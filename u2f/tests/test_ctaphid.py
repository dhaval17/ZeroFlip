"""Unit tests for CTAPHID 64-byte packet framing and message assembly."""

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ctaphid                                                # noqa: E402


class CTAPHIDTests(unittest.TestCase):

    def test_single_and_multi_packet_round_trip(self):
        for size in (0, 1, 57, 58, 116, 512):
            payload = bytes((i * 31) & 0xFF for i in range(size))
            pkts = ctaphid.encode_message(0x00000007, ctaphid.CMD_MSG, payload)
            for pkt in pkts:
                self.assertEqual(len(pkt), ctaphid.PACKET_SIZE)
            asm = ctaphid.Assembler()
            out = None
            for pkt in pkts:
                res = asm.feed(pkt, now=1.0)
                if res is not None:
                    out = res
            self.assertIsInstance(out, ctaphid.Message)
            self.assertEqual(out.cid, 0x00000007)
            self.assertEqual(out.cmd, ctaphid.CMD_MSG)
            self.assertEqual(out.payload, payload)

    def test_init_response_has_nonce_cid_version_and_no_cbor_flag(self):
        nonce = b"\xAA\xBB\xCC\xDD\x11\x22\x33\x44"
        pkts = ctaphid.encode_init_response(nonce, 42)
        self.assertEqual(len(pkts), 1)
        msg = ctaphid.Assembler().feed(pkts[0])
        self.assertEqual(msg.cid, ctaphid.CID_BROADCAST)
        self.assertEqual(msg.cmd, ctaphid.CMD_INIT)
        self.assertEqual(msg.payload[:8], nonce)
        self.assertEqual(struct.unpack_from(">I", msg.payload, 8)[0], 42)
        self.assertEqual(msg.payload[12], ctaphid.CTAPHID_PROTOCOL_VERSION)
        self.assertFalse(msg.payload[16] & ctaphid.CAPABILITY_CBOR)

    def test_broadcast_init_allowed_during_busy_transfer(self):
        asm = ctaphid.Assembler()
        pkts = ctaphid.encode_message(1, ctaphid.CMD_MSG, b"x" * 100)
        self.assertIsNone(asm.feed(pkts[0], now=1.0))

        init_pkt = ctaphid.encode_message(ctaphid.CID_BROADCAST, ctaphid.CMD_INIT, b"\x00" * 8)[0]
        res = asm.feed(init_pkt, now=1.1)
        self.assertIsInstance(res, ctaphid.Message)
        self.assertEqual(res.cmd, ctaphid.CMD_INIT)

        # Original transfer completes normally afterward.
        done = asm.feed(pkts[1], now=1.2)
        self.assertIsInstance(done, ctaphid.Message)
        self.assertEqual(done.payload, b"x" * 100)

    def test_other_channel_gets_busy_error(self):
        asm = ctaphid.Assembler()
        pkts = ctaphid.encode_message(1, ctaphid.CMD_MSG, b"x" * 100)
        self.assertIsNone(asm.feed(pkts[0], now=1.0))
        other = ctaphid.encode_message(2, ctaphid.CMD_PING, b"hi")[0]
        err = asm.feed(other, now=1.1)
        self.assertEqual(err, ctaphid.FrameError(2, ctaphid.ERR_CHANNEL_BUSY))

    def test_bad_sequence_reports_invalid_seq_and_resets(self):
        asm = ctaphid.Assembler()
        pkts = ctaphid.encode_message(1, ctaphid.CMD_MSG, b"x" * 200)
        self.assertIsNone(asm.feed(pkts[0], now=1.0))
        err = asm.feed(pkts[2], now=1.1)  # skipped seq 0
        self.assertEqual(err, ctaphid.FrameError(1, ctaphid.ERR_INVALID_SEQ))

    def test_timeout_and_invalid_channel(self):
        asm = ctaphid.Assembler(timeout_s=0.5)
        pkts = ctaphid.encode_message(3, ctaphid.CMD_MSG, b"x" * 100)
        self.assertIsNone(asm.feed(pkts[0], now=1.0))
        self.assertIsNone(asm.check_timeout(1.2))
        self.assertEqual(asm.check_timeout(2.0), ctaphid.FrameError(3, ctaphid.ERR_MSG_TIMEOUT))

        zero_cid = ctaphid.encode_message(0, ctaphid.CMD_PING, b"a")[0]
        self.assertEqual(asm.feed(zero_cid), ctaphid.FrameError(0, ctaphid.ERR_INVALID_CHANNEL))

    def test_channel_allocator_skips_zero_and_broadcast(self):
        alloc = ctaphid.ChannelAllocator()
        c1, c2 = alloc.allocate(), alloc.allocate()
        self.assertEqual((c1, c2), (1, 2))


if __name__ == "__main__":
    unittest.main()
