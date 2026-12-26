# ZeroFlip BadUSB bridge: expose a second USB serial for report data, so the
# REPL on the first one stays free for diagnostics.
#
# boot.py only runs at power-on, so the board needs one reset after this is
# first copied across before the data serial appears.
import usb_cdc

usb_cdc.enable(console=True, data=True)
