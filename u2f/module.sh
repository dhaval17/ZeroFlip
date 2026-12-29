# U2F / FIDO security key module for ZeroFlip.
#
# Sourced by zeroflip.sh, so ZF_ROOT and the lib/ui.sh helpers are available.
# Shares the Pi Zero 2 W's single USB OTG port with BadUSB (peripheral mode)
# and BadBLE / nRF Sniffer (host mode).

U2F_STATE_DIR=/var/lib/zeroflip
U2F_VERBOSITY_FILE="$U2F_STATE_DIR/u2f-verbosity"
U2F_VERBOSITY_DEFAULT=1

u2f_udc_present() { [[ -n "$(ls /sys/class/udc 2>/dev/null)" ]]; }

u2f_gadget_up() { [[ -d /sys/kernel/config/usb_gadget/zeroflip-u2f ]]; }

u2f_get_verbosity() {
  local v=""
  [[ -f $U2F_VERBOSITY_FILE ]] &&
    v="$(tr -d '[:space:]' < "$U2F_VERBOSITY_FILE" 2>/dev/null || true)"
  case "$v" in 1 | 2 | 3 | 4) ;; *) v="$U2F_VERBOSITY_DEFAULT" ;; esac
  printf '%s\n' "$v"
}

u2f_choose_verbosity() {
  local current choice
  current="$(u2f_get_verbosity)"
  echo
  zf_info "Choose how much U2F protocol detail is printed while running:"
  echo
  printf '   1)  Summary%s\n' "$([[ $current == 1 ]] && echo '         (current)')"
  zf_info "         INIT, WINK, prompts and final REGISTER/AUTH results"
  printf '   2)  Commands & polls%s\n' "$([[ $current == 2 ]] && echo '  (current)')"
  zf_info "         + PING, LOCK, CANCEL and every 0x6985 poll"
  printf '   3)  Decoded APDUs%s\n' "$([[ $current == 3 ]] && echo '     (current)')"
  zf_info "         + CLA/INS/P1/P2, challenge, app hash, key handle, counter"
  printf '   4)  Raw HID hex%s\n' "$([[ $current == 4 ]] && echo '       (current)')"
  zf_info "         + every 64-byte RX and TX packet in hex"
  echo
  choice="$(zf_ask "Verbosity [1-4, b to go back]:")" || return 0
  case "$choice" in
    1 | 2 | 3 | 4) ;;
    *) zf_err "Not a valid level (choose 1-4)."; zf_pause; return 0 ;;
  esac
  mkdir -p "$U2F_STATE_DIR"
  if printf '%s\n' "$choice" > "$U2F_VERBOSITY_FILE"; then
    zf_ok "U2F verbosity set to level $choice."
  else
    zf_err "Could not save verbosity."
  fi
  zf_pause
}

u2f_enable_gadget_mode() {
  if declare -F badusb_enable_gadget_mode >/dev/null; then
    badusb_enable_gadget_mode
    return
  fi
  zf_warn "Use BadUSB > Enable USB gadget mode to switch the port to peripheral mode, then reboot."
  zf_pause
}

u2f_status() {
  local d="$ZF_ROOT/u2f"
  ( cd "$d" && python3 zeroflip_u2f.py status 2>&1 ) | while IFS= read -r line; do
    zf_info "$line"
  done || true
  echo
  zf_warn "Dev/learning key only: keys live on the SD card, not a secure element."
}

u2f_start_gadget() {
  local d="$ZF_ROOT/u2f"
  echo
  if ! u2f_udc_present; then
    zf_err "USB port is not in gadget mode yet (no /sys/class/udc)."
    zf_info "Use option 1 (Enable USB gadget mode) and reboot first."
    zf_pause; return 0
  fi
  "$d/setup_u2f_gadget.sh" || zf_err "Failed to start U2F gadget."
  zf_pause
}

u2f_stop_gadget() {
  local d="$ZF_ROOT/u2f"
  echo
  "$d/teardown_u2f_gadget.sh" && zf_ok "U2F gadget stopped." ||
    zf_err "Failed to stop U2F gadget."
  zf_pause
}

u2f_run_key() {
  local d="$ZF_ROOT/u2f"
  echo
  if ! u2f_gadget_up; then
    zf_warn "U2F gadget is not up yet — starting it first..."
    if ! u2f_udc_present; then
      zf_err "No USB device controller. Enable USB gadget mode and reboot first."
      zf_pause; return 0
    fi
    "$d/setup_u2f_gadget.sh" || { zf_err "Failed to start U2F gadget."; zf_pause; return 0; }
  fi
  zf_run_until_interrupt python3 "$d/zeroflip_u2f.py" run \
    --verbosity "$(u2f_get_verbosity)"
  zf_pause
}

u2f_view_keys() {
  local d="$ZF_ROOT/u2f" idx label
  echo
  ( cd "$d" && python3 zeroflip_u2f.py keys ) || {
    zf_err "Could not read saved keys."
    zf_pause
    return 0
  }
  echo
  idx="$(zf_ask "Label credential # or hash prefix (Enter to go back):" "")" || return 0
  if [[ -n $idx ]]; then
    label="$(zf_ask "Friendly label (blank clears it):" "")" || return 0
    ( cd "$d" && python3 zeroflip_u2f.py keys --label "$idx" "$label" ) ||
      zf_err "Could not update label."
    zf_pause
  fi
}

u2f_reset_state() {
  local d="$ZF_ROOT/u2f"
  echo
  zf_warn "This deletes the U2F master key and counter. Any site registered"
  zf_warn "with this key will stop recognizing it."
  zf_confirm "Reset U2F state?" || { zf_info "Kept as it is."; zf_pause; return 0; }
  ( cd "$d" && python3 zeroflip_u2f.py reset-state ) || zf_err "Reset failed."
  zf_pause
}

u2f_menu() {
  local d="$ZF_ROOT/u2f" choice
  while true; do
    zf_banner
    zf_title "U2F / FIDO2 - CTAP2.0 passkeys & CTAP1 security key (verbosity: $(u2f_get_verbosity))"
    if ! u2f_udc_present; then
      zf_warn "USB port is in host mode (no /sys/class/udc) — option 1 switches it."
      echo
    elif ! u2f_gadget_up; then
      zf_info "Gadget mode is ready. Start the U2F gadget (option 3) or Run key (option 4)."
      echo
    fi
    cat <<'MENU'
   1)  Enable USB gadget mode          (one-time; reboots — same as BadUSB)
   2)  Status
   3)  Start U2F gadget                (replaces keyboard gadget on /dev/hidg0)
   4)  Run U2F / FIDO2 security key    (approve requests here in CLI)
   5)  Stop U2F gadget
   6)  View saved keys                 (metadata & registrations)
   7)  Reset master key & counter
   8)  Run module self-tests
   9)  Verbosity                       (1-4: summary .. raw HID hex)
   b)  Back

MENU
    read -rp "  u2f> " choice || return 0
    case "$choice" in
      1) u2f_enable_gadget_mode ;;
      2) echo; u2f_status; zf_pause ;;
      3) u2f_start_gadget ;;
      4) u2f_run_key ;;
      5) u2f_stop_gadget ;;
      6) u2f_view_keys ;;
      7) u2f_reset_state ;;
      8) echo; ( cd "$d" && python3 -m unittest discover -s tests ) ||
           zf_err "Tests failed."; zf_pause ;;
      9) u2f_choose_verbosity ;;
      b | B | q | Q) return 0 ;;
      *) ;;
    esac
  done
}

zf_register 40 "U2F" "FIDO2/CTAP2.0 passkeys & U2F (CTAP1) security key over USB" u2f_menu
