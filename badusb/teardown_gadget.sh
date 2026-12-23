#!/usr/bin/env bash
# Remove the ZeroFlip USB HID keyboard gadget. Run as root.
set -euo pipefail

GADGET=/sys/kernel/config/usb_gadget/zeroflip

if [[ $EUID -ne 0 ]]; then
  echo "Run as root: sudo $0" >&2
  exit 1
fi
if [[ ! -d $GADGET ]]; then
  echo "No ZeroFlip gadget to remove."
  exit 0
fi

cd "$GADGET"
echo "" > UDC 2>/dev/null || true          # unbind from the controller first
rm -f configs/c.1/hid.usb0
rmdir configs/c.1/strings/0x409 2>/dev/null || true
rmdir configs/c.1 2>/dev/null || true
rmdir functions/hid.usb0 2>/dev/null || true
rmdir strings/0x409 2>/dev/null || true
cd /
rmdir "$GADGET" 2>/dev/null || true

echo "ZeroFlip HID gadget removed."
