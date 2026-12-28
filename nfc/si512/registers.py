"""Register map, commands, and ISO 14443A constants for the Si512 / PN512 family."""

# Default HW-147C (Si512) 7-bit I2C slave address.
# NOTE: A genuine NXP PN532 responds at 0x24; the HW-147C / Si512 responds at 0x28.
DEFAULT_I2C_ADDRESS = 0x28

# Expected VersionReg (0x37) silicon ID on Si512 / PN512 v2 hardware.
EXPECTED_VERSION_SI512_V2 = 0x82

# Page 0: Command and status
REG_COMMAND      = 0x01
REG_COM_IEN      = 0x02
REG_DIV_IEN      = 0x03
REG_COM_IRQ      = 0x04
REG_DIV_IRQ      = 0x05
REG_ERROR        = 0x06
REG_STATUS1      = 0x07
REG_STATUS2      = 0x08
REG_FIFO_DATA    = 0x09
REG_FIFO_LEVEL   = 0x0A
REG_CONTROL      = 0x0C
REG_BIT_FRAMING  = 0x0D
REG_COLL         = 0x0E

# Page 1: Communication
REG_MODE         = 0x11
REG_TX_MODE      = 0x12
REG_RX_MODE      = 0x13
REG_TX_CONTROL   = 0x14
REG_TX_ASK       = 0x15
REG_TX_SEL       = 0x16
REG_RX_SEL       = 0x17
REG_RX_THRESHOLD = 0x18
REG_DEMOD        = 0x19

# Page 2: Configuration
REG_CRC_RESULT_H = 0x21
REG_CRC_RESULT_L = 0x22
REG_MOD_WIDTH    = 0x24
REG_RF_CFG       = 0x26
REG_GS_N         = 0x27
REG_CW_GS_P      = 0x28
REG_MOD_GS_P     = 0x29
REG_T_MODE       = 0x2A
REG_T_PRESCALER  = 0x2B
REG_T_RELOAD_H   = 0x2C
REG_T_RELOAD_L   = 0x2D

# Page 3: Test / Version
REG_VERSION      = 0x37

# ControlReg (0x0C) bits
CTRL_INITIATOR   = 0x10  # Bit 4: 1 = reader/initiator, 0 = passive target (CRITICAL on Si512!)
CTRL_RX_LAST_BITS = 0x07

# Status2Reg (0x08) bits
STATUS2_MFC_CRYPTO1_ON = 0x08

# ErrorReg (0x06) masks
ERR_PROTOCOL     = 0x01
ERR_PARITY       = 0x02
ERR_CRC          = 0x04
ERR_COLL         = 0x08
ERR_BUFFER_OVFL  = 0x10
ERR_FATAL_MASK   = ERR_PROTOCOL | ERR_PARITY | ERR_BUFFER_OVFL

# ComIrqReg (0x04) bits
IRQ_TIMER        = 0x01
IRQ_IDLE         = 0x10
IRQ_RX           = 0x20
IRQ_TX           = 0x40

# DivIrqReg (0x05) bits
DIV_IRQ_CRC      = 0x04

# Receiver gain presets for RFCfgReg (0x26) bits [6:4]
RX_GAIN_33DB     = 0x40
RX_GAIN_38DB     = 0x50
RX_GAIN_43DB     = 0x60  # Vendor default on HW-147C / Si512
RX_GAIN_48DB     = 0x70

# Si512 / PN512 PCD commands (CommandReg 0x01)
CMD_IDLE         = 0x00
CMD_CALC_CRC     = 0x03
CMD_TRANSMIT     = 0x04
CMD_RECEIVE      = 0x08
CMD_TRANSCEIVE   = 0x0C
CMD_MF_AUTHENT   = 0x0E
CMD_SOFT_RESET   = 0x0F

# ISO 14443A / MIFARE PICC opcodes
PICC_REQA        = 0x26
PICC_WUPA        = 0x52
PICC_ANTICOLL_1  = 0x93
PICC_ANTICOLL_2  = 0x95
PICC_ANTICOLL_3  = 0x97
PICC_HLTA        = 0x50
PICC_READ        = 0x30
PICC_WRITE       = 0xA0
PICC_AUTH_KEY_A  = 0x60
PICC_AUTH_KEY_B  = 0x61
PICC_CT          = 0x88  # Cascade tag

# Default factory MIFARE Classic key
DEFAULT_MIFARE_KEY = bytes([0xFF] * 6)

# Internal transceive status codes
STATUS_OK        = 0
STATUS_NO_TAG    = 1
STATUS_ERROR     = 2
