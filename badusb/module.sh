# BadUSB module for ZeroFlip.
#
# Sourced by zeroflip.sh, so ZF_ROOT and the lib/ui.sh helpers are available,
# and (because the launcher elevates) we run as root.
# Defines the BadUSB submenu and registers it with the main menu.

# Echo the path to the active Pi boot config.
badusb_bootcfg() {
  if [[ -f /boot/firmware/config.txt ]]; then
    echo /boot/firmware/config.txt
  else
    echo /boot/config.txt
  fi
}

# Marker line ZeroFlip writes into the boot config so it can find its own overlay.
ZF_OVERLAY_MARKER="# ZeroFlip BadUSB gadget (USB device mode)"

# True if the boot config actually puts the USB port in peripheral mode.
#
# This reads the overlay line rather than ZeroFlip's marker comment, because
# the two part company the moment the port is switched to host mode to drive
# the Bluetooth bridge board: the comment stays behind while dr_mode changes,
# and a status built on the comment would cheerfully report that gadget mode
# was on while the port was busy hosting. An overlay under a section filter
# that does not match this board (the stock [cm5] block, say) is not active
# and must not count, but those carry a different dr_mode, so matching on
# "peripheral" keeps them out.
badusb_overlay_added() {
  grep -qsE '^[[:space:]]*dtoverlay=dwc2([[:space:],].*)?dr_mode=peripheral' \
    "$(badusb_bootcfg)"
}

# True if a USB device controller exists (i.e. the port is in gadget mode now).
badusb_udc_present() { [[ -n "$(ls /sys/class/udc 2>/dev/null)" ]]; }

# One-time setup: add a dwc2 peripheral overlay so the USB port acts as a gadget.
# We append it under an [all] section at the end of the config, because a
# dtoverlay line only applies if it is under a section filter that matches this
# board (e.g. a line under [cm5] is ignored on a Pi Zero 2 W).
badusb_enable_gadget_mode() {
  local cfg
  cfg="$(badusb_bootcfg)"
  echo

  if [[ ! -f $cfg ]]; then
    zf_err "Boot config not found (looked for /boot/firmware/config.txt and /boot/config.txt)."
    zf_pause; return
  fi

  if badusb_udc_present; then
    zf_ok "USB gadget mode is already active (a device controller is present)."
    zf_pause; return
  fi

  if badusb_overlay_added; then
    zf_ok "The ZeroFlip gadget overlay is already in $cfg."
    zf_warn "It just needs a reboot to take effect (no controller is up yet)."
    zf_confirm "Reboot now?" && { zf_info "Rebooting..."; reboot; }
    zf_pause; return
  fi

  zf_info "USB gadget mode is off. ZeroFlip will add a dwc2 overlay in peripheral"
  zf_info "mode under an [all] section of $cfg, so the USB port acts as a keyboard."
  zf_warn "While this is set, that port cannot act as a USB host. Revert by deleting"
  zf_warn "the added lines (a timestamped backup is saved next to the config)."
  echo
  zf_confirm "Add the overlay to $cfg?" || { zf_info "No changes made."; zf_pause; return; }

  cp -a "$cfg" "$cfg.zeroflip.bak-$(date +%Y%m%d-%H%M%S)"
  # BadBLE's host-mode line would otherwise stay behind and compete with this.
  sed -i -E '/^[[:space:]]*dtoverlay=dwc2([[:space:],].*)?dr_mode=host/d' "$cfg"
  printf '\n[all]\n%s\ndtoverlay=dwc2,dr_mode=peripheral\n' "$ZF_OVERLAY_MARKER" >> "$cfg"
  zf_ok "Added to $cfg:"
  printf '      [all]\n      %s\n      dtoverlay=dwc2,dr_mode=peripheral\n' "$ZF_OVERLAY_MARKER"

  echo
  zf_warn "A reboot is required for this to take effect."
  zf_info "After rebooting, connect the Pi's USB DATA port to the target, open"
  zf_info "ZeroFlip again, and use 'Set up USB keyboard gadget'."
  if zf_confirm "Reboot now?"; then
    zf_info "Rebooting..."
    reboot
  else
    zf_info "Reboot later from a shell with: sudo reboot"
  fi
  zf_pause
}

# --- autostart at boot (systemd) -------------------------------------------
ZF_SERVICE_NAME="zeroflip-badusb-gadget.service"
ZF_SERVICE_PATH="/etc/systemd/system/$ZF_SERVICE_NAME"

badusb_service_installed() { [[ -f $ZF_SERVICE_PATH ]]; }
badusb_service_enabled()   { systemctl is-enabled --quiet "$ZF_SERVICE_NAME" 2>/dev/null; }

# Install or remove the systemd unit that recreates the gadget at every boot.
badusb_autostart() {
  local tmpl="$ZF_ROOT/badusb/zeroflip-badusb-gadget.service.in"
  echo

  if badusb_service_installed; then
    if badusb_service_enabled; then
      zf_ok "Autostart is ON (unit at $ZF_SERVICE_PATH, enabled at boot)."
    else
      zf_warn "The unit is installed at $ZF_SERVICE_PATH but not enabled at boot."
    fi
    if zf_confirm "Turn autostart off and remove the unit?"; then
      systemctl disable --quiet "$ZF_SERVICE_NAME" 2>/dev/null || true
      rm -f "$ZF_SERVICE_PATH"
      systemctl daemon-reload
      zf_ok "Autostart removed. The current gadget stays up until the next reboot."
    else
      zf_info "No changes made."
    fi
    zf_pause; return
  fi

  if [[ ! -f $tmpl ]]; then
    zf_err "Unit template not found: $tmpl"
    zf_pause; return
  fi

  zf_info "This installs a systemd unit so the USB keyboard gadget is created at"
  zf_info "every boot, instead of running 'Set up USB keyboard gadget' by hand."
  zf_info "It only creates the device; it never types anything on its own."
  zf_info "Unit: $ZF_SERVICE_PATH"
  echo
  zf_confirm "Install and enable it now?" || { zf_info "No changes made."; zf_pause; return; }

  sed "s|@ZF_ROOT@|$ZF_ROOT|g" "$tmpl" > "$ZF_SERVICE_PATH"
  systemctl daemon-reload
  if systemctl enable --now --quiet "$ZF_SERVICE_NAME"; then
    zf_ok "Autostart is ON; the gadget will be created at boot."
  else
    zf_err "Could not enable the unit. Check: systemctl status $ZF_SERVICE_NAME"
  fi
  if [[ -e /dev/hidg0 ]]; then
    zf_ok "/dev/hidg0 is present now."
  else
    zf_warn "/dev/hidg0 not present yet. Check: systemctl status $ZF_SERVICE_NAME"
  fi
  zf_pause
}

badusb_status() {
  local gad=/sys/kernel/config/usb_gadget/zeroflip cfg udc
  cfg="$(badusb_bootcfg)"

  if badusb_udc_present; then
    zf_ok   "USB mode    : device controller present ($(ls /sys/class/udc 2>/dev/null | tr '\n' ' '))"
  else
    zf_warn "USB mode    : no device controller - use 'Enable USB gadget mode', then reboot"
  fi

  if badusb_overlay_added; then
    zf_ok   "Boot config : ZeroFlip gadget overlay present ($cfg)"
  else
    zf_warn "Boot config : gadget overlay not added yet ($cfg)"
  fi

  if [[ -e /dev/hidg0 ]]; then
    zf_ok   "HID device  : /dev/hidg0 present"
  else
    zf_warn "HID device  : not present (use 'Set up USB keyboard gadget')"
  fi

  udc="$(cat "$gad/UDC" 2>/dev/null | tr -d '[:space:]')"
  if [[ -n $udc ]]; then
    zf_ok   "Gadget      : bound to UDC $udc"
  elif [[ -d $gad ]]; then
    zf_warn "Gadget      : created but not bound to a controller"
  else
    zf_warn "Gadget      : not created"
  fi

  if badusb_service_installed && badusb_service_enabled; then
    zf_ok   "Autostart   : on (gadget is recreated at boot)"
  elif badusb_service_installed; then
    zf_warn "Autostart   : unit installed but not enabled at boot"
  else
    zf_warn "Autostart   : off (set up the gadget again after each reboot)"
  fi

  local t id
  t="$(badusb_get_target)"
  zf_info "Target OS   : $t ($(badusb_target_desc "$t"))"
  id="$(badusb_get_identity)"
  zf_info "USB identity: $id ($(badusb_identity_field "$id" VENDOR_ID):$(badusb_identity_field "$id" PRODUCT_ID))"
  if [[ -d $gad ]]; then
    zf_info "  advertising: $(cat "$gad/strings/0x409/product" 2>/dev/null) \
serial $(cat "$gad/strings/0x409/serialnumber" 2>/dev/null)"
  fi
}

# --- target OS -------------------------------------------------------------
# The chosen target is remembered here, outside the repo, so it survives
# updates and re-clones.
ZF_TARGET_DIR=/var/lib/zeroflip
ZF_TARGET_FILE="$ZF_TARGET_DIR/badusb-target"
ZF_TARGET_DEFAULT=linux

# Names of the available target profiles, one per line.
badusb_targets() {
  local f
  for f in "$ZF_ROOT"/badusb/targets/*.py; do
    [[ -e $f ]] || continue
    f="$(basename "$f" .py)"
    [[ $f == __init__ ]] || printf '%s\n' "$f"
  done
}

# True if $1 names an available target profile.
#
# Deliberately pipe-free: `badusb_targets | grep -q` would be wrong here,
# because grep exits on the first match and the writer then dies with EPIPE,
# which `set -o pipefail` reports as a failed pipeline even though the name
# matched.
badusb_is_target() {
  local names
  names="$(badusb_targets)"
  [[ $'\n'"$names"$'\n' == *$'\n'"$1"$'\n'* ]]
}

# The currently selected target, falling back to the default if unset/unknown.
badusb_get_target() {
  local t=""
  if [[ -f $ZF_TARGET_FILE ]]; then
    t="$(tr -d '[:space:]' < "$ZF_TARGET_FILE" 2>/dev/null || true)"
  fi
  if [[ -z $t ]] || ! badusb_is_target "$t"; then
    t="$ZF_TARGET_DEFAULT"
  fi
  printf '%s\n' "$t"
}

# One-line description of a target, read from its profile.
badusb_target_desc() {
  # No `| head -n1`: see badusb_is_target for why early-exit pipelines are
  # avoided here. Each profile defines DESCRIPTION once.
  sed -n 's/^DESCRIPTION[[:space:]]*=[[:space:]]*"\(.*\)"[[:space:]]*$/\1/p' \
    "$ZF_ROOT/badusb/targets/$1.py" 2>/dev/null
}

badusb_choose_target() {
  local names cur sel i
  mapfile -t names < <(badusb_targets)
  cur="$(badusb_get_target)"
  echo
  zf_info "The target OS decides what the portable payload commands expand to:"
  zf_info "MOD (Ctrl vs Command), TERMINAL and LAUNCHER."
  echo
  for i in "${!names[@]}"; do
    if [[ ${names[$i]} == "$cur" ]]; then
      printf "   %s%2d%s) %s%-8s%s  %s  %s(current)%s\n" \
        "$ZF_C_CYAN" $((i + 1)) "$ZF_C_RESET" "$ZF_C_BOLD" "${names[$i]}" \
        "$ZF_C_RESET" "$(badusb_target_desc "${names[$i]}")" \
        "$ZF_C_GREEN" "$ZF_C_RESET"
    else
      printf "   %s%2d%s) %-8s  %s\n" \
        "$ZF_C_CYAN" $((i + 1)) "$ZF_C_RESET" "${names[$i]}" \
        "$(badusb_target_desc "${names[$i]}")"
    fi
  done
  echo
  read -rp "  Pick a target (number, b=back): " sel || return
  [[ $sel == b || $sel == B ]] && return
  [[ $sel =~ ^[0-9]+$ ]] || { zf_err "Not a number."; zf_pause; return; }
  i=$((sel - 1))
  ((i >= 0 && i < ${#names[@]})) || { zf_err "Out of range."; zf_pause; return; }

  mkdir -p "$ZF_TARGET_DIR"
  printf '%s\n' "${names[$i]}" > "$ZF_TARGET_FILE"
  zf_ok "Target set to ${names[$i]} ($(badusb_target_desc "${names[$i]}"))."
  zf_pause
}

# Print the payload files for a target, one per line: the portable ones in
# any/, that target's own, and any left loose in payloads/ (so payloads you
# drop in yourself, or ones from before the per-target split, still show up).
badusb_payloads() {
  local t="$1"
  ls "$ZF_ROOT"/badusb/payloads/*.txt \
     "$ZF_ROOT"/badusb/payloads/any/*.txt \
     "$ZF_ROOT/badusb/payloads/$t"/*.txt 2>/dev/null | sort
}

# --- USB identity ----------------------------------------------------------
# Which keyboard the host thinks it has. Remembered next to the target.
ZF_IDENTITY_FILE="$ZF_TARGET_DIR/badusb-identity"
ZF_IDENTITY_DEFAULT=zeroflip

badusb_identities() {
  local f
  for f in "$ZF_ROOT"/badusb/identities/*.conf; do
    [[ -e $f ]] || continue
    printf '%s\n' "$(basename "$f" .conf)"
  done
}

badusb_get_identity() {
  local id=""
  if [[ -f $ZF_IDENTITY_FILE ]]; then
    id="$(tr -d '[:space:]' < "$ZF_IDENTITY_FILE" 2>/dev/null || true)"
  fi
  if [[ -z $id ]] || ! [[ -r "$ZF_ROOT/badusb/identities/$id.conf" ]]; then
    id="$ZF_IDENTITY_DEFAULT"
  fi
  printf '%s\n' "$id"
}

badusb_identity_field() {  # identity, key
  sed -n "s/^$2=\(.*\)$/\1/p" "$ZF_ROOT/badusb/identities/$1.conf" 2>/dev/null
}

badusb_choose_identity() {
  local names cur sel i vid pid
  mapfile -t names < <(badusb_identities)
  cur="$(badusb_get_identity)"
  echo
  zf_info "The USB identity is what the host thinks it has plugged in. A host"
  zf_info "that does not recognise the ids may not work out what the device is."
  echo
  for i in "${!names[@]}"; do
    vid="$(badusb_identity_field "${names[$i]}" VENDOR_ID)"
    pid="$(badusb_identity_field "${names[$i]}" PRODUCT_ID)"
    if [[ ${names[$i]} == "$cur" ]]; then
      printf "   %s%2d%s) %s%-14s%s %s:%s  %s %s(current)%s\n" \
        "$ZF_C_CYAN" $((i + 1)) "$ZF_C_RESET" "$ZF_C_BOLD" "${names[$i]}" \
        "$ZF_C_RESET" "${vid#0x}" "${pid#0x}" \
        "$(badusb_identity_field "${names[$i]}" DESCRIPTION)" \
        "$ZF_C_GREEN" "$ZF_C_RESET"
    else
      printf "   %s%2d%s) %-14s %s:%s  %s\n" \
        "$ZF_C_CYAN" $((i + 1)) "$ZF_C_RESET" "${names[$i]}" \
        "${vid#0x}" "${pid#0x}" \
        "$(badusb_identity_field "${names[$i]}" DESCRIPTION)"
    fi
  done
  echo
  zf_info "Copy identities/template.conf to add one of your own."
  echo
  read -rp "  Pick an identity (number, b=back): " sel || return
  [[ $sel == b || $sel == B ]] && return
  [[ $sel =~ ^[0-9]+$ ]] || { zf_err "Not a number."; zf_pause; return; }
  i=$((sel - 1))
  ((i >= 0 && i < ${#names[@]})) || { zf_err "Out of range."; zf_pause; return; }

  mkdir -p "$ZF_TARGET_DIR"
  printf '%s\n' "${names[$i]}" > "$ZF_IDENTITY_FILE"
  zf_ok "USB identity set to ${names[$i]}."
  zf_warn "The gadget advertises its identity when it is created, so this takes"
  zf_warn "effect after 'Remove USB keyboard gadget' then 'Set up USB keyboard"
  zf_warn "gadget' - or after a reboot if autostart is on."
  zf_pause
}

# Live typing: this terminal becomes the target's keyboard.
badusb_livetype() {
  local d="$ZF_ROOT/badusb"
  echo
  if [[ ! -e /dev/hidg0 ]]; then
    zf_err "/dev/hidg0 is not present. Enable gadget mode and set up the gadget first."
    zf_pause; return
  fi
  zf_warn "Everything you type will go to the machine on the other end of the"
  zf_warn "USB cable, including Ctrl-C. Ctrl-] brings you back here."
  echo
  ( cd "$d" && python3 livetype.py --target "$(badusb_get_target)" ) \
    || zf_err "Live typing exited with an error."
  zf_pause
}

# Presets: a saved target + payload, fired in one keypress.
badusb_presets() {
  local d="$ZF_ROOT/badusb" names=() targets=() paths=() missing=() choice i
  while IFS=$'\t' read -r _n _t _p _m; do
    names+=("$_n"); targets+=("$_t"); paths+=("$_p"); missing+=("$_m")
  done < <(cd "$d" && python3 presets.py --list-tsv 2>/dev/null)

  echo
  if ((${#names[@]} == 0)); then
    zf_info "No presets yet. A preset remembers a target and a payload so you"
    zf_info "can fire the same thing again without picking them each time."
  else
    zf_info "Presets (pick a number to fire it):"
    for i in "${!names[@]}"; do
      if [[ ${missing[$i]} == 1 ]]; then
        printf "   %s%2d%s) %s%-22s%s %-8s %s %s(payload missing)%s\n" \
          "$ZF_C_CYAN" $((i + 1)) "$ZF_C_RESET" "$ZF_C_BOLD" "${names[$i]}" \
          "$ZF_C_RESET" "${targets[$i]}" "${paths[$i]}" "$ZF_C_RED" "$ZF_C_RESET"
      else
        printf "   %s%2d%s) %s%-22s%s %-8s %s%s%s\n" \
          "$ZF_C_CYAN" $((i + 1)) "$ZF_C_RESET" "$ZF_C_BOLD" "${names[$i]}" \
          "$ZF_C_RESET" "${targets[$i]}" "$ZF_C_DIM" "${paths[$i]}" "$ZF_C_RESET"
      fi
    done
  fi
  echo
  zf_info "n) new preset    d) delete one    b) back"
  echo

  read -rp "  presets> " choice || return 0
  case "$choice" in
    b | B | "") return 0 ;;
    n | N)
      echo
      ( cd "$d" && python3 presets.py --add --default-target "$(badusb_get_target)" ) || true
      zf_pause; return ;;
    d | D)
      echo
      read -rp "  Name of the preset to delete (b=back): " name || return 0
      [[ -z $name || $name == b || $name == B ]] && return
      ( cd "$d" && python3 presets.py --delete "$name" ) || true
      zf_pause; return ;;
    *[!0-9]*) return ;;
  esac

  i=$((choice - 1))
  ((i >= 0 && i < ${#names[@]})) || { zf_err "Out of range."; zf_pause; return; }
  if [[ ${missing[$i]} == 1 ]]; then
    zf_err "That preset's payload no longer exists."
    zf_pause; return
  fi
  if [[ ! -e /dev/hidg0 ]]; then
    zf_err "/dev/hidg0 is not present. Enable gadget mode and set up the gadget first."
    zf_pause; return
  fi

  echo
  zf_info "Firing preset '${names[$i]}' (${targets[$i]}: ${paths[$i]})."
  echo
  ( cd "$d" && python3 zeroflip_badusb.py --preset "${names[$i]}" ) \
    || zf_err "Player exited with an error."
  zf_pause
}

# Pick a payload and run it. Arg: "dry" or "live".
badusb_pick() {
  local mode="$1" d="$ZF_ROOT/badusb" files sel idx f i t label
  t="$(badusb_get_target)"
  mapfile -t files < <(badusb_payloads "$t")
  if ((${#files[@]} == 0)); then
    zf_warn "No payloads found in $d/payloads/{any,$t}/"
    zf_pause
    return
  fi

  # Label each payload with the name/description from its header, falling back
  # to the file name when a payload has no header.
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
      if [[ -n ${descs[$i]} ]]; then
        printf "       %s%s%s\n" "$ZF_C_DIM" "${descs[$i]}" "$ZF_C_RESET"
      fi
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
  else
    if [[ ! -e /dev/hidg0 ]]; then
      zf_err "/dev/hidg0 is not present. Enable gadget mode and set up the gadget first."
      zf_pause; return
    fi
    # Sends straight away: choosing "Play a payload" and then picking one is
    # deliberate enough. The player still waits a second before the first
    # keystroke, so Ctrl-C aborts.
    zf_info "Sending '$(basename "$f")' live, built for a '$t' target."
    echo
    ( cd "$d" && python3 zeroflip_badusb.py --target "$t" "$f" ) \
      || zf_err "Player exited with an error."
    zf_pause
  fi
}

badusb_menu() {
  local d="$ZF_ROOT/badusb" choice
  while true; do
    zf_banner
    zf_title "BadUSB - USB HID keyboard injection"
    if ! badusb_udc_present; then
      zf_warn "USB gadget mode is not active yet - start with option 1."
      echo
    fi
    cat <<'MENU'
   1)  Enable USB gadget mode in boot config   (one-time; reboots)
   2)  Set up USB keyboard gadget              (creates /dev/hidg0)
   3)  Remove USB keyboard gadget
   4)  Autostart gadget at boot                (install/remove systemd unit)
   5)  Gadget status
MENU
    printf "   %s6)%s  Target OS                                %s[%s]%s\n" \
      "$ZF_C_RESET" "$ZF_C_RESET" "$ZF_C_BOLD" "$(badusb_get_target)" "$ZF_C_RESET"
    printf "   %s7)%s  USB identity                             %s[%s]%s\n" \
      "$ZF_C_RESET" "$ZF_C_RESET" "$ZF_C_BOLD" "$(badusb_get_identity)" "$ZF_C_RESET"
    cat <<'MENU'
   8)  Presets                                 (fire a saved target + payload)
   9)  Create a payload                        (guided; writes a new payload)
  10)  Dry-run a payload                       (safe - just prints keystrokes)
  11)  Play a payload to the target            (LIVE keystrokes)
  12)  Live type to the target                 (your keys go straight there)
  13)  View send log                           (what was played, and when)
  14)  Run module self-tests
   b)  Back

MENU
    read -rp "  badusb> " choice || return 0
    case "$choice" in
      1) badusb_enable_gadget_mode ;;
      2) echo; bash "$d/setup_gadget.sh" || zf_err "Setup failed."; zf_pause ;;
      3) echo; bash "$d/teardown_gadget.sh" || zf_err "Teardown failed."; zf_pause ;;
      4) badusb_autostart ;;
      5) echo; badusb_status; zf_pause ;;
      6) badusb_choose_target ;;
      7) badusb_choose_identity ;;
      8) badusb_presets ;;
      9) echo
         ( cd "$d" && python3 builder.py --wizard \
             --default-target "$(badusb_get_target)" ) || true
         zf_pause ;;
      10) badusb_pick dry ;;
      11) badusb_pick live ;;
      12) badusb_livetype ;;
      13) echo; ( cd "$d" && python3 zeroflip_badusb.py --show-log 20 ); zf_pause ;;
      14) echo; ( cd "$d" && python3 -m unittest discover -s tests ) || zf_err "Tests failed."; zf_pause ;;
      b | B | q | Q) return 0 ;;
      *) ;;
    esac
  done
}

# The number is a sort key, not the label: the launcher lists modules in
# ascending order and numbers them 1, 2, 3... Gaps of 10 leave room to insert
# a module between two others later.
zf_register 10 "BadUSB" "USB HID keyboard injection (DuckyScript)" badusb_menu
