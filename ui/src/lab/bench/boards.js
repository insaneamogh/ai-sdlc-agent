const range = (n, start = 0) => Array.from({ length: n }, (_, i) => i + start);

export const boards = {
  uno: {
    name: 'Arduino Uno', chip: 'ATmega328P', avr: true, volts: 5, bits: 16, adc: 10,
    recommended: .02, limit: .04, pwm: [3, 5, 6, 9, 10, 11], interrupts: [2, 3],
    pins: range(20), analog: range(6, 14), inputOnly: [], flash: [], strap: [],
  },
  esp32: {
    name: 'ESP32 DevKit', chip: 'ESP32-WROOM', volts: 3.3, bits: 32, adc: 12,
    recommended: .02, limit: .04,
    pins: [...range(20), 21, 22, 23, 25, 26, 27, 32, 33, 34, 35, 36, 39],
    analog: [36, 39, 34, 35, 32, 33, 25, 26, 27, 14, 12, 13, 4, 0, 2, 15],
    inputOnly: range(6, 34), flash: range(6, 6), strap: [0, 2, 5, 12, 15],
  },
};

/** Only for programs from outside: the bench cannot draw it. */
export const mega = {
  name: 'Arduino Mega', chip: 'ATmega2560', avr: true, volts: 5, bits: 16, adc: 10,
  recommended: .02, limit: .04, pwm: [...range(12, 2), 44, 45, 46], interrupts: [2, 3, 18, 19, 20, 21],
  pins: range(70), analog: range(16, 54), inputOnly: [], flash: [], strap: [],
};

export function pinName(board, n) {
  return board === boards.uno && n >= 14 ? 'A' + (n - 14) : String(n);
}

export function pinIssue(board, n, use) {
  if (board.flash.includes(n)) return 'Flash memory uses this pin. Choose another pin.';
  if (!board.pins.includes(n)) return 'This pin is unavailable. Pick a pin on the board.';
  if (board.inputOnly.includes(n) && ['output', 'pullup', 'pwm'].includes(use))
    return 'Input only. Use an external resistor or pick a pin below 34.';
  if (use === 'adc' && !board.analog.includes(n)) return 'Choose an analog input.';
  if (use === 'pwm' && board.pwm && !board.pwm.includes(n)) return 'Only on or off here. Use 3, 5, 6, 9, 10 or 11 to fade.';
  if (use === 'interrupt' && board.interrupts && !board.interrupts.includes(n)) return 'Use pin 2 or 3 for interrupts.';
  return '';
}
