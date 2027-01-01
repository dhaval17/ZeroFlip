#!/usr/bin/env python3
"""Generate the ZeroFlip GPIO pinout SVG.

Two columns of 20, odd pins on the left and even on the right, matching the
physical J8 header. The pins ZeroFlip actually uses are highlighted and
annotated; everything else is there for orientation.
"""

# (pin, label, kind)  kind: 3v3 | 5v | gnd | gpio
PINS = [
    (1, "3V3", "3v3"),              (2, "5V", "5v"),
    (3, "GPIO2  SDA1", "gpio"),     (4, "5V", "5v"),
    (5, "GPIO3  SCL1", "gpio"),     (6, "GND", "gnd"),
    (7, "GPIO4  GPCLK0", "gpio"),   (8, "GPIO14  TXD", "gpio"),
    (9, "GND", "gnd"),              (10, "GPIO15  RXD", "gpio"),
    (11, "GPIO17", "gpio"),         (12, "GPIO18  PWM0", "gpio"),
    (13, "GPIO27", "gpio"),         (14, "GND", "gnd"),
    (15, "GPIO22", "gpio"),         (16, "GPIO23", "gpio"),
    (17, "3V3", "3v3"),             (18, "GPIO24", "gpio"),
    (19, "GPIO10  MOSI", "gpio"),   (20, "GND", "gnd"),
    (21, "GPIO9  MISO", "gpio"),    (22, "GPIO25", "gpio"),
    (23, "GPIO11  SCLK", "gpio"),   (24, "GPIO8  CE0", "gpio"),
    (25, "GND", "gnd"),             (26, "GPIO7  CE1", "gpio"),
    (27, "GPIO0  ID_SD", "gpio"),   (28, "GPIO1  ID_SC", "gpio"),
    (29, "GPIO5", "gpio"),          (30, "GND", "gnd"),
    (31, "GPIO6", "gpio"),          (32, "GPIO12  PWM0", "gpio"),
    (33, "GPIO13  PWM1", "gpio"),   (34, "GND", "gnd"),
    (35, "GPIO19  MISO1", "gpio"),  (36, "GPIO16", "gpio"),
    (37, "GPIO26", "gpio"),         (38, "GPIO20  MOSI1", "gpio"),
    (39, "GND", "gnd"),             (40, "GPIO21  SCLK1", "gpio"),
]

# pin -> what ZeroFlip uses it for
USED = {
    1:  "IR receiver / NFC VCC",
    2:  "IR LED supply",
    3:  "NFC SDA (I2C 0x28)",
    4:  "RFID reader 5V",
    5:  "NFC SCL (I2C 0x28)",
    6:  "common ground",
    8:  "taken by the serial port",
    9:  "RFID reader ground",
    10: "RFID reader TX",
    11: "IR receive",
    12: "IR transmit (hardware carrier)",
    15: "CC1101 GDO2 (opt)",
    16: "CC1101 GDO0",
    17: "nRF24 / CC1101 VCC (3.3V)",
    19: "nRF24 / CC1101 MOSI (SPI0)",
    20: "nRF24 ground",
    21: "nRF24 / CC1101 MISO (SPI0)",
    22: "nRF24 CE",
    23: "nRF24 / CC1101 SCK (SPI0)",
    24: "nRF24 CSN (SPI0 CE0)",
    25: "CC1101 ground",
    26: "CC1101 CSN (SPI0 CE1)",
}

FILL = {"3v3": "#cf222e", "5v": "#bf8700", "gnd": "#1f2328", "gpio": "#6e7781"}

ROW_H = 24
TOP = 104
W = 880
H = TOP + 20 * ROW_H + 86

CX = 420          # centre of the connector
NUM_DX = 46       # pin-number box offset from centre
LBL_DX = 76       # label offset from centre

out = []
a = out.append

a(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
  f'role="img" aria-label="Raspberry Pi 40-pin header pinout with the pins ZeroFlip uses highlighted">')
a('  <title>Raspberry Pi 40-pin header — pins used by ZeroFlip</title>')
a('  <desc>The J8 header, odd pins on the left and even on the right. ZeroFlip uses '
  'pin 1 (3V3) for the IR receiver and NFC module, pin 2 (5V) for the IR LED, '
  'pin 3 (GPIO2) and pin 5 (GPIO3) for NFC I2C (HW-147C Si512 at 0x28), '
  'pin 6 as common ground, pin 11 (GPIO17) for IR receive and pin 12 (GPIO18) for IR transmit. '
  'The RFID reader takes pin 4 (5V), pin 9 (ground) and pin 10 (GPIO15); its serial port also '
  'claims pin 8 (GPIO14), which stays unconnected. The nRF24L01+ PA+LNA 2.4 GHz radio takes '
  'pin 17 (3V3), pin 19 (GPIO10 MOSI), pin 20 (ground), pin 21 (GPIO9 MISO), pin 22 (GPIO25 CE), '
  'pin 23 (GPIO11 SCLK) and pin 24 (GPIO8 CE0 CSN). The CC1101 Sub-GHz module shares pins 17, '
  '19, 21 and 23 on SPI0 and takes pin 15 (GPIO22 GDO2 optional), pin 16 (GPIO23 GDO0), '
  'pin 25 (ground) and pin 26 (GPIO7 CE1 CSN).</desc>')
a(f'  <rect width="{W}" height="{H}" fill="#ffffff"/>')
a('  <g font-family="ui-sans-serif, system-ui, -apple-system, \'Segoe UI\', Helvetica, Arial, sans-serif" fill="#1f2328">')

a(f'    <text x="30" y="40" font-size="17" font-weight="700">Raspberry Pi 40-pin header (J8)</text>')
a(f'    <text x="30" y="61" font-size="12.5" fill="#57606a">Pin 1 is the square solder pad at one end of the header; '
  f'every other pad is round. Highlighted rows are the pins ZeroFlip uses.</text>')

# connector body
body_top = TOP - 10
body_h = 20 * ROW_H + 4
a(f'    <rect x="{CX-34}" y="{body_top}" width="68" height="{body_h}" rx="5" '
  f'fill="#f6f8fa" stroke="#8c959f" stroke-width="1.5"/>')

for i in range(20):
    y = TOP + i * ROW_H
    cy = y + ROW_H / 2
    left = PINS[i * 2]
    right = PINS[i * 2 + 1]

    for pin, label, kind, side in ((*left, "L"), (*right, "R")):
        used = pin in USED
        sign = -1 if side == "L" else 1
        nx = CX + sign * NUM_DX
        lx = CX + sign * LBL_DX
        anchor = "end" if side == "L" else "start"

        if used:
            # highlight band running from the number out to the annotation
            bx = (30, CX - 34) if side == "L" else (CX + 34, W - 30)
            a(f'    <rect x="{bx[0]}" y="{y+1}" width="{bx[1]-bx[0]}" height="{ROW_H-2}" '
              f'rx="4" fill="#fff8c5"/>')

        # pin pad
        a(f'    <circle cx="{nx}" cy="{cy}" r="8.5" fill="{FILL[kind]}"/>')
        a(f'    <text x="{nx}" y="{cy+3.6}" font-size="10" font-weight="700" '
          f'text-anchor="middle" fill="#ffffff">{pin}</text>')

        # function label
        weight = "700" if used else "400"
        colour = "#1f2328" if used or kind != "gpio" else "#424a53"
        a(f'    <text x="{lx}" y="{cy+4}" font-size="12" font-weight="{weight}" '
          f'text-anchor="{anchor}" fill="{colour}">{label}</text>')

        if used:
            ax = 36 if side == "L" else W - 36
            aanchor = "start" if side == "L" else "end"
            a(f'    <text x="{ax}" y="{cy+4}" font-size="11.5" font-style="italic" '
              f'text-anchor="{aanchor}" fill="#9a6700">{USED[pin]}</text>')

# legend
ly = TOP + 20 * ROW_H + 36
items = [("3V3", "3v3"), ("5V", "5v"), ("GND", "gnd"), ("GPIO", "gpio")]
x = 30
for label, kind in items:
    a(f'    <circle cx="{x+8}" cy="{ly-4}" r="7" fill="{FILL[kind]}"/>')
    a(f'    <text x="{x+22}" y="{ly}" font-size="12">{label}</text>')
    x += 30 + len(label) * 8
a(f'    <rect x="{x+2}" y="{ly-13}" width="18" height="16" rx="3" fill="#fff8c5"/>')
a(f'    <text x="{x+28}" y="{ly}" font-size="12">used by ZeroFlip</text>')

a(f'    <text x="30" y="{ly+30}" font-size="11.5" fill="#57606a">'
  f'GPIO18 is PWM0, so the infrared carrier is generated in hardware; the Pi Zero 2 W has no analogue audio, which leaves PWM free.</text>')

a('  </g>')
a('</svg>')

import pathlib
p = pathlib.Path(__file__).resolve().parent / "images" / "gpio-pinout.svg"
p.write_text("\n".join(out) + "\n", encoding="utf-8")
print("wrote", p, p.stat().st_size, "bytes")
