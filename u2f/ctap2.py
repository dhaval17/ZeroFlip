"""FIDO2 / CTAP2.0 authenticator core (passkeys & resident credentials).

Builds directly on the shared `StateStore` master key from `u2f.py` so both
CTAP1 (U2F) and CTAP2 (FIDO2) share one root secret and monotonic counter:

  * 0x01: authenticatorMakeCredential (packed self-attestation, ES256)
  * 0x02: authenticatorGetAssertion (allowList AND passwordless resident keys)
  * 0x04: authenticatorGetInfo (U2F_V2 + FIDO_2_0, rk=True, up=True, clientPin)
  * 0x06: authenticatorClientPIN (PIN/UV Auth Protocol 1: ECDH P-256 + AES-256-CBC + HMAC)
  * 0x07: authenticatorReset (refused over USB — use the ZeroFlip menu instead)
  * 0x08: authenticatorGetNextAssertion
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import struct
from typing import Any, Callable

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

import cbor
import u2f

# CTAP2 command bytes.
CMD_MAKE_CREDENTIAL = 0x01
CMD_GET_ASSERTION = 0x02
CMD_GET_INFO = 0x04
CMD_CLIENT_PIN = 0x06
CMD_RESET = 0x07
CMD_GET_NEXT_ASSERTION = 0x08

# CTAP2 ClientPIN subcommands (Protocol 1).
PIN_SUB_GET_RETRIES = 0x01
PIN_SUB_GET_KEY_AGREEMENT = 0x02
PIN_SUB_SET_PIN = 0x03
PIN_SUB_CHANGE_PIN = 0x04
PIN_SUB_GET_PIN_TOKEN = 0x05

PIN_PROTOCOL_1 = 1
MAX_PIN_RETRIES = 8

# CTAP2 status codes.
CTAP2_OK = 0x00
ERR_INVALID_COMMAND = 0x01
ERR_INVALID_PARAMETER = 0x02
ERR_INVALID_LENGTH = 0x03
ERR_INVALID_CBOR = 0x12
ERR_MISSING_PARAMETER = 0x14
ERR_CREDENTIAL_EXCLUDED = 0x19
ERR_UNSUPPORTED_ALGORITHM = 0x26
ERR_OPERATION_DENIED = 0x27
ERR_INVALID_OPTION = 0x2C
ERR_KEEPALIVE_CANCEL = 0x2D
ERR_NO_CREDENTIALS = 0x2E
ERR_NOT_ALLOWED = 0x30
ERR_PIN_INVALID = 0x31
ERR_PIN_BLOCKED = 0x32
ERR_PIN_AUTH_INVALID = 0x33
ERR_PIN_AUTH_BLOCKED = 0x34
ERR_PIN_NOT_SET = 0x35
ERR_PIN_REQUIRED = 0x36
ERR_PIN_POLICY_VIOLATION = 0x37
ERR_OTHER = 0x7F

# WebAuthn authenticatorData flags.
FLAG_UP = 0x01  # User Present
FLAG_UV = 0x04  # User Verified
FLAG_AT = 0x40  # Attested Credential Data included

COSE_ALG_ES256 = -7
COSE_ALG_ECDH_ES_HKDF_256 = -25
COSE_KTY_EC2 = 2
COSE_CRV_P256 = 1

# Deterministic 16-byte dev AAGUID (identifies ZeroFlip FIDO2 Dev Key).
AAGUID = hashlib.sha256(b"ZeroFlip FIDO2 Dev Key").digest()[:16]
MAX_MSG_SIZE = 1200


def cose_public_key(key: ec.EllipticCurvePrivateKey, alg: int = COSE_ALG_ES256) -> dict[int, Any]:
    """Encode a P-256 public key as a COSE_Key map."""
    numbers = key.public_key().public_numbers()
    return {
        1: COSE_KTY_EC2,
        3: alg,
        -1: COSE_CRV_P256,
        -2: numbers.x.to_bytes(32, "big"),
        -3: numbers.y.to_bytes(32, "big"),
    }


def _cose_to_p256_public_key(cose: Any) -> ec.EllipticCurvePublicKey | None:
    if not isinstance(cose, dict):
        return None
    if cose.get(1) != COSE_KTY_EC2 or cose.get(-1) != COSE_CRV_P256:
        return None
    x_bytes, y_bytes = cose.get(-2), cose.get(-3)
    if not (isinstance(x_bytes, bytes) and len(x_bytes) == 32
            and isinstance(y_bytes, bytes) and len(y_bytes) == 32):
        return None
    try:
        return ec.EllipticCurvePublicNumbers(
            int.from_bytes(x_bytes, "big"),
            int.from_bytes(y_bytes, "big"),
            ec.SECP256R1(),
        ).public_key()
    except ValueError:
        return None


def _aes256_cbc_encrypt(key: bytes, data: bytes) -> bytes:
    enc = Cipher(algorithms.AES(key), modes.CBC(b"\x00" * 16)).encryptor()
    return enc.update(data) + enc.finalize()


def _aes256_cbc_decrypt(key: bytes, data: bytes) -> bytes:
    dec = Cipher(algorithms.AES(key), modes.CBC(b"\x00" * 16)).decryptor()
    return dec.update(data) + dec.finalize()


def _pin_hmac_16(key: bytes, msg: bytes) -> bytes:
    return hmac.new(key, msg, hashlib.sha256).digest()[:16]


def _supports_es256(pub_key_cred_params: Any) -> bool:
    if not isinstance(pub_key_cred_params, list):
        return False
    for entry in pub_key_cred_params:
        if isinstance(entry, dict) and entry.get("type") == "public-key":
            if entry.get("alg") == COSE_ALG_ES256:
                return True
    return False


def _extract_cred_ids(desc_list: Any) -> list[bytes]:
    if not isinstance(desc_list, list):
        return []
    out: list[bytes] = []
    for item in desc_list:
        if isinstance(item, dict) and item.get("type") == "public-key":
            cid = item.get("id")
            if isinstance(cid, bytes):
                out.append(cid)
    return out


class CTAP2Token:
    """FIDO2 / CTAP2.0 authenticator supporting resident keys (passkeys)."""

    def __init__(
        self,
        store: u2f.StateStore | None = None,
        *,
        master_key: bytes | None = None,
        confirm: Callable[[str, str, str], bool] | None = None,
        internal_uv: bool = False,
    ):
        self.store = store
        self.master_key = store.master_key if store is not None else (master_key or secrets.token_bytes(32))
        self._counter = store.counter if store is not None else 0
        self._mem_resident: list[dict[str, object]] = []
        self._mem_pin_hash: bytes | None = None
        self._mem_pin_retries: int = MAX_PIN_RETRIES
        self._pin_auth_attempts: int = 0
        self._pin_token: bytes = secrets.token_bytes(16)
        self._ka_key: ec.EllipticCurvePrivateKey = ec.generate_private_key(ec.SECP256R1())
        self.internal_uv = bool(internal_uv)
        # confirm(action, rp_id, user_label) -> True to allow, False to deny.
        self._confirm = confirm or (lambda action, rp_id, user_label: True)
        self._pending_assertions: list[tuple[bytes, dict[str, Any]]] = []

    def _get_pin_hash(self) -> bytes | None:
        if self.store is not None:
            return bytes.fromhex(self.store.pin_hash) if self.store.pin_hash else None
        return self._mem_pin_hash

    def _get_pin_retries(self) -> int:
        if self.store is not None:
            return self.store.pin_retries
        return self._mem_pin_retries

    def _set_pin_state(self, pin_hash: bytes | None, retries: int) -> None:
        if self.store is not None:
            self.store.pin_hash = pin_hash.hex() if pin_hash else None
            self.store.pin_retries = retries
            self.store.save()
        else:
            self._mem_pin_hash = pin_hash
            self._mem_pin_retries = retries

    def _shared_secret(self, peer_cose: Any) -> bytes | None:
        peer_pub = _cose_to_p256_public_key(peer_cose)
        if peer_pub is None:
            return None
        shared_x = self._ka_key.exchange(ec.ECDH(), peer_pub)
        return hashlib.sha256(shared_x).digest()

    def _verify_pin_uv_param(
        self, pin_uv_param: Any, pin_protocol: Any, client_data_hash: bytes
    ) -> tuple[bool, int | None]:
        """Validate optional pinUvAuthParam over client_data_hash.

        Returns (uv_verified, error_status).
        """
        if pin_uv_param is None:
            return False, None
        if not isinstance(pin_uv_param, bytes):
            return False, ERR_INVALID_PARAMETER
        if len(pin_uv_param) == 0:
            return False, ERR_PIN_INVALID
        if pin_protocol != PIN_PROTOCOL_1:
            return False, ERR_INVALID_PARAMETER
        if not self._get_pin_hash():
            return False, ERR_PIN_NOT_SET
        expected = _pin_hmac_16(self._pin_token, client_data_hash)
        if not hmac.compare_digest(pin_uv_param, expected):
            return False, ERR_PIN_AUTH_INVALID
        return True, None

    def _next_counter(self) -> int:
        if self.store is not None:
            val = self.store.next_counter()
            self._counter = val
            return val
        self._counter += 1
        return self._counter

    def _make_cred_id(self, rp_id_hash: bytes) -> tuple[bytes, ec.EllipticCurvePrivateKey]:
        nonce = secrets.token_bytes(u2f.KEY_NONCE_LEN)
        mac = u2f._key_handle_mac(self.master_key, rp_id_hash, nonce)
        key = u2f._derive_private_key(self.master_key, rp_id_hash, nonce)
        return nonce + mac, key

    def _derive_from_cred_id(
        self, rp_id_hash: bytes, cred_id: bytes
    ) -> ec.EllipticCurvePrivateKey | None:
        if len(cred_id) != u2f.KEY_HANDLE_LEN:
            return None
        nonce = cred_id[:u2f.KEY_NONCE_LEN]
        mac = cred_id[u2f.KEY_NONCE_LEN:]
        expected = u2f._key_handle_mac(self.master_key, rp_id_hash, nonce)
        if not hmac.compare_digest(mac, expected):
            return None
        return u2f._derive_private_key(self.master_key, rp_id_hash, nonce)

    def _get_resident(self, rp_id: str) -> list[dict[str, object]]:
        if self.store is not None:
            return self.store.resident_for_rp(rp_id)
        return [e for e in self._mem_resident if e.get("rp_id") == rp_id]

    def _save_resident(
        self,
        rp_id: str,
        rp_name: str,
        user_id: bytes,
        user_name: str,
        user_display_name: str,
        cred_id: bytes,
    ) -> None:
        if self.store is not None:
            self.store.upsert_resident_key(
                rp_id=rp_id,
                rp_name=rp_name,
                user_id=user_id,
                user_name=user_name,
                user_display_name=user_display_name,
                cred_id=cred_id,
            )
            return
        uid_hex = user_id.hex()
        self._mem_resident = [
            e for e in self._mem_resident
            if not (e.get("rp_id") == rp_id and e.get("user_id") == uid_hex)
        ]
        self._mem_resident.append({
            "rp_id": rp_id,
            "rp_name": rp_name,
            "user_id": uid_hex,
            "user_name": user_name,
            "user_display_name": user_display_name,
            "cred_id": cred_id.hex(),
            "auth_count": 0,
        })

    def _record_resident_use(self, cred_id: bytes) -> None:
        if self.store is not None:
            self.store.record_resident_authentication(cred_id)
            return
        ch = cred_id.hex()
        for e in self._mem_resident:
            if e.get("cred_id") == ch:
                e["auth_count"] = int(e.get("auth_count", 0)) + 1
                return

    def handle_cbor(self, payload: bytes) -> bytes:
        """Process one CTAPHID_CBOR command payload; returns status byte + CBOR."""
        if not payload:
            return bytes((ERR_INVALID_LENGTH,))
        cmd = payload[0]
        raw_params = payload[1:]

        if cmd == CMD_GET_INFO:
            return self._handle_get_info()
        if cmd == CMD_GET_NEXT_ASSERTION:
            return self._handle_get_next_assertion()
        if cmd == CMD_RESET:
            return bytes((ERR_NOT_ALLOWED,))

        if cmd not in (CMD_MAKE_CREDENTIAL, CMD_GET_ASSERTION, CMD_CLIENT_PIN):
            return bytes((ERR_INVALID_COMMAND,))

        try:
            params = cbor.decode(raw_params)
        except cbor.CBORError:
            return bytes((ERR_INVALID_CBOR,))
        if not isinstance(params, dict):
            return bytes((ERR_INVALID_CBOR,))

        if cmd == CMD_MAKE_CREDENTIAL:
            return self._handle_make_credential(params)
        if cmd == CMD_GET_ASSERTION:
            return self._handle_get_assertion(params)
        return self._handle_client_pin(params)

    def _handle_get_info(self) -> bytes:
        options: dict[str, bool] = {
            "rk": True,
            "up": True,
            "plat": False,
            "clientPin": self._get_pin_hash() is not None,
        }
        if self.internal_uv:
            options["uv"] = True
        info: dict[int, Any] = {
            0x01: ["U2F_V2", "FIDO_2_0"],
            0x03: AAGUID,
            0x04: options,
            0x05: MAX_MSG_SIZE,
            0x06: [PIN_PROTOCOL_1],
        }
        return bytes((CTAP2_OK,)) + cbor.encode(info)

    def _check_pin_hash(self, pin_hash_enc: bytes, shared_secret: bytes) -> int | None:
        """Decrypt and compare PIN hash; returns None on success or CTAP2 error."""
        retries = self._get_pin_retries()
        if retries <= 0:
            return ERR_PIN_BLOCKED
        if self._pin_auth_attempts >= 3:
            return ERR_PIN_AUTH_BLOCKED
        stored = self._get_pin_hash()
        if stored is None:
            return ERR_PIN_NOT_SET
        if len(pin_hash_enc) != 16:
            return ERR_INVALID_LENGTH
        candidate = _aes256_cbc_decrypt(shared_secret, pin_hash_enc)
        if not hmac.compare_digest(candidate, stored):
            new_retries = max(0, retries - 1)
            self._pin_auth_attempts += 1
            self._set_pin_state(stored, new_retries)
            self._ka_key = ec.generate_private_key(ec.SECP256R1())
            if new_retries == 0:
                return ERR_PIN_BLOCKED
            if self._pin_auth_attempts >= 3:
                return ERR_PIN_AUTH_BLOCKED
            return ERR_PIN_INVALID
        self._pin_auth_attempts = 0
        self._set_pin_state(stored, MAX_PIN_RETRIES)
        return None

    def _handle_client_pin(self, params: dict[int, Any]) -> bytes:
        pin_protocol = params.get(1)
        sub_cmd = params.get(2)
        if pin_protocol != PIN_PROTOCOL_1:
            return bytes((ERR_INVALID_PARAMETER,))

        if sub_cmd == PIN_SUB_GET_RETRIES:
            return bytes((CTAP2_OK,)) + cbor.encode({3: self._get_pin_retries()})

        if sub_cmd == PIN_SUB_GET_KEY_AGREEMENT:
            ka_cose = cose_public_key(self._ka_key, alg=COSE_ALG_ECDH_ES_HKDF_256)
            return bytes((CTAP2_OK,)) + cbor.encode({1: ka_cose})

        if sub_cmd == PIN_SUB_SET_PIN:
            if self._get_pin_hash() is not None:
                return bytes((ERR_NOT_ALLOWED,))
            key_agreement = params.get(3)
            pin_auth = params.get(4)
            new_pin_enc = params.get(5)
            if not (isinstance(pin_auth, bytes) and isinstance(new_pin_enc, bytes)):
                return bytes((ERR_MISSING_PARAMETER,))
            if len(new_pin_enc) < 64 or len(new_pin_enc) % 16 != 0:
                return bytes((ERR_INVALID_LENGTH,))
            shared = self._shared_secret(key_agreement)
            if shared is None:
                return bytes((ERR_INVALID_PARAMETER,))
            if not hmac.compare_digest(pin_auth, _pin_hmac_16(shared, new_pin_enc)):
                return bytes((ERR_PIN_AUTH_INVALID,))
            pin_bytes = _aes256_cbc_decrypt(shared, new_pin_enc).rstrip(b"\x00")
            try:
                pin_str = pin_bytes.decode("utf-8")
            except UnicodeDecodeError:
                return bytes((ERR_PIN_POLICY_VIOLATION,))
            if len(pin_str.encode("utf-8")) < 4 or len(pin_str.encode("utf-8")) > 63:
                return bytes((ERR_PIN_POLICY_VIOLATION,))
            pin_hash = hashlib.sha256(pin_bytes).digest()[:16]
            self._pin_auth_attempts = 0
            self._set_pin_state(pin_hash, MAX_PIN_RETRIES)
            return bytes((CTAP2_OK,))

        if sub_cmd == PIN_SUB_CHANGE_PIN:
            if self._get_pin_hash() is None:
                return bytes((ERR_PIN_NOT_SET,))
            key_agreement = params.get(3)
            pin_auth = params.get(4)
            new_pin_enc = params.get(5)
            pin_hash_enc = params.get(6)
            if not (isinstance(pin_auth, bytes) and isinstance(new_pin_enc, bytes)
                    and isinstance(pin_hash_enc, bytes)):
                return bytes((ERR_MISSING_PARAMETER,))
            if len(new_pin_enc) < 64 or len(new_pin_enc) % 16 != 0:
                return bytes((ERR_INVALID_LENGTH,))
            shared = self._shared_secret(key_agreement)
            if shared is None:
                return bytes((ERR_INVALID_PARAMETER,))
            if not hmac.compare_digest(pin_auth, _pin_hmac_16(shared, new_pin_enc + pin_hash_enc)):
                return bytes((ERR_PIN_AUTH_INVALID,))
            err = self._check_pin_hash(pin_hash_enc, shared)
            if err is not None:
                return bytes((err,))
            pin_bytes = _aes256_cbc_decrypt(shared, new_pin_enc).rstrip(b"\x00")
            try:
                pin_str = pin_bytes.decode("utf-8")
            except UnicodeDecodeError:
                return bytes((ERR_PIN_POLICY_VIOLATION,))
            if len(pin_str.encode("utf-8")) < 4 or len(pin_str.encode("utf-8")) > 63:
                return bytes((ERR_PIN_POLICY_VIOLATION,))
            pin_hash = hashlib.sha256(pin_bytes).digest()[:16]
            self._set_pin_state(pin_hash, MAX_PIN_RETRIES)
            return bytes((CTAP2_OK,))

        if sub_cmd == PIN_SUB_GET_PIN_TOKEN:
            key_agreement = params.get(3)
            pin_hash_enc = params.get(6)
            if not isinstance(pin_hash_enc, bytes):
                return bytes((ERR_MISSING_PARAMETER,))
            shared = self._shared_secret(key_agreement)
            if shared is None:
                return bytes((ERR_INVALID_PARAMETER,))
            err = self._check_pin_hash(pin_hash_enc, shared)
            if err is not None:
                return bytes((err,))
            enc_token = _aes256_cbc_encrypt(shared, self._pin_token)
            return bytes((CTAP2_OK,)) + cbor.encode({2: enc_token})

        return bytes((ERR_INVALID_COMMAND,))

    def _handle_make_credential(self, params: dict[int, Any]) -> bytes:
        self._pending_assertions.clear()
        client_data_hash = params.get(1)
        rp = params.get(2)
        user = params.get(3)
        cred_params = params.get(4)
        exclude_list = params.get(5)
        options = params.get(7) or {}
        pin_uv_param = params.get(8)
        pin_protocol = params.get(9)

        if (
            not isinstance(client_data_hash, bytes)
            or len(client_data_hash) != 32
            or not isinstance(rp, dict)
            or not isinstance(rp.get("id"), str)
            or not isinstance(user, dict)
            or not isinstance(user.get("id"), bytes)
            or cred_params is None
        ):
            return bytes((ERR_MISSING_PARAMETER,))

        if not _supports_es256(cred_params):
            return bytes((ERR_UNSUPPORTED_ALGORITHM,))

        uv_verified, pin_err = self._verify_pin_uv_param(
            pin_uv_param, pin_protocol, client_data_hash
        )
        if pin_err is not None:
            return bytes((pin_err,))

        rp_id = rp["id"]
        rp_name = str(rp.get("name") or rp_id)
        rp_id_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
        user_id = user["id"]
        user_name = str(user.get("name") or "")
        user_display = str(user.get("displayName") or user_name)
        is_rk = bool(isinstance(options, dict) and options.get("rk", False))
        req_uv = bool(isinstance(options, dict) and options.get("uv", False))
        has_pin = self._get_pin_hash() is not None

        if req_uv and not uv_verified and not self.internal_uv:
            return bytes((ERR_PIN_REQUIRED if has_pin else ERR_INVALID_OPTION,))
        if has_pin and not uv_verified and rp_id != ".dummy":
            return bytes((ERR_PIN_REQUIRED,))

        # Check excludeList before creating a new credential.
        for excluded_id in _extract_cred_ids(exclude_list):
            if self._derive_from_cred_id(rp_id_hash, excluded_id) is not None:
                if not self._confirm("EXCLUDE_CHECK", rp_id, user_name or user_display):
                    return bytes((ERR_OPERATION_DENIED,))
                return bytes((ERR_CREDENTIAL_EXCLUDED,))

        kind = "PASSKEY_CREATE" if is_rk else "MAKE_CREDENTIAL"
        if not self._confirm(kind, rp_id, user_name or user_display):
            return bytes((ERR_OPERATION_DENIED,))

        cred_id, user_key = self._make_cred_id(rp_id_hash)
        # Skip persisting Chromium's GetTouch() ".dummy" probe.
        if rp_id != ".dummy":
            if is_rk:
                self._save_resident(rp_id, rp_name, user_id, user_name, user_display, cred_id)
            elif self.store is not None:
                self.store.record_registration(rp_id_hash, cred_id, label=rp_id)

        counter = self._next_counter()
        flags = FLAG_UP | FLAG_AT | (FLAG_UV if (uv_verified or self.internal_uv) else 0x00)
        cose_bytes = cbor.encode(cose_public_key(user_key))
        attested_data = AAGUID + struct.pack(">H", len(cred_id)) + cred_id + cose_bytes
        auth_data = rp_id_hash + bytes((flags,)) + struct.pack(">I", counter) + attested_data

        # Packed self-attestation: signed with the newly generated credential key.
        sig = user_key.sign(auth_data + client_data_hash, ec.ECDSA(hashes.SHA256()))
        resp: dict[int, Any] = {
            1: "packed",
            2: auth_data,
            3: {"alg": COSE_ALG_ES256, "sig": sig},
        }
        return bytes((CTAP2_OK,)) + cbor.encode(resp)

    def _handle_get_assertion(self, params: dict[int, Any]) -> bytes:
        self._pending_assertions.clear()
        rp_id = params.get(1)
        client_data_hash = params.get(2)
        allow_list = params.get(3)
        options = params.get(5) or {}
        pin_uv_param = params.get(6)
        pin_protocol = params.get(7)

        if (
            not isinstance(rp_id, str)
            or not isinstance(client_data_hash, bytes)
            or len(client_data_hash) != 32
        ):
            return bytes((ERR_MISSING_PARAMETER,))

        uv_verified, pin_err = self._verify_pin_uv_param(
            pin_uv_param, pin_protocol, client_data_hash
        )
        if pin_err is not None:
            return bytes((pin_err,))

        req_uv = bool(isinstance(options, dict) and options.get("uv", False))
        has_pin = self._get_pin_hash() is not None
        if req_uv and not uv_verified and not self.internal_uv:
            return bytes((ERR_PIN_REQUIRED if has_pin else ERR_INVALID_OPTION,))

        rp_id_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
        resident_by_id = {
            bytes.fromhex(str(e["cred_id"])): e for e in self._get_resident(rp_id)
        }

        matches: list[tuple[bytes, ec.EllipticCurvePrivateKey, dict[str, object] | None]] = []
        if allow_list is not None:
            for cand_id in _extract_cred_ids(allow_list):
                key = self._derive_from_cred_id(rp_id_hash, cand_id)
                if key is not None:
                    matches.append((cand_id, key, resident_by_id.get(cand_id)))
        else:
            # Passwordless passkey lookup: return resident keys for this RP.
            for entry in self._get_resident(rp_id):
                cand_id = bytes.fromhex(str(entry["cred_id"]))
                key = self._derive_from_cred_id(rp_id_hash, cand_id)
                if key is not None:
                    matches.append((cand_id, key, entry))

        if not matches:
            return bytes((ERR_NO_CREDENTIALS,))

        require_up = bool(options.get("up", True)) if isinstance(options, dict) else True
        first_user = matches[0][2]
        user_label = str(first_user.get("user_name") or first_user.get("user_display_name") or "") if first_user else ""
        if require_up:
            kind = "PASSKEY_LOGIN" if first_user else "GET_ASSERTION"
            if not self._confirm(kind, rp_id, user_label):
                return bytes((ERR_OPERATION_DENIED,))

        set_uv = uv_verified or (self.internal_uv and (require_up or req_uv))
        flags = (FLAG_UP if require_up else 0x00) | (FLAG_UV if set_uv else 0x00)
        include_user_details = (not has_pin) or uv_verified or self.internal_uv
        built: list[tuple[bytes, dict[str, Any]]] = []
        for cand_id, key, res_entry in matches:
            counter = self._next_counter()
            if res_entry is not None:
                self._record_resident_use(cand_id)
            elif self.store is not None:
                self.store.record_authentication(rp_id_hash, cand_id)

            auth_data = rp_id_hash + bytes((flags,)) + struct.pack(">I", counter)
            sig = key.sign(auth_data + client_data_hash, ec.ECDSA(hashes.SHA256()))
            resp_map: dict[int, Any] = {
                1: {"type": "public-key", "id": cand_id},
                2: auth_data,
                3: sig,
            }
            if res_entry is not None:
                user_map: dict[str, Any] = {"id": bytes.fromhex(str(res_entry["user_id"]))}
                if include_user_details:
                    if res_entry.get("user_name"):
                        user_map["name"] = str(res_entry["user_name"])
                    if res_entry.get("user_display_name"):
                        user_map["displayName"] = str(res_entry["user_display_name"])
                resp_map[4] = user_map
            built.append((cand_id, resp_map))

        first_map = built[0][1]
        if len(built) > 1:
            first_map[5] = len(built)
            self._pending_assertions = built[1:]
        return bytes((CTAP2_OK,)) + cbor.encode(first_map)

    def _handle_get_next_assertion(self) -> bytes:
        if not self._pending_assertions:
            return bytes((ERR_NOT_ALLOWED,))
        _, resp_map = self._pending_assertions.pop(0)
        return bytes((CTAP2_OK,)) + cbor.encode(resp_map)
