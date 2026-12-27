# Bluetooth module for ZeroFlip.
#
# Sourced by zeroflip.sh, so ZF_ROOT and the lib/ui.sh helpers are available,
# and (because the launcher elevates) we run as root - which a raw HCI socket
# needs.
#
# This is the Pi's own radio, not the BadBLE bridge board. It listens to
# advertisements: the part of Bluetooth that is broadcast to the room. It
# cannot hear connections between other devices, and no option here will
# change that - the chip has no monitor mode.
#
# Wi-Fi and Bluetooth share one chip and one antenna, so a long scan slows
# anything running over Wi-Fi, including the SSH session you may be reading
# this through. Scans are therefore timed rather than open-ended.

BLUETOOTH_DIR_NAME="bluetooth"

bluetooth_adapter() { echo "hci${1:-0}"; }

bluetooth_adapter_present() { [[ -d /sys/class/bluetooth/hci0 ]]; }

bluetooth_adapter_up() {
  local flags
  flags="$(hciconfig hci0 2>/dev/null | tr -d '\t')"
  [[ $flags == *"UP RUNNING"* ]]
}

bluetooth_status() {
  local d="$ZF_ROOT/$BLUETOOTH_DIR_NAME"

  if ! bluetooth_adapter_present; then
    zf_warn "Adapter     : no hci0"
    zf_info "              the radio may be disabled in the boot config,"
    zf_info "              or soft-blocked: check 'rfkill list bluetooth'"
    return
  fi
  zf_ok "Adapter     : hci0 present"

  if bluetooth_adapter_up; then
    zf_ok "State       : up and running"
  else
    zf_warn "State       : down - bring it up with 'hciconfig hci0 up'"
  fi

  echo
  ( cd "$d" && python3 zeroflip_bt.py info 2>&1 ) | while IFS= read -r line; do
    zf_info "$line"
  done || true
}

# How long to listen for. Kept short by default because the radio shares its
# antenna with Wi-Fi.
bluetooth_ask_seconds() {
  local secs
  secs="$(zf_ask "Listen for how many seconds (b=back) [${1:-10}]:" "${1:-10}")" \
    || return 1                        # only this one means "the user left"
  [[ $secs =~ ^[0-9]+$ ]] || secs="${1:-10}"
  printf '%s\n' "$secs"
}

bluetooth_scan() {                       # bluetooth_scan [--active]
  local d="$ZF_ROOT/$BLUETOOTH_DIR_NAME" secs
  echo
  if ! bluetooth_adapter_present; then
    zf_err "No hci0, so there is nothing to listen with."
    zf_pause; return
  fi
  if [[ ${1:-} == --active ]]; then
    zf_warn "An active scan sends scan requests, so this radio becomes"
    zf_warn "visible to anything listening. Passive scanning only receives."
    zf_confirm "Scan actively?" || return 0
  fi
  secs="$(bluetooth_ask_seconds 10)" || return 0
  echo
  ( cd "$d" && python3 zeroflip_bt.py scan --seconds "$secs" ${1:+--active} ) \
    || zf_err "The scan did not finish."
  zf_pause
}

bluetooth_watch() {
  local d="$ZF_ROOT/$BLUETOOTH_DIR_NAME" addr secs
  echo
  zf_info "Follow one device's signal as it comes and goes - useful for"
  zf_info "working out which thing in the room an address belongs to."
  echo
  addr="$(zf_ask "Address, as shown by a scan (b=back):")" || return 0
  if ! [[ $addr =~ ^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$ ]]; then
    zf_err "That is not a Bluetooth address (AA:BB:CC:DD:EE:FF)."
    zf_pause; return
  fi
  secs="$(bluetooth_ask_seconds 30)" || return 0
  echo
  ( cd "$d" && python3 zeroflip_bt.py watch "$addr" --seconds "$secs" ) \
    || zf_err "Nothing heard from that address."
  zf_pause
}

bluetooth_capture() {
  local d="$ZF_ROOT/$BLUETOOTH_DIR_NAME" secs out
  echo
  zf_info "Records what this Pi's host and controller say to each other,"
  zf_info "as a pcap for Wireshark. That covers connections this Pi is part"
  zf_info "of - already decrypted - but not other people's."
  echo
  secs="$(bluetooth_ask_seconds 30)" || return 0
  out="/var/log/zeroflip/hci-$(date +%Y%m%d-%H%M%S).pcap"
  mkdir -p "$(dirname "$out")"
  ( cd "$d" && python3 zeroflip_bt.py capture --seconds "$secs" --output "$out" ) \
    || zf_err "Capture failed."
  zf_pause
}

bluetooth_menu() {
  local d="$ZF_ROOT/$BLUETOOTH_DIR_NAME" choice
  while true; do
    zf_banner
    zf_title "Bluetooth - listen to what is advertising nearby"
    if ! bluetooth_adapter_present; then
      zf_warn "No hci0: the radio is missing or disabled."
      echo
    elif ! bluetooth_adapter_up; then
      zf_warn "hci0 is down. Bring it up with: hciconfig hci0 up"
      echo
    fi
    cat <<'MENU'
   1)  Scan for devices                (passive - listens only)
   2)  Scan and ask for names          (active - this radio transmits)
   3)  Follow one device               (watch its signal over time)
   4)  Adapter and limits              (what it can and cannot hear)
   5)  Capture HCI traffic to a pcap   (this Pi's own traffic)
   6)  Run module self-tests
   b)  Back

MENU
    read -rp "  bluetooth> " choice || return 0
    case "$choice" in
      1) bluetooth_scan ;;
      2) bluetooth_scan --active ;;
      3) bluetooth_watch ;;
      4) echo; bluetooth_status; zf_pause ;;
      5) bluetooth_capture ;;
      6) echo; ( cd "$d" && python3 -m unittest discover -s tests ) \
           || zf_err "Tests failed."; zf_pause ;;
      b | B | q | Q) return 0 ;;
      *) ;;
    esac
  done
}

zf_register 25 "Bluetooth" "Scan and inspect Bluetooth LE advertising" bluetooth_menu
