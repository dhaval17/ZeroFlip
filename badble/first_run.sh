#!/usr/bin/env bash
# Set up a nice!nano as the BadBLE bridge, the first time you plug one in.
#
# Run as root. Safe to re-run: every step checks before it acts, and the script
# stops at the first thing only you can do - flashing CircuitPython, pressing
# reset, rebooting - rather than guessing.
#
#   sudo badble/first_run.sh
#
# It does not flash the board and does not download anything. Those steps need
# a decision or a file from you, so it says exactly what to do and stops.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ZF_ROOT="$(cd "$HERE/.." && pwd)"
export ZF_ROOT

# The module is the single source of truth for where things live and how to
# recognise them - the boot config path, the CIRCUITPY mount, which serial is
# the data one. Reimplementing any of that here would be a second copy to get
# wrong.
# shellcheck source=../lib/ui.sh
. "$ZF_ROOT/lib/ui.sh"
zf_register() { :; }                      # only the menu needs this
# shellcheck source=module.sh
. "$HERE/module.sh"

step=0
next_step() {
  step=$((step + 1))
  printf '\n  %s%d. %s%s\n' "${ZF_C_BOLD:-}" "$step" "$1" "${ZF_C_RESET:-}"
}

stop_here() {
  printf '\n'
  zf_warn "Stopping here: $1"
  zf_info "Fix that, then run this again - it picks up where it left off."
  exit 1
}

if [[ $EUID -ne 0 ]]; then
  echo "Run as root: sudo $0" >&2
  exit 1
fi

printf '\n  %sBadBLE first run%s\n' "${ZF_C_BOLD:-}" "${ZF_C_RESET:-}"
zf_info "Setting up a nice!nano as the Bluetooth keyboard bridge."

# --- 1. the Pi's USB port ---------------------------------------------------
next_step "The Pi's USB port"

if badble_udc_present; then
  zf_warn "The port is in peripheral mode, for BadUSB. It has to be in host"
  zf_warn "mode to drive the board, and the two cannot both be live."
  stop_here "run 'BadBLE > Enable USB host mode' in the menu, then reboot."
elif badble_host_overlay; then
  zf_ok "Host mode is set in $(badble_bootcfg)."
else
  zf_warn "No host-mode overlay in $(badble_bootcfg)."
  stop_here "run 'BadBLE > Enable USB host mode' in the menu, then reboot."
fi

# --- 2. the board itself ----------------------------------------------------
next_step "The board"

if lsusb 2>/dev/null | grep -qi "239a:0029\|nice_nano\|NICENANO"; then
  zf_warn "The board is in its bootloader, not running CircuitPython."
  zf_info "That is what a double tap on reset does. It also means a fresh"
  zf_info "board: drop a CircuitPython .uf2 for nice_nano onto the NICENANO"
  zf_info "drive, wait for it to reboot, and run this again."
  stop_here "flash CircuitPython for nice_nano first."
fi

if ! lsusb 2>/dev/null | grep -qi "239a:"; then
  zf_warn "No Adafruit board on the USB bus."
  zf_info "Check the OTG adapter and that the cable carries data - a"
  zf_info "charge-only lead looks identical and leaves the board absent."
  stop_here "the board is not enumerating."
fi
zf_ok "The board is on the USB bus."

mp="$(badble_circuitpy)"
if [[ -z $mp ]]; then
  zf_warn "No CIRCUITPY volume is mounted."
  zf_info "CircuitPython presents the board as a USB drive. If it is running"
  zf_info "but the drive is missing, the desktop may not have mounted it yet."
  stop_here "CIRCUITPY is not mounted."
fi
zf_ok "CIRCUITPY is mounted at $mp."

# --- 3. the Bluetooth library ----------------------------------------------
next_step "The adafruit_ble library"

if [[ -d "$mp/lib/adafruit_ble" ]]; then
  zf_ok "lib/adafruit_ble is on the board."
else
  zf_warn "lib/adafruit_ble is missing from the board."
  zf_info "The bridge cannot run without it. Download the CircuitPython"
  zf_info "library bundle for your CircuitPython version, then:"
  zf_info ""
  zf_info "    mkdir -p $mp/lib"
  zf_info "    cp -r <bundle>/lib/adafruit_ble $mp/lib/"
  zf_info ""
  zf_info "Nothing is downloaded for you: the bundle has to match the"
  zf_info "CircuitPython on the board, and only you know which that is."
  stop_here "copy adafruit_ble onto the board."
fi

# --- 4. the firmware --------------------------------------------------------
next_step "The bridge firmware"

src="$HERE/../$BADBLE_DIR_NAME/bridge"
need_reset=0
for f in boot.py code.py; do
  if [[ ! -r "$src/$f" ]]; then
    stop_here "$src/$f is missing from this checkout."
  fi
  if [[ -r "$mp/$f" ]] && cmp -s "$src/$f" "$mp/$f"; then
    zf_ok "$f is already up to date."
    continue
  fi
  # boot.py is what creates the second serial, and it only runs at power-on.
  [[ $f == boot.py ]] && need_reset=1
  cp "$src/$f" "$mp/$f"
  sync
  zf_ok "Copied $f."
done

# --- 5. the reset -----------------------------------------------------------
next_step "The data serial"

port="$(badble_port)"
if [[ -e $port && $need_reset -eq 0 ]]; then
  zf_ok "$port is present."
else
  if ((need_reset)); then
    zf_info "boot.py is new, and it only runs at power-on, so the board needs"
    zf_info "one restart before the data serial exists."
  else
    zf_warn "$port is missing."
  fi
  echo
  zf_warn "Unplug the board and plug it back in, or tap its reset button ONCE."
  zf_warn "Do not double-tap: that starts the bootloader instead."
  echo
  zf_info "Waiting up to 60 seconds for $port..."
  for _ in $(seq 1 60); do
    sleep 1
    [[ -e $port ]] && break
  done
  if [[ ! -e $port ]]; then
    stop_here "$port never appeared."
  fi
  zf_ok "$port is present."
fi

# --- 6. does it answer? -----------------------------------------------------
next_step "The bridge"

sleep 2                                   # let CircuitPython finish starting
if ( cd "$ZF_ROOT/$BADBLE_DIR_NAME" &&
     python3 bridgectl.py --port "$port" ping >/dev/null 2>&1 ); then
  zf_ok "The bridge is running and answering."
else
  zf_warn "The bridge is not answering on $port."
  zf_info "Anything that opens the board's console serial stops code.py and"
  zf_info "drops it to the REPL, where it stays enumerated and silent."
  zf_info "'BadBLE > Restart the bridge' is the way back."
  stop_here "the bridge did not answer a ping."
fi

printf '\n'
zf_ok "Ready. The board is set up as the BadBLE bridge."
zf_info "Next: pair a target from the target itself - Settings > Bluetooth -"
zf_info "and look for the name shown by 'BadBLE > Bridge status'."
zf_info "Then 'Play a payload over Bluetooth' types into it."
printf '\n'
