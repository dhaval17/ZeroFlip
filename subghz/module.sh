# Sub-GHz radio module for ZeroFlip (CC1101 / Ebyte E07-M1101D-SMA on SPI0 CE1).
#
# Sourced by zeroflip.sh, so ZF_ROOT and the lib/ui.sh helpers are available.
# Step 2 is strictly passive / diagnostic (status, RSSI meter, spectrum scan).

SUBGHZ_MARKER="# ZeroFlip Sub-GHz (CC1101 on SPI0 CE1)"
SUBGHZ_SPI_DEV="${SUBGHZ_SPI_DEV:-/dev/spidev0.1}"
SUBGHZ_BOOT_DIR="${SUBGHZ_BOOT_DIR:-}"

subghz_bootfile() {
  if [[ -n $SUBGHZ_BOOT_DIR ]]; then
    echo "$SUBGHZ_BOOT_DIR/$1"
  elif [[ -f /boot/firmware/$1 ]]; then
    echo "/boot/firmware/$1"
  else
    echo "/boot/$1"
  fi
}

subghz_spi_configured() {
  local cfg
  cfg="$(subghz_bootfile config.txt)"
  grep -qsE '^dtparam=spi=on([[:space:]]|$)' "$cfg"
}

subghz_needs_reboot() {
  subghz_spi_configured && [[ ! -e $SUBGHZ_SPI_DEV ]]
}

subghz_replace() {
  local new="$1.zeroflip.new"
  if [[ -n $2 ]] && printf '%s\n' "$2" > "$new" && sync "$new" &&
     mv -f "$new" "$1"; then
    return 0
  fi
  rm -f "$new"
  return 1
}

subghz_offer_reboot() {
  if zf_confirm "Reboot now?"; then
    zf_info "Rebooting..."
    reboot
  fi
}

subghz_enable_spi() {
  local cfg stamp text
  cfg="$(subghz_bootfile config.txt)"
  echo
  if [[ ! -f $cfg ]]; then
    zf_err "Boot config not found."
    zf_pause; return 0
  fi
  if subghz_spi_configured; then
    zf_ok "SPI is already enabled in $cfg."
    if subghz_needs_reboot; then
      zf_warn "A reboot is still needed for $SUBGHZ_SPI_DEV to appear."
      subghz_offer_reboot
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
    text="$(cat "$cfg")"$'\n\n[all]\n'"$SUBGHZ_MARKER"$'\ndtparam=spi=on'
  fi
  subghz_replace "$cfg" "$text" ||
    { zf_err "Could not write $cfg; it is unchanged."; zf_pause; return 0; }

  zf_ok "Done. A reboot is required for $SUBGHZ_SPI_DEV to appear."
  zf_info "Wire VCC to 3.3V (Pin 17) ONLY — never 5V."
  subghz_offer_reboot
  zf_pause
}

subghz_status() {
  local d="$ZF_ROOT/subghz"
  if subghz_spi_configured; then
    zf_ok   "Boot config : SPI enabled"
  else
    zf_warn "Boot config : SPI not enabled - use option 1"
  fi
  if [[ -e $SUBGHZ_SPI_DEV ]]; then
    zf_ok   "SPI device  : $SUBGHZ_SPI_DEV present"
  else
    zf_warn "SPI device  : no $SUBGHZ_SPI_DEV"
  fi
  if python3 -c 'import spidev' 2>/dev/null; then
    zf_ok   "spidev      : installed"
  else
    zf_warn "spidev      : not installed (sudo apt install python3-spidev)"
  fi
  echo
  ( cd "$d" && python3 zeroflip_subghz.py status 2>&1 ) | while IFS= read -r line; do
    zf_info "$line"
  done || true
}

subghz_rssi_prompt() {
  local d="$ZF_ROOT/subghz" freq preset
  echo
  freq="$(zf_ask "Frequency in MHz [387-464, default 433.92]:" "433.92")" || return 0
  preset="$(zf_ask "Preset [AM650 / AM270 / FM238 / FM476, default AM650]:" "AM650")" || return 0
  echo
  zf_run_until_interrupt python3 "$d/zeroflip_subghz.py" rssi \
    --freq "$freq" --preset "$preset" --watch
  zf_pause
}

subghz_rx_prompt() {
  local d="$ZF_ROOT/subghz" freq preset secs squelch
  echo
  freq="$(zf_ask "Frequency in MHz [387-464, default 433.92]:" "433.92")" || return 0
  preset="$(zf_ask "Preset [AM650 / AM270 / FM238 / FM476, default AM650]:" "AM650")" || return 0
  secs="$(zf_ask "Capture seconds [default 10]:" "10")" || return 0
  squelch="$(zf_ask "RSSI squelch dBm [default -75]:" "-75")" || return 0
  echo
  ( cd "$d" && python3 zeroflip_subghz.py rx-raw \
      --freq "$freq" --preset "$preset" --seconds "$secs" --squelch-dbm "$squelch" ) ||
    zf_err "Capture failed."
  zf_pause
}

subghz_scan_all_prompt() {
  local d="$ZF_ROOT/subghz" mode
  echo
  zf_info "Sweeps ALL 3 CC1101 hardware bands: 300-348, 387-464, 779-928 MHz."
  zf_warn "Note: 300-348 & 779-928 MHz are attenuated on the 433 MHz-tuned E07-M1101D-SMA."
  echo
  mode="$(zf_ask "Mode [1=one-shot (2 sweeps), 2=live watch, default 1]:" "1")" || return 0
  echo
  if [[ $mode == 2 ]]; then
    zf_run_until_interrupt python3 "$d/zeroflip_subghz.py" scan-all --sweeps 1 --watch
  else
    ( cd "$d" && python3 zeroflip_subghz.py scan-all --sweeps 2 ) || zf_err "Scan-all failed."
  fi
  zf_pause
}

subghz_analyzer_prompt() {
  local d="$ZF_ROOT/subghz" mode margin
  echo
  mode="$(zf_ask "Range [1=432.5-435.5 MHz @50kHz, 2=387-464 MHz @500kHz, default 1]:" "1")" || return 0
  margin="$(zf_ask "Trigger margin above baseline dB [default 15]:" "15")" || return 0
  echo
  if [[ $mode == 2 ]]; then
    zf_run_until_interrupt python3 "$d/zeroflip_subghz.py" analyze --wide --margin-db "$margin"
  else
    zf_run_until_interrupt python3 "$d/zeroflip_subghz.py" analyze --margin-db "$margin"
  fi
  zf_pause
}

subghz_watch_prompt() {
  local d="$ZF_ROOT/subghz" freq preset margin
  echo
  freq="$(zf_ask "Frequency in MHz [387-464, default 433.92]:" "433.92")" || return 0
  preset="$(zf_ask "Preset [AM650 / AM270 / FM238 / FM476, default AM650]:" "AM650")" || return 0
  margin="$(zf_ask "Auto-squelch margin above floor dB [default 15]:" "15")" || return 0
  echo
  zf_run_until_interrupt python3 "$d/zeroflip_subghz.py" watch \
    --freq "$freq" --preset "$preset" --margin-db "$margin"
  zf_pause
}

subghz_compose_prompt() {
  local d="$ZF_ROOT/subghz" pnum proto default_val default_te val freq preset te act outname power reps
  local -a te_arg=()
  echo
  cat <<'PROTOS'
  Choose signal protocol:
    1) ev1527          (24-bit hex, e.g. 0x0FBA61)
    2) pt2262          (12 tri-state chars 0/1/F, e.g. 0011FF001100)
    3) ht12e           (12-bit hex, e.g. 0xA5C)
    4) came12          (12-bit hex, e.g. 0xABC)
    5) came24          (24-bit hex, e.g. 0x123456)
    6) nice12          (12-bit hex, e.g. 0x5A3)
    7) nice24          (24-bit hex, e.g. 0x123456)
    8) bits-pwm        (binary 0/1, 1:3/3:1 pulse width)
    9) bits-ook        (binary 0/1, raw on/off NRZ)
   10) bits-manchester (binary 0/1, Manchester)
   11) raw             (signed us pairs, e.g. 350 -1050 1050 -350)
PROTOS
  echo
  pnum="$(zf_ask "Protocol [1-11, default 1]:" "1")" || return 0
  case "$pnum" in
    1)  proto="ev1527";          default_val="0x0FBA61";                    default_te="334" ;;
    2)  proto="pt2262";          default_val="0011FF001100";                default_te="334" ;;
    3)  proto="ht12e";           default_val="0xA5C";                       default_te="350" ;;
    4)  proto="came12";          default_val="0xABC";                       default_te="320" ;;
    5)  proto="came24";          default_val="0x123456";                    default_te="320" ;;
    6)  proto="nice12";          default_val="0x5A3";                       default_te="700" ;;
    7)  proto="nice24";          default_val="0x123456";                    default_te="700" ;;
    8)  proto="bits-pwm";        default_val="10110010";                    default_te="350" ;;
    9)  proto="bits-ook";        default_val="10110010";                    default_te="350" ;;
    10) proto="bits-manchester"; default_val="10110010";                    default_te="350" ;;
    11) proto="raw";             default_val="350 -1050 1050 -350 350 -10350"; default_te="" ;;
    *) zf_err "Invalid protocol choice."; zf_pause; return 0 ;;
  esac
  val="$(zf_ask "Value / bits / timings [default $default_val]:" "$default_val")" || return 0
  freq="$(zf_ask "Frequency in MHz [387-464, default 433.92]:" "433.92")" || return 0
  preset="$(zf_ask "Preset [AM650 / AM270, default AM650]:" "AM650")" || return 0
  if [[ -n $default_te ]]; then
    te="$(zf_ask "Base TE in us [default $default_te]:" "$default_te")" || return 0
    te_arg=(--te "$te")
  fi

  echo
  ( cd "$d" && python3 zeroflip_subghz.py compose \
      --protocol "$proto" --value "$val" --freq "$freq" --preset "$preset" "${te_arg[@]}" ) || {
    zf_err "Could not compose signal."
    zf_pause
    return 0
  }

  while true; do
    echo
    cat <<'CACT'
  Actions:  s) Save RAW .sub   p) Save Princeton .sub (ev1527/pt2262)
            t) Transmit now (antenna required)   b) Back
CACT
    read -rp "  compose> " act || return 0
    case "$act" in
      s | S)
        outname="$(zf_ask "Filename (under captures/, e.g. custom.sub):" "custom_${proto}.sub")" || continue
        [[ $outname == *.sub ]] || outname="$outname.sub"
        ( cd "$d" && python3 zeroflip_subghz.py compose \
            --protocol "$proto" --value "$val" --freq "$freq" --preset "$preset" "${te_arg[@]}" \
            --save "$d/captures/$outname" ) | tail -n 2 || zf_err "Save failed."
        ;;
      p | P)
        outname="$(zf_ask "Filename (under captures/, e.g. custom_key.sub):" "custom_key.sub")" || continue
        [[ $outname == *.sub ]] || outname="$outname.sub"
        ( cd "$d" && python3 zeroflip_subghz.py compose \
            --protocol "$proto" --value "$val" --freq "$freq" --preset "$preset" "${te_arg[@]}" \
            --save-princeton "$d/captures/$outname" ) | tail -n 2 || zf_err "Princeton save failed."
        ;;
      t | T)
        zf_warn "Ensure the 433 MHz SMA antenna is screwed on and you own the target device."
        power="$(zf_ask "Power [low / mid / high / max, default mid]:" "mid")" || continue
        reps="$(zf_ask "Repeats [1-100, default 6]:" "6")" || continue
        zf_confirm "Transmit composed $proto signal now?" || continue
        ( cd "$d" && python3 zeroflip_subghz.py compose \
            --protocol "$proto" --value "$val" --freq "$freq" --preset "$preset" "${te_arg[@]}" \
            --tx --power "$power" --repeats "$reps" --confirm-tx ) | tail -n 2 || zf_err "TX failed."
        ;;
      "" | b | B | q | Q) return 0 ;;
      *) ;;
    esac
  done
}

SUBGHZ_PICKED=""

subghz_pick_file() {
  local d="$ZF_ROOT/subghz" sel idx
  local -a files=()
  SUBGHZ_PICKED=""
  while IFS= read -r f; do
    [[ -n $f ]] && files+=("$f")
  done < <(cd "$d" && python3 zeroflip_subghz.py list --plain 2>/dev/null || true)

  if (( ${#files[@]} == 0 )); then
    zf_warn "No .sub captures found in $d/captures/ yet."
    return 1
  fi

  ( cd "$d" && python3 zeroflip_subghz.py list --preview ) || true
  echo
  sel="$(zf_ask "Select number [1-${#files[@]}] or path (blank to cancel):" "1")" || return 1
  [[ -z $sel ]] && return 1
  if [[ $sel =~ ^[0-9]+$ ]] && (( sel >= 1 && sel <= ${#files[@]} )); then
    idx=$((sel - 1))
    SUBGHZ_PICKED="${files[$idx]}"
    return 0
  fi
  if [[ -f $sel ]]; then
    SUBGHZ_PICKED="$sel"
    return 0
  fi
  if [[ -f "$d/captures/$sel" ]]; then
    SUBGHZ_PICKED="$d/captures/$sel"
    return 0
  fi
  zf_err "Selection not found: $sel"
  return 1
}

subghz_inspect_prompt() {
  local d="$ZF_ROOT/subghz" path act bnum outname newname reps power
  echo
  subghz_pick_file || { zf_pause; return 0; }
  path="$SUBGHZ_PICKED"
  echo
  ( cd "$d" && python3 zeroflip_subghz.py inspect "$path" ) || { zf_err "Inspect failed."; zf_pause; return 0; }

  while true; do
    echo
    cat <<'ACTIONS'
  Actions:  w) Waveform + bits   c) Export clean RAW .sub   p) Export Princeton .sub
            t) Replay burst      r) Rename                  d) Delete    b) Back
ACTIONS
    read -rp "  inspect> " act || return 0
    case "$act" in
      w | W)
        bnum="$(zf_ask "Burst # for waveform [default 1]:" "1")" || continue
        echo
        ( cd "$d" && python3 zeroflip_subghz.py inspect "$path" --wave "$bnum" ) |
          sed -n '/Waveform/,$p' || zf_err "Waveform failed."
        ;;
      c | C)
        outname="$(zf_ask "Output filename (under captures/, e.g. doorbell_clean.sub):" "")" || continue
        [[ -z $outname ]] && continue
        [[ $outname == *.sub ]] || outname="$outname.sub"
        bnum="$(zf_ask "Burst # to export [blank = all clean consensus bursts, e.g. 1]:" "1")" || continue
        reps="$(zf_ask "Repeats [default 1]:" "1")" || continue
        if [[ -n $bnum ]]; then
          ( cd "$d" && python3 zeroflip_subghz.py inspect "$path" \
              --export-clean "$d/captures/$outname" --export-burst "$bnum" --export-repeats "$reps" ) |
            tail -n 3 || zf_err "Export failed."
        else
          ( cd "$d" && python3 zeroflip_subghz.py inspect "$path" \
              --export-clean "$d/captures/$outname" --export-repeats "$reps" ) |
            tail -n 3 || zf_err "Export failed."
        fi
        ;;
      p | P)
        outname="$(zf_ask "Princeton .sub filename (under captures/, e.g. doorbell_key.sub):" "")" || continue
        [[ -z $outname ]] && continue
        [[ $outname == *.sub ]] || outname="$outname.sub"
        ( cd "$d" && python3 zeroflip_subghz.py inspect "$path" \
            --export-princeton "$d/captures/$outname" ) |
          tail -n 3 || zf_err "Princeton export failed."
        ;;
      t | T)
        zf_warn "Ensure the 433 MHz SMA antenna is screwed on and you own the target device."
        bnum="$(zf_ask "Burst # to replay [default 1]:" "1")" || continue
        power="$(zf_ask "Power [low / mid / high / max, default mid]:" "mid")" || continue
        reps="$(zf_ask "Repeats [1-100, default 6]:" "6")" || continue
        zf_confirm "Transmit $path burst #$bnum now?" || continue
        ( cd "$d" && python3 zeroflip_subghz.py tx-raw "$path" --burst "$bnum" --power "$power" --repeats "$reps" --confirm-tx ) ||
          zf_err "TX failed."
        ;;
      r | R)
        newname="$(zf_ask "New filename (under captures/):" "")" || continue
        [[ -z $newname ]] && continue
        [[ $newname == *.sub ]] || newname="$newname.sub"
        if mv -n "$path" "$d/captures/$newname"; then
          path="$d/captures/$newname"
          zf_ok "Renamed to $path"
        else
          zf_err "Could not rename file."
        fi
        ;;
      d | D)
        if zf_confirm "Delete $path?"; then
          rm -f "$path" && zf_ok "Deleted." || zf_err "Could not delete."
          return 0
        fi
        ;;
      "" | b | B | q | Q) return 0 ;;
      *) ;;
    esac
  done
}

subghz_tx_prompt() {
  local d="$ZF_ROOT/subghz" path power reps burst
  echo
  zf_warn "Ensure the 433 MHz SMA antenna is screwed on and you own the target device."
  subghz_pick_file || { zf_pause; return 0; }
  path="$SUBGHZ_PICKED"
  power="$(zf_ask "Power [low / mid / high / max, default mid]:" "mid")" || return 0
  burst="$(zf_ask "Burst # to repeat [blank = full file, e.g. 1]:" "1")" || return 0
  reps="$(zf_ask "Repeats [1-100, default 6]:" "6")" || return 0
  echo
  zf_confirm "Transmit $path now?" || { zf_info "Cancelled."; zf_pause; return 0; }
  if [[ -n $burst ]]; then
    ( cd "$d" && python3 zeroflip_subghz.py tx-raw "$path" --burst "$burst" --power "$power" --repeats "$reps" --confirm-tx ) ||
      zf_err "TX failed."
  else
    ( cd "$d" && python3 zeroflip_subghz.py tx-raw "$path" --power "$power" --repeats "$reps" --confirm-tx ) ||
      zf_err "TX failed."
  fi
  zf_pause
}

subghz_menu() {
  local d="$ZF_ROOT/subghz" choice
  while true; do
    zf_banner
    zf_title "Sub-GHz - CC1101 / E07-M1101D-SMA (387-464 MHz)"
    if [[ ! -e $SUBGHZ_SPI_DEV ]]; then
      zf_warn "No $SUBGHZ_SPI_DEV yet — use option 1 to enable SPI and reboot."
      echo
    fi
    cat <<'MENU'
   1)  Enable SPI                      (one-time; reboots)
   2)  Status, registers & GDO check
   3)  Live RSSI meter                 (Ctrl-C to stop)
   4)  433 MHz band scan               (430-438 MHz @ 100 kHz)
   5)  433 MHz band scan (live)        (Ctrl-C to stop)
   6)  Wide band scan                  (387-464 MHz @ 500 kHz)
   7)  Capture RAW signal (.sub)       (GDO0, AM/FM presets)
   8)  Inspect saved .sub file         (histogram, decoders, waveform)
   9)  Replay saved .sub (bounded TX)  (antenna required)
  10)  Frequency Analyzer              (spur-suppressed discovery)
  11)  Watch & auto-save captures      (auto-squelch, Ctrl-C to stop)
  12)  Compose custom signal           (preview, save .sub, or send)
  13)  Scan ALL CC1101 bands           (300-348, 387-464, 779-928 MHz)
  14)  Run module unit tests
   b)  Back

MENU
    read -rp "  subghz> " choice || return 0
    case "$choice" in
      1) subghz_enable_spi ;;
      2) echo; subghz_status; zf_pause ;;
      3) subghz_rssi_prompt ;;
      4) echo; ( cd "$d" && python3 zeroflip_subghz.py scan --start 430 --stop 438 --step 100 --sweeps 5 ) ||
           zf_err "Scan failed."; zf_pause ;;
      5) echo; zf_run_until_interrupt python3 "$d/zeroflip_subghz.py" scan --start 430 --stop 438 --step 100 --sweeps 2 --watch; zf_pause ;;
      6) echo; ( cd "$d" && python3 zeroflip_subghz.py scan --wide --sweeps 2 ) ||
           zf_err "Wide scan failed."; zf_pause ;;
      7) subghz_rx_prompt ;;
      8) subghz_inspect_prompt ;;
      9) subghz_tx_prompt ;;
      10) subghz_analyzer_prompt ;;
      11) subghz_watch_prompt ;;
      12) subghz_compose_prompt ;;
      13) subghz_scan_all_prompt ;;
      14) echo; ( cd "$d" && python3 -m unittest discover -s tests ) ||
           zf_err "Tests failed."; zf_pause ;;
      b | B | q | Q) return 0 ;;
      *) ;;
    esac
  done
}

zf_register 42 "Sub-GHz" "CC1101 scan, Flipper .sub capture & replay (433 MHz)" subghz_menu
