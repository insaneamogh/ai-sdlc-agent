"""What is printed in the data sheets: which chip a board has, and what its pins can and cannot do."""

import re
from typing import Dict, List, NamedTuple, Optional, Set, Tuple


class Board(NamedTuple):
    id: str  # as the project writes it, such as esp32dev
    name: str
    chip: str
    file: str = ""
    line: int = 0
    stated: bool = True  # False: worked out from the libraries the code uses


# Pattern on the board id -> (chip, what people call it). The first match counts.
_IDS: Tuple[Tuple[str, str, str], ...] = (
    (r"esp32-?_?s3|[-_]s3\b|cores3|nano_nora|nano_esp32", "esp32s3", "ESP32-S3"), (r"esp32-?_?s2|[-_]s2\b", "esp32s2", "ESP32-S2"),
    (r"esp32-?_?c3|[-_]c3\b", "esp32c3", "ESP32-C3"), (r"esp32-?_?c6", "esp32c6", "ESP32-C6"), (r"esp32-?_?h2", "esp32h2", "ESP32-H2"), (r"esp32-?_?p4", "esp32p4", "ESP32-P4"), (r"esp32-?_?c5", "esp32c5", "ESP32-C5"),
    (r"esp32|lolin32|firebeetle32|node32s|esp-wrover|pico32|m5stack-(core|grey|fire)", "esp32", "ESP32"),
    (r"esp8266|nodemcu|d1_mini|esp01|esp12e|^huzzah$", "esp8266", "ESP8266"),
    (r"uno_?r4|unor4|minima", "ra4m1", "Arduino Uno R4"), (r"nano_?every|nanoevery|uno_?wifi_?rev2", "megaavr", "Arduino Nano Every"),
    (r"rp2040|rp2350|^(rpi)?pico", "rp2040", "Raspberry Pi Pico"),
    (r"nano_?33_?iot|^mkr|zero|samd|metro_m[04]|feather_m[04]|^(seeed_)?xiao$", "samd", "SAMD board"), (r"nano_?33_?ble|nano33ble|nrf52|bluefruit", "nrf52", "nRF52 board"),
    (r"teensy", "teensy", "Teensy"), (r"stm32|nucleo|bluepill|blackpill|genericstm|^disco_", "stm32", "STM32 board"),
    (r"^uno$|diecimila|duemilanove", "atmega328", "Arduino Uno"), (r"^nano(atmega328(new)?)?$", "atmega328", "Arduino Nano"), (r"^(pro|promini|pro\d+mhzatmega328|mini\w*|fio|ethernet)$|atmega328", "atmega328", "Arduino Pro Mini"),
    (r"^mega|2560|atmega1280", "atmega2560", "Arduino Mega"), (r"leonardo|^micro$|promicro|32u4|^yun|^esplora", "atmega32u4", "Arduino Leonardo or Micro"),
    (r"attiny|digispark", "attiny", "ATtiny board"), (r"atmega|^avr", "avr", "AVR board"), (r"^due|^arduino_due", "sam", "Arduino Due"),
)  # fmt: skip

AVR = {"atmega328", "atmega2560", "atmega32u4", "attiny", "avr", "megaavr"}  # 8 bits: an int has 16, and one is read in two steps
# Chips whose serial port is a chip of its own or a real UART, so the speed counts.
REAL_UART = {"esp32", "esp8266", "atmega328", "atmega2560"}


def board(written: str, file: str = "", line: int = 0, stated: bool = True) -> Board:
    text = written.lower().split(":")[2] if written.count(":") >= 2 else written.lower()  # esp32:esp32:esp32s3 names the maker first
    found = next(((chip, name) for pattern, chip, name in _IDS if re.search(pattern, text)), ("", written))
    return Board(written, found[1], found[0], file, line, stated)


# ---- pins --------------------------------------------------------------------------------------------------------

INPUT_ONLY = {"esp32": {34, 35, 36, 37, 38, 39}}
FLASH = {"esp32": {6, 7, 8, 9, 10, 11}, "esp8266": {6, 7, 8, 9, 10, 11}}
STRAPPING = {
    "esp32": {0: "decides whether the chip starts your program or waits for a new one", 2: "must be low or open while a new program is loaded", 5: "sets the timing of one start-up interface",
              12: "sets the voltage of the memory chip: held high at power-on, many boards do not start", 15: "switches the start-up messages on or off"},
}  # fmt: skip
ADC2 = {"esp32": {0, 2, 4, 12, 13, 14, 15, 25, 26, 27}}
PWM: Dict[str, Set[int]] = {"atmega328": {3, 5, 6, 9, 10, 11}, "atmega2560": {*range(2, 14), 44, 45, 46}, "atmega32u4": {3, 5, 6, 9, 10, 11, 13}}
I2C: Dict[str, Tuple[object, object]] = {"atmega328": ("A4", "A5"), "atmega2560": (20, 21), "atmega32u4": (2, 3), "esp32": (21, 22), "esp8266": (4, 5)}  # data, clock
SPI: Dict[str, Tuple[int, int, int]] = {"atmega328": (11, 12, 13), "atmega2560": (51, 50, 52), "esp32": (23, 19, 18), "esp8266": (13, 12, 14)}  # out, in, clock
SERIAL: Dict[str, Tuple[int, int]] = {"atmega328": (0, 1), "atmega2560": (0, 1), "esp32": (3, 1), "esp8266": (3, 1)}  # receive, send
VOLTS = {**{c: 5.0 for c in AVR}, "ra4m1": 5.0}

# The pins as they stand on the two long sides of a common board, for a simple picture: (left, right), top to bottom.
SIDES: Dict[str, Tuple[List[object], List[object]]] = {
    "esp32": ([36, 39, 34, 35, 32, 33, 25, 26, 27, 14, 12, 13, 9, 10, 11], [23, 22, 1, 3, 21, 19, 18, 5, 17, 16, 4, 0, 2, 15, 8, 7, 6]),
    "esp8266": (["A0", 10, 9], [16, 5, 4, 0, 2, 14, 12, 13, 15, 3, 1]),
    "atmega328": (["A0", "A1", "A2", "A3", "A4", "A5"], [13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1, 0]),
    "rp2040": (list(range(0, 16)), [28, 27, 26, 22, 21, 20, 19, 18, 17, 16]),
}

# Address on the I2C wires -> what usually answers there. Several parts can share an address, so this is only a hint.
ADDRESSES = {
    0x0C: "a compass such as AK8963", 0x0D: "a compass such as QMC5883L", 0x1E: "a compass such as HMC5883L", 0x20: "a pin expander such as PCF8574 or MCP23017", 0x23: "a light sensor such as BH1750", 0x27: "a text display with an I2C adapter",
    0x28: "an orientation sensor such as BNO055", 0x29: "a distance or colour sensor such as VL53L0X", 0x36: "an angle sensor such as AS5600", 0x38: "a touch or humidity sensor", 0x39: "a gesture or light sensor such as APDS-9960", 0x3C: "a small OLED display such as SSD1306", 0x3D: "a small OLED display such as SSD1306",
    0x3F: "a text display with an I2C adapter", 0x40: "a servo driver such as PCA9685, or a power meter such as INA219", 0x44: "a humidity sensor such as SHT31", 0x48: "an analogue converter such as ADS1115", 0x4A: "an orientation sensor such as BNO085", 0x50: "a memory chip (EEPROM)", 0x53: "a motion sensor such as ADXL345",
    0x57: "a memory chip or a pulse sensor", 0x5A: "a touch or temperature sensor such as MPR121 or MLX90614", 0x60: "a motor or audio driver", 0x68: "a motion sensor such as MPU-6050, or a clock such as DS3231", 0x69: "a motion sensor such as MPU-6050", 0x6A: "a motion sensor such as LSM6DS", 0x6B: "a motion sensor such as LSM6DS", 0x70: "an I2C switch such as TCA9548A",
    0x76: "an air pressure sensor such as BME280 or BMP280", 0x77: "an air pressure sensor such as BMP180 or BME280",
}  # fmt: skip


def lines_of(chip: str, pin: object) -> Optional[str]:
    """What is special about a pin, in a few words for the table."""
    if pin in INPUT_ONLY.get(chip, ()):
        return "can only listen"
    if pin in FLASH.get(chip, ()):
        return "taken by the memory chip"
    if pin in STRAPPING.get(chip, ()):
        return "read while the chip starts"
    return None
