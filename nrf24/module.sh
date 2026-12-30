# 2.4 GHz radio module for ZeroFlip (nRF24L01+ PA+LNA on SPI0).
#
# Sourced by zeroflip.sh, so ZF_ROOT and the lib/ui.sh helpers are available.
# Strictly passive / diagnostic: spectrum scanning (RPD) and receive-only ESB
# listening (EN_AA=0). No jamming or continuous-carrier TX modes.

NRF24_MARKER="# ZeroFlip 2.4 GHz (nRF24L01+ PA+LNA on SPI0)"
NRF24_SPI_DEV="${NRF24_SPI_DEV:-/dev/spidev0.0}"
NRF24_BOOT_DIR="${NRF24_BOOT_DIR:-}"

nrf24_bootfile() {                       # nrf24_bootfile config.txt
  if [[ -n $NRF24_BOOT_DIR ]]; then
    echo "$NRF24_BOOT_DIR/$1"
  elif [[ -f /boot/firmware/$1 ]]; then
    echo "/boot/firmware/$1"
  else
    echo "/boot/$1"
  fi
}

nrf24_spi_configured() {
  local cfg
  cfg="$(nrf24_bootfile config.txt)"
  grep -qsE '^dtparam=spi=on([[:space:]]|$)' "$cfg"
}

nrf24_needs_reboot() {
  nrf24_spi_configured && [[ ! -e $NRF24_SPI_DEV ]]
}

nrf24_replace() {
  local new="$1.zeroflip.new"
  if [[ -n $2 ]] && printf '%s\n' "$2" > "$new" && sync "$new" &&
     mv -f "$new" "$1"; then
    return 0
  fi
  rm -f "$new"
  return 1
}

nrf24_offer_reboot() {
  if zf_confirm "Reboot now?"; then
    zf_info "Rebooting..."
    reboot
  fi
}

nrf24_enable_spi() {
  local cfg stamp text
  cfg="$(nrf24_bootfile config.txt)"
  echo
  if [[ ! -f $cfg ]]; then
    zf_err "Boot config not found."
    zf_pause; return 0
  fi
  if nrf24_spi_configured; then
    zf_ok "SPI is already enabled in $cfg."
    if nrf24_needs_reboot; then
      zf_warn "A reboot is still needed for $NRF24_SPI_DEV to appear."
      nrf24_offer_reboot
    fi
    zf_pause; return 0
  fi

  zf_info "ZeroFlip will enable SPI (dtparam=spi=on) in $cfg."
  zf_info "A timestamped backup will be kept next to the file."
  echo
  zf_confirm "Make this change?" ||
    { zf_info "No changes made."; zf_pause; return 0; }

  stamp="zeroflip.bak-$(date +%Y%m%d-%H%M%S)"
  if ! cp -a "$cfg" "$cfg.$stamp"; then
    zf_err "Could not make backup, so nothing was changed."
    zf_pause; return 0
  fi

  if grep -qsE '^#dtparam=spi=on([[:space:]]|$)' "$cfg"; then
    text="$(sed 's/^#dtparam=spi=on/dtparam=spi=on/' "$cfg")"
  else
    text="$(cat "$cfg")"$'\n\n[all]\n'"$NRF24_MARKER"$'\ndtparam=spi=on'
  fi
  nrf24_replace "$cfg" "$text" ||
    { zf_err "Could not write $cfg; it is unchanged."; zf_pause; return 0; }

  zf_ok "Done. A reboot is required for $NRF24_SPI_DEV to appear."
  zf_info "Wire VCC to 3.3V (Pin 17) ONLY — never 5V."
  nrf24_offer_reboot
  zf_pause
}

nrf24_status() {
  local d="$ZF_ROOT/nrf24"
  if nrf24_spi_configured; then
    zf_ok   "Boot config : SPI enabled"
  else
    zf_warn "Boot config : SPI not enabled - use option 1"
  fi
  if [[ -e $NRF24_SPI_DEV ]]; then
    zf_ok   "SPI device  : $NRF24_SPI_DEV present"
  else
    zf_warn "SPI device  : no $NRF24_SPI_DEV"
  fi
  if python3 -c 'import spidev' 2>/dev/null; then
    zf_ok   "spidev      : installed"
  else
    zf_warn "spidev      : not installed (sudo apt install python3-spidev)"
  fi
  echo
  ( cd "$d" && python3 zeroflip_nrf24.py status 2>&1 ) | while IFS= read -r line; do
    zf_info "$line"
  done || true
}

nrf24_listen_prompt() {
  local d="$ZF_ROOT/nrf24" ch addr rate
  echo
  ch="$(zf_ask "RF channel [0-125, default 76]:" "76")" || return 0
  addr="$(zf_ask "Address [3-5 hex bytes, default E7:E7:E7:E7:E7]:" "E7:E7:E7:E7:E7")" || return 0
  rate="$(zf_ask "Data rate [250k / 1m / 2m, default 2m]:" "2m")" || return 0
  echo
  zf_run_until_interrupt python3 "$d/zeroflip_nrf24.py" listen \
    --channel "$ch" --address "$addr" --rate "$rate"
  zf_pause
}

nrf24_tx_prompt() {
  local d="$ZF_ROOT/nrf24" ch addr power msg
  echo
  zf_warn "Ensure the SMA antenna is screwed on and the 10-100 uF cap is fitted."
  ch="$(zf_ask "RF channel [0-125, default 76]:" "76")" || return 0
  addr="$(zf_ask "Address [3-5 hex bytes, default E7:E7:E7:E7:E7]:" "E7:E7:E7:E7:E7")" || return 0
  power="$(zf_ask "Power [min / low / high / max, default min]:" "min")" || return 0
  msg="$(zf_ask "Test message [max 32B]:" "ZeroFlip TX test")" || return 0
  echo
  ( cd "$d" && python3 zeroflip_nrf24.py tx --channel "$ch" --address "$addr" --power "$power" --message "$msg" ) ||
    zf_err "TX test failed."
  zf_pause
}

nrf24_menu() {
  local d="$ZF_ROOT/nrf24" choice
  while true; do
    zf_banner
    zf_title "2.4 GHz - nRF24L01+ PA+LNA (scan, ESB listen & TX test)"
    if [[ ! -e $NRF24_SPI_DEV ]]; then
      zf_warn "No $NRF24_SPI_DEV yet — use option 1 to enable SPI and reboot."
      echo
    fi
    cat <<'MENU'
   1)  Enable SPI                      (one-time; reboots)
   2)  Status & register dump
   3)  Spectrum scan                   (one-shot, 2400-2525 MHz)
   4)  Spectrum scan (live)            (Ctrl-C to stop)
   5)  ESB packet listener             (passive, EN_AA=0)
   6)  ESB transmit                    (bounded test packet; antenna+cap)
   7)  Two-way test vs nRF52840        (ProMicro ESB bridge on /dev/ttyACM0)
   8)  Run module self-tests
   b)  Back

MENU
    read -rp "  nrf24> " choice || return 0
    case "$choice" in
      1) nrf24_enable_spi ;;
      2) echo; nrf24_status; zf_pause ;;
      3) echo; ( cd "$d" && python3 zeroflip_nrf24.py scan --sweeps 40 ) ||
           zf_err "Scan failed."; zf_pause ;;
      4) echo; zf_run_until_interrupt python3 "$d/zeroflip_nrf24.py" scan --watch --sweeps 20; zf_pause ;;
      5) nrf24_listen_prompt ;;
      6) nrf24_tx_prompt ;;
      7) echo; ( cd "$d" && python3 zeroflip_nrf24.py peer-test ) ||
           zf_err "Peer test failed."; zf_pause ;;
      8) echo; ( cd "$d" && python3 -m unittest discover -s tests ) ||
           zf_err "Tests failed."; zf_pause ;;
      b | B | q | Q) return 0 ;;
      *) ;;
    esac
  done
}

zf_register 45 "2.4 GHz" "Spectrum scan and ESB listen (nRF24L01+ PA+LNA)" nrf24_menu
