# ZeroFlip shared UI helpers.
#
# Source this after ZF_ROOT is set. Provides the banner, colors and small
# prompt helpers used by the launcher and by every module menu.

# Colors, but only on a real terminal and unless NO_COLOR is set.
if [[ -t 1 && -z "${NO_COLOR:-}" ]]; then
  ZF_C_RESET=$'\033[0m'
  ZF_C_BOLD=$'\033[1m'
  ZF_C_DIM=$'\033[2m'
  ZF_C_CYAN=$'\033[36m'
  ZF_C_GREEN=$'\033[32m'
  ZF_C_YELLOW=$'\033[33m'
  ZF_C_RED=$'\033[31m'
else
  ZF_C_RESET='' ZF_C_BOLD='' ZF_C_DIM=''
  ZF_C_CYAN='' ZF_C_GREEN='' ZF_C_YELLOW='' ZF_C_RED=''
fi

zf_clear() { clear 2>/dev/null || printf '\033[2J\033[H'; }

zf_banner() {
  zf_clear
  printf '%s' "$ZF_C_CYAN"
  cat <<'ART'
   ______               ______ _ _
  |___  /               |  ____| (_)
     / /  ___ _ __ ___  | |__  | |_ _ __
    / /  / _ \ '__/ _ \ |  __| | | | '_ \
   / /__|  __/ | | (_) || |    | | | |_) |
  /_____|\___|_|  \___/ |_|    |_|_| .__/
                                   | |
                                   |_|
ART
  printf '%s' "$ZF_C_RESET"
  printf '  %sFlipper-style multi-tool on a Raspberry Pi Zero 2 W%s\n' "$ZF_C_DIM" "$ZF_C_RESET"
  printf '  %sAuthorized use only - test only what you own or may test.%s\n\n' "$ZF_C_DIM" "$ZF_C_RESET"
}

zf_title() { printf '  %s== %s ==%s\n\n' "$ZF_C_BOLD" "$1" "$ZF_C_RESET"; }
zf_info()  { printf '  %s\n' "$*"; }
zf_warn()  { printf '  %s%s%s\n' "$ZF_C_YELLOW" "$*" "$ZF_C_RESET"; }
zf_err()   { printf '  %s%s%s\n' "$ZF_C_RED" "$*" "$ZF_C_RESET"; }
zf_ok()    { printf '  %s%s%s\n' "$ZF_C_GREEN" "$*" "$ZF_C_RESET"; }

# Wait for Enter. Guarded so EOF/`set -e` can't abort the caller.
zf_pause() { local _x; read -rp "  Press Enter to continue... " _x || true; }

# Ask for a line of text, and echo it.
#
#   zf_ask <prompt> [default]
#
# Returns non-zero when the user wants out, so every free-text prompt can be
# stepped back from the way the numbered pickers can: "b" or "back" always
# leaves, and so does a bare Enter when no default is given. With a default,
# Enter accepts it instead. EOF (Ctrl-D) leaves too, rather than looping.
#
# The prompt goes to stderr, so this still reads correctly inside "$( )".
zf_ask() {
  local _a
  read -rp "  $1 " _a || return 1
  case "$_a" in b | B | back | BACK) return 1 ;; esac
  if [[ -z $_a ]]; then
    [[ -n ${2:-} ]] || return 1
    _a="$2"
  fi
  printf '%s\n' "$_a"
}

# Run a command that the user is expected to end with Ctrl-C, without the
# launcher's own INT trap tearing the whole app down at the same time.
#
# The trap is set to a no-op rather than to '' (ignore): a signal the shell
# *catches* is reset to its default in the child, so the command still sees
# the interrupt, whereas an ignored one would be inherited and the command
# could never be stopped.
zf_run_until_interrupt() {
  trap ':' INT
  "$@" || true
  trap 'printf "\n"; exit 130' INT   # as set by zeroflip.sh
}

# Yes/no prompt. Returns success only on an explicit yes.
zf_confirm() {
  local a
  read -rp "  $1 [y/N] " a || return 1
  [[ $a == y || $a == Y || $a == yes || $a == YES ]]
}
