#!/usr/bin/env bash
#
# ZeroFlip launcher.
#
# Connect to the Pi over SSH, cd into this repo, and run:
#
#     ./zeroflip.sh
#
# It re-runs itself under sudo if needed, shows the ZeroFlip interface, and lets
# you pick a module from the menu. Modules register themselves from */module.sh,
# so new features appear in the menu automatically.
set -euo pipefail

ZF_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export ZF_ROOT

# Everything here expects root (gadget setup, /dev/hidg0, etc.). Re-exec under
# sudo so the user can just run ./zeroflip.sh. (ZF_SKIP_ELEVATE is a dev escape
# hatch for testing the menu without root.)
if [[ $EUID -ne 0 && -z "${ZF_SKIP_ELEVATE:-}" ]]; then
  echo "ZeroFlip needs root privileges; re-running under sudo..."
  exec sudo -E bash "$ZF_ROOT/zeroflip.sh" "$@"
fi

# shellcheck source=lib/ui.sh
source "$ZF_ROOT/lib/ui.sh"

trap 'printf "\n"; exit 130' INT

# --- module registry --------------------------------------------------------
ZF_MOD_ORDER=(); ZF_MOD_TITLE=(); ZF_MOD_DESC=(); ZF_MOD_FUNC=()

# zf_register <order> <title> <description> <menu-function>
zf_register() {
  ZF_MOD_ORDER+=("$1"); ZF_MOD_TITLE+=("$2"); ZF_MOD_DESC+=("$3"); ZF_MOD_FUNC+=("$4")
}

load_modules() {
  local m
  for m in "$ZF_ROOT"/*/module.sh; do
    [[ -e $m ]] || continue
    # shellcheck disable=SC1090
    source "$m"
  done
}

# Module indices sorted by their declared order.
zf_sorted_indices() {
  local i
  for i in "${!ZF_MOD_ORDER[@]}"; do
    printf '%s %s\n' "${ZF_MOD_ORDER[$i]}" "$i"
  done | sort -n -s -k1,1 | awk '{print $2}'
}

main_menu() {
  local idxs choice i n sel target
  while true; do
    zf_banner
    mapfile -t idxs < <(zf_sorted_indices)
    if ((${#idxs[@]} == 0)); then
      zf_warn "No modules found (expected */module.sh under $ZF_ROOT)."
    else
      printf '  %sModules%s\n\n' "$ZF_C_BOLD" "$ZF_C_RESET"
      n=1
      for i in "${idxs[@]}"; do
        printf "   %s%2d%s)  %s%-10s%s  %s%s%s\n" \
          "$ZF_C_CYAN" "$n" "$ZF_C_RESET" \
          "$ZF_C_BOLD" "${ZF_MOD_TITLE[$i]}" "$ZF_C_RESET" \
          "$ZF_C_DIM" "${ZF_MOD_DESC[$i]}" "$ZF_C_RESET"
        n=$((n + 1))
      done
    fi
    printf "\n   %sq%s)  Quit\n\n" "$ZF_C_DIM" "$ZF_C_RESET"

    read -rp "  zeroflip> " choice || break
    case "$choice" in
      q | Q) break ;;
      '' | *[!0-9]*) ;;                       # ignore blank / non-numeric
      *)
        sel=$((10#$choice))
        if ((sel >= 1 && sel <= ${#idxs[@]})); then
          target="${idxs[$((sel - 1))]}"
          # A module that fails drops you back here; it never ends the app.
          # Unguarded, set -e exits the whole program the moment a module hits
          # a non-zero it did not expect - and prints nothing, so it reads as a
          # crash. Calling it in an || list also suspends errexit for the whole
          # module, which is the right trade for an interactive menu: a tool
          # you are holding should say what went wrong, not vanish.
          "${ZF_MOD_FUNC[$target]}" ||
            zf_warn "${ZF_MOD_TITLE[$target]} stopped with an error - back to the menu."
        fi
        ;;
    esac
  done
  zf_clear
  echo "ZeroFlip closed."
}

load_modules
main_menu
