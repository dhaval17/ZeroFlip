# ZeroFlip U2F

A software **FIDO U2F (CTAP1)** security key over the Pi Zero 2 W's USB
gadget port (`/dev/hidg0`), using 64-byte FIDO HID reports (`0xF1D0`/`0x01`)
and Python's `cryptography` library.

> **Learning / development key only.** The master secret, self-signed
> attestation key, and monotonic counter are stored on the SD card
> (`u2f/state/u2f_state.json`, mode `0600`), not in a hardware secure element.
> Do **not** use this to protect real accounts — test against
> `https://demo.yubico.com` or `https://webauthn.io`.

## What It Supports

- **CTAPHID framing** ([`ctaphid.py`](ctaphid.py)): 64-byte init/continuation
  packet assembly, channel allocation, `INIT`, `PING`, `WINK`, `LOCK`, `MSG`,
  `CANCEL`, `ERROR`, and `KEEPALIVE` helpers.
- **U2F / CTAP1 APDUs** ([`u2f.py`](u2f.py)):
  - `U2F_VERSION` (`U2F_V2`)
  - `U2F_REGISTER` (generates a P-256 keypair, returns a 64-byte stateless
    HMAC-authenticated key handle bound to `app_param`, self-signed X.509
    attestation cert, and ECDSA-SHA256 signature)
  - `U2F_AUTHENTICATE` (`check-only`, `enforce-UP`, and `dont-enforce-UP`)
    with monotonic persisted counter
- **Short- and extended-length APDUs** (browsers commonly send extended-length
  APDUs over CTAPHID).
- **Headless user presence**: non-blocking CTAP1 polling (`SW 0x6985` while
  waiting, `0x9000` on the next poll after pressing `Enter` or `n` + `Enter` in
  the terminal).

## What It Does Not Do

- **Not CTAP2 / passkeys / resident keys.** `CTAPHID_INIT` deliberately omits
  `CAPABILITY_CBOR`, so browsers treat it as a classic U2F (CTAP1) key.
- **Cannot run alongside host mode.** Like BadUSB, it needs
  `dtoverlay=dwc2,dr_mode=peripheral` on the Pi's `USB` port (reboot required
  to switch away from host mode used by BadBLE / nRF Sniffer).

## Setup & Demo Test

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
   *(For scripted lab tests only, pass `--auto-approve` to skip the prompt.)*
4. **Run the Yubico WebAuthn demo**:
   - Open **`https://demo.yubico.com/webauthn-technical/registration`**.
     (If testing on **`https://webauthn.io`** instead, pick *cross-platform*,
     *discoverable/resident key = discouraged*, and *user verification =
     discouraged* so the browser uses CTAP1/U2F.)
   - Click **NEXT** (you should see *"Insert and tap your YubiKey"*).
   - On the Pi, press **`Enter`** to approve (or `n` + `Enter` to deny).
   - Expect **Registration successful** with `fido-u2f`, `cross-platform`,
     `alg=-7` (`secp256r1`), and `CN=ZeroFlip U2F Dev Key`.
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
./zeroflip_u2f.py self-test        # full in-memory CTAPHID + crypto check
sudo ./zeroflip_u2f.py run -v 3    # verbosity 1..4 (summary .. raw 64B HID hex)
./zeroflip_u2f.py reset-state
cd u2f && python3 -m unittest discover -s tests -v
```

`u2f/state/` is ignored by git so local master keys never leave the device.
