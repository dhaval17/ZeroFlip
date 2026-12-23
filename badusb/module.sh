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

# True if ZeroFlip has already added its gadget overlay to the boot config.
badusb_overlay_added() { grep -qsF "$ZF_OVERLAY_MARKER" "$(badusb_bootcfg)"; }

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
}

# Print the payload files, one per line.
badusb_payloads() { ls "$ZF_ROOT"/badusb/payloads/*.txt 2>/dev/null | sort; }

# Pick a payload and run it. Arg: "dry" or "live".
badusb_pick() {
  local mode="$1" d="$ZF_ROOT/badusb" files sel idx f i
  mapfile -t files < <(badusb_payloads)
  if ((${#files[@]} == 0)); then
    zf_warn "No payloads found in $d/payloads/"
    zf_pause
    return
  fi

  echo
  zf_info "Payloads:"
  for i in "${!files[@]}"; do
    printf "   %s%2d%s) %s\n" "$ZF_C_CYAN" $((i + 1)) "$ZF_C_RESET" "$(basename "${files[$i]}")"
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
    ( cd "$d" && python3 zeroflip_badusb.py --dry-run "$f" )
    zf_pause
  else
    if [[ ! -e /dev/hidg0 ]]; then
      zf_err "/dev/hidg0 is not present. Enable gadget mode and set up the gadget first."
      zf_pause; return
    fi
    zf_warn "This sends LIVE keystrokes from '$(basename "$f")' into whatever"
    zf_warn "machine the Pi's USB data port is connected to."
    if zf_confirm "Only continue on a device you are authorized to test. Continue?"; then
      echo
      ( cd "$d" && python3 zeroflip_badusb.py "$f" ) || zf_err "Player exited with an error."
    else
      zf_info "Cancelled."
    fi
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
   4)  Gadget status
   5)  Dry-run a payload                       (safe - just prints keystrokes)
   6)  Play a payload to the target            (LIVE keystrokes)
   7)  Run module self-tests
   b)  Back

MENU
    read -rp "  badusb> " choice || return 0
    case "$choice" in
      1) badusb_enable_gadget_mode ;;
      2) echo; bash "$d/setup_gadget.sh" || zf_err "Setup failed."; zf_pause ;;
      3) echo; bash "$d/teardown_gadget.sh" || zf_err "Teardown failed."; zf_pause ;;
      4) echo; badusb_status; zf_pause ;;
      5) badusb_pick dry ;;
      6) badusb_pick live ;;
      7) echo; ( cd "$d" && python3 -m unittest discover -s tests ) || zf_err "Tests failed."; zf_pause ;;
      b | B | q | Q) return 0 ;;
      *) ;;
    esac
  done
}

zf_register 30 "BadUSB" "USB HID keyboard injection (DuckyScript)" badusb_menu
