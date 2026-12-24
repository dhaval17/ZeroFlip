#!/usr/bin/env bash
# Create a USB HID keyboard gadget on a Raspberry Pi Zero / Zero 2 W (dwc2 UDC).
#
# Run as root. Safe to re-run: it tears down any existing ZeroFlip gadget first.
# After this succeeds, /dev/hidg0 exists and the Pi appears to the connected host
# as a USB keyboard.
set -euo pipefail

GADGET=/sys/kernel/config/usb_gadget/zeroflip
HERE="$(cd "$(dirname "$0")" && pwd)"

if [[ $EUID -ne 0 ]]; then
  echo "Run as root: sudo $0" >&2
  exit 1
fi

# 1. dwc2 is built in on Raspberry Pi OS; libcomposite is the configfs gadget
#    driver we build the keyboard with. The USB port must already be in device
#    mode, which the ZeroFlip menu sets up:
#      BadUSB > Enable USB gadget mode  (then reboot)
modprobe dwc2 2>/dev/null || true
modprobe libcomposite 2>/dev/null || true

# 2. (Re)create the gadget from scratch.
if [[ -d $GADGET ]]; then
  "$HERE/teardown_gadget.sh" || true
fi
mkdir -p "$GADGET"
cd "$GADGET"

# The identity the host sees. Which one is in use is remembered in
# /var/lib/zeroflip/badusb-identity; see identities/ for the files.
identity="${ZF_IDENTITY:-}"
if [[ -z $identity && -r /var/lib/zeroflip/badusb-identity ]]; then
  identity="$(tr -d '[:space:]' < /var/lib/zeroflip/badusb-identity || true)"
fi
[[ -n $identity ]] || identity=zeroflip
identity_file="$HERE/identities/$identity.conf"
if [[ ! -r $identity_file ]]; then
  echo "NOTE: identity '$identity' not found; using zeroflip." >&2
  identity_file="$HERE/identities/zeroflip.conf"
fi

# Read one key from the identity file. No pipeline: an early-exiting one can
# report failure under `set -o pipefail`.
id_get() { sed -n "s/^$1=\(.*\)$/\1/p" "$identity_file"; }

vendor_id="$(id_get VENDOR_ID)"
product_id="$(id_get PRODUCT_ID)"
manufacturer="$(id_get MANUFACTURER)"
product="$(id_get PRODUCT)"
bcd_device="$(id_get BCD_DEVICE)"
[[ -n $vendor_id ]] || vendor_id=0x1d6b
[[ -n $product_id ]] || product_id=0x0104
[[ -n $manufacturer ]] || manufacturer="ZeroFlip"
[[ -n $product ]] || product="ZeroFlip Keyboard"
[[ -n $bcd_device ]] || bcd_device=0x0100

echo "$vendor_id"  > idVendor
echo "$product_id" > idProduct
echo "$bcd_device" > bcdDevice   # the device's own version number
echo 0x0200        > bcdUSB      # USB 2.0

# A serial number that does not change between boots, so the host recognises
# this as the same keyboard it has already seen. A serial derived from the
# clock made every boot look like a brand new device, which is when a host
# starts asking what kind of keyboard it is.
#
# It is a salted hash of the machine id rather than the id itself: the machine
# id is a stable identifier of this host that is meant to stay on it, and a USB
# serial is read by every machine this is ever plugged into. Hashing keeps the
# serial stable and unique without putting the real value on the wire.
serial=""
if [[ -r /etc/machine-id ]]; then
  serial="$(printf 'zeroflip-badusb:%s' "$(cat /etc/machine-id)" \
            | sha256sum | tr -cd '[:xdigit:]' | cut -c1-12 || true)"
fi
[[ -n $serial ]] || serial="000000000000"

mkdir -p strings/0x409          # 0x409 = US English
echo "${serial^^}"    > strings/0x409/serialnumber
echo "$manufacturer"  > strings/0x409/manufacturer
echo "$product"       > strings/0x409/product

mkdir -p configs/c.1/strings/0x409
echo "HID keyboard" > configs/c.1/strings/0x409/configuration
echo 250            > configs/c.1/MaxPower

# 3. HID keyboard function: boot-protocol keyboard, 8-byte reports.
mkdir -p functions/hid.usb0
echo 1 > functions/hid.usb0/protocol      # 1 = keyboard
echo 1 > functions/hid.usb0/subclass      # 1 = boot interface
echo 8 > functions/hid.usb0/report_length
# Standard 8-byte boot-keyboard HID report descriptor.
printf '\x05\x01\x09\x06\xa1\x01\x05\x07\x19\xe0\x29\xe7\x15\x00\x25\x01\x75\x01\x95\x08\x81\x02\x95\x01\x75\x08\x81\x03\x95\x05\x75\x01\x05\x08\x19\x01\x29\x05\x91\x02\x95\x01\x75\x03\x91\x03\x95\x06\x75\x08\x15\x00\x25\x65\x05\x07\x19\x00\x29\x65\x81\x00\xc0' \
  > functions/hid.usb0/report_desc

ln -s functions/hid.usb0 configs/c.1/

# 4. Bind the gadget to the USB device controller to bring it up.
# Wait briefly for a controller: when this runs at boot from the systemd unit,
# dwc2 can register its UDC a moment after the service starts.
udc="${UDC:-}"
for _ in $(seq 1 20); do
  if [[ -z "$udc" ]]; then
    # Pipe-free on purpose: `ls ... | head -n1` can report failure under
    # `set -o pipefail`, because head exits first and ls then hits EPIPE.
    udcs=(/sys/class/udc/*)
    if [[ -e ${udcs[0]} ]]; then
      udc="$(basename "${udcs[0]}")"
    fi
  fi
  if [[ -n "$udc" ]]; then break; fi
  sleep 0.5
done

if [[ -z "$udc" ]]; then
  echo "No USB device controller in /sys/class/udc." >&2
  echo "Enable USB gadget mode first (ZeroFlip menu: BadUSB > Enable USB gadget mode)," >&2
  echo "reboot, and make sure the dwc2 overlay is under an [all] section of config.txt." >&2
  exit 1
fi
echo "$udc" > UDC

echo "ZeroFlip HID keyboard gadget is up on UDC '$udc' (device: /dev/hidg0)."
