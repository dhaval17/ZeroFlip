# NFC module for ZeroFlip.
#
# Sourced by zeroflip.sh, so ZF_ROOT and the lib/ui.sh helpers are available.
#
# Targets the red HW-147C V0.0.1 (Si512) 13.56 MHz module frequently sold as a
# "PN532 NFC V3". It sits at I2C address 0x28 (not 0x24) and uses the vendored
# pure-Python `si512` driver from hw147c-si512-rpi.

NFC_MARKER="# ZeroFlip NFC (HW-147C Si512 on I2C)"
NFC_I2C_DEV="${NFC_I2C_DEV:-/dev/i2c-1}"
NFC_I2C_ADDR="${NFC_I2C_ADDR:-0x28}"
NFC_BOOT_DIR="${NFC_BOOT_DIR:-}"

nfc_bootfile() {                         # nfc_bootfile config.txt
  if [[ -n $NFC_BOOT_DIR ]]; then
    echo "$NFC_BOOT_DIR/$1"
  elif [[ -f /boot/firmware/$1 ]]; then
    echo "/boot/firmware/$1"
  else
    echo "/boot/$1"
  fi
}

nfc_i2c_configured() {
  local cfg
  cfg="$(nfc_bootfile config.txt)"
  grep -qsE '^dtparam=i2c_arm=on([[:space:]]|$)' "$cfg"
}

nfc_needs_reboot() {
  nfc_i2c_configured && [[ ! -e $NFC_I2C_DEV ]]
}

nfc_replace() {
  local new="$1.zeroflip.new"
  if [[ -n $2 ]] && printf '%s\n' "$2" > "$new" && sync "$new" &&
     mv -f "$new" "$1"; then
    return 0
  fi
  rm -f "$new"
  return 1
}

nfc_offer_reboot() {
  if zf_confirm "Reboot now?"; then
    zf_info "Rebooting..."
    reboot
  fi
}

nfc_enable() {
  local cfg stamp text
  cfg="$(nfc_bootfile config.txt)"
  echo
  if [[ ! -f $cfg ]]; then
    zf_err "Boot config not found."
    zf_pause; return 0
  fi
  if nfc_i2c_configured; then
    zf_ok "I2C is already enabled in $cfg."
    if nfc_needs_reboot; then
      zf_warn "A reboot is still needed for $NFC_I2C_DEV to appear."
      nfc_offer_reboot
    fi
    zf_pause; return 0
  fi

  zf_info "ZeroFlip will switch on I2C (dtparam=i2c_arm=on) in $cfg."
  zf_info "A timestamped backup will be kept next to the file."
  echo
  zf_confirm "Make this change?" ||
    { zf_info "No changes made."; zf_pause; return 0; }

  stamp="zeroflip.bak-$(date +%Y%m%d-%H%M%S)"
  if ! cp -a "$cfg" "$cfg.$stamp"; then
    zf_err "Could not make backup, so nothing was changed."
    zf_pause; return 0
  fi

  text="$(cat "$cfg")" &&
    nfc_replace "$cfg" "$text"$'\n\n[all]\n'"$NFC_MARKER"$'\ndtparam=i2c_arm=on' ||
    { zf_err "Could not write $cfg; it is unchanged."; zf_pause; return 0; }

  zf_ok "Done. A reboot is required for $NFC_I2C_DEV to appear."
  zf_info "Set SW1 to I2C (1=ON, 2=OFF) and wire with power off:"
  zf_info "  VCC -> pin 1 (3.3V), GND -> pin 6, SDA -> pin 3, SCL -> pin 5."
  nfc_offer_reboot
  zf_pause
}

nfc_saved_count() {
  local f n=0
  for f in "$ZF_ROOT"/nfc/cards/*.nfc; do
    [[ -e $f ]] && n=$((n + 1))
  done
  echo "$n"
}

nfc_status() {
  local d="$ZF_ROOT/nfc"
  if nfc_i2c_configured; then
    zf_ok   "Boot config : I2C enabled"
  else
    zf_warn "Boot config : I2C not enabled - use 'Enable I2C'"
  fi
  if [[ -e $NFC_I2C_DEV ]]; then
    zf_ok   "I2C device  : $NFC_I2C_DEV present"
  else
    zf_warn "I2C device  : no $NFC_I2C_DEV"
  fi
  if nfc_needs_reboot; then
    zf_warn "Reboot      : needed before $NFC_I2C_DEV appears"
  fi
  if python3 -c 'import smbus2' 2>/dev/null; then
    zf_ok   "smbus2      : installed"
  else
    zf_warn "smbus2      : not installed (sudo apt install python3-smbus2)"
  fi
  zf_info "Saved cards : $(nfc_saved_count) in nfc/cards/"
  echo
  if [[ -e $NFC_I2C_DEV ]] && python3 -c 'import smbus2' 2>/dev/null; then
    ( cd "$d" && python3 zeroflip_nfc.py info --address "$NFC_I2C_ADDR" 2>&1 ) |
      while IFS= read -r line; do zf_info "$line"; done || true
    zf_info ""
    zf_info "Note: HW-147C (Si512) appears at 0x28. A genuine PN532 shows at 0x24."
  fi
}

nfc_ask_save() {
  local name
  name="$(zf_ask "Save as name (blank = don't save, b=back):" "")" || return 1
  if [[ $name == */* ]]; then
    zf_err "A name cannot contain a slash."
    return 2
  fi
  printf '%s\n' "$name"
}

nfc_read_and_save() {
  local name
  echo
  name="$(zf_ask "Name for the card, e.g. badge (b=back):")" || return 0
  if [[ $name == */* ]]; then
    zf_err "A name cannot contain a slash."
    zf_pause; return 0
  fi
  if [[ -e "$ZF_ROOT/nfc/cards/${name%.nfc}.nfc" ]]; then
    zf_warn "There is already a card called ${name%.nfc}."
    zf_confirm "Replace it?" || { zf_info "Kept as it is."; zf_pause; return 0; }
    zf_run_until_interrupt python3 "$ZF_ROOT/nfc/zeroflip_nfc.py" read \
      --address "$NFC_I2C_ADDR" --force --save="$name"
  else
    zf_run_until_interrupt python3 "$ZF_ROOT/nfc/zeroflip_nfc.py" read \
      --address "$NFC_I2C_ADDR" --save="$name"
  fi
  zf_pause
}

nfc_dump_mifare() {
  local name rc=0
  echo
  name="$(nfc_ask_save)" || rc=$?
  [[ $rc -eq 1 ]] && return 0
  [[ $rc -eq 2 ]] && { zf_pause; return 0; }
  if [[ -n $name ]]; then
    if [[ -e "$ZF_ROOT/nfc/cards/${name%.nfc}.nfc" ]]; then
      zf_warn "There is already a card called ${name%.nfc}."
      zf_confirm "Replace it?" || { zf_info "Kept as it is."; zf_pause; return 0; }
      zf_run_until_interrupt python3 "$ZF_ROOT/nfc/zeroflip_nfc.py" dump-mifare \
        --address "$NFC_I2C_ADDR" --force --save="$name"
    else
      zf_run_until_interrupt python3 "$ZF_ROOT/nfc/zeroflip_nfc.py" dump-mifare \
        --address "$NFC_I2C_ADDR" --save="$name"
    fi
  else
    zf_run_until_interrupt python3 "$ZF_ROOT/nfc/zeroflip_nfc.py" dump-mifare \
      --address "$NFC_I2C_ADDR"
  fi
  zf_pause
}

nfc_emv() {
  local pause
  echo
  pause="$(zf_ask "Pause between reads in seconds (min 0, default 1.0, b=back):" "1.0")" || return 0
  echo
  zf_run_until_interrupt python3 "$ZF_ROOT/nfc/zeroflip_nfc.py" emv \
    --address "$NFC_I2C_ADDR" --unmasked --continuous --pause "$pause"
  zf_pause
}

nfc_pos() {
  local amount currency
  echo
  amount="$(zf_ask "Simulated amount (b=back):" "1.00")" || return 0
  currency="$(zf_ask "Currency (EUR/GBP/INR/USD, b=back):" "USD")" || return 0
  currency="${currency^^}"
  case "$currency" in
    EUR | GBP | INR | USD) ;;
    *)
      zf_err "Unsupported currency: $currency (use EUR, GBP, INR, or USD)."
      zf_pause; return 0
      ;;
  esac
  echo
  zf_run_until_interrupt python3 "$ZF_ROOT/nfc/zeroflip_nfc.py" pos \
    --address "$NFC_I2C_ADDR" --amount "$amount" --currency "$currency" --unmasked
  zf_pause
}

nfc_menu() {
  local d="$ZF_ROOT/nfc" choice
  while true; do
    zf_banner
    zf_title "NFC - read 13.56 MHz cards (HW-147C / Si512 at $NFC_I2C_ADDR)"
    if ! nfc_i2c_configured; then
      zf_warn "I2C is not enabled yet - start with option 1."
      echo
    elif nfc_needs_reboot; then
      zf_warn "Reboot the Pi before using the reader."
      echo
    fi
    cat <<'MENU'
   1)  Enable I2C                      (one-time; reboots)
   2)  Reader status & self-test
   3)  Scan cards live                 (UID, ATQA, SAK, card type)
   4)  Read a card and save it         (as a Flipper .nfc file)
   5)  Dump MIFARE Classic 1K          (all 16 sectors, optional save)
   6)  Read NTAG / Ultralight pages    (pages 4..15)
   7)  Read contactless EMV cards      (continuous, unmasked PAN/Track 2)
   8)  Simulated offline POS test      (amount + currency, NO charge)
   9)  Probe ISO-DEP / DESFire         (ATS, PPSE, NDEF, DESFire info)
  10)  List saved cards                (no hardware needed)
  11)  Run module self-tests
   b)  Back

MENU
    read -rp "  nfc> " choice || return 0
    case "$choice" in
      1) nfc_enable ;;
      2) echo; nfc_status; zf_pause ;;
      3) echo; zf_run_until_interrupt python3 "$d/zeroflip_nfc.py" scan \
           --address "$NFC_I2C_ADDR"; zf_pause ;;
      4) nfc_read_and_save ;;
      5) nfc_dump_mifare ;;
      6) echo; zf_run_until_interrupt python3 "$d/zeroflip_nfc.py" read-ntag \
           --address "$NFC_I2C_ADDR"; zf_pause ;;
      7) nfc_emv ;;
      8) nfc_pos ;;
      9) echo; zf_run_until_interrupt python3 "$d/zeroflip_nfc.py" probe \
           --address "$NFC_I2C_ADDR"; zf_pause ;;
      10) echo; ( cd "$d" && python3 zeroflip_nfc.py list ) ||
           zf_err "Could not list saved cards."; zf_pause ;;
      11) echo; ( cd "$d" && python3 -m unittest discover -s tests ) ||
           zf_err "Tests failed."; zf_pause ;;
      b | B | q | Q) return 0 ;;
      *) ;;
    esac
  done
}

zf_register 35 "NFC" "Read 13.56 MHz NFC cards (HW-147C / Si512)" nfc_menu
