# RFID module for ZeroFlip.
#
# Sourced by zeroflip.sh, so ZF_ROOT and the lib/ui.sh helpers are available,
# and (because the launcher elevates) we run as root.
#
# An RDM6300 reads 125 kHz EM4100 cards and sends their numbers over one wire
# into the Pi's serial port. Two things have to be true of the boot config for
# that: the port is switched on, and Linux is not using it as a login console,
# which would read the cards' bytes as somebody typing.
#
# The port is the Pi's second, simpler UART. The good one stays with Bluetooth,
# and at 9600 baud the reader does not miss it.

RFID_MARKER="# ZeroFlip RFID (RDM6300 on GPIO15)"

# Overridable, so the tests can edit copies rather than a real boot config.
RFID_PORT="${RFID_PORT:-/dev/serial0}"
RFID_BOOT_DIR="${RFID_BOOT_DIR:-}"
RFID_RUNNING_CMDLINE="${RFID_RUNNING_CMDLINE:-/proc/cmdline}"

rfid_bootfile() {                        # rfid_bootfile config.txt|cmdline.txt
  if [[ -n $RFID_BOOT_DIR ]]; then
    echo "$RFID_BOOT_DIR/$1"
  elif [[ -f /boot/firmware/$1 ]]; then
    echo "/boot/firmware/$1"
  else
    echo "/boot/$1"
  fi
}

rfid_uart_added() {
  local cfg
  cfg="$(rfid_bootfile config.txt)"
  grep -qsF "$RFID_MARKER" "$cfg" && grep -qsE '^enable_uart=1' "$cfg"
}

# Is a serial console named in this kernel command line?
rfid_console_in() {
  grep -qsE '(^|[[:space:]])console=(serial0|ttyS0|ttyAMA0)([,[:space:]]|$)' "$1"
}

rfid_configured() {
  rfid_uart_added && ! rfid_console_in "$(rfid_bootfile cmdline.txt)"
}

# Configured, but the running system started before that was so.
rfid_needs_reboot() {
  rfid_configured &&
    { [[ ! -e $RFID_PORT ]] || rfid_console_in "$RFID_RUNNING_CMDLINE"; }
}

# rfid_replace <file> <text>: put new contents in a boot file in one step. A Pi
# with half a cmdline.txt does not start, so the file itself is never open for
# writing, and the caller passes the whole text rather than a pipe that might
# end early.
rfid_replace() {
  local new="$1.zeroflip.new"
  if [[ -n $2 ]] && printf '%s\n' "$2" > "$new" && sync "$new" &&
     mv -f "$new" "$1"; then
    return 0
  fi
  rm -f "$new"
  return 1
}

# The kernel command line without its serial consoles, everything else kept.
rfid_without_console() {
  awk '{
    out = ""
    for (i = 1; i <= NF; i++)
      if ($i !~ /^console=(serial0|ttyS0|ttyAMA0)(,.*)?$/)
        out = out (out == "" ? "" : " ") $i
    print out
  }' "$1"
}

rfid_offer_reboot() {
  if zf_confirm "Reboot now?"; then
    zf_info "Rebooting..."
    reboot
  fi
}

rfid_enable() {
  local cfg cmd stamp text
  cfg="$(rfid_bootfile config.txt)"
  cmd="$(rfid_bootfile cmdline.txt)"
  echo
  if [[ ! -f $cfg || ! -f $cmd ]]; then
    zf_err "Boot config not found."
    zf_pause; return 0
  fi
  if rfid_configured; then
    zf_ok "The reader's serial port is already set up."
    if rfid_needs_reboot; then
      zf_warn "A reboot is still needed for it to take effect."
      rfid_offer_reboot
    fi
    zf_pause; return 0
  fi

  zf_info "ZeroFlip will change how the Pi starts:"
  rfid_uart_added ||
    zf_info "  - switch on the serial port on GPIO15, in $cfg"
  if rfid_console_in "$cmd"; then
    zf_info "  - stop using that port as a login console, in $cmd"
    zf_warn "    If you log in through a serial cable, that will stop working."
    zf_warn "    SSH, and a screen and keyboard, are not affected."
  fi
  zf_info "Bluetooth is not affected. Backups are kept next to the files."
  echo
  zf_confirm "Make these changes?" ||
    { zf_info "No changes made."; zf_pause; return 0; }

  stamp="zeroflip.bak-$(date +%Y%m%d-%H%M%S)"
  if ! cp -a "$cfg" "$cfg.$stamp" || ! cp -a "$cmd" "$cmd.$stamp"; then
    zf_err "Could not make backups, so nothing was changed."
    zf_pause; return 0
  fi
  if ! rfid_uart_added; then
    text="$(cat "$cfg")" &&
      rfid_replace "$cfg" "$text"$'\n\n[all]\n'"$RFID_MARKER"$'\nenable_uart=1' ||
      { zf_err "Could not write $cfg; it is unchanged."; zf_pause; return 0; }
  fi
  if rfid_console_in "$cmd"; then
    text="$(rfid_without_console "$cmd")" && rfid_replace "$cmd" "$text" ||
      { zf_err "Could not write $cmd; it is unchanged."; zf_pause; return 0; }
  fi

  zf_ok "Done. A reboot is required for it to take effect."
  zf_info "Wire the reader with the power off: 5V to pin 4, GND to pin 9 and"
  zf_info "TX to pin 10. Leave its RX unconnected."
  rfid_offer_reboot
  zf_pause
}

rfid_saved_count() {
  local f n=0
  for f in "$ZF_ROOT"/rfid/cards/*.rfid; do
    [[ -e $f ]] && n=$((n + 1))
  done
  echo "$n"
}

rfid_status() {
  local cmd port
  cmd="$(rfid_bootfile cmdline.txt)"
  if rfid_uart_added; then
    zf_ok   "Boot config : serial port switched on"
  else
    zf_warn "Boot config : serial port not switched on - use 'Enable the reader'"
  fi
  if rfid_console_in "$cmd"; then
    zf_warn "Console     : using the reader's port - use 'Enable the reader'"
  else
    zf_ok   "Console     : not using the reader's port"
  fi
  if [[ -e $RFID_PORT ]]; then
    port="$(readlink -f "$RFID_PORT" || true)"
    zf_ok   "Serial port : $RFID_PORT (${port:-unknown})"
  else
    zf_warn "Serial port : no $RFID_PORT"
  fi
  if rfid_needs_reboot; then
    zf_warn "Reboot      : needed before the reader can be used"
  fi
  if python3 -c 'import serial' 2>/dev/null; then
    zf_ok   "pyserial    : installed"
  else
    zf_warn "pyserial    : not installed (apt install python3-serial)"
  fi
  zf_info "Saved cards : $(rfid_saved_count) in rfid/cards/"
  echo
  zf_info "The reader only talks when it sees a card, so whether it is wired up"
  zf_info "cannot be checked from here. Reading a card is the test."
}

# Ctrl-C while waiting for a card goes back to the menu, not out of the app. The
# command says for itself why nothing was read.
rfid_read() {                            # rfid_read [extra options for `read`]
  zf_run_until_interrupt python3 "$ZF_ROOT/rfid/zeroflip_rfid.py" read \
    --port "$RFID_PORT" "$@"
}

rfid_read_and_save() {
  local name
  echo
  name="$(zf_ask "Name for the card, e.g. office (b=back):")" || return 0
  if [[ $name == */* ]]; then
    zf_err "A name cannot contain a slash."
    zf_pause; return 0
  fi
  if [[ -e "$ZF_ROOT/rfid/cards/${name%.rfid}.rfid" ]]; then
    zf_warn "There is already a card called ${name%.rfid}."
    zf_confirm "Replace it?" || { zf_info "Kept as it is."; zf_pause; return 0; }
    rfid_read --force --save="$name"
  else
    rfid_read --save="$name"
  fi
  zf_pause
}

rfid_menu() {
  local d="$ZF_ROOT/rfid" choice
  while true; do
    zf_banner
    zf_title "RFID - read 125 kHz EM4100 cards"
    if ! rfid_configured; then
      zf_warn "The reader is not enabled yet - start with option 1."
      echo
    elif rfid_needs_reboot; then
      zf_warn "Reboot the Pi before using the reader."
      echo
    fi
    cat <<'MENU'
   1)  Enable the reader               (one-time; reboots)
   2)  Reader status
   3)  Read a card                     (shows it - nothing is saved)
   4)  Read a card and save it         (as a Flipper .rfid file)
   5)  List saved cards                (no hardware needed)
   6)  Run module self-tests
   b)  Back

MENU
    read -rp "  rfid> " choice || return 0
    case "$choice" in
      1) rfid_enable ;;
      2) echo; rfid_status; zf_pause ;;
      3) echo; rfid_read; zf_pause ;;
      4) rfid_read_and_save ;;
      5) echo; ( cd "$d" && python3 zeroflip_rfid.py list ) ||
           zf_err "Could not list the cards."; zf_pause ;;
      6) echo; ( cd "$d" && python3 -m unittest discover -s tests ) ||
           zf_err "Tests failed."; zf_pause ;;
      b | B | q | Q) return 0 ;;
      *) ;;
    esac
  done
}

zf_register 30 "RFID" "Read and save 125 kHz EM4100 cards" rfid_menu
