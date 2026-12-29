#!/usr/bin/env bash
# Create a standalone USB FIDO U2F HID gadget on Raspberry Pi Zero / Zero 2 W.
#
# Run as root. Tears down any existing ZeroFlip keyboard or U2F gadget first so
# the single UDC controller binds cleanly. Exposes /dev/hidg0 (64-byte FIDO
# HID reports, usage page 0xF1D0 / usage 0x01).
set -euo pipefail

GADGET=/sys/kernel/config/usb_gadget/zeroflip-u2f
HERE="$(cd "$(dirname "$0")" && pwd)"
BADUSB_TEARDOWN="$HERE/../badusb/teardown_gadget.sh"

if [[ $EUID -ne 0 ]]; then
  echo "Run as root: sudo $0" >&2
  exit 1
fi

modprobe dwc2 2>/dev/null || true
modprobe libcomposite 2>/dev/null || true

# Release the UDC if either ZeroFlip gadget is already bound.
if [[ -d /sys/kernel/config/usb_gadget/zeroflip && -x $BADUSB_TEARDOWN ]]; then
  "$BADUSB_TEARDOWN" || true
fi
if [[ -d $GADGET ]]; then
  "$HERE/teardown_u2f_gadget.sh" || true
fi

mkdir -p "$GADGET"
cd "$GADGET"

echo 0x1d6b > idVendor
echo 0x0105 > idProduct
echo 0x0100 > bcdDevice
echo 0x0200 > bcdUSB

serial=""
if [[ -r /etc/machine-id ]]; then
  serial="$(printf 'zeroflip-u2f:%s' "$(cat /etc/machine-id)" \
            | sha256sum | tr -cd '[:xdigit:]' | cut -c1-12 || true)"
fi
[[ -n $serial ]] || serial="000000000000"

mkdir -p strings/0x409
echo "${serial^^}"        > strings/0x409/serialnumber
echo "ZeroFlip"           > strings/0x409/manufacturer
echo "ZeroFlip U2F Key"   > strings/0x409/product

mkdir -p configs/c.1/strings/0x409
echo "FIDO U2F HID" > configs/c.1/strings/0x409/configuration
echo 100            > configs/c.1/MaxPower

mkdir -p functions/hid.usb0
echo 0  > functions/hid.usb0/protocol
echo 0  > functions/hid.usb0/subclass
echo 64 > functions/hid.usb0/report_length

# Standard 34-byte FIDO U2F HID report descriptor (Usage Page 0xF1D0, Usage 0x01,
# 64-byte Input report 0x20 and 64-byte Output report 0x21).
printf '\x06\xd0\xf1\x09\x01\xa1\x01\x09\x20\x15\x00\x26\xff\x00\x75\x08\x95\x40\x81\x02\x09\x21\x15\x00\x26\xff\x00\x75\x08\x95\x40\x91\x02\xc0' \
  > functions/hid.usb0/report_desc

ln -s functions/hid.usb0 configs/c.1/

udc="${UDC:-}"
for _ in $(seq 1 20); do
  if [[ -z "$udc" ]]; then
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
  echo "Enable USB gadget mode first (BadUSB > Enable USB gadget mode or U2F > Enable USB gadget mode)," >&2
  echo "then reboot and plug the Pi's USB port (not PWR IN) into your computer." >&2
  exit 1
fi

echo "$udc" > UDC
echo "ZeroFlip U2F gadget is up on UDC '$udc' (device: /dev/hidg0)."
