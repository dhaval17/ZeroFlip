#!/usr/bin/env bash
# Tear down the standalone ZeroFlip FIDO U2F USB gadget.
set -euo pipefail

GADGET=/sys/kernel/config/usb_gadget/zeroflip-u2f

if [[ $EUID -ne 0 ]]; then
  echo "Run as root: sudo $0" >&2
  exit 1
fi

if [[ ! -d $GADGET ]]; then
  exit 0
fi

# Unbind from UDC first, then remove configfs symlinks and directories in order.
if [[ -w "$GADGET/UDC" ]]; then
  echo "" > "$GADGET/UDC" 2>/dev/null || true
fi
rm -f "$GADGET/configs/c.1/hid.usb0" 2>/dev/null || true
rmdir "$GADGET/configs/c.1/strings/0x409" 2>/dev/null || true
rmdir "$GADGET/configs/c.1" 2>/dev/null || true
rmdir "$GADGET/functions/hid.usb0" 2>/dev/null || true
rmdir "$GADGET/strings/0x409" 2>/dev/null || true
rmdir "$GADGET" 2>/dev/null || true
