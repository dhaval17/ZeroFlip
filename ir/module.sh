# Infrared module for ZeroFlip.
#
# Sourced by zeroflip.sh, so ZF_ROOT and the lib/ui.sh helpers are available,
# and (because the launcher elevates) we run as root.
#
# Learning and sending drive the kernel's ir-ctl against a gpio-ir receiver and
# a gpio-ir-tx / pwm-ir-tx transmitter. Listing and inspecting signals need no
# hardware.

IR_MARKER="# ZeroFlip infrared (gpio-ir)"
IR_RX_PIN=17
IR_TX_PIN=18

ir_bootcfg() {
  if [[ -f /boot/firmware/config.txt ]]; then
    echo /boot/firmware/config.txt
  else
    echo /boot/config.txt
  fi
}

ir_overlay_added() { grep -qsF "$IR_MARKER" "$(ir_bootcfg)"; }

# A lirc device appears once the overlays are active (after a reboot).
ir_device() {
  local d
  for d in /dev/lirc*; do
    [[ -e $d ]] && { echo "$d"; return; }
  done
  echo ""
}

ir_enable() {
  local cfg
  cfg="$(ir_bootcfg)"
  echo
  if [[ ! -f $cfg ]]; then
    zf_err "Boot config not found."
    zf_pause; return
  fi
  if ir_overlay_added; then
    zf_ok "The IR overlays are already in $cfg."
    [[ -n "$(ir_device)" ]] && zf_ok "A lirc device is present: $(ir_device)" \
      || { zf_warn "No lirc device yet; a reboot is needed."; \
           zf_confirm "Reboot now?" && { zf_info "Rebooting..."; reboot; }; }
    zf_pause; return
  fi

  zf_info "ZeroFlip will add the IR overlays under an [all] section of $cfg:"
  zf_info "  receive  on GPIO$IR_RX_PIN  (gpio-ir)"
  zf_info "  transmit on GPIO$IR_TX_PIN  (pwm-ir-tx, hardware 38 kHz carrier)"
  echo
  zf_confirm "Add them to $cfg?" || { zf_info "No changes made."; zf_pause; return; }

  cp -a "$cfg" "$cfg.zeroflip.bak-$(date +%Y%m%d-%H%M%S)"
  {
    printf '\n[all]\n%s\n' "$IR_MARKER"
    printf 'dtoverlay=gpio-ir,gpio_pin=%s\n' "$IR_RX_PIN"
    printf 'dtoverlay=pwm-ir-tx,gpio_pin=%s\n' "$IR_TX_PIN"
  } >> "$cfg"
  zf_ok "Added. A reboot is required for the overlays to load."
  zf_info "After rebooting, wire up the receiver and IR LED (see ir/README.md)."
  if zf_confirm "Reboot now?"; then
    zf_info "Rebooting..."
    reboot
  fi
  zf_pause
}

ir_find_device() {  # ir_find_device send|receive
  local cap="$1" needle d
  [[ $cap == send ]] && needle="Device can send" || needle="Device can receive"
  for d in /dev/lirc*; do
    [[ -e $d ]] || continue
    if command -v ir-ctl >/dev/null &&
       ir-ctl -d "$d" --features 2>&1 | grep -qF "$needle"; then
      echo "$d"; return
    fi
  done
  echo ""
}

ir_status() {
  local cfg rx tx
  cfg="$(ir_bootcfg)"
  if ir_overlay_added; then
    zf_ok   "Boot config : IR overlays present ($cfg)"
  else
    zf_warn "Boot config : IR overlays not added - use 'Enable IR'"
  fi
  rx="$(ir_find_device receive)"
  tx="$(ir_find_device send)"
  if [[ -n $rx ]]; then
    zf_ok   "lirc RX     : $rx"
  else
    zf_warn "lirc RX     : none (reboot after enabling)"
  fi
  if [[ -n $tx ]]; then
    zf_ok   "lirc TX     : $tx"
  else
    zf_warn "lirc TX     : none (check pwm-ir-tx overlay & reboot)"
  fi
  if command -v ir-ctl >/dev/null; then
    zf_ok   "ir-ctl      : $(command -v ir-ctl)"
  else
    zf_warn "ir-ctl      : not installed (apt install v4l-utils)"
  fi
  zf_info "Remotes     : $(ls "$ZF_ROOT"/ir/remotes/*.ir 2>/dev/null | wc -l) file(s) in ir/remotes/"
}

# Pick a remote file, then a signal within it. Sets IR_FILE and IR_SIGNAL.
ir_pick_signal() {
  local d="$ZF_ROOT/ir" files sel idx sigs i
  mapfile -t files < <(ls "$d"/remotes/*.ir 2>/dev/null | sort)
  if ((${#files[@]} == 0)); then
    zf_warn "No remote files in $d/remotes/"
    return 1
  fi
  echo; zf_info "Remote files:"
  for i in "${!files[@]}"; do
    printf "   %s%2d%s) %s\n" "$ZF_C_CYAN" $((i + 1)) "$ZF_C_RESET" "$(basename "${files[$i]}")"
  done
  echo
  read -rp "  Pick a file (number, b=back): " sel || return 1
  [[ $sel == b || $sel == B ]] && return 1
  [[ $sel =~ ^[0-9]+$ ]] || { zf_err "Not a number."; return 1; }
  idx=$((sel - 1)); ((idx >= 0 && idx < ${#files[@]})) || { zf_err "Out of range."; return 1; }
  IR_FILE="${files[$idx]}"

  mapfile -t sigs < <(cd "$d" && python3 zeroflip_ir.py list "$IR_FILE" 2>/dev/null | awk '{print $1}')
  if ((${#sigs[@]} == 0)); then zf_warn "No signals in that file."; return 1; fi
  echo; zf_info "Signals in $(basename "$IR_FILE"):"
  for i in "${!sigs[@]}"; do
    printf "   %s%2d%s) %s\n" "$ZF_C_CYAN" $((i + 1)) "$ZF_C_RESET" "${sigs[$i]}"
  done
  echo
  read -rp "  Pick a signal (number, b=back): " sel || return 1
  [[ $sel == b || $sel == B ]] && return 1
  [[ $sel =~ ^[0-9]+$ ]] || { zf_err "Not a number."; return 1; }
  idx=$((sel - 1)); ((idx >= 0 && idx < ${#sigs[@]})) || { zf_err "Out of range."; return 1; }
  IR_SIGNAL="${sigs[$idx]}"
  return 0
}

ir_send_signal() {
  local d="$ZF_ROOT/ir" reps carrier
  ir_pick_signal || return 0
  echo
  reps="$(zf_ask "Repeats (default 3, b=back):" "3")" || return 0
  if [[ ! $reps =~ ^[1-9][0-9]*$ ]]; then
    zf_err "Repeats must be a positive integer."
    zf_pause; return 0
  fi
  carrier="$(zf_ask "Carrier frequency in Hz (default 40000, b=back):" "40000")" || return 0
  if [[ ! $carrier =~ ^[1-9][0-9]*$ ]]; then
    zf_err "Carrier frequency must be a positive integer (Hz)."
    zf_pause; return 0
  fi
  echo; zf_info "Sending '$IR_SIGNAL' (${carrier} Hz, ${reps}x)."
  ( cd "$d" && python3 zeroflip_ir.py send "$IR_FILE" "$IR_SIGNAL" \
      --repeats "$reps" --carrier "$carrier" ) || zf_err "Send failed."
  zf_pause
}

ir_menu() {
  local d="$ZF_ROOT/ir" choice name f secs
  while true; do
    zf_banner
    zf_title "Infrared - learn and replay remotes"
    if ! ir_overlay_added; then
      zf_warn "IR is not enabled yet - start with option 1."
      echo
    fi
    cat <<'MENU'
   1)  Enable IR in boot config        (one-time; reboots)
   2)  IR status
   3)  Browse / inspect a remote       (no hardware needed)
   4)  Monitor signals live            (watch only - nothing is saved)
   5)  Observe & save signals          (watch the air, save what comes)
   6)  Learn one named button          (press once, name it)
   7)  Send a signal                   (needs the IR LED)
   8)  Run module self-tests
   b)  Back

MENU
    read -rp "  infrared> " choice || return 0
    case "$choice" in
      1) ir_enable ;;
      2) echo; ir_status; zf_pause ;;
      3) if ir_pick_signal; then
           echo; ( cd "$d" && python3 zeroflip_ir.py show "$IR_FILE" "$IR_SIGNAL" )
         fi; zf_pause ;;
      4) echo
         # Ends on Ctrl-C by design, so shield the launcher's INT trap.
         zf_run_until_interrupt bash -c 'cd "$1" && python3 zeroflip_ir.py monitor' _ "$d"
         zf_pause ;;
      5) echo
         f="$(zf_ask "Remote name, saved under remotes/ e.g. sony-tv (b=back):")" \
           || continue
         secs="$(zf_ask "Observe for how many seconds (b=back) [10]:" 10)" || continue
         [[ $secs =~ ^[0-9]+$ ]] || secs=10
         ( cd "$d" && python3 zeroflip_ir.py read "$f" --duration "$secs" ) || zf_err "Read failed."
         zf_pause ;;
      6) echo
         f="$(zf_ask "Remote name, saved under remotes/ e.g. sony-tv (b=back):")" \
           || continue
         name="$(zf_ask "Name for the button (b=back):")" || continue
         ( cd "$d" && python3 zeroflip_ir.py learn "$f" "$name" ) || zf_err "Learn failed."
         zf_pause ;;
      7) ir_send_signal ;;
      8) echo; ( cd "$d" && python3 -m unittest discover -s tests ) || zf_err "Tests failed."; zf_pause ;;
      b | B | q | Q) return 0 ;;
      *) ;;
    esac
  done
}

# Sort key (see BadUSB's module.sh): 10 = BadUSB, 20 = Infrared, then 30, 40...
zf_register 20 "Infrared" "Learn and replay IR remotes (NEC, Samsung, Sony)" ir_menu
