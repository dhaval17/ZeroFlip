#!/usr/bin/env bash
#
# ZeroFlip BadBLE - keyboard injection over Bluetooth.
#
# BadUSB types into whatever the Pi is cabled to. BadBLE types into whatever it
# is *paired* with: an nRF52840 board (a nice!nano) hangs off the Pi's USB port
# running CircuitPython, advertises itself as a Bluetooth keyboard, and relays
# the HID reports ZeroFlip hands it over a serial link.
#
# Everything above the transport is shared with BadUSB - the same payloads,
# DuckyScript compiler, keymaps, target profiles and send log - so this module
# deliberately owns only what is different: the board, its firmware, the USB
# port's direction, and the pairing. The engine lives in ../badusb/.
#
# The two modules cannot both be live: driving the board needs the Pi's USB
# port in HOST mode, and the BadUSB keyboard gadget needs it in PERIPHERAL
# mode. That is a boot-time overlay, so switching costs a reboot.
#
# Worth knowing while debugging: CircuitPython stops code.py and drops to its
# REPL the instant anything arrives on the board's console serial (ttyACM0) -
# opening that port in a terminal is enough. The board then stays enumerated
# and answers nothing. 'Restart the bridge' is the way back.

BADBLE_DIR_NAME="badusb"          # where the shared engine lives
BADBLE_MARKER="# ZeroFlip BadBLE (USB host mode, for the Bluetooth bridge board)"

# --- boot config -----------------------------------------------------------

badble_bootcfg() {
  if [[ -f /boot/firmware/config.txt ]]; then echo /boot/firmware/config.txt
  else echo /boot/config.txt; fi
}

# True if the boot config puts the USB port in host mode.
#
# Matches the overlay line itself, not a marker comment: the comment and the
# real setting part company the moment the port is switched back for BadUSB.
badble_host_overlay() {
  grep -qsE '^[[:space:]]*dtoverlay=dwc2([[:space:],].*)?dr_mode=host' \
    "$(badble_bootcfg)"
}

# True if a USB *device* controller exists, i.e. the port is in gadget mode and
# therefore cannot host the board.
badble_udc_present() { [[ -n "$(ls /sys/class/udc 2>/dev/null)" ]]; }

badble_enable_host_mode() {
  local cfg
  cfg="$(badble_bootcfg)"
  echo

  if [[ ! -f $cfg ]]; then
    zf_err "Boot config not found (looked for /boot/firmware/config.txt and /boot/config.txt)."
    zf_pause; return
  fi

  if badble_host_overlay && ! badble_udc_present; then
    zf_ok "The USB port is already in host mode."
    zf_info "If the board still is not found, reseat it and check the OTG adapter."
    zf_pause; return
  fi

  if badble_host_overlay; then
    zf_ok "The host-mode overlay is already in $cfg."
    zf_warn "A device controller is still up, so it has not taken effect yet."
    zf_confirm "Reboot now?" && { zf_info "Rebooting..."; reboot; }
    zf_pause; return
  fi

  zf_info "BadBLE needs the Pi's USB port in HOST mode, so it can drive the"
  zf_info "Bluetooth bridge board. ZeroFlip will add a dwc2 overlay in host mode"
  zf_info "under an [all] section of $cfg."
  echo
  zf_warn "This is mutually exclusive with BadUSB: while the port hosts the board"
  zf_warn "it cannot act as a USB keyboard. Switch back from BadUSB > Enable USB"
  zf_warn "gadget mode. A timestamped backup is saved next to the config."
  echo
  zf_confirm "Add the host-mode overlay to $cfg?" || { zf_info "No changes made."; zf_pause; return; }

  cp -a "$cfg" "$cfg.zeroflip.bak-$(date +%Y%m%d-%H%M%S)"

  # Take out BadUSB's peripheral-mode line rather than commenting it out: a
  # commented overlay has been seen to still apply. The backup keeps it.
  sed -i -E '/^[[:space:]]*dtoverlay=dwc2([[:space:],].*)?dr_mode=peripheral/d' "$cfg"

  printf '\n[all]\n%s\ndtoverlay=dwc2,dr_mode=host\n' "$BADBLE_MARKER" >> "$cfg"
  zf_ok "Added to $cfg:"
  printf '      [all]\n      %s\n      dtoverlay=dwc2,dr_mode=host\n' "$BADBLE_MARKER"
  echo
  zf_warn "A reboot is required for this to take effect."
  zf_info "After rebooting, plug the nice!nano into the Pi's USB port and use"
  zf_info "'Bridge status' to check it came up."
  if zf_confirm "Reboot now?"; then
    zf_info "Rebooting..."
    reboot
  else
    zf_info "Reboot later from a shell with: sudo reboot"
  fi
  zf_pause
}

# The board's USB vendor id, Adafruit's.
BADBLE_USB_VENDOR="239a"

# --- the board -------------------------------------------------------------

# Mount point of the board's CIRCUITPY volume, empty if it is not mounted.
badble_circuitpy() {
  lsblk -nro LABEL,MOUNTPOINT 2>/dev/null |
    awk '$1 == "CIRCUITPY" && $2 != "" { print $2; exit }'
}

# The bridge's data serial. CircuitPython presents two CDC interfaces when
# boot.py enables the data one: the first stays the REPL, the second is ours.
badble_port() {
  local p="${BADBLE_PORT:-}"
  [[ -n $p ]] && { printf '%s\n' "$p"; return; }
  if [[ -e /dev/ttyACM1 ]]; then echo /dev/ttyACM1
  elif [[ -e /dev/ttyACM0 ]]; then echo /dev/ttyACM0
  else echo /dev/ttyACM1; fi
}

badble_status() {
  local d="$ZF_ROOT/$BADBLE_DIR_NAME" cfg mp port
  cfg="$(badble_bootcfg)"
  port="$(badble_port)"

  if badble_udc_present; then
    zf_warn "USB mode    : PERIPHERAL (gadget) - cannot host the board"
    zf_info "              use 'Enable USB host mode', then reboot"
  elif badble_host_overlay; then
    zf_ok   "USB mode    : host ($cfg)"
  else
    zf_warn "USB mode    : no host-mode overlay in $cfg"
  fi

  mp="$(badble_circuitpy)"
  if [[ -n $mp ]]; then
    zf_ok   "CIRCUITPY   : mounted at $mp"
  else
    zf_warn "CIRCUITPY   : not mounted (firmware cannot be deployed from here)"
  fi

  badble_firmware_state "$mp"

  echo
  # bridgectl exits non-zero to report an ordinary state - nothing paired, no
  # board plugged in - which is exactly what a status screen exists to show.
  # The app runs under set -e, where an unguarded non-zero here does not print
  # a warning: it drops the whole menu to the shell prompt, with nothing on
  # stderr to say why. Both the subshell and the pipeline have to tolerate it.
  ( cd "$d" && { python3 bridgectl.py --port "$port" status || true; }
    # Connected is not the same as listening, nor as the right machine.
    if python3 bridgectl.py --port "$port" ping >/dev/null 2>&1; then
      python3 bridgectl.py --port "$port" check || true
    fi ) | while IFS= read -r line; do
    case "$line" in
      OK*)   zf_ok   "${line#OK    }" ;;
      WARN*) zf_warn "${line#WARN  }" ;;
      *)     zf_info "$line" ;;
    esac
  done || true

  echo
  zf_info "Target OS   : $(badusb_get_target 2>/dev/null || echo "?")"
}

# Compare the firmware on the board with this repo's copy.
badble_firmware_state() {
  local mp="$1" d="$ZF_ROOT/$BADBLE_DIR_NAME/bridge" f stale=0 missing=0
  [[ -n $mp ]] || return 0
  for f in code.py boot.py; do
    if [[ ! -f "$mp/$f" ]]; then
      missing=1
    elif ! cmp -s "$d/$f" "$mp/$f"; then
      stale=1
    fi
  done
  if ((missing)); then
    zf_warn "Firmware    : not deployed - use 'Deploy bridge firmware'"
  elif ((stale)); then
    zf_warn "Firmware    : on the board but differs from this repo's copy"
  else
    zf_ok   "Firmware    : matches this repo's copy"
  fi
  if [[ -d "$mp/lib/adafruit_ble" ]]; then
    zf_ok   "BLE library : lib/adafruit_ble present on the board"
  else
    zf_warn "BLE library : lib/adafruit_ble MISSING - the bridge cannot run"
    zf_info "              copy it from the Adafruit CircuitPython bundle"
  fi
}

badble_deploy() {
  local d="$ZF_ROOT/$BADBLE_DIR_NAME/bridge" mp f
  echo
  mp="$(badble_circuitpy)"
  if [[ -z $mp ]]; then
    zf_err "No CIRCUITPY volume is mounted."
    zf_info "Plug the board in; CircuitPython presents it as a USB drive. If it is"
    zf_info "in bootloader mode (NICENANO drive) the firmware is not installed -"
    zf_info "flash CircuitPython for nice_nano first."
    zf_pause; return
  fi

  zf_info "Copying the bridge firmware to $mp:"
  for f in code.py boot.py; do
    if cp "$d/$f" "$mp/$f"; then
      zf_ok "  $f"
    else
      zf_err "  $f failed to copy"
      zf_pause; return
    fi
  done
  sync

  if [[ ! -d "$mp/lib/adafruit_ble" ]]; then
    echo
    zf_warn "lib/adafruit_ble is not on the board, and the bridge needs it."
    zf_info "Copy the adafruit_ble folder from the CircuitPython library bundle"
    zf_info "into $mp/lib/ and deploy again."
  fi

  echo
  zf_warn "boot.py only runs at power-on, so if the data serial was not already"
  zf_warn "enabled the board needs ONE reset before $(badble_port) appears."
  zf_info "Unplug it and plug it back in, or tap its reset button ONCE (twice"
  zf_info "starts the bootloader instead)."
  zf_pause
}

badble_restart() {
  local d="$ZF_ROOT/$BADBLE_DIR_NAME" port
  port="$(badble_port)"
  echo
  zf_info "Telling the board to run code.py again (Ctrl-C, then Ctrl-D at its REPL)."
  echo
  if ( cd "$d" && python3 bridgectl.py --port "$port" restart ); then
    zf_ok "The bridge is running."
  else
    zf_err "The bridge still is not answering."
    zf_info "Unplug the board and plug it back in, then try 'Bridge status'."
  fi
  zf_pause
}

badble_drop() {
  local d="$ZF_ROOT/$BADBLE_DIR_NAME" port
  port="$(badble_port)"
  echo
  zf_info "A BLE keyboard serves one host at a time, and stops advertising while"
  zf_info "it is connected - so whichever machine holds the bridge keeps every"
  zf_info "other one from finding it."
  echo
  zf_confirm "Disconnect the host currently using the bridge?" || return
  echo
  if ( cd "$d" && python3 bridgectl.py --port "$port" drop ); then
    zf_ok "Dropped; the bridge is advertising again."
    zf_warn "A host that auto-reconnects will race for the slot. Turn Bluetooth"
    zf_warn "off on it, or forget the \"ZeroFlip\" pairing there, before pairing"
    zf_warn "the machine you actually want."
  else
    zf_err "The bridge did not answer."
  fi
  zf_pause
}

badble_forget() {
  local d="$ZF_ROOT/$BADBLE_DIR_NAME" port
  port="$(badble_port)"
  echo
  zf_warn "This erases every pairing saved on the board. Each phone or laptop must"
  zf_warn "also remove \"ZeroFlip\" from its Bluetooth settings, then pair again."
  zf_confirm "Erase all pairings?" || return
  ( cd "$d" && python3 bridgectl.py --port "$port" forget ) || zf_err "Not erased."
  zf_pause
}

# The identities the firmware knows, read out of it so the two cannot disagree.
badble_identities() {
  sed -n '/^IDENTITIES = {/,/^}/p' "$ZF_ROOT/$BADBLE_DIR_NAME/bridge/code.py" |
    sed -n 's/^    "\([^"]*\)": {.*/\1/p'
}

# Choose what the bridge claims to be. The firmware reads this file at startup;
# the board's own filesystem is read-only to it while the Pi has the drive, so
# the choice has to be written from this side.
badble_identity() {
  local mp cur choice i=0 keys=()
  echo
  mp="$(badble_circuitpy)"
  if [[ -z $mp ]]; then
    zf_err "No CIRCUITPY volume is mounted."
    zf_info "Plug the board in, then try again."
    zf_pause; return
  fi

  cur=zeroflip
  [[ -r "$mp/identity.txt" ]] && cur="$(tr -d '[:space:]' < "$mp/identity.txt")"
  while IFS= read -r key; do keys+=("$key"); done < <(badble_identities)
  if ((${#keys[@]} == 0)); then
    zf_err "No identities found in the firmware. Deploy it first."
    zf_pause; return
  fi

  zf_info "Currently advertising as: $cur"
  echo
  for ((i = 0; i < ${#keys[@]}; i++)); do
    printf '   %d)  %s%s\n' "$((i + 1))" "${keys[i]}" \
      "$([[ ${keys[i]} == "$cur" ]] && echo '   (current)')"
  done
  echo
  choice="$(zf_ask "Identity [1-${#keys[@]}, b to go back]:")" || return
  [[ $choice =~ ^[0-9]+$ ]] && ((choice >= 1 && choice <= ${#keys[@]})) || {
    zf_err "Not a listed choice."; zf_pause; return
  }
  choice="${keys[choice - 1]}"

  if [[ $choice != zeroflip ]]; then
    zf_warn "These identifiers belong to the product being imitated. Only point"
    zf_warn "this at a device you are allowed to test."
  fi
  zf_warn "A target paired with the old identity may have to remove \"ZeroFlip\""
  zf_warn "and pair again, since the name and product it cached no longer match."
  zf_confirm "Advertise as \"$choice\"?" || return

  if printf '%s\n' "$choice" > "$mp/identity.txt" && sync; then
    zf_ok "Set to $choice."
    zf_info "The board reloads on its own when the drive changes; 'Bridge status'"
    zf_info "shows the live identity as id=... on the diagnostics line."
  else
    zf_err "Could not write $mp/identity.txt."
  fi
  zf_pause
}

# Re-enumerate the board over USB: the remote equivalent of unplugging it.
#
# "Restart the bridge" only interrupts code.py over the console serial, which
# is no help when the USB serial itself has stopped answering - and it cannot
# re-run boot.py, so the data serial stays however it was. This can.
badble_usb_reset() {
  local dev d i
  echo
  for d in /sys/bus/usb/devices/*/; do
    [[ -f $d/idVendor ]] || continue
    [[ $(cat "$d/idVendor" 2>/dev/null) == "$BADBLE_USB_VENDOR" ]] && dev="$d"
  done
  if [[ -z $dev ]]; then
    zf_err "The board is not on the USB bus, so there is nothing to reset."
    zf_info "Check the OTG adapter, and that the port is in host mode."
    zf_pause; return
  fi

  zf_info "Re-enumerating ${dev%/}"
  zf_warn "This drops any Bluetooth connection and runs boot.py again."
  zf_confirm "Reset the board?" || return
  if ! printf 0 > "$dev/authorized" 2>/dev/null; then
    zf_err "Could not write ${dev}authorized - run the menu as root."
    zf_pause; return
  fi
  sleep 3
  printf 1 > "$dev/authorized"

  zf_info "Waiting for it to come back..."
  for i in $(seq 1 25); do
    sleep 1
    [[ -e /dev/ttyACM1 ]] && break
  done
  if [[ -e /dev/ttyACM1 ]]; then
    zf_ok "The board is back. Check it with 'Bridge status'."
  else
    zf_err "It did not come back. Unplug it and plug it in again."
  fi
  zf_pause
}

# --- pairing ---------------------------------------------------------------

badble_pair_help() {
  local port
  port="$(badble_port)"
  echo
  zf_title "Pair the target with the bridge"
  zf_info "The bridge advertises as a Bluetooth keyboard named \"ZeroFlip\"."
  echo
  zf_info "  Windows : Settings > Bluetooth & devices > Add device > Bluetooth"
  zf_info "            pick \"ZeroFlip\". If Windows shows a PIN prompt, the"
  zf_info "            bridge pairs without one - choose to connect anyway."
  zf_info "  macOS   : System Settings > Bluetooth, pick \"ZeroFlip\""
  zf_info "  Linux   : bluetoothctl scan on; pair <addr>; connect <addr>"
  zf_info "  Android : Settings > Connected devices > Pair new device"
  echo
  zf_warn "Pair from the TARGET, not from the Pi: the Pi talks to the board over"
  zf_warn "USB, and the board is the thing that speaks Bluetooth."
  echo
  zf_warn "One host at a time. The bridge stops advertising while it is connected,"
  zf_warn "so a phone or laptop that is already paired will keep the machine you"
  zf_warn "want from ever seeing it. Use 'Drop the connected host', and turn"
  zf_warn "Bluetooth off on the other one so it cannot grab the slot back."
  echo
  zf_info "This will follow the link live, so you can watch the pairing land."
  zf_pause
  echo
  zf_run_until_interrupt bash -c \
    "cd '$ZF_ROOT/$BADBLE_DIR_NAME' && python3 bridgectl.py --port '$port' watch"
  zf_pause
}

# --- playing payloads ------------------------------------------------------

# True if a host is connected and taking keystrokes; names it, since any paired
# phone or laptop in range may be the one holding the bridge.
badble_linked() {
  local out name
  out="$(cd "$ZF_ROOT/$BADBLE_DIR_NAME" &&
    python3 bridgectl.py --port "$(badble_port)" check 2>/dev/null)" || return 1
  name="${out#*name=}"
  zf_info "Connected to: ${name%% |*}"
}

badble_pick() {
  local mode="$1" d="$ZF_ROOT/$BADBLE_DIR_NAME" files sel idx f i t label port
  port="$(badble_port)"

  if ! declare -F badusb_get_target >/dev/null; then
    zf_err "The BadUSB engine is not loaded (expected $d/module.sh)."
    zf_pause; return
  fi
  t="$(badusb_get_target)"
  mapfile -t files < <(badusb_payloads "$t")
  if ((${#files[@]} == 0)); then
    zf_warn "No payloads found in $d/payloads/{any,$t}/"
    zf_pause; return
  fi

  local names=() descs=() _p _n _dsc
  while IFS=$'\t' read -r _p _n _dsc; do
    names+=("$_n"); descs+=("$_dsc")
  done < <(cd "$d" && python3 zeroflip_badusb.py --describe-payloads "${files[@]}" 2>/dev/null)

  echo
  zf_info "Payloads for target '$t' (portable ones first):"
  for i in "${!files[@]}"; do
    label="$(basename "$(dirname "${files[$i]}")")/$(basename "${files[$i]}")"
    if ((${#names[@]} == ${#files[@]})) && [[ -n ${names[$i]} ]]; then
      printf "   %s%2d%s) %s%s%s  %s(%s)%s\n" \
        "$ZF_C_CYAN" $((i + 1)) "$ZF_C_RESET" \
        "$ZF_C_BOLD" "${names[$i]}" "$ZF_C_RESET" \
        "$ZF_C_DIM" "$label" "$ZF_C_RESET"
      [[ -n ${descs[$i]} ]] && printf "       %s%s%s\n" "$ZF_C_DIM" "${descs[$i]}" "$ZF_C_RESET"
    else
      printf "   %s%2d%s) %s\n" "$ZF_C_CYAN" $((i + 1)) "$ZF_C_RESET" "$label"
    fi
  done
  echo

  read -rp "  Pick a payload (number, b=back): " sel || return
  [[ $sel == b || $sel == B ]] && return
  [[ $sel =~ ^[0-9]+$ ]] || { zf_err "Not a number."; zf_pause; return; }
  idx=$((sel - 1))
  ((idx >= 0 && idx < ${#files[@]})) || { zf_err "Out of range."; zf_pause; return; }
  f="${files[$idx]}"
  echo

  if [[ $mode == dry ]]; then
    ( cd "$d" && python3 zeroflip_badusb.py --target "$t" --dry-run "$f" )
    zf_pause
    return
  fi

  if ! badble_linked; then
    zf_err "No host is connected and taking keystrokes."
    echo
    badble_status
    echo
    zf_info "Pair the target first, or use 'Restart the bridge' if the board"
    zf_info "stopped answering."
    zf_pause; return
  fi

  zf_info "Sending '$(basename "$f")' over Bluetooth, built for a '$t' target."
  echo
  ( cd "$d" && python3 zeroflip_badusb.py --transport ble --bridge "$port" \
      --target "$t" "$f" ) || zf_err "Player exited with an error."
  zf_pause
}

badble_livetype() {
  local d="$ZF_ROOT/$BADBLE_DIR_NAME" t port
  port="$(badble_port)"
  t="$(badusb_get_target 2>/dev/null || echo linux)"
  echo
  if ! badble_linked; then
    zf_err "No host is connected and taking keystrokes."
    zf_info "Use 'Pair a target' first, or 'Restart the bridge'."
    zf_pause; return
  fi
  zf_warn "Everything you type goes to the paired machine. Ctrl-] ends it."
  zf_confirm "Start live typing over Bluetooth?" || return
  zf_run_until_interrupt bash -c \
    "cd '$d' && python3 livetype.py --transport ble --bridge '$port' --target '$t'"
  zf_pause
}

# --- menu ------------------------------------------------------------------

badble_menu() {
  local d="$ZF_ROOT/$BADBLE_DIR_NAME" choice port
  while true; do
    port="$(badble_port)"
    zf_banner
    zf_title "BadBLE - keyboard injection over Bluetooth"
    if badble_udc_present; then
      zf_warn "The USB port is in gadget mode, so it cannot drive the bridge board."
      zf_warn "Use option 1, reboot, then plug the nice!nano in."
      echo
    elif [[ ! -e $port ]]; then
      zf_warn "No bridge serial at $port - check 'Bridge status' (option 3)."
      echo
    fi
    cat <<'MENU'
   1)  Enable USB host mode in boot config    (one-time; reboots)
   2)  Deploy bridge firmware to the board    (copies to CIRCUITPY)
   3)  Bridge status                          (board, firmware, pairing)
   4)  Restart the bridge                     (if it stopped answering)
   5)  Pair a target                          (how-to, then watch the link)
   6)  Drop the connected host                (frees the bridge for another)
MENU
    printf "   %s7)%s  Target OS                               %s[%s]%s\n" \
      "$ZF_C_RESET" "$ZF_C_RESET" "$ZF_C_BOLD" \
      "$(badusb_get_target 2>/dev/null || echo "?")" "$ZF_C_RESET"
    cat <<'MENU'
   8)  Dry-run a payload                      (safe - just prints keystrokes)
   9)  Play a payload over Bluetooth          (LIVE keystrokes)
  10)  Live type over Bluetooth               (your keys go straight there)
  11)  View send log                          (what was played, and when)
  12)  Run module self-tests
  13)  Forget all pairings                    (when a target won't pair)
  14)  Advertised identity                    (what the bridge claims to be)
  15)  Reset the board over USB               (when restarting is not enough)
   b)  Back

MENU
    read -rp "  badble> " choice || return 0
    case "$choice" in
      1) badble_enable_host_mode ;;
      2) badble_deploy ;;
      3) echo; badble_status; zf_pause ;;
      4) badble_restart ;;
      5) badble_pair_help ;;
      6) badble_drop ;;
      7) if declare -F badusb_choose_target >/dev/null; then badusb_choose_target
         else zf_err "The BadUSB engine is not loaded."; zf_pause; fi ;;
      8) badble_pick dry ;;
      9) badble_pick live ;;
      10) badble_livetype ;;
      11) echo; ( cd "$d" && python3 zeroflip_badusb.py --show-log 20 ); zf_pause ;;
      12) echo; ( cd "$d" && python3 -m unittest discover -s tests ) || zf_err "Tests failed."; zf_pause ;;
      13) badble_forget ;;
      14) badble_identity ;;
      15) badble_usb_reset ;;
      b | B | q | Q) return 0 ;;
      *) ;;
    esac
  done
}

# 15 sits between BadUSB (10) and Infrared (20): the two keyboard modules read
# as a pair in the menu.
zf_register 15 "BadBLE" "Bluetooth HID keyboard injection (nRF52840 bridge)" badble_menu
