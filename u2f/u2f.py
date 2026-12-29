"""FIDO U2F (CTAP1) APDU parser, stateless P-256 key handles, and state store.

Implements the U2F Raw Message Formats (v1.2):
  * INS 0x01: U2F_REGISTER
  * INS 0x02: U2F_AUTHENTICATE (check-only, enforce-UP, dont-enforce-UP)
  * INS 0x03: U2F_VERSION ("U2F_V2")

SECURITY NOTE:
    The master secret, attestation private key, and monotonic counter live on
    the SD card (not inside a hardware secure element). Treat this strictly as
    a learning / development security key, not for protecting real accounts.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import secrets
import struct
from dataclasses import dataclass
from typing import Callable

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

# ISO 7816-4 / U2F APDU instruction bytes.
INS_REGISTER = 0x01
INS_AUTHENTICATE = 0x02
INS_VERSION = 0x03

# U2F_AUTHENTICATE control bytes (P1).
AUTH_CHECK_ONLY = 0x07
AUTH_ENFORCE_UP = 0x03
AUTH_DONT_ENFORCE_UP = 0x08

# Status words.
SW_NO_ERROR = 0x9000
SW_CONDITIONS_NOT_SATISFIED = 0x6985
SW_WRONG_DATA = 0x6A80
SW_WRONG_LENGTH = 0x6700
SW_INS_NOT_SUPPORTED = 0x6D00
SW_CLA_NOT_SUPPORTED = 0x6E00

U2F_VERSION = b"U2F_V2"

# Order of NIST P-256 (secp256r1) for deterministic private-scalar derivation.
_P256_ORDER = int(
    "FFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551", 16
)

KEY_NONCE_LEN = 32
KEY_MAC_LEN = 32
KEY_HANDLE_LEN = KEY_NONCE_LEN + KEY_MAC_LEN  # 64 bytes


@dataclass(frozen=True)
class APDU:
    cla: int
    ins: int
    p1: int
    p2: int
    data: bytes


def _sw(code: int) -> bytes:
    return struct.pack(">H", code & 0xFFFF)


def parse_apdu(raw: bytes) -> APDU | None:
    """Parse a short- or extended-length ISO 7816-4 APDU, or None if malformed."""
    if len(raw) < 4:
        return None
    cla, ins, p1, p2 = raw[0], raw[1], raw[2], raw[3]
    if len(raw) == 4:
        return APDU(cla, ins, p1, p2, b"")
    if len(raw) == 5:
        return APDU(cla, ins, p1, p2, b"")

    # Extended length when L1 == 0 and at least 7 bytes exist.
    if raw[4] == 0:
        if len(raw) < 7:
            return None
        lc = (raw[5] << 8) | raw[6]
        if len(raw) == 7:
            return APDU(cla, ins, p1, p2, b"")
        if 7 + lc > len(raw):
            return None
        return APDU(cla, ins, p1, p2, bytes(raw[7:7 + lc]))

    # Short length.
    lc = raw[4]
    if 5 + lc > len(raw):
        return None
    return APDU(cla, ins, p1, p2, bytes(raw[5:5 + lc]))


def generate_attestation() -> tuple[ec.EllipticCurvePrivateKey, bytes]:
    """Generate a self-signed P-256 attestation keypair and DER X.509 cert."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "ZeroFlip U2F Dev Key"),
    ])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .sign(key, hashes.SHA256())
    )
    return key, cert.public_bytes(serialization.Encoding.DER)


def _derive_private_key(master_key: bytes, app_param: bytes, nonce: bytes) -> ec.EllipticCurvePrivateKey:
    digest = hmac.new(
        master_key, b"zeroflip-u2f-sk:" + app_param + nonce, hashlib.sha256
    ).digest()
    scalar = 1 + (int.from_bytes(digest, "big") % (_P256_ORDER - 1))
    return ec.derive_private_key(scalar, ec.SECP256R1())


def _key_handle_mac(master_key: bytes, app_param: bytes, nonce: bytes) -> bytes:
    return hmac.new(
        master_key, b"zeroflip-u2f-kh:" + app_param + nonce, hashlib.sha256
    ).digest()


def _uncompressed_point(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )


class StateStore:
    """Persists the master secret, self-signed attestation cert, and counter."""

    def __init__(self, directory: str):
        self.directory = directory
        self.state_path = os.path.join(directory, "u2f_state.json")
        self.master_key: bytes = b""
        self.attestation_key: ec.EllipticCurvePrivateKey | None = None
        self.attestation_cert_der: bytes = b""
        self.counter: int = 0
        self.pin_hash: str | None = None
        self.pin_retries: int = 8
        self.registrations: list[dict[str, object]] = []
        self.resident_keys: list[dict[str, object]] = []
        self.load_or_create()

    def load_or_create(self) -> None:
        if os.path.exists(self.state_path):
            with open(self.state_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            self.master_key = bytes.fromhex(raw["master_key"])
            att_pem = raw["attestation_key_pem"].encode("ascii")
            self.attestation_key = serialization.load_pem_private_key(att_pem, password=None)
            self.attestation_cert_der = bytes.fromhex(raw["attestation_cert_der"])
            self.counter = int(raw["counter"])
            self.pin_hash = raw.get("pin_hash") or None
            self.pin_retries = int(raw.get("pin_retries", 8))
            self.registrations = list(raw.get("registrations", []))
            self.resident_keys = list(raw.get("resident_keys", []))
            return

        os.makedirs(self.directory, exist_ok=True)
        self.master_key = secrets.token_bytes(32)
        self.attestation_key, self.attestation_cert_der = generate_attestation()
        self.counter = 0
        self.pin_hash = None
        self.pin_retries = 8
        self.registrations = []
        self.resident_keys = []
        self.save()

    def save(self) -> None:
        os.makedirs(self.directory, exist_ok=True)
        assert self.attestation_key is not None
        att_pem = self.attestation_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("ascii")
        payload = {
            "master_key": self.master_key.hex(),
            "attestation_key_pem": att_pem,
            "attestation_cert_der": self.attestation_cert_der.hex(),
            "counter": self.counter,
            "pin_hash": self.pin_hash,
            "pin_retries": self.pin_retries,
            "registrations": self.registrations,
            "resident_keys": self.resident_keys,
        }
        tmp = self.state_path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.state_path)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def next_counter(self) -> int:
        self.counter += 1
        self.save()
        return self.counter

    def _now_iso(self) -> str:
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def record_registration(
        self, app_param: bytes, key_handle: bytes, *, label: str | None = None
    ) -> None:
        """Record non-secret metadata for a newly registered credential."""
        app_hash = app_param.hex()
        kh_prefix = key_handle[:8].hex()
        ts = self._now_iso()
        entry: dict[str, object] = {
            "app_hash": app_hash,
            "kh_prefix": kh_prefix,
            "created_at": ts,
            "last_used": None,
            "auth_count": 0,
        }
        if label:
            entry["label"] = label
        self.registrations.append(entry)
        self.save()

    def record_authentication(self, app_param: bytes, key_handle: bytes) -> None:
        """Increment usage metadata for an authenticated credential."""
        app_hash = app_param.hex()
        kh_prefix = key_handle[:8].hex()
        ts = self._now_iso()
        for entry in self.registrations:
            if entry.get("app_hash") == app_hash and entry.get("kh_prefix") == kh_prefix:
                entry["auth_count"] = int(entry.get("auth_count", 0)) + 1
                entry["last_used"] = ts
                self.save()
                return
        # Credential was created before metadata tracking existed.
        self.registrations.append({
            "app_hash": app_hash,
            "kh_prefix": kh_prefix,
            "created_at": None,
            "last_used": ts,
            "auth_count": 1,
        })
        self.save()

    def label_for(self, app_param: bytes) -> str | None:
        """Return the first saved friendly label matching *app_param*, if any."""
        app_hash = app_param.hex()
        for entry in self.registrations:
            if entry.get("app_hash") == app_hash and entry.get("label"):
                return str(entry["label"])
        return None

    def set_label(self, target: str, label: str) -> int:
        """Attach (or clear with '') a friendly label by 1-based index or app hash.

        Returns the number of matching registrations updated.
        """
        cleaned = label.strip() or None
        updated = 0
        if target.isdigit():
            idx = int(target)
            if 1 <= idx <= len(self.registrations):
                if cleaned is None:
                    self.registrations[idx - 1].pop("label", None)
                else:
                    self.registrations[idx - 1]["label"] = cleaned
                updated = 1
        else:
            needle = target.lower()
            for entry in self.registrations:
                if str(entry.get("app_hash", "")).lower().startswith(needle):
                    if cleaned is None:
                        entry.pop("label", None)
                    else:
                        entry["label"] = cleaned
                    updated += 1
        if updated:
            self.save()
        return updated

    # -- CTAP2 resident keys (passkeys) --------------------------------------
    def resident_for_rp(self, rp_id: str) -> list[dict[str, object]]:
        return [e for e in self.resident_keys if e.get("rp_id") == rp_id]

    def upsert_resident_key(
        self,
        *,
        rp_id: str,
        rp_name: str,
        user_id: bytes,
        user_name: str,
        user_display_name: str,
        cred_id: bytes,
    ) -> None:
        """Store a CTAP2 discoverable credential (replacing same rp_id + user_id)."""
        uid_hex = user_id.hex()
        ts = self._now_iso()
        self.resident_keys = [
            e for e in self.resident_keys
            if not (e.get("rp_id") == rp_id and e.get("user_id") == uid_hex)
        ]
        self.resident_keys.append({
            "rp_id": rp_id,
            "rp_name": rp_name,
            "user_id": uid_hex,
            "user_name": user_name,
            "user_display_name": user_display_name,
            "cred_id": cred_id.hex(),
            "created_at": ts,
            "last_used": None,
            "auth_count": 0,
        })
        self.save()

    def record_resident_authentication(self, cred_id: bytes) -> None:
        cred_hex = cred_id.hex()
        ts = self._now_iso()
        for entry in self.resident_keys:
            if entry.get("cred_id") == cred_hex:
                entry["auth_count"] = int(entry.get("auth_count", 0)) + 1
                entry["last_used"] = ts
                self.save()
                return


class U2FToken:
    """Stateless software U2F (CTAP1) authenticator."""

    def __init__(
        self,
        master_key: bytes | None = None,
        attestation_key: ec.EllipticCurvePrivateKey | None = None,
        attestation_cert_der: bytes | None = None,
        counter: int = 0,
        *,
        store: StateStore | None = None,
        confirm: Callable[[str, bytes], bool] | None = None,
    ):
        self._store = store
        if store is not None:
            self.master_key = store.master_key
            self.attestation_key = store.attestation_key
            self.attestation_cert_der = store.attestation_cert_der
            self._counter = store.counter
        else:
            self.master_key = master_key or secrets.token_bytes(32)
            if attestation_key is None or attestation_cert_der is None:
                attestation_key, attestation_cert_der = generate_attestation()
            self.attestation_key = attestation_key
            self.attestation_cert_der = attestation_cert_der
            self._counter = counter
        # confirm(action, app_param) -> True to allow, False to deny.
        self._confirm = confirm or (lambda action, app_param: True)

    @classmethod
    def from_directory(
        cls,
        directory: str,
        *,
        confirm: Callable[[str, bytes], bool] | None = None,
    ) -> U2FToken:
        return cls(store=StateStore(directory), confirm=confirm)

    def _next_counter(self) -> int:
        if self._store is not None:
            value = self._store.next_counter()
            self._counter = value
            return value
        self._counter += 1
        return self._counter

    def _make_key_handle(self, app_param: bytes) -> tuple[bytes, ec.EllipticCurvePrivateKey]:
        nonce = secrets.token_bytes(KEY_NONCE_LEN)
        mac = _key_handle_mac(self.master_key, app_param, nonce)
        key = _derive_private_key(self.master_key, app_param, nonce)
        return nonce + mac, key

    def _verify_key_handle(
        self, app_param: bytes, key_handle: bytes
    ) -> ec.EllipticCurvePrivateKey | None:
        if len(key_handle) != KEY_HANDLE_LEN:
            return None
        nonce = key_handle[:KEY_NONCE_LEN]
        mac = key_handle[KEY_NONCE_LEN:]
        expected = _key_handle_mac(self.master_key, app_param, nonce)
        if not hmac.compare_digest(mac, expected):
            return None
        return _derive_private_key(self.master_key, app_param, nonce)

    def handle_apdu(self, raw: bytes) -> bytes:
        """Process one U2F APDU and return response bytes ending in SW1 SW2."""
        apdu = parse_apdu(raw)
        if apdu is None:
            return _sw(SW_WRONG_LENGTH)
        if apdu.cla != 0x00:
            return _sw(SW_CLA_NOT_SUPPORTED)
        if apdu.ins == INS_VERSION:
            return U2F_VERSION + _sw(SW_NO_ERROR)
        if apdu.ins == INS_REGISTER:
            return self._handle_register(apdu)
        if apdu.ins == INS_AUTHENTICATE:
            return self._handle_authenticate(apdu)
        return _sw(SW_INS_NOT_SUPPORTED)

    def _handle_register(self, apdu: APDU) -> bytes:
        if len(apdu.data) != 64:
            return _sw(SW_WRONG_LENGTH)
        challenge_param = apdu.data[:32]
        app_param = apdu.data[32:64]

        if not self._confirm("REGISTER", app_param):
            return _sw(SW_CONDITIONS_NOT_SATISFIED)

        key_handle, user_key = self._make_key_handle(app_param)
        pub_key = _uncompressed_point(user_key)
        assert self.attestation_key is not None
        to_sign = b"\x00" + app_param + challenge_param + key_handle + pub_key
        sig = self.attestation_key.sign(to_sign, ec.ECDSA(hashes.SHA256()))
        if self._store is not None:
            self._store.record_registration(app_param, key_handle)

        return (
            b"\x05"
            + pub_key
            + bytes((len(key_handle),))
            + key_handle
            + self.attestation_cert_der
            + sig
            + _sw(SW_NO_ERROR)
        )

    def _handle_authenticate(self, apdu: APDU) -> bytes:
        if len(apdu.data) < 65:
            return _sw(SW_WRONG_LENGTH)
        challenge_param = apdu.data[:32]
        app_param = apdu.data[32:64]
        kh_len = apdu.data[64]
        if len(apdu.data) != 65 + kh_len:
            return _sw(SW_WRONG_LENGTH)
        key_handle = apdu.data[65:65 + kh_len]

        user_key = self._verify_key_handle(app_param, key_handle)
        if user_key is None:
            return _sw(SW_WRONG_DATA)

        if apdu.p1 == AUTH_CHECK_ONLY:
            # Valid key handle: signal "present, no touch requested yet".
            return _sw(SW_CONDITIONS_NOT_SATISFIED)

        if apdu.p1 == AUTH_ENFORCE_UP:
            if not self._confirm("AUTHENTICATE", app_param):
                return _sw(SW_CONDITIONS_NOT_SATISFIED)
            up_byte = 0x01
        elif apdu.p1 == AUTH_DONT_ENFORCE_UP:
            up_byte = 0x00
        else:
            return _sw(SW_WRONG_DATA)

        counter = self._next_counter()
        if self._store is not None:
            self._store.record_authentication(app_param, key_handle)
        counter_bytes = struct.pack(">I", counter & 0xFFFFFFFF)
        to_sign = app_param + bytes((up_byte,)) + counter_bytes + challenge_param
        sig = user_key.sign(to_sign, ec.ECDSA(hashes.SHA256()))
        return bytes((up_byte,)) + counter_bytes + sig + _sw(SW_NO_ERROR)
