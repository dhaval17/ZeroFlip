# ZeroFlip U2F / FIDO2

A software **FIDO2 (CTAP2.0) + FIDO U2F (CTAP1)** security key over the Pi
Zero 2 W's USB gadget port (`/dev/hidg0`), using 64-byte FIDO HID reports
(`0xF1D0`/`0x01`) and Python's `cryptography` library.

> **Learning / development key only.** The master secret, self-signed
> attestation key, client PIN hash, resident passkeys, and monotonic counter
> are stored on the SD card (`u2f/state/u2f_state.json`, mode `0600`), not in
> a hardware secure element. Do **not** use this to protect real accounts —
> test against `https://webauthn.io` or `https://demo.yubico.com`.

## What It Supports

- **CTAPHID framing** ([`ctaphid.py`](ctaphid.py)): 64-byte init/continuation
  packet assembly, channel allocation, `INIT` (`CAPABILITY_WINK |
  CAPABILITY_CBOR = 0x05`), `PING`, `WINK`, `LOCK`, `MSG`, `CBOR`, `CANCEL`,
  `ERROR`, and `KEEPALIVE` helpers.
- **FIDO2 / CTAP2.0** ([`ctap2.py`](ctap2.py), [`cbor.py`](cbor.py)):
  - Pure-stdlib canonical CBOR encoder/decoder
  - `authenticatorGetInfo` (`0x04`): `U2F_V2` + `FIDO_2_0`, `rk=True`,
    `up=True`, `plat=False`, `clientPin`, `pinProtocols: [1]`
  - `authenticatorMakeCredential` (`0x01`): packed self-attestation (`ES256`),
    `excludeList`, resident keys (passkeys), deterministic dev AAGUID
    (`11ead3bc-d240-1b12-8b95-f5a400ef34ab`)
  - `authenticatorGetAssertion` (`0x02`) & `authenticatorGetNextAssertion`
    (`0x08`): `allowList` lookup **and** passwordless resident-key login
    (including assertions for keys originally registered via CTAP1)
  - `authenticatorClientPIN` (`0x06`, PIN/UV Auth Protocol 1):
    `getRetries`, `getKeyAgreement`, `setPIN`, `changePIN`, `getPINToken`
    (ECDH P-256 + SHA-256 + AES-256-CBC + HMAC-SHA256)
  - `authenticatorReset` (`0x07`): refused over USB (`ERR_NOT_ALLOWED`) — use
    the menu or `reset-state` instead
  - `.dummy` `GetTouch()` probes are answered without polluting
    `u2f_state.json`
- **U2F / CTAP1** ([`u2f.py`](u2f.py)):
  - `U2F_VERSION` (`U2F_V2`)
  - `U2F_REGISTER` (generates a P-256 keypair, returns a 64-byte stateless
    HMAC-authenticated key handle bound to `app_param`, self-signed X.509
    attestation cert, and ECDSA-SHA256 signature)
  - `U2F_AUTHENTICATE` (`check-only`, `enforce-UP`, and `dont-enforce-UP`)
    with monotonic persisted counter
  - Pass `--ctap1-only` to disable CTAP2 and advertise classic U2F only.
- **Short- and extended-length APDUs** (browsers commonly send extended-length
  APDUs over CTAPHID).
- **Headless user presence**: non-blocking CTAP1 polling (`SW 0x6985` while
  waiting, `0x9000` on the next poll) and threaded CTAP2 `CTAPHID_KEEPALIVE`
  (`STATUS_UPNEEDED` every 100 ms) so `CTAPHID_CANCEL` aborts cleanly.

## What It Does Not Do

- **No hardware secure element.** Secrets live on disk in
  `u2f/state/u2f_state.json`.
- **No CTAP2.1 extensions** (`credProtect`, `hmac-secret`/PRF,
  `credentialManagement`, PIN/UV Protocol 2) yet.
- **Cannot run alongside host mode.** Like BadUSB, it needs
  `dtoverlay=dwc2,dr_mode=otg` (or `peripheral`) on the Pi's `USB` port
  (reboot required to switch away from host mode used by BadBLE / nRF
  Sniffer).

## Setup & Demo Tests

1. **Enable USB gadget mode** (if `ls /sys/class/udc` is empty):
   - Menu: **U2F → Enable USB gadget mode** (same helper as BadUSB), then
     reboot.
2. **Plug the Pi's `USB` port** (not `PWR IN`) into your computer with a data
   cable.
3. **Start the gadget and run the key**:
   ```bash
   sudo u2f/setup_u2f_gadget.sh
   sudo python3 u2f/zeroflip_u2f.py run
   ```
   Or use the ZeroFlip menu: **U2F → Run U2F security key**.
   *(For scripted lab tests only, pass `--auto-approve` to skip the prompt.
   For browsers/webviews that lack a native PIN popup modal, `--internal-uv`
   advertises built-in `uv=true` in dev mode so `residentKey: "required"` and
   passwordless logins can still be exercised.)*
4. **Passkey test on `https://webauthn.io`**:
   - Open **Advanced Settings**: Attachment = *Cross-Platform*, Discoverable
     Credential = *Required*, User Verification = *Discouraged* (or *Required*
     to exercise ClientPIN on desktop Chrome/Firefox), Attestation = *Direct*.
   - Enter a username (e.g. `zeroflip-passkey`) and click **Register**.
   - On desktop Chrome/Firefox you will be prompted to create a PIN on the key
     via `ClientPIN` Protocol 1; approve on the Pi with **`Enter`**.
   - Clear the username field completely and click **Authenticate** to perform
     a passwordless passkey login.
5. **Yubico WebAuthn demo (`https://demo.yubico.com/webauthn-technical/registration`)**:
   - Click **NEXT**, press **`Enter`** on the Pi, and expect **Registration
     successful** with `fmt: "packed"`, `alg: -7` (`secp256r1`), and AAGUID
     `11ead3bc-d240-1b12-8b95-f5a400ef34ab`.
   - Click **AUTHENTICATE** → **NEXT**, press **`Enter`** on the Pi again,
     and expect **Authentication successful!** with an incremented
     `signatureCounter`.

### Why does it say "Device not verified" / "Unknown device"?

This is expected and **does not mean the test failed** — both registration and
login still succeed (`"success": true`).

During `U2F_REGISTER`, the key sends its attestation certificate
(`CN=ZeroFlip U2F Dev Key`). Sites like `demo.yubico.com` check that
certificate against the **FIDO Metadata Service (MDS)** (or a vendor database)
to identify the manufacturer and model (for example, *"YubiKey 5"*). Because
ZeroFlip generates its own fresh self-signed dev certificate — rather than
being a FIDO-certified hardware key or spoofing a real vendor's cert — the site
honestly reports **`Unknown device` / `Device not verified`**.

Actual authentication security uses the **per-site P-256 user key** derived
during registration, not the attestation certificate.

To switch back to the BadUSB keyboard gadget:
```bash
sudo u2f/teardown_u2f_gadget.sh
sudo badusb/setup_gadget.sh
```

## CLI & Tests

```bash
./zeroflip_u2f.py status
./zeroflip_u2f.py keys             # dev cert fingerprint, counter & saved registrations
./zeroflip_u2f.py keys --label 1 demo.yubico.com  # attach a friendly label
./zeroflip_u2f.py self-test        # full in-memory CTAPHID + crypto check
sudo ./zeroflip_u2f.py run -v 3    # verbosity 1..4 (summary .. raw 64B HID hex)
sudo ./zeroflip_u2f.py run --ctap1-only    # advertise U2F/CTAP1 only
sudo ./zeroflip_u2f.py run --internal-uv   # dev/test only: built-in uv=true
./zeroflip_u2f.py reset-state
cd u2f && python3 -m unittest discover -s tests -v
```

`u2f/state/` is ignored by git so local master keys never leave the device.
