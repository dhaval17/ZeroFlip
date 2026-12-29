"""Unit tests for FIDO2 / CTAP2.0 (passkeys & resident credentials)."""

import contextlib
import hashlib
import io
import os
import struct
import sys
import tempfile
import unittest

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cbor                                                   # noqa: E402
import ctap2                                                  # noqa: E402
import ctaphid                                                # noqa: E402
import u2f                                                    # noqa: E402
import zeroflip_u2f as zu                                     # noqa: E402


def _parse_auth_data_cred(auth_data: bytes):
    rp_hash = auth_data[:32]
    flags = auth_data[32]
    counter = struct.unpack_from(">I", auth_data, 33)[0]
    aaguid = auth_data[37:53]
    cred_len = struct.unpack_from(">H", auth_data, 53)[0]
    cred_id = auth_data[55:55 + cred_len]
    cose_key = cbor.decode(auth_data[55 + cred_len:])
    return rp_hash, flags, counter, aaguid, cred_id, cose_key


def _pub_from_cose(cose_key: dict) -> ec.EllipticCurvePublicKey:
    x = int.from_bytes(cose_key[-2], "big")
    y = int.from_bytes(cose_key[-3], "big")
    return ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()


class CTAP2Tests(unittest.TestCase):

    def _make_cred_req(self, rp_id="webauthn.io", user_id=b"\x01\x02\x03",
                       user_name="alice", rk=True, exclude=None, algs=(-7,)):
        params = {
            1: b"\x11" * 32,
            2: {"id": rp_id, "name": rp_id},
            3: {"id": user_id, "name": user_name, "displayName": user_name.title()},
            4: [{"type": "public-key", "alg": a} for a in algs],
            7: {"rk": rk},
        }
        if exclude is not None:
            params[5] = [{"type": "public-key", "id": cid} for cid in exclude]
        return bytes((ctap2.CMD_MAKE_CREDENTIAL,)) + cbor.encode(params)

    def _get_assertion_req(self, rp_id="webauthn.io", challenge=b"\x22" * 32,
                           allow=None, up=True):
        params = {1: rp_id, 2: challenge, 5: {"up": up}}
        if allow is not None:
            params[3] = [{"type": "public-key", "id": cid} for cid in allow]
        return bytes((ctap2.CMD_GET_ASSERTION,)) + cbor.encode(params)

    def test_get_info_advertises_fido2_and_resident_keys(self):
        tok = ctap2.CTAP2Token()
        raw = tok.handle_cbor(bytes((ctap2.CMD_GET_INFO,)))
        self.assertEqual(raw[0], ctap2.CTAP2_OK)
        info = cbor.decode(raw[1:])
        self.assertIn("FIDO_2_0", info[1])
        self.assertIn("U2F_V2", info[1])
        self.assertEqual(info[3], ctap2.AAGUID)
        self.assertTrue(info[4]["rk"])
        self.assertTrue(info[4]["up"])
        self.assertFalse(info[4]["plat"])
        self.assertFalse(info[4]["clientPin"])
        self.assertNotIn("uv", info[4])
        self.assertEqual(info[6], [ctap2.PIN_PROTOCOL_1])

    def test_dummy_probe_not_saved_to_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = u2f.StateStore(tmp)
            tok = ctap2.CTAP2Token(store=store, confirm=lambda a, r, u: True)
            raw = tok.handle_cbor(self._make_cred_req(rp_id=".dummy", user_name="dummy", rk=False))
            self.assertEqual(raw[0], ctap2.CTAP2_OK)
            self.assertEqual(store.registrations, [])
            self.assertEqual(store.resident_keys, [])

    def test_internal_uv_flag_sets_uv_bit(self):
        tok = ctap2.CTAP2Token(confirm=lambda a, r, u: True, internal_uv=True)
        info = cbor.decode(tok.handle_cbor(bytes((ctap2.CMD_GET_INFO,)))[1:])
        self.assertTrue(info[4]["uv"])
        reg = cbor.decode(tok.handle_cbor(self._make_cred_req(rk=True))[1:])
        self.assertTrue(reg[2][32] & ctap2.FLAG_UV)
        ga = cbor.decode(tok.handle_cbor(self._get_assertion_req())[1:])
        self.assertTrue(ga[2][32] & ctap2.FLAG_UV)

    def test_client_pin_protocol_1_full_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = u2f.StateStore(tmp)
            tok = ctap2.CTAP2Token(store=store, confirm=lambda a, r, u: True)

            def client_pin(payload: dict) -> bytes:
                return tok.handle_cbor(bytes((ctap2.CMD_CLIENT_PIN,)) + cbor.encode(payload))

            # 1. Fetch key agreement + retries.
            ka_resp = cbor.decode(client_pin({1: 1, 2: ctap2.PIN_SUB_GET_KEY_AGREEMENT})[1:])
            auth_pub = ctap2._cose_to_p256_public_key(ka_resp[1])
            plat_priv = ec.generate_private_key(ec.SECP256R1())
            plat_cose = ctap2.cose_public_key(plat_priv, alg=ctap2.COSE_ALG_ECDH_ES_HKDF_256)
            shared = hashlib.sha256(plat_priv.exchange(ec.ECDH(), auth_pub)).digest()
            retries = cbor.decode(client_pin({1: 1, 2: ctap2.PIN_SUB_GET_RETRIES})[1:])[3]
            self.assertEqual(retries, 8)

            # 2. Set PIN "123456".
            pin_bytes = b"123456"
            padded = pin_bytes + b"\x00" * (64 - len(pin_bytes))
            new_pin_enc = ctap2._aes256_cbc_encrypt(shared, padded)
            pin_auth = ctap2._pin_hmac_16(shared, new_pin_enc)
            self.assertEqual(
                client_pin({1: 1, 2: ctap2.PIN_SUB_SET_PIN, 3: plat_cose, 4: pin_auth, 5: new_pin_enc}),
                bytes((ctap2.CTAP2_OK,)),
            )
            info = cbor.decode(tok.handle_cbor(bytes((ctap2.CMD_GET_INFO,)))[1:])
            self.assertTrue(info[4]["clientPin"])

            # 3. Wrong PIN decrements retries.
            bad_hash_enc = ctap2._aes256_cbc_encrypt(shared, hashlib.sha256(b"0000").digest()[:16])
            self.assertEqual(
                client_pin({1: 1, 2: ctap2.PIN_SUB_GET_PIN_TOKEN, 3: plat_cose, 6: bad_hash_enc}),
                bytes((ctap2.ERR_PIN_INVALID,)),
            )
            self.assertEqual(
                cbor.decode(client_pin({1: 1, 2: ctap2.PIN_SUB_GET_RETRIES})[1:])[3], 7
            )

            # Re-fetch key agreement after wrong PIN (keypair rotates per spec).
            ka_resp = cbor.decode(client_pin({1: 1, 2: ctap2.PIN_SUB_GET_KEY_AGREEMENT})[1:])
            auth_pub = ctap2._cose_to_p256_public_key(ka_resp[1])
            shared = hashlib.sha256(plat_priv.exchange(ec.ECDH(), auth_pub)).digest()

            # 4. Correct PIN returns encrypted pinToken & resets retries.
            good_hash_enc = ctap2._aes256_cbc_encrypt(shared, hashlib.sha256(pin_bytes).digest()[:16])
            tok_resp = client_pin({1: 1, 2: ctap2.PIN_SUB_GET_PIN_TOKEN, 3: plat_cose, 6: good_hash_enc})
            self.assertEqual(tok_resp[0], ctap2.CTAP2_OK)
            pin_token = ctap2._aes256_cbc_decrypt(shared, cbor.decode(tok_resp[1:])[2])
            self.assertEqual(
                cbor.decode(client_pin({1: 1, 2: ctap2.PIN_SUB_GET_RETRIES})[1:])[3], 8
            )

            # 5. MakeCredential without pinUvAuthParam fails with ERR_PIN_REQUIRED.
            self.assertEqual(
                tok.handle_cbor(self._make_cred_req(rk=True)),
                bytes((ctap2.ERR_PIN_REQUIRED,)),
            )

            # 6. MakeCredential WITH valid pinUvAuthParam sets FLAG_UV.
            cdh = b"\x11" * 32
            mc_params = {
                1: cdh,
                2: {"id": "webauthn.io", "name": "webauthn.io"},
                3: {"id": b"\x01", "name": "alice", "displayName": "Alice"},
                4: [{"type": "public-key", "alg": -7}],
                7: {"rk": True},
                8: ctap2._pin_hmac_16(pin_token, cdh),
                9: 1,
            }
            mc_raw = tok.handle_cbor(bytes((ctap2.CMD_MAKE_CREDENTIAL,)) + cbor.encode(mc_params))
            self.assertEqual(mc_raw[0], ctap2.CTAP2_OK)
            mc = cbor.decode(mc_raw[1:])
            self.assertTrue(mc[2][32] & ctap2.FLAG_UV)

            # 7. Passwordless GetAssertion WITHOUT pinUvAuthParam omits username.
            ga_unauth = cbor.decode(tok.handle_cbor(self._get_assertion_req())[1:])
            self.assertFalse(ga_unauth[2][32] & ctap2.FLAG_UV)
            self.assertEqual(ga_unauth[4], {"id": b"\x01"})

            # 8. Passwordless GetAssertion WITH valid pinUvAuthParam sets FLAG_UV & returns name.
            ga_params = {
                1: "webauthn.io",
                2: b"\x22" * 32,
                6: ctap2._pin_hmac_16(pin_token, b"\x22" * 32),
                7: 1,
            }
            ga_auth = cbor.decode(tok.handle_cbor(bytes((ctap2.CMD_GET_ASSERTION,)) + cbor.encode(ga_params))[1:])
            self.assertTrue(ga_auth[2][32] & ctap2.FLAG_UV)
            self.assertEqual(ga_auth[4]["name"], "alice")

            # 9. Change PIN from "123456" to "654321".
            new_pin = b"654321"
            new_enc2 = ctap2._aes256_cbc_encrypt(shared, new_pin + b"\x00" * (64 - len(new_pin)))
            chg_auth = ctap2._pin_hmac_16(shared, new_enc2 + good_hash_enc)
            self.assertEqual(
                client_pin({
                    1: 1, 2: ctap2.PIN_SUB_CHANGE_PIN,
                    3: plat_cose, 4: chg_auth, 5: new_enc2, 6: good_hash_enc,
                }),
                bytes((ctap2.CTAP2_OK,)),
            )
            new_hash_enc = ctap2._aes256_cbc_encrypt(shared, hashlib.sha256(new_pin).digest()[:16])
            self.assertEqual(
                client_pin({1: 1, 2: ctap2.PIN_SUB_GET_PIN_TOKEN, 3: plat_cose, 6: new_hash_enc})[0],
                ctap2.CTAP2_OK,
            )

    def test_make_credential_and_passwordless_passkey_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = u2f.StateStore(tmp)
            tok = ctap2.CTAP2Token(store=store, confirm=lambda a, r, u: True)

            raw = tok.handle_cbor(self._make_cred_req(rp_id="webauthn.io", user_name="alice", rk=True))
            self.assertEqual(raw[0], ctap2.CTAP2_OK)
            resp = cbor.decode(raw[1:])
            self.assertEqual(resp[1], "packed")
            auth_data = resp[2]
            att_stmt = resp[3]
            rp_hash, flags, counter, aaguid, cred_id, cose_key = _parse_auth_data_cred(auth_data)
            self.assertEqual(rp_hash, hashlib.sha256(b"webauthn.io").digest())
            self.assertEqual(flags, ctap2.FLAG_UP | ctap2.FLAG_AT)
            self.assertEqual(counter, 1)
            self.assertEqual(aaguid, ctap2.AAGUID)
            self.assertEqual(att_stmt["alg"], -7)

            # Verify packed self-attestation signature with the embedded COSE public key.
            pub = _pub_from_cose(cose_key)
            pub.verify(att_stmt["sig"], auth_data + (b"\x11" * 32), ec.ECDSA(hashes.SHA256()))

            # Exclude list blocks duplicate registration.
            dup = tok.handle_cbor(self._make_cred_req(exclude=[cred_id]))
            self.assertEqual(dup, bytes((ctap2.ERR_CREDENTIAL_EXCLUDED,)))

            # Reload from disk and perform passwordless assertion (no allowList!).
            store2 = u2f.StateStore(tmp)
            tok2 = ctap2.CTAP2Token(store=store2, confirm=lambda a, r, u: True)
            ch = b"\x99" * 32
            assert_raw = tok2.handle_cbor(self._get_assertion_req(rp_id="webauthn.io", challenge=ch))
            self.assertEqual(assert_raw[0], ctap2.CTAP2_OK)
            aresp = cbor.decode(assert_raw[1:])
            self.assertEqual(aresp[1]["id"], cred_id)
            self.assertEqual(aresp[4]["name"], "alice")
            a_data = aresp[2]
            self.assertEqual(a_data[32], ctap2.FLAG_UP)
            a_counter = struct.unpack_from(">I", a_data, 33)[0]
            self.assertEqual(a_counter, 2)
            pub.verify(aresp[3], a_data + ch, ec.ECDSA(hashes.SHA256()))

            # `keys` displays the resident passkey cleanly without truncation.
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(zu.main(["keys", "--state-dir", tmp]), 0)
            self.assertIn("passkey(s)", buf.getvalue())
            self.assertIn("alice", buf.getvalue())
            self.assertIn(cred_id.hex(), buf.getvalue())

    def test_ctap1_credential_works_via_ctap2_allow_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = u2f.StateStore(tmp)
            u2f_tok = u2f.U2FToken(store=store, confirm=lambda a, p: True)
            rp_id = "demo.yubico.com"
            app = hashlib.sha256(rp_id.encode()).digest()
            reg = u2f_tok.handle_apdu(b"\x00\x01\x00\x00\x00\x00\x40" + (b"\x01" * 32) + app + b"\x00\x00")
            self.assertEqual(reg[-2:], b"\x90\x00")
            user_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), reg[1:66])
            kh = reg[67:67 + reg[66]]

            c2 = ctap2.CTAP2Token(store=store, confirm=lambda a, r, u: True)
            ch = b"\x55" * 32
            raw = c2.handle_cbor(self._get_assertion_req(rp_id=rp_id, challenge=ch, allow=[kh]))
            self.assertEqual(raw[0], ctap2.CTAP2_OK)
            aresp = cbor.decode(raw[1:])
            user_pub.verify(aresp[3], aresp[2] + ch, ec.ECDSA(hashes.SHA256()))

    def test_server_advertises_cbor_capability_when_enabled(self):
        out = []
        store = None
        srv = zu.U2FServer(
            u2f.U2FToken(confirm=lambda a, p: True),
            out.append,
            ctap2_token=ctap2.CTAP2Token(store=store),
        )
        for pkt in ctaphid.encode_message(ctaphid.CID_BROADCAST, ctaphid.CMD_INIT, b"\x01" * 8):
            srv.handle_report(pkt)
        init_msg = ctaphid.Assembler().feed(out[0])
        self.assertTrue(init_msg.payload[16] & ctaphid.CAPABILITY_CBOR)

    def test_unsupported_algorithm_and_denied_up_and_no_credentials(self):
        tok = ctap2.CTAP2Token(confirm=lambda a, r, u: False)
        self.assertEqual(
            tok.handle_cbor(self._make_cred_req(algs=(-257,))),
            bytes((ctap2.ERR_UNSUPPORTED_ALGORITHM,)),
        )
        self.assertEqual(
            tok.handle_cbor(self._make_cred_req()),
            bytes((ctap2.ERR_OPERATION_DENIED,)),
        )
        self.assertEqual(
            tok.handle_cbor(self._get_assertion_req(rp_id="unknown.example")),
            bytes((ctap2.ERR_NO_CREDENTIALS,)),
        )
        self.assertEqual(
            tok.handle_cbor(bytes((ctap2.CMD_RESET,))),
            bytes((ctap2.ERR_NOT_ALLOWED,)),
        )

    def test_multiple_resident_keys_use_get_next_assertion(self):
        tok = ctap2.CTAP2Token(confirm=lambda a, r, u: True)
        tok.handle_cbor(self._make_cred_req(user_id=b"\x01", user_name="alice"))
        tok.handle_cbor(self._make_cred_req(user_id=b"\x02", user_name="bob"))
        first = cbor.decode(tok.handle_cbor(self._get_assertion_req())[1:])
        self.assertEqual(first[5], 2)
        second = cbor.decode(tok.handle_cbor(bytes((ctap2.CMD_GET_NEXT_ASSERTION,)))[1:])
        names = {first[4]["name"], second[4]["name"]}
        self.assertEqual(names, {"alice", "bob"})
        self.assertEqual(
            tok.handle_cbor(bytes((ctap2.CMD_GET_NEXT_ASSERTION,))),
            bytes((ctap2.ERR_NOT_ALLOWED,)),
        )


if __name__ == "__main__":
    unittest.main()
