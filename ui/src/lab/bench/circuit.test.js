import { describe, expect, it } from 'vitest';
import { createCircuit, part } from './circuit';

const V = 'board.V', G = 'board.GND';
const build = (parts, wires, board) => createCircuit({ parts, wires, board });
describe('Circuit', () => {
  it('solves the load line with 220 ohms on 5 V', () => {
    const c = build([part('led'), part('resistor')], [[V, 'resistor.a'], ['resistor.b', 'led.anode'], ['led.cathode', G]]);
    expect(c.readings.led.current).toBeCloseTo(3.1 / 225.1, 7);
    expect(c.flows[1]).toBeCloseTo(c.readings.led.current, 7);
    expect(c.faults).toEqual([]);
  });
  it('keeps an unprotected LED open after burnout', () => {
    const c = build([part('led')], [['board.9', 'led.anode'], ['led.cathode', G]]);
    c.mode(9, 'output'); c.write(9, 1); c.step();
    expect(c.readings.led.dead).toBe(true);
    expect(c.faults.join()).toMatch(/current limit/);
    expect(c.step().readings.led.current).toBe(0);
  });
  it('reads the midpoint of a divider', () => {
    const c = build([part('resistor', 'r1'), part('resistor', 'r2')], [[V, 'r1.a'], ['r1.b', 'r2.a'], ['r2.a', 'board.14'], ['r2.b', G]]);
    expect(c.voltage['board.14']).toBeCloseTo(5 * 220 / 440.1, 7);
    expect(c.read(14, true)).toBe(511);
  });
  it('pulls an open input high and draws current when pressed', () => {
    const button = part('button');
    const c = build([button], [['board.2', 'button.a'], ['button.b', G]]);
    c.mode(2, 'pullup'); c.step();
    expect(c.read(2)).toBe(1);
    button.pressed = true; c.step();
    expect(c.read(2)).toBe(0);
    expect(c.readings.button.current).toBeCloseTo(5 / 30000, 7);
  });
  it('models stall current and back EMF', () => {
    const c = build([part('motor')], [[V, 'motor.+'], ['motor.-', G]]);
    expect(c.readings.motor.current).toBeCloseTo(5 / 10.1);
    for (let i = 0; i < 300; i++) c.step(.01);
    expect(c.readings.motor.current).toBeCloseTo(5 / 30.1, 4);
    expect(c.readings.motor.speed).toBeCloseTo(5000 / 30.1, 3);
  });
  it('charges a capacitor through a resistor', () => {
    const c = build([part('capacitor'), part('resistor', 'r', { ohms: 1000 })], [[V, 'r.a'], ['r.b', 'capacitor.+'], ['capacitor.-', G]]);
    for (let i = 0; i < 100; i++) c.step(.001);
    expect(c.readings.capacitor.voltage).toBeCloseTo(5 * (1 - Math.exp(-1)), 1);
  });
  it('identifies shorts, floating inputs and overvoltage', () => {
    expect(build([], [[V, G]]).faults.join()).toMatch(/Short circuit/);
    const c = build([part('supply')], [['supply.+', 'board.34'], ['supply.-', G]], 'esp32');
    c.mode(34, 'pullup'); c.mode(32, 'input'); c.step();
    expect(c.faults.join()).toMatch(/exceeds 3.3/);
    expect(c.faults.join()).toMatch(/Floating/);
    expect(c.faults.join()).toMatch(/Input only/);
  });
});

it('averages switched LED current and resistor power across PWM phases', () => {
  const c = build([part('led'), part('resistor')], [['board.9', 'resistor.a'], ['resistor.b', 'led.anode'], ['led.cathode', G]]);
  c.write(9, .25, true); c.step();
  const peak = (5 - 1.9) / 250;
  expect(c.readings.led.current).toBeCloseTo(peak / 4, 8);
  expect(c.readings.resistor.power).toBeCloseTo(peak ** 2 * 220 / 4, 8);
});

it('flags direct motor drive and respects the simulated pin clamp', () => {
  const c = build([part('motor')], [['board.3', 'motor.+'], ['motor.-', G]]);
  c.mode(3, 'output'); c.write(3, 1); c.step();
  expect(c.readings.motor.current).toBeCloseTo(.04, 7);
  expect(c.faults.join()).toMatch(/H-bridge/);
});

it('solves a diode and LED in series and clears inconsistent readings', () => {
  const r = part('resistor');
  const c = build([r, part('diode'), part('led')], [['board.9', 'resistor.a'], ['resistor.b', 'diode.anode'], ['diode.cathode', 'led.anode'], ['led.cathode', G]]);
  c.mode(9, 'output'); c.write(9, 1); c.step();
  expect(c.readings.led.current).toBeCloseTo(2.45 / 251, 8);
  r.ohms = NaN;
  expect(c.step().faults.join()).toMatch(/No consistent/);
  expect(c.readings).toEqual({});
  expect(c.voltage).toEqual({});
});

it('limits opposing outputs even with two high drivers', () => {
  const c = build([], [['board.2', 'board.3'], ['board.3', 'board.4']]);
  for (const n of [2, 3, 4]) { c.mode(n, 'output'); c.write(n, +(n !== 3)); }
  c.step();
  expect(c.current['board.3']).toBeCloseTo(.04, 8);
  expect(c.voltage['board.3']).toBeCloseTo(4.5);
  expect(c.faults.join()).toMatch(/current limit/);
});

it('keeps peak pin current and its time after an overload ends', () => {
  const c = build([], [['board.9', G]]);
  c.mode(9, 'output'); c.write(9, 1); c.step(.001);
  expect(c.faults.join()).toMatch(/Pin 9.*40 mA at 1000 µs/);
  c.write(9, 0); c.step(.01);
  expect(c.faults.join()).toMatch(/Past fault. Pin 9.*40 mA at 1000 µs/);
  expect(build([], [['board.9', G]]).faults).toEqual([]);
});

it('limits two opposing outputs and a third driver in either order', () => {
  for (const levels of [[1, 0], [0, 1], [1, 1, 0], [0, 0, 1], [0, 1, 1]]) {
    const c = build([], levels.slice(1).map((_, i) => ['board.2', 'board.' + (i + 3)]));
    levels.forEach((v, i) => { c.mode(i + 2, 'output'); c.write(i + 2, v); });
    c.step();
    expect(c.voltage['board.2']).toBeGreaterThan(0);
    expect(c.voltage['board.2']).toBeLessThan(5);
    expect(Math.max(...Object.values(c.current).map(Math.abs))).toBeCloseTo(.04, 7);
    expect(c.faults.join()).toMatch(/current limit/);
  }
});

it('remembers the worst overvoltage even after shorter, lower peaks', () => {
  const supply = part('supply');
  const c = build([supply], [['supply.+', 'board.19'], ['supply.-', G]], 'esp32');
  supply.volts = 6; c.step(.001);
  supply.volts = 5; c.step(.001);
  supply.volts = 0; c.step(.01);
  expect(c.faults.join()).toMatch(/Past fault. Pin 19.*6 V at 1000 µs/);
});

it('burns the LED when the series diode has no resistor', () => {
  const c = build([part('diode'), part('led')], [['board.9', 'diode.anode'], ['diode.cathode', 'led.anode'], ['led.cathode', G]]);
  c.mode(9, 'output'); c.write(9, 1); c.step();
  expect(c.readings.led.dead).toBe(true);
  expect(c.readings.led.peak).toBeCloseTo(.04);
  expect(c.faults.join()).toMatch(/current limit/);
});
