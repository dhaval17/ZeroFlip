"""Pure-Python driver for the HW-147C (Si512 / PN512-compatible) NFC/RFID module."""

from .cards import CardInfo, identify_card
from .driver import Si512
from .emv import (
    AFLEntry,
    EMVApplication,
    EMVCardData,
    EMVReader,
    SENSITIVE_EMV_TAGS,
    build_pdol_data,
    format_expiry,
    mask_pan,
    parse_afl,
    parse_track2,
)
from .isodep import ATSInfo, IsoDep, IsoDepError
from .tlv import TLVError, TLVNode, find_all_tags, find_tag, format_tlv, parse_dol, parse_tlv
from .registers import (
    DEFAULT_I2C_ADDRESS,
    EXPECTED_VERSION_SI512_V2,
    RX_GAIN_33DB,
    RX_GAIN_38DB,
    RX_GAIN_43DB,
    RX_GAIN_48DB,
)
from .transport import I2CTransport, SPITransport, Transport

__all__ = [
    "Si512",
    "CardInfo",
    "identify_card",
    "IsoDep",
    "IsoDepError",
    "ATSInfo",
    "EMVReader",
    "EMVApplication",
    "EMVCardData",
    "AFLEntry",
    "SENSITIVE_EMV_TAGS",
    "build_pdol_data",
    "format_expiry",
    "mask_pan",
    "parse_afl",
    "parse_track2",
    "TLVNode",
    "TLVError",
    "parse_tlv",
    "parse_dol",
    "find_tag",
    "find_all_tags",
    "format_tlv",
    "Transport",
    "I2CTransport",
    "SPITransport",
    "DEFAULT_I2C_ADDRESS",
    "EXPECTED_VERSION_SI512_V2",
    "RX_GAIN_33DB",
    "RX_GAIN_38DB",
    "RX_GAIN_43DB",
    "RX_GAIN_48DB",
]

__version__ = "0.1.0"
