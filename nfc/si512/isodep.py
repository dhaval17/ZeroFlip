"""ISO 14443-4 (ISO-DEP / T=CL) transport layer on top of Si512."""

from __future__ import annotations

from dataclasses import dataclass

from .driver import Si512
from .registers import STATUS_OK

# ISO/IEC 14443-4 frame size lookup table (FSDI / FSCI index -> bytes incl. PCB + CRC-A).
_FS_TABLE: tuple[int, ...] = (16, 24, 32, 40, 48, 64, 96, 128, 256)

# Default FSDI=5 (64 bytes), matching the Si512 hardware FIFO size exactly.
DEFAULT_FSDI = 5
MAX_FIFO_FRAME_SIZE = 64

# ISO-DEP PCB framing constants (without CID or NAD).
_PCB_I_BLOCK = 0x02
_PCB_R_ACK = 0xA2
_PCB_R_NAK = 0xB2
_PCB_S_DESELECT = 0xC2
_PCB_S_WTX = 0xF2
_PCB_CHAIN_BIT = 0x10
_PCB_CID_BIT = 0x08
_PCB_NAD_BIT = 0x04

# Base FWT = 256 * 16 / 13.56 MHz ≈ 0.302 ms (ISO/IEC 14443-4).
_BASE_FWT_MS = 0.302065


class IsoDepError(RuntimeError):
    """Raised when ISO 14443-4 activation or frame exchange fails."""


@dataclass(frozen=True)
class ATSInfo:
    """Parsed ISO 14443-4 Answer To Select (ATS)."""

    raw: bytes
    fsci: int
    fsc: int
    ta: int | None
    tb: int | None
    tc: int | None
    fwi: int
    sfgi: int
    supports_cid: bool
    supports_nad: bool
    historical_bytes: bytes

    @property
    def fwt_ms(self) -> float:
        """Frame Waiting Time in milliseconds derived from FWI."""
        return _BASE_FWT_MS * (2 ** self.fwi)

    @property
    def sfgt_ms(self) -> float:
        """Start-up Frame Guard Time in milliseconds derived from SFGI."""
        if self.sfgi == 0:
            return 0.0
        return _BASE_FWT_MS * (2 ** self.sfgi)


def parse_ats(ats: bytes | list[int]) -> ATSInfo:
    """Parse raw ATS bytes (CRC-A already stripped)."""
    buf = bytes(ats)
    if not buf:
        raise IsoDepError("Empty ATS response")

    tl = buf[0]
    if tl != len(buf):
        raise IsoDepError(f"ATS length mismatch: TL={tl}, received={len(buf)} bytes")

    if len(buf) == 1:
        return ATSInfo(
            raw=buf,
            fsci=2,
            fsc=_FS_TABLE[2],
            ta=None,
            tb=None,
            tc=None,
            fwi=4,
            sfgi=0,
            supports_cid=False,
            supports_nad=False,
            historical_bytes=b"",
        )

    t0 = buf[1]
    fsci = t0 & 0x0F
    fsc = _FS_TABLE[fsci] if fsci < len(_FS_TABLE) else 256
    idx = 2

    ta: int | None = None
    tb: int | None = None
    tc: int | None = None

    if t0 & 0x10:
        if idx >= len(buf):
            raise IsoDepError("Truncated ATS: missing TA(1)")
        ta = buf[idx]
        idx += 1

    if t0 & 0x20:
        if idx >= len(buf):
            raise IsoDepError("Truncated ATS: missing TB(1)")
        tb = buf[idx]
        idx += 1

    if t0 & 0x40:
        if idx >= len(buf):
            raise IsoDepError("Truncated ATS: missing TC(1)")
        tc = buf[idx]
        idx += 1

    fwi = ((tb >> 4) & 0x0F) if tb is not None else 4
    if fwi == 0x0F:
        fwi = 4  # RFU in ISO 14443-4; fall back to default FWI=4
    sfgi = (tb & 0x0F) if tb is not None else 0
    if sfgi == 0x0F:
        sfgi = 0

    supports_nad = bool(tc & 0x01) if tc is not None else False
    supports_cid = bool(tc & 0x02) if tc is not None else True

    return ATSInfo(
        raw=buf,
        fsci=fsci,
        fsc=fsc,
        ta=ta,
        tb=tb,
        tc=tc,
        fwi=fwi,
        sfgi=sfgi,
        supports_cid=supports_cid,
        supports_nad=supports_nad,
        historical_bytes=buf[idx:],
    )


class IsoDep:
    """ISO 14443-4 half-duplex block protocol session for a selected ``SAK=0x20`` card."""

    def __init__(
        self,
        reader: Si512,
        *,
        fsdi: int = DEFAULT_FSDI,
        cid: int = 0,
        max_retries: int = 3,
        max_wtx: int = 16,
    ):
        if not (0 <= fsdi <= 8):
            raise ValueError(f"fsdi must be in 0..8, got {fsdi}")
        if not (0 <= cid <= 14):
            raise ValueError(f"cid must be in 0..14, got {cid}")
        self.reader = reader
        self.fsdi = fsdi
        self.cid = cid
        self.max_retries = max_retries
        self.max_wtx = max_wtx
        self.block_num = 0
        self.ats: ATSInfo | None = None
        self._saved_timer_ms: float | None = None
        self._base_timeout_ms: float = 300.0

    @property
    def fsd(self) -> int:
        """Maximum frame size (bytes, incl. PCB + CRC-A) our reader accepts."""
        return min(_FS_TABLE[self.fsdi], MAX_FIFO_FRAME_SIZE)

    @property
    def max_tx_inf(self) -> int:
        """Maximum payload bytes per outgoing I-Block (reserving 1 PCB + 2 CRC-A)."""
        fsc = self.ats.fsc if self.ats is not None else 32
        return max(1, min(fsc, MAX_FIFO_FRAME_SIZE) - 3)

    def _with_crc(self, payload: list[int]) -> list[int]:
        frame = list(payload)
        frame.extend(self.reader.calc_crc(frame))
        return frame

    def _exchange_frame(self, payload: list[int], timeout_ms: float | None = None) -> bytes | None:
        t_ms = self._base_timeout_ms if timeout_ms is None else timeout_ms
        # Add margin over chip hardware timer so Python polling finishes cleanly after TimerIRq.
        self.reader.set_timer_ms(t_ms)
        status, back, _ = self.reader.transceive_raw(
            self._with_crc(payload),
            tx_last_bits=0,
            timeout_s=(t_ms / 1000.0) + 0.08,
        )
        if status != STATUS_OK or len(back) < 3:
            return None
        body, rx_crc = back[:-2], back[-2:]
        if rx_crc != self.reader.calc_crc(body):
            return None
        return bytes(body)

    def activate(self, timeout_ms: float = 300.0) -> ATSInfo:
        """Send ``RATS`` and parse the card's ``ATS`` response."""
        self._saved_timer_ms = self.reader.get_timer_ms()
        self.block_num = 0
        param = ((self.fsdi & 0x0F) << 4) | (self.cid & 0x0F)
        ats_bytes = self._exchange_frame([0xE0, param], timeout_ms=timeout_ms)
        if ats_bytes is None:
            self._restore_timer()
            raise IsoDepError("No valid ATS response to RATS")
        ats = parse_ats(ats_bytes)
        self.ats = ats
        self._base_timeout_ms = max(100.0, min(2000.0, ats.fwt_ms * 1.5))
        return ats

    def deselect(self) -> bool:
        """Send ``S(DESELECT)`` to cleanly close the ISO-DEP session."""
        try:
            resp = self._exchange_frame([_PCB_S_DESELECT], timeout_ms=100.0)
            return resp is not None and (resp[0] & 0xF0) == 0xC0
        finally:
            self._restore_timer()

    def _restore_timer(self) -> None:
        if self._saved_timer_ms is not None:
            self.reader.set_timer_ms(self._saved_timer_ms)
            self._saved_timer_ms = None

    def _strip_optional_headers(self, frame: bytes) -> tuple[int, bytes]:
        pcb = frame[0]
        idx = 1
        if pcb & _PCB_CID_BIT:
            idx += 1
        if pcb & _PCB_NAD_BIT:
            idx += 1
        return pcb, frame[idx:]

    def _send_and_wait(self, frame: list[int], timeout_ms: float | None = None) -> bytes:
        resp = self._exchange_frame(frame, timeout_ms=timeout_ms)
        if resp is not None:
            return resp
        for _ in range(self.max_retries):
            # Request retransmission with R(NAK) carrying the expected block number.
            nak = [_PCB_R_NAK | (self.block_num & 0x01)]
            resp = self._exchange_frame(nak, timeout_ms=timeout_ms)
            if resp is not None:
                return resp
        raise IsoDepError("ISO-DEP frame exchange failed after retries")

    def transceive(self, payload: bytes) -> bytes:
        """Send an application payload (e.g. an ISO 7816-4 APDU) and return the full response."""
        if self.ats is None:
            raise IsoDepError("ISO-DEP session is not active; call activate() first")

        # 1. Send outgoing I-Block(s), chaining if larger than max_tx_inf.
        chunk_size = self.max_tx_inf
        chunks = [payload[i : i + chunk_size] for i in range(0, max(1, len(payload)), chunk_size)]
        resp: bytes = b""

        for i, chunk in enumerate(chunks):
            is_last = i == len(chunks) - 1
            pcb = _PCB_I_BLOCK | (self.block_num & 0x01)
            if not is_last:
                pcb |= _PCB_CHAIN_BIT
            resp = self._send_and_wait([pcb, *chunk])
            if not is_last:
                rx_pcb, _ = self._strip_optional_headers(resp)
                if (rx_pcb & 0xF6) != (_PCB_R_ACK & 0xF6):
                    raise IsoDepError(f"Expected R(ACK) during TX chaining, got PCB=0x{rx_pcb:02X}")
                self.block_num ^= 1

        # 2. Process incoming response (handling S(WTX) and RX I-Block chaining).
        out = bytearray()
        wtx_count = 0

        while True:
            rx_pcb, inf = self._strip_optional_headers(resp)
            block_type = rx_pcb & 0xC0

            if block_type == 0xC0:  # S-Block
                s_code = rx_pcb & 0x30
                if s_code == 0x30:  # S(WTX)
                    wtx_count += 1
                    if wtx_count > self.max_wtx:
                        raise IsoDepError(f"Exceeded max S(WTX) count ({self.max_wtx})")
                    if not inf:
                        raise IsoDepError("Malformed S(WTX) frame without WTXM byte")
                    wtxm = inf[0] & 0x3F
                    wtx_timeout = max(100.0, min(5000.0, self._base_timeout_ms * max(1, wtxm)))
                    resp = self._send_and_wait([_PCB_S_WTX, wtxm], timeout_ms=wtx_timeout)
                    continue
                if s_code == 0x00:  # S(DESELECT)
                    raise IsoDepError("Card sent S(DESELECT)")
                raise IsoDepError(f"Unsupported S-Block PCB=0x{rx_pcb:02X}")

            if block_type == 0x80:  # R-Block
                if (rx_pcb & 0x10) != 0:
                    raise IsoDepError(f"Card sent R(NAK) PCB=0x{rx_pcb:02X}")
                raise IsoDepError(f"Unexpected R(ACK) PCB=0x{rx_pcb:02X}")

            if block_type == 0x00:  # I-Block
                if (rx_pcb & 0x01) != (self.block_num & 0x01):
                    raise IsoDepError(
                        f"ISO-DEP block number mismatch: expected {self.block_num}, got {rx_pcb & 0x01}"
                    )
                out.extend(inf)
                self.block_num ^= 1
                if rx_pcb & _PCB_CHAIN_BIT:
                    resp = self._send_and_wait([_PCB_R_ACK | (self.block_num & 0x01)])
                    continue
                return bytes(out)

            raise IsoDepError(f"Unknown ISO-DEP PCB=0x{rx_pcb:02X}")

    def transceive_apdu(self, apdu: bytes) -> tuple[bytes, int, int]:
        """Send an ISO 7816-4 APDU and return ``(data, sw1, sw2)``."""
        raw = self.transceive(apdu)
        if len(raw) < 2:
            raise IsoDepError(f"APDU response too short ({len(raw)} bytes)")
        return raw[:-2], raw[-2], raw[-1]
