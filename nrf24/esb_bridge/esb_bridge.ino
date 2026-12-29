/*
 * ZeroFlip nRF52840 Enhanced ShockBurst (ESB) USB-Serial Bridge
 *
 * Turns a ProMicro nRF52840 (nice!nano) into a live nRF24L01+-compatible
 * 2.4 GHz peer over USB CDC serial (/dev/ttyACM0) for testing real two-way
 * ESB packets, auto-ACKs, and TX/RX range against ZeroFlip's nRF24L01+ PA+LNA.
 *
 * Uses raw NRF_RADIO directly (SoftDevice stays idle; no Bluefruit calls).
 *
 * Serial commands (115200 baud, newline terminated):
 *   PING             -> PONG esb-bridge
 *   STATUS           -> current channel, rate, address, ack mode, counters
 *   CH <0-125>       -> set RF channel (offset from 2400 MHz, default 76)
 *   RATE <1m|2m>     -> set radio data rate (default 2m)
 *   ACK <0|1>        -> enable/disable automatic ACK replies (default 1)
 *   ADDR <10 hex>    -> set 5-byte ESB address (default E7E7E7E7E7)
 *   TX <message>     -> transmit one ESB packet (1..32 bytes)
 *   RAW <len>        -> toggle raw/no-DPL payload note (always uses 9-bit PCF)
 *   HELP             -> list commands
 */

#include <Arduino.h>
#include <Adafruit_TinyUSB.h>
#include <stdint.h>
#include <string.h>

static uint8_t  g_channel = 76;          // 2476 MHz
static bool     g_rate_2m = true;        // 2 Mbps (matches ZeroFlip default)
static bool     g_auto_ack = true;       // reply with ESB ACK when NO_ACK=0
static uint8_t  g_addr[5] = {0xE7, 0xE7, 0xE7, 0xE7, 0xE7};
static uint8_t  g_tx_pid = 0;

static uint32_t g_rx_count = 0;
static uint32_t g_rx_crc_err = 0;
static uint32_t g_tx_count = 0;
static uint32_t g_ack_count = 0;

// ESB packet RAM layout for PCNF0: LFLEN=6 (byte 0), S0LEN=0, S1LEN=3 (byte 1).
// nRF52840 sends 6 bits of buf[0], 3 bits of buf[1], then buf[2..2+len-1].
static uint8_t __attribute__((aligned(4))) g_rx_buf[40];
static uint8_t __attribute__((aligned(4))) g_tx_buf[40];
static uint8_t __attribute__((aligned(4))) g_ack_buf[4];

static char g_cmd_buf[128];
static size_t g_cmd_len = 0;

// Reverse bit order inside one byte (used when matching nRF24L01+ address wire format).
static uint8_t bit_reverse(uint8_t b) {
  b = ((b & 0xF0) >> 4) | ((b & 0x0F) << 4);
  b = ((b & 0xCC) >> 2) | ((b & 0x33) << 2);
  b = ((b & 0xAA) >> 1) | ((b & 0x55) << 1);
  return b;
}

static uint32_t addr_conv_base(const uint8_t *addr4) {
  // Exact mapping matching nRF24L01+ on-air order with PCNF1.ENDIAN = Big.
  uint32_t out = 0;
  out |= ((uint32_t)addr4[0]) << 24;
  out |= ((uint32_t)addr4[1]) << 16;
  out |= ((uint32_t)addr4[2]) << 8;
  out |= ((uint32_t)addr4[3]);
  (void)bit_reverse;
  return out;
}

static void radio_start_hfclk() {
  if (!(NRF_CLOCK->HFCLKSTAT & CLOCK_HFCLKSTAT_STATE_Msk)) {
    NRF_CLOCK->EVENTS_HFCLKSTARTED = 0;
    NRF_CLOCK->TASKS_HFCLKSTART = 1;
    uint32_t t0 = millis();
    while (!NRF_CLOCK->EVENTS_HFCLKSTARTED && (millis() - t0) < 50) {}
  }
}

static void radio_disable() {
  NRF_RADIO->SHORTS = 0;
  NRF_RADIO->EVENTS_DISABLED = 0;
  NRF_RADIO->TASKS_DISABLE = 1;
  uint32_t t0 = micros();
  while (!NRF_RADIO->EVENTS_DISABLED && (micros() - t0) < 2000) {}
}

static void radio_configure() {
  radio_start_hfclk();
  radio_disable();

  NRF_RADIO->TXPOWER = (RADIO_TXPOWER_TXPOWER_0dBm << RADIO_TXPOWER_TXPOWER_Pos);
  NRF_RADIO->FREQUENCY = g_channel;
  NRF_RADIO->MODE = g_rate_2m
      ? (RADIO_MODE_MODE_Nrf_2Mbit << RADIO_MODE_MODE_Pos)
      : (RADIO_MODE_MODE_Nrf_1Mbit << RADIO_MODE_MODE_Pos);

  // nRF24L01+ Enhanced ShockBurst framing:
  //   Preamble: 8 bits
  //   Address:  5 bytes (4 base + 1 prefix), MSB-first
  //   PCF:      6-bit LENGTH + 2-bit PID + 1-bit NO_ACK (S1 = 3 bits, always included)
  //   CRC:      16-bit CCITT (0x11021, init 0xFFFF), covers address + PCF + payload
  NRF_RADIO->PCNF0 =
      (6UL << RADIO_PCNF0_LFLEN_Pos) |
      (0UL << RADIO_PCNF0_S0LEN_Pos) |
      (3UL << RADIO_PCNF0_S1LEN_Pos) |
      (RADIO_PCNF0_S1INCL_Include << RADIO_PCNF0_S1INCL_Pos) |
      (RADIO_PCNF0_PLEN_8bit << RADIO_PCNF0_PLEN_Pos);

  NRF_RADIO->PCNF1 =
      (32UL << RADIO_PCNF1_MAXLEN_Pos) |
      (0UL << RADIO_PCNF1_STATLEN_Pos) |
      (4UL << RADIO_PCNF1_BALEN_Pos) |
      (RADIO_PCNF1_ENDIAN_Big << RADIO_PCNF1_ENDIAN_Pos) |
      (RADIO_PCNF1_WHITEEN_Disabled << RADIO_PCNF1_WHITEEN_Pos);

  // On-air address bytes from nRF24L01+ addr[0..4] (MSB first).
  // With ENDIAN=Big in nRF52840: BASE0 transmits MSB->LSB, then PREFIX0.AP0.
  NRF_RADIO->BASE0 = addr_conv_base(&g_addr[0]);
  NRF_RADIO->PREFIX0 = (uint32_t)g_addr[4];
  NRF_RADIO->TXADDRESS = 0;
  NRF_RADIO->RXADDRESSES = 1;

  NRF_RADIO->CRCCNF =
      (RADIO_CRCCNF_LEN_Two << RADIO_CRCCNF_LEN_Pos) |
      (RADIO_CRCCNF_SKIPADDR_Include << RADIO_CRCCNF_SKIPADDR_Pos);
  NRF_RADIO->CRCPOLY = 0x11021;
  NRF_RADIO->CRCINIT = 0xFFFF;

  NRF_RADIO->TIFS = 150;
  NRF_RADIO->MODECNF0 = (RADIO_MODECNF0_RU_Fast << RADIO_MODECNF0_RU_Pos);
}

static void radio_enter_rx() {
  radio_disable();
  memset(g_rx_buf, 0, sizeof(g_rx_buf));
  NRF_RADIO->PACKETPTR = (uint32_t)g_rx_buf;
  NRF_RADIO->EVENTS_READY = 0;
  NRF_RADIO->EVENTS_ADDRESS = 0;
  NRF_RADIO->EVENTS_END = 0;
  NRF_RADIO->EVENTS_RSSIEND = 0;
  NRF_RADIO->SHORTS =
      RADIO_SHORTS_READY_START_Msk |
      RADIO_SHORTS_ADDRESS_RSSISTART_Msk;
  NRF_RADIO->TASKS_RXEN = 1;
}

static void radio_send_raw(uint8_t *buf, uint8_t len, uint8_t s1) {
  buf[0] = len & 0x3F;
  buf[1] = s1 & 0x07;
  radio_disable();
  NRF_RADIO->PACKETPTR = (uint32_t)buf;
  NRF_RADIO->EVENTS_READY = 0;
  NRF_RADIO->EVENTS_END = 0;
  NRF_RADIO->SHORTS = RADIO_SHORTS_READY_START_Msk | RADIO_SHORTS_END_DISABLE_Msk;
  NRF_RADIO->TASKS_TXEN = 1;
  uint32_t t0 = micros();
  while (!NRF_RADIO->EVENTS_END && (micros() - t0) < 5000) {}
}

static void print_status() {
  Serial.print("STATUS ch=");
  Serial.print(g_channel);
  Serial.print(" (");
  Serial.print(2400 + g_channel);
  Serial.print(" MHz) rate=");
  Serial.print(g_rate_2m ? "2m" : "1m");
  Serial.print(" ack=");
  Serial.print(g_auto_ack ? 1 : 0);
  Serial.print(" addr=");
  for (int i = 0; i < 5; i++) {
    if (g_addr[i] < 0x10) Serial.print('0');
    Serial.print(g_addr[i], HEX);
  }
  Serial.print(" rx=");
  Serial.print(g_rx_count);
  Serial.print(" crc_err=");
  Serial.print(g_rx_crc_err);
  Serial.print(" tx=");
  Serial.print(g_tx_count);
  Serial.print(" ack_tx=");
  Serial.println(g_ack_count);
}

static void handle_cmd(char *line) {
  while (*line == ' ' || *line == '\t') line++;
  if (*line == '\0') return;

  if (strcasecmp(line, "PING") == 0) {
    Serial.println("PONG esb-bridge");
    return;
  }
  if (strcasecmp(line, "STATUS") == 0) {
    print_status();
    return;
  }
  if (strcasecmp(line, "HELP") == 0) {
    Serial.println("CMDS: PING | STATUS | CH <0-125> | RATE <1m|2m> | ACK <0|1> | ADDR <10 hex> | TX <msg>");
    return;
  }
  if (strncasecmp(line, "CH ", 3) == 0) {
    int ch = atoi(line + 3);
    if (ch < 0 || ch > 125) {
      Serial.println("ERR ch must be 0..125");
      return;
    }
    g_channel = (uint8_t)ch;
    radio_configure();
    radio_enter_rx();
    Serial.print("OK ch=");
    Serial.println(g_channel);
    return;
  }
  if (strncasecmp(line, "RATE ", 5) == 0) {
    const char *r = line + 5;
    if (strcasecmp(r, "2m") == 0) g_rate_2m = true;
    else if (strcasecmp(r, "1m") == 0) g_rate_2m = false;
    else {
      Serial.println("ERR rate must be 1m or 2m");
      return;
    }
    radio_configure();
    radio_enter_rx();
    Serial.print("OK rate=");
    Serial.println(g_rate_2m ? "2m" : "1m");
    return;
  }
  if (strncasecmp(line, "ACK ", 4) == 0) {
    g_auto_ack = (atoi(line + 4) != 0);
    Serial.print("OK ack=");
    Serial.println(g_auto_ack ? 1 : 0);
    return;
  }
  if (strncasecmp(line, "ADDR ", 5) == 0) {
    char hex[11];
    size_t n = 0;
    for (const char *p = line + 5; *p && n < 10; p++) {
      if (*p == ':' || *p == ' ' || *p == '-') continue;
      hex[n++] = *p;
    }
    if (n != 10) {
      Serial.println("ERR addr needs 10 hex digits (5 bytes)");
      return;
    }
    hex[10] = '\0';
    for (int i = 0; i < 5; i++) {
      char pair[3] = {hex[i * 2], hex[i * 2 + 1], '\0'};
      g_addr[i] = (uint8_t)strtoul(pair, nullptr, 16);
    }
    radio_configure();
    radio_enter_rx();
    Serial.print("OK ");
    print_status();
    return;
  }
  if (strncasecmp(line, "TX ", 3) == 0) {
    const char *msg = line + 3;
    size_t len = strlen(msg);
    if (len < 1 || len > 32) {
      Serial.println("ERR msg must be 1..32 bytes");
      return;
    }
    memcpy(&g_tx_buf[2], msg, len);
    // S1 = (PID << 1) | NO_ACK(1) for simple fire-and-forget test TX
    uint8_t s1 = ((g_tx_pid & 0x03) << 1) | 0x01;
    g_tx_pid = (g_tx_pid + 1) & 0x03;
    radio_send_raw(g_tx_buf, (uint8_t)len, s1);
    g_tx_count++;
    radio_enter_rx();
    Serial.print("OK tx len=");
    Serial.println(len);
    return;
  }
  Serial.print("ERR unknown cmd: ");
  Serial.println(line);
}

void setup() {
  Serial.begin(115200);
  uint32_t t0 = millis();
  while (!Serial && (millis() - t0) < 1500) {}

  radio_configure();
  radio_enter_rx();
  Serial.println("READY ZeroFlip nRF52840 ESB Bridge");
  print_status();
}

void loop() {
  // Handle incoming USB serial commands.
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      g_cmd_buf[g_cmd_len] = '\0';
      handle_cmd(g_cmd_buf);
      g_cmd_len = 0;
    } else if (g_cmd_len + 1 < sizeof(g_cmd_buf)) {
      g_cmd_buf[g_cmd_len++] = c;
    }
  }

  // Handle completed ESB RX frames.
  if (NRF_RADIO->EVENTS_END) {
    NRF_RADIO->EVENTS_END = 0;
    bool crc_ok = (NRF_RADIO->CRCSTATUS & RADIO_CRCSTATUS_CRCSTATUS_Msk) != 0;
    int8_t rssi = -(int8_t)NRF_RADIO->RSSISAMPLE;

    if (crc_ok) {
      uint8_t len = g_rx_buf[0] & 0x3F;
      uint8_t s1 = g_rx_buf[1] & 0x07;
      uint8_t pid = (s1 >> 1) & 0x03;
      uint8_t no_ack = s1 & 0x01;

      if (len <= 32) {
        g_rx_count++;
        // Reply immediately with a 0-byte ESB ACK if requested.
        if (g_auto_ack && !no_ack) {
          delayMicroseconds(130);
          radio_send_raw(g_ack_buf, 0, (pid << 1) | 0x01);
          g_ack_count++;
        }

        Serial.print("RX ch=");
        Serial.print(g_channel);
        Serial.print(" len=");
        Serial.print(len);
        Serial.print(" pid=");
        Serial.print(pid);
        Serial.print(" noack=");
        Serial.print(no_ack);
        Serial.print(" rssi=");
        Serial.print(rssi);
        Serial.print(" hex=");
        for (uint8_t i = 0; i < len; i++) {
          if (i) Serial.print(' ');
          if (g_rx_buf[2 + i] < 0x10) Serial.print('0');
          Serial.print(g_rx_buf[2 + i], HEX);
        }
        Serial.print(" |");
        for (uint8_t i = 0; i < len; i++) {
          uint8_t ch = g_rx_buf[2 + i];
          Serial.print((ch >= 32 && ch < 127) ? (char)ch : '.');
        }
        Serial.println("|");
      }
    } else {
      g_rx_crc_err++;
    }
    radio_enter_rx();
  }
}
