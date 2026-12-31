import { it, expect } from 'vitest';
import { boards, pinIssue, pinName } from './boards';
import { createCircuit } from './circuit';

it('maps Uno analog labels and restricts PWM and external interrupts', () => {
  const b = boards.uno;
  expect(b.analog.map(n => pinName(b, n))).toEqual(['A0', 'A1', 'A2', 'A3', 'A4', 'A5']);
  expect(b.pins.filter(n => !pinIssue(b, n, 'pwm'))).toEqual([3, 5, 6, 9, 10, 11]);
  expect(b.pins.filter(n => !pinIssue(b, n, 'interrupt'))).toEqual([2, 3]);
  const c = createCircuit();
  c.write(4, .3, true);
  expect(c.step().faults.join()).toMatch(/fade/);
  expect(c.pins[4].value).toBe(0);
});

it('enforces ESP32 input and flash restrictions and reports strapping pins', () => {
  const esp = createCircuit({ board: 'esp32', wires: [['board.V', 'board.34']] });
  esp.mode(2, 'output'); esp.mode(6, 'output');
  expect(esp.step().faults.join()).toMatch(/boot/);
  expect(esp.faults.join()).toMatch(/Flash/);
  expect(esp.pins[6]).toBeUndefined();
  esp.mode(36, 'pullup');
  expect(esp.pins[36]).toBeUndefined();
  expect(esp.read(34, true)).toBe(4095);
  for (let n = 34; n <= 39; n++) expect(pinIssue(boards.esp32, n, 'output')).toBeTruthy();
});
