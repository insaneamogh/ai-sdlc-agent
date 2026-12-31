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
